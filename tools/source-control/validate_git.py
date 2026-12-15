#!/usr/bin/env python3
"""Validate local Git workflows under Lumenwing with Xcode 27.2's own guest git.

Usage (WSL, root):  python3 tools/source-control/validate_git.py [--run-root DIR] [--only ID,...] [--list]

Every step is one guest run of Xcode's /Applications/.../Developer/usr/bin/git (tools/cli/run_tool.py, one CPU,
its own run folder), all in one new disposable guest home that holds a tiny Xcode project (fixture/ScmSample).
The same steps run with the host's git on a host copy: commit objects are deterministic (fixture identity in
the repository's own config, fixed dates), so the guest's commit ids must equal the reference's, and the host
git checks the repository the guest wrote (fsck, log). Nothing touches a global or system Git configuration,
a network remote or a credential: GIT_CONFIG_NOSYSTEM=1, GIT_CONFIG_GLOBAL names a file that never exists, and
every remote is a local path.

Results: <run root>/results.json and summary.md, with separate sections for command-line Git, the Xcode
Source Control services, and UI actions that this script does not verify. Exit 0 only if every required
step passed.
"""
import argparse,json,os,pathlib,re,shutil,subprocess,sys,tempfile,time

ROOT=pathlib.Path(__file__).resolve().parents[2]
FIXTURE=pathlib.Path(__file__).resolve().parent/'fixture'/'ScmSample'
XCODE='/root/macrun-apps/Xcode27_2/Xcode.app'
GIT=XCODE+'/Contents/Developer/usr/bin/git'
SC_FRAMEWORKS=XCODE+'/Contents/SharedFrameworks'
GUEST_DEV='/var/root/dev'
REPO=GUEST_DEV+'/ScmSample'
IDENTITY=('Lumenwing Fixture','fixture@lumenwing.invalid') # fixture only: written to the repository's own .git/config
# Never created: git reads a missing global file as empty. A real path inside the disposable home, so even a write could not leave it.
NO_GLOBAL='/var/root/.lumenwing-scm-no-global-gitconfig'
BASE_ENV={'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':NO_GLOBAL,'GIT_TERMINAL_PROMPT':'0','GIT_ADVICE':'0','LC_ALL':'C','TZ':'UTC'}

def date(minute):
    """A fixed commit date (no spaces: run_tool's guest environment is split on whitespace)."""
    return f'2026-12-12T10:{minute:02d}:00+0000'

def dated(minute):return {'GIT_AUTHOR_DATE':date(minute),'GIT_COMMITTER_DATE':date(minute)}

def edit_main(old,new):
    def apply(path):
        file=path/'ScmSample/main.swift';text=file.read_text()
        if old not in text:raise ValueError(f'fixture edit: {old!r} not in main.swift')
        file.write_text(text.replace(old,new,1))
    return apply

def write_file(relative,text):
    def apply(path):
        file=path/relative;file.parent.mkdir(parents=True,exist_ok=True);file.write_text(text)
    return apply

# A step: id, git arguments, guest working directory, extra environment, a host-side edit made first (in the guest home and
# the reference alike, standing in for the editor), expected exit code, and how its standard output is judged:
# 'reference' = equal to the host git's, 'nonempty', None = exit code only. checks: substrings stdout+stderr must hold.
def S(id,args,cwd=REPO,env=None,before=None,exit=0,compare='reference',checks=(),group='cli',reference_exit=None):
    return dict(id=id,args=list(args),cwd=cwd,env=dict(env or {}),before=before,exit=exit,compare=compare,checks=list(checks),
                group=group,reference_exit=exit if reference_exit is None else reference_exit)

