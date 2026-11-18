#!/usr/bin/env python3
"""arm64_progress: real names from the real cache, a whole progress.json from a real Unicorn guest, and no stop of a spinning guest.
Uses a small hand-written ARM64 loop, no window and no server. usage: arm64-progress-test.py (as root, for the cache)"""
import json,os,struct,sys,tempfile,time,types
HERE=os.path.dirname(os.path.abspath(__file__))
sys.path[:0]=['/root/macrun-tools/arm64-deps',os.path.join(HERE,'..','wsl')]
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_INTR
from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_X1,UC_ARM64_REG_FP,UC_ARM64_REG_SP,UC_ARM64_REG_PC
from dyld_cache import Cache
import arm64_progress
from arm64_runner import Runner
CACHE='/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e'
failures=[]
def check(label,ok,detail=''):
    print(('ok   ' if ok else 'FAIL ')+label+(' '+str(detail) if detail else ''))
    if not ok:failures.append(label)

# Names, against addresses r49's stop and the disassembly agree on.
with Cache(CACHE) as cache:
    sky=cache.image('/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/SkyLight')
    kit=cache.image('/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit')
    loader=types.SimpleNamespace(images=[sky,kit,types.SimpleNamespace(path='proxy')])
    symbols=arm64_progress.Symbols(loader)
    started=time.monotonic();first=symbols.name(0x182b2f7b0);took=time.monotonic()-started
    check('SkyLight name',first.get('name')=='__CGSTransactionCommitAsync+0x124' and first.get('image')=='SkyLight',first)
    check('first image loads quickly',took<5,f'{took:.2f}s')
    started=time.monotonic();again=symbols.name(0x182b2f7b0);check('a known address costs nothing',again is first and time.monotonic()-started<0.001)
    named=symbols.name(0x18ad686e8)
    check('AppKit name',named.get('name')=='-[NSWindow _doOrderWindow:]+0x3d0' and named.get('image')=='AppKit',named)
    check('an address in no image has no name',set(symbols.name(0x70001fa5e0))=={'address'})
    table=symbols.tables[id(kit)]
    print(f"     AppKit: {len(table.addresses)} code symbols, {(len(table.addresses)*12)//1024} KiB held")
    # Reporter on a real machine, spinning with no trap at all: x0 counts up to a limit, then svc, and a chain of frames on the stack.
    CODE=0x10000;STACK=0x20000
    SPIN=2_500_000_000
    program=struct.pack('<6I',0xd2800000,  # mov x0,#0
                        0x91000400,  # add x0,x0,#1
                        0xeb01001f,  # cmp x0,x1
                        0x54ffffc1,  # b.ne back to add
                        0xd4000001,  # svc 0
                        0xd503201f)  # nop, the sentinel
    machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
    machine.mem_map(CODE,0x1000);machine.mem_map(STACK,0x4000);machine.mem_write(CODE,program)
    # Frames: fp -> (parent, return address), two real names then the end.
    frame=STACK+0x1000;parent=STACK+0x1100
    machine.mem_write(frame,struct.pack('<QQ',parent,0x182b2f7b0));machine.mem_write(parent,struct.pack('<QQ',0,0x18ad686e8))
    machine.reg_write(UC_ARM64_REG_FP,frame);machine.reg_write(UC_ARM64_REG_SP,STACK+0x3000);machine.reg_write(UC_ARM64_REG_X1,SPIN)
    with tempfile.TemporaryDirectory() as folder:
        open(os.path.join(folder,'progress-on'),'w').close()
        live=types.SimpleNamespace(folder=folder,kernel=types.SimpleNamespace(current=types.SimpleNamespace(ident=7),events=[dict(kind='windowserver',id=30429)]),
                                   result=dict(windowServerRequests=[dict(id=30429,count=3),dict(id=30430,count=2)]),run=lambda call:call())
        bridge=types.SimpleNamespace(loader=loader,calls={},callbacks=types.SimpleNamespace(address=0),exit_code=None)
        runner=Runner(machine,bridge);runner.use_count=False;runner.live=live
        before=bytes(machine.mem_read(STACK,0x4000));seen=[]
        runner.progress_tick() # As the first defer would: turns reports on, and so turns slicing on.
        check('first report written',os.path.exists(os.path.join(folder,'progress.json')))
        def trap(uc,number,data):
            uc.reg_write(UC_ARM64_REG_PC,CODE+20) # svc reached: the spin finished. The nop next is the sentinel.
        machine.hook_add(UC_HOOK_INTR,trap)
        original=runner.progress_tick
        def counted():
            original();seen.append(json.load(open(os.path.join(folder,'progress.json'))))
        runner.progress_tick=counted
        state=dict(instructions=0)
        started=time.monotonic();runner.run(CODE,CODE+20,state,1<<62,600*1000000);spun=time.monotonic()-started
        print(f'     spun {spun:.1f}s, {len(seen)} reports while spinning')
        check('guest result right',machine.reg_read(UC_ARM64_REG_X0)==SPIN,machine.reg_read(UC_ARM64_REG_X0))
        check('guest memory untouched',bytes(machine.mem_read(STACK,0x4000))==before)
        check('no stop while spinning: resuming after an asynchronous stop is unsafe',spun<arm64_progress.INTERVAL or len(seen)<=1,f'{len(seen)} reports')
        runner.progress_tick=original;runner.progress_at=0.0;runner.progress_tick()
        report=json.load(open(os.path.join(folder,'progress.json')))
        check('report fields',report['thread']==7 and report['windowServerRequestCount']==5 and report['lastWindowServerRequest']==30429,report)
        check('frames named',[f.get('name') for f in report['frames']]==['__CGSTransactionCommitAsync+0x124','-[NSWindow _doOrderWindow:]+0x3d0'],report['frames'])
        check('no temporary left',not os.path.exists(os.path.join(folder,'progress.tmp')))
        check('no error file',not os.path.exists(os.path.join(folder,'progress-error.txt')))
        check('cost small',report['costMs']<200,report['costMs'])
        # r50: the loop reports as emu_start returns, then a callback wrapped while the report was due must not report again.
        once=Runner(machine,bridge);once.live=live;machine.emu_stop=machine.emu_stop;ran=[]
        once.progress_at=0.0;once.defer(lambda:ran.append(1))
        before_reports=None;once.progress_tick();before_reports=once.progress_reporter.reports;once.pending()
        check('one report for one due time',once.progress_reporter.reports==before_reports and ran==[1],once.progress_reporter.reports)
        # The time limit, with no per-call timeout: a spin with no traps must still stop, close to its limit, and not read as the guest finishing.
        machine.reg_write(UC_ARM64_REG_X0,0);machine.reg_write(UC_ARM64_REG_X1,1<<60)
        limited=Runner(machine,bridge);limited.use_count=False;limited.progress_at=float('inf')
        started=time.monotonic();limited.run(CODE+4,CODE+20,dict(instructions=0),1<<62,700000);took=time.monotonic()-started
        check('a spin stops at its time limit',0.65<took<1.5,f'{took:.2f}s')
        check('the watchdog ends with the run',limited.watchdog_pid is None)
        check('it stopped mid-spin',0<machine.reg_read(UC_ARM64_REG_X0)<1<<60,machine.reg_read(UC_ARM64_REG_X0))
        # Off by default.
        with tempfile.TemporaryDirectory() as other:
            live2=types.SimpleNamespace(folder=other,kernel=live.kernel,result={})
            quiet=Runner(machine,bridge);quiet.live=live2
            quiet.progress_tick()
            check('off without opting in',quiet.progress_at==float('inf') and not os.listdir(other))
        # A failure stays out of the run.
        broken=Runner(machine,bridge);broken.live=live;broken.progress_reporter=types.SimpleNamespace(report=lambda:1/0)
        broken.progress_tick()
        check('a failure stops reports, not the run',broken.progress_at==float('inf') and 'ZeroDivisionError' in open(os.path.join(folder,'progress-error.txt')).read())
sys.exit(1 if failures else 0)
