#!/usr/bin/env -S uv run --script
# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""Validate socs/<soc>/spec/soc.yaml before scaffolding.

    scripts/spec-check.py <soc> [--json]

Errors (exit 1): overlapping regions, peripherals with no strategy, reuse models that don't
exist in the SoC's QEMU tree, CPU models missing from target/<arch> (unless `strategy: new`),
missing CPU/boot basics, blocks in intake/address-map.yaml that no memory, peripheral or
window covers and that are not listed under `excluded`. Warnings: missing provenance, low
confidence on boot-critical parts, shared IRQ numbers, unmapped console, no address map.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

KIT = Path(__file__).resolve().parent.parent
FUZZ_ROLE = r"data1?|(ready|empty)(=(0x[0-9a-fA-F]+|[0-9]+))?|rxdata=(0x[0-9a-fA-F]+|[0-9]+)"


def as_int(v):
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.strip():
        return int(v.replace("_", ""), 0)
    return None


def qom_exists(tree: Path, name: str) -> bool:
    if not tree.exists():
        return True  # can't check yet
    pat = f'define TYPE_[A-Z0-9_]* *"{re.escape(name)}"'
    r = subprocess.run(["git", "-C", str(tree), "grep", "-qE", pat, "--", "include", "hw", "target"],
                       capture_output=True)
    return r.returncode == 0


def target_dir(spec: dict, soc: str) -> str:
    """target/arm or target/riscv, from soc.arch (falling back to qemu-base.env, then arm)."""
    arch = (spec.get("soc") or {}).get("arch") or ""
    if not arch:
        env = KIT / "socs" / soc / "qemu-base.env"
        if env.exists():
            arch = next((l.split("=", 1)[1] for l in env.read_text().splitlines() if l.startswith("QEMU_ARCH=")), "")
    return "target/riscv" if str(arch).startswith("riscv") else "target/arm"


def cpu_exists(tree: Path, cpu: str, tdir: str) -> bool:
    if not tree.exists():
        return True
    r = subprocess.run(["git", "-C", str(tree), "grep", "-qF", f'"{cpu}"', "--", tdir], capture_output=True)
    return r.returncode == 0