STEPS=[
    S('version',['--version'],compare=None,checks=['Apple Git']),
    S('init',['init','-b','main'],compare=None,checks=['Initialized empty Git repository']),
    S('identity-name',['config','--local','user.name',IDENTITY[0]]),
    S('identity-email',['config','--local','user.email',IDENTITY[1]]),
    S('identity-check',['config','--show-origin','--get-regexp','^user\\.'],compare=None,checks=['file:.git/config','user.name '+IDENTITY[0]]),
    S('status-untracked',['status','--porcelain=v2','--branch','--untracked-files=all']),
    S('add-all',['add','-A']),
    S('status-staged',['status','--porcelain=v2','--branch']),
    S('diff-cached',['diff','--cached','--stat']),
    S('commit-initial',['commit','-q','-m','Initial ScmSample project'],env=dated(1)),
    # --date=raw: iso-strict prints UTC as Z from Git 2.45 and as +00:00 before, so the reference (host) git would differ by version alone.
    S('log-initial',['log','--format=%H %an <%ae> %ad %s','--date=raw']),
    S('diff-worktree',['diff'],before=edit_main('let greeting = "Hello"','let greeting = "Hi"')),
    S('status-modified',['status','--porcelain=v2','--branch']),
    S('commit-greeting',['commit','-q','-am','Change the greeting'],env=dated(2)),
    S('branch-create',['branch','feature']),
    S('branch-list',['branch','--list','-v','--no-abbrev']),
    S('switch-feature',['switch','feature'],compare=None,checks=["Switched to branch 'feature'"]),
    S('commit-feature',['commit','-q','-am','Name the subject'],env=dated(3),before=edit_main('let subject = "Lumenwing"','let subject = "Xcode on Lumenwing"')),
    S('switch-main',['checkout','main'],compare=None,checks=["Switched to branch 'main'"]),
    S('add-notes',['add','NOTES.md'],before=write_file('NOTES.md','# ScmSample\n\nSource-control fixture.\n')),
    S('commit-notes',['commit','-q','-m','Add notes'],env=dated(4)),
    S('diff-branches',['diff','main','feature']),
    S('merge-feature',['merge','--no-edit','feature'],env=dated(5),compare=None,checks=["Merge made by the 'ort' strategy."]),
    S('log-graph',['log','--graph','--format=%H %s','--all']),
    S('blame',['blame','--porcelain','ScmSample/main.swift']),
    # A deliberate conflict: both branches change the greeting line.
    S('switch-create-left',['switch','-c','left'],compare=None,checks=["Switched to a new branch 'left'"]),
    S('commit-left',['commit','-q','-am','Greet from the left'],env=dated(6),before=edit_main('let greeting = "Hi"','let greeting = "Hello from the left"')),
    S('switch-main-again',['switch','main'],compare=None),
    S('commit-right',['commit','-q','-am','Greet from the right'],env=dated(7),before=edit_main('let greeting = "Hi"','let greeting = "Hello from the right"')),
    S('merge-conflict',['merge','--no-edit','left'],env=dated(8),exit=1,compare=None,
      checks=['CONFLICT (content): Merge conflict in ScmSample/main.swift','Automatic merge failed']),
    S('status-conflict',['status','--porcelain=v2','--branch']),
    S('diff-conflict',['diff']),
    S('ls-unmerged',['ls-files','-u']),
    S('resolve-theirs',['checkout','--theirs','--','ScmSample/main.swift']),
    S('add-resolved',['add','ScmSample/main.swift']),
    S('commit-merge',['commit','--no-edit','-q'],env=dated(8)),
    S('status-clean',['status','--porcelain=v2','--branch']),
    S('log-final',['log','--graph','--format=%H %P %s','--all']),
    S('show-resolved',['show','HEAD:ScmSample/main.swift']),
    S('fsck',['fsck','--full','--strict'],compare=None),
    # Local clones: the hard-link fast path, then the pack protocol over a local path (git-upload-pack as a child).
    S('clone-local',['clone','ScmSample','ScmClone'],cwd=GUEST_DEV,compare=None,checks=["Cloning into 'ScmClone'"]),
    S('clone-log',['log','--format=%H %s'],cwd=GUEST_DEV+'/ScmClone'),
    S('clone-status',['status','--porcelain=v2','--branch'],cwd=GUEST_DEV+'/ScmClone'),
    S('clone-no-local',['clone','--no-local','ScmSample','ScmClonePack'],cwd=GUEST_DEV,compare=None,checks=["Cloning into 'ScmClonePack'"]),
    S('clone-pack-log',['log','--format=%H %s'],cwd=GUEST_DEV+'/ScmClonePack'),
    S('clone-pack-fsck',['fsck','--full','--strict'],cwd=GUEST_DEV+'/ScmClonePack',compare=None),
]

def guest_to_host(base,guest):
    """A guest path under /var/root in the disposable home (home/private/var/root/...) or the reference tree."""
    if not guest.startswith('/var/root'):raise ValueError(f'{guest} is outside the fixture home')
    return base/guest[len('/var/root'):].lstrip('/')

