import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


repo = Path(__file__).resolve().parents[2]  # this Lumenwing checkout (was the old macrun tree)
# LUMENWING_INTERACTIVE=1: no scripted input; Xcode runs until it exits or LUMENWING_XCODE_SECONDS pass, for a person at the window.
# LUMENWING_XCODE_ARGS: extra launch arguments for Xcode, e.g. "-AppleInterfaceStyle Dark" (argument-domain defaults; no saved preferences needed).
interactive = os.environ.get("LUMENWING_INTERACTIVE") == "1"
seconds = int(os.environ.get("LUMENWING_XCODE_SECONDS", "3600" if interactive else "660"))
tools = Path("/root/macrun-tools")
run = Path(tempfile.mkdtemp(prefix="macrun-xcode-scroll-trace-", dir="/root/macrun-prof"))
warmup = int(os.environ.get("LUMENWING_SCROLL_WARMUP", "0"))
drag = os.environ.get("LUMENWING_SCROLL_DRAG") == "1"
legacy = os.environ.get("LUMENWING_SCROLL_LEGACY") == "1"
positive = os.environ.get("LUMENWING_SCROLL_POSITIVE") == "1"
trace_input = os.environ.get("LUMENWING_SCROLL_TRACE", "1") != "0"
input_rate = float(os.environ.get("LUMENWING_SCROLL_RATE", "12.5"))
event_count = int(os.environ.get("LUMENWING_SCROLL_EVENTS", "120"))
print(run, flush=True)
for name in ("input", "live"):
    (run / name).mkdir()
env = dict(os.environ)
if env.get("LUMENWING_NATIVE_TOOLS") == "1" and env.pop("LUMENWING_RECORD_NATIVE_JOBS", "") == "1":
    env.setdefault("LUMENWING_NATIVE_TOOLS_LOG", str(run / "native-tools.jsonl"))
if env.pop("LUMENWING_RECORD_CHILD_JOBS", "") == "1":
    env.setdefault("LUMENWING_TOOL_RUN_LOG", str(run / "tool-runs.jsonl"))
if env.pop("LUMENWING_RECORD_BOOT", "") == "1":
    env["LUMENWING_BOOT_PHASES"] = str(run / "boot-phases.jsonl")
if env.pop("LUMENWING_RECORD_LAUNCH", "") == "1":
    env["LUMENWING_EXEC_TIMING"] = str(run / "exec-timing.jsonl")
if env.pop("LUMENWING_SPAWN_AUDIT", "") == "1":
    audit = run / "spawn-audit"
    try:
        audit.mkdir(mode=0o700)
    except OSError:
        env.pop("LUMENWING_SPAWN_AUDIT_DIR", None)
    else:
        env["LUMENWING_SPAWN_AUDIT_DIR"] = str(audit)
for key in ("LUMENWING_EXTRA_ROOT", "LUMENWING_CHECKPOINT", "LUMENWING_WRITABLE_ROOT_SHARED",
            "LUMENWING_SCOUT", "LUMENWING_GUEST_ARGS"):
    env.pop(key, None)
env.update(LUMENWING_WRITABLE_ROOT=str(run / "home"), LUMENWING_CA_CAPTURE_DIR=str(run / "capture"),
           LUMENWING_LIVE_DIR=str(run / "live"), LUMENWING_PROGRESS=os.environ.get('LUMENWING_SOURCE_PROGRESS','1'), LUMENWING_INPUT_DIR=str(run / "input"))
if interactive:
    # A person's Xcode starts helpers (after first-launch setup it posix_spawns, measured 2026-12-06: Darwin syscall 244 stopped it) and builds
    # run compilers: child processes on, as tools/cli/run_tool.py runs them (real forked host processes, code signing checks, launchd log).
    (run / "procs").mkdir()
    env.update(LUMENWING_SPAWN_CHILDREN="1", LUMENWING_CODESIGN="1", LUMENWING_PROC_REGISTRY=str(run / "procs"),
               LUMENWING_CHILD_WATCH=str(run / "live"), LUMENWING_LAUNCHD_LOG=str(run / "launchd.jsonl"),
               LUMENWING_GUEST_CWD='/private/var/root')
if os.environ.get("LUMENWING_TRACK_SHARED_CA") == "1":
    env["LUMENWING_TRACK_SHARED_CA"] = "1"
if os.environ.get("LUMENWING_SLICE_NS"):
    env["LUMENWING_SLICE_NS"] = os.environ["LUMENWING_SLICE_NS"]
if legacy:
    env["LUMENWING_GUEST_ARGS"] = "-NSScrollViewUseLegacyScrolling YES"
