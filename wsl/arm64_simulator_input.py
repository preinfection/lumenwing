"""Standalone Simulator input: authenticated Windows records to one owned DTUHID helper."""
from arm64_host_wait import select_fds as _macrun_host_select
import argparse
import contextlib
import hmac
import json
import math
import os
from pathlib import Path
import secrets
import select
import signal
import socket
import struct
import tempfile
import time
import uuid

from arm64_surface_stream import local_stream_host, receive_exact

KIND = 'macrun-simulator-input'
EVENT = struct.Struct('<IIdd')
PACKET_SIZE = struct.Struct('!I')
TOUCH_START, TOUCH_MOVE, TOUCH_END = 1, 2, 3
KEY_DOWN, KEY_UP, HOME_DOWN, HOME_UP = 4, 5, 6, 7
HID_STARTUP_SECONDS = 420
HID_RECORD_SECONDS = 5
# Windows Set 1 scan codes, including the E0 flag in bit 8, to USB keyboard usages.
SCANS = {
    1: 0x29, 12: 0x2d, 13: 0x2e, 14: 0x2a, 15: 0x2b, 28: 0x28, 29: 0xe0, 42: 0xe1,
    54: 0xe5, 55: 0x55, 56: 0xe2, 57: 0x2c, 58: 0x39, 69: 0x53,
    70: 0x47, 71: 0x5f, 72: 0x60, 73: 0x61, 74: 0x56, 75: 0x5c,
    76: 0x5d, 77: 0x5e, 78: 0x57, 79: 0x59, 80: 0x5a, 81: 0x5b,
    82: 0x62, 83: 0x63, 86: 0x64, 87: 0x44, 88: 0x45,
    0x11c: 0x58, 0x11d: 0xe4, 0x135: 0x54, 0x137: 0x46, 0x138: 0xe6,
    0x147: 0x4a, 0x148: 0x52, 0x149: 0x4b, 0x14b: 0x50, 0x14d: 0x4f,
    0x14f: 0x4d, 0x150: 0x51, 0x151: 0x4e, 0x152: 0x49, 0x153: 0x4c,
    0x15b: 0xe3, 0x15c: 0xe7, 0x15d: 0x65,
}
for first, usages in (
    (2, range(0x1e, 0x28)), (16, (20, 26, 8, 21, 23, 28, 24, 12, 18, 19, 47, 48)),
    (30, (4, 22, 7, 9, 10, 11, 13, 14, 15, 51, 52, 53)),
    (43, (49, 29, 27, 6, 25, 5, 17, 16, 54, 55, 56)), (59, range(0x3a, 0x44)),
):
    SCANS.update(enumerate(usages, first))


def display_point(x, y, width, height, rotation):
    """Map displayed raster pixels to the natural display's normalized top-left coordinates."""
    if (not all(type(v) in (int, float) for v in (x, y))
            or type(width) is not int or type(height) is not int or width < 1 or height < 1
            or not (0 <= x < width and 0 <= y < height)
            or type(rotation) is not int or rotation not in (0, 90, 180, 270)):
        raise ValueError('Invalid simulator display point or orientation')
    x, y = x / width, y / height
    return {0: (x, y), 90: (y, 1-x), 180: (1-x, 1-y), 270: (1-y, x)}[rotation]


def frame_binding(meta):
    if (meta.get('source') != 'guest' or meta.get('source_epoch_verified') is not True
            or meta.get('present_order_verified') is not True):
        raise ValueError('Simulator input requires an ordered, verified guest presentation source')
    binding = {key: meta[key] for key in ('source_epoch', 'source_token', 'window_id', 'device_udid')}
    source = binding['source_epoch']
    token = binding['source_token']
    window = binding['window_id']
    if (type(source) is not int or source < 1 or type(window) is not int or window < 1
            or not isinstance(token, str) or not token.startswith(f'{source}:')
            or not token.partition(':')[2].isascii() or not token.partition(':')[2].isdigit()):
        raise ValueError('Invalid simulator presentation identity')
    binding['device_udid'] = str(uuid.UUID(binding['device_udid'])).upper()
    display_point(0, 0, meta['width'], meta['height'], meta['display_rotation'])
    return binding


def _proof(token, role, transcript, data=b''):
    return hmac.digest(token, (KIND + ':' + role).encode() + transcript + data, 'sha256')


