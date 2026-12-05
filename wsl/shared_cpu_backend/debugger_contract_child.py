"""Exercise the real worker, CPU clocks, Linux process stops and live retry."""
import importlib.util,json,os,signal,struct,subprocess,sys,time,types
from pathlib import Path

control=Path(sys.argv[1]);role=sys.argv[2] if len(sys.argv)>2 else 'controller'
cpu=control/'cpu';home=control/'home'
from shared_client import SharedClient
from native_cpu import NativeCpu,State
from native_worker import state_dict
import guest_clock

def write(name,value):
    path=home/name;temp=path.with_suffix('.tmp');temp.write_text(json.dumps(value));os.replace(temp,path)
def wait(name,timeout=12):
    deadline=time.monotonic()+timeout
    while not (home/name).exists():
        if time.monotonic()>deadline:raise AssertionError('Timed out waiting for '+name)
        time.sleep(.01)
    return json.loads((home/name).read_text())
def start(which):return subprocess.Popen([sys.executable,'-u',__file__,str(control),which])
def fresh_state(pc=0x4000):
    state=state_dict(State());state['pc']=pc;return state

if role=='heartbeat':
    for index in range(1000):write('heartbeat.json',dict(count=index));time.sleep(.01)
    sys.exit(0)

if role=='shutdown':
    client=SharedClient(cpu);ctx=client.op('create')['context']
    write('shutdown-ready.json',dict(pid=os.getpid(),context=ctx))
    while True:time.sleep(.01)

if role=='orphan':
    write('orphan-ready.json',dict(pid=os.getpid()))
    while True:time.sleep(.01)

if role=='late-peer':
    client=SharedClient(cpu);write('late-authenticated.json',dict(pid=os.getpid()))
    ctx=client.op('create')['context'];write('late-created.json',dict(context=ctx))
    while not (home/'late-done').exists():time.sleep(.01)
    client.op('destroy',ctx);client.close();sys.exit(0)

if role=='native-helper':
    from kernel_adapter import KernelCpu
    from unicorn import arm64_const as regs
    import arm64_pac
    client=SharedClient(cpu);machine=KernelCpu(client)
    machine.mem_map(0x4000,4096,5)
    # Clock trap; change X16; ordinary SVC to stop the fixture.
    machine.mem_write(0x4000,struct.pack('<III',0xd4001001,0xd2800010,0xd4001001))
    seen=[]
    def fallback(machine,number,user):
        pc=machine.reg_read(regs.UC_ARM64_REG_PC)
        if machine.reg_read(regs.UC_ARM64_REG_X16)==0xfffffffd:
            machine.reg_write(regs.UC_ARM64_REG_X0,guest_clock.monotonic_ns())
            machine.reg_write(regs.UC_ARM64_REG_PC,pc+4);seen.append('guest-clock')
        else:machine.emu_stop()
    assert arm64_pac.install_native_interrupt(machine,fallback)
    assert machine.native_pac_interrupt[0].native_clock==0
    def sample():
        machine.reg_write(regs.UC_ARM64_REG_X16,0xfffffffd)
        machine.emu_start(0x4000,0x400c)
        return machine.reg_read(regs.UC_ARM64_REG_X0)
    before=sample();write('helper-ready.json',dict(before=before))
    while not (home/'helper-go').exists():time.sleep(.01)
    after=sample();assert 0<after-before<200_000_000,(before,after)
    assert len(seen)>=2 # force-expired clock reads reached the real kernel facade.
    write('helper-done.json',dict(elapsed_guest_ns=after-before,fallbacks=len(seen)))
    machine.close();client.close();sys.exit(0)

if role=='cpu-fault':
    from kernel_adapter import KernelCpu
    from arm64_runner import Runner
    from arm64_live import LiveSession
    from unicorn import UC_HOOK_INTR,arm64_const as regs
    client=SharedClient(cpu);machine=KernelCpu(client)
    machine.mem_map(0x4000,4096,5);machine.mem_write(0x4000,struct.pack('<II',0xf9400020,0xd4001001))
    machine.reg_write(regs.UC_ARM64_REG_X1,0x8000)
    module_path=home/'arm64_fault_fixture.py'
    module_path.write_text('class Repair:\n    def handle(self,fault):return False\n')
    spec=importlib.util.spec_from_file_location('arm64_fault_fixture',module_path);module=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module;spec.loader.exec_module(module);repair=module.Repair();repair.machine=machine
    machine.fast_memory=repair
    machine.hook_add(UC_HOOK_INTR,lambda machine,number,user:machine.emu_stop())
    kernel=types.SimpleNamespace(machine=machine)
    runner=Runner(machine,None);runner.use_count=False
    runner.live=LiveSession(str(control/'live/fault'),lambda:dict(pc=machine.state['pc']),{},kernel)
    runner.run(0x4000,0x4008,dict(instructions=0),100,5_000_000)
    assert machine.reg_read(regs.UC_ARM64_REG_X0)==42
    assert machine.reg_read(regs.UC_ARM64_REG_X1)==0x8000
    write('cpu-fault-done.json',dict(value=42,pc=machine.state['pc'],stops=runner.live.stops))
    machine.close();client.close();sys.exit(0)

