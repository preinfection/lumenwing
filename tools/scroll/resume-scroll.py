import json
import os
import sys
import time
from pathlib import Path
run=Path('/root/macrun-prof')/(sys.argv[1] if len(sys.argv)>1 else 'macrun-xcode-scroll-trace-9n4hx04e')
if os.environ.get('LUMENWING_RESUME_WAIT')=='1':
    while True:
        path=run/'input/input-log.jsonl'
        delivered=sum(json.loads(s).get('action')=='delivered' for s in path.read_text().splitlines()) if path.exists() else 0
        if delivered>=1801:break
        if (run/'trace.json').exists():raise RuntimeError('Source ended before resume test')
        time.sleep(1)
    print('Waiting through 30 seconds without additional input',flush=True)
    time.sleep(30)
manifest=json.loads((run/'capture/1-commit.json').read_text())
pid=manifest['source_epoch']
os.kill(pid,0)
before=json.loads((run/'capture/capture-format.json').read_text())['valid_count']
for index in range(24):
    event=dict(event='scroll-wheel',x=205,y=295,window=1,source_epoch=pid,
               source_token=manifest['source_token'],at=time.time(),lines=-3 if index<12 else 3)
    path=run/'input'/f'{time.time_ns()}.tmp'
    path.write_text(json.dumps(event));path.rename(path.with_suffix('.json'))
    time.sleep(.1)
time.sleep(4)
after=json.loads((run/'capture/capture-format.json').read_text())['valid_count']
result=dict(source_epoch=pid,before=before,after=after,additional_events=24,
            genuine_new_source_commits=after-before,after_idle_seconds=30 if os.environ.get('LUMENWING_RESUME_WAIT')=='1' else None)
(run/'second-scroll-receipt.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
