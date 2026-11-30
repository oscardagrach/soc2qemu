# SPDX-License-Identifier: MIT
# clang/lld, so no RISC-V GCC is needed.
fixture.elf: main.c link.ld
	clang --target=riscv32 -march=rv32imac -mabi=ilp32 -O1 -nostdlib -ffreestanding -fuse-ld=lld -Wl,-T,link.ld -o $@ main.c
