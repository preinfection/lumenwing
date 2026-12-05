"""Focused standalone input mapping and authenticated relay regressions."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
import arm64_simulator_input as hid


DISPLAY = dict(width=1206, height=2622, display_rotation=0)
BINDING = dict(source_epoch=252, source_token='252:851', window_id=1,
               device_udid='D766F277-7283-4DF7-9DC1-39B47B790A95')


def pointer(kind, x=32, y=76, **extra):
    return dict(DISPLAY, event=kind, x=x, y=y, **extra)


class MappingTests(unittest.TestCase):
    def test_pixel_scale_and_rotation(self):
        for width, height in [(402, 874), (804, 1748), (1206, 2622)]:
            self.assertEqual(hid.display_point(width/4, height/2, width, height, 0), (.25, .5))
        for rotation, point in [(90, (.5, .75)), (180, (.75, .5)), (270, (.5, .25))]:
            self.assertEqual(hid.display_point(25, 100, 100, 200, rotation), point)
        for x, y, rotation in [(-1, 10, 0), (100, 0, 0), (15, 200, 0), (0, 0, 45), (1, 2, True),
                               (float('nan'), 1, 0), (0, float('inf'), 0)]:
            with self.assertRaises(ValueError):
                hid.display_point(x, y, 100, 200, rotation)

    def test_requires_explicit_presentation_and_device_identity(self):
        frame = dict(DISPLAY, **BINDING, source='guest', source_epoch_verified=True, present_order_verified=True)
        self.assertEqual(hid.frame_binding(frame), BINDING)
        for flags in (dict(present_order_verified=False), dict(source='synthetic'), dict(source_epoch_verified=False)):
            with self.assertRaises(ValueError):
                hid.frame_binding(dict(frame, **flags))
        with self.assertRaises(KeyError):
            hid.frame_binding({k: v for k, v in frame.items() if k != 'device_udid'})

    def test_touch_motion_key_releases_and_home_stay_ordered(self):
        wire = []
        state = hid.InputState(lambda *event: wire.append(event))
        state.dispatch(pointer('left-down'))
        for x in range(33, 100):
            state.dispatch(pointer('left-dragged', x=x))
        state.dispatch(dict(event='key-down', scan=0x11d))
        state.dispatch(dict(event='key-down', scan=0x1e))
        state.dispatch(dict(event='key-down', scan=0x1e))  # Host repeat.
        state.dispatch(dict(event='key-down', scan=88))
        state.release()
        state.release()  # Session cleanup is idempotent.
        self.assertEqual([entry[0] for entry in wire[:68]], [hid.TOUCH_START]+[hid.TOUCH_MOVE]*67)
        self.assertEqual(wire[68:], [(hid.KEY_DOWN, 0xe4), (hid.KEY_DOWN, 4), (hid.HOME_DOWN,),
                         (hid.TOUCH_END, 0, 99/1206, 76/2622), (hid.KEY_UP, 4), (hid.KEY_UP, 0xe4),
                         (hid.HOME_UP,)])
        with self.assertRaisesRegex(ValueError, 'without a start'):
            state.dispatch(pointer('left-up'))
        self.assertEqual([hid.SCANS[code] for code in (12, 13, 28, 0x11c, 42, 54)],
                         [0x2d, 0x2e, 0x28, 0x58, 0xe1, 0xe5])

    def test_wheel_sends_a_complete_in_bounds_swipe(self):
        for lines, y in [(3, DISPLAY['height']-1), (-3, 0)]:
            wire = []
            state = hid.InputState(lambda *event: wire.append(event))
            with patch.object(hid.time, 'sleep'):
                state.dispatch(pointer('scroll-wheel', y=y, lines=lines))
            self.assertEqual([entry[0] for entry in wire], [hid.TOUCH_START,*[hid.TOUCH_MOVE]*3,hid.TOUCH_END])
            self.assertTrue(all(0 <= entry[3] < 1 for entry in wire))
            self.assertGreater((wire[-1][3]-wire[0][3])*lines, 0)
            self.assertIsNone(state.touch)


class RelayTests(unittest.TestCase):
    def test_invalid_readiness_budgets_are_rejected_before_connecting(self):
        with tempfile.TemporaryDirectory() as working, patch.object(hid.socket,'create_connection') as connect:
            path=Path(working)/'endpoint.json'
            config=dict(version=1,kind=hid.KIND,host='127.0.0.1',port=1234,token=bytes(range(32)).hex(),binding=BINDING)
            for budget in (0,-1,3601,True,1.5,'1800'):
                path.write_text(json.dumps(dict(config,readiness_seconds=budget)))
                with self.assertRaisesRegex(ValueError,'readiness budget'):
                    hid.SimulatorInputClient(path,BINDING)
            connect.assert_not_called()

    def test_viewer_close_cancels_cold_hid_readiness_wait(self):
        token = bytes(range(32))
        stopping = threading.Event()
        authenticated = threading.Event()
        result = []
        with tempfile.TemporaryDirectory() as working, socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            listener.settimeout(60)
            path = Path(working)/'endpoint.json'
            path.write_text(json.dumps(dict(version=1, kind=hid.KIND, host='127.0.0.1',
                port=listener.getsockname()[1], token=token.hex(), binding=BINDING)))

            def connect():
                try:
                    hid.SimulatorInputClient(path, BINDING, stopping)
                except InterruptedError as error:
                    result.append(str(error))

            thread = threading.Thread(target=connect)
            thread.start()
            with listener.accept()[0] as peer:
                peer.settimeout(3)
                self.assertIsNotNone(hid._authenticate(peer, token))
                authenticated.set()
                stopping.set()
                self.assertEqual(peer.recv(1), b'')
            thread.join(60)
        self.assertTrue(authenticated.is_set())
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, ['Viewer closed while waiting for the Simulator input service'])

    def test_modified_record_releases_contact_and_fails_authentication(self):
        token = bytes(range(32))
        wire = []
        errors = []
        session = type('Session', (), {'binding': BINDING})
        with tempfile.TemporaryDirectory() as working, socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            listener.settimeout(60)
            config = dict(version=1, kind=hid.KIND, host='127.0.0.1', port=listener.getsockname()[1],
                          token=token.hex(), binding=BINDING)
            path = Path(working)/'endpoint.json'
            path.write_text(json.dumps(config))

            def serve():
                try:
                    with listener.accept()[0] as peer:
                        hid._serve_viewer(peer, token, session, lambda *item: wire.append(item), lambda _: None,
                                          lambda: True)
                except ValueError as error:
                    errors.append(str(error))

            thread = threading.Thread(target=serve)
            thread.start()
            client = hid.SimulatorInputClient(path, BINDING)
            try:
                client.send(pointer('left-down', binding=BINDING, frame_sequence=5, collected_qpc_ns=120))
                original = b'{"event":"left-up","input_sequence":2}'
                modified = b'{"event":"left-up","input_sequence":3}'
                client.peer.sendall(hid.PACKET_SIZE.pack(len(modified))+modified
                                    + hid._proof(token, 'record', client.transcript, original))
                self.assertEqual(client.peer.recv(1), b'')
            finally:
                client.close()
                thread.join(60)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, ['Simulator input record failed authentication'])
        self.assertEqual([item[0] for item in wire], [0, hid.TOUCH_START, hid.TOUCH_END])

    def test_endpoint_identity_order_and_disconnect_cleanup(self):
        token = bytes(range(32))
        wire = []
        logs = []
        errors = []
        binding = type('Session', (), {'binding': BINDING})

        with tempfile.TemporaryDirectory() as working, socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            listener.settimeout(60)
            path = Path(working)/'endpoint.json'
            path.write_text(json.dumps(dict(version=1, kind=hid.KIND, host='127.0.0.1',
                port=listener.getsockname()[1], token=token.hex(), binding=BINDING,readiness_seconds=1800)))
            with self.assertRaisesRegex(ValueError, 'different presentation source'):
                hid.SimulatorInputClient(path, dict(BINDING, source_token='252:incorrect'))

            def serve():
                try:
                    peer, _ = listener.accept()
                    with peer:
                        hid._serve_viewer(peer, token, binding, lambda *event: wire.append(event), logs.append, lambda: True)
                except (EOFError, ValueError) as error:
                    errors.append(error)

            thread = threading.Thread(target=serve)
            thread.start()
            client = hid.SimulatorInputClient(path, BINDING)
            try:
                self.assertEqual(client.peer.gettimeout(),hid.HID_RECORD_SECONDS)
                client.send(pointer('left-down', binding=BINDING, frame_sequence=13, collected_qpc_ns=99))
                client.send(dict(event='key-down', scan=42, binding=BINDING, frame_sequence=13, collected_qpc_ns=101))
                client.send(pointer('left-dragged', binding=BINDING, frame_sequence=15, collected_qpc_ns=108))
                with self.assertRaises((EOFError, RuntimeError)):
                    client.send(pointer('left-up', binding=dict(BINDING, window_id=12), frame_sequence=15,
                                        collected_qpc_ns=109))
            finally:
                client.close()
                thread.join(60)
        self.assertFalse(thread.is_alive())
        self.assertEqual([event[0] for event in wire],
                         [0, hid.TOUCH_START, hid.KEY_DOWN, hid.TOUCH_MOVE, hid.TOUCH_END, hid.KEY_UP])
        self.assertEqual([row['frame_sequence'] for row in logs[1:]], [13, 13, 15])
        self.assertEqual([row['input_sequence'] for row in logs[1:]], [1, 2, 3])
        self.assertEqual(len(errors), 1)
        self.assertIn('identity', str(errors[0]))


@unittest.skipUnless(sys.platform.startswith('linux'), 'requires Linux process identity')
class SourceDiscoveryTests(unittest.TestCase):
    def test_renderer_discovery_binds_one_owned_process_and_rejects_ambiguity(self):
        program = """
