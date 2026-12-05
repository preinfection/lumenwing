"""Win32 window input regression. Uses labelled fixture pixels and window-local messages."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'windows'))
from native_viewer import Input, Receipt, Snapshot, load, save_snapshot, simulator_record

SIZE = 100, 200
API = c.WinDLL('user32', use_last_error=True) if os.name=='nt' else None


def win32(name, restype, *argtypes):
    if API is None:
        return None
    method = getattr(API, name)
    method.restype = restype
    method.argtypes = argtypes
    return method


enum_callback = (c.WINFUNCTYPE if os.name=='nt' else c.CFUNCTYPE)(w.BOOL, w.HWND, w.LPARAM)
enum_windows = win32('EnumWindows', w.BOOL, enum_callback, w.LPARAM)
get_class = win32('GetClassNameW', c.c_int, w.HWND, w.LPWSTR, c.c_int)
get_pid = win32('GetWindowThreadProcessId', w.DWORD, w.HWND, c.POINTER(w.DWORD))
get_client = win32('GetClientRect', w.BOOL, w.HWND, c.POINTER(w.RECT))
post = win32('PostMessageW', w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
resize = win32('SetWindowPos', w.BOOL, w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)


def find_owned_window():
    matches = []

    @enum_callback
    def visit(hwnd, unused):
        pid = w.DWORD()
        get_pid(hwnd, c.byref(pid))
        if pid.value == os.getpid():
            name = c.create_unicode_buffer(64)
            get_class(hwnd, name, len(name))
            if name.value == 'macrunNativeViewer':
                matches.append(hwnd)
        return True

    enum_windows(visit, 0)
    return matches[0] if len(matches) == 1 else None


def wait_for(operation):
    deadline = time.monotonic()+3
    while time.monotonic() < deadline:
        if result := operation():
            return result
        time.sleep(.008)
    raise AssertionError('Timed out waiting for the labelled fixture window')


@unittest.skipUnless(os.name=='nt' and os.environ.get('LUMENWING_TEST_NATIVE_VIEWER'), 'requires a Win32 viewer DLL')
class NativeInput(unittest.TestCase):
    def setUp(self):
        self.native = load(os.environ['LUMENWING_TEST_NATIVE_VIEWER'])
        self.assertGreaterEqual(self.native.abi, 7)
        self.assertTrue(self.native.start(2, 5))
        self.addCleanup(self.native.close)
        self.hwnd = wait_for(find_owned_window)
        width, height = SIZE
        pixels = (c.c_uint32*(width*height))(*([0xff442211]*(width*height)))
        self.assertTrue(self.native.present(pixels, width, height, width*4, 1))
        proof = Receipt()
        wait_for(lambda: self.native.receipt(c.byref(proof)))
        self.assertEqual(proof.sequence, 1)

    def mouse(self, message, x, y, wparam=0):
        self.assertTrue(post(self.hwnd, message, wparam, (x&0xffff)|((y&0xffff)<<16)))

    def key(self, message, vk, scan):
        self.assertTrue(post(self.hwnd, message, vk, 1|(scan<<16)))

    def client(self):
        result = w.RECT()
        self.assertTrue(get_client(self.hwnd, c.byref(result)))
        return result.right, result.bottom

    def drain(self, count):
        events = []

        def take():
            item = Input()
            stamp = c.c_uint64()
            while self.native.input_timed(c.byref(item),c.byref(stamp)):
                events.append((item,stamp.value))
                item = Input()
            return events if len(events)>=count else None

        return wait_for(take)

    def test_resize_letterboxing_and_ordered_captured_drag(self):
        self.assertTrue(resize(self.hwnd, None, 0, 0, 620, 397, 0x0016))
        width, height = self.client()
        scale = min(width/SIZE[0],height/SIZE[1])
        fitted = int(SIZE[0]*scale), int(SIZE[1]*scale)
        left, top = (width-fitted[0])//2, (height-fitted[1])//2
        self.assertGreater(left, 2)
        self.mouse(0x0201, 1, top+10, 1)   # Letterbox is inert.
        self.mouse(0x0202, 1, top+10)
        self.mouse(0x0201, left, top, 1)
        self.mouse(0x0200, left-100, top+40, 1)
        self.mouse(0x0200, left+40, top+80, 1)
        self.mouse(0x0202, width+100, height+100)
        events = self.drain(4)
        self.assertEqual([item.type for item,_ in events], [1,4,4,2])
        for (item,_), (x,y) in zip(events, [(0,0),(0,40),(40,80),(fitted[0]-1,fitted[1]-1)]):
            self.assertAlmostEqual(item.x, (x+.5)*SIZE[0]/fitted[0])
            self.assertAlmostEqual(item.y, (y+.5)*SIZE[1]/fitted[1])
        self.assertEqual([stamp for _,stamp in events], sorted(stamp for _,stamp in events))
        item,stamp = events[0]
        meta = dict(width=100,height=200,display_rotation=270,source='guest',source_epoch_verified=True,
                    present_order_verified=True,source_epoch=88,source_token='88:123',window_id=1,
                    device_udid='D766F277-7283-4DF7-9DC1-39B47B790A95')
        record=simulator_record(item,stamp,meta)
        self.assertEqual((record['frame_sequence'],record['collected_qpc_ns'],record['display_rotation']), (1,stamp,270))

    def test_focus_loss_and_close_release_held_controls(self):
        width, height = self.client()
        self.mouse(0x0201, width//2, height//2, 1)
        self.key(0x0100, 0x11, 0x11d)  # Right control extended scan.
        self.key(0x0100, 0x41, 0x1e)
        self.assertTrue(post(self.hwnd, 0x0008, 0, 0))  # WM_KILLFOCUS.
        self.mouse(0x0202, width//2, height//2)
        self.key(0x0101, 0x41, 0x1e)
        events = self.drain(6)
        self.assertEqual([(event.type,event.scan) for event,_ in events],
                         [(1,0),(6,0x11d),(6,0x1e),(2,0),(7,0x1e),(7,0x11d)])
        self.mouse(0x0201, width//2, height//2, 1)
        self.key(0x0100, 0x7b, 88)
        self.assertTrue(post(self.hwnd, 0x0010, 0, 0))  # WM_CLOSE.
        wait_for(lambda: self.native.running()==0)
        events = self.drain(4)
        self.assertEqual([(event.type,event.scan) for event,_ in events], [(1,0),(6,88),(2,0),(7,88)])

    def test_screenshot_hotkey_saves_verified_fixture_pixels_without_guest_key(self):
        from PIL import Image

        self.key(0x0100, 0x7a, 87)
        self.key(0x0101, 0x7a, 87)
        info = Snapshot()
        wait_for(lambda: self.native.snapshot(c.byref(info),None,0,0))
        self.assertEqual(info.receipt.sequence,1)
        pixels = (c.c_ubyte*info.bytes)()
        self.assertFalse(self.native.snapshot(c.byref(info),pixels,info.bytes,2))
        self.assertTrue(self.native.snapshot(c.byref(info),pixels,info.bytes,1))
        event = Input()
        self.assertFalse(self.native.input(c.byref(event)))
        raw = bytes(pixels)
        width,height = SIZE
        self.assertEqual(raw, b'\x11\x22\x44\xff'*(width*height))
        digest = hashlib.sha256(raw).hexdigest()
        metadata = dict(width=width,height=height,sequence=1,source='guest',source_epoch_verified=True,
                        present_order_verified=True,source_epoch=88,source_token='88:123',window_id=1,
                        device_udid='D766F277-7283-4DF7-9DC1-39B47B790A95',source_commit=1,display_rotation=0)
        with tempfile.TemporaryDirectory() as folder:
            file = save_snapshot(Path(folder),info,raw,metadata,digest)
            with Image.open(file) as image:
                self.assertEqual(image.size,SIZE)
                self.assertEqual(image.getpixel((0,0)),(0x44,0x22,0x11))
            proof = json.loads(file.with_suffix('.json').read_text())
            self.assertEqual(proof['sha256_png'],hashlib.sha256(file.read_bytes()).hexdigest())
            self.assertEqual(proof['sha256_bgra'],digest)
            with self.assertRaisesRegex(ValueError,'does not match'):
                save_snapshot(Path(folder),info,raw,metadata,'00'*32)


if __name__ == '__main__':
    unittest.main(verbosity=2)