if os.environ.get("LUMENWING_SCROLL_IMMEDIATE") == "1":
    env["LUMENWING_GUEST_ARGS"] = env.get("LUMENWING_GUEST_ARGS", "") + " -NSScrollAnimationEnabled NO"
if os.environ.get("LUMENWING_XCODE_ARGS"):
    env["LUMENWING_GUEST_ARGS"] = (env.get("LUMENWING_GUEST_ARGS", "") + " " + os.environ["LUMENWING_XCODE_ARGS"]).strip()
# Keep local panels by default. When the launch explicitly admits the AppKit
# service, also ask Xcode to use it. Preserve explicit argument overrides.
if "NSUseRemoteSavePanel" not in env.get("LUMENWING_GUEST_ARGS", ""):
    remote = "com.apple.appkit.xpc.openAndSavePanelService" in env.get("LUMENWING_LAUNCH_SERVICES", "").split(",")
    mode = "YES" if remote else "NO"
    env["LUMENWING_GUEST_ARGS"] = (env.get("LUMENWING_GUEST_ARGS", "") + " -NSUseRemoteSavePanel " + mode).strip()
command = [sys.executable, "-u", os.environ.get("LUMENWING_SOURCE_PROFILE_SCRIPT", str(repo / "wsl/arm64-experiment.py")),
           "/root/macrun-apps/Xcode27_2/Xcode.app/Contents/MacOS/Xcode", "--native-runtime",
           "--host-bridge", "--unsigned-pac", "--memory-mb", "4096", "--wall-seconds", str(seconds),
           "--timeout-us", str(seconds * 1000000), "--shared-cache",
           str(tools / "runtime-assets/dyld-cache/dyld_shared_cache_arm64e"),
           "--trace", str(run / "trace.json")]
# Lumenwing's own system preferences for this run, generated here (nothing of Apple's is shipped), first in the guest's view of /:
#  LUMENWING_XCODE_ACCEPT_LICENSE=1 (the person accepted Apple's Xcode licence): /Library/Preferences/com.apple.dt.Xcode.plist records it,
#    with the licence ID and version read from this Xcode (Contents/Resources/LicenseInfo.plist, Info.plist), as Xcode's Agree would.
#    On a Mac, Agree asks the system for administrator approval; Lumenwing has no stand-in for that service yet, so Agree stalls.
#  LUMENWING_XCODE_APPEARANCE=Dark|Light: /Library/Preferences/.GlobalPreferences.plist AppleInterfaceStyle, the system appearance
#    (a launch argument does not reach it: measured 2026-12-06, -AppleInterfaceStyle Dark left Xcode light).
import plistlib
xcode = Path("/root/macrun-apps/Xcode27_2/Xcode.app/Contents")
# SwiftPM launches its compiled manifest from a temporary folder, outside
# the Xcode bundle. Match run_tool.py so the manifest can resolve the real
# SwiftPM.framework/SharedSupport/ManifestAPI LC_RPATH from this Xcode.
visible_bundles = [p for p in env.get("LUMENWING_VIEW_BUNDLES", "").split(os.pathsep) if p]
env["LUMENWING_VIEW_BUNDLES"] = os.pathsep.join(dict.fromkeys([str(xcode.parent), *visible_bundles]))
system = run / "system-root" / "Library" / "Preferences"
preferences_source = os.environ.get('LUMENWING_XCODE_PREFERENCES_SOURCE')
if preferences_source:
    import shutil
    import stat
    previous = Path(preferences_source).resolve(strict=True)
    if previous.parent != Path('/root/macrun-prof') or not previous.name.startswith('macrun-xcode-scroll-trace-'):
        raise ValueError('Preferences source must be a recorded Xcode source-run directory')
    # Retain the saved native preferences; this never creates a new acceptance
    # record or accepts a different licence on the person's behalf.
    for relative in ('system-root/Library/Preferences', 'home/private/var/root/Library/Preferences'):
        source = previous/relative
        if not source.exists():continue
        for parent in (source, *source.parents):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid():
                raise ValueError('Preferences source must have owned directory parents')
            if parent == previous:break
        destination = run/relative
        destination.mkdir(parents=True, exist_ok=True)
        for source_file in source.glob('*.plist'):
            info = source_file.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                raise ValueError('Preferences source must contain owned regular plist files')
            plistlib.loads(source_file.read_bytes())
            shutil.copy2(source_file, destination/source_file.name, follow_symlinks=False)
