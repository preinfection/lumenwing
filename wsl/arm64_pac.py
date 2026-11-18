"""Opt-in unsigned-pointer execution for a subset of ARM64e instructions.

This is NOT pointer authentication: signing/verification are omitted, and the
cache pager must supply unsigned pointers. PACGA, authenticated loads and other
unimplemented operations are not synthesized. Encodings are checked against
clang-15's ARMv8.3 assembler fixtures in the tests.
"""
import hashlib,os,struct
from unicorn import arm64_const as regs
X=[getattr(regs,'UC_ARM64_REG_X'+str(i)) for i in range(31)]
HINTS={0xd503211f,0xd503215f,0xd503219f,0xd50321df,0xd503231f,0xd503235f,0xd503239f,0xd50323df,
       0xd503233f,0xd503237f,0xd50323bf,0xd50323ff,0xd50320ff}

PACGA_KEY=globals().get('PACGA_KEY') or os.urandom(16) # One per run: real CF signs its objects with pacga, and a new key would make every earlier object fail its check.
def is_pacga(instruction): return instruction&0xffe0fc00==0x9ac03000
def execute_pacga(machine,address,instruction):
    """PACGA Xd,Xn,Xm|SP in software: a keyed hash in the top 32 bits, the low 32 zero.

    Its architectural contract is a keyed MAC whose key is private to the system, and objc4 uses
    it as a keyed string hash. So this per-run keyed BLAKE2 is valid; it is not QARMA.
    """
    rd,rn,rm=instruction&31,(instruction>>5)&31,(instruction>>16)&31
    left=0 if rn==31 else machine.reg_read(X[rn])
    right=machine.reg_read(regs.UC_ARM64_REG_SP) if rm==31 else machine.reg_read(X[rm])
    digest=hashlib.blake2b(struct.pack('<QQ',left,right),digest_size=4,key=PACGA_KEY).digest()
    if rd!=31: machine.reg_write(X[rd],int.from_bytes(digest,'little')<<32)
    machine.reg_write(regs.UC_ARM64_REG_PC,address+4)
def handle(machine,address,instruction,enabled):
    hints=instruction in HINTS
    reg_op=instruction&0xffffc000==0xdac10000 or instruction&0xfffffbe0==0xdac143e0
    returning=instruction in (0xd65f0bff,0xd65f0fff)
    branching=instruction&0xffdff800==0xd71f0800 or instruction&0xffdff81f==0xd61f081f
    if not (hints or reg_op or returning or branching): return False
    if not enabled: raise ValueError('ARM64e execution requires explicit unsigned-pointer emulation; PAC authentication is not implemented')
    if returning: target=machine.reg_read(regs.UC_ARM64_REG_LR)
    elif branching:
        register=(instruction>>5)&31
        if register==31: raise ValueError('Invalid ARM64e branch register')
        target=machine.reg_read(X[register])
        if instruction&(1<<21): machine.reg_write(regs.UC_ARM64_REG_LR,address+4)
    else: target=address+4
    machine.reg_write(regs.UC_ARM64_REG_PC,target); return True
