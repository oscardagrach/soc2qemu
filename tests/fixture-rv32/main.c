/* SPDX-License-Identifier: MIT */
/* Self-test fixture for scripts/bringup-run.py on RISC-V: prints a banner on the sifive_e
 * UART0, then spins polling a status bit in an unimplemented device - the classic bring-up hang.
 * sifive_e's mask ROM jumps to 0x20400000 (XIP flash), where this is linked. */
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(a))
#define UART0 0x10013000u   /* sifive_uart: +0 txdata (bit 31 = full), +8 txctrl (bit 0 = txen) */
#define QSPI0 0x10014000u   /* create_unimplemented_device("riscv.sifive.e.qspi0") on sifive_e */

static void puts_(const char *s)
{
    while (*s) {
        while (REG(UART0) & 0x80000000u) { }
        REG(UART0) = *s++;
    }
}

void main_(void)
{
    REG(UART0 + 8) = 1;                 /* txctrl.txen */
    puts_("fixture: stage1\n");
    REG(QSPI0) = 0x1234;                /* "enable" */
    while (!(REG(QSPI0 + 4) & 1)) { }   /* wait for READY that never comes */
    puts_("fixture: stage2\n");
    for (;;) { }
}

__attribute__((naked, section(".text.start"))) void _start(void)
{
    __asm__ volatile("la sp, _stack_top\n\tj main_");
}