from sdk_module_cache import prepare as prepare_sdk_modules
prepare_sdk_modules(run, xcode, env.pop("LUMENWING_SDK_MODULE_SOURCE", None))
if os.environ.get('LUMENWING_XCODE_INDEX_CACHE_SOURCE'):
    import shutil,stat
    from urllib.parse import urlsplit,unquote
    previous=Path(os.environ['LUMENWING_XCODE_INDEX_CACHE_SOURCE']).resolve(strict=True)
    if previous.parent!=Path('/root/macrun-prof') or not previous.name.startswith('macrun-xcode-scroll-trace-'):
        raise ValueError('Index cache source must be a recorded Xcode run')
    relative=Path('home/private/var/root/Library/Developer/Xcode/DerivedData/SymbolCache.noindex')
    source_cache=previous/relative
    imported=[]
    if source_cache.is_dir():
        for source_sdk in source_cache.iterdir():
            if not source_sdk.is_dir() or not (source_sdk/'Info.plist').is_file():continue
            for path in (source_sdk,*source_sdk.rglob('*')):
                info=path.lstat()
                if info.st_uid!=os.geteuid() or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    raise ValueError('Index cache must contain owned regular files and directories')
            if source_sdk.resolve()!=source_sdk:raise ValueError('Index cache parents must not traverse symlinks')
            metadata=plistlib.loads((source_sdk/'Info.plist').read_bytes())
            url=urlsplit(metadata.get('url',{}).get('relative',''))
            if url.scheme!='file' or url.netloc:continue
            sdk=Path(unquote(url.path)).resolve()
            if xcode.resolve() not in sdk.parents:continue
            version=sdk/'System/Library/CoreServices/SystemVersion.plist'
            if not version.is_file() or plistlib.loads(version.read_bytes()).get('ProductBuildVersion')!=metadata.get('sdkBuildVersion'):continue
            destination=run/relative/source_sdk.name
            shutil.copytree(source_sdk,destination,copy_function=shutil.copy2)
            imported.append(dict(sdk=str(sdk),build=metadata['sdkBuildVersion'],files=sum(p.is_file() for p in source_sdk.rglob('*'))))
    (run/'native-index-cache-import.json').write_text(json.dumps(dict(source=str(previous),imported=imported),indent=2))
    if imported:
        env['LUMENWING_WRITABLE_ROOT_SHARED']='1'
        for name in ('tmp','var'):
            (run/'home/private'/name).mkdir(parents=True,exist_ok=True)
            if not (run/'home'/name).is_symlink():(run/'home'/name).symlink_to('private/'+name)
if os.environ.get("LUMENWING_XCODE_ACCEPT_LICENSE") == "1":
    info = plistlib.load(open(xcode / "Resources/LicenseInfo.plist", "rb"))
    version = plistlib.load(open(xcode / "Info.plist", "rb"))["CFBundleShortVersionString"]
    kind = "PTR" if info.get("licenseType") == "PTR" else "GM"
    system.mkdir(parents=True, exist_ok=True)
    plistlib.dump({f"IDELast{kind}LicenseAgreedTo": info["licenseID"], f"IDEXcodeVersionForAgreedTo{kind}License": version},
                  open(system / "com.apple.dt.Xcode.plist", "wb"), fmt=plistlib.FMT_BINARY)
appearance = os.environ.get("LUMENWING_XCODE_APPEARANCE", "")
if appearance in ("Dark", "Light"):
    # Both the any-user and this user's global domain (macOS keeps AppleInterfaceStyle per user, in ~/Library/Preferences;
    # measured 2026-12-06: /Library/Preferences alone left Xcode light). HOME is /var/root, in this run's writable home.
    user = run / "home" / "private" / "var" / "root" / "Library" / "Preferences"
    for folder in (system, user):
        folder.mkdir(parents=True, exist_ok=True)
        plistlib.dump({"AppleInterfaceStyle": "Dark"} if appearance == "Dark" else {},
                      open(folder / ".GlobalPreferences.plist", "wb"), fmt=plistlib.FMT_BINARY)
    # A prepared home, as tools/cli/run_tool.py makes one: the kernel refuses a non-empty home unless told it is shared, and a
    # prepared home needs a Mac's /tmp and /var links (a fresh one gets them from arm64-experiment).
    home = run / "home"
    for name in ("tmp", "var"):
        (home / "private" / name).mkdir(parents=True, exist_ok=True)
        if not (home / name).is_symlink():
            (home / name).symlink_to("private/" + name)
    env["LUMENWING_WRITABLE_ROOT_SHARED"] = "1"
    env["LUMENWING_APPEARANCE"] = appearance  # the WindowServer's system appearance (AppKit asks it: message 30176)
    # This kernel has no cfprefsd: without it CFPreferences only has the argument domain. Apple's own switch makes it read the plist files
    # directly (used for Xcode since r99, 2026-11-19, for Reduce Transparency), so the global AppleInterfaceStyle above is seen.
    env["LUMENWING_GUEST_ENV"] = (env.get("LUMENWING_GUEST_ENV", "") + " __CFPREFERENCES_AVOID_DAEMON=1").strip()
