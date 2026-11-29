// Direct C smoke test of the Dynarmic-backed libunicorn (no Python).
#include <stdio.h>
#include <stdint.h>
#include <unicorn/unicorn.h>
static void intr(uc_engine *uc, uint32_t n, void *u) { uint64_t pc; uc_reg_read(uc, UC_ARM64_REG_PC, &pc); printf("intr %u pc=%#llx\n", n, (unsigned long long)pc); }
int main(void) {
    uc_engine *uc; uc_err e;
    setvbuf(stdout, NULL, _IONBF, 0);
    e = uc_open(UC_ARCH_ARM64, UC_MODE_ARM, &uc); printf("open %d\n", e);
    uint64_t CODE = 0x100000000ull, DATA = 0x200000000ull;
    e = uc_mem_map(uc, CODE, 0x4000, 5); printf("map code %d\n", e);
    e = uc_mem_map(uc, DATA, 0x4000, 3); printf("map data %d\n", e);
    uint32_t code[] = {0xd28000a0, 0x91001c00, 0xf9000020, 0xf9400022, 0xd4001001, 0xd503201f};
    e = uc_mem_write(uc, CODE, code, sizeof code); printf("write %d\n", e);
    uc_reg_write(uc, UC_ARM64_REG_X1, &DATA);
    uc_hook h; e = uc_hook_add(uc, &h, UC_HOOK_INTR, (void *)intr, NULL, 1, 0); printf("hook %d\n", e);
    e = uc_emu_start(uc, CODE, CODE + 20, 0, 0); printf("start %d\n", e);
    uint64_t x0, x2, pc; uc_reg_read(uc, UC_ARM64_REG_X0, &x0); uc_reg_read(uc, UC_ARM64_REG_X2, &x2); uc_reg_read(uc, UC_ARM64_REG_PC, &pc);
    printf("x0=%llu x2=%llu pc=%#llx\n", (unsigned long long)x0, (unsigned long long)x2, (unsigned long long)pc);
    uint64_t bad = 0x300000000ull; uc_reg_write(uc, UC_ARM64_REG_X1, &bad);
    e = uc_emu_start(uc, CODE, CODE + 20, 0, 0); uc_reg_read(uc, UC_ARM64_REG_PC, &pc); printf("fault start %d pc=%#llx\n", e, (unsigned long long)pc);
    uc_close(uc); printf("closed\n");
    return 0;
}
