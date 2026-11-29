"""Exercise native host RAM lookup across many executable mappings and reuse.

Run with LIBUNICORN_PATH pointing to the separately built patched emulator.
"""
import struct
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM
from unicorn.arm64_const import UC_ARM64_REG_X0

uc=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
base=0x100000000
count=513
for i in range(count):
    address=base+i*0x10000
    uc.mem_map(address,0x1000)
    uc.mem_write(address,struct.pack('<I',0xd2800000|(i<<5))) # mov x0,#i
for turn in range(3):
    for i in range(count-1,-1,-1):
        address=base+i*0x10000
        uc.emu_start(address,address+4)
        assert uc.reg_read(UC_ARM64_REG_X0)==i
    # Retire mappings that may be held by both lookup caches, then allocate
    # replacements at the same guest addresses with different host storage.
    for i in range(turn,count,3):
        address=base+i*0x10000
        uc.mem_unmap(address,0x1000)
        uc.mem_map(address,0x1000)
        uc.mem_write(address,struct.pack('<I',0xd2800000|((i+1024)<<5)))
        uc.emu_start(address,address+4)
        assert uc.reg_read(UC_ARM64_REG_X0)==i+1024
        uc.mem_write(address,struct.pack('<I',0xd2800000|(i<<5)))
print('Verified 513 executable mappings, collisions, three traversal rounds, unmap/remap and rewritten code')
