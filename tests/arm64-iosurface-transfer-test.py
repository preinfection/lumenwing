"""IOSurface Mach rights retain live pixels across a real Unix descriptor transfer."""
import os,pathlib,socket,struct,sys,tempfile,time,types,unittest,zlib
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from arm64_memory import Budget
from arm64_ipc import IPCKernel,Right
from arm64_iosurface import Manager,touched,zero_pixel_crc
from arm64_task_link import Link

class Transfers(unittest.TestCase):
    def test_zero_pixel_checksum_includes_partial_final_chunk(self):
        for size in (0,65535,65536,65537,200000):
            self.assertEqual(zero_pixel_crc(size),zlib.crc32(bytes(size)))

    def kernel(self):
        cpu=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        k=IPCKernel(cpu,Budget(64*1024*1024),lambda a,n:cpu.mem_read(a,n))
        k.iosurfaces=Manager(k)
        return k

    def test_live_pixels_control_identity_and_round_trip(self):
        source=self.kernel();target=self.kernel();a,b=socket.socketpair()
        left=Link(types.SimpleNamespace(kernel=source,lost=lambda link:None),a,'left')
        right=Link(types.SimpleNamespace(kernel=target,lost=lambda link:None),b,'right')
        try:
            error,s=source.iosurfaces.create(dict(surfaces={}),dict(IOSurfaceWidth=4,IOSurfaceHeight=3,IOSurfaceBytesPerElement=4,IOSurfacePixelFormat=0x42475241))
            self.assertEqual(error,0)
            source.machine.mem_write(s.address,b'original pixels')
            port=source.new_port('iosurface',surface_id=s.id)
            source.ports[port].update(transit_refs=1,send_transit=1)
            received=[]
            right.on_probe=lambda token:received.append(right.bring(token))
            left.send('probe',left.export(Right(port,17,17)))
            deadline=time.monotonic()+3
            while not received and time.monotonic()<deadline:right.poll()
            self.assertTrue(received)
            imported=target.iosurfaces.from_port(received[0].name)
            self.assertEqual(imported.id,s.id)
            client=dict(surfaces={})
            error,metadata,_=target.iosurfaces.connect_method(client,34,(received[0].name,),b'',(0,0),3176,0,(0,0))
            self.assertEqual(error,0)
            self.assertEqual(struct.unpack_from('<QQ',metadata),(imported.address,imported.control_address))
            self.assertEqual(bytes(target.machine.mem_read(imported.address,15)),b'original pixels')
            self.assertTrue(touched(imported))
            generation=imported.generation
            self.assertTrue(touched(imported))
            self.assertEqual(imported.generation,generation)
            source.machine.mem_write(s.address,b'remote!')
            self.assertTrue(touched(imported))
            self.assertGreater(imported.generation,generation)
            target.machine.mem_write(imported.address,b'updated')
            self.assertEqual(bytes(source.machine.mem_read(s.address,7)),b'updated')
            source.machine.mem_write(s.control_address+12,b'\x09\0\0\0')
            self.assertEqual(bytes(target.machine.mem_read(imported.control_address+12,4)),b'\x09\0\0\0')
            # An arriving right can be sent home without copying the object or its pages.
            returned=[];left.on_probe=lambda token:returned.append(left.bring(token))
            right.send('probe',right.export(received[0]))
            deadline=time.monotonic()+3
            while not returned and time.monotonic()<deadline:left.poll()
            self.assertTrue(returned)
            self.assertIs(source.iosurfaces.from_port(returned[0].name),s)
            self.assertEqual(len(source.iosurfaces.surfaces),1)
            self.assertEqual(len(target.iosurfaces.surfaces),1)
        finally:
            left.close_descriptors();right.close_descriptors();a.close();b.close()

    def test_ids_are_shared_by_managers_in_a_run(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'LUMENWING_PROC_REGISTRY':folder}):
            a=Manager(types.SimpleNamespace());b=Manager(types.SimpleNamespace())
            self.assertEqual([a.allocate_id(),b.allocate_id(),a.allocate_id()],[1,2,3])

    def test_bad_descriptor_indices_are_rejected(self):
        a,b=socket.socketpair();link=Link(types.SimpleNamespace(kernel=self.kernel()),a,'test')
        try:
            with self.assertRaisesRegex(ValueError,'descriptor indices'):link.bring(('iosurface-fds',0,0,{}))
        finally:a.close();b.close()

if __name__=='__main__':unittest.main(verbosity=2)
