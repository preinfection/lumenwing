"""The WindowServer stand-in: reply layouts read from real SkyLight stubs, refusal of what is not understood, and real SkyLight's requests.

The handler tests pin the layouts recorded in wsl/arm64_windowserver.py and that bad requests stop rather than get a reply. They cannot
show that an inferred answer is right. Only the end-to-end test runs Apple's code, and it shows only that SkyLight sent these requests and
carried on after each reply. No window, display or pixel is involved in any of this.
"""
import ctypes
import json
import os
import plistlib
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(ROOT / 'wsl'))
from arm64_windowserver import WindowServer

NDR = bytes((0, 0, 0, 0, 1, 0, 0, 0))
CLIENT = Path(os.environ.get('LUMENWING_APPKIT_CLIENT', ROOT / 'tests/fixtures/appkit'))
C15_REQUEST = Path(os.environ.get('LUMENWING_C15_REQUEST', ROOT / 'tests/fixtures/c15-30430-request.json'))


class Kernel:
    """Only what the stand-in asks of its kernel."""
    PAGE = 16384

    def __init__(self):
        self.ports, self.records, self.next = {}, [], 0x1000
        self.audit_session = dict(asid=100, auid=501)

    def new_port(self, kind, **fields):
        self.next += 0x100
        self.ports[self.next] = dict(kind=kind, **fields)
        return self.next

    def _port(self, name):
        return self.ports[name]

    def record(self, entry):
        self.records.append(entry)

    def _audit(self):
        # Audit token of the test client: auid 501, pid 100 (index 5), as the CreateApplication check reads it.
        return struct.pack('<8I', 0, 501, 20, 501, 20, 100, 100, 1)

    def _enqueue(self, name, message):
        self.enqueued = getattr(self, 'enqueued', []) + [(name, message)]

    def _full(self, name):
        return name in getattr(self, 'full_ports', ())


def request(number, body=b'', descriptors=(), local=0x50):
    return dict(id=number, body=body, descriptors=list(descriptors), local=local)


def connect_body(name=b'org.example.app'):
    named = name + b'\0'
    return NDR + struct.pack('<II', 0, len(named)) + named + bytes(-len(named) % 4) + bytes(16)


