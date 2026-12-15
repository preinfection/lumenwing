"""Transport ordering, shared buffer aliases and refusal barriers over real sockets."""
import ctypes as c
import json,os,socket,struct,sys,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_metal_rpc import RemoteLibrary,RemoteExecutor,receive_exact,receive_packet,send_packet


class Function:
    def __init__(self,owner,name):self.owner=owner;self.name=name
    def __call__(self,*args):return self.owner.call(self.name,args)


class Native:
    def __init__(self):self.functions={};self.buffers={};self.serial=100;self.calls=[]
    def __getattr__(self,name):
        if name=='xm2v_command_buffer_times':raise AttributeError(name)
        return self.functions.setdefault(name,Function(self,name[5:]))
    def call(self,name,args):
        self.calls.append(name)
        if name=='last_error':return b'invalid cull mode'
        if name=='buffer_contents':return c.addressof(self.buffers[args[0]])
        if name=='buffer_length':return len(self.buffers[args[0]])
        if name=='texture_get_bytes':
            c.memset(args[1],115,args[2]*args[8]*args[9]);return True
        if name=='buffer_clone':
            self.serial+=1;self.buffers[self.serial]=self.buffers[args[0]];return self.serial
        if name=='buffer_new':
            self.serial+=1;self.buffers[self.serial]=c.create_string_buffer(args[1]);return self.serial
        if name.endswith('_new') or name=='device_open_direct':self.serial+=1;return self.serial
        if name=='buffer_release':self.buffers.pop(args[0]);return None
        if name=='render_encoder_set_cull_mode':return args[1]!=99
        if name=='command_buffer_commit':
            assert len(args)==1
            return True
        if name=='command_buffer_wait_until_completed':
            assert len(args)==2
            return True
        if name=='command_buffer_status':return 4
        if name in ('render_encoder_end','buffer_did_modify_range'):return True
        if name.endswith('_release'):return None
        raise ValueError(name)


