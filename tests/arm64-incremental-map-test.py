"""Observable guest memory equivalence across map deltas and full topology rebuilds."""
import ctypes as c,gc,hashlib,json,os,random,struct,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import *
from unicorn import arm64_const as r
from unicorn.unicorn_py3.unicorn import uclib
from arm64_fast_memory import install

u=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
if os.environ.get('LUMENWING_CPU_PAGE_SIZE'):u.ctl_set_page_size(int(os.environ['LUMENWING_CPU_PAGE_SIZE']))
install(u);observed=[]
u.mem_map(0x1000,0x2000)
u.mem_write(0x1000,struct.pack('<4I',0xf9400020,0xd65f03c0,0xf9000020,0xd65f03c0))
count=uclib.uc_macrun_map_delta_count;count.argtypes=[c.c_void_p];count.restype=c.c_uint64
def execute(pc=0x1000,address=0,value=0):
    u.reg_write(r.UC_ARM64_REG_X0,value);u.reg_write(r.UC_ARM64_REG_X1,address);u.reg_write(r.UC_ARM64_REG_LR,0x2000)
    try:u.emu_start(pc,0x2000);result=('ok',u.reg_read(r.UC_ARM64_REG_X0))
    except UcError as error:result=('fault',error.errno)
    observed.append(result);return result
base=0x100000000;addresses=[base+i*0x10000 for i in range(513)]
for i,address in enumerate(addresses):
    u.mem_map(address,0x1000);u.mem_write(address,struct.pack('<Q',i+17))
    assert execute(address=address)==('ok',i+17)
randomizer=random.Random(904)
for _ in range(500):
    address=randomizer.choice(addresses);u.mem_unmap(address,0x1000)
    assert execute(address=address)[0]=='fault'
    u.mem_map(address,0x1000);value=randomizer.getrandbits(64);u.mem_write(address,struct.pack('<Q',value))
    assert execute(address=address)==('ok',value)
    u.mem_protect(address,0x1000,UC_PROT_READ)
    assert execute(0x1008,address,91)[0]=='fault'
    u.mem_protect(address,0x1000,UC_PROT_READ|UC_PROT_WRITE)
    assert execute(0x1008,address,92)==('ok',92)
    assert execute(address=address)==('ok',92)
# Split a wide radix leaf, preserving bytes and faults on both edges of the hole.
wide=0x200000000;u.mem_map(wide,0x1000000)
for offset in (0,0x1000,0x2000,0x3000,0xfff000):u.mem_write(wide+offset,struct.pack('<Q',offset+13))
u.mem_unmap(wide+0x2000,0x1000)
for offset in (0,0x1000,0x3000,0xfff000):assert execute(address=wide+offset)==('ok',offset+13)
assert execute(address=wide+0x2000)[0]=='fault'
u.mem_map(wide+0x2000,0x1000);assert execute(address=wide+0x2000)==('ok',0)
# Host-pointer storage remains genuinely shared and cannot survive an unmap.
host=c.create_string_buffer(4096);alias=0x300000000
u.mem_map_ptr(alias,4096,UC_PROT_READ|UC_PROT_WRITE,c.addressof(host))
c.memmove(host,struct.pack('<Q',0xabcdef),8);assert execute(address=alias)==('ok',0xabcdef)
assert execute(0x1008,alias,0x123456)==('ok',0x123456)
assert struct.unpack('<Q',host.raw[:8])[0]==0x123456
u.mem_unmap(alias,4096);del host;gc.collect();assert execute(address=alias)[0]=='fault'
# Section tombstones must be reclaimed before their bounded IOTLB index fills.
scratch=0x400000000
for i in range(5000):
    u.mem_map(scratch,4096);u.mem_write(scratch,struct.pack('<Q',i));assert execute(address=scratch)==('ok',i)
    u.mem_unmap(scratch,4096)
# Mapping inside an emulation callback keeps the original full transaction path.
u.mem_write(0x1020,struct.pack('<2I',0xd4001001,0xd65f03c0));nested_counts=[]
def interrupt(engine,number,user):
    before=count(u._uch);u.mem_map(scratch,4096);u.mem_unmap(scratch,4096)
    nested_counts.append((before,count(u._uch)))
hook=u.hook_add(UC_HOOK_INTR,interrupt);execute(0x1020);u.hook_del(hook)
assert nested_counts and all(a==b for a,b in nested_counts)
if os.environ.get('LUMENWING_FAST_MEMORY')!='1':
    io=0x600000000;before=count(u._uch);writes=[];storage=bytearray(4096)
    storage[:8]=struct.pack('<Q',0x9876)
    def read_io(engine,offset,size,user):return int.from_bytes(storage[offset:offset+size],'little')
    def write_io(engine,offset,size,value,user):
        writes.append((offset,size,value));storage[offset:offset+size]=value.to_bytes(size,'little')
    u.mmio_map(io,4096,read_io,None,write_io,None)
    assert execute(address=io)==('ok',0x9876)
    assert execute(0x1008,io,0x1234)==('ok',0x1234)
    assert sum(row[1] for row in writes)==8 and storage[:8]==struct.pack('<Q',0x1234)
    u.mem_unmap(io,4096);assert count(u._uch)==before
# Real memory snapshots retain their old view; deltas must decline while shared.
u.ctl(UC_CTL_CONTEXT_MODE,UC_CTL_IO_WRITE,c.c_int(UC_CTL_CONTEXT_CPU|UC_CTL_CONTEXT_MEMORY))
snapshot=u.context_save();before=count(u._uch)
u.mem_map(scratch,4096);u.mem_write(scratch,b'CHANGED!');u.mem_unmap(scratch,4096)
assert count(u._uch)==before
u.mem_write(addresses[0],struct.pack('<Q',0x555));u.context_restore(snapshot)
observed.append(('snapshot',bytes(u.mem_read(addresses[0],8)).hex()))
regions=list(u.mem_regions());observed.append(('regions',regions))
total=count(u._uch)
assert (total>1000) if os.environ.get('LUMENWING_INCREMENTAL_MAP')=='1' else (total==0)
print(json.dumps(dict(observations=len(observed),digest=hashlib.sha256(json.dumps(observed).encode()).hexdigest(),
    deltas=total,cpu_page_size=u.ctl_get_page_size(),fast_memory=os.environ.get('LUMENWING_FAST_MEMORY')=='1')))