class Handlers(unittest.TestCase):
    def c15_request(self):
        if not C15_REQUEST.is_file() and 'LUMENWING_C15_REQUEST' not in os.environ:
            self.skipTest('Set LUMENWING_C15_REQUEST to the captured c15-30430-request.json')
        return json.loads(C15_REQUEST.read_text())['request']

    def setUp(self):
        self.kernel = Kernel()
        self.server = WindowServer(self.kernel)
        self.rights = [dict(kind='port', name=1, disposition=17), dict(kind='port', name=2, disposition=17)]

    def connect(self, name=b'org.example.app'):
        return self.server.handle(request(32000, connect_body(name), self.rights))

    def test_a_new_connection_notice_is_one_way_and_checks_its_shape(self):
        # r76's real bytes, from real SkyLight's __CPSNoticeNewConnection_block_invoke under real NSLocalSavePanel.
        real = bytes.fromhex('0000000001000000000000000110000002000000')
        self.assertIsNone(self.server.handle(request(30151, real)))
        with self.assertRaisesRegex(ValueError, 'new-connection notice'):
            self.server.handle(request(30151, real[:-4]))

    def test_display_accelerator_query_reports_absence_without_a_guest_device_port(self):
        body=NDR+struct.pack('<II',self.server.DISPLAY['id'],0)
        reply=self.server.handle(request(34005,body))
        self.assertEqual(reply,dict(id=34105,body=NDR+struct.pack('<i',1000),descriptors=[]))
        with self.assertRaisesRegex(ValueError,'display accelerator query'):
            self.server.handle(request(34005,body[:-4]))

    def test_30504_refresh_timing_returns_stable_read_only_memory_without_inventing_vblank_samples(self):
        import ctypes
        # Exact scalar request captured at the live AppKit window-update stop.
        body=bytes.fromhex('000000000100000001000000')
        first=self.server.handle(request(30504,body))
        self.assertEqual((first['id'],first['body']),(30604,b''))
        self.assertEqual(len(first['descriptors']),1)
        descriptor=first['descriptors'][0]
        self.assertEqual(descriptor['disposition'],20)
        memory=self.kernel.ports[descriptor['name']]
        self.assertEqual((memory['kind'],memory['protection']),('memory_object',1))
        self.assertGreaterEqual(memory['size'],144)
        # The real timing readers reject byte136 !=1; no vblank has occurred.
        self.assertEqual(ctypes.string_at(memory['region'].address,144),bytes(144))
        self.assertEqual(self.server.handle(request(30504,body)),first)
        with self.assertRaisesRegex(ValueError,'unknown display'):
            self.server.handle(request(30504,NDR+struct.pack('<I',2)))
        with self.assertRaisesRegex(ValueError,'Malformed'):
            self.server.handle(request(30504,NDR))
        with self.assertRaisesRegex(ValueError,'Malformed'):
            self.server.handle(request(30504,body,[dict(kind='port',name=1)]))

    def test_33023_fallback_wire_layout_matches_the_advertised_software_refresh(self):
        body=bytes.fromhex('000000000100000001000000')
        reply=self.server.handle(request(33023,body))
        self.assertEqual(reply,dict(id=33123,body=NDR+struct.pack('<iQQ',0,0,16666667*3//125),descriptors=[]))
        self.assertEqual(24+len(reply['body']),52)
        self.server.DISPLAY=dict(self.server.DISPLAY,refresh=120.0)
        reply=self.server.handle(request(33023,body))
        self.assertEqual(struct.unpack_from('<QQ',reply['body'],12),(0,8333333*3//125)) # 120 Hz period, in 24 MHz mach ticks
        with self.assertRaisesRegex(ValueError,'unknown display'):
            self.server.handle(request(33023,NDR+struct.pack('<I',2)))
        with self.assertRaisesRegex(ValueError,'Malformed'):
            self.server.handle(request(33023,NDR))

    def test_33023_observed_host_timing_preserves_wire_and_reverts_when_unavailable(self):
        body=NDR+struct.pack('<I',1)
        sample=dict(phase=123456789,period=16661300,sequence=100,windows_pid=77,
                    sample_age_ns=1200,correlation_read_span_ns=200,
                    phase_correlation='Unix clocks; approximate')
        with patch.dict(os.environ,{'LUMENWING_HOST_VBLANK_FILE':'observation.json'}):
            with patch('arm64_display_timing.host_timing',return_value=sample):
                reply=self.server.handle(request(33023,body))
                self.assertEqual(reply,dict(id=33123,body=NDR+struct.pack('<iQQ',0,123456789*3//125,16661300*3//125),descriptors=[]))
                self.assertEqual(self.kernel.records[-1]['action'],'observed-dxgi-timing-fallback')
            with patch('arm64_display_timing.host_timing',return_value=None):
                reply=self.server.handle(request(33023,body))
                self.assertEqual(struct.unpack_from('<QQ',reply['body'],12),(0,16666667*3//125)) # Mach times: 24 MHz ticks

    def test_30117_empty_event_queue_uses_real_server_error_without_invented_event_bytes(self):
        self.connect()
        endpoint=self.server.connections[1]['endpoints'][0]
        reply=self.server.handle(request(30117,local=endpoint))
        self.assertEqual(reply,dict(id=30217,body=NDR+struct.pack('<i',1001),descriptors=[]))
        self.assertEqual(24+len(reply['body']),36)
        self.assertTrue(self.server.connections[1]['legacy_event_polling'])
        with self.assertRaisesRegex(ValueError,'unknown connection'):
            self.server.handle(request(30117,local=0xabcdef))
        with self.assertRaisesRegex(ValueError,'Malformed'):
            self.server.handle(request(30117,b'x',local=endpoint))

    def test_every_request_is_recorded_with_its_wire_data_before_any_answer(self):
        with self.assertRaises(ValueError):
            self.server.handle(request(31999, b'\x01\x02'))
        self.assertEqual(self.kernel.records[-1]['id'], 31999)
        self.assertEqual(self.kernel.records[-1]['body'], '0102')

    def test_an_unknown_request_stops_by_name_with_its_data_and_gets_no_reply(self):
        with self.assertRaisesRegex(ValueError, r'WindowServer request 31998 needs implementation; body=abcd'):
            self.server.handle(request(31998, b'\xab\xcd'))

    def test_new_empty_window_returns_its_id_and_retained_read_only_shared_state(self):
        shape=struct.pack('<3I',0x80000000,2,0x7fffffff)
        body=NDR+struct.pack('<IIIQI',5,len(shape),0x10000,1,0)
        message=request(30263,body,[dict(kind='ool',data=shape)])
        first=self.server.handle(message);second=self.server.handle(message)
        self.assertEqual((first['id'],first['body']), (30363,NDR+struct.pack('<5I',1,0,0,0,0)))
        self.assertEqual(struct.unpack_from('<I',second['body'],8)[0],2)
        port=self.kernel.ports[first['descriptors'][0]['name']]
        self.assertEqual((port['kind'],port['protection']),('memory_object',1))
        self.assertGreaterEqual(port['size'],176)
        self.assertEqual(self.server.windows[1]['shape'],shape)
        self.assertFalse(self.server.windows[1]['ordered'])
        ordered=self.server.handle(request(30311,NDR+struct.pack('<I',1)))
        self.assertEqual((ordered['id'],ordered['body']),(30411,NDR+struct.pack('<iB3x',0,0)))
        self.assertIsNone(self.server.windows[1]['surface'])
        with self.assertRaisesRegex(ValueError,'region length'):
            self.server.handle(request(30263,body,[dict(kind='ool',data=b'bad')]))

    def test_window_layer_context_title_and_event_mask_are_one_way_and_recorded(self):
        """30264, 30048 and 30051 with the bytes real AppKit sent in client-claude3-c10; none has a reply."""
        shape=struct.pack('<3I',0x80000000,2,0x7fffffff)
        self.server.handle(request(30263,NDR+struct.pack('<IIIQI',5,len(shape),0x10000,1,0),[dict(kind='ool',data=shape)]))
        with self.assertRaisesRegex(ValueError,'unknown layer context 1'):
            self.server.handle(request(30264,bytes.fromhex('00000000010000000100000001000000')))
        self.assertEqual(self.server.handle(request(30243))['id'],30343)
        self.assertIsNone(self.server.handle(request(30264,bytes.fromhex('00000000010000000100000001000000'))))
        self.assertEqual(self.server.windows[1]['layer_context'],1)
        title=bytes.fromhex('62706c697374303050080000000000000101000000000000000100000000000000000000000000000009')
        body=bytes.fromhex('00000000010000000100000000000000100000006b43475357696e646f775469746c65002a000000')
        self.assertIsNone(self.server.handle(request(30048,body,[dict(kind='ool',data=title)])))
        self.assertEqual(self.server.windows[1]['properties'],{'kCGSWindowTitle':''})
        with self.assertRaisesRegex(ValueError,'length differs'):
            self.server.handle(request(30048,body,[dict(kind='ool',data=title+b'x')]))
        self.assertIsNone(self.server.handle(request(30051,bytes.fromhex('000000000100000001000000deff5cee'))))
        self.assertEqual(self.server.windows[1]['event_mask'],0xee5cffde)
        with self.assertRaisesRegex(ValueError,'unknown window 2'):
            self.server.handle(request(30051,NDR+struct.pack('<II',2,0)))

    def test_30430_decodes_and_applies_the_whole_c15_transaction_then_replies(self):
        """c15's exact commit (18 operations ending 0xff): state is applied, the window is ordered front, reply 30530 rc 0."""
        saved = self.c15_request()
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)]))
        name = b'AppKitClient' + bytes(1)
        app = NDR + struct.pack('<8I', 0, 0x1001, 0, 0, 0, 100, 0, len(name)) + name + bytes(-len(name) % 4) + struct.pack('<B3xII', 0, 0, 16)
        commit = request(30430, bytes.fromhex(saved['body']), [dict(kind='ool', data=b'')])
        with self.assertRaisesRegex(ValueError, 'unregistered process'):
            self.server.handle(commit)
        self.server.handle(request(30283, app))
        reply = self.server.handle(commit)
        self.assertEqual((reply['id'], reply['body']), (30530, NDR + struct.pack('<i', 0)))
        window = self.server.windows[1]
        self.assertTrue(window['ordered'])
        self.assertEqual(self.server.handle(request(30311,NDR+struct.pack('<I',1)))['body'],NDR+struct.pack('<iB3x',0,1))
        spaces=self.server.handle(request(30325,NDR+struct.pack('<II',0x40007,1),[dict(kind='ool',data=struct.pack('<I',1))]))
        self.assertEqual(spaces['body'],NDR+struct.pack('<I',1))
        self.assertEqual(spaces['descriptors'][0]['data'],struct.pack('<Q',self.server.desktop_space))
        self.assertEqual(self.server.handle(request(30325,NDR+struct.pack('<II',0x30007,1),[dict(kind='ool',data=struct.pack('<I',1))]))['descriptors'],spaces['descriptors'])
        self.assertEqual(window['origin'], (0, 800))
        self.assertEqual(window['corner_radius'], 16)
        self.assertEqual(len(window['shadow']), 22)
        self.assertEqual(window['regions']['SetWindowShape'].hex(),
                         '0000008002000000000000000400000000000000010000001c00000002000000ffffff7f')
        # 30568 registers the completion port for transaction 1; it was applied, so one bare message goes there at once.
        self.kernel.ports[0x7703] = dict(kind='guest')
        self.assertIsNone(self.server.handle(request(30568, NDR + struct.pack('<II', 1, 0), [dict(kind='port', name=0x7703, disposition=17)])))
        (port, sent), = self.kernel.enqueued
        self.assertEqual((port, sent.id, sent.body, sent.descriptors), (0x7703, 30668, b'', []))
        # The native alternate commit path registers before application. Keep
        # its port pending and send nothing until a real transaction applies.
        self.assertIsNone(self.server.handle(request(30568, NDR + struct.pack('<II', 2, 0), [dict(kind='port', name=0x7703, disposition=17)])))
        self.assertEqual(len(self.kernel.enqueued),1)
        self.assertNotIn('signalled',self.server.transaction_ports[(0x50,2)])
        second=bytearray(bytes.fromhex(saved['body']));struct.pack_into('<I',second,8,2)
        self.server.handle(request(30430,bytes(second),[dict(kind='ool',data=b'')]))
        self.assertEqual(len(self.kernel.enqueued),2)
        self.assertTrue(self.server.transaction_ports[(0x50,2)]['signalled'])
        # A stream with an opcode whose layout has not been read stops instead of being skipped.
        body = bytearray(bytes.fromhex(saved['body'])); body[24] = 0x99
        with self.assertRaisesRegex(ValueError, 'opcode 0x99 at offset 0 is not implemented'):
            self.server.handle(request(30430, bytes(body), [dict(kind='ool', data=b'')]))

    def test_a_stream_sls_transaction_commit_ca_dropped_is_applied_at_its_30568(self):
        """Real SkyLight hands a window change that goes with a CA commit to the connection's CAContext and, with none here, drops it: only
        30568 arrives. The stream read at sls_transaction_commit_ca entry is applied there and its completion port answered once."""
        class Machine:
            hooks = []
            memory = {}
            def hook_add(self, kind, callback, begin, end): self.hooks.append((callback, begin, end)); return 1
            def ctl_flush_tb(self): pass
            def reg_read(self, register): return 0x1000
            def mem_read(self, address, size): return self.memory[address][:size]
        machine = Machine()
        self.kernel.machine = machine
        self.kernel.read = lambda address, size: WindowServer.CA_COMMIT_PROLOGUE if address == WindowServer.CA_COMMIT_ENTRY else b''
        endpoint = self.server.handle(request(32000, connect_body(), self.rights))['descriptors'][0]['name']
        (callback, begin, end), = machine.hooks
        self.assertEqual((begin, end), (WindowServer.CA_COMMIT_ENTRY,) * 2)
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)]))
        stream = bytes.fromhex('0110010100')  # OrderWindow window 1, place 1 (above), relative 0; no END, as measured at that entry
        machine.memory = {0x1010: struct.pack('<II', 1, 9), 0x1020: struct.pack('<QQ', 0x2000, len(stream)), 0x2000: stream}
        callback(machine, begin, 4, None)
        self.assertFalse(self.server.windows[1].get('ordered'))
        self.kernel.ports[0x7703] = dict(kind='guest')
        self.assertIsNone(self.server.handle(request(30568, NDR + struct.pack('<II', 9, 0), [dict(kind='port', name=0x7703, disposition=17)], local=endpoint)))
        self.assertTrue(self.server.windows[1]['ordered'])
        (port, sent), = [entry for entry in self.kernel.enqueued if entry[0] == 0x7703]
        self.assertEqual((port, sent.id), (0x7703, 30668))
        self.assertTrue(self.server.transaction_ports[(endpoint, 9)]['signalled'])
        self.assertEqual(self.server.ca_transactions, {})

    def test_a_window_placed_relative_to_another_follows_it(self):
        # Xcode's New Project menu (2026-12-07): window 8 is moved under the button; window 9, the drawn menu, only gets
        # SetWindowOriginRelativeToWindow {8, 9, -75, -75}, and must sit 75 points up and left of window 8, moving with it.
        for ident in (8, 9):
            self.server.windows[ident] = dict(id=ident, ordered=False)
        self.server.windows[8]['origin'] = (685, 346)
        self.server.apply_transaction_operation('SetWindowOriginRelativeToWindow', dict(window=8, relative=9, x=-75, y=-75, option=0))
        self.assertEqual(self.server.windows[9]['origin'], (610, 271))
        self.server.DISPLAY_CHANGED_SEED = 7
        self.server.apply_transaction_operation('MoveWindowOnMatchingDisplayChangedSeed', dict(window=8, seed=7, x=100, y=200))
        self.assertEqual(self.server.windows[9]['origin'], (25, 125))
        # The chain from the Welcome window: 1 places 8 at +(285, 286), and 9 follows 8.
        self.server.windows[1] = dict(id=1, ordered=True, origin=(400, 60))
        self.server.apply_transaction_operation('SetWindowOriginRelativeToWindow', dict(window=1, relative=8, x=285, y=286, option=0))
        self.assertEqual((self.server.windows[8]['origin'], self.server.windows[9]['origin']), ((685, 346), (610, 271)))

    def test_a_menus_unordered_content_is_drawn_in_its_glass_windows_place_without_redirecting_input(self):
        # New Project's menu (2026-12-07): 9 (glass, shadow) is ordered above 8 (the items), which places it, and 8 is never ordered.
        import json, os, tempfile
        shape = lambda w, h: struct.pack('<II', 0x80000000, 2) + struct.pack('<IIIIII', 0, 4, 0, w, h, 2) + struct.pack('<I', 0x7fffffff)
        with tempfile.TemporaryDirectory() as folder:
            os.environ['LUMENWING_CA_CAPTURE_DIR'] = folder
            try:
                self.server.windows[8] = dict(id=8, ordered=False, layer_context=10, origin=(685, 346), level=101,
                                              regions=dict(SetWindowShape=shape(152, 141)),
                                              state=dict(SetWindowOriginRelativeToWindow=dict(window=8, relative=9, x=-75, y=-75, option=0)))
                self.server.windows[9] = dict(id=9, ordered=True, layer_context=9, origin=(610, 271), level=101, order=('above', 8),
                                              regions=dict(SetWindowShape=shape(302, 291)))
                self.server.stack = [9]
                self.server.publish_layout()
                with open(os.path.join(folder, 'windows.json')) as layout:
                    rows = json.load(layout)['windows']
            finally:
                del os.environ['LUMENWING_CA_CAPTURE_DIR']
        self.assertEqual([(r['window'], r['context'], r['x'], r['y'], r['width'], r['height'], r['level']) for r in rows], [(8, 10, 685, 346, 152, 141, 101)])
        self.assertFalse(self.server.windows[8]['ordered'])  # drawn only: AppKit is told nothing
        # Drawing in the glass window's stacking position does not change the
        # input's target or its coordinates in the published content window.
        recorded = []
        self.server.queue_datagram = lambda *arguments: None
        self.server.encode_event_record = lambda *arguments: b''
        original = self.server.kernel.record
        self.server.kernel.record = recorded.append
        try:self.server.post_mouse_event(1, 1, 76, 17, 8)
        finally:self.server.kernel.record = original
        self.assertEqual([(e['window'], e['x'], e['y']) for e in recorded if e.get('action') == 'mouse'], [(8, 76, 17)])

    def test_modal_alert_input_keeps_the_panel_as_target_instead_of_its_glass_effect_window(self):
        # Live Xcode H, 2026-12-09: NSApp's modalWindow is _NSAlertPanel 14;
        # window 15 is AppKit._NSGlassEffectWindow. Redirecting 14 to 15 sends
        # OK clicks to NSView/NSResponder mouseDown, never the alert's button.
        self.server.windows[14] = dict(id=14, origin=(510, 144))
        self.server.windows[15] = dict(id=15, origin=(435, 69))
        self.server.carried_by = {14: 15}
        encoded=[]
        self.server.encode_event_record = lambda *args: encoded.append(args) or b'event'
        self.server.queue_datagram = lambda *args: None
        self.server.post_mouse_event(1, 1, 190, 268, 14)
        self.assertEqual(encoded[0][1:3], ((700, 412), (190, 268)))
        self.assertEqual(encoded[0][5], 14)
        self.assertEqual(encoded[0][-1][91], 14)

    def test_set_window_warp_reads_its_mesh_size_from_a_real_dropped_stream(self):
        """Transaction 15 of xcode-wintest3-1207, read at sls_transaction_commit_ca entry: SetWindowWarp 0x11 is window, columns, rows (0x18273d404)."""
        from arm64_skylight_transaction import decode
        stream = bytes.fromhex('0f10014008000000001001000010010000111001000003100110010086100100')
        self.assertEqual([name for name, _ in decode(stream + b'\xff')], ['SetWindowTransform', 'SetWindowWarp', 'SetWindowAlpha', 'SetWindowContentBlurRadius'])
        self.assertEqual(decode(bytes.fromhex('11100110021001') + bytes.fromhex('00') * 8 + b'\xff')[0][1], dict(window=1, columns=2, rows=1, mesh=[0] * 8))

    def test_30429_applies_real_xcodes_async_commit_and_sends_no_reply(self):
        """r49's exact bytes, from -[NSWindow _doOrderWindow:]: one SetWindowTransform for window 1. One-way, so no reply; the completion port still gets its message."""
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)]))
        body = bytes.fromhex('0000000001000000030000002600000000000000340000000f10014008000000400800000088414cae202657f03f0000884f70f404474ff03f8840dfd9a8ef6c14c08880a86e87ea7618c0ff00000000')
        self.kernel.ports[0x7703] = dict(kind='guest')
        self.assertIsNone(self.server.handle(request(30568, NDR + struct.pack('<II', 3, 0), [dict(kind='port', name=0x7703, disposition=17)])))
        self.assertEqual(getattr(self.kernel, 'enqueued', []), [])
        self.assertIsNone(self.server.handle(request(30429, body, [dict(kind='ool', data=b'')])))
        state = self.server.windows[1]['state']['SetWindowTransform']
        self.assertEqual((state['v1'], state['v2'], state['v3'], state['v4'], state['v5']), (0x08000000, 0x08000000, struct.unpack('<d', bytes.fromhex('414cae202657f03f'))[0], 0, 0))
        self.assertEqual(len(self.kernel.enqueued), 1)
        self.assertFalse(self.server.windows[1]['ordered'])
        # Over the inline limit the stub enforces, and with a reply port it is not this message.
        too_long = bytearray(body); struct.pack_into('<I', too_long, 20, 16385)
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            self.server.handle(request(30429, bytes(too_long), [dict(kind='ool', data=b'')]))
        with self.assertRaisesRegex(ValueError, 'reply port'):
            self.server.handle(dict(request(30429, body, [dict(kind='ool', data=b'')]), remote=0x99))

    def test_30225_toolbar_popover_preserves_and_replaces_its_event_region_without_reply(self):
        self.server.windows[17]=dict(id=17)
        body=bytes.fromhex('00000000010000001100000024000000')
        region=bytes.fromhex('00000080020000000d000000040000000d000000570000005700000002000000ffffff7f')
        self.assertIsNone(self.server.handle(request(30225,body,[dict(kind='ool',data=region)])))
        self.assertEqual(self.server.windows[17]['regions']['SetWindowEventShape'],region)
        replacement=struct.pack('<9i',-0x80000000,2,0,4,0,10,10,2,0x7fffffff)
        self.server.handle(request(30225,body,[dict(kind='ool',data=replacement)]))
        self.assertEqual(self.server.windows[17]['regions']['SetWindowEventShape'],replacement)
        self.assertFalse(getattr(self.kernel,'enqueued',[]))

    def test_30225_rejects_malformed_or_unknown_window_without_changing_state(self):
        self.server.windows[17]=dict(id=17)
        body=NDR+struct.pack('<II',17,4)
        descriptor=dict(kind='ool',data=bytes(4))
        bad=[request(30225,body[:-1],[descriptor]),
             request(30225,bytes(8)+body[8:],[descriptor]),
             request(30225,body,[]),
             request(30225,body,[dict(kind='port',name=1)]),
             request(30225,body,[dict(kind='ool',data=b'')]),
             dict(request(30225,body,[descriptor]),remote=123),
             request(30225,NDR+struct.pack('<II',99,4),[descriptor])]
        for message in bad:
            with self.subTest(message=message),self.assertRaises(ValueError):
                self.server.handle(message)
            self.assertEqual(self.server.windows[17],dict(id=17))

    def test_30562_says_no_keyboard_was_used_and_30226_keeps_the_layout(self):
        reply = self.server.handle(request(30562))
        self.assertEqual((reply['id'], reply['body']), (30662, NDR + struct.pack('<ii', 0, 0)))
        layout = bytes(range(32))
        self.assertIsNone(self.server.handle(request(30226, NDR + struct.pack('<I', len(layout)), [dict(kind='ool', data=layout)])))
        self.assertEqual(self.server.key_translation_table, layout)
        with self.assertRaisesRegex(ValueError, 'differs from its descriptor'):
            self.server.handle(request(30226, NDR + struct.pack('<I', 4), [dict(kind='ool', data=layout)]))

    def test_30013_answers_the_level_the_window_was_given(self):
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)]))
        ask = request(30013, NDR + struct.pack('<I', 1))
        self.assertEqual(self.server.handle(ask)['body'], NDR + struct.pack('<ii', 0, 0))
        self.server.windows[1]['level'] = 8
        reply = self.server.handle(ask)
        self.assertEqual((reply['id'], reply['body']), (30113, NDR + struct.pack('<ii', 0, 8)))
        self.assertEqual(self.server.handle(request(30013, NDR + struct.pack('<I', 9)))['body'], NDR + struct.pack('<i', 1000))

    def test_structural_region_updates_are_kept_on_the_region(self):
        """30395 with r49's exact bytes; 30394, 30396, 30397 and 30398 in the layouts their stubs write. One-way, so no replies; a region not installed stops."""
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)]))
        first = self.server.handle(request(30445, NDR + struct.pack('<Q', 1000)))
        ident = struct.unpack_from('<Q', first['body'], 12)[0]
        old = bytes.fromhex('0000008002000000000000000400000000000000e00100007802000002000000ffffff7f')
        new = bytes.fromhex('0000008002000000000000000400000000000000e00100007402000002000000ffffff7f')
        self.assertIsNone(self.server.handle(request(30393, NDR + struct.pack('<IIQIIB3xQ', 1, 1, 0, 0, len(old), 0, ident), [dict(kind='ool', data=old)])))
        self.assertIsNone(self.server.handle(request(30395, NDR + struct.pack('<QI', ident, len(new)), [dict(kind='ool', data=new)])))
        region = self.server.tracking_regions[ident]
        self.assertEqual(region['shape'], new)
        self.assertIsNone(self.server.handle(request(30396, NDR + struct.pack('<Qqq', ident, -3, 40))))
        self.assertIsNone(self.server.handle(request(30397, NDR + struct.pack('<QQ', ident, 7))))
        self.assertIsNone(self.server.handle(request(30398, NDR + struct.pack('<QI', ident, 0x12))))
        self.assertEqual((region['x'], region['y'], region['level'], region['event_mask']), (-3, 40, 7, 0x12))
        self.assertIsNone(self.server.handle(request(30400, NDR + struct.pack('<Q6f', ident, 1, 0, 0, 1, 5, 6))))
        self.assertEqual((region['child_a'], region['child_d'], region['child_tx'], region['child_ty']), (1, 1, 5, 6))
        with self.assertRaisesRegex(ValueError, 'differs from its descriptor'):
            self.server.handle(request(30395, NDR + struct.pack('<QI', ident, 4), [dict(kind='ool', data=new)]))
        self.assertIsNone(self.server.handle(request(30394, NDR + struct.pack('<Q', ident))))
        self.assertNotIn(ident, self.server.tracking_regions)
        with self.assertRaisesRegex(ValueError, 'unknown tracking region'):
            self.server.handle(request(30397, NDR + struct.pack('<QQ', ident, 7)))

    def test_a_visible_window_tells_its_context_region_is_unoccluded_once(self):
        """Real AppKit's clickjacking guard keeps a save panel's default button off until notification 1319. Bytes from real handlers: 16 bytes, u32 context, u32 0, u64 token."""
        self.kernel.ports[1] = dict(kind='guest')
        endpoint = self.connect()['descriptors'][0]['name']
        self.server.windows[7] = dict(endpoint=endpoint, visible=False, layer_context=9)
        # Registered while not visible: nothing yet.
        self.server.handle(request(30379, NDR + struct.pack('<III', 2, 1318, 1319), local=endpoint))
        self.assertEqual(self.server.handle(request(30117, local=endpoint))['body'], NDR + struct.pack('<i', 1001))
        # Ordered in: told once, however often it is asked again.
        self.server.windows[7]['visible'] = True
        self.server.update_unobscured(); self.server.update_unobscured()
        record = self.server.handle(request(30117, local=endpoint))['descriptors'][0]['data']
        self.assertEqual(struct.unpack_from('<5I', record), (1, 28, 1319, self.server.notification_sequence, 0))
        self.assertEqual(len(record), 8 + 12 + 16)
        self.assertEqual(struct.unpack_from('<II', record, 20), (9, 0))
        self.assertGreater(struct.unpack_from('<Q', record, 28)[0], 0)
        self.assertEqual(self.server.handle(request(30117, local=endpoint))['body'], NDR + struct.pack('<i', 1001))
        # Ordered out: covered again, 1318.
        self.server.windows[7]['visible'] = False
        self.server.update_unobscured()
        record = self.server.handle(request(30117, local=endpoint))['descriptors'][0]['data']
        self.assertEqual(struct.unpack_from('<3I', record, 8), (1318, self.server.notification_sequence, 0))
    def test_30479_validates_the_issued_unobscured_security_token_until_occluded(self):
        self.kernel.ports[1] = dict(kind='guest')
        endpoint = self.connect()['descriptors'][0]['name']
        self.server.windows[12] = dict(endpoint=endpoint, visible=True, layer_context=12)
        self.server.handle(request(30379, NDR + struct.pack('<III', 2, 1318, 1319), local=endpoint))
        record = self.server.handle(request(30117, local=endpoint))['descriptors'][0]['data']
        token, = struct.unpack_from('<Q', record, 28)
        for check, expected in ((token, 1), (token + 5, 1), (token - 1, 0)):
            reply = self.server.handle(request(30479, NDR + struct.pack('<IQ', 12, check), local=endpoint))
            self.assertEqual(reply, dict(id=30579, body=NDR + struct.pack('<iB3x', 0, expected), descriptors=[]))
            self.assertEqual(24 + len(reply['body']), 40)
        # Unknown context or occluded again (1318) returns valid=0.
        self.assertEqual(self.server.handle(request(30479, NDR + struct.pack('<IQ', 99, token), local=endpoint))['body'], NDR + struct.pack('<iB3x', 0, 0))
        self.server.windows[12]['visible'] = False
        self.server.update_unobscured()
        self.assertEqual(self.server.handle(request(30479, NDR + struct.pack('<IQ', 12, token), local=endpoint))['body'], NDR + struct.pack('<iB3x', 0, 0))
        with self.assertRaisesRegex(ValueError, 'unknown connection'):
            self.server.handle(request(30479, NDR + struct.pack('<IQ', 12, token), local=0xdead))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            self.server.handle(request(30479, NDR + struct.pack('<I', 12), local=endpoint))
    def test_a_window_on_a_connection_that_did_not_register_is_not_told(self):
        self.kernel.ports[1] = dict(kind='guest')
        endpoint = self.connect()['descriptors'][0]['name']
        self.server.windows[7] = dict(endpoint=endpoint, visible=True, layer_context=9)
        self.server.update_unobscured()
        self.assertEqual(self.server.handle(request(30117, local=endpoint))['body'], NDR + struct.pack('<i', 1001))
        self.assertNotIn(9, self.server.unobscured_told)
    def test_ordering_a_window_queues_912_visible_and_30117_delivers_it_once(self):
        """After c15's commit orders window 1, the connection that registered 912 has a record {1, 16, {912, seq, 0, wid}} queued.
        The client takes it by asking with 30117: reply 30217, one OOL buffer, NDR, u32 size (read from SkyLight's CGSSnarfAndDispatchDatagrams)."""
        saved = self.c15_request()
        self.kernel.ports[1] = dict(kind='guest')
        endpoint = self.connect()['descriptors'][0]['name']
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)], local=endpoint))
        name = b'AppKitClient' + bytes(1)
        app = NDR + struct.pack('<8I', 0, 0x1001, 0, 0, 0, 100, 0, len(name)) + name + bytes(-len(name) % 4) + struct.pack('<B3xII', 0, 0, 16)
        self.server.handle(request(30283, app, local=endpoint))
        # Without a registration for 912 nothing is posted.
        self.server.handle(request(30430, bytes.fromhex(saved['body']), [dict(kind='ool', data=b'')], local=endpoint))
        self.assertEqual(self.server.handle(request(30117, local=endpoint))['body'], NDR + struct.pack('<i', 1001))
        self.assertTrue(self.server.windows[1]['visible'])
        # A fresh window on a connection that registered 912 (and 913) receives exactly one datagram.
        self.server.handle(request(30379, NDR + struct.pack('<III', 2, 913, 912), local=endpoint))
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)], local=endpoint))
        # OrderWindowGroupFrontConditionally (0x5d): window 2, argument 0, PSN high 0, low 0x1001; then the 0xff end.
        stream = bytes((0x5d, 0x10, 0x02, 0x00, 0x00, 0x20, 0x10, 0x01, 0xff))
        commit = NDR + struct.pack('<IQI', 2, 20, len(stream)) + stream + bytes(-len(stream) % 4) + struct.pack('<I', 0)
        self.server.handle(request(30430, commit, [dict(kind='ool', data=b'')], local=endpoint))
        # Only the bare "datagrams available" ping is sent unasked (id 0, no body); the record itself travels in 30217.
        (port, ping), = self.kernel.enqueued
        self.assertEqual((port, ping.id, ping.body, ping.descriptors, ping.bits), (1, 0, b'', [], 0))
        reply = self.server.handle(request(30117, local=endpoint))
        record = reply['descriptors'][0]['data']
        self.assertEqual(reply['id'], 30217)
        self.assertEqual(reply['body'], NDR + struct.pack('<I', len(record)))
        self.assertEqual(struct.unpack('<6I', record), (1, 16, 912, self.server.notification_sequence, 0, 2))
        # Delivered once: the next ask is empty again.
        self.assertEqual(self.server.handle(request(30117, local=endpoint))['body'], NDR + struct.pack('<i', 1001))

    def test_datagram_ping_is_one_bare_id_0_message_per_undrained_batch(self):
        """send_datagram_available_ping (0x1828d7714): 24-byte header, id 0, COPY_SEND, SEND_TIMEOUT 0. Pinged when a record
        goes into an empty buffer; no second ping until 30117 drains it; a full client queue drops the ping (timeout 0)."""
        self.kernel.ports[1] = dict(kind='guest')
        endpoint = self.connect()['descriptors'][0]['name']
        owner = next(n for n, c in self.server.connections.items() if endpoint in c['endpoints'])
        self.server.handle(request(30379, NDR + struct.pack('<II', 1, 912), local=endpoint))
        self.assertTrue(self.server.post_connection_notification(owner, 912, struct.pack('<I', 1)))
        self.assertTrue(self.server.post_connection_notification(owner, 912, struct.pack('<I', 2)))
        (port, ping), = self.kernel.enqueued
        self.assertEqual((port, ping.id, ping.body, ping.descriptors, ping.destination_type), (1, 0, b'', [], 17))
        # Undrained and the outstanding ping 10 s old: the next write pings again (write_datagram 0x1828d1cd0..cf4).
        self.server.connections[owner]['ping_sent_ns'] -= 10_000_000_001
        self.assertTrue(self.server.post_connection_notification(owner, 912, struct.pack('<I', 9)))
        self.assertEqual(len(self.kernel.enqueued), 2)
        self.kernel.enqueued = self.kernel.enqueued[:1]
        data = self.server.handle(request(30117, local=endpoint))['descriptors'][0]['data']
        self.assertEqual(len(data), 3 * (8 + 16))
        # Drained: the next record pings again.
        self.server.post_connection_notification(owner, 912, struct.pack('<I', 3))
        self.assertEqual(len(self.kernel.enqueued), 2)
        self.server.handle(request(30117, local=endpoint))
        # A full client queue drops the ping (real send timeout 0); the record still waits for 30117.
        self.kernel.full_ports = {1}
        self.server.post_connection_notification(owner, 912, struct.pack('<I', 4))
        self.assertEqual(len(self.kernel.enqueued), 2)
        self.assertEqual(self.kernel.records[-2]['reason'], 'queue full (send timeout 0)')
        self.assertEqual(self.server.handle(request(30117, local=endpoint))['id'], 30217)
        # A type the connection did not register is neither queued nor pinged.
        self.assertFalse(self.server.post_connection_notification(owner, 913, struct.pack('<I', 1)))

    def test_a_mouse_click_is_a_type_0_datagram_in_tokenized_coding_only_when_asked(self):
        """post_mouse_event writes the SLS::TokenizedCoding v2 stream read from the real encoder (tokens count<<16|kind<<12|id,
        big-endian) as datagram type 0, pings once, and 30117 hands it over. Expected bytes are built from the read token table."""
        self.kernel.ports[1] = dict(kind='guest')
        endpoint = self.connect()['descriptors'][0]['name']
        owner = next(n for n, c in self.server.connections.items() if endpoint in c['endpoints'])
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)], local=endpoint))
        self.assertFalse(getattr(self.kernel, 'enqueued', []))         # nothing is sent unasked
        with self.assertRaisesRegex(ValueError, 'no known position'):
            self.server.post_mouse_event(owner, 1, 10, 20, 1)
        self.server.windows[1]['origin'] = (100, 352)
        with self.assertRaisesRegex(ValueError, 'not a mouse type'):
            self.server.post_mouse_event(owner, 10, 10, 20, 1)
        with self.assertRaisesRegex(ValueError, 'unknown window 9'):
            self.server.post_mouse_event(owner, 1, 10, 20, 9)
        self.assertEqual(self.server.post_mouse_event(owner, 1, 10, 20, 1), 1)
        self.assertEqual(self.server.post_mouse_event(owner, 2, 10, 20, 1), 1)
        (port, ping), = self.kernel.enqueued                            # one ping for the undrained pair
        self.assertEqual((port, ping.id, ping.body), (1, 0, b''))
        data = self.server.handle(request(30117, local=endpoint))['descriptors'][0]['data']
        records = []
        while data:
            kind, length = struct.unpack_from('<II', data)
            records.append((kind, data[8:8 + length])); data = data[8 + length:]
        self.assertEqual([k for k, _ in records], [0, 0])
        down = records[0][1]
        time_ns = struct.unpack_from('>Q', down, 4 + 8 + 8 + 8 + 12 + 12 + 4)[0]
        expected = WindowServer.encode_event_record(1, (110, 372), (10, 20), time_ns, 0, 1, owner,
                                                    {0: 1, 60: 1, 1: 1, 2: 255, 3: 0, 91: 1, 92: 1})
        self.assertEqual(down[:12], struct.pack('>I', 2) + struct.pack('>II', 0x14035, 0))
        self.assertIn(struct.pack('>Iff', 0x2C038, 110, 372) + struct.pack('>Iff', 0x2C039, 10, 20), down)
        self.assertEqual(down, expected)
        self.assertGreater(time_ns, 0)
        self.assertEqual(struct.unpack_from('>II', records[1][1], 20), (0x14037, 2))   # then left mouse up
        self.assertIn(struct.pack('>II', 0x14000, 1), records[1][1])
        self.assertIn(struct.pack('>II', 0x1403C, 1), records[1][1])

    def test_interleaved_mouse_buttons_keep_their_press_numbers_through_motion(self):
        self.server.windows[1]={'origin': (0, 0)}
        self.server.queue_datagram=lambda owner, kind, data: None
        post=self.server.post_mouse_event
        self.assertEqual(post(1, 1, 10, 20, 1, click_state=2), 1)
        self.assertEqual(post(1, 3, 10, 20, 1), 2)
        self.assertEqual(post(1, 5, 11, 21, 1), 3)
        self.assertEqual(post(1, 6, 12, 22, 1), 1)
        self.assertEqual(post(1, 4, 12, 22, 1), 2)
        self.assertEqual(post(1, 2, 12, 22, 1), 1)
        self.assertEqual(post(1, 1, 12, 22, 1), 4)

    def test_pointer_matches_delivered_coordinates_before_dispatch(self):
        self.server.windows[7]={'origin': (0, 24)}
        name=self.server.handle(request(32006))['descriptors'][0]['name']
        page=self.kernel.ports[name]['region']
        page.write(8,b'untouched')
        seen=[]
        def receive(owner, kind, payload):
            # The event token is big-endian. The shared display point is
            # little-endian, matching SLSCurrentInputPointerPosition.
            self.assertEqual(struct.unpack_from('>I',payload,28)[0],0x2c038)
            point=struct.unpack_from('>ff',payload,32)
            self.assertEqual(struct.unpack('<ff',ctypes.string_at(page.address,8)),point)
            self.assertEqual(ctypes.string_at(page.address+8,9),b'untouched')
            seen.append(point)
        self.server.queue_datagram=receive
        for event in (5,1,2):self.server.post_mouse_event(1,event,344,757,7)
        self.server.post_mouse_event(1,6,-2.75,10.5,7)
        self.server.post_scroll_event(1,7,2.5,13,1)
        self.assertEqual(seen,[(344,781)]*3+[(-2.75,34.5),(2.5,37)])

    def test_pointer_survives_late_mapping_and_independent_page_replacement(self):
        self.server.windows[7]={'origin': (-120, 50)}
        self.server.queue_datagram=lambda *args: None
        def pages():
            return [item['name'] for item in self.server.handle(request(32006))['descriptors']]
        def read(name):
            return struct.unpack('<ff',ctypes.string_at(self.kernel.ports[name]['region'].address,8))
        self.server.post_mouse_event(1,5,18.5,8,7)
        first,hid=pages()
        self.assertEqual(read(first),(-101.5,58))
        self.kernel.ports[hid]['kind']='dead'
        self.server.post_mouse_event(1,1,23,31,7)
        self.assertEqual(read(first),(-97,81))
        same,new_hid=pages()
        self.assertEqual(first,same)
        self.assertNotEqual(hid,new_hid)
        self.kernel.ports[first]['kind']='dead'
        self.server.post_mouse_event(1,2,25,33,7)
        self.assertEqual(ctypes.string_at(self.kernel.ports[new_hid]['region'].address+0x194,1),b'\x00')
        replacement,same_hid=pages()
        self.assertEqual(same_hid,new_hid)
        self.assertEqual(read(replacement),(-95,83))

    def test_hid_button_state_survives_late_mapping_and_tracks_release(self):
        self.server.windows[1]={'origin': (0, 0)}
        self.server.queue_datagram=lambda owner, kind, data: None
        self.server.post_mouse_event(1, 3, 10, 20, 1)
        reply=self.server.handle(request(32006))
        hid_name=reply['descriptors'][1]['name']
        page=self.kernel.ports[hid_name]['region'].address
        self.assertEqual(ctypes.string_at(page+0x194,2),b'\x00\x01')
        self.server.post_mouse_event(1, 1, 10, 20, 1)
        self.server.post_mouse_event(1, 6, 12, 22, 1)
        self.assertEqual(ctypes.string_at(page+0x194,2),b'\x01\x01')
        self.server.post_mouse_event(1, 4, 12, 22, 1)
        self.assertEqual(ctypes.string_at(page+0x194,2),b'\x01\x00')
        self.kernel.ports[hid_name]['kind']='dead'
        replacement=self.server.handle(request(32006))['descriptors'][1]['name']
        self.assertNotEqual(replacement,hid_name)
        new_page=self.kernel.ports[replacement]['region'].address
        self.assertEqual(ctypes.string_at(new_page+0x194,2),b'\x01\x00')
        self.server.post_mouse_event(1, 2, 12, 22, 1)
        self.assertEqual(ctypes.string_at(new_page+0x194,2),b'\x00\x00')

    def test_29014_console_devices_is_one_kept_port_and_the_same_devices_dictionary_as_30456(self):
        """_XGetConsoleDevices (0x182b1f450): reply 29114, two descriptors: a send right to one server-kept port (the same
        on every ask), then OOL property-list bytes whose size follows NDR. Messages to that port stop by name."""
        first = self.server.handle(request(29014))
        second = self.server.handle(request(29014))
        self.assertEqual(first['id'], 29114)
        port, data = first['descriptors']
        self.assertEqual(port['disposition'], 20)
        self.assertEqual(second['descriptors'][0]['name'], port['name'])
        self.assertEqual(plistlib.loads(data['data']), {})
        self.assertEqual(first['body'], NDR + struct.pack('<I', len(data['data'])))
        self.assertEqual(data['data'], self.server.handle(request(30456))['descriptors'][0]['data'])
        with self.assertRaisesRegex(ValueError, 'Malformed WindowServer console-devices request'):
            self.server.handle(request(29014, b'x'))
        with self.assertRaisesRegex(ValueError, 'console-devices port is not implemented'):
            self.kernel.ports[port['name']]['handler'](request(5))

    def test_event_encoder_matches_apples_own_cgeventcreatedata_bytes(self):
        """Real CGEventCreateMouseEvent(NULL, kCGEventLeftMouseDown, (110, 372), left) + CGEventCreateData, measured in
        work/claude-3/cgevent/probe.py run cg-2 (real CoreGraphics). The same event from encode_event_record must be identical."""
        apple = bytes.fromhex(
            '000000020001403500000000000140360000000000014037000000010002c03842dc000043ba00000002c039000000000000000000'
            '01003a00000000000000000001403b00000000000140330000000000014034000000000001406a000000000001406b000000000001'
            '4007000000000001400000000000000140010000000100014002000000ff000140030000000000014004000000000001400500000000'
            '000140060000000000014059000000000001405a000000000001405b000000000001405c000000000001406c000000010001403c0000'
            '00000001003d00000000000000000001003e00000000000000000001403f00000000')
        ours = WindowServer.encode_event_record(1, (110, 372), (0, 0), 0, 0, 0, 0, {1: 1, 2: 255})
        self.assertEqual(ours.hex(), apple.hex())

    def test_30365_persistence_lists_are_an_empty_dictionary_for_known_windows(self):
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)]))
        reply = self.server.handle(request(30365, NDR + struct.pack('<I', 1), [dict(kind='ool', data=struct.pack('<I', 1))]))
        data = reply['descriptors'][0]['data']
        self.assertEqual((reply['id'], reply['body']), (30465, NDR + struct.pack('<I', len(data))))
        self.assertEqual(plistlib.loads(data), {})
        with self.assertRaisesRegex(ValueError, 'unknown window 7'):
            self.server.handle(request(30365, NDR + struct.pack('<I', 1), [dict(kind='ool', data=struct.pack('<I', 7))]))

    def test_30474_window_query_lists_the_ordered_window_in_the_layout_the_client_decoder_reads(self):
        """occl-4's exact query (predicate path, options 0x2a2/0x80007) after c15's commit: reply 30574 = OOL size 0, NDR,
        inline count, blob {offsets 12,-1,-1}; window section count 1 + entry offset; entry decoded field by field in the
        order of the client's decoder 0x182b16f40. Field values beyond the id, owner, pid, PSN and bounds are labelled inferences."""
        saved = self.c15_request()
        self.kernel.ports[1] = dict(kind='guest')
        endpoint = self.connect()['descriptors'][0]['name']
        connection = next(n for n, c in self.server.connections.items() if endpoint in c['endpoints'])
        shape = struct.pack('<3I', 0x80000000, 2, 0x7fffffff)
        self.server.handle(request(30263, NDR + struct.pack('<IIIQI', 5, len(shape), 0x10000, 1, 0), [dict(kind='ool', data=shape)], local=endpoint))
        name = b'AppKitClient' + bytes(1)
        app = NDR + struct.pack('<8I', 0, 0x1001, 0, 0, 0, 100, 0, len(name)) + name + bytes(-len(name) % 4) + struct.pack('<B3xII', 0, 0, 16)
        self.server.handle(request(30283, app, local=endpoint))
        query = bytes.fromhex('0010012002a23008000700000000000000')[:16]  # occl-4's exact 16 bytes
        ask = request(30474, NDR + struct.pack('<QI', 0, len(query)) + query + bytes(-len(query) % 4), local=endpoint)
        empty = self.server.handle(ask)
        self.assertEqual(struct.unpack_from('<3i', empty['body'], 12), (12, -1, -1))
        self.assertEqual(struct.unpack_from('<I', empty['body'], 24), (0,))
        self.server.handle(request(30430, bytes.fromhex(saved['body']), [dict(kind='ool', data=b'')], local=endpoint))
        reply = self.server.handle(ask)
        self.assertEqual((reply['id'], reply['descriptors']), (30574, [dict(kind='ool', data=b'')]))
        body = reply['body']
        self.assertEqual(body[:8], NDR)
        size, = struct.unpack_from('<I', body, 8)
        blob = body[12:12 + size]
        self.assertEqual(struct.unpack_from('<I', body, 12 + size + (-size % 4)), (0,))
        windows, spaces, displays = struct.unpack_from('<3i', blob)
        self.assertEqual((spaces, displays), (-1, -1))
        count, entry = struct.unpack_from('<II', blob, windows)
        self.assertEqual(count, 1)
        self.assertEqual(blob[entry - 1], 1)
        from arm64_skylight_transaction import Reader
        r = Reader(blob[entry:])
        ints = [r.number() for _ in range(8)]
        self.assertEqual(ints, [1, connection, 0, 100, 0, 0x1001, 0, 1])
        rects = [[r.number() for _ in range(4)] for _ in range(4)]
        self.assertEqual(rects, [[0, 800, 1, 28]] * 4)
        window = self.server.windows[1]
        updates = [u for u in window.get('tag_updates', []) if u[2] == 1]
        tags = list(updates[-1][:2]) if updates else [0, 0]
        self.assertEqual([r.number() for _ in range(5)], [16, 16, window.get('corner_mask_corners', 0)] + tags)
        self.assertEqual(r.byte(), 0)
        plus284, spaces_at, attached = struct.unpack('<iii', r.take(12))
        self.assertEqual((plus284, attached), (0, -1))
        self.assertEqual(struct.unpack_from('<IQ', blob, spaces_at), (1, self.server.desktop_space))
        self.assertEqual(r.take(3), bytes(3))
        # Explicit window ids are not answered by inference: they stop by name.
        with self.assertRaisesRegex(ValueError, '1 explicit window ids'):
            self.server.handle(request(30474, NDR + struct.pack('<QI', 0, 2) + bytes((0x10, 1)) + bytes(2)))
    def test_debug_options_is_this_servers_state(self):
        self.assertEqual(self.server.handle(request(32003))['body'],NDR+struct.pack('<iI',0,0))
        self.server.debug_options=7
        self.assertEqual(self.server.handle(request(32003))['body'],NDR+struct.pack('<iI',0,7))
        with self.assertRaisesRegex(ValueError,'Malformed'):
            self.server.handle(request(32003,b'bad'))

    def test_native_display_and_desktop_query_wire_layouts(self):
        """Layouts consumed by the native draw4 stop sites, scoped to one virtual desktop."""
        self.connect()
        display=self.server.handle(request(33027,NDR+struct.pack('<I',1)))
        data=display['descriptors'][0]['data']
        self.assertEqual((display['id'],display['body']),(33127,NDR+struct.pack('<I',len(data))))
        self.assertEqual(plistlib.loads(data),{'DisplayFontAntialiasingFlags':0})
        key=b'ConnectionDefaultSpace\0'
        prop=self.server.handle(request(30182,NDR+struct.pack('<III',1,0,len(key))+key+bytes(-len(key)%4)))
        data=prop['descriptors'][0]['data']
        self.assertEqual((prop['id'],prop['body']),(30282,NDR+struct.pack('<I',len(data))))
        desktop=plistlib.loads(data)
        managed=self.server.handle(request(30372,NDR+struct.pack('<Q',desktop)))
        self.assertEqual((managed['id'],managed['body']),(30472,NDR+struct.pack('<i',0)+self.server.DISPLAY['uuid']))
        for space,error in ((desktop,0),(0,1001)):
            safe=self.server.handle(request(30565,NDR+struct.pack('<Q',space)))
            self.assertEqual((safe['id'],safe['body']),(30665,NDR+struct.pack('<iB3x',error,0)))
        with self.assertRaisesRegex(ValueError,'Malformed'):
            self.server.handle(request(33027,NDR))
        bad=b'Unknown\0'
        unset=self.server.handle(request(30182,NDR+struct.pack('<III',1,0,len(bad))+bad+bytes(-len(bad)%4))) # A lookup: an unset key is no value, as real _XGetConnectionProperty.
        self.assertEqual((unset['id'],unset['body'],unset['descriptors']),(30282,NDR+struct.pack('<I',0),[dict(kind='ool',data=b'')]))

    def test_native_tracking_regions_reserve_ids_then_retain_geometry_and_clipping(self):
        """Exact draw5 send shapes: allocation replies are disjoint, installs never create input events."""
        shape=struct.pack('<3I',0x80000000,2,0x7fffffff)
        self.server.handle(request(30263,NDR+struct.pack('<IIIQI',5,len(shape),0x10000,1,0),[dict(kind='ool',data=shape)]))
        for first in (1,1001):
            reply=self.server.handle(request(30445,NDR+struct.pack('<Q',1000)))
            self.assertEqual((reply['id'],reply['body']),(30545,NDR+struct.pack('<iQ',0,first)))
        region=bytes.fromhex('0000008002000000fcffffff04000000fcffffffe40100006001000002000000ffffff7f')
        body=bytes.fromhex('0000000001000000010000000100000000000000000000000000000024000000000000000100000000000000')
        self.assertIsNone(self.server.handle(request(30393,body,[dict(kind='ool',data=region)])))
        self.assertEqual(self.server.tracking_regions[1]['shape'],region)
        clip=NDR+struct.pack('<QB3x',1,0)
        self.assertIsNone(self.server.handle(request(30399,clip)))
        self.assertFalse(self.server.tracking_regions[1]['clipped_by_window'])
        with self.assertRaisesRegex(ValueError,'another connection'):
            self.server.handle(request(30399,clip,local=0x51))
        self.assertFalse(getattr(self.kernel,'enqueued',[]))

    def test_32000_reply_is_ndr_and_an_id_with_a_service_and_a_read_only_64_byte_object(self):
        reply = self.connect()
        self.assertEqual(reply['id'], 32100)
        self.assertEqual(reply['body'], NDR + struct.pack('<I', 1))
        first, second = [item['name'] for item in reply['descriptors']]
        self.assertEqual(self.kernel.ports[first]['kind'], 'service')
        memory = self.kernel.ports[second]
        self.assertEqual((memory['kind'], memory['protection'], memory['size']), ('memory_object', 1, Kernel.PAGE))
        self.assertEqual(self.server.connections[1]['name'], 'org.example.app')

    def test_32000_gives_each_connection_its_own_id_and_endpoints(self):
        first, second = self.connect(), self.connect(b'other')
        self.assertEqual(second['body'], NDR + struct.pack('<I', 2))
        self.assertFalse({item['name'] for item in first['descriptors']} & {item['name'] for item in second['descriptors']})
        self.assertEqual(self.server.connections[2]['name'], 'other')

    def test_32000_refuses_a_request_without_two_rights_or_a_name(self):
        for body, rights in ((connect_body(), self.rights[:1]), (NDR, self.rights)):
            with self.assertRaisesRegex(ValueError, 'Malformed'):
                self.server.handle(request(32000, body, rights))

    def test_30378_records_the_list_for_its_endpoint_and_replies_ndr_and_zero(self):
        endpoint = self.connect()['descriptors'][0]['name']
        body = NDR + struct.pack('<II3I', 0, 3, 200, 812, 122)
        reply = self.server.handle(request(30378, body, local=endpoint))
        self.assertEqual((reply['id'], reply['body'], reply['descriptors']), (30478, NDR + struct.pack('<i', 0), []))
        self.assertEqual(self.server.requested_notifications[(1, endpoint)], {200, 812, 122})

    def test_30378_stops_on_a_selector_it_does_not_understand(self):
        with self.assertRaisesRegex(ValueError, 'selector 1 is not understood'):
            self.server.handle(request(30378, NDR + struct.pack('<II', 1, 0)))

    def test_30378_and_30379_refuse_a_count_that_disagrees_with_the_body_or_is_too_large(self):
        for number, body in ((30378, NDR + struct.pack('<IIII', 0, 2, 1, 1)[:-4]), (30378, NDR + struct.pack('<II', 0, 1025) + bytes(4100)),
                             (30379, NDR + struct.pack('<II', 2, 1)), (30379, NDR + struct.pack('<I', 1025) + bytes(4100))):
            with self.assertRaisesRegex(ValueError, 'Malformed'):
                self.server.handle(request(number, body))

    def test_30379_adds_to_the_same_endpoint(self):
        endpoint = self.connect()['descriptors'][0]['name']
        self.server.handle(request(30378, NDR + struct.pack('<III', 0, 1, 7), local=endpoint))
        reply = self.server.handle(request(30379, NDR + struct.pack('<III', 2, 8, 9), local=endpoint))
        self.assertEqual((reply['id'], reply['body']), (30479, NDR + struct.pack('<i', 0)))
        self.assertEqual(self.server.requested_notifications[(1, endpoint)], {7, 8, 9})

    def session(self, asid=100, auid=501, cgsid=0):
        return self.server.handle(request(29016, NDR + struct.pack('<III', asid, auid, cgsid)))

    def test_29016_answers_the_kernels_session_as_an_ool_dictionary_of_the_stated_size(self):
        for cgsid in (0, 257):
            reply = self.session(cgsid=cgsid)
            self.assertEqual(reply['id'], 29116)
            data = reply['descriptors'][0]['data']
            self.assertEqual(reply['body'], NDR + struct.pack('<I', len(data)))
            self.assertEqual(plistlib.loads(data), {'kCGSSessionIDKey': 257, 'kCGSSessionAuditIDKey': 100,
                                                    'kCGSSessionUserIDKey': 501, 'kCGSSessionOnConsoleKey': True})

    def test_29016_stops_on_a_session_this_server_does_not_host(self):
        for arguments in (dict(asid=1), dict(auid=1), dict(cgsid=258)):
            with self.assertRaisesRegex(ValueError, 'does not host|unknown CGS session'):
                self.session(**arguments)

    def test_30272_reports_the_previous_state_for_each_endpoint(self):
        answers = [self.server.handle(request(30272, NDR + bytes((value, 0, 0, 0)), local=local))['body'][12]
                   for value, local in ((1, 5), (0, 5), (1, 6), (1, 5))]
        self.assertEqual(answers, [0, 1, 0, 0])

    def test_30272_refuses_nonzero_padding(self):
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            self.server.handle(request(30272, NDR + bytes((1, 1, 0, 0))))

    def test_30554_reports_the_servers_own_state_and_refuses_a_body(self):
        reply = self.server.handle(request(30554))
        self.assertEqual((reply['id'], reply['body']), (30654, NDR + struct.pack('<iB3x', 0, 0)))
        self.server.unified_key_mapping = True
        self.assertEqual(self.server.handle(request(30554))['body'], NDR + struct.pack('<iB3x', 0, 1))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            self.server.handle(request(30554, b'\0'))

    def test_a_client_unmapping_shared_memory_does_not_discard_the_servers_pages(self):
        reply = self.connect()
        region = self.kernel.ports[reply['descriptors'][1]['name']]['region']
        region.release(0, Kernel.PAGE)
        self.assertEqual(self.kernel.ports[reply['descriptors'][1]['name']]['region'], region)

    def routing_setup(self, windows):
        """Windows as (id, origin, size, endpoint), all ordered; connection 7 owns endpoint 0x50. Bounds come from a stand-in."""
        self.server.connections[7] = dict(name='org.example.app', endpoints=[0x50], rights=[])
        for ident, origin, size, endpoint in windows:
            self.server.windows[ident] = dict(id=ident, endpoint=endpoint, ordered=True, origin=origin, regions=dict(SetWindowShape=struct.pack('<II', *size)))
        sizes = {struct.pack('<II', *size): size for _, _, size, _ in windows}
        self.server.region_bounds = lambda data: (0, 0) + sizes[bytes(data)] if data in sizes else None

    def routing_query(self, x, y):
        return self.server.handle(request(30404, NDR + struct.pack('<ii', x, y)))

    def test_30404_a_window_hit_answers_its_routing_dictionary_in_window_coordinates(self):
        self.routing_setup([(3, (100, 50), (480, 352), 0x50)])
        reply = self.routing_query(470, 300)
        self.assertEqual(reply['id'], 30504)
        data = reply['descriptors'][0]['data']
        self.assertEqual(reply['body'], NDR + struct.pack('<I', len(data)))
        self.assertTrue(data.startswith(b'bplist00'))
        self.assertEqual(plistlib.loads(data), {'WindowID': 3, 'Routing Records': [
            {'Connection ID': 7, 'Context ID': 0, 'Location': {'X': 370.0, 'Y': 250.0}}]})

    def test_30404_a_miss_is_the_real_servers_simple_1000_reply(self):
        self.routing_setup([(3, (100, 50), (480, 352), 0x50)])
        reply = self.routing_query(99, 300)
        self.assertEqual((reply['id'], reply['body'], reply['descriptors']), (30504, NDR + struct.pack('<i', 1000), []))

    def test_30404_hit_order_matches_display_level_sublevel_then_stack(self):
        self.routing_setup([(3,(0,0),(700,500),0x50),(4,(10,10),(100,100),0x50)])
        def hit():return plistlib.loads(self.routing_query(20,20)['descriptors'][0]['data'])['WindowID']
        self.server.stack=[4,3]
        self.assertEqual(hit(),3)
        self.server.windows[4]['sublevel']=2
        self.assertEqual(hit(),4)
        self.server.windows[3]['level']=1
        self.assertEqual(hit(),3)
        self.server.stack=[3,4]
        self.assertEqual(hit(),3)

    def test_30404_panel_uses_content_identity_with_glass_stacking(self):
        self.routing_setup([(3,(0,0),(700,500),0x50),(4,(10,10),(100,100),0x50),(5,(5,5),(110,110),0x50)])
        self.server.windows[4]['ordered']=False
        self.server.stack=[3,5]
        self.server.carried_by={4:5}
        inside=plistlib.loads(self.routing_query(24,25)['descriptors'][0]['data'])
        self.assertEqual(inside['WindowID'],4)
        self.assertEqual(inside['Routing Records'][0]['Location'],{'X':14,'Y':15})
        outside=plistlib.loads(self.routing_query(8,7)['descriptors'][0]['data'])
        self.assertEqual(outside['WindowID'],3)

    def test_30404_overlapping_windows_or_an_unknown_owner_stop_by_name(self):
        self.routing_setup([(3, (0, 0), (480, 352), 0x50), (4, (10, 10), (100, 100), 0x50)])
        with self.assertRaisesRegex(ValueError, 'z-order'):
            self.routing_query(20, 20)
        self.setUp()
        self.routing_setup([(3, (0, 0), (480, 352), 0x99)])
        with self.assertRaisesRegex(ValueError, 'owning connection'):
            self.routing_query(20, 20)

    # Apple's own bytes: real CGEventCreateScrollWheelEvent2(NULL, unit, 1, delta, 0, 0) + CGEventSetLocation(474, 300) +
    # CGEventCreateData, work/claude-3/cgevent/wheelprobe2.py run sweep-1 (exit 42).
    APPLE_SCROLL_LINE_MINUS_7 = bytes.fromhex(
        '000000020001403500000000000140360000000000014037000000160002c03843ed0000439600000002c039bf800000bf8000000001003a0000000000000000'
        '0001403b00000000000140330000000000014034000000000001406a000000000001406b000000000001400bfffffff90001400c000000000001400d00000000'
        '000140580000000000014089000000000001405dfff900000001405e000000000001405f0000000000014060ffffffba00014061000000000001406200000000'
        '000140ad00000000000140630000000000014064000000000001c0af000000000001c0b0000000000001c0b1000000000001c0b200000000')
    APPLE_SCROLL_PIXEL_MINUS_3 = bytes.fromhex(
        '000000020001403500000000000140360000000000014037000000160002c03843ed0000439600000002c039bf800000bf8000000001003a0000000000000000'
        '0001403b00000000000140330000000000014034000000000001406a000000000001406b000000000001400bffffffff0001400c000000000001400d00000000'
        '000140580000000100014089000000000001405dffffb3340001405e000000000001405f0000000000014060fffffffd00014061000000000001406200000000'
        '000140ad00000000000140630000000000014064000000000001c0af000000000001c0b0000000000001c0b1000000000001c0b200000000')

    def test_scroll_records_match_apples_encoder_byte_for_byte(self):
        for unit, delta, apple in (('line', -7, self.APPLE_SCROLL_LINE_MINUS_7), ('pixel', -3, self.APPLE_SCROLL_PIXEL_MINUS_3)):
            fields = WindowServer.scroll_fields(delta, unit)
            self.assertEqual(WindowServer.encode_scroll_record(0, 0, 0, 0, (474, 300), (-1, -1), fields), apple, unit)

    def test_scroll_fields_follow_the_measured_sweep_and_stop_beyond_it(self):
        # Measured values from sweep-1 (fields 11, 93, 96, 88).
        self.assertEqual(WindowServer.scroll_fields(1000, 'line'), {11: 1000, 93: 65536000, 96: 10000, 88: 0})
        self.assertEqual(WindowServer.scroll_fields(-1, 'pixel'), {11: -1, 93: -6553, 96: -1, 88: 1})
        self.assertEqual(WindowServer.scroll_fields(7, 'pixel'), {11: 1, 93: 45875, 96: 7, 88: 1})
        self.assertEqual(WindowServer.scroll_fields(-10, 'pixel'), {11: -1, 93: -65536, 96: -10, 88: 1})
        with self.assertRaisesRegex(ValueError, 'measured only'):
            WindowServer.scroll_fields(11, 'pixel')
        with self.assertRaisesRegex(ValueError, 'not line or pixel'):
            WindowServer.scroll_fields(1, 'page')

    def test_post_scroll_event_queues_one_record_at_the_screen_point_for_the_owner(self):
        self.server.windows[3] = dict(id=3, endpoint=0x50, origin=(100, 50))
        sent = []
        self.server.queue_datagram = lambda owner, kind, payload: sent.append((owner, kind, payload))
        self.server.post_scroll_event(7, 3, 20, 30, -2)
        (owner, kind, payload), = sent
        self.assertEqual((owner, kind), (7, 0))
        self.assertEqual(payload[28:40], struct.pack('>Iff', 0x2C038, 120.0, 80.0))
        self.assertEqual(payload[40:52], struct.pack('>Iff', 0x2C039, 20.0, 30.0))
        expected = WindowServer.encode_scroll_record(struct.unpack_from('>Q', payload, 56)[0], 0, 3, 7, (120, 80), (20, 30), WindowServer.scroll_fields(-2, 'line'))
        self.assertEqual(payload, expected)
        with self.assertRaisesRegex(ValueError, 'unknown window'):
            self.server.post_scroll_event(7, 9, 0, 0, 1)


