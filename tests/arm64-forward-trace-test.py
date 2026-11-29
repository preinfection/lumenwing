"""Exact state, observer and fault comparisons for optional native trace formation."""
import ctypes as c,os,pathlib,random,struct,subprocess,sys,tempfile,unittest
from unittest.mock import patch
from unicorn import Uc,UcError,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_CODE,UC_HOOK_BLOCK,UC_PROT_READ
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib
sites=uclib.uc_macrun_forward_trace_sites;sites.argtypes=[c.c_void_p];sites.restype=c.c_uint64
REGS=[getattr(r,'UC_ARM64_REG_X'+str(i)) for i in range(29)]+[r.UC_ARM64_REG_FP,r.UC_ARM64_REG_LR,r.UC_ARM64_REG_SP,r.UC_ARM64_REG_PC,r.UC_ARM64_REG_NZCV,r.UC_ARM64_REG_FPCR,r.UC_ARM64_REG_FPSR]+[getattr(r,'UC_ARM64_REG_Q'+str(i)) for i in range(32)]

def assemble(source):
    with tempfile.TemporaryDirectory() as folder:
        p=pathlib.Path(folder);(p/'code.S').write_text('.text\n.global _start\n_start:\n'+source)
        subprocess.run(['clang-15','--target=aarch64-none-elf','-c',str(p/'code.S'),'-o',str(p/'code.o')],check=True,capture_output=True)
        subprocess.run(['llvm-objcopy-15','-O','binary','--only-section=.text',str(p/'code.o'),str(p/'code.bin')],check=True,capture_output=True)
        return (p/'code.bin').read_bytes()

class Trace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        body=[]
        for i,condition in enumerate(['eq','ne','cs','cc','mi','pl','vs','vc','hi','ls','ge','lt','gt','le']):
            body.append(f'cmp x0,x1\nb.{condition} skip{i}\neor x3,x3,x0\nskip{i}:\nadd x0,x0,x4')
        cls.code=assemble('mov x4,#1\nloop:\n'+'\n'.join(body)+'''
cbz x5,zero
add x1,x1,#3
zero:
cbnz w6,nonzero
eor x1,x1,x0
nonzero:
tbz x0,#7,clear
sub x1,x1,#1
clear:
tbnz x0,#63,negative
add x3,x3,x1
negative:
add v0.2d,v0.2d,v1.2d
subs x7,x7,#1
b.ne loop
str x0,[x9]
str q0,[x9,#16]
ret
''')
    def machine(self,enabled,code=None,seed=0):
        with patch.dict(os.environ,LUMENWING_TCG_FORWARD_TRACE=str(int(enabled))):u=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        u.ctl_set_page_size(4096);u.mem_map(0x10000,4096);u.mem_write(0x10000,code or self.code);u.mem_map(0x20000,4096)
        rng=random.Random(seed)
        for reg in REGS:u.reg_write(reg,rng.getrandbits(128) if reg in REGS[-32:] else rng.getrandbits(64))
        u.reg_write(r.UC_ARM64_REG_FPCR,0);u.reg_write(r.UC_ARM64_REG_FPSR,0)
        u.reg_write(r.UC_ARM64_REG_LR,0x40000);u.reg_write(r.UC_ARM64_REG_X9,0x20000)
        u.reg_write(r.UC_ARM64_REG_X7,32);u.reg_write(r.UC_ARM64_REG_X5,seed&1);u.reg_write(r.UC_ARM64_REG_X6,seed&2)
        return u
    def state(self,u):return ([u.reg_read(reg) for reg in REGS],bytes(u.mem_read(0x20000,4096)))
    def test_all_conditions_integer_simd_flags_and_memory_match(self):
        for seed in range(32):
            results=[]
            for enabled in (False,True):
                u=self.machine(enabled,seed=seed);u.emu_start(0x10000,0x40000);results.append(self.state(u))
                self.assertEqual(sites(u._uch)>0,enabled)
            self.assertEqual(*results,f'seed {seed}')
    def test_code_observers_and_synchronous_stop_resume_keep_every_instruction(self):
        results=[]
        for enabled in (False,True):
            u=self.machine(enabled,seed=7);u.reg_write(r.UC_ARM64_REG_X7,1);observed=[]
            def observer(machine,address,size,user):
                observed.append((address,machine.reg_read(r.UC_ARM64_REG_X0),machine.reg_read(r.UC_ARM64_REG_NZCV),machine.reg_read(r.UC_ARM64_REG_Q0)))
                if len(observed)==20:machine.emu_stop()
            u.hook_add(UC_HOOK_CODE,observer);u.emu_start(0x10000,0x40000)
            saved=u.context_save();u.reg_write(r.UC_ARM64_REG_X0,0);u.context_restore(saved)
            u.emu_start(u.reg_read(r.UC_ARM64_REG_PC),0x40000);results.append((observed,self.state(u)))
        self.assertEqual(*results)
    def test_block_and_count_observers_keep_original_boundaries(self):
        results=[]
        for enabled in (False,True):
            u=self.machine(enabled);blocks=[];u.hook_add(UC_HOOK_BLOCK,lambda m,a,n,d:blocks.append((a,n)))
            u.emu_start(0x10000,0x40000);self.assertEqual(sites(u._uch),0);results.append((blocks,self.state(u)))
        self.assertEqual(*results)
        results=[]
        for enabled in (False,True):
            u=self.machine(enabled);u.emu_start(0x10000,0x40000,count=33)
            self.assertEqual(sites(u._uch),0);results.append(self.state(u))
        self.assertEqual(*results)
    def test_faulting_instruction_state_and_retry_match(self):
        for operation,protected in [('ldr x1,[x9]',False),('str x0,[x9]',True)]:
            code=assemble('cmp x0,#0\nb.eq done\n'+operation+'\ndone:\nret')
            results=[]
            for enabled in (False,True):
                u=self.machine(enabled,code);u.reg_write(r.UC_ARM64_REG_X0,1)
                if protected:u.mem_protect(0x20000,4096,UC_PROT_READ)
                else:u.mem_unmap(0x20000,4096)
                with self.assertRaises(UcError) as caught:u.emu_start(0x10000,0x40000)
                fault=([u.reg_read(reg) for reg in REGS],caught.exception.errno)
                self.assertEqual(u.reg_read(r.UC_ARM64_REG_PC),0x10008)
                if protected:u.mem_protect(0x20000,4096,3)
                else:u.mem_map(0x20000,4096)
                u.mem_write(0x20000,struct.pack('<Q',55));u.emu_start(0x10008,0x40000)
                results.append((fault,self.state(u)))
            self.assertEqual(*results)
    def test_rewritten_trace_and_until_address_match(self):
        results=[]
        for enabled in (False,True):
            u=self.machine(enabled,seed=4);u.emu_start(0x10000,0x10018)
            stopped=self.state(u);self.assertEqual(u.reg_read(r.UC_ARM64_REG_PC),0x10018)
            # Rewrite an instruction in an already translated region.
            u.mem_write(0x10018,struct.pack('<I',0xd28000e3)) # mov x3,#7
            u.emu_start(0x10018,0x40000);results.append((stopped,self.state(u)))
        self.assertEqual(*results)

if __name__=='__main__':unittest.main(verbosity=2)
