"""Actual reviewed C helper libraries and existing CPU instruction semantics."""
import hashlib,importlib.util,io,json,os,random,struct,sys,unittest
from pathlib import Path
from kernel_adapter import KernelCpu
from shared_client import SharedClient
from provider_adapter_test import main
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UcError,UC_HOOK_INTR,arm64_const as regs

STAGE=Path(os.environ['LUMENWING_SHARED_HELPER_STAGE'])
X=[getattr(regs,'UC_ARM64_REG_X'+str(i)) for i in range(31)]
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
def run_case(machine,case,index):
    code,data,target=0x100000000,0x200000000,0x100002000
    machine.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX);machine.mem_map(code,0x4000,5);machine.mem_map(data,0x2000,3)
    rng=random.Random(index);content=bytes(rng.getrandbits(8) for _ in range(8192));machine.mem_write(data,content)
    values=list(case['regs']);values[20]=data+0x800+8*rng.randrange(64);values[21]=data+4096
    if case.get('lr_target'):values[30]=target
    if case.get('x7_target'):values[7]=target
    for reg,value in zip(X,values):machine.reg_write(reg,value)
    machine.reg_write(regs.UC_ARM64_REG_SP,data+0x1800);machine.mem_write(code,b''.join(struct.pack('<I',w) for w in case['words']));machine.mem_write(target,struct.pack('<I',0xd503201f))
    stop=target if case.get('lr_target') or case.get('x7_target') else code+4*len(case['words'])
    error=None
    try:machine.emu_start(code,stop)
    except UcError as problem:error=problem.errno
    return dict(error=error,registers=[machine.reg_read(r) for r in X+[regs.UC_ARM64_REG_SP,regs.UC_ARM64_REG_NZCV,regs.UC_ARM64_REG_PC]],data=hashlib.sha256(machine.mem_read(data,8192)).hexdigest())

def exercise(directory):
    reference=load('existing_isa_cases',STAGE/'wsl/dynarmic_unicorn/diff_test.py');cases=[case for case in reference.cases() if case['name'].startswith(('pac-reg','reta','bra.','ldra.'))]
    rng=random.Random(64871)
    for index in range(32):
        destination,left,right=[rng.randrange(32) for _ in range(3)]
        cases.append(dict(name='pacga',words=[0x9ac03000|(right<<16)|(left<<5)|destination],regs=[rng.getrandbits(64) for _ in range(31)]))
    names=[]
    for index,case in enumerate(cases):
        client=SharedClient(directory);actual=KernelCpu(client);original=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        try:
            expected=run_case(original,case,index);result=run_case(actual,case,index)
            assert result==expected,dict(case=case['name'],index=index,reference=expected,actual=result)
            names.append(case['name'])
        finally:actual.close();client.close()
    client=SharedClient(directory);machine=KernelCpu(client)
    try:
        # Policy must be part of translated-code identity at the same address.
        machine.mem_map(0x8000,4096,5);machine.mem_write(0x8000,struct.pack('<II',0xdac10020,0xd4001001))
        machine.reg_write(regs.UC_ARM64_REG_PC,0x8000);assert machine.run_slice()['reason'] in (3,4)
        machine.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX);machine.reg_write(regs.UC_ARM64_REG_PC,0x8000);assert machine.run_slice()['reason']==0
        client.op('keys_off',machine.context,enabled=False);machine.reg_write(regs.UC_ARM64_REG_PC,0x8000);assert machine.run_slice()['reason'] in (3,4)
        machine.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX)
        # Large negative authenticated-load writeback must not commit on fault.
        fault_word=0xf8200400|(1<<22)|(1<<11)|(1<<5)|2
        machine.mem_write(0x8000,struct.pack('<I',fault_word));machine.reg_write(X[1],0x900000);machine.reg_write(X[2],0xabcdef)
        machine.reg_write(regs.UC_ARM64_REG_PC,0x8000);fault=machine.run_slice()
        assert fault['reason']==2 and fault['fault_access']==1 and fault['fault_address']==0x8ff000,fault
        assert machine.reg_read(X[1])==0x900000 and machine.reg_read(X[2])==0xabcdef and machine.reg_read(regs.UC_ARM64_REG_PC)==0x8000
        # Direct native PACGA helper preserves its existing BLAKE2 key domain.
        import arm64_pac
        assert arm64_pac._native_pacga is not None
        for _ in range(128):
            left,right=rng.getrandbits(64),rng.getrandbits(64);machine.reg_write(X[0],left);machine.reg_write(X[1],right)
            expected=int.from_bytes(hashlib.blake2b(struct.pack('<QQ',left,right),digest_size=4,key=arm64_pac.PACGA_KEY).digest(),'little')<<32
            arm64_pac._native_pacga(machine,0x8000,0x9ac13002)
            assert machine.reg_read(X[2])==expected and machine.reg_read(regs.UC_ARM64_REG_PC)==0x8004
        marker=RuntimeError('native helper callback cancellation')
        def cancelled(*args):raise marker
        assert arm64_pac.install_native_interrupt(machine,cancelled)
        machine.mem_write(0x8000,struct.pack('<I',0xd4001001))
        try:machine.emu_start(0x8000,0x8004)
        except RuntimeError as error:assert error is marker
        else:raise AssertionError('Native callback cancellation disappeared')
        machine.hook_del(machine.native_pac_interrupt[-1])
    finally:machine.close();client.close()
    # Run the unchanged template/thread-identity regression with only its CPU
    # constructor injected; all assertions and original C helper bytes remain.
    original_test=load('original_native_tlv_regression',STAGE/'tests/arm64-native-tlv-test.py');owned=[]
    def factory(arch,mode):
        assert arch==UC_ARCH_ARM64 and mode==UC_MODE_ARM
        client=SharedClient(directory);machine=KernelCpu(client);owned.append((machine,client));return machine
    original_test.Uc=factory;stream=io.StringIO()
    try:
        result=unittest.TextTestRunner(stream=stream,verbosity=2).run(original_test.TLV('test_threads_templates_invalidation_and_all_register_banks'))
        assert result.wasSuccessful(),stream.getvalue()
    finally:
        for machine,client in owned:machine.close();client.close()
    # Populate the existing region cache before using the new file-map API.
    import tempfile,arm64_mach
    client=SharedClient(directory);machine=KernelCpu(client)
    try:
        arm64_mach.cache_mem_regions(machine);assert list(machine.mem_regions())==[]
        with tempfile.TemporaryFile() as file:
            file.write(bytes(8192));file.flush();machine.mem_map_private_file(0x400000,8192,3,file.fileno())
        assert list(machine.mem_regions())==list(machine.fresh_mem_regions())==[(0x400000,0x401fff,3)]
        machine.mem_protect(0x401000,4096,1);assert list(machine.mem_regions())==list(machine.fresh_mem_regions())
    finally:machine.close();client.close()
    return dict(passed=True,keys_off_and_pacga_reference_cases=len(names),case_names=names,native_pacga_helper_cases=128,original_native_tlv_regression=True,native_helper_cancellation=True,private_file_region_cache=True,original_device_opened=False,simulator_integrated=False,native_display_verified=False)

if __name__=='__main__':print(json.dumps(main(sys.argv[1],exercise)),flush=True)
