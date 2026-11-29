"""Executable host-page collisions, eviction, reuse and permission changes."""
import ctypes as c,hashlib,json,os,random,struct,time
from unicorn import Uc,UcError,UC_ARCH_ARM64,UC_MODE_ARM,UC_PROT_ALL,UC_PROT_READ,UC_PROT_WRITE
from unicorn import arm64_const as r

# Choose real host pointers that collide even in the larger cache. All storage
# remains owned until the engine closes; no pointer ordering is assumed.
storage=c.create_string_buffer(40*1024*1024)
base=(c.addressof(storage)+4095)&~4095
buckets={}
for page in range(8192):
    pointer=base+4096*page
    slot=((pointer>>12)^(pointer>>22)^(pointer>>32))&1023
    buckets.setdefault(slot,[]).append(pointer)
selected=[pointer for group in [v for v in buckets.values() if len(v)>=8][:128] for pointer in group[:8]]
assert len(selected)==1024
u=Uc(UC_ARCH_ARM64,UC_MODE_ARM);guest=0x100000000;stop=0x200000000
if os.environ.get('LUMENWING_CPU_PAGE_SIZE'):u.ctl_set_page_size(int(os.environ['LUMENWING_CPU_PAGE_SIZE']))
for index,pointer in enumerate(selected):
    c.memmove(pointer,struct.pack('<2I',0xd2800000|((index+1)<<5),0xd65f03c0),8)
    u.mem_map_ptr(guest+index*8192,4096,UC_PROT_ALL,pointer)
observations=[];order=list(range(len(selected)));randomizer=random.Random(1987)
def execute(index):
    u.reg_write(r.UC_ARM64_REG_LR,stop)
    u.emu_start(guest+index*8192,stop)
    value=u.reg_read(r.UC_ARM64_REG_X0);observations.append(value);return value
started=time.monotonic()
for _ in range(4):
    randomizer.shuffle(order)
    for index in order:assert execute(index)==index+1
for index in order[:100]:
    address=guest+index*8192
    u.mem_unmap(address,4096)
    # Reuse the same guest range with distinct, owned host storage and code.
    pointer=base+4096*(8192+index)
    c.memmove(pointer,struct.pack('<2I',0xd2800000|((index+9000)<<5),0xd65f03c0),8)
    u.mem_map_ptr(address,4096,UC_PROT_ALL,pointer)
    assert execute(index)==index+9000
    u.mem_protect(address,4096,UC_PROT_READ|UC_PROT_WRITE)
    try:execute(index)
    except UcError:observations.append('execute denied')
    else:raise AssertionError('cached host code bypassed execute protection')
    u.mem_protect(address,4096,UC_PROT_ALL)
    assert execute(index)==index+9000
# An overlapping host alias must invalidate relevant cached translations,
# while the host allocation remains alive after either mapping is removed.
index=order[150];alias=guest+len(selected)*8192
u.mem_map_ptr(alias,4096,UC_PROT_ALL,selected[index])
u.reg_write(r.UC_ARM64_REG_LR,stop);u.emu_start(alias,stop)
observations.append(u.reg_read(r.UC_ARM64_REG_X0));assert observations[-1]==index+1
u.mem_unmap(guest+index*8192,4096)
u.reg_write(r.UC_ARM64_REG_LR,stop);u.emu_start(alias,stop)
observations.append(u.reg_read(r.UC_ARM64_REG_X0));assert observations[-1]==index+1
u.mem_unmap(alias,4096)
print(json.dumps(dict(regions=len(selected),observations=len(observations),
    cpu_page_size=u.ctl_get_page_size(),
    digest=hashlib.sha256(json.dumps(observations).encode()).hexdigest(),seconds=time.monotonic()-started,
    live_fps_evidence=False)))
