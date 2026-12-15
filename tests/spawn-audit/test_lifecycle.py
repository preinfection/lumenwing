import contextlib
import errno
import json
import os
import select
import signal
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from support import ROOT, assign, cleanup, fd_count, fixture, request, ExecRequest
import analyze
import arm64_spawn_trace as trace


class Links:
    """Missing task-link layer. Keep real sockets, exec, reports and waitpid."""
    def __init__(self):
        self.links = []
        self.sockets = []

    def add(self, sock, label):
        self.sockets.append(sock)
        link = SimpleNamespace(label=label, exported={})
        self.links.append(link)
        return link

    def close_sockets(self):
        for sock in self.sockets:
            sock.close()


@contextlib.contextmanager
def deadline():
    def timeout(*args):
        raise TimeoutError('child did not finish')
    old = signal.signal(signal.SIGALRM, timeout)
    try:
        signal.alarm(5)
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


class Lifecycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.trace = self.root/'audit'
        self.trace.mkdir(mode=0o700)
        self.path = self.trace/trace.NAME
        self.env = {'LUMENWING_SPAWN_AUDIT_DIR': str(self.trace)}

    def launch(self, env):
        with patch.dict(os.environ, env, clear=True), patch.dict(sys.modules, {
            'owned_child_cleanup': SimpleNamespace(capture_owned_child=lambda pid: pid),
            'arm64_codesign': SimpleNamespace(TaskPaths=dict),
            'arm64_native_tools': SimpleNamespace(after_child=lambda *a: None, run=lambda *a: None)
        }):
            baseline = fd_count()
            p = fixture(self.root)
            k = p.kernel
            p.world = Links()
            assign(k, '/a', True)
            actions = [('chdir', 'child'), ('open', 7, 'x', 0, 0)]
            parent = os.getpid()
            event = {}
            try:
                with deadline():
                    try:
                        value = p._spawn_request(0, request(), event, actions, 0x80, None)
                    except ExecRequest as exc:
                        if os.getpid() == parent:
                            raise
                        entry = k.files[7]
                        p.commit_exec(exc)
                        p.wait_for_launch()
                        if p.working_directory != '/a/child' or entry['handle'].read() != b'ABC':
                            os._exit(92)
                        p.report_and_exit(7, result={'stdout': 'not-for-trace'})
                    finally:
                        if os.getpid() != parent:
                            os._exit(93)
                    self.assertEqual(value, (0, 0))
                    pid = event['childPid']
                    child = p.children[pid]
                    self.assertTrue(p.resume_child(pid))
                    while not child.get('eof'):
                        if not select.select([child['pipe']], [], [], 3)[0]:
                            self.fail('no report')
                        p.read_child(child)
                    self.assertEqual(child['status'], 7 << 8)
                    self.assertEqual(json.loads(child['data']), dict(exitCode=7, error=None,
                                                                  stdout='not-for-trace', stderr=''))
                    self.assertEqual(p.reap([pid], 0), pid)
                    self.assertEqual(p.finished_children[0]['exitCode'], 7)
                    self.assertEqual(k.working_directory, '/a')
                    self.assertEqual(k.files, {})
            finally:
                for pid, child in p.children.items():
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    os.waitpid(pid, 0)
                    os.close(child['pipe'])
                    if 'resume' in child:
                        child['resume'].close()
                p.world.close_sockets()
                cleanup(k)
            self.assertEqual(fd_count(), baseline)

    def test_fork_report_and_reap(self):
        self.launch({})
        self.assertFalse(self.path.exists())
        self.launch(self.env)
        raw = self.path.read_text()
        for private in ('private-', 'not-for-trace', str(self.root), 'child/', 'argv', 'environment'):
            self.assertNotIn(private, raw)
        records = [json.loads(line) for line in raw.splitlines() if line]
        facts = next(r for r in records if r['phase'] == 'decision')
        self.assertEqual((facts['argc'], facts['envc'], facts['chdir'], facts['open']), (1, 1, 1, 1))
        groups = analyze.analyze(self.trace)['domains']
        self.assertEqual(len(groups), 1)
        task = next(t for t in groups[0]['tasks'] if t['parent'])
        self.assertEqual(task['status'], 7)
        self.assertEqual(task['host_wait'], 7 << 8)
        self.assertEqual(task['guest_wait'], 7 << 8)
        self.assertEqual(len(task['images']), 2)
        self.assertTrue(task['gate_seen'] and task['resumed'] and task['report_seen'])

    def test_loss_does_not_change_status(self):
        with patch.object(trace, '_append', side_effect=OSError(errno.ENOSPC, 'no space')):
            self.launch(self.env)
        self.assertFalse(self.path.exists())

    def test_bounded_and_private(self):
        with patch.dict(os.environ, {'LUMENWING_SPAWN_AUDIT_DIR': 'relative'}):
            self.assertIsNone(trace.start())
        with patch.dict(os.environ, self.env):
            self.path.symlink_to(self.root/'other')
            trace.start()
            self.assertFalse((self.root/'other').exists())
            self.path.unlink()
            with patch.object(trace, 'LIMIT', 1600):
                audit = trace.start()
                for _ in range(20):
                    audit.emit('exit', status=1, path='secret', error='secret')
                self.assertLessEqual(self.path.stat().st_size, 1600)
                self.assertNotIn(b'secret', self.path.read_bytes())
            before = self.path.read_bytes()
            with patch.object(trace.os, 'write', side_effect=OSError(28, 'full')):
                audit.emit('report', status=7)
            self.assertEqual(before, self.path.read_bytes())

    def test_clocks_gaps_reuse_and_overlap(self):
        rows = []
        def add(t, phase, instant, domain='c', **kw):
            rows.append(dict(clock=domain*32, task=t*32, image=t*32, ns=instant*1000000,
                             event=f'{len(rows):032x}', generation=0, phase=phase, pid=42,
                             v=1, **kw))
        add('1', 'start', 2)
        add('1', 'exit', 9, status=1)
        add('2', 'start', 4, parent='1'*32)
        add('2', 'report', 6)
        add('1', 'exit', 5, 'a', status=0)
        add('3', 'start', 6, parent='9'*32)
        lines = [json.dumps(r) for r in rows]
        result = analyze.traces([*reversed(lines), lines[0], '{"partial":', b'\xff'])
        self.assertEqual((result['duplicates'], result['malformed']), (1, 2))
        a, c = result['domains']
        self.assertIsNone(a['tasks'][0]['duration_ms'])
        self.assertEqual(c['start_to_exit_or_report']['observed_peak'], 2)
        self.assertEqual([t['status'] for t in c['tasks']], [1, None, None])
        self.assertTrue(c['tasks'][2]['missing_parent'])
        self.assertTrue(c['tasks'][1]['report_end_only'])

    def test_sanitized(self):
        data = analyze.analyze(Path(__file__).with_name('observations.json'))
        first, second = data['run-then-test'], data['fresh-test-sample']
        self.assertEqual(first['status'], {'1': 53, 'unknown': 1})
        self.assertEqual(second['status'], {'1': 10})
        self.assertEqual(first['facts']['tail_202_result_2_exit_1'], 53)
        self.assertEqual(second['registration_to_report']['duration_ms']['p50'], 2684)
        r = dict(index=2, report_present=False, exit=0)
        self.assertEqual(analyze.sample([r, r])['status'], {'unknown': 1})

    def test_concurrent_writers_and_bad_cwd(self):
        with patch.dict(os.environ, self.env, clear=True):
            p = fixture(self.root)
            self.addCleanup(cleanup, p.kernel)
            self.assertEqual(p._spawn_request(0, request(), {}, [('chdir', 'absent')], 0, None), (0, 2))
            self.assertFalse(p.children)
            with deadline():
                child = os.fork()
                if child == 0:
                    try:
                        for _ in range(80):
                            p._audit.decision(fork=True)
                    finally:
                        os._exit(0)
                try:
                    for _ in range(80):
                        p._audit.decision(fork=True)
                    self.assertEqual(os.waitpid(child, 0), (child, 0))
                except BaseException:
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(child, signal.SIGKILL)
                    with contextlib.suppress(ChildProcessError):
                        os.waitpid(child, 0)
                    raise
        result = analyze.analyze(self.path)
        self.assertEqual((result['duplicates'], result['conflicts'], result['malformed']), (0, 0, 0))
        tasks = result['domains'][0]['tasks']
        failed = next(t for t in tasks if t['rejected'])
        self.assertEqual(failed['decisions'][0]['cwd_ok'], 0)
        self.assertIsNone(failed['status'])
        self.assertGreater(len(tasks), 2)