import subprocess,sys,time
children=[subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']) for _ in range(2)]
print(*(str(child.pid) for child in children),flush=True)
try:
    time.sleep(30)
finally:
    for child in children:
        child.terminate()
        child.wait()
"""
        with tempfile.TemporaryDirectory() as working:
            run = Path(working).resolve()
            registry = run/'procs'
            registry.mkdir()
            env = dict(os.environ, LUMENWING_PROC_REGISTRY=str(registry))
            root = subprocess.Popen([sys.executable,'-c',program],env=env,start_new_session=True,
                                    stdout=subprocess.PIPE,text=True)
            try:
                first,second = map(int,root.stdout.readline().split())
                (run/'session.json').write_text(json.dumps(dict(pid=root.pid,home=str(run))))
                (registry/str(first)).write_text('/fixture/SimRenderServer')
                (registry/str(os.getpid())).write_text('/other-run/SimRenderServer')
                session = hid.wait_for_source(run,'SimRenderServer',BINDING['device_udid'],1,time.monotonic()+2)
                self.assertEqual(session.root_pid,root.pid)
                self.assertEqual(session.binding['source_epoch'],first)
                self.assertTrue(session.alive())
                (registry/str(second)).write_text('/fixture/SimRenderServer')
                with self.assertRaisesRegex(ValueError,'Multiple owned display sources'):
                    hid.wait_for_source(run,'SimRenderServer',BINDING['device_udid'],1,time.monotonic()+2)
            finally:
                if root.poll() is None:
                    os.killpg(root.pid,signal.SIGTERM)
                root.wait(timeout=3)
                root.stdout.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
