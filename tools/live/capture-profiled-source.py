import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


repo = Path("/mnt/c/Users/ekfb2/projects/macrun")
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
for key in ("LUMENWING_EXTRA_ROOT", "LUMENWING_CHECKPOINT", "LUMENWING_WRITABLE_ROOT_SHARED",
            "LUMENWING_SCOUT", "LUMENWING_GUEST_ARGS"):
    env.pop(key, None)
env.update(LUMENWING_WRITABLE_ROOT=str(run / "home"), LUMENWING_CA_CAPTURE_DIR=str(run / "capture"),
           LUMENWING_LIVE_DIR=str(run / "live"), LUMENWING_PROGRESS=os.environ.get('LUMENWING_SOURCE_PROGRESS','1'), LUMENWING_INPUT_DIR=str(run / "input"))
if os.environ.get("LUMENWING_TRACK_SHARED_CA") == "1":
    env["LUMENWING_TRACK_SHARED_CA"] = "1"
if os.environ.get("LUMENWING_SLICE_NS"):
    env["LUMENWING_SLICE_NS"] = os.environ["LUMENWING_SLICE_NS"]
if legacy:
    env["LUMENWING_GUEST_ARGS"] = "-NSScrollViewUseLegacyScrolling YES"
if os.environ.get("LUMENWING_SCROLL_IMMEDIATE") == "1":
    env["LUMENWING_GUEST_ARGS"] = env.get("LUMENWING_GUEST_ARGS", "") + " -NSScrollAnimationEnabled NO"
command = [sys.executable, "-u", os.environ.get("LUMENWING_SOURCE_PROFILE_SCRIPT", str(repo / "wsl/arm64-experiment.py")),
           "/root/macrun-apps/Xcode27_2/Xcode.app/Contents/MacOS/Xcode", "--native-runtime",
           "--host-bridge", "--unsigned-pac", "--memory-mb", "4096", "--wall-seconds", "660",
           "--timeout-us", "660000000", "--shared-cache",
           str(tools / "runtime-assets/dyld-cache/dyld_shared_cache_arm64e"),
           "--trace", str(run / "trace.json")]
for root in ("xcode-system-resources-27.2", "mobiledevice-27.2/root", "os-files-27.2"):
    command.extend(("--library-root", str(tools / root)))

with (run / "launch.log").open("w") as log:
    proc = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
    header = run / "capture/capture-format.json"
    try:
        while proc.poll() is None:
            if (run / "live/stop.json").exists():
                raise RuntimeError("Xcode stopped before input")
            # Startup transaction counts vary. The actual ordered, sized source
            # window is the input target's readiness condition, not an arbitrary
            # number of commits that an idle Xcode may never produce.
            if header.exists() and (run/'capture/1-commit.json').exists():
                candidate=json.loads((run/'capture/1-commit.json').read_text())
                mapping=candidate.get('window_mapping') or {}
                if candidate.get('source_epoch')==proc.pid and mapping.get('ordered') and (mapping.get('width'),mapping.get('height'))==(480,632):break
            time.sleep(1)
        if proc.poll() is not None:
            raise RuntimeError("Xcode exited before input")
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