class SimulatorInputClient:
    def __init__(self, descriptor, binding, stopping=None):
        config = json.loads(Path(descriptor).read_text(encoding='utf-8'))
        if (config.get('version') != 1 or config.get('kind') != KIND
                or config.get('binding') != binding):
            raise ValueError('Simulator input endpoint belongs to a different presentation source')
        token = bytes.fromhex(config['token'])
        port = config['port']
        if len(token) != 32 or type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('Invalid simulator input endpoint')
        self.serial = 0
        self.token = token
        deadline = time.monotonic() + HID_STARTUP_SECONDS + 5
        self.peer = socket.create_connection((local_stream_host(config['host']), port), timeout=5)
        try:
            self.peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.peer.settimeout(max(.001, deadline - time.monotonic()))
            nonce = secrets.token_bytes(32)
            self.peer.sendall(nonce)
            challenge = receive_exact(self.peer, 32)
            self.transcript = nonce + challenge
            if not hmac.compare_digest(receive_exact(self.peer, 32), _proof(token, 'relay', self.transcript)):
                raise ValueError('Simulator input relay failed authentication')
            self.peer.sendall(_proof(token, 'viewer', self.transcript))
            # Loading CoreSimulator and demand-starting the daemon are separate
            # from the steady-state input budget, especially under paging.
            while not _macrun_host_select([self.peer],[],[],.25)[0]:
                if stopping is not None and stopping.is_set():
                    raise InterruptedError('Viewer closed while waiting for the Simulator input service')
                if time.monotonic() >= deadline:
                    raise TimeoutError('Simulator input readiness timed out')
            if receive_exact(self.peer, 1) != b'Y':
                raise RuntimeError('Simulator HID service is unavailable')
            self.peer.settimeout(HID_RECORD_SECONDS)
        except BaseException:
            self.close()
            raise

    def send(self, record):
        self.serial += 1
        data = json.dumps(dict(record, input_sequence=self.serial), separators=(',', ':')).encode()
        if len(data) > 4096:
            raise ValueError('Simulator record exceeds 4 KiB')
        self.peer.sendall(PACKET_SIZE.pack(len(data)) + data + _proof(self.token, 'record', self.transcript, data))
        if receive_exact(self.peer, 1) != b'Y':
            raise RuntimeError('Simulator input relay refused a record')
        if not hmac.compare_digest(receive_exact(self.peer, 32),
                                   _proof(self.token, 'accepted', self.transcript, data)):
            raise RuntimeError('Simulator input receipt failed authentication')

    def close(self):
        self.peer.close()


class InputState:
    """One connection's ordered contacts and HID keys, with deterministic release."""
    def __init__(self, write):
        self.write = write
        self.touch = None
        self.keys = {}
        self.home = False

    def pointer(self, event, point):
        if event == 'left-down':
            if self.touch is not None:
                raise ValueError('Duplicate touch start')
            self.touch = point
            self.write(TOUCH_START, 0, *point)
        elif event == 'left-dragged':
            if self.touch is None:
                raise ValueError('Touch motion without a start')
            self.touch = point
            self.write(TOUCH_MOVE, 0, *point)
        else:
            if self.touch is None:
                raise ValueError('Touch end without a start')
            self.write(TOUCH_END, 0, *point)
            self.touch = None

    def dispatch(self, record):
        event = record['event']
        if event in ('left-down', 'left-dragged', 'left-up', 'scroll-wheel'):
            point = display_point(*(record[k] for k in ('x', 'y', 'width', 'height', 'display_rotation')))
            if event != 'scroll-wheel':
                self.pointer(event, point)
            elif self.touch is None:
                self.scroll(record)
            return
        if event not in ('key-down', 'key-up') or type(record.get('scan')) is not int:
            raise ValueError('Unsupported Simulator input record')
        down = event == 'key-down'
        scan = record['scan']
        if scan == 88:  # F12 is reserved for the Simulator Home button.
            if down != self.home:
                if down:
                    self.home = True
                self.write(HOME_DOWN if down else HOME_UP)
                self.home = down
        elif scan in SCANS:
            usage = SCANS[scan]
            if down and usage not in self.keys:
                self.keys[usage] = None
                self.write(KEY_DOWN, usage)
            elif not down and usage in self.keys:
                self.write(KEY_UP, usage)
                del self.keys[usage]

    def scroll(self, record):
        lines = record.get('lines')
        if type(lines) is not int or not 0 < abs(lines) <= 900:
            raise ValueError('Invalid wheel delta')
        # An iPhone has no scrolling hardware. Translate each wheel sample into
        # a short on-screen finger swipe, preserving the current raster rotation.
        x, y, width, height, rotation = (record[k] for k in ('x', 'y', 'width', 'height', 'display_rotation'))
        delta = math.copysign(min(.36, .06 * abs(lines)), lines) * height
        start = min(height-.001, max(0, y))
        end = min(height-.001, max(0, start+delta))
        if abs(end-start) < abs(delta)/2:
            start = min(height-.001, max(0, end-delta))
        self.pointer('left-down', display_point(x, start, width, height, rotation))
        for step in range(1, 4):
            time.sleep(.012)
            self.pointer('left-dragged', display_point(x, start + (end-start)*step/3, width, height, rotation))
        self.pointer('left-up', self.touch)

    def release(self):
        if self.touch is not None:
            self.pointer('left-up', self.touch)
        for usage in reversed(self.keys):
            self.write(KEY_UP, usage)
        self.keys.clear()
        if self.home:
            self.write(HOME_UP)
            self.home = False


