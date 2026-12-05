"""Start the standalone simulator's configured native helpers in its live task world."""
from pathlib import Path
import json
import os
import time

from arm64_process import ExecRequest, binary_platform


class SimulatorHelpers:
    def __init__(self, live, config, environment):
        self.environment = dict(environment or {})
        self.live = Path(live)
        self.device = config['device']
        self.pending = set(config['kinds'])
        self.hid_child = None
        self.run = self.live.parent
        self.next_poll = 0

    def poll(self, process):
        now = time.monotonic()
        if now < self.next_poll or (not self.pending and self.hid_child is None):
            return
        self.next_poll = now + 0.5
        environment = self.environment
        developer = environment['DEVELOPER_DIR']
        if 'frame' in self.pending:
            journal = f'/private/var/root/macrun-{self.run.name}-present.jsonl'
            self.launch(process, 'frame', 'macrun-frame-observer',
                        (developer, self.device, journal), {'guest_journal': journal})
            return
        if self.hid_child is not None and not process.task_ended(self.hid_child):
            return
        relay = self.run / 'hid-helper-args.json'
        try:
            with relay.open() as stream:
                meta = os.fstat(stream.fileno())
                if meta.st_uid != os.geteuid() or meta.st_mode & 0o077:
                    return
                args = json.load(stream)
        except (FileNotFoundError, ValueError):
            return
        peer = Path(args.get('socket', ''))
        relay_pid = args.get('relay_pid')
        if (args.get('device_udid') != self.device or type(relay_pid) is not int or relay_pid < 2
                or peer.parent.parent != Path('/private/tmp')
                or not peer.parent.name.startswith('macrun-hid-') or peer.name != 'input.sock'):
            return
        home = Path(os.environ['LUMENWING_WRITABLE_ROOT'])
        if not (home / peer.relative_to('/')).is_socket():
            return
        if self.hid_child is not None:
            if self.hid_child in process.children:
                process.reap([self.hid_child], 0)
            self.hid_child = None
            self.pending.add('hid')
        argv = (str(peer), str(relay_pid), developer, self.device)
        self.launch(process, 'hid', 'macrun-hid-client', argv, {'relay_pid': relay_pid})

    def launch(self, process, kind, name, arguments, fields):
        executable = str(self.run / 'helpers' / name)
        if binary_platform(executable) != 1:
            raise ValueError(f'Simulator {kind} helper must be a macOS arm64 Mach-O')
        environment = self.environment.copy()
        event = {}
        request = ExecRequest(executable, executable, (executable, *arguments), environment)
        try:
            value, error = process.spawn_child(0, request, event, close_others=True)
        except OSError as failure:
            self.next_poll = time.monotonic() + 5
            self.record(kind, {'spawn_error': str(failure)})
            return
        if value or error:
            raise ValueError(f'Unable to spawn simulator {kind} helper: {error or value}')
        child = event['childPid']
        stat = Path(f'/proc/{child}/stat').read_text().rsplit(')', 1)[1].split()
        if int(stat[1]) != os.getpid() or int(stat[2]) != os.getpgrp():
            raise ValueError(f'Simulator {kind} helper is outside its owning process group')
        self.pending.remove(kind)
        if kind == 'hid':
            self.hid_child = child
        self.record(kind, dict(parent=os.getpid(), child=child, start_ticks=int(stat[19]),
                               name=name, created_at=time.time(), **fields))

    def record(self, kind, receipt):
        output = self.live / f'{kind}-helper-owner.json'
        temporary = output.with_suffix('.tmp')
        temporary.write_text(json.dumps(receipt) + '\n')
        temporary.replace(output)
