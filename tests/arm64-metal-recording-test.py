"""Recorded uploads, relocation and corruption boundaries without a GPU dependency."""
import ctypes as c
import json
from pathlib import Path
import sys,tempfile,unittest
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_metal_recording import Recording
from arm64_metal_replay import Replay


class RecordingChecks(unittest.TestCase):
    def test_changed_chunks_replay_exactly_and_reused_addresses_get_new_identities(self):
        storage=c.create_string_buffer(131073)
        def contents(handle):return c.addressof(storage)
        def length(handle):return len(storage)
        native=SimpleNamespace(xm2v_buffer_contents=contents,xm2v_buffer_length=length)
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'recording';recording=Recording(root,native)
            recording.handles[10]=1;recording.kinds[1]='device';recording.next_handle=2
            new=recording.wrap('buffer_new',lambda *a:20,c.c_void_p,(c.c_void_p,c.c_uint64,c.c_uint64,c.c_void_p))
            drop=recording.wrap('buffer_release',lambda *a:None,None,(c.c_void_p,))
            new(10,len(storage),0,None)
            recording.sync_inputs('buffer_did_modify_range',(20,0,len(storage)))
            recording.sync_inputs('buffer_did_modify_range',(20,0,len(storage)))
            storage[70000]=b'Q'
            recording.sync_inputs('buffer_did_modify_range',(20,0,len(storage)))
            drop(20);new(10,len(storage),0,None)
            recording.close(True)
            rows=[json.loads(line) for line in (root/'calls.jsonl').read_text().splitlines()]
            writes=[row for row in rows if 'buffer_write' in row]
            self.assertEqual([r['offset'] for r in writes],[0,65536,131072,65536])
            self.assertEqual([r['result_handle'] for r in rows if 'result_handle' in r],[2,3])
            rebuilt=bytearray(len(storage))
            replay=Replay(root,SimpleNamespace(xm2v_buffer_contents=contents,xm2v_buffer_length=length,xm2v_last_error=lambda:b''),'unused','unused')
            for row in writes:
                data=replay.blob(row['data']);rebuilt[row['offset']:row['offset']+len(data)]=data
            self.assertEqual(rebuilt,storage.raw)
            self.assertLess(recording.retained,140000)

    def test_pointer_payloads_relocate_without_retaining_process_addresses(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'recording';recording=Recording(root,None)
            recording.handles[0x12345678]=4
            raw=(c.c_uint64*2)(0x12345678,0x9988)
            node=recording.descriptor(raw,16,(0,))
            recording.close(True)
            contents=lambda handle:0;length=lambda handle:0
            native=SimpleNamespace(xm2v_buffer_contents=contents,xm2v_buffer_length=length,xm2v_last_error=lambda:b'')
            replay=Replay(root,native,'unused','unused');replay.handles[4]=0xabcdef
            keep=[];arg=replay.argument(node,'ptr',keep)
            self.assertEqual((c.c_uint64*2).from_buffer(arg)[:],[0xabcdef,0x9988])
            payload=(root/'blobs'/node['blob']).read_bytes()
            self.assertEqual(payload[:8],bytes(8))
            (root/'blobs'/node['blob']).write_bytes(bytes(16))
            second=Replay(root,native,'unused','unused')
            with self.assertRaisesRegex(ValueError,'hash changed'):second.blob(node)

    def test_incomplete_recordings_and_raw_pointer_arguments_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'recording';recording=Recording(root,None);recording.close(False)
            native=SimpleNamespace(xm2v_buffer_contents=lambda x:0,xm2v_buffer_length=lambda x:0,xm2v_last_error=lambda:b'')
            replay=Replay(root,native,'unused','unused')
            with self.assertRaisesRegex(ValueError,'incomplete'):replay.run()
            with self.assertRaisesRegex(ValueError,'raw pointer'):replay.argument({'value':0xdeadbeef},'ptr',[])

    def test_large_immutable_inputs_use_a_verified_mapping(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)/'recording';recording=Recording(root,None)
            data=b'abc'*(3*1024*1024)
            node=recording.blob(data);recording.close(True)
            native=SimpleNamespace(xm2v_buffer_contents=lambda x:0,xm2v_buffer_length=lambda x:0,xm2v_last_error=lambda:b'')
            replay=Replay(root,native,'unused','unused');keep=[]
            address=replay.argument(node,'ptr',keep)
            self.assertEqual(c.string_at(address,3),b'abc')
            self.assertEqual(c.string_at(address.value+len(data)-3,3),b'abc')
            self.assertEqual(replay.cached_bytes,0)
            self.assertEqual(len(keep),1)
            keep[0].close()


if __name__=='__main__':unittest.main(verbosity=2)
