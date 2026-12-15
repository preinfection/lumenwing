"""Inspect saved simulator or Xcode logs; never start, resume or signal a run."""
import argparse
import collections
import json
from pathlib import Path
import re


def classify_error(error):
    if (re.match(r'Signal \d+ from outside this process',error)
            or 'this is a measurement limit, not a guest failure' in error
            or error.startswith(('Run time budget ended','Wall-clock limit'))):
        return 'external_stop_or_limit'
    if re.match(r'killed by signal \d+ from pid \d+',error):return 'native_kill_request'
    if error.startswith('Guest called abort'):return 'native_abort'
    if 'not implemented' in error or error.startswith('Unsupported '):return 'unsupported_emulation'
    return 'other_failure'


def inspect_saved_run(path):
    path=Path(path).resolve(strict=True)
    warnings=[]
    def read_json(file):
        try:return json.loads(file.read_text())
        except (OSError,UnicodeError,ValueError) as error:
            warnings.append({'artifact':str(file),'problem':type(error).__name__})
            return None
    metadata={}
    if (path/'trial.json').is_file():
        metadata=read_json(path/'trial.json') or {}
        runs=list(path.glob('ios-standalone-*'))
        if len(runs)!=1:raise ValueError('Trial must contain exactly one standalone run')
        run=runs[0]
    else:run=path
    if not (run/'live').is_dir():raise ValueError('Run has no saved live diagnostics directory')
    state='unknown';members=[]
    if metadata.get('cgroup'):
        group=Path(metadata['cgroup'])/'cgroup.procs'
        try:members=group.read_text().split()
        except FileNotFoundError:state='stopped'
        except OSError as error:warnings.append({'artifact':str(group),'problem':type(error).__name__})
        else:state='running' if str(metadata.get('launcher')) in members else 'stopped'
    def process_name(pid,fallback='?'):
        try:return Path((run/'procs'/str(pid)).read_text().strip()).name
        except OSError:return Path(fallback).name
    root_result=None
    if (run/'trace.json').is_file():
        trace=read_json(run/'trace.json')
        if isinstance(trace,dict):
            root_result={key:trace.get(key) for key in ('status','exitCode','error')}
            if root_result['error']:root_result['category']=classify_error(str(root_result['error']))
    failures=[];stops=[]
    for report in sorted((run/'live').rglob('child-report.json')):
        data=read_json(report)
        if not isinstance(data,dict) or not data.get('error'):continue
        pid=report.parent.name.removeprefix('child-');error=str(data['error'])
        failures.append({'pid':pid,'image':process_name(pid,data.get('path') or '?'),
                         'category':classify_error(error),'error':error[:4000],
                         'artifact':str(report)})
    for stop in sorted((run/'live').rglob('stop.json')):
        data=read_json(stop)
        if not isinstance(data,dict):continue
        reload_file=stop.parent/'reload.json'
        reload=read_json(reload_file) if reload_file.is_file() else None
        resumed=(isinstance(reload,dict) and type(data.get('stop')) is int
                 and type(reload.get('stop')) is int and reload['stop']>=data['stop']
                 and not reload.get('failed'))
        pid=str(data.get('hostPid') or stop.parent.name.removeprefix('child-'))
        stops.append({'pid':pid,'image':process_name(pid),'error':data.get('error'),
                      'resumed':resumed,'artifact':str(stop)})
    services=[]
    relevant={'chronod','PosterBoard','iconservicesagent','SpringBoard',
              'CalendarWidgetExtension','GeneralMapsWidget','PhotosReliveWidget','ContextService'}
    for record in sorted((run/'procs').glob('[0-9]*')):
        image=process_name(record.name)
        if image not in relevant:continue
        folder=next((run/'live').rglob('child-'+record.name),None)
        if folder is None:continue
        log=folder/'guest-watch.txt'
        if not log.is_file():continue
        counts=collections.Counter();events=collections.deque(maxlen=12)
        widget_sessions={};first_time=None;last_time=None
        with log.open(errors='replace') as stream:
            for line in stream:
                stamp=re.match(r'\d{2}:\d{2}:\d{2}',line)
                if stamp:
                    last_time=stamp.group()
                    if first_time is None:first_time=last_time
                if image=='chronod' and 'getAllDescriptors' in line:
                    for widget in ('CalendarWidgetExtension','GeneralMapsWidget','PhotosReliveWidget'):
                        if widget in line:
                            widget_sessions.setdefault(widget,collections.deque(maxlen=12)).append(line.rstrip()[:1800])
                if 'watchdog fired. Cancelling session' in line:counts['descriptor_watchdog_cancellations']+=1
                if 'WATCHDOG EXPIRED' in line:counts['outer_watchdog_expirations']+=1
                if 'failed to create cache directory' in line:counts['cache_directory_errors']+=1
                if 'PBFLockScreenColorConfigurationCache: wrote %lu configurations' in line:counts['color_cache_writes']+=1
                if 'Startup transition completed' in line:counts['startup_transitions_logged']+=1
                if 'END PosterBoard descriptor filesystem copy:' in line:
                    if 'x0=0x1 ' in line:counts['descriptor_copy_successes']+=1
                    elif 'x0=0x0 ' in line:counts['descriptor_copy_failures']+=1
                if any(term in line for term in ('getAllDescriptors','WATCHDOG EXPIRED','main [Widget',
                                                'WidgetHost -','Startup transition completed',
                                                'END PosterBoard descriptor filesystem copy:')):
                    events.append(line.rstrip()[:1800])
        services.append({'pid':record.name,'image':image,'first_log_time':first_time,'last_log_time':last_time,
                         'counts':dict(counts),'events':list(events),
                         'widget_sessions':{name:list(rows) for name,rows in widget_sessions.items()}})
    return {'run':str(run),'state':state,'cgroup_member_count':len(members),
            'root_result':root_result,
            'failure_counts':dict(collections.Counter(item['category'] for item in failures)),
            'failures':failures,'diagnostic_stops':stops,'services':services,'warnings':warnings,
            'visual_verification':'Not established by log inspection'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',type=Path)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    try:report=inspect_saved_run(args.run)
    except (OSError,ValueError) as error:parser.error(str(error))
    encoded=json.dumps(report,indent=2)+'\n'
    if args.output:args.output.write_text(encoded)
    else:print(encoded,end='')


if __name__=='__main__':main()