if os.environ.get("LUMENWING_WS_FULL_LOG") == "1":
    env["LUMENWING_WS_FULL_LOG"] = "1"
# LUMENWING_XCODE_PROJECT=<folder holding one .xcodeproj>: a copy goes into this run's home at /var/root/dev/<folder name> (the writable place
# tools/cli/run_tool.py builds in; /Users is read-only), and once Xcode shows its first window, Xcode's own document controller is asked to
# open it (arm64_window_close.request_open), as Open... would: Xcode then shows its main (workspace) window, with no Open panel needed.
# A launch argument does not do it: AppKit does not open files named in argv (a Mac sends an 'odoc' Apple Event; measured 2026-12-07).
if os.environ.get("LUMENWING_XCODE_PROJECT"):
    import shutil
    source = Path(os.environ["LUMENWING_XCODE_PROJECT"])
    projects = sorted(source.glob("*.xcodeproj"))
    if len(projects) != 1:raise SystemExit(f"LUMENWING_XCODE_PROJECT: {source} must hold exactly one .xcodeproj, found {len(projects)}")
    home = run / "home"
    for name in ("tmp", "var"):
        (home / "private" / name).mkdir(parents=True, exist_ok=True)
        if not (home / name).is_symlink():
            (home / name).symlink_to("private/" + name)
    env["LUMENWING_WRITABLE_ROOT_SHARED"] = "1"
    if env.get("LUMENWING_PACKAGED_RUNTIME") == "1":
        # LLDB's normal packet deadline can expire before emulated debugserver
        # finishes booting. Only configure this run's disposable guest home.
        user_home = home / "private" / "var" / "root"
        user_home.mkdir(parents=True, exist_ok=True)
        for name in (".lldbinit-Xcode", ".lldbinit"):
            with (user_home / name).open("x") as init:
                init.write("settings set plugin.process.gdb-remote.packet-timeout 90\n")
    copy = home / "private" / "var" / "root" / "dev" / source.name
    shutil.copytree(source, copy, symlinks=True)
    prior_implicit = env.pop('LUMENWING_IMPLICIT_MODULE_SOURCE', None)
    if prior_implicit:
        from implicit_module_cache import prepare as prepare_implicit_modules
        prepare_implicit_modules(prior_implicit, run, xcode, copy/projects[0].name, env)
    # Opened as a workspace: Xcode shows a project in a workspace document (IDEWorkspaceDocument owns the main window), and asked for
    # the bare project (com.apple.xcode.project, Xcode3ProjectDocument) it answered "Could not open" (measured 2026-12-07). A folder with
    # no .xcworkspace gets the one Xcode itself would write, in this run's copy only.
    workspaces = sorted(copy.glob("*.xcworkspace"))
    if not workspaces:
        workspace = copy / (projects[0].stem + ".xcworkspace")
        workspace.mkdir()
        (workspace / "contents.xcworkspacedata").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<Workspace\n   version = "1.0">\n'
            f'   <FileRef\n      location = "group:{projects[0].name}">\n   </FileRef>\n</Workspace>\n')
        workspaces = [workspace]
    env["LUMENWING_OPEN_DOCUMENT"] = f"/var/root/dev/{source.name}/{workspaces[0].name}"
# /var/db/xcode_select_link -> this Xcode's Developer folder, as `sudo xcode-select -s` leaves it on a Mac: Xcode would otherwise ask
# (through its xcode-select XPC service, an administrator prompt) to make itself the active developer folder.
select_db = run / "system-root" / "private" / "var" / "db"
select_db.mkdir(parents=True, exist_ok=True)
(select_db / "xcode_select_link").symlink_to(str(xcode / "Developer"))
if system.exists() or select_db.exists():
    command.extend(("--library-root", str(run / "system-root")))
# LUMENWING_XCODE_FIRST_LAUNCH=<folder>: Xcode's first-launch system components, installed into a folder (tools/project/mkfirstlaunch.sh
# extracts them from this Xcode's own packages), so Xcode finds them as a Mac does after "Install Required". Its Install button
# needs administrator approval, which Lumenwing does not offer yet.
if os.environ.get("LUMENWING_XCODE_FIRST_LAUNCH"):
    command.extend(("--library-root", os.environ["LUMENWING_XCODE_FIRST_LAUNCH"]))