def copy_fixture(destination):
    """The fixture with LF line endings whatever the checkout did, as a Mac editor would have saved it."""
    for source in sorted(FIXTURE.rglob('*')):
        target=destination/source.relative_to(FIXTURE)
        if source.is_dir():target.mkdir(parents=True,exist_ok=True);continue
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(source.read_bytes().replace(b'\r\n',b'\n'))

def run_guest(args,step,home,runs,options):
    folder=runs/f"{step['index']:02d}-{step['id']}";folder.mkdir(parents=True)
    env_items=[f'{k}={v}' for k,v in {**BASE_ENV,**step['env']}.items()]
    for item in env_items:
        if any(c.isspace() for c in item):raise ValueError(f'guest environment item with whitespace: {item!r}')
    seconds=step.get('seconds') or options.seconds
    command=[sys.executable,str(ROOT/'tools/cli/run_tool.py'),'--home',str(home),'--run-directory',str(folder),'--cwd',step['cwd'],
             '--cores','1','--memory-gb',str(step.get('memory_gb') or options.memory_gb),'--seconds',str(seconds)]
    if step.get('launch_services'):command+=['--launch-services',','.join(step['launch_services'])]
    if options.backend_directory:command+=['--backend-directory',options.backend_directory]
    for root in options.extra_library_root:command+=['--extra-library-root',root]
    for item in env_items:command+=['--env',item]
    command+=['--',step.get('tool') or GIT,*args]
    env=dict(os.environ)
    if options.cython_dir:env['LUMENWING_CYTHON_DIR']=options.cython_dir
    env.setdefault('LUMENWING_DYNARMIC_KEEP','1')
    started=time.monotonic()
    with (folder/'wrapper.log').open('w') as log:
        code=subprocess.call(command,cwd=str(ROOT),env=env,stdout=log,stderr=subprocess.STDOUT,timeout=seconds+120)
    elapsed=time.monotonic()-started
    wrapper=(folder/'wrapper.log').read_text(errors='replace')
    traces=sorted(folder.glob('*/trace.json'))
    result=dict(runner=code,seconds=round(elapsed,2),runFolder=str(folder),stops=[l for l in wrapper.splitlines() if l.startswith('STOP ')])
    if traces:
        trace=json.loads(traces[0].read_text())
        result.update(trace=str(traces[0]),status=trace.get('status'),exitCode=trace.get('exitCode'),stdout=trace.get('stdout',''),
                      stderr=trace.get('stderr',''),error=trace.get('error'),children=[dict(path=c.get('path'),exitCode=c.get('exitCode'))
                      for c in trace.get('childProcesses') or []])
    else:
        result.update(exitCode=None,stdout='',stderr='',error='no trace.json (see wrapper.log)')
    for stop in sorted(folder.glob('*/live/*/stop.json')):
        try:result.setdefault('childStops',[]).append(dict(file=str(stop),error=json.loads(stop.read_text()).get('error')))
        except (OSError,ValueError):pass
    return result

def run_reference(args,step,tree):
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(BASE_ENV,HOME=str(tree),GIT_CONFIG_GLOBAL=str(tree/'.lumenwing-scm-no-global-gitconfig'),**step['env'])
    done=subprocess.run(['git',*args],cwd=str(guest_to_host(tree,step['cwd'])),env=env,capture_output=True,text=True,timeout=120)
    return dict(exitCode=done.returncode,stdout=done.stdout,stderr=done.stderr)

def judge(step,guest,reference):
    problems=[]
    if guest.get('exitCode')!=step['exit']:problems.append(f"exit {guest.get('exitCode')}, expected {step['exit']}")
    if reference is not None and reference['exitCode']!=step['reference_exit']:
        problems.append(f"reference git exit {reference['exitCode']}, expected {step['reference_exit']} (fixture plan error)")
    text=guest.get('stdout','')+guest.get('stderr','')
    for check in step['checks']:
        if check not in text:problems.append(f'missing {check!r}')
    if step['compare']=='reference' and reference is not None and guest.get('stdout','')!=reference['stdout']:
        problems.append('stdout differs from the reference git')
    if step['compare']=='nonempty' and not guest.get('stdout','').strip():problems.append('empty stdout')
    if guest.get('stops') or guest.get('childStops'):problems.append('stopped: '+'; '.join(s if isinstance(s,str) else s['error'] or '' for s in guest.get('stops',[])+guest.get('childStops',[])))
    return problems