def _process(pid):
    stat = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()
    return stat[0], int(stat[2]), int(stat[19])


def _owns_process(run, root, pid, start, executable=None):
    status, group, ticks = _process(pid)
    if status in ('Z', 'X') or group != root or start != ticks:
        return False
    expected = os.fsencode(f'LUMENWING_PROC_REGISTRY={run / "procs"}')
    if expected not in Path(f'/proc/{pid}/environ').read_bytes().split(b'\0'):
        return False
    if executable and Path((run/'procs'/str(pid)).read_text().strip()).name != executable:
        return False
    return _process(pid)[2] == start


class Session:
    def __init__(self, path, source_pid, source_start, source_executable, device, window):
        self.run = Path(path).resolve(strict=True)
        info = json.loads((self.run/'session.json').read_text())
        self.home = Path(info['home']).resolve()
        self.root_pid = info['pid']
        self.root_start = _process(self.root_pid)[2]
        self.source = (source_pid, source_start, source_executable)
        self.binding = dict(source_epoch=source_pid, source_token=f'{source_pid}:{source_start}',
                            window_id=window, device_udid=str(uuid.UUID(device)).upper())

    def owns(self, pid, start, executable=None):
        return _owns_process(self.run, self.root_pid, pid, start, executable)

    def alive(self):
        try:
            return self.owns(self.root_pid, self.root_start) and self.owns(*self.source)
        except (OSError, ValueError):
            return False


def wait_for_source(path, executable, device, window, deadline):
    run = Path(path).resolve(strict=True)
    root = json.loads((run/'session.json').read_text())['pid']
    root_start = _process(root)[2]
    registry = run/'procs'
    while time.monotonic() < deadline:
        if not _owns_process(run,root,root,root_start):
            raise RuntimeError('Original simulator session ended before the input relay joined')
        sources = []
        for entry in registry.iterdir() if registry.is_dir() else ():
            try:
                if not entry.name.isdecimal() or Path(entry.read_text().strip()).name != executable:
                    continue
                pid = int(entry.name)
                start = _process(pid)[2]
                if _owns_process(run,root,pid,start,executable):
                    sources.append((pid,start))
            except (OSError,ValueError):
                continue  # The registry may retain exited tasks.
        if len(sources)>1:
            raise ValueError('Multiple owned display sources. Specify the renderer PID and start ticks.')
        if sources:
            pid,start = sources[0]
            session = Session(run,pid,start,executable,device,window)
            if (session.root_pid,session.root_start)!=(root,root_start):
                raise RuntimeError('Simulator session identity changed during input relay setup')
            if session.alive():
                return session
        time.sleep(.25)
    raise TimeoutError('No owned display source appeared before the input relay startup deadline')


def _private_json(path, data):
    # Publish atomically. Native Linux files use mode 0600; a Windows mount
    # without metadata relies on the destination directory's Windows ACL.
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as item:
        temp = Path(item.name)
        try:
            json.dump(data, item)
            item.close()
            os.link(temp, path)
            return path.stat().st_ino
        finally:
            temp.unlink(missing_ok=True)