if role=='counter':
    client=SharedClient(cpu);ctx=client.op('create')['context']
    # ADD x0,x0,#1; B #-4. Real JIT execution, no guest service answers.
    client.map_code(ctx,0x4000,struct.pack('<II',0x91000400,0x17ffffff)+bytes(4088))
    state=fresh_state();child=start('heartbeat');end=guest_clock.monotonic()+.9
    write('counter-ready.json',dict(pid=os.getpid(),context=ctx,end=end))
    timer=None
    try:
        while not (home/'counter-stop').exists():
            result=client.execute_state(ctx,state,1000);state=result['state']
            if timer is None and guest_clock.monotonic()>=end:
                timer=dict(guest=guest_clock.monotonic(),host=time.monotonic(),count=state['x'][0]);write('timer-fired.json',timer)
            time.sleep(.003)
    finally:
        child.terminate();child.wait(timeout=5);client.op('destroy',ctx);client.close()
    write('counter-done.json',dict(count=state['x'][0]));sys.exit(0)

if role=='select':
    from arm64_host_wait import select_fds
    client=SharedClient(cpu);ctx=client.op('create')['context'];rd,wr=os.pipe()
    begin=guest_clock.monotonic();host=time.monotonic();write('select-ready.json',dict(pid=os.getpid(),begin=begin))
    try:
        ready=select_fds([rd],[],[],1.0)
        write('select-done.json',dict(guest=guest_clock.monotonic()-begin,host=time.monotonic()-host,ready=ready))
    finally:os.close(rd);os.close(wr);client.op('destroy',ctx);client.close()
    sys.exit(0)

if role=='pending':
    from arm64_live import LiveSession
    client=SharedClient(cpu);ctx=client.op('create')['context']
    client.map_code(ctx,0x4000,struct.pack('<I',0xd4001001)+bytes(4092))
    module_path=home/'arm64_debug_fixture.py'
    module_path.write_text('class Handler:\n    commits={}\n    def handle(self,request):\n        raise ValueError("Unsupported fixture request 421")\n')
    spec=importlib.util.spec_from_file_location('arm64_debug_fixture',module_path);module=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=module;spec.loader.exec_module(module);obj=module.Handler()
    kernel=types.SimpleNamespace(machine=types.SimpleNamespace(client=client));result={}
    live=LiveSession(str(control/'live/broker'),lambda:{'requestID':421},result,kernel)
    request=dict(id=421,payload=struct.pack('<Q',21))
    reply=live.run(lambda:obj.handle(request))
    # This models the kernel writing/enqueuing the retained message's reply.
    assert client.debug_clock.snapshot()[2], 'Guest resumed before reply commitment'
    write('reply-committed.json',dict(value=struct.unpack('<Q',reply)[0],commits=obj.commits,paused=True))
    client.execute_state(ctx,fresh_state(),10)
    assert not client.debug_clock.snapshot()[2]
    write('pending-done.json',dict(reloads=result['liveReloads']))
    client.op('destroy',ctx);client.close();sys.exit(0)

