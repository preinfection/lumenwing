"""Capture transport contracts only: TEST bytes, no renderer/window claims."""
import hashlib,json,os,struct,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_ca_render import Manager
class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.folder=Path(self.temp.name)
        class Kernel:
            ports={7:dict(kind='memory_object',shared_address=4096,size=16)}
            def read(self,address,size):return b'TEST MEMORY DATA'
            def record(self,event):pass
        self.kernel=Kernel();self.manager=Manager(self.kernel);self.contexts={1:dict(id=1,port=9)}
        self.env=patch.dict(os.environ,dict(LUMENWING_CA_CAPTURE_DIR=str(self.folder),LUMENWING_CA_VIEW_DIR=''))
        self.env.start()
    def tearDown(self):self.env.stop();self.temp.cleanup()
    def enqueue(self,body,descriptors=(),message=40002):
        self.manager.enqueue(self.contexts,dict(id=message,remote=0,local=9,body=body,descriptors=list(descriptors)))
    def manifest(self,n):return json.loads((self.folder/f'{n}-commit.json').read_text())
    def test_registered_context_client_is_not_misread_as_memory(self):
        self.kernel.ports[19]=dict(kind='guest',receive=True,send=True)
        contexts={8:dict(id=8,port=9,client_rights=(10,19,0))}
        descriptor=dict(kind='port',name=19,disposition=17)
        info=self.manager.shared_memory(descriptor,contexts)
        self.assertEqual((info['part'],info['context']),('context-client',8))
        self.assertEqual((self.folder/info['capture_file']).read_bytes(),struct.pack('<I',8))
        with self.assertRaisesRegex(ValueError,'not a shared memory entry'):
            self.manager.shared_memory(descriptor,{})
        self.assertEqual(self.manager.shared_memory(dict(descriptor,disposition=18),contexts)['part'],'sync')
        contexts[9]=dict(id=9,port=10,client_rights=(10,19,0))
        with self.assertRaisesRegex(ValueError,'not a shared memory entry'):
            self.manager.shared_memory(descriptor,contexts)
    def test_a_capturing_run_outlasts_the_memory_budget_and_holds_no_copy(self):
        # r56, real Xcode: five empty commits per click. At 64 a Mach message stopped by name, which ends the run, after about ten clicks.
        for index in range(200):self.enqueue(struct.pack('<4I',0,1,index,0))
        self.assertEqual(len(self.manager.pending),200);self.assertEqual(self.manager.pending_bytes,0)
        self.assertNotIn('body',self.manager.pending[0])
        self.assertEqual((self.folder/'199-inline.bin').read_bytes(),struct.pack('<4I',0,1,199,0))
    def test_a_capturing_run_still_has_a_stated_end(self):
        self.manager.MAX_CAPTURED_MESSAGES=2
        self.enqueue(struct.pack('<4I',0,1,1,0));self.enqueue(struct.pack('<4I',0,1,2,0))
        with self.assertRaisesRegex(ValueError,'implementation budget'):self.enqueue(struct.pack('<4I',0,1,3,0))
    def test_a_run_that_does_not_capture_keeps_the_exact_bytes_and_the_original_budget(self):
        with patch.dict(os.environ,dict(LUMENWING_CA_CAPTURE_DIR='',LUMENWING_LIVE_DIR='')):
            for index in range(64):self.enqueue(struct.pack('<4I',0,1,index,0))
            self.assertEqual(self.manager.pending[63]['body'],struct.pack('<4I',0,1,63,0))
            with self.assertRaisesRegex(ValueError,'implementation budget'):self.enqueue(struct.pack('<4I',0,1,64,0))
    def test_duplicate_inline_has_an_explicit_canonical_reference(self):
        body=struct.pack('<4I',0,0,1,77)
        self.enqueue(body);self.enqueue(body)
        self.assertFalse((self.folder/'1-inline.bin').exists())
        part=self.manifest(1)['parts'][0]
        self.assertEqual(part['file'],'0-inline.bin');self.assertEqual((self.folder/part['file']).read_bytes(),body)
        self.assertEqual(part['sha256'],hashlib.sha256(body).hexdigest())
        self.assertEqual(json.loads((self.folder/'capture-format.json').read_text())['first_manifest_index'],0)
    def test_descriptor_order_and_kind_survive_data_deduplication(self):
        stream=struct.pack('<3I',0,1,77)
        self.enqueue(b'',[dict(kind='ool',data=stream),dict(kind='port',name=7),dict(kind='ool',data=b'TEST MEMORY DATA')],40003)
        parts=self.manifest(0)['parts'];self.assertEqual([p['kind'] for p in parts],['ool','port','ool'])
        self.assertEqual(parts[1]['file'],parts[2]['file'])
        for part in parts:self.assertEqual(hashlib.sha256((self.folder/part['file']).read_bytes()).hexdigest(),part['sha256'])
    def test_mapping_comes_from_the_existing_window_context_and_shape(self):
        class Server:
            windows={4:dict(layer_context=1,ordered=True,regions={'SetWindowShape':b'TEST REGION'})}
            def region_bounds(self,region):self.region=region;return 0,0,480,628
        server=Server();self.kernel.launchd=types.SimpleNamespace(windowserver=server)
        self.enqueue(struct.pack('<3I',0,0,1))
        mapping=self.manifest(0)['window_mapping']
        self.assertEqual((mapping['context'],mapping['window'],mapping['width'],mapping['height']),(1,4,480,628))
        self.assertTrue(mapping['ordered']);self.assertEqual(server.region,b'TEST REGION')
    def test_a_sync_request_is_marked_and_answered_once_the_commit_is_accepted(self):
        # r72: real CA::Render::encode_sync_request's send-once right. Real commit_transaction then waits with no timeout.
        import types
        from arm64_ca_render import Manager
        queued=[]
        kernel=types.SimpleNamespace(ports={9:dict(kind='guest',receive=True,transit_refs=1),10:dict(kind='guest')},record=lambda event:None,_enqueue=lambda name,message:queued.append((name,message)))
        manager=Manager.__new__(Manager);manager.kernel=kernel;manager.pending=[]
        info=manager.shared_memory(dict(kind='port',name=9,disposition=18))
        self.assertEqual((info['part'],info['bytes']),('sync',1));self.assertEqual(queued,[],'no answer before the commit is accepted')
        manager.answer_sync([info])
        self.assertEqual([name for name,_ in queued],[9]);self.assertEqual(queued[0][1].body if hasattr(queued[0][1],'body') else b'',b'');self.assertEqual(kernel.ports[9]['transit_refs'],0)
        with self.assertRaisesRegex(ValueError,'not a shared memory entry'):manager.shared_memory(dict(kind='port',name=10,disposition=18))
    def test_a_real_surface_port_is_saved_with_its_shape_and_real_bytes(self):
        # r68's stop 4: real CA::Render::copy_image sends a catalog image's IOSurface.
        import hashlib,struct,types
        from arm64_ca_render import Manager,SURFACE_HEADER,surface_record
        pixels=bytes(range(16))*4
        surface=types.SimpleNamespace(id=5,width=4,height=4,stride=16,pixel_format=0x42475241,bytes_per_element=4,alloc_size=len(pixels),address=0x7000)
        kernel=types.SimpleNamespace(ports={9:dict(kind='iosurface',surface_id=5),10:dict(kind='iosurface',surface_id=6),11:dict(kind='task')},read=lambda a,n:pixels[:n] if a==0x7000 else None,
                                     iosurfaces=types.SimpleNamespace(get=lambda i:surface if i==5 else None))
        manager=Manager.__new__(Manager);manager.kernel=kernel;manager.pending=[]
        info=manager.shared_memory(dict(kind='port',name=9,disposition=17))
        record=surface_record(surface,pixels)
        self.assertEqual(struct.unpack_from('<6I',record),(4,4,16,0x42475241,4,len(pixels)));self.assertEqual(record[SURFACE_HEADER:],pixels)
        self.assertEqual((info['part'],info['bytes'],info['sha256']),('surface',len(record),hashlib.sha256(record).hexdigest()))
        with self.assertRaisesRegex(ValueError,'does not exist'):manager.shared_memory(dict(kind='port',name=10,disposition=17))
        with self.assertRaisesRegex(ValueError,'not a shared memory entry'):manager.shared_memory(dict(kind='port',name=11,disposition=17))
    def test_capture_can_start_on_a_live_manager_without_manifest_state(self):
        with patch.dict(os.environ,dict(LUMENWING_CA_CAPTURE_DIR='',LUMENWING_LIVE_DIR='')):
            self.enqueue(struct.pack('<3I',0,0,1))
        self.enqueue(struct.pack('<3I',0,0,1))
        self.assertEqual(json.loads((self.folder/'capture-format.json').read_text())['first_manifest_index'],1)
        self.assertTrue((self.folder/'1-commit.json').exists())
    def test_source_token_names_actual_task_identity_not_window_id(self):
        self.kernel.guest_pid=101;self.kernel.task_start_ns=789;self.kernel.main_path='/TEST/OwnGuest'
        self.enqueue(struct.pack('<3I',0,0,1))
        manifest=self.manifest(0)
        self.assertEqual(manifest['source_token'],'101:789');self.assertEqual(manifest['source_executable'],'/TEST/OwnGuest')
        self.assertEqual(manifest['source_epoch'],os.getpid())
    def test_restored_host_publishes_rolled_back_boundary_before_new_commit(self):
        self.enqueue(struct.pack('<4I',0,0,1,77));self.enqueue(struct.pack('<4I',0,0,1,88))
        self.assertTrue((self.folder/'1-commit.json').exists())
        self.manager.pending=self.manager.pending[:1]
        with patch('arm64_ca_render.os.getpid',return_value=999999):
            self.manager.capture_epoch(self.folder)
            header=json.loads((self.folder/'capture-format.json').read_text())
            self.assertEqual((header['source_epoch'],header['valid_count']),(999999,1))
            from arm64_ca_commit_feed import CommitFeed
            feed=CommitFeed(self.folder,self.folder/'receiver',1,64,48,expected_epoch=999999)
            self.assertIsNone(feed.descriptors(1)) # Stale future manifest remains on disk but is not accepted.
            self.enqueue(struct.pack('<4I',0,0,1,99))
            self.assertIsNotNone(feed.descriptors(1))
            self.assertEqual(feed.manifests[1]['source_epoch'],999999)
            self.assertEqual(json.loads((self.folder/'capture-format.json').read_text())['valid_count'],2)
    @unittest.skipUnless(hasattr(os,'fork'),'Checkpoint semantics require a real host fork')
    def test_real_checkpoint_fork_hides_parent_future_until_child_replaces_it(self):
        import select,signal,traceback
        from arm64_ca_commit_feed import CommitFeed
        self.kernel.guest_pid=os.getpid();self.kernel.task_start_ns=789
        self.enqueue(struct.pack('<4I',0,0,1,77))
        command_read,command_write=os.pipe();reply_read,reply_write=os.pipe()
        pid=os.fork()
        if pid==0:
            try:
                os.close(command_write);os.close(reply_read)
                if os.read(command_read,1)!=b'B':os._exit(2)
                self.manager.capture_epoch(self.folder)
                os.write(reply_write,b'B')
                if os.read(command_read,1)!=b'C':os._exit(3)
                self.enqueue(struct.pack('<4I',0,0,1,99));os.write(reply_write,b'C');os._exit(0)
            except BaseException:traceback.print_exc();os._exit(1)
        os.close(command_read);os.close(reply_write);reaped=False
        try:
            self.enqueue(struct.pack('<4I',0,0,1,88)) # Parent's future did not exist in child snapshot.
            os.write(command_write,b'B')
            self.assertTrue(select.select([reply_read],[],[],3)[0]);self.assertEqual(os.read(reply_read,1),b'B')
            feed=CommitFeed(self.folder,self.folder/'receiver',1,64,48,expected_epoch=pid)
            self.assertIsNone(feed.descriptors(1))
            self.assertEqual(json.loads((self.folder/'capture-format.json').read_text())['valid_count'],1)
            os.write(command_write,b'C')
            self.assertTrue(select.select([reply_read],[],[],3)[0]);self.assertEqual(os.read(reply_read,1),b'C')
            context,parts=feed.descriptors(1)
            self.assertEqual(parts[0][1],struct.pack('<4I',0,0,1,99))
            self.assertEqual(feed.manifests[1]['source_epoch'],pid)
            self.assertEqual(feed.manifests[1]['source_token'],f'{os.getpid()}:789')
            _,status=os.waitpid(pid,0);reaped=True;self.assertEqual(os.waitstatus_to_exitcode(status),0)
        finally:
            os.close(command_write);os.close(reply_read)
            if not reaped:
                os.kill(pid,signal.SIGKILL);os.waitpid(pid,0)
if __name__=='__main__':unittest.main()