class UpdateTokens(unittest.TestCase):
    def test_30082_says_no_such_window_and_stops_for_a_real_one(self):
        # r72's real bytes: NDR, then window -1.
        real = bytes.fromhex('0000000001000000ffffffff')
        server = WindowServer(Kernel())
        reply = server.handle(request(30082, real))
        self.assertEqual((reply['id'], len(reply['body'])), (30182, 12))
        self.assertEqual(struct.unpack_from('<i', reply['body'], 8)[0], 1001)
        server.windows[6] = dict(id=6, endpoint=0x50)
        with self.assertRaisesRegex(ValueError, 'not implemented'):
            server.handle(request(30082, real[:8] + struct.pack('<I', 6)))
    def test_30070_names_the_windows_owner_with_the_real_reply_layout(self):
        # r71's real bytes: NDR, then window 6.
        real = bytes.fromhex('000000000100000006000000')
        server = WindowServer(Kernel())
        server.connections[9] = dict(name='x', endpoints=[0x50], rights=[])
        server.windows[6] = dict(id=6, endpoint=0x50)
        reply = server.handle(request(30070, real))
        self.assertEqual(reply['id'], 30170)
        self.assertEqual(len(reply['body']), 24)  # 48 bytes with the header, as real _window_update_rights_cache checks.
        self.assertEqual(struct.unpack_from('<iIII', reply['body'], 8), (0, 9, 7, 0))
        with self.assertRaisesRegex(ValueError, 'does not hold'):
            server.handle(request(30070, real[:8] + struct.pack('<I', 7)))
    def test_32011_answers_an_undefined_hot_key_as_the_real_server_routine_does(self):

        NDR = bytes((0, 0, 0, 0, 1, 0, 0, 0))
        reply = WindowServer(Kernel()).handle(request(32011, NDR + struct.pack('<I', 233)))
        self.assertEqual(reply['id'], 32111)
        self.assertEqual(reply['body'], NDR + struct.pack('<i', 1007))
        self.assertEqual(len(reply['body']) + 24, 36)  # The short form real SkyLight's client accepts only with a non-zero RetCode.
        self.assertEqual(reply['descriptors'], [])
    def test_32011_refuses_a_wrong_size_or_a_descriptor(self):
        NDR = bytes((0, 0, 0, 0, 1, 0, 0, 0))
        for body, descriptors in ((NDR, []), (NDR + bytes(8), []), (NDR + bytes(4), [dict(name=5, disposition=17)])):
            with self.assertRaisesRegex(ValueError, 'Malformed WindowServer symbolic hot key'):
                WindowServer(Kernel()).handle(request(32011, body, descriptors))
    def test_29004_gives_a_send_right_to_the_endpoint_asked(self):
        reply = WindowServer(Kernel()).handle(request(29004, local=5))
        self.assertEqual(reply['id'], 29104)
        self.assertEqual(reply['body'], b'')
        self.assertEqual(reply['descriptors'], [dict(name=5, disposition=20)])
        with self.assertRaisesRegex(ValueError, 'Malformed WindowServer server-port'):
            WindowServer(Kernel()).handle(request(29004, bytes(8)))
    def test_40203_delete_client_marks_its_context_deleted_and_sends_no_reply(self):
        # Real QuartzCore's _CASDeleteClient, as measured on r85: header only, to the context's own port.
        server = WindowServer(Kernel())
        server.layer_contexts = {7: dict(id=7, port=0x2a03, owner=0x50)}
        self.assertIsNone(server.handle(request(40203, local=0x2a03)))
        self.assertTrue(server.layer_contexts[7]['deleted'])
        with self.assertRaisesRegex(ValueError, 'unknown layer-context endpoint'):
            server.handle(request(40203, local=0x9999))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(40203, bytes(4), local=0x2a03))

    def test_30181_keeps_a_connection_property_and_sends_no_reply(self):
        # The exact request real AppKit's first event pull sends: suspendResume, true.
        server = WindowServer(Kernel())
        data = plistlib.dumps(True, fmt=plistlib.FMT_BINARY)
        body = bytes((0, 0, 0, 0, 1, 0, 0, 0)) + struct.pack('<III', 1, 0, 14) + b'suspendResume\0\0\0' + struct.pack('<I', len(data))
        self.assertIsNone(server.handle(request(30181, body, descriptors=[dict(kind='ool', data=data)])))
        self.assertIs(server.set_connection_properties[(1, 'suspendResume')], True)
        with self.assertRaises(ValueError):
            server.handle(request(30181, body[:-4] + struct.pack('<I', len(data) + 1), descriptors=[dict(kind='ool', data=data)]))

    def test_transaction_set_menu_bars_decodes_header_keeps_the_array_and_ends(self):
        from arm64_skylight_transaction import decode
        array = bytes((0x10, 2, 9, 9, 0xff, 7))  # An array may hold 0xff: only the last byte ends the stream.
        stream = bytes((0x62, 0x10, 5, 1, 0, 1, 0)) + array + bytes((0xff,))
        self.assertEqual(decode(stream), [('SetMenuBars', dict(option=5, flags=(1, 0, 1, 0), menu_bars=array))])
        server = WindowServer(Kernel())
        server.apply_transaction_operation(*decode(stream)[0])
        self.assertEqual(server.menu_bars['menu_bars'], array)
    def test_30578_makes_a_registered_process_front_and_refuses_others(self):
        data = plistlib.dumps(dict(ignoreOtherApps=False, activationCount=0), fmt=plistlib.FMT_BINARY)
        def asking(high, low, size=None, extra=()):
            body = NDR + struct.pack('<IIIII', high, low, 0, 1, len(data) if size is None else size)
            return request(30578, body, [dict(kind='ool', data=data), *extra])
        server = WindowServer(Kernel())
        server.applications = {(0, 0x1001): dict(pid=1)}
        reply = server.handle(asking(0, 0x1001))
        self.assertEqual((reply['id'], reply['body']), (30678, NDR + struct.pack('<i', 0)))
        self.assertEqual(server.front_process['psn'], (0, 0x1001))
        self.assertEqual(server.front_process['info']['activationCount'], 0)
        with self.assertRaisesRegex(ValueError, 'unregistered process'): server.handle(asking(0, 0x2002))
        with self.assertRaisesRegex(ValueError, 'differs from its descriptor'): server.handle(asking(0, 0x1001, 3))
        with self.assertRaisesRegex(ValueError, 'Malformed'): server.handle(request(30578, NDR))
    def test_30578_also_makes_the_launchservices_front_application(self):
        import ctypes
        from arm64_launchservices import LaunchServices
        kernel = Kernel()
        services = LaunchServices.__new__(LaunchServices)
        services.kernel, services.sessions, services.order, services.seed, services.front = kernel, {}, [0x1001, 0x2002], 5, None
        services.applications = {0x1001: dict(session=100), 0x2002: dict(session=100)}
        kernel.launchd = type('Launchd', (), dict(launchservices=services))()
        data = plistlib.dumps(dict(ignoreOtherApps=False), fmt=plistlib.FMT_BINARY)
        asking = lambda low: request(30578, NDR + struct.pack('<IIIII', 0, low, 0, 1, len(data)), [dict(kind='ool', data=data)])
        server = WindowServer(kernel)
        server.applications = {(0, 0x1001): dict(pid=1), (0, 0x2002): dict(pid=2), (0, 0x3003): dict(pid=3)}
        server.handle(asking(0x2002))
        page = services.sessions[100]['region'].address
        self.assertEqual((services.front, services.order, services.seed), (0x2002, [0x2002, 0x1001], 6))
        self.assertEqual(struct.unpack('<I', ctypes.string_at(page + 80, 4))[0], 0x2002)
        self.assertEqual(struct.unpack('<I', ctypes.string_at(page + 32, 4))[0], 1)
        server.handle(asking(0x2002))
        self.assertEqual((services.seed, struct.unpack('<I', ctypes.string_at(page + 32, 4))[0]), (6, 1))
        with self.assertRaisesRegex(ValueError, 'unknown application'): server.handle(asking(0x3003))
    def test_launchservices_catches_up_with_a_front_process_it_was_not_told(self):
        from arm64_launchservices import LaunchServices
        kernel = Kernel()
        services = LaunchServices.__new__(LaunchServices)
        services.kernel, services.sessions, services.order, services.seed, services.front = kernel, {}, [0x1001], 1, None
        services.applications = {0x1001: dict(session=100)}
        self.assertEqual(services.front_asn(), 0)
        server = WindowServer(kernel)
        kernel.launchd = type('Launchd', (), dict(launchservices=services, windowserver=server))()
        self.assertEqual(services.front_asn(), 0)
        server.front_process = dict(psn=(0, 0x1001))
        self.assertEqual(services.front_asn(), 0x1001)
        self.assertEqual(services.front, 0x1001)
    def test_launchservices_page_names_its_session_so_the_client_can_cache_it(self):
        import ctypes
        from arm64_launchservices import LaunchServices
        services = LaunchServices.__new__(LaunchServices)
        services.kernel, services.sessions = Kernel(), {}
        page = services.session_page(100000)['region'].address
        self.assertEqual(struct.unpack('<IIi', ctypes.string_at(page, 12)), (260, 65536, 100000))
    def test_ordering_operations_decode_as_read_and_change_window_state(self):
        from arm64_skylight_transaction import decode
        # number tag: (bytes << 4) | sign, then big-endian. Window 7, place 1 raw, relative 0, then out, then level 3.
        stream = bytes((0x01, 0x10, 7, 1, 0x00)) + bytes((0x06, 0x10, 7, 0x10, 3)) + bytes((0x68, 0x10, 7, 0xff, 0x10, 2)) + bytes((0x01, 0x10, 7, 0, 0x00)) + bytes((0xff,))
        operations = decode(stream)
        self.assertEqual([name for name, _ in operations], ['OrderWindow', 'SetWindowLevel', 'SafeOrderWindowGroup', 'OrderWindow'])
        self.assertEqual(operations[0][1], dict(window=7, place=1, relative=0))
        self.assertEqual(operations[2][1], dict(window=7, place=-1, relative=2))
        server = WindowServer(Kernel())
        server.windows[7] = dict(endpoint=99)
        server.desktop_members = set()
        for name, fields in operations[:1]: server.apply_transaction_operation(name, fields)
        self.assertTrue(server.windows[7]['ordered'] and server.windows[7]['visible'] and 7 in server.desktop_members)
        for name, fields in operations[1:3]: server.apply_transaction_operation(name, fields)
        self.assertEqual((server.windows[7]['level'], server.windows[7]['order']), (3, ('below', 2)))
        server.apply_transaction_operation(*operations[3])
        self.assertFalse(server.windows[7]['ordered'] or server.windows[7]['visible'] or 7 in server.desktop_members)
    def test_ordering_groups_propagate_visibility_and_unobscured_notifications(self):
        from arm64_skylight_transaction import decode
        kernel = Kernel()
        kernel.ports[1] = dict(kind='guest')
        server = WindowServer(kernel)
        endpoint = server.handle(request(32000, connect_body(), [dict(kind='port', name=1, disposition=17), dict(kind='port', name=2, disposition=17)]))['descriptors'][0]['name']
        server.handle(request(30379, NDR + struct.pack('<4I', 3, 912, 1318, 1319), local=endpoint))
        for ident in (9, 10, 12):
            server.windows[ident] = dict(endpoint=endpoint, ordered=False, visible=False, layer_context=ident)
        # Grouping two unordered windows keeps both unordered until the group is ordered in.
        ops = decode(bytes((0x59, 0x10, 10, 0xff, 0x10, 9, 0xff)))
        self.assertEqual(ops, [('AddWindowToWindowOrderingGroup', dict(window=10, place=-1, group=9))])
        server.apply_transaction_operation(*ops[0])
        self.assertEqual(server.windows[9]['ordering_group'], [10, 9])
        self.assertFalse(server.windows[9]['ordered'] or server.windows[10]['ordered'])
        # Ordering the group orders both members in; attaching sheet 12 above 10 immediately orders 12 in and posts 912 + 1319.
        server.apply_transaction_operation('SafeOrderWindowGroup', dict(window=9, place=1, relative=0))
        self.assertTrue(server.windows[9]['ordered'] and server.windows[10]['ordered'])
        server.handle(request(30117, local=endpoint))  # drain 9 and 10's notifications
        server.apply_transaction_operation(*decode(bytes((0x59, 0x10, 12, 1, 0x10, 10, 0xff)))[0])
        self.assertEqual(server.windows[12]['ordering_group'], [10, 12, 9])
        self.assertTrue(server.windows[12]['ordered'] and server.windows[12]['visible'] and 12 in server.desktop_members)
        self.assertIn(12, server.unobscured_told)
        # Ordering out 12 alone leaves 9 and 10 ordered (0x1829383e8); Remove and Clear dissolve membership.
        server.apply_transaction_operation('SafeOrderWindowGroup', dict(window=12, place=0, relative=0))
        self.assertFalse(server.windows[12]['ordered'])
        self.assertTrue(server.windows[9]['ordered'] and server.windows[10]['ordered'])
        server.apply_transaction_operation(*decode(bytes((0x5a, 0x10, 12, 0xff)))[0])
        self.assertNotIn('ordering_group', server.windows[12])
        self.assertEqual(server.windows[9]['ordering_group'], [10, 9])
        server.apply_transaction_operation(*decode(bytes((0x5b, 0x10, 9, 0xff)))[0])
        self.assertNotIn('ordering_group', server.windows[9])
        self.assertNotIn('ordering_group', server.windows[10])
        with self.assertRaisesRegex(ValueError, 'unknown group window'):
            server.apply_transaction_operation('AddWindowToWindowOrderingGroup', dict(window=9, place=1, group=99))
    def test_operations_decode_the_bytes_apples_own_encoders_wrote(self):
        # outputs/claude-2/tx-truth.txt: real encoders in a guest, with integers 0x11, 0x22, 0x33, 0x44, 0x55 and doubles 1.5, 2.5, ...
        from arm64_skylight_transaction import decode
        real = {
            'ResetWindowSubLevel': ('0d1011', dict(window=0x11)),
            'SetWindowAlpha': ('0310110000', dict(window=0x11, alpha=0, duration=0)),
            'AddWindowToWindowOrderingGroup': ('591011221033', dict(window=0x11, place=0x22, group=0x33)),
            'AddWindowToWindowMovementGroup': ('5510111022', dict(window=0x11, group=0x22)),
            'SetWindowPrefersCurrentSpace': ('47101122', dict(window=0x11, value=0x22)),
            'SetWindowOriginRelativeToWindow': ('411011102288000000000000f83f88000000000000044033', dict(window=0x11, relative=0x22, x=1.5, y=2.5, option=0x33)),
            'SetSurfaceOpacity': ('361011102233', dict(window=0x11, surface=0x22, opaque=0x33)),
            'SetSurfaceBounds': ('35101110221001100210041005', dict(window=0x11, surface=0x22, x=1, y=2, width=4, height=5)),
            'SetSurfaceResolution': ('371011102288000000000000f83f', dict(window=0x11, surface=0x22, resolution=1.5)),
            'OrderSurface': ('3410111022331044', dict(window=0x11, surface=0x22, place=0x33, relative=0x44)),
            'EnsureSpaceSwitchToActiveProcess': ('75', dict()),
            'SpaceFinishedResizeForRect': ('60101188000000000000f83f880000000000000440880000000000000c40880000000000001240', dict(space=0x11, x=1.5, y=2.5, width=3.5, height=4.5)),
            'SetMenuBarCompanionWindow': ('611011102288000000000000f83f', dict(window=0x11, companion=0x22, value=1.5)),
            'SetWindowLevel': ('0610111022', dict(window=0x11, level=0x22)),
            'OrderWindow': ('011011221033', dict(window=0x11, place=0x22, relative=0x33)),
            'SafeOrderWindowGroup': ('681011221033', dict(window=0x11, place=0x22, relative=0x33)),
        }
        for name, (data, fields) in real.items():
            self.assertEqual(decode(bytes.fromhex(data) + bytes((0xff,))), [(name, fields)], name)
        path = bytes.fromhex('01000000010000000000003e4000000000000000000000000000000000000000000000444000000000000024400000000000003440')
        for code, name in ((0x7b, 'SetWindowBoundsPath'), (0x46, 'SetWindowEventShapePath'), (0x44, 'SetWindowDirectTouchEventShapePath')):
            self.assertEqual(decode(bytes((code, 0x10, 0x11, 0x10, 0x35)) + path + bytes((0xff,))), [(name, dict(window=0x11, path=path))], name)
        self.assertEqual(len(path), 0x35)
        self.assertEqual(decode(bytes.fromhex('7b101100ff')), [('SetWindowBoundsPath', dict(window=0x11, path=None))])
        self.assertEqual(decode(bytes.fromhex('0f1011204000301feb90000000000000ff')), [('SetWindowTransform', dict(window=0x11, v1=0x4000, v2=0x1feb90, v3=0, v4=0, v5=0, v6=0, v7=0, v8=0))])
        radii = decode(bytes.fromhex('6e10110040ffffffff880001020304050607882525252525252525ff'))
        self.assertEqual((radii[0][0], radii[0][1]['first'], radii[0][1]['second']), ('SetWindowCornerRadii', 0, 0xffffffff))
        region = bytes.fromhex('24000000800200000014000000040000000a000000280000003c00000002000000ffffff7f')
        for code, name in ((0x4b, 'SetWindowDragRegion'), (0x4c, 'SetWindowActivationRegion'), (0x4d, 'SetWindowButtonRegion'), (0x4e, 'SetWindowSpecialCommandRegion'),
                           (0x4f, 'SetWindowCursorRestrictionShape'), (0x05, 'SetWindowGlobalClipShape'), (0x8d, 'SetWindowTouchDragRegion')):
            stream = bytes((code, 0x10, 0x11, 0x10, len(region))) + region
            self.assertEqual(decode(stream + bytes((0xff,))), [(name, dict(window=0x11, region=region))], name)
        server = WindowServer(Kernel())
        server.windows[0x11] = dict(endpoint=99)
        server.apply_transaction_operation('SetWindowAlpha', real['SetWindowAlpha'][1])
        self.assertEqual(server.windows[0x11]['state']['SetWindowAlpha']['window'], 0x11)
        server.apply_transaction_operation('EnsureSpaceSwitchToActiveProcess', {})
        with self.assertRaisesRegex(ValueError, 'unknown window 7'): server.apply_transaction_operation('ResetWindow', dict(window=7))
        # What real AppKit reaches that takes pointers is still unread, and stops rather than being guessed.
        with self.assertRaisesRegex(ValueError, 'opcode 0xfe'): decode(bytes((0xfe, 0xff)))
    def test_process_event_matches_apples_encoder_byte_for_byte(self):
        # work/claude-2/activation-probe.py: real SLEventCreateData on the record real PostCGSEventToProcess builds, with markers.
        real = '000000020001403500000000000140360000000000014037000000140002c03800000000000000000002c03900000000000000000001003a11223344556677880001403b0000123400014033000056780001403400000000000100a911223344556677880001406a000000000001406b0000000000014040000000000001404100001234000140420000aaaa000140430000bbbb0001404400000000000140450000000000014046000000000001404700000000000140480000000000014049000000000001404a000000000001404b00000000'
        made = WindowServer.encode_process_event(20, 0x1122334455667788, 0x1234, 0x5678, (0xaaaa, 0xbbbb))
        self.assertEqual(made.hex(), real)
        self.assertEqual(WindowServer.encode_process_event(19, 0x1122334455667788, 0x1234, 0x5678, (0xaaaa, 0xbbbb)).hex(), real.replace('0001403700000014', '0001403700000013'))
    def test_becoming_front_queues_one_activation_event_as_a_type_0_datagram(self):
        data = plistlib.dumps(dict(activationCount=0), fmt=plistlib.FMT_BINARY)
        asking = request(30578, NDR + struct.pack('<IIIII', 0, 0x1001, 0, 1, len(data)), [dict(kind='ool', data=data)])
        server = WindowServer(Kernel())
        queued = []
        server.queue_datagram = lambda owner, kind, payload: queued.append((owner, kind, payload))
        server.connections = {1: dict(endpoints=(7, 8), rights=[])}
        server.applications = {(0, 0x1001): dict(pid=1, endpoint=7)}
        server.handle(asking)
        self.assertEqual(len(queued), 1)
        self.assertEqual((queued[0][0], queued[0][1]), (1, 0))
        self.assertEqual(struct.unpack('>I', queued[0][2][24:28])[0], 20)  # Token 55's value, the type.
        server.handle(asking)
        self.assertEqual(len(queued), 1)  # Already front: real AppKit asked twice in r40, and nothing changed.
    def test_30182_answers_an_unset_property_with_no_value(self):
        server = WindowServer(Kernel())
        server.connections = {1: dict(endpoints=(7, 8), rights=[])}
        key = b'SomethingUnset' + bytes(1)
        body = NDR + struct.pack('<III', 1, 0, len(key)) + key + bytes(-len(key) % 4)
        reply = server.handle(request(30182, body))
        self.assertEqual(reply['id'], 30282)
        self.assertEqual(reply['body'], NDR + struct.pack('<I', 0))
        self.assertEqual(reply['descriptors'], [dict(kind='ool', data=b'')])
    def test_30393_keeps_any_tracking_fields_real_views_send(self):
        server = WindowServer(Kernel())
        server.windows[9] = dict(endpoint=5)
        server.tracking_reservations = [(5, 100, 10)]
        shape = bytes(36)
        def install(ident, kind, refcon, options, native):
            body = NDR + struct.pack('<IIQIIB3xQ', kind, 9, refcon, options, len(shape), native, ident)
            return request(30393, body, [dict(kind='ool', data=shape)], local=5)
        self.assertIsNone(server.handle(install(100, 1, 0, 0, 0)))
        self.assertIsNone(server.handle(install(101, 3, 0x1234, 0x7f, 1)))
        self.assertEqual({k: server.tracking_regions[101][k] for k in ('kind', 'refcon', 'options', 'native_space')}, dict(kind=3, refcon=0x1234, options=0x7f, native_space=1))
        with self.assertRaisesRegex(ValueError, 'native-space byte 2'): server.handle(install(102, 1, 0, 0, 2))
        with self.assertRaisesRegex(ValueError, 'not reserved'): server.handle(install(500, 1, 0, 0, 0))
    def test_30139_answers_the_front_process_or_minus_600(self):
        server = WindowServer(Kernel())
        self.assertEqual(server.handle(request(30139))['body'], NDR + struct.pack('<i', -600))
        server.front_process = dict(psn=(0, 0x1001))
        reply = server.handle(request(30139))
        self.assertEqual((reply['id'], reply['body']), (30239, NDR + struct.pack('<iIIB3x', 0, 0, 0x1001, 1)))
        self.assertEqual(len(reply['body']) + 24, 48)
        with self.assertRaisesRegex(ValueError, 'key-focus-process'): server.handle(request(30139, bytes(4)))
    def test_30129_and_30128_know_system_cursors_with_the_bytes_real_appkit_sent(self):
        arrow = bytes.fromhex('0000000001000000000000001d000000636f6d2e6170706c652e636f726567726170686963732e4172726f7700000000')
        server = WindowServer(Kernel())
        reply = server.handle(request(30129, arrow))
        self.assertEqual((reply['id'], reply['body']), (30229, NDR + struct.pack('<iB3x', 0, 1)))
        self.assertEqual(len(reply['body']) + 24, 40)
        self.assertIsNone(server.handle(request(30128, arrow)))
        self.assertEqual(server.connection_cursor, 'com.apple.coregraphics.Arrow')
        other = NDR + struct.pack('<II', 0, 4) + b'abc\0'
        self.assertEqual(server.handle(request(30129, other))['body'], NDR + struct.pack('<iB3x', 0, 0))
        self.assertIsNone(server.handle(request(30128, other)))
        self.assertEqual(server.connection_cursor, 'com.apple.coregraphics.Arrow')
        with self.assertRaisesRegex(ValueError, 'cursor name'): server.handle(request(30129, NDR + struct.pack('<II', 0, 4) + b'abcd'))
        with self.assertRaisesRegex(ValueError, 'cursor request'): server.handle(request(30129, NDR))
    def test_32063_answers_the_timebase_the_guest_itself_reads(self):
        reply = WindowServer(Kernel()).handle(request(32063))
        self.assertEqual((reply['id'], reply['body'], reply['descriptors']), (32163, NDR + struct.pack('<iII', 0, 125, 3), []))
        self.assertEqual(len(reply['body']) + 24, 44)
        with self.assertRaisesRegex(ValueError, 'Malformed WindowServer timebase'): WindowServer(Kernel()).handle(request(32063, bytes(4)))
    def test_30382_keeps_the_spinning_state_and_sends_no_reply(self):
        server = WindowServer(Kernel())
        self.assertIsNone(server.handle(request(30382, NDR + struct.pack('<I', 1))))
        self.assertTrue(server.spinning)
        self.assertIsNone(server.handle(request(30382, NDR + struct.pack('<I', 0))))
        self.assertFalse(server.spinning)
        with self.assertRaisesRegex(ValueError, 'set-spinning'): server.handle(request(30382, NDR))
    def test_30053_keeps_the_background_mask_and_sends_no_reply(self):
        server = WindowServer(Kernel())
        region = dict(kind='ool', data=b'', deallocate=None)
        self.assertIsNone(server.handle(request(30053, NDR + struct.pack('<IIB3x', 32, 0, 0), [region])))
        self.assertEqual(server.background_event_mask, dict(value=32, flag=0, data=b''))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(30053, NDR))

    def test_32015_answers_no_hot_keys_for_a_whole_list(self):
        server = WindowServer(Kernel())
        reply = server.handle(request(32015, NDR + struct.pack('<I2I', 2, 7, 13)))
        self.assertEqual((reply['id'], reply['body']), (32115, NDR + struct.pack('<i', 1007)))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(32015, NDR + struct.pack('<I', 2)))

    def test_30335_every_space_is_an_ordinary_desktop(self):
        server = WindowServer(Kernel())
        reply = server.handle(request(30335, NDR + struct.pack('<Q', 0)))
        self.assertEqual((reply['id'], reply['body']), (30435, NDR + struct.pack('<iI', 0, 0)))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(30335, NDR))

    def test_30646_has_no_drag_to_cancel_and_sends_no_reply(self):
        server = WindowServer(Kernel())
        self.assertIsNone(server.handle(request(30646)))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(30646, NDR))

    def test_30392_keeps_the_pressure_override_and_sends_no_reply(self):
        server = WindowServer(Kernel())
        region = dict(kind='ool', data=b'bplist00', deallocate=None)
        self.assertIsNone(server.handle(request(30392, NDR + struct.pack('<QI', 0, 8), [region])))
        self.assertEqual(server.pressure_override, b'bplist00')
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(30392, NDR))

    def test_30167_keeps_the_ordering_block_and_succeeds(self):
        server = WindowServer(Kernel())
        reply = server.handle(request(30167, NDR + struct.pack('<I', 16)))
        self.assertEqual((reply['id'], reply['body'], server.ordering_block), (30267, NDR + struct.pack('<iI', 0, 1), 16))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(30167, NDR))

    def test_30160_removes_a_tracking_area_with_no_reply(self):
        server = WindowServer(Kernel())
        self.assertIsNone(server.handle(request(30160, NDR + struct.pack('<IQ', 1, 1))))
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(30160, NDR))

    def test_32017_keeps_the_cursor_state_and_sends_no_reply(self):
        server = WindowServer(Kernel())
        self.assertIsNone(server.handle(request(32017, NDR + struct.pack('<IB3x', 1, 0))))
        self.assertFalse(server.cursor_hidden)
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(32017, NDR))

    def test_30473_says_only_this_servers_own_display_seed_is_valid(self):
        server = WindowServer(Kernel())
        for seed, valid in ((server.DISPLAY_CHANGED_SEED, 1), (server.DISPLAY_CHANGED_SEED + 7, 0)):
            reply = server.handle(request(30473, NDR + struct.pack('<I', seed)))
            self.assertEqual(reply['id'], 30573)
            self.assertEqual(reply['body'], NDR + struct.pack('<iB3x', 0, valid))
            self.assertEqual(len(reply['body']), 16)
        with self.assertRaisesRegex(ValueError, 'Malformed'):
            server.handle(request(30473, NDR))

    def test_30038_keeps_the_right_for_its_endpoint_and_sends_no_reply(self):
        server = WindowServer(Kernel())
        right = dict(kind='port', name=9, disposition=17)
        self.assertIsNone(server.handle(request(30038, descriptors=[right], local=5)))
        self.assertEqual(server.update_tokens[5], [9])

    def test_30038_refuses_a_body_or_a_missing_or_wrong_descriptor(self):
        server = WindowServer(Kernel())
        for body, descriptors in ((b'x', [dict(kind='port', name=9)]), (b'', []), (b'', [dict(kind='ool', data=b'')])):
            with self.assertRaisesRegex(ValueError, 'Malformed'):
                server.handle(request(30038, body, descriptors))