assert role=='controller'
admin=SharedClient(cpu,debugger=True);children=[];results={}
try:
    # Both Python and the real compiled CNTPCT path exclude a pause interval.
    descriptor=json.loads((cpu/'ready.json').read_text())['debugger_clock']
    with_native=NativeCpu(json.loads((control/'config.json').read_text())['library'])
    owner=guest_clock.ClockOwner();reader=guest_clock.ClockReader(owner.descriptor())
    with_native.attach_guest_clock(owner.fd);ctx=with_native.create()
    with_native.map(ctx,0x4000,struct.pack('<II',0xd53be020,0xd4001001)+bytes(4088),0)
    def cnt():
        state=State();state.pc=0x4000;with_native.set(ctx,state);return with_native.run(ctx,10).state.x[0]*16
    before=cnt();guest_before=reader.monotonic_ns();owner.pause();frozen=reader.monotonic_ns();wall=reader.time_ns()
    try:with_native.run(ctx,10)
    except RuntimeError as e:assert 'debugger-paused' in str(e)
    else:raise AssertionError('Direct CPU execution advanced during pause')
    time.sleep(.3);assert reader.monotonic_ns()==frozen and reader.time_ns()==wall
    owner.resume();after=cnt();assert 0<=after-before<100_000_000,(before,after)
    results['compiled_counter_excludes_pause_ns']=after-before
    with_native.destroy(ctx);with_native.close();reader.close();owner.close()

    children=[start('counter'),start('select')]
    counter=wait('counter-ready.json');wait('select-ready.json');wait('heartbeat.json')
    time.sleep(.12)
    paused=admin.op('debug_pause',reason='Contract: multi-process timer and JIT freeze')
    generation=paused['generation'];assert paused['paused'] and len(paused['stopped'])>=3,paused
    snapshot=admin.op('debug_snapshot');state1={row['context']:row['state'] for row in snapshot['contexts']}
    beat=wait('heartbeat.json');g1=admin.debug_clock.monotonic_ns();w1=admin.debug_clock.time_ns()
    time.sleep(1.2)
    assert admin.debug_clock.monotonic_ns()==g1 and admin.debug_clock.time_ns()==w1
    state2={row['context']:row['state'] for row in admin.op('debug_snapshot')['contexts']}
    assert state1==state2 and wait('heartbeat.json')==beat
    assert not (home/'timer-fired.json').exists() and not (home/'select-done.json').exists()
    try:admin.op('debug_resume',generation=generation-1)
    except RuntimeError as e:assert 'Stale' in str(e)
    else:raise AssertionError('Stale generation released pause')
    assert admin.op('debug_status')['paused']
    resumed_at=time.monotonic();admin.op('debug_resume',generation=generation)
    fired=wait('timer-fired.json');selected=wait('select-done.json')
    assert .35<fired['host']-resumed_at<1.0,fired
    assert .98<=selected['guest']<1.2 and selected['host']>=2.1,selected
    (home/'counter-stop').touch()
    for child in children:assert child.wait(timeout=5)==0
    children=[]
    results['whole_system_freeze']=dict(processes=len(paused['stopped']),registers_unchanged=True,heartbeat_unchanged=True,clock_unchanged=True,timer_remaining_seconds=fired['host']-resumed_at,select=selected)

    # Retain the actual failed call, install its real translator, and resume
    # without re-sending the Mach message or consuming any rights twice.
    child=start('pending');children=[child]
    stop=control/'live/broker/stop.json';deadline=time.monotonic()+10
    while not stop.exists():
        assert child.poll() is None
        assert time.monotonic()<deadline
        time.sleep(.01)
    status=admin.op('debug_status');assert status['paused'] and status['holder']==child.pid
    at=admin.debug_clock.monotonic_ns();time.sleep(.15);assert admin.debug_clock.monotonic_ns()==at
    (home/'arm64_debug_fixture.py').write_text('import struct\nclass Handler:\n    commits={}\n    def handle(self,request):\n        if request["id"]!=421 or len(request["payload"])!=8:raise ValueError("Bad request")\n        self.commits["count"]=self.commits.get("count",0)+1\n        return struct.pack("<Q",struct.unpack("<Q",request["payload"])[0]*2)\n')
    (control/'live/broker/go').touch()
    assert child.wait(timeout=10)==0
    committed=wait('reply-committed.json');assert committed==dict(value=42,commits={'count':1},paused=True),committed
    assert not admin.op('debug_status')['paused'];wait('pending-done.json');children=[]
    results['pending_request']=dict(committed,real_handler_reloaded=True,guest_resumed_after_commit=True)

    child=start('cpu-fault');children=[child]
    stop=control/'live/fault/stop.json';deadline=time.monotonic()+10
    while not stop.exists():
        assert child.poll() is None and time.monotonic()<deadline
        time.sleep(.01)
    report=json.loads(stop.read_text());assert report['pc']==0x4000,report
    assert admin.op('debug_status')['paused']
    (home/'arm64_fault_fixture.py').write_text('import struct\nclass Repair:\n    def handle(self,fault):\n        self.machine.mem_map(0x8000,4096,3)\n        self.machine.mem_write(0x8000,struct.pack("<Q",42))\n        return True\n')
    (control/'live/fault/go').touch();assert child.wait(timeout=10)==0;children=[]
    results['precise_cpu_fault_resume']=wait('cpu-fault-done.json')

    if os.environ.get('LUMENWING_PAC_LIBRARY') and Path(os.environ['LUMENWING_PAC_LIBRARY']).is_file():
        # The legacy PAC shim must not put host timestamps back into the guest.
        child=start('native-helper');children=[child];wait('helper-ready.json')
        paused=admin.op('debug_pause',reason='Contract: actual native PAC clock fallback')
        time.sleep(.35);(home/'helper-go').touch();admin.op('debug_resume',generation=paused['generation'])
        assert child.wait(timeout=5)==0
        results['native_helper_clock']=wait('helper-done.json');children=[]
    
    else:results['native_helper_clock']=dict(skipped='Pass --pac-library to include the optional native helper')

    # A normal host stop must release debugger stops before delivering TERM.
    from simulator_launcher_lifetime import normal_shutdown
    from guest_clock import birth
    child=subprocess.Popen([sys.executable,'-u',__file__,str(control),'shutdown'],start_new_session=True)
    children=[child];wait('shutdown-ready.json');pin=birth(child.pid)
    paused=admin.op('debug_pause',reason='Contract: normal cleanup while paused')
    receipt=normal_shutdown(child,pin,Path('/proc/sys/kernel/random/boot_id').read_text().strip(),home,control)
    assert child.returncode==-signal.SIGTERM and receipt['remaining_members']==[]
    assert not admin.op('debug_status')['paused'];children=[]
    results['normal_shutdown_while_paused']=True

    # A client admitted during a pause parks an unexecuted request. It must
    # resend the original request, never a previous error response packet.
    paused=admin.op('debug_pause',reason='Contract: unexecuted-operation parking')
    child=start('late-peer');children=[child];wait('late-authenticated.json');time.sleep(.1)
    assert admin.op('stats')['contexts']==0 and not (home/'late-created.json').exists()
    admin.op('debug_resume',generation=paused['generation']);wait('late-created.json')
    assert admin.op('stats')['contexts']==1
    (home/'late-done').touch();assert child.wait(timeout=5)==0;children=[]
    results['unexecuted_request_retried_once']=True

    # If a worker dies, TERM is queued before releasing its pinned orphaned
    # stops. Simulate the lost worker identity without killing any CPU worker.
    import secrets
    orphan_cpu=control/'orphan-cpu';orphan_cpu.mkdir(mode=0o700)
    departed=subprocess.Popen([sys.executable,'-c','pass']);departed_start=birth(departed.pid);departed.wait()
    dead_clock=dict(pid=departed.pid,start_ticks=departed_start,fd=7,abi=1,boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    (orphan_cpu/'ready.json').write_text(json.dumps(dict(debugger_clock=dead_clock)))
    orphan_env=dict(os.environ,LUMENWING_SHARED_CPU_DIR=str(orphan_cpu))
    child=subprocess.Popen([sys.executable,'-u',__file__,str(control),'orphan'],env=orphan_env,start_new_session=True)
    children=[child];wait('orphan-ready.json');pin=birth(child.pid)
    descriptor=os.pidfd_open(child.pid)
    try:signal.pidfd_send_signal(descriptor,signal.SIGSTOP)
    finally:os.close(descriptor)
    (orphan_cpu/'debugger-status.json').write_text(json.dumps(dict(clock=dead_clock,stopped=[dict(pid=child.pid,start_ticks=pin)])))
    receipt=normal_shutdown(child,pin,dead_clock['boot_id'],home,control)
    assert child.returncode==-signal.SIGTERM and receipt['remaining_members']==[];children=[]
    results['orphaned_debugger_shutdown']=True

    try:admin.op('create')
    except RuntimeError as e:assert 'cannot mutate' in str(e)
    else:raise AssertionError('Debugger role mutated a guest context')
    results['debugger_role_read_only']=True
    assert admin.op('stats')['contexts']==0
    (control/'debugger-contract-results.json').write_text(json.dumps(results,indent=2));print(json.dumps(results),flush=True)
finally:
    admin.op('debug_resume')
    for child in children:
        if child.poll() is None:child.terminate()
        child.wait(timeout=5)
    admin.close()