def main() -> int:
    soc = sys.argv[1] if len(sys.argv) > 1 else sys.exit("usage: spec-check.py <soc> [--json]")
    path = KIT / "socs" / soc / "spec" / "soc.yaml"
    spec = yaml.safe_load(path.read_text()) or {}
    tree = KIT / "worktrees" / soc
    tdir = target_dir(spec, soc)
    errors, warnings = [], []

    if not spec.get("cpus"):
        errors.append("no cpus")
    for c in spec.get("cpus", []):
        if not c.get("type"):
            errors.append(f"cpu entry without type: {c}")
        elif c.get("strategy") == "new":
            warnings.append(f"cpu type {c['type']!r}: new CPU model to write in {tdir}")
        elif not cpu_exists(tree, c["type"], tdir):
            errors.append(f"cpu type {c['type']!r} not in {tdir} (needs a new CPU model, strategy: new, "
                          f"or a documented substitute)")
    ic = spec.get("interrupt_controller") or {}
    if not ic.get("type"):
        errors.append("interrupt_controller.type missing")

    regions = []
    for m in spec.get("memory", []):
        b, s = as_int(m.get("base")), as_int(m.get("size"))
        if b is None or not s:
            errors.append(f"memory {m.get('name')}: base/size missing")
            continue
        if m.get("kind") != "reserved":
            regions.append((b, b + s, f"memory:{m.get('name')}"))
    names = set()
    for p in spec.get("peripherals", []):
        n = p.get("name", "?")
        if n in names:
            errors.append(f"duplicate peripheral name {n}")
        names.add(n)
        b, s = as_int(p.get("base")), as_int(p.get("size"))
        if b is None or not s:
            errors.append(f"{n}: base/size missing")
        elif p.get("status", "okay") != "disabled":
            regions.append((b, b + s, n))
        st = p.get("strategy")
        if st not in ("reuse", "new", "stub"):
            errors.append(f"{n}: strategy must be reuse|new|stub (got {st!r})")
        if st == "reuse":
            if not p.get("qemu_model"):
                errors.append(f"{n}: strategy reuse but no qemu_model")
            elif not qom_exists(tree, p["qemu_model"]):
                errors.append(f"{n}: qemu_model {p['qemu_model']!r} not found in QEMU tree")
        fi = p.get("fuzz_input")
        if fi is not None:
            regs = fi.get("regs") if isinstance(fi, dict) else None
            if not regs or any(not isinstance(r, dict) or as_int(r.get("offset")) is None
                               or not re.fullmatch(FUZZ_ROLE, str(r.get("role", ""))) for r in regs):
                errors.append(f"{n}: fuzz_input needs regs: [{{offset, role}}], role data1, ready[=V], "
                              f"empty[=V] or rxdata=V")
        if not p.get("src"):
            warnings.append(f"{n}: no src provenance")
        if p.get("boot_critical") and p.get("confidence") == "low":
            warnings.append(f"{n}: boot-critical but low confidence")
        if p.get("boot_critical") and st == "stub":
            warnings.append(f"{n}: boot-critical but only stubbed")

    regions.sort()
    for (a0, a1, an), (b0, b1, bn) in zip(regions, regions[1:]):
        if b0 < a1:
            errors.append(f"overlap: {an} [{a0:#x}-{a1:#x}) and {bn} [{b0:#x}-{b1:#x})")

    # Completeness: every block in the chip's full address map must be mapped somehow, or be
    # excluded on purpose. Catch-all windows overlap peripherals by design, so they only count here.
    windows = []
    for w in spec.get("windows") or []:
        b, s = as_int(w.get("base")), as_int(w.get("size"))
        if b is None or not s:
            errors.append(f"window {w.get('name')}: base/size missing")
        else:
            windows.append((b, b + s))
    excluded = spec.get("excluded") or []
    for x in excluded:
        if not x.get("reason"):
            errors.append(f"excluded {x.get('name')}: no reason")
    excl_names = {x.get("name") for x in excluded}
    excl_bases = {as_int(x.get("base")) for x in excluded if x.get("base") is not None}
    amap_path = KIT / "socs" / soc / "intake" / "address-map.yaml"
    if amap_path.exists():
        amap = yaml.safe_load(amap_path.read_text()) or []
        amap = amap.get("blocks", []) if isinstance(amap, dict) else amap
        covered = [(a, b) for a, b, _ in regions] + windows
        for blk in amap:
            b = as_int(blk.get("base"))
            if b is None:
                continue
            if any(lo <= b < hi for lo, hi in covered) or blk.get("name") in excl_names or b in excl_bases:
                continue
            errors.append(f"address map block {blk.get('name')} at {b:#x} is not covered: add a memory, "
                          f"peripheral or window entry, or list it under excluded with a reason")
    else:
        warnings.append("no intake/address-map.yaml: spec completeness against the chip's address map not checked")

    seen = {}
    for p in spec.get("peripherals", []):
        for irq in p.get("irqs") or []:
            if irq.get("parent") and "interrupt-controller" not in str(irq.get("parent")) and irq.get("type") is None:
                continue  # routed through a secondary controller (gpio etc.)
            key = (irq.get("type", "spi"), irq.get("num"))
            if key[1] is not None and key in seen and seen[key] != p.get("name"):
                warnings.append(f"irq {key} shared by {seen[key]} and {p.get('name')}")
            seen.setdefault(key, p.get("name"))

    boot = spec.get("boot") or {}
    if not boot.get("entry_mode"):
        errors.append("boot.entry_mode missing")
    if boot.get("console") and boot["console"] not in names:
        warnings.append(f"boot.console {boot['console']!r} is not a peripheral name")
    blocking = [q for q in spec.get("open_questions") or [] if q.get("blocking")]
    for q in blocking:
        warnings.append(f"blocking open question: {q.get('q')}")

    counts = {}
    for p in spec.get("peripherals", []):
        counts[p.get("strategy")] = counts.get(p.get("strategy"), 0) + 1
    result = {"ok": not errors, "errors": errors, "warnings": warnings, "strategy_counts": counts}
    if "--json" in sys.argv:
        print(json.dumps(result, indent=2))
    else:
        print(f"{path}: {'OK' if not errors else 'FAIL'} {counts}")
        for e in errors:
            print(f"  ERROR {e}")
        for w in warnings:
            print(f"  warn  {w}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
