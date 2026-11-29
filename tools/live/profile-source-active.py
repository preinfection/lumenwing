"""Profile only six seconds of real Xcode scrolling, excluding app startup."""
import cProfile,json,os,runpy,sys,time
from pathlib import Path
sys.path.insert(0,'/mnt/c/Users/ekfb2/projects/macrun/wsl')
import arm64_ipc
profiler=cProfile.Profile();original=arm64_ipc.IPCKernel.__init__;observed=0;started=None;ended=None
def initialize(kernel,*args,**kwargs):
    original(kernel,*args,**kwargs);record=kernel.record
    def profiled_record(event):
        global observed,started,ended
        record(event)
        if event.get('kind')=='input' and event.get('action')=='delivered' and event.get('event')=='scroll-wheel':
            observed+=1
            if observed==2:started=time.monotonic();profiler.enable()
        if started is not None and ended is None and time.monotonic()-started>=6:
            profiler.disable();ended=time.monotonic()
            profiler.dump_stats(os.environ['LUMENWING_SOURCE_PROFILE_OUT'])
    kernel.record=profiled_record
arm64_ipc.IPCKernel.__init__=initialize
try:
    sys.argv[0]='/mnt/c/Users/ekfb2/projects/macrun/wsl/arm64-experiment.py'
    runpy.run_path(sys.argv[0],run_name='__main__')
finally:
    profiler.disable();profiler.dump_stats(os.environ['LUMENWING_SOURCE_PROFILE_OUT'])
    Path(os.environ['LUMENWING_SOURCE_PROFILE_OUT']+'.json').write_text(json.dumps(dict(
        started=started,finished=ended,delivered_wheel_events=observed,live_source=True,
        timings_profiled=True,sustained_60_fps_verified=False),indent=2))
