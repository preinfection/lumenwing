import hashlib,json,struct,tempfile,unittest
from pathlib import Path
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_ca_commit_feed import CommitFeed,MAGIC
class FeedTests(unittest.TestCase):
    def test_coalescing_lookahead_never_consumes_or_crosses_ready_boundary(self):
        for index,context in enumerate((1,2,1)):self.inline(index,context)
        self.feed.pump();before=(self.feed.index,self.feed.sequence,self.feed.acknowledged,self.feed.packet)
        self.assertTrue(self.feed.ready_successor())
        self.assertEqual(before,(self.feed.index,self.feed.sequence,self.feed.acknowledged,self.feed.packet))
        self.feed.max_commits=1;self.assertFalse(self.feed.ready_successor())
        self.feed.max_commits=0
        (self.source/'2-inline.bin').unlink();self.assertFalse(self.feed.ready_successor())
        self.feed.ack(1);self.assertFalse(self.feed.ready_successor())

    def test_coalescing_requires_complete_verified_successor_and_current_epoch(self):
        for index in range(2):
            body=struct.pack('<4I',0,0,1,0);name=f'{index}-bytes.bin'
            if index==0:(self.source/name).write_bytes(body)
            (self.source/f'{index}-commit.json').write_text(json.dumps(dict(version=1,index=index,message=40002,context=1,
                parts=[dict(kind='inline',file=name,bytes=len(body),sha256=hashlib.sha256(body).hexdigest())])))
        header=self.source/'capture-format.json'
        header.write_text(json.dumps(dict(version=1,first_manifest_index=0,source_epoch=123,valid_count=2)))
        self.feed.expected_epoch=123;self.feed.pump();self.assertFalse(self.feed.ready_successor())
        (self.source/'1-bytes.bin').write_bytes(body);self.assertTrue(self.feed.ready_successor())
        header.write_text(json.dumps(dict(version=1,first_manifest_index=0,source_epoch=123,valid_count=1)))
        self.assertFalse(self.feed.ready_successor())
        header.write_text(json.dumps(dict(version=1,first_manifest_index=0,source_epoch=124,valid_count=2)))
        self.assertFalse(self.feed.ready_successor())

    def test_verified_blob_reuse_detects_same_size_replacement(self):
        path=self.source/'immutable.bin';data=b'verified bytes'
        path.write_bytes(data);digest=hashlib.sha256(data).hexdigest()
        self.assertEqual(self.feed.verified_blob(path,len(data),digest),data)
        self.assertEqual(self.feed.verified_blob(path,len(data),digest),data)
        self.assertEqual(self.feed.blob_stats['hits'],1)
        replacement=self.source/'new.bin';replacement.write_bytes(b'x'*len(data))
        replacement.replace(path)
        with self.assertRaisesRegex(ValueError,'integrity mismatch'):
            self.feed.verified_blob(path,len(data),digest)
    def test_source_history_can_be_released_after_filtering_or_native_ack(self):
        # Long-lived captured runs now permit200k commits. Metadata must not
        # accumulate for every skipped menu context or acknowledged window.
        for index,context in enumerate((2,1)):
            body=struct.pack('<4I',0,0,context,0);name=f'{index}-source.bin'
            (self.source/name).write_bytes(body)
            manifest=dict(version=1,index=index,message=40002,context=context,source_token=f'{context}:789',
                parts=[dict(kind='inline',file=name,bytes=len(body),sha256=hashlib.sha256(body).hexdigest())])
            (self.source/f'{index}-commit.json').write_text(json.dumps(manifest))
        self.feed.pump()
        self.assertEqual(self.feed.inflight['source_token'],'1:789')
        self.assertNotIn(0,self.feed.manifests);self.assertIn(1,self.feed.manifests)
        self.feed.ack(1);self.assertEqual(self.feed.manifests,{})
        self.assertEqual(self.feed.events[-1]['source_token'],'1:789') # Persistent receipt still has exact provenance.
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.source=self.root/'source';self.source.mkdir()
        self.feed=CommitFeed(self.source,self.root/'guest',1,480,628)
    def tearDown(self):self.tmp.cleanup()
    def inline(self,index,context):
        (self.source/f'{index}-inline.bin').write_bytes(struct.pack('<4I',0,0,context,0))
        (self.source/f'{index}-order.txt').write_text('')
    def test_wait_for_complete_attachments_then_preserve_descriptor_order(self):
        (self.source/'0-order.txt').write_text('ool port:abcd ool')
        (self.source/'0-block0.bin').write_bytes(struct.pack('<3I',0,1,77))
        self.feed.pump();self.assertIsNone(self.feed.inflight)
        (self.source/'0-abcd.bin').write_bytes(b'ACTUAL MEMORY ENTRY BYTES')
        (self.source/'0-block1.bin').write_bytes(b'ACTUAL OOL ATTACHMENT BYTES')
        self.feed.pump();packet=(self.root/'guest/codex-live/next.bin').read_bytes()
        self.assertEqual(struct.unpack_from('<8I',packet),(MAGIC,1,1,0,1,480,628,3))
        cursor=32;seen=[]
        for _ in range(3):
            kind,size=struct.unpack_from('<II',packet,cursor);cursor+=8;seen.append((kind,packet[cursor:cursor+size]));cursor+=size
        self.assertEqual([kind for kind,_ in seen],[1,0,1]);self.assertEqual(seen[1][1],b'ACTUAL MEMORY ENTRY BYTES')
        self.assertEqual(seen[0][1],struct.pack('<3I',0,1,77)) # host does not relocate context bytes.
    def test_verified_live_context_ignores_unrelated_missing_attachment(self):
        header=dict(version=1,first_manifest_index=0,source_epoch=123,valid_count=2)
        (self.source/'capture-format.json').write_text(json.dumps(header))
        self.feed.expected_epoch=123
        for index,context in enumerate((2,1)):
            body=struct.pack('<4I',0,0,context,0);name=f'{index}-source.bin'
            manifest=dict(version=1,index=index,message=40002,context=context,source_epoch=123,
                source_received_ns=456,parts=[dict(kind='inline',file=name,bytes=len(body),sha256=hashlib.sha256(body).hexdigest())])
            if context==1:(self.source/name).write_bytes(body)
            (self.source/f'{index}-commit.json').write_text(json.dumps(manifest))
        self.feed.pump()
        self.assertEqual(self.feed.inflight['index'],1)
        self.assertEqual(self.feed.inflight['source_received_ns'],456)
    def test_inline_stream_with_descriptors_has_its_context_at_plus_four(self):
        # r53, real Xcode with Liquid Glass off: an inline 40002 with descriptors starts flags, context, as a block does. It stopped the live path at 03:29.
        (self.source/'0-inline.bin').write_bytes(struct.pack('<4I',1,1,0x83ba047c,0))
        (self.source/'0-block0.bin').write_bytes(b'ACTUAL IMAGE BYTES')
        (self.source/'0-order.txt').write_text('ool')
        self.feed.pump();packet=(self.root/'guest/codex-live/next.bin').read_bytes()
        self.assertEqual(struct.unpack_from('<8I',packet),(MAGIC,1,1,0,1,480,628,2))
        kind,size=struct.unpack_from('<II',packet,32);self.assertEqual(kind,2)
        self.assertEqual(struct.unpack_from('<II',packet,32+8+size),(1,18))
    def test_a_header_missing_for_a_moment_means_wait_and_never_reads_past_its_limit(self):
        # r58: the source replaces capture-format.json at every commit. It stopped the live renderer at 07:58 while the user was clicking.
        self.inline(0,1);self.inline(1,1)
        header=dict(version=1,first_manifest_index=2,source_epoch=123,valid_count=1)
        (self.source/'capture-format.json').write_text(json.dumps(header))
        self.feed.pump();self.assertEqual(self.feed.inflight['index'],0);self.feed.ack(1)
        (self.source/'capture-format.json').unlink()
        self.feed.pump();self.assertIsNone(self.feed.inflight);self.assertIn('replaced',self.feed.wait_reason)
        header['valid_count']=2;(self.source/'capture-format.json').write_text(json.dumps(header))
        self.feed.pump();self.assertEqual(self.feed.inflight['index'],1)
    def test_context_filter_order_and_acknowledgement_backpressure(self):
        self.inline(0,2);self.inline(1,1);self.inline(2,1)
        self.feed.pump();first=(self.root/'guest/codex-live/next.bin').read_bytes();self.assertEqual(self.feed.inflight['index'],1)
        self.feed.pump();self.assertEqual((self.root/'guest/codex-live/next.bin').read_bytes(),first)
        with self.assertRaises(ValueError):self.feed.ack(2)
        self.feed.ack(1);self.feed.pump();self.assertEqual(self.feed.inflight['index'],2);self.assertEqual(self.feed.inflight['sequence'],2)
    def test_never_skip_missing_global_commit(self):
        self.inline(1,1);self.feed.pump();self.assertIsNone(self.feed.inflight);self.assertEqual(self.feed.index,0)
    def test_commit_limit_ends_only_after_native_ack(self):
        self.feed.max_commits=1;self.inline(0,1);self.feed.pump();self.assertFalse(self.feed.done)
        self.feed.ack(1);self.assertTrue(self.feed.done);self.assertEqual(struct.unpack_from('<I',(self.root/'guest/codex-live/next.bin').read_bytes(),8)[0],0)
    def test_memory_packets_match_the_file_transport_through_completion(self):
        self.inline(0,1);self.feed.max_commits=1
        memory=CommitFeed(self.source,self.root/'memory',1,480,628,max_commits=1,memory_packets=True)
        self.assertIsNone(memory.packet)
        self.feed.pump();memory.pump()
        path=self.root/'guest/codex-live/next.bin'
        self.assertEqual(memory.packet,path.read_bytes())
        self.feed.ack(1);memory.ack(1)
        self.assertTrue(memory.done);self.assertEqual(memory.packet,path.read_bytes())
        self.assertFalse((self.root/'memory/codex-live').exists())
    def test_restart_cannot_inherit_previous_done_packet(self):
        self.feed.finish('old run ended');self.assertTrue((self.root/'guest/codex-live/next.bin').exists())
        new=CommitFeed(self.source,self.root/'guest',1,480,628)
        new.pump();self.assertFalse((self.root/'guest/codex-live/next.bin').exists())
    def test_manifest_reuses_canonical_bytes_and_rejects_corruption(self):
        body=struct.pack('<3I',0,0,1);(self.source/'canonical.bin').write_bytes(body)
        manifest=dict(version=1,index=0,message=40002,context=1,parts=[dict(kind='inline',file='canonical.bin',bytes=len(body),sha256=hashlib.sha256(body).hexdigest())])
        (self.source/'0-commit.json').write_text(json.dumps(manifest));self.feed.pump();self.assertIsNotNone(self.feed.inflight)
        self.feed.ack(1);manifest['index']=1;(self.source/'1-commit.json').write_text(json.dumps(manifest));(self.source/'canonical.bin').write_bytes(body+b'BAD')
        with self.assertRaisesRegex(ValueError,'integrity mismatch'):self.feed.pump()
    def test_a_sync_part_reaches_the_companion_as_its_own_kind(self):
        import hashlib
        body=struct.pack('<3I',0,1,1);mark=b'\1'
        (self.source/'a.bin').write_bytes(body);(self.source/'b.bin').write_bytes(mark)
        parts=[dict(kind='ool',file='a.bin',bytes=len(body),sha256=hashlib.sha256(body).hexdigest()),dict(kind='sync',file='b.bin',bytes=1,sha256=hashlib.sha256(mark).hexdigest())]
        (self.source/'0-commit.json').write_text(json.dumps(dict(version=1,index=0,message=40003,context=1,parts=parts)))
        context,data=self.feed.descriptors(0)
        self.assertEqual([kind for kind,_,_ in data],[1,4])
    def test_a_surface_part_reaches_the_companion_as_its_own_kind(self):
        import hashlib
        body=struct.pack('<3I',0,1,1);record=bytes(30)
        (self.source/'a.bin').write_bytes(body);(self.source/'b.bin').write_bytes(record)
        parts=[dict(kind='ool',file='a.bin',bytes=len(body),sha256=hashlib.sha256(body).hexdigest()),dict(kind='surface',file='b.bin',bytes=30,sha256=hashlib.sha256(record).hexdigest())]
        (self.source/'0-commit.json').write_text(json.dumps(dict(version=1,index=0,message=40003,context=1,parts=parts)))
        context,data=self.feed.descriptors(0)
        self.assertEqual((context,[kind for kind,_,_ in data]),(1,[1,3]))
    def test_context_client_identity_round_trip_and_invalid_payloads(self):
        import hashlib
        body=struct.pack('<3I',0,1,1)
        (self.source/'a.bin').write_bytes(body)
        for payload,valid in ((struct.pack('<I',8),True),(struct.pack('<I',0),False),(b'BAD',False)):
            (self.source/'b.bin').write_bytes(payload)
            parts=[dict(kind='ool',file='a.bin',bytes=len(body),sha256=hashlib.sha256(body).hexdigest()),
                   dict(kind='context-client',file='b.bin',bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest())]
            (self.source/'0-commit.json').write_text(json.dumps(dict(version=1,index=0,message=40003,context=1,parts=parts)))
            self.feed.manifests.clear()
            if valid:
                context,data=self.feed.descriptors(0)
                self.assertEqual((context,data[1][0],data[1][1]),(1,6,payload))
            else:
                with self.assertRaisesRegex(ValueError,'Invalid context-client'):
                    self.feed.descriptors(0)
    def test_manifest_format_waits_for_atomic_marker_even_if_order_is_ready(self):
        self.inline(0,1);(self.source/'capture-format.json').write_text(json.dumps(dict(version=1,first_manifest_index=0)))
        self.feed.pump();self.assertIsNone(self.feed.inflight)
    def test_current_epoch_boundary_hides_old_future_files(self):
        self.inline(0,1);self.inline(1,1)
        header=dict(version=1,first_manifest_index=2,source_epoch=123,valid_count=1)
        (self.source/'capture-format.json').write_text(json.dumps(header))
        self.feed.expected_epoch=124;self.feed.pump();self.assertIsNone(self.feed.inflight)
        self.assertIn('epoch',self.feed.wait_reason)
        self.feed.expected_epoch=123;self.feed.pump();self.assertEqual(self.feed.inflight['index'],0)
        self.feed.ack(1);self.feed.pump();self.assertIsNone(self.feed.inflight)
        self.assertIn('accepted',self.feed.wait_reason)
        header['valid_count']=2;(self.source/'capture-format.json').write_text(json.dumps(header))
        self.feed.pump();self.assertEqual(self.feed.inflight['index'],1)
if __name__=='__main__':unittest.main()
