#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Create a SoC workspace (socs/<soc>) and a QEMU worktree on branch soc/<soc>, then configure it.
#   scripts/new-soc.sh <soc> [--arch arm|riscv32|riscv64] [--base upstream|libafl] [--no-configure]
# --arch picks the QEMU target (QEMU_TARGETS_<ARCH> in config.env) and the default qemu_binary;
# default arm.
# --base libafl starts the port on AFL++'s qemu-libafl-bridge (QEMU_LIBAFL_REF) instead of
# upstream master, so the finished port can be fuzzed with libafl_qemu (LIBAFL_QEMU_DIR).
# Both choices are recorded in socs/<soc>/qemu-base.env and cannot be changed later without
# porting the code to the other base.
source "$(dirname "$0")/lib.sh"
usage="usage: new-soc.sh <soc> [--arch arm|riscv32|riscv64] [--base upstream|libafl] [--no-configure]"
soc="${1:-}"; [[ -n "$soc" ]] || die "$usage"; shift
base=upstream; arch=arm; configure=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --base) base="${2:-}"; shift 2 ;;
    --arch) arch="${2:-}"; shift 2 ;;
    --no-configure) configure=0; shift ;;
    *) die "$usage" ;;
  esac
done
[[ "$soc" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "SoC name must be lowercase [a-z0-9_-]"
case "$arch" in
  arm)     targets="${QEMU_TARGETS:-$QEMU_TARGETS_ARM}";     qemu_binary=qemu-system-aarch64 ;;
  riscv32) targets="${QEMU_TARGETS:-$QEMU_TARGETS_RISCV32}"; qemu_binary=qemu-system-riscv32 ;;
  riscv64) targets="${QEMU_TARGETS:-$QEMU_TARGETS_RISCV64}"; qemu_binary=qemu-system-riscv64 ;;
  *) die "--arch must be arm, riscv32 or riscv64" ;;
esac
[[ -d "$QEMU_SRC/.git" ]] || "$KIT_ROOT/scripts/setup-qemu.sh"

case "$base" in
  upstream) ref="$QEMU_BASE_REF"; extra_configure="" ;;
  libafl)
    git -C "$QEMU_SRC" remote get-url libafl >/dev/null 2>&1 ||
      git -C "$QEMU_SRC" remote add libafl "$QEMU_LIBAFL_REMOTE"
    git -C "$QEMU_SRC" fetch --filter=blob:none libafl
    ref="$QEMU_LIBAFL_REF"; extra_configure="$QEMU_LIBAFL_CONFIGURE_EXTRA" ;;
  *) die "--base must be upstream or libafl" ;;
esac

ws="$(soc_dir "$soc")"; tree="$(soc_tree "$soc")"
if [[ -f "$ws/qemu-base.env" ]] && ! grep -qx "QEMU_BASE=$base" "$ws/qemu-base.env"; then
  die "socs/$soc already uses $(grep '^QEMU_BASE=' "$ws/qemu-base.env"); refusing to switch to $base"
fi
if [[ -f "$ws/qemu-base.env" ]] && ! grep -qx "QEMU_ARCH=$arch" "$ws/qemu-base.env"; then
  # Workspaces from before --arch have no QEMU_ARCH line and are arm.
  have="$(grep '^QEMU_ARCH=' "$ws/qemu-base.env" | cut -d= -f2)"
  [[ -z "$have" && "$arch" == arm ]] || die "socs/$soc already uses QEMU_ARCH=${have:-arm}; refusing to switch to $arch"
fi
if [[ ! -d "$ws" ]]; then
  cp -r "$KIT_ROOT/templates/soc-workspace" "$ws"
  sed -i -e "s/__SOC__/$soc/g" -e "s/__QEMU_BINARY__/$qemu_binary/g" -e "s/__ARCH__/$arch/g" \
    "$ws"/*.md "$ws"/*.yaml "$ws"/spec/*.yaml "$ws"/bringup/*.md
  echo "created $ws"
fi

# Phase-end commits in the worktree need an identity; borrow the kit repo's if the QEMU clone has none.
for k in user.name user.email; do
  git -C "$QEMU_SRC" config "$k" >/dev/null 2>&1 || {
    v="$(git -C "$KIT_ROOT" config "$k" 2>/dev/null || true)"
    [[ -n "$v" ]] && git -C "$QEMU_SRC" config "$k" "$v"
  }
done
if [[ ! -d "$tree" ]]; then
  git -C "$QEMU_SRC" worktree add -b "soc/$soc" "$tree" "$ref"
fi
if [[ ! -f "$ws/qemu-base.env" ]]; then
  cat >"$ws/qemu-base.env" <<X
QEMU_BASE=$base
QEMU_ARCH=$arch
QEMU_BASE_REF=$ref
QEMU_BASE_COMMIT=$(git -C "$tree" rev-parse "$(git -C "$tree" merge-base HEAD "$ref")")
QEMU_VERSION=$(cat "$tree/VERSION")
X
fi

# Keep the kit's build dir out of git in every worktree (QEMU's .gitignore only covers /build/).
exclude="$(git -C "$QEMU_SRC" rev-parse --path-format=absolute --git-common-dir)/info/exclude"
grep -qx '/build-kit/' "$exclude" 2>/dev/null || echo '/build-kit/' >>"$exclude"

build="$(soc_build "$soc")"
if [[ $configure -eq 1 && ! -f "$build/build.ninja" ]]; then
  mkdir -p "$build"
  # shellcheck disable=SC2086
  (cd "$build" && "$tree/configure" --target-list="$targets" $QEMU_CONFIGURE_EXTRA $extra_configure)
fi
echo "workspace: $ws"
echo "qemu tree: $tree (branch soc/$soc, arch $arch, base $base, QEMU $(cat "$tree/VERSION"), kit build dir $(basename "$build"))"