def host_checks(home,reference):
    """The host's git reads what the guest wrote: object store integrity and the same history as the reference."""
    out=[]
    for name in ('ScmSample','ScmClone','ScmClonePack'):
        repo=guest_to_host(home,f'{GUEST_DEV}/{name}')
        if not (repo/'.git').is_dir():out.append(dict(id=f'host-fsck-{name}',ok=False,problems=['repository missing']));continue
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')};env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/nonexistent-lumenwing',HOME=str(home))
        # safe.directory: the guest home belongs to root, as this script runs; no configuration is written.
        fsck=subprocess.run(['git','-c','safe.directory=*','-C',str(repo),'fsck','--full','--strict'],env=env,capture_output=True,text=True)
        log=subprocess.run(['git','-c','safe.directory=*','-C',str(repo),'log','--all','--format=%H %P %s'],env=env,capture_output=True,text=True)
        ref=subprocess.run(['git','-C',str(guest_to_host(reference,f'{GUEST_DEV}/{name}')),'log','--all','--format=%H %P %s'],env=env,capture_output=True,text=True)
        problems=[]
        if fsck.returncode:problems.append('host fsck failed: '+(fsck.stdout+fsck.stderr)[-400:])
        if log.stdout!=ref.stdout or not log.stdout:problems.append('history differs from the reference')
        out.append(dict(id=f'host-check-{name}',ok=not problems,problems=problems,fsck=(fsck.stdout+fsck.stderr)[-400:],log=log.stdout))
    return out

def services_inventory():
    found=[]
    for framework in ('DVTSourceControl','XCSourceControl'):
        base=pathlib.Path(SC_FRAMEWORKS)/f'{framework}.framework/Versions/A'
        for bundle in sorted((base/'XPCServices').glob('*.xpc')):
            import plistlib
            info=plistlib.loads((bundle/'Contents/Info.plist').read_bytes())
            executable=bundle/'Contents/MacOS'/info['CFBundleExecutable']
            found.append(dict(framework=framework,bundle=bundle.name,identifier=info.get('CFBundleIdentifier'),executable=str(executable),
                              exists=executable.is_file(),xpcService=info.get('XPCService')))
        agent=base/'Resources/com.apple.dt.Xcode.sourcecontrol.AuthenticationAgent'
        if agent.is_file():found.append(dict(framework=framework,bundle=agent.name,identifier=agent.name,executable=str(agent),exists=True,xpcService=None))
    return found

UNVERIFIED_UI=[
    'Integrate > New Git Repository / Source Control navigator (IDESourceControlUI): needs the live Xcode window, which this run does not touch',
    'Commit sheet, staging checkboxes and the change bar in the editor gutter',
    'Branch create/switch/merge from the Source Control navigator, and its conflict resolution editor',
    'Blame/Authors view (SourceControlFileHistoryInspector) and the history inspector',
    'Clone window (IDESourceControlCloneWindow): local clone only would be in scope; network hosting accounts are excluded',
]