def _bind_helper(stack, session, helper_args, helper_name, lifetime):
    peer_dir = session.home/'private/tmp'
    peer_dir.mkdir(parents=True, exist_ok=True)
    if not peer_dir.resolve().is_relative_to(session.home):
        raise ValueError('Simulator socket path leaves the owned writable home')
    peer_dir = Path(tempfile.mkdtemp(prefix='macrun-hid-', dir=peer_dir))
    stack.callback(peer_dir.rmdir)
    peer_path = peer_dir/'input.sock'
    directory_fd = os.open(peer_dir, os.O_PATH | os.O_DIRECTORY)
    stack.callback(os.close, directory_fd)
    listener = stack.enter_context(socket.socket(socket.AF_UNIX))
    listener.bind(f'/proc/self/fd/{directory_fd}/{peer_path.name}')
    stack.callback(peer_path.unlink, missing_ok=True)
    listener.listen()
    listener.settimeout(.25)
    guest_path = '/' + str(peer_path.relative_to(session.home))
    inode = _private_json(helper_args, dict(socket=guest_path, relay_pid=os.getpid(),
                                          device_udid=session.binding['device_udid']))

    def remove_args():
        with contextlib.suppress(FileNotFoundError):
            if helper_args.stat().st_ino == inode:
                helper_args.unlink()

    stack.callback(remove_args)
    while time.monotonic() < lifetime and session.alive():
        try:
            peer, _ = listener.accept()
        except TimeoutError:
            continue
        pid, uid, _ = struct.unpack('3i', peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        try:
            start = _process(pid)[2]
            valid = uid == os.geteuid() and session.owns(pid, start, helper_name)
        except (OSError, ValueError):
            valid = False
        if valid:
            remove_args()
            listener.close()
            peer.settimeout(HID_RECORD_SECONDS)
            return stack.enter_context(peer), pid, start
        peer.close()
    raise RuntimeError('No authenticated HID helper joined the owned simulator session')


def _authenticate(peer, token):
    nonce = receive_exact(peer, 32)
    challenge = secrets.token_bytes(32)
    transcript = nonce + challenge
    peer.sendall(challenge + _proof(token, 'relay', transcript))
    if hmac.compare_digest(receive_exact(peer, 32), _proof(token, 'viewer', transcript)):
        return transcript
    return None


def _serve_viewer(peer, token, session, broker, audit, alive):
    peer.settimeout(1)
    transcript = _authenticate(peer, token)
    if transcript is None:
        return
    broker(0)  # Actual dtuhidd barrier, with a successful reply required by the helper.
    audit(dict(kind='dtuhid-liveness-reply', relay_unix_ns=time.time_ns()))
    peer.sendall(b'Y')
    state = InputState(broker)
    serial = 0
    try:
        while alive():
            if not _macrun_host_select([peer], [], [], .25)[0]:
                continue
            count, = PACKET_SIZE.unpack(receive_exact(peer, PACKET_SIZE.size))
            if not 0 < count <= 4096:
                raise ValueError('Invalid Simulator input record size')
            data = receive_exact(peer, count)
            if not hmac.compare_digest(receive_exact(peer, 32), _proof(token, 'record', transcript, data)):
                raise ValueError('Simulator input record failed authentication')
            record = json.loads(data)
            if (not isinstance(record, dict) or record.get('binding') != session.binding
                    or type(record.get('input_sequence')) is not int or record['input_sequence'] != serial+1
                    or type(record.get('frame_sequence')) is not int or record['frame_sequence'] < 1
                    or type(record.get('collected_qpc_ns')) is not int or record['collected_qpc_ns'] < 1):
                raise ValueError('Simulator input identity or sequence is invalid')
            received = time.time_ns()
            state.dispatch(record)
            serial += 1
            audit(dict(kind='relay-accepted', input_sequence=serial, frame_sequence=record['frame_sequence'],
                       source_epoch=session.binding['source_epoch'], event=record['event'],
                       collected_qpc_ns=record['collected_qpc_ns'], relay_receive_unix_ns=received,
                       relay_unix_ns=time.time_ns()))
            peer.sendall(b'Y' + _proof(token, 'accepted', transcript, data))
    finally:
        if alive():
            state.release()


def stop_relay(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', required=True, type=Path)
    parser.add_argument('--source-pid', type=int, help='pin an exact renderer instead of finding the live one in this run')
    parser.add_argument('--source-start-ticks', type=int, help='required when pinning a renderer PID')
    parser.add_argument('--source-executable', default='SimRenderServer')
    parser.add_argument('--device-udid', required=True)
    parser.add_argument('--window', type=int, default=1)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--descriptor', required=True, type=Path)
    parser.add_argument('--helper-args', required=True, type=Path)
    parser.add_argument('--helper-name', default='macrun-hid-client')
    parser.add_argument('--audit-log', required=True, type=Path)
    parser.add_argument('--startup-seconds', type=int, default=180)
    args = parser.parse_args()
    if not 1 <= args.startup_seconds <= 3600 or args.window < 1:
        parser.error('Invalid startup budget or window ID')
    if (args.source_pid is None)!=(args.source_start_ticks is None):
        parser.error('Pass both renderer PID and start ticks when pinning a source')
    deadline = time.monotonic()+args.startup_seconds
    signal.signal(signal.SIGTERM, stop_relay)
    if args.source_pid is None:
        session = wait_for_source(args.run,args.source_executable,args.device_udid,args.window,deadline)
    else:
        session = Session(args.run,args.source_pid,args.source_start_ticks,args.source_executable,
                          args.device_udid,args.window)
        if not session.alive():
            parser.error('Frame source is outside the owned live simulator session')

    with contextlib.ExitStack() as stack:
        helper, pid, start = _bind_helper(stack, session, args.helper_args, args.helper_name,
                                          deadline)
        log = stack.enter_context(args.audit_log.open('x', encoding='utf-8', buffering=1))
        log.write(json.dumps(dict(kind='owned-helper-authenticated', helper_pid=pid,
                                  helper_start_ticks=start, source_epoch=session.binding['source_epoch'],
                                  relay_unix_ns=time.time_ns()))+'\n')
        listener = stack.enter_context(socket.socket())
        token = secrets.token_bytes(32)
        host = local_stream_host(args.host)
        listener.bind((host, 0))
        listener.listen(1)
        listener.settimeout(.25)
        inode = _private_json(args.descriptor, dict(kind=KIND, version=1, host=host, token=token.hex(),
                              port=listener.getsockname()[1], binding=session.binding))

        def alive():
            try:
                return helper.fileno()>=0 and session.alive() and session.owns(pid, start, args.helper_name)
            except (OSError, ValueError):
                return False

        def broker(kind, value=0, x=0, y=0):
            starting = kind==0
            deadline = time.monotonic()+(HID_STARTUP_SECONDS if starting else HID_RECORD_SECONDS)
            attempts = 5 if starting else 1
            reply = b''
            for attempt in range(attempts):
                remaining = deadline-time.monotonic()
                if remaining<=0 or not alive():break
                try:
                    helper.settimeout(remaining)
                    helper.sendall(EVENT.pack(kind,value,x,y))
                    reply = receive_exact(helper,1)
                except (EOFError,OSError):
                    # The prior reply may still be in flight. Tear down this
                    # helper channel rather than attributing it to a later event.
                    helper.close()
                    raise
                if reply==b'Y':return
                if not starting or reply not in (b'B',b'L',b'T',b'I') or attempt+1==attempts:break
                time.sleep(max(0,min(4,deadline-time.monotonic())))
            raise RuntimeError(f'Apple HID helper failed with status {reply.hex() or "unavailable"}')

        def audit(row):
            log.write(json.dumps(row, separators=(',', ':')) + '\n')

        try:
            while alive():
                try:
                    peer, _ = listener.accept()
                except TimeoutError:
                    continue
                with peer:
                    try:
                        _serve_viewer(peer, token, session, broker, audit, alive)
                    except (EOFError, ConnectionError, TimeoutError, ValueError, KeyError, RuntimeError) as error:
                        audit(dict(kind='viewer-disconnected', reason=str(error), relay_unix_ns=time.time_ns()))
                        with contextlib.suppress(OSError):
                            peer.sendall(b'N')
        finally:
            with contextlib.suppress(FileNotFoundError):
                if args.descriptor.stat().st_ino == inode:
                    args.descriptor.unlink()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130)
