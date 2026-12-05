"""Portable frame protocol checks; all pixels are labelled synthetic fixtures."""
import ctypes.util,json,os,pathlib,socket,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from arm64_surface_frames import Reader,frame_record,write_frame
from arm64_surface_stream import FrameStreamPublisher,frame_buffers,receive_frame,stream_endpoint,stream_connection,local_stream_host
from arm64_zstd import Zstandard

class FrameTests(unittest.TestCase):
    def test_explicit_address_and_legacy_descriptors(self):
        with tempfile.TemporaryDirectory() as folder:
            descriptor=pathlib.Path(folder)/'stream.json'
            publisher=FrameStreamPublisher(descriptor,bind_host='127.0.0.2')
            try:
                host,port,token=stream_connection(descriptor)
                self.assertEqual(host,'127.0.0.2')
                pixels=bytes(range(128))
                publisher.publish(self.metadata(),pixels)
                with socket.create_connection((host,port),timeout=3) as peer:
                    peer.sendall(token)
                    self.assertEqual(receive_frame(peer,True).pixels,pixels)
            finally:publisher.close()
            descriptor.write_text(json.dumps(dict(version=1,port=1234,token=bytes(32).hex())))
            self.assertEqual(stream_connection(descriptor),('127.0.0.1',1234,bytes(32)))
            for value in ('0.0.0.0','8.8.8.8','224.0.0.1','localhost',None,1234):
                with self.assertRaises(ValueError):local_stream_host(value)

    def metadata(self):
        return dict(source='synthetic',surface_id=1,window_id=2,sequence=1,width=2,height=2,stride=64,pixel_format='BGRA')

    def test_exact_padded_rows_updates_and_synthetic_gate(self):
        with tempfile.TemporaryDirectory() as folder:
            pixels=bytes(range(128));metadata=self.metadata()
            write_frame(folder,metadata,pixels)
            with self.assertRaisesRegex(ValueError,'Synthetic frame rejected'):Reader(folder).poll()
            reader=Reader(folder,True);self.assertEqual(reader.poll().pixels,pixels);self.assertIsNone(reader.poll())
            write_frame(folder,dict(metadata,sequence=2),pixels[::-1])
            self.assertEqual(reader.poll().pixels,pixels[::-1])

    def test_missing_frame_does_not_consume_sequence(self):
        with tempfile.TemporaryDirectory() as folder:
            write_frame(folder,self.metadata(),bytes(128))
            header=json.loads((pathlib.Path(folder)/'current.json').read_text())
            path=pathlib.Path(folder)/header['frame'];pixels=path.read_bytes();path.unlink()
            reader=Reader(folder,True)
            with self.assertRaises(FileNotFoundError):reader.poll()
            path.write_bytes(pixels);self.assertEqual(reader.poll().pixels,pixels)

    def test_reject_malformed_metadata_and_file_size(self):
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);reader=Reader(folder,True)
            for bad in ([],dict(self.metadata(),version=1,frame='../frame-x.bgra'),dict(self.metadata(),version=1,frame='frame-x.bgra',window_id=0)):
                (root/'current.json').write_text(json.dumps(bad))
                with self.assertRaises(ValueError):reader.poll()
            write_frame(folder,self.metadata(),bytes(128))
            header=json.loads((root/'current.json').read_text());(root/header['frame']).write_bytes(b'bad')
            with self.assertRaisesRegex(ValueError,'length'):reader.poll()

    def test_metadata_atomic_replace_retries_windows_reader_race(self):
        import arm64_surface_frames as frames
        real=frames.os.replace;failures=[]
        def replace(source,destination):
            if pathlib.Path(destination).name=='current.json' and not failures:
                failures.append(True);raise PermissionError('reader holds metadata')
            return real(source,destination)
        with tempfile.TemporaryDirectory() as folder,patch.object(frames.os,'replace',replace):
            write_frame(folder,self.metadata(),bytes(128))
            self.assertEqual(len(failures),1);self.assertEqual(Reader(folder,True).poll().pixels,bytes(128))

    def test_localhost_stream_requires_token_and_retains_latest_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            descriptor=pathlib.Path(folder)/'stream.json'
            publisher=FrameStreamPublisher(descriptor)
            try:
                port,token=stream_endpoint(descriptor)
                with self.assertRaises(FileExistsError):FrameStreamPublisher(descriptor)
                self.assertEqual(stream_endpoint(descriptor),(port,token))
                publisher.publish(self.metadata(),bytes(128))
                pixels=bytes(range(128))
                publisher.publish(dict(self.metadata(),sequence=2),pixels)
                with socket.create_connection(('127.0.0.1',port),timeout=3) as peer:
                    peer.sendall(bytes(len(token)))
                    self.assertEqual(peer.recv(1),b'')
                with socket.create_connection(('127.0.0.1',port),timeout=3) as peer:
                    peer.sendall(token)
                    frame=receive_frame(peer,allow_synthetic=True)
                    self.assertEqual(frame.metadata['sequence'],2)
                    self.assertEqual(frame.pixels,pixels)
            finally:
                publisher.close()
            self.assertFalse(descriptor.exists())

    def test_opt_in_compression_sends_exact_pixels_and_has_raw_fallback(self):
        library = os.environ.get('LUMENWING_TEST_ZSTD_LIBRARY') or ctypes.util.find_library('zstd')
        if not library:
            self.skipTest('Zstandard is not installed')
        zstd = Zstandard(library)
        metadata = dict(self.metadata(), width=64, height=64, stride=256)
        pixels = bytes(range(256)) * 64
        _, encoded = frame_buffers(frame_record(metadata, pixels), zstd)
        self.assertLess(len(encoded), len(pixels))
        random = os.urandom(len(pixels))
        _, fallback = frame_buffers(frame_record(metadata, random), zstd)
        self.assertIs(fallback, random)
        with tempfile.TemporaryDirectory() as folder:
            descriptor = pathlib.Path(folder) / 'stream.json'
            publisher = FrameStreamPublisher(descriptor, zstd=zstd)
            try:
                publisher.publish(metadata, pixels)
                host, port, token = stream_connection(descriptor)
                with socket.create_connection((host, port), timeout=3) as peer:
                    peer.sendall(token)
                    with self.assertRaisesRegex(ValueError, 'encoding is unsupported'):
                        receive_frame(peer, allow_synthetic=True)
                with socket.create_connection((host, port), timeout=3) as peer:
                    peer.sendall(token)
                    frame = receive_frame(peer, allow_synthetic=True, mutable_pixels=True, zstd=zstd)
                    self.assertIsInstance(frame.pixels, bytearray)
                    self.assertEqual(frame.pixels, pixels)
                    self.assertNotIn('frame_transport', frame.metadata)
            finally:
                publisher.close()

class StreamBatch(unittest.TestCase):
    def test_partial_scatter_send_preserves_all_bytes(self):
        from arm64_surface_stream import send_buffers
        class Partial:
            def __init__(self):self.data=bytearray()
            def sendmsg(self,parts):
                data=b''.join(parts)[:3];self.data.extend(data);return len(data)
        peer=Partial();send_buffers(peer,(b'head',b'pixels'))
        self.assertEqual(peer.data,b'headpixels')

if __name__=='__main__':unittest.main(verbosity=2)