class Checks(unittest.TestCase):
    def test_large_texture_payload_roundtrips_losslessly_with_zstd(self):
        from arm64_zstd import Zstandard
        try:
            codec = Zstandard('libzstd.so.1')
        except OSError:
            self.skipTest('Zstandard test library unavailable')
        pixels = bytearray(b'\x10\x20\x30\xff' * 300_000)
        left, right = socket.socketpair()
        with left, right:
            send_packet(left, {'frame': 1}, [pixels, b'raw'], codec)
            reply, blobs = receive_packet(right, codec)
            self.assertEqual(reply, {'frame': 1})
            self.assertEqual(blobs, [pixels, b'raw'])
            send_packet(left, {'frame': 2}, [pixels], codec)
            with self.assertRaisesRegex(ValueError, 'compressed packet layout'):
                receive_packet(right)

    def test_gpu_presentation_uses_the_targets_completed_rendering_queue(self):
        import hashlib
        from arm64_native_present import IDENTITY
        class Presenter:
            gpu_enabled=True
            calls=[]
            def present(self,metadata,pixels,*,gpu_texture,gpu_queue):
                self.calls.append((gpu_texture,gpu_queue))
                proof={name:metadata[name] for name in IDENTITY};size=len(pixels)
                proof.update(kind='windows-owned-native-gpu-frame',sha256=hashlib.sha256(pixels).hexdigest(),
                    nonzero=size,alpha_nonzero=size//4,rgb_nonzero_bytes=size*3//4,presenter_pid=123,input_enabled=False)
                return proof,pixels
        for mode in ('correct','wrong-queue','pending-target'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as temporary:
                presenter=Presenter();presenter.calls=[]
                backend,native,worker,errors,fn=self.session(temporary,presenter=presenter)
                try:
                    dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                    texture=fn('texture_new',c.c_void_p,c.c_void_p,c.c_void_p)(dev,c.create_string_buffer(80))
                    queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                    command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                    descriptor=bytearray(648);struct.pack_into('<I',descriptor,0,1);struct.pack_into('<Q',descriptor,8,texture)
                    encoder=fn('render_encoder_new',c.c_void_p,c.c_void_p,c.c_void_p)(command,c.create_string_buffer(bytes(descriptor)))
                    fn('render_encoder_end',c.c_bool,c.c_void_p)(encoder)
                    if mode!='correct':
                        other=fn('queue_new',c.c_void_p,c.c_void_p)(dev) if mode=='wrong-queue' else queue
                        command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(other)
                    self.assertTrue(fn('command_buffer_wait_until_completed',c.c_bool,c.c_void_p,c.c_uint64)(command,1000))
                    metadata=dict(source='guest',source_epoch_verified=True,sequence=1,presentation_sequence=1,width=4,height=3,
                        stride=16,source_epoch=123,source_token='123:protocol-fixture',window_id=1,source_commit=0,flip_y=True)
                    download=fn('texture_get_bytes',c.c_bool,c.c_void_p,c.c_void_p,*([c.c_uint64]*10))
                    def present():return backend.readback_native_window(metadata,download,texture,c.create_string_buffer(48),16,0,0,0,0,4,3,1,0,0)
                    if mode!='correct':
                        message='did not render this actual target' if mode=='wrong-queue' else 'target writing command has not completed'
                        with self.assertRaisesRegex(RuntimeError,message):present()
                        self.assertEqual(presenter.calls,[])
                    else:
                        present();self.assertEqual(len(presenter.calls),1)
                        # Native handles differ from the remote wire identities.
                        self.assertEqual(presenter.calls[0],(102,103))
                finally:backend.close();worker.join(3)
                self.assertFalse(worker.is_alive());self.assertEqual(len(errors),int(mode!='correct'))

    def test_native_frame_proofs_preserve_identity_and_sample_real_reply_bytes(self):
        # A protocol fixture, with no native window or Xcode/FPS claim.
        import hashlib
        from arm64_native_present import IDENTITY,NativeFrame
        class Presenter:
            calls=0
            def present(self,metadata,pixels):
                self.calls+=1;proof={name:metadata[name] for name in IDENTITY};size=len(pixels)
                proof.update(kind='windows-owned-native-gpu-frame',sha256=hashlib.sha256(pixels).hexdigest(),
                    nonzero=size,alpha_nonzero=size//4,rgb_nonzero_bytes=size*3//4,presenter_pid=123,input_enabled=False)
                return proof,pixels if self.calls==1 else None
        presenter=Presenter()
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary,presenter=presenter)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                texture=fn('texture_new',c.c_void_p,c.c_void_p,c.c_void_p)(dev,c.create_string_buffer(80))
                download=fn('texture_get_bytes',c.c_bool,c.c_void_p,c.c_void_p,*([c.c_uint64]*10))
                metadata=dict(source='guest',source_epoch_verified=True,sequence=1,presentation_sequence=1,width=4,height=3,
                    stride=16,source_epoch=123,source_token='123:protocol-fixture',window_id=1,source_commit=0,flip_y=True)
                output=c.create_string_buffer(48)
                frame=backend.readback_native_window(metadata,download,texture,output,16,0,0,0,0,4,3,1,0,0)
                self.assertIsInstance(frame,NativeFrame);self.assertTrue(frame.sampled_pixels_verified)
                self.assertEqual(frame.sha256,hashlib.sha256(bytes([115])*48).hexdigest())
                self.assertEqual(output.raw,bytes(len(output))) # pixels stayed at the presenter; no output-buffer copy
                metadata=dict(metadata,sequence=2,presentation_sequence=2,source_commit=1)
                frame=backend.readback_native_window(metadata,download,texture,output,16,0,0,0,0,4,3,1,0,0)
                self.assertFalse(frame.sampled_pixels_verified);self.assertEqual(presenter.calls,2)
                with self.assertRaisesRegex(ValueError,'verified guest'):
                    backend.readback_native_window(dict(metadata,source_epoch_verified=False),download,texture,output,16,0,0,0,0,4,3,1,0,0)
                self.assertEqual(presenter.calls,2)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertFalse(errors)

    def test_queued_submit_and_actual_wait_share_one_barrier_without_false_completion(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                backend.defer_submits=True;before=backend.roundtrips
                self.assertTrue(fn('command_buffer_commit',c.c_bool,c.c_void_p)(command))
                self.assertEqual(backend.roundtrips,before)
                self.assertNotIn('command_buffer_commit',native.calls)
                self.assertNotIn(command,backend.completed_commands)
                self.assertTrue(fn('command_buffer_wait_until_completed',c.c_bool,c.c_void_p,c.c_uint64)(command,1000))
                self.assertEqual(backend.roundtrips,before+1)
                ordered=[name for name in native.calls if name.startswith('command_buffer_')]
                self.assertEqual(ordered[-2:],['command_buffer_commit','command_buffer_wait_until_completed'])
                self.assertIn(command,backend.completed_commands)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertFalse(errors)

    def test_queued_submit_refusal_is_fatal_before_wait_or_readback(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                old=native.call;native.call=lambda name,args:False if name=='command_buffer_commit' else old(name,args)
                backend.defer_submits=True
                fn('command_buffer_commit',c.c_bool,c.c_void_p)(command)
                with self.assertRaisesRegex(RuntimeError,'command_buffer_commit'):
                    fn('command_buffer_wait_until_completed',c.c_bool,c.c_void_p,c.c_uint64)(command,1000)
                self.assertNotIn(command,backend.completed_commands)
                self.assertNotIn('command_buffer_wait_until_completed',native.calls)
                self.assertNotIn('texture_get_bytes',native.calls)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertEqual(len(errors),1)

    def session(self,temporary,presenter=None,**options):
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1',0));listener.listen(1)
            left=socket.create_connection(listener.getsockname());right,_=listener.accept()
        native=Native();executor=RemoteExecutor(native,'unused','unused',frame_presenter=presenter)
        errors=[];token=b'T'*32
        def server():
            try:
                self.assertEqual(receive_exact(right,32),token)
                while True:
                    try:request,blobs=receive_packet(right)
                    except EOFError:break
                    try:reply,outputs=executor.execute(request,blobs)
                    except Exception as error:
                        errors.append(str(error));send_packet(right,{'fatal':str(error)});break
                    send_packet(right,reply,outputs)
            finally:executor.close();right.close()
        worker=threading.Thread(target=server);worker.start()
        descriptor=Path(temporary)/'endpoint.json'
        descriptor.write_text(json.dumps(dict(version=1,host='127.0.0.1',port=12345,token=token.hex())))
        with patch('socket.create_connection',return_value=left):backend=RemoteLibrary(descriptor,**options)
        def fn(name,result,*args):
            call=getattr(backend,'xm2v_'+name);call.restype=result;call.argtypes=args;return call
        return backend,native,worker,errors,fn

    def test_live_guest_wait_observes_real_completion_despite_inherited_replay_flags(self):
        for completed in (True,False):
            with self.subTest(completed=completed),tempfile.TemporaryDirectory() as temporary,patch.dict(os.environ,
                    {'LUMENWING_METAL_REMOTE_DEFER_SUBMITS':'1','LUMENWING_METAL_REMOTE_DEFER_WAITS':'1'}):
                backend,native,worker,errors,fn=self.session(temporary,synchronous_waits=True)
                entered=threading.Event();release=threading.Event();finished=threading.Event();outcome=[]
                waiter=None
                try:
                    dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                    queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                    command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                    original=native.call
                    def call(name,args):
                        if name=='command_buffer_wait_until_completed':
                            entered.set()
                            if not release.wait(2):raise AssertionError('Test did not release the native wait')
                            original(name,args);return completed
                        return original(name,args)
                    native.call=call
                    self.assertTrue(fn('command_buffer_commit',c.c_bool,c.c_void_p)(command))
                    self.assertFalse(backend.defer_waits)
                    def wait():
                        try:outcome.append(fn('command_buffer_wait_until_completed',c.c_bool,c.c_void_p,c.c_uint64)(command,1000))
                        finally:finished.set()
                    waiter=threading.Thread(target=wait);waiter.start()
                    self.assertTrue(entered.wait(1),'Wait was queued instead of reaching the actual executor')
                    self.assertFalse(finished.wait(.02),'A live wait returned before native completion')
                    self.assertNotIn(command,backend.completed_commands)
                    release.set();self.assertTrue(finished.wait(1));waiter.join(1)
                    self.assertEqual(outcome,[completed])
                    self.assertEqual(command in backend.completed_commands,completed)
                    self.assertNotIn(command,backend.deferred_completed)
                finally:
                    release.set()
                    if waiter is not None:waiter.join(2)
                    backend.close();worker.join(3)
                self.assertFalse(worker.is_alive());self.assertFalse(errors)

    def test_clone_before_mapping_shares_cpu_bytes_and_transmits_only_changed_pages(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                parent=fn('buffer_new',c.c_void_p,c.c_void_p,c.c_uint64,c.c_uint64,c.c_void_p)(dev,8192,0,None)
                clone=fn('buffer_clone',c.c_void_p,c.c_void_p)(parent)
                contents=fn('buffer_contents',c.c_void_p,c.c_void_p)
                address=contents(clone);self.assertEqual(contents(parent),address)
                c.memmove(address+4097,b'AB',2)
                fn('buffer_did_modify_range',None,c.c_void_p,c.c_uint64,c.c_uint64)(parent,4097,2)
                fn('buffer_length',c.c_uint64,c.c_void_p)(clone)
                self.assertEqual(backend.uploaded,4096)
                for buffer in native.buffers.values():self.assertEqual(buffer.raw[4096:4100],b'\0AB\0')
                drop=fn('buffer_release',None,c.c_void_p)
                drop(parent);self.assertEqual(backend.mirror_bytes,8192)
                drop(clone);self.assertEqual(backend.mirror_bytes,0)
                fn('device_release',None,c.c_void_p)(dev)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertFalse(errors)

    def test_deferred_native_refusal_stops_at_query_before_any_frame_readback(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                descriptor=c.create_string_buffer(648)
                encoder=fn('render_encoder_new',c.c_void_p,c.c_void_p,c.c_void_p)(command,descriptor)
                self.assertTrue(fn('render_encoder_set_cull_mode',c.c_bool,c.c_void_p,c.c_uint64)(encoder,99))
                with self.assertRaisesRegex(RuntimeError,'batch refused'):
                    fn('command_buffer_status',c.c_uint32,c.c_void_p)(command)
                self.assertNotIn('texture_get_bytes',native.calls)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertEqual(len(errors),1)

    def test_invalid_packet_bound_is_rejected_before_sending(self):
        class Peer:
            def sendall(self,data):raise AssertionError('invalid metadata was sent')
        with self.assertRaisesRegex(ValueError,'bound'):
            send_packet(Peer(),{'too_large':'x'*(4*1024*1024+1)})

    def test_scatter_send_bounds_vectors_and_preserves_partial_write_bytes(self):
        class Peer:
            def __init__(self):self.bytes=bytearray();self.position=0;self.calls=0
            def sendmsg(self,views):
                self.assert_bound=len(views)<=256
                if not self.assert_bound:raise AssertionError('too many native packet vectors')
                data=b''.join(views);length=min(len(data),(1,7,65537)[self.calls%3]);self.calls+=1
                self.bytes.extend(data[:length]);return length
            def recv_into(self,view):
                length=min(len(view),len(self.bytes)-self.position)
                view[:length]=self.bytes[self.position:self.position+length];self.position+=length;return length
        peer=Peer();blobs=[bytes([i%256])*(i%27) for i in range(1500)]
        send_packet(peer,{'ordered':'pages'},blobs)
        message,actual=receive_packet(peer)
        self.assertEqual(message,{'ordered':'pages'});self.assertEqual(list(map(bytes,actual)),blobs)
        self.assertGreater(peer.calls,6);self.assertEqual(peer.position,len(peer.bytes))

    def test_pending_encoder_batches_without_claiming_native_success_on_refusal(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                backend.defer_encoders=True
                descriptor=c.create_string_buffer(648);before=backend.roundtrips
                encoder=fn('render_encoder_new',c.c_void_p,c.c_void_p,c.c_void_p)(command,descriptor)
                self.assertEqual(backend.roundtrips,before)
                self.assertNotIn('render_encoder_new',native.calls)
                fn('render_encoder_end',c.c_bool,c.c_void_p)(encoder)
                backend.flush()
                self.assertEqual(backend.roundtrips,before+1)
                self.assertEqual(native.calls[-3:-1],['render_encoder_new','render_encoder_end'])
                old=native.call
                native.call=lambda name,args:0 if name=='render_encoder_new' else old(name,args)
                encoder=fn('render_encoder_new',c.c_void_p,c.c_void_p,c.c_void_p)(command,descriptor)
                fn('render_encoder_end',c.c_bool,c.c_void_p)(encoder)
                with self.assertRaisesRegex(RuntimeError,'render_encoder_new'):
                    backend.flush()
                self.assertNotIn('texture_get_bytes',native.calls)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertEqual(len(errors),1)

    def test_only_observed_gpu_completion_can_elide_repeated_waits(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                wait=fn('command_buffer_wait_until_completed',c.c_bool,c.c_void_p,c.c_uint64)
                self.assertNotIn(command,backend.completed_commands)
                self.assertTrue(wait(command,1000));roundtrips=backend.roundtrips
                self.assertTrue(wait(command,1000))
                self.assertEqual(fn('command_buffer_status',c.c_uint32,c.c_void_p)(command),4)
                self.assertEqual(backend.roundtrips,roundtrips)
                self.assertEqual(native.calls.count('command_buffer_wait_until_completed'),1)
                fn('command_buffer_release',None,c.c_void_p)(command)
                self.assertNotIn(command,backend.completed_commands)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertFalse(errors)

    def test_pending_resource_chain_executes_in_order_before_completion(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                backend.defer_resources=True;before=backend.roundtrips
                command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                encoder=fn('render_encoder_new',c.c_void_p,c.c_void_p,c.c_void_p)(command,c.create_string_buffer(648))
                texture=fn('texture_new',c.c_void_p,c.c_void_p,c.c_void_p)(dev,c.create_string_buffer(80))
                pipeline=fn('render_pipeline_new',c.c_void_p,c.c_void_p,c.c_void_p)(dev,c.create_string_buffer(720))
                self.assertEqual(backend.roundtrips,before)
                fn('render_encoder_end',c.c_bool,c.c_void_p)(encoder)
                self.assertTrue(fn('command_buffer_wait_until_completed',c.c_bool,c.c_void_p,c.c_uint64)(command,1000))
                ordered=[name for name in native.calls if name!='last_error']
                self.assertEqual(ordered[-6:],['command_buffer_new','render_encoder_new','texture_new',
                                               'render_pipeline_new','render_encoder_end','command_buffer_wait_until_completed'])
                for kind,handle in [('texture',texture),('render_pipeline',pipeline),('command_buffer',command),('queue',queue),('device',dev)]:
                    fn(kind+'_release',None,c.c_void_p)(handle)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertFalse(errors)

    @unittest.skipUnless(os.environ.get('LUMENWING_METAL_REMOTE_COMMANDS'),'compiled native queue required')
    def test_native_queue_preserves_order_with_python_calls_and_failure_barrier(self):
        with tempfile.TemporaryDirectory() as temporary:
            backend,native,worker,errors,fn=self.session(temporary)
            try:
                dev=fn('device_open_direct',c.c_void_p,c.c_char_p,c.c_void_p,c.c_char_p,c.c_char_p)(b'loader',None,None,b'cache')
                queue=fn('queue_new',c.c_void_p,c.c_void_p)(dev)
                command=fn('command_buffer_new',c.c_void_p,c.c_void_p)(queue)
                descriptor=c.create_string_buffer(648)
                encoder=fn('render_encoder_new',c.c_void_p,c.c_void_p,c.c_void_p)(command,descriptor)
                queued=backend.command_queue.function('xm2v_render_encoder_set_cull_mode')
                queued.argtypes=[c.c_void_p,c.c_uint64];queued.restype=c.c_bool
                self.assertTrue(queued(encoder,99))
                fn('render_encoder_end',c.c_bool,c.c_void_p)(encoder)
                with self.assertRaisesRegex(RuntimeError,'batch refused'):
                    fn('command_buffer_status',c.c_uint32,c.c_void_p)(command)
                # The deferred bad setter must precede end and any query/readback.
                self.assertNotIn('command_buffer_status',native.calls)
                self.assertNotIn('texture_get_bytes',native.calls)
                self.assertEqual(backend.command_queue.calls,1)
            finally:backend.close();worker.join(3)
            self.assertFalse(worker.is_alive());self.assertEqual(len(errors),1)


if __name__=='__main__':unittest.main(verbosity=2)
