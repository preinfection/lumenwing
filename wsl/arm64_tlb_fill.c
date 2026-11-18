/* TLB fill for Unicorn's virtual-TLB mode, used by arm64_fast_memory.py. Our own code; Unicorn itself is unchanged.

   Identity mapping. A load is granted read, a store read+write, a fetch read+execute. Unicorn's default grants only
   the kind of access that missed, so a page that is both read and written refills on every alternation (measured:
   16 MIPS on a call/load/store loop, against 525 with this). Unicorn checks the region's own permissions on the miss
   that brought it here, before the access happens, so this grants nothing the region forbids at that moment; a later
   mem_protect or mem_unmap flushes the TLB.

   A page with no mapping is refused, and its address and kind recorded: Unicorn then ends emu_start with
   UC_ERR_EXCEPTION at the faulting instruction, and installs no TLB entry, so every access to an unmapped page comes
   here and the record always names the access that failed. Mapped-ness is asked of Unicorn itself (uc_mem_read of one
   byte, handed in by the loader so this file links against nothing). */
#include <stdbool.h>
#include <stdint.h>

typedef struct { uint64_t paddr; uint32_t perms; } uc_tlb_entry; /* unicorn.h */

struct macrun_fill_record {
    uint64_t address; uint64_t fills; int32_t type; int32_t fault;
    int (*mem_read)(void *uc, uint64_t address, void *bytes, uint64_t size);
};

bool macrun_tlb_fill(void *uc, uint64_t vaddr, int type, uc_tlb_entry *result, void *user) {
    struct macrun_fill_record *record = user;
    unsigned char byte;
    record->fills++;
    /* A fetch is never refused: on reaching the address it was told to stop at, Unicorn also looks up the page before it,
       mapped or not, and a refusal there would end the run (measured, 2.1.4). A fetch from unmapped memory still fails,
       as UC_ERR_FETCH_UNMAPPED with pc at the address, when Unicorn reads the instruction. */
    if (type != 18 && record->mem_read(uc, vaddr, &byte, 1)) {
        record->address = vaddr; record->type = type; record->fault = 1;
        return false;
    }
    result->paddr = vaddr;
    result->perms = type == 17 ? 3 : type == 18 ? 5 : 1; /* UC_MEM_WRITE 17, UC_MEM_FETCH 18; otherwise a read */
    return true;
}