def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--run-root',type=pathlib.Path,help='new folder for this validation (default: a unique /root/macrun-prof/scm-validate-*)')
    p.add_argument('--only',help='comma-separated step ids (later steps may need earlier ones)')
    p.add_argument('--list',action='store_true')
    p.add_argument('--seconds',type=int,default=300)
    p.add_argument('--memory-gb',type=float,default=2)
    p.add_argument('--backend-directory',default=os.environ.get('LUMENWING_SCM_BACKEND','/root/macrun-prof/offline-dynarmic-lsd-fetch-20261208'))
    # git runs a transport command with quotes in it (git-upload-pack '<path>', for every clone) through /bin/sh -c, as on a Mac, so the guest
    # needs a macOS /bin/sh. Xcode's own roots have none; this root holds the real macOS /bin (sh, bash, zsh). Give --no-default-bin-root to leave it out.
    p.add_argument('--extra-library-root',action='append',default=[])
    p.add_argument('--bin-root',default=os.environ.get('LUMENWING_SCM_BIN_ROOT','/root/macrun-prof/gui-tools-1212-b'),help='a root whose bin/sh is macOS /bin/sh')
    p.add_argument('--no-default-bin-root',action='store_true')
    p.add_argument('--cython-dir',default=os.environ.get('LUMENWING_CYTHON_DIR'))
    p.add_argument('--keep-going',action='store_true',help='run later steps after a failure')
    a=p.parse_args()
    for index,step in enumerate(STEPS,1):step['index']=index
    if a.list:
        for step in STEPS:print(f"{step['index']:02d} {step['id']:<20} git {' '.join(step['args'])}  (cwd {step['cwd']})")
        return 0
    if a.backend_directory and not pathlib.Path(a.backend_directory).is_dir():a.backend_directory=None
    if not a.no_default_bin_root:
        if not (pathlib.Path(a.bin_root)/'bin/sh').is_file():raise SystemExit(f'{a.bin_root}/bin/sh is missing: give --bin-root (a root with macOS /bin/sh) or --no-default-bin-root')
        a.extra_library_root.append(a.bin_root)
    run_root=a.run_root or pathlib.Path(tempfile.mkdtemp(prefix=time.strftime('scm-validate-%Y%m%d-%H%M%S-'),dir='/root/macrun-prof'))
    run_root.mkdir(parents=True,exist_ok=True)
    if any(run_root.iterdir()):raise SystemExit(f'{run_root} is not empty: each validation needs its own folder')
    home=run_root/'home';reference=run_root/'reference';runs=run_root/'runs'
    guest_root=home/'private/var/root'
    for tree in (guest_root,reference):copy_fixture(guest_to_host(tree,REPO))
    print(run_root,flush=True)
    selected=set(a.only.split(',')) if a.only else None
    results=[];failed=False
    for step in STEPS:
        if selected is not None and step['id'] not in selected:continue
        if failed and not a.keep_going:results.append(dict(id=step['id'],group=step['group'],ok=False,skipped=True));continue
        if step['before']:
            for tree in (guest_root,reference):step['before'](guest_to_host(tree,REPO))
        ref=run_reference(step['args'],step,reference)
        guest=run_guest(step['args'],step,home,runs,a)
        problems=judge(step,guest,ref)
        record=dict(id=step['id'],group=step['group'],command='git '+' '.join(step['args']),cwd=step['cwd'],ok=not problems,problems=problems,
                    guest=guest,reference=ref)
        results.append(record);failed=failed or bool(problems)
        print(f"{'PASS' if not problems else 'FAIL'} {step['index']:02d} {step['id']:<20} {guest.get('seconds')}s  {'; '.join(problems)}",flush=True)
    host=host_checks(guest_root,reference) if not selected else []
    for check in host:print(f"{'PASS' if check['ok'] else 'FAIL'} {check['id']}  {'; '.join(check['problems'])}",flush=True)
    services=services_inventory()
    summary=dict(runRoot=str(run_root),git=GIT,extraLibraryRoots=a.extra_library_root,tree=str(ROOT),cli=results,hostChecks=host,services=dict(inventory=services),unverifiedUI=UNVERIFIED_UI,
                 passed=sum(r['ok'] for r in results),failed=sum(not r['ok'] for r in results))
    (run_root/'results.json').write_text(json.dumps(summary,indent=1))
    lines=[f'# Lumenwing source-control validation\n',f'Run root: `{run_root}`  \nGit: `{GIT}`\n','## Command-line Git\n','| step | command | result | seconds |','|---|---|---|---|']
    for r in results:lines.append(f"| {r['id']} | `{r.get('command','')}` | {'pass' if r['ok'] else ('skipped' if r.get('skipped') else 'FAIL: '+'; '.join(r['problems']))} | {r.get('guest',{}).get('seconds','')} |")
    lines+=['\n## Host checks of the guest-written repositories\n']+[f"- {c['id']}: {'pass' if c['ok'] else 'FAIL: '+'; '.join(c['problems'])}" for c in host]
    lines+=['\n## Xcode Source Control services (installed)\n']+[f"- {s['identifier']} ({s['framework']}): {'present' if s['exists'] else 'MISSING'}" for s in services]
    lines+=['\n## UI actions not verified by this script\n']+[f'- {u}' for u in UNVERIFIED_UI]
    (run_root/'summary.md').write_text('\n'.join(lines)+'\n')
    ok=all(r['ok'] for r in results) and all(c['ok'] for c in host)
    print(f"{summary['passed']} passed, {summary['failed']} failed; results: {run_root/'results.json'}",flush=True)
    return 0 if ok else 1

if __name__=='__main__':raise SystemExit(main())