for root in ("xcode-system-resources-27.2", "mobiledevice-27.2/root", "os-files-27.2"):
    command.extend(("--library-root", str(tools / root)))
extra = tools / "xcode-services-27.2"
if os.environ.get("LUMENWING_XCODE_EXTRA_ROOT"):
    extra = Path(os.environ["LUMENWING_XCODE_EXTRA_ROOT"]).resolve(strict=True)
if extra.exists():
    if not extra.is_dir():
        raise NotADirectoryError(extra)
    command.extend(("--library-root", str(extra)))
    if env.get("LUMENWING_LAUNCH_SERVICES") and (extra / "usr/libexec/testmanagerd").is_file():
        env["LUMENWING_LAUNCH_SERVICES"] += ",com.apple.testmanagerd.control,com.apple.testmanagerd,com.apple.dt.xctestd.target"

with (run / "launch.log").open("w") as log:
    proc = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
    header = run / "capture/capture-format.json"
    try:
        if interactive and os.environ.get('LUMENWING_PRESTART_RENDERER')=='1':
            # Let the fixed-size renderer initialize while Xcode is starting.
            # The input target still requires an ordered, verified window below.
            tmp=run/'renderer-source.tmp'
            tmp.write_text(json.dumps(dict(pid=proc.pid,source=str(header.parent.resolve()))))
            tmp.replace(run/'renderer-source.json')
        while proc.poll() is None:
            if (run / "live/stop.json").exists():
                raise RuntimeError("Xcode stopped before input")
            # Startup transaction counts vary. The actual ordered, sized source
            # window is the input target's readiness condition, not an arbitrary
            # number of commits that an idle Xcode may never produce.
            if header.exists() and (run/'capture/1-commit.json').exists():
                candidate=json.loads((run/'capture/1-commit.json').read_text())
                mapping=candidate.get('window_mapping') or {}
                if candidate.get('source_epoch')==proc.pid and mapping.get('ordered') and (
                        (mapping.get('width'),mapping.get('height'))==(480,632) or (interactive and mapping.get('width',0)>=200 and mapping.get('height',0)>=150)):break
            time.sleep(1)
        if proc.poll() is not None:
            raise RuntimeError("Xcode exited before input")
        if interactive:
            print("Xcode window ready: interactive, no scripted input", flush=True)
            proc.wait()
            raise SystemExit(proc.returncode or 0)
        window_commit = json.loads((run / "capture/1-commit.json").read_text())
        window = window_commit["window_mapping"]
        if not (window_commit["source_epoch"] == proc.pid and window["ordered"]
                and window["width"] == 480 and window["height"] == 632):
            raise RuntimeError("Unexpected source window, skipping scripted input")
        if trace_input:
            (run / "input/trace-on").touch()
        ready = time.monotonic() + 35
        input_log = run / "input/input-log.jsonl"
        while trace_input and time.monotonic() < ready and proc.poll() is None:
            if input_log.exists() and '"action": "input trace installed"' in input_log.read_text():
                break
            time.sleep(.25)

        def send(kind, x, y, **fields):
            event = dict(event=kind, x=x, y=y, window=window["window"],
                         source_token=window_commit["source_token"], source_epoch=proc.pid,
                         at=time.time(), **fields)
            temporary = run / "input" / f"{time.time_ns()}.tmp"
            temporary.write_text(json.dumps(event))
            temporary.rename(temporary.with_suffix(".json"))
            time.sleep(1 / input_rate)

        if warmup:
            send("scroll-wheel", 205, 295, lines=-3)
            time.sleep(warmup)
            print("Commits after first wheel and input initialization", json.loads(header.read_text())["valid_count"],
                  flush=True)
        else:
            for kind in ("left-down", "left-up"):
                send(kind, 205, 295, clicks=1)
            for _ in range(5):
                send("key-down", 205, 295, vk=0x22)
                send("key-up", 205, 295, vk=0x22)
        if drag:
            send("mouse-moved", 474, 86)
            time.sleep(1)
            send("left-down", 474, 86, clicks=1)
            for y in range(90, 480, 5):
                send("left-dragged", 474, y)
            send("left-up", 474, 475, clicks=1)
            time.sleep(3)
            print("Commits after scrollbar drag", json.loads(header.read_text())["valid_count"], flush=True)
        for i in range(36 if positive else event_count):
            send("scroll-wheel", 205, 295, lines=3 if positive else (-3 if i % 48 < 24 else 3))
        (run / "threads-dump-request").touch()
        time.sleep(float(os.environ.get("LUMENWING_SCROLL_SETTLE", "90")))
        print("Commits after input", json.loads(header.read_text())["valid_count"], flush=True)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

