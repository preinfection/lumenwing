"""Portable frame protocol checks; all pixels are labelled synthetic fixtures."""
import json,pathlib,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from arm64_surface_frames import Reader,write_frame

class FrameTests(unittest.TestCase):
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

if __name__=='__main__':unittest.main(verbosity=2)
