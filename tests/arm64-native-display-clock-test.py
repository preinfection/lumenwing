"""Authenticated clock packet validation and stale-page invalidation, not FPS."""
import ctypes,json,os,socket,struct,sys,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_display_timing import NativeTimingReceiver,poll_refresh_page
from arm64_mach import HostRegion

class Checks(unittest.TestCase):
    def test_packet_authentication_age_and_replay_guards(self):
        with tempfile.TemporaryDirectory() as temporary:
            receiver=NativeTimingReceiver(Path(temporary)/'clock.json','127.0.0.1')
            try:
                config=json.loads(receiver.path.read_text());peer=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
                def send(token,sequence,wall,period=16_666_667):peer.sendto(token+struct.pack('<5Q',sequence,123456,wall,period,999),('127.0.0.1',config['port']))
                now=time.time_ns();send(bytes(32),21,now);send(receiver.token,21,now-300_000_000)
                send(receiver.token,21,now,1);self.assertIsNone(receiver.poll());self.assertEqual(receiver.accepted,0)
                send(receiver.token,21,time.time_ns());self.assertIsNotNone(receiver.poll());self.assertEqual(receiver.accepted,1)
                send(receiver.token,99,receiver.wall);receiver.poll();self.assertEqual(receiver.accepted,1)
                with patch('arm64_display_timing.time.time_ns',return_value=receiver.wall+251_000_000):self.assertIsNone(receiver.poll())
                peer.close()
            finally:receiver.close()
            self.assertFalse(receiver.path.exists())

    def test_valid_page_is_cleared_when_the_real_observation_would_be_stale(self):
        with tempfile.TemporaryDirectory() as temporary,patch.dict(os.environ,
                LUMENWING_HOST_VBLANK_PAGE='1',LUMENWING_HOST_VBLANK_DESCRIPTOR_BASE=str(Path(temporary)/'clock.json'),
                LUMENWING_HOST_VBLANK_BIND='127.0.0.1'):
            region=HostRegion(16384,False);server=SimpleNamespace(refresh_timing_memory=17)
            kernel=SimpleNamespace(launchd=SimpleNamespace(windowserver=server),ports={17:{'region':region}},record=lambda event:None)
            poll_refresh_page(kernel,force=True);self.assertEqual(ctypes.string_at(region.address+136,1),b'\0')
            receiver=server.native_timing_receiver
            try:
                with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as peer:
                    peer.sendto(receiver.token+struct.pack('<5Q',21,123456,time.time_ns(),16_666_667,999),receiver.peer.getsockname())
                poll_refresh_page(kernel,force=True);self.assertEqual(ctypes.string_at(region.address+136,1),b'\x01')
                self.assertEqual(struct.unpack('<Q',ctypes.string_at(region.address+8,8))[0],16_666_667)
                with patch('arm64_display_timing.time.time_ns',return_value=receiver.wall+251_000_000):poll_refresh_page(kernel,force=True)
                self.assertEqual(ctypes.string_at(region.address+136,1),b'\0')
            finally:receiver.close()

if __name__=='__main__':unittest.main(verbosity=2)