def window_server_ids(value, found=None):
    found = [] if found is None else found
    if isinstance(value, dict):
        if value.get('kind') == 'windowserver' and isinstance(value.get('id'), int):
            found.append(value['id'])
        for item in value.values():
            window_server_ids(item, found)
    elif isinstance(value, list):
        for item in value:
            window_server_ids(item, found)
    return found


@unittest.skipUnless((CLIENT / 'client.py').exists() and os.path.exists('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e'),
                     'Apple cache or test client not provisioned')
class RealSkyLight(unittest.TestCase):
    def test_real_appkit_connects_and_carries_on_after_the_handshake(self):
        """Test client with real AppKit, not Xcode. The stop moves as work continues, so this pins what came before it."""
        label = f'test-windowserver-{os.getpid()}'
        environment = dict(os.environ, PYTHONPATH='/root/macrun-tools/arm64-deps', PYTHONDONTWRITEBYTECODE='1')
        subprocess.run([sys.executable, str(CLIENT / 'client.py'), str(ROOT), '4', label], env=environment,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        path = CLIENT / 'runs' / f'client-{label}.json'
        try:
            trace = json.loads(path.read_text())
        finally:
            path.unlink(missing_ok=True)
        # The trace keeps only recent events, so early handshake records age out; windowServerRequests is the client's
        # whole first-seen-order summary of transport requests (with counts) and is what this pins.
        summary = trace.get('windowServerRequests')
        ids = [entry['id'] for entry in summary] if isinstance(summary, list) else window_server_ids(trace)
        for number in (29010, 29000, 32000, 30378):
            self.assertIn(number, ids)
        self.assertLess(ids.index(32000), ids.index(30378))
        self.assertGreater(len(ids), ids.index(30378) + 1, 'SkyLight should carry on after 30378')
        self.assertNotIn('Malformed', str(trace.get('error')))


if __name__ == '__main__':
    unittest.main(verbosity=2)
