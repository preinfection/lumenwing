#!/usr/bin/env python3
"""Launch one native app and report observed readiness, never just process existence."""
import json, os, plistlib, re, subprocess, sys, time
from pathlib import Path

def emit(state, **details):
    print(json.dumps(dict(state=state, **details)), flush=True)

def app_info(name):
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', name):
        raise ValueError('Invalid installed app name')
    apps=list((Path('/root/macrun-apps')/name).glob('*.app'))
    if len(apps)!=1: raise ValueError('Expected exactly one installed .app')
    with (apps[0]/'Contents/Info.plist').open('rb') as f: info=plistlib.load(f)
    return apps[0], info['CFBundleExecutable']

def visible_windows(executable):
    env=dict(os.environ, DISPLAY=':0')
    result=subprocess.run(['xwininfo','-root','-tree'],env=env,capture_output=True,text=True,timeout=3)
    windows=[]
    for line in result.stdout.splitlines():
        m=re.search(r'^\s*(0x[0-9a-f]+).*\("([^"]*)" "([^"]*)"\)',line)
        if not m or executable.casefold() not in [m[2].casefold(),m[3].casefold()]: continue
        stat=subprocess.run(['xwininfo','-id',m[1]],env=env,capture_output=True,text=True,timeout=3)
        if 'Map State: IsViewable' in stat.stdout: windows.append(m[1])
    return windows

def main():
    name=sys.argv[1]; app,executable=app_info(name)
    existing=visible_windows(executable)
    if existing:
        emit('ready',existing=True,windows=existing); return 0
    # A stopped server is a specific health error. Do not reset other apps.
    ids=subprocess.run(['pgrep','-x','darlingserver'],capture_output=True,text=True).stdout.split()
    for pid in ids:
        status=Path('/proc')/pid/'status'
        if status.exists() and re.search(r'^State:\s+[Tt]',status.read_text(),re.M):
            emit('failed',error='The translation layer is paused. Close native apps and restart the layer.'); return 1
    child=subprocess.Popen(['bash','/root/run-mac-app.sh',name,'0'],stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    emit('starting',pid=child.pid)
    deadline=time.monotonic()+max(1,min(120,float(os.environ.get('LUMENWING_READY_TIMEOUT','20'))))
    while time.monotonic()<deadline:
        rc=child.poll()
        if rc is not None:
            emit('failed',error='The app exited before a window or status item appeared.',exitCode=rc); return 1
        windows=visible_windows(executable)
        if windows:
            emit('ready',pid=child.pid,windows=windows); return 0
        time.sleep(0.25)
    emit('failed',error='The app is running, but no visible window or status item appeared before the startup deadline.',pid=child.pid)
    return 1

if __name__=='__main__':
    try: sys.exit(main())
    except Exception as exc:
        emit('failed',error=str(exc)); sys.exit(1)
