"""Native C++ window beside the Windows GPU; only proofs cross back to WSL."""
import collections,ctypes as c,hashlib,json,os,threading,time
from pathlib import Path
from native_viewer import load,Receipt,Input,PixelProof,WindowTile
from arm64_native_present import IDENTITY,validate_metadata
from arm64_surface_stream import local_stream_host
from arm64_input_stream import InputClient

class NativePresenter:
    def __init__(self,library,presentation_log,*,timing_base=None,input_descriptor=None,input_log=None,snapshot_dir=None,allow_test=False,gpu_library=None,dark=False,window_icon=None):
        self.native=load(library);self.log_path=Path(presentation_log);self.timing_base=Path(timing_base) if timing_base else None
        self.input_descriptor=Path(input_descriptor) if input_descriptor else None;self.input_log=Path(input_log) if input_log else None
        self.snapshot_dir=Path(snapshot_dir) if snapshot_dir else None;self.allow_test=allow_test
        if self.native.abi<3:raise ValueError('Direct native presentation requires C++ viewer ABI 3')
        if window_icon and (self.native.abi<8 or not self.native.set_icon_file(str(Path(window_icon).resolve()))):
            raise ValueError('Could not load the installed Xcode icon in the native viewer')
        self.frames=collections.OrderedDict();self.gate=threading.Lock();self.stop=threading.Event()
        self.thread=None;self.started=False;self.clock_started=False;self.failure=None;self.identity=None;self.input_client=None;self.input_worker=None
        self.last_raw=0;self.last_receipt=0;self.sample_count=0;self.receipts=0;self.last_snapshot=None
        self.last_digest=None;self.content_sequence=0
        self.dark=dark;self.tiled=None
        self.pixel_storage=None;self.profile=False;self.phase_timings={}
        self.gpu_enabled=gpu_library is not None;self.gpu_library=gpu_library
        if self.gpu_enabled:
            if self.native.abi<5:raise ValueError('GPU presentation requires native window ABI5')
            c.WinDLL('user32').SetProcessDPIAware()
            self.present_gpu=gpu_library.xm2v_texture_present_win32
            self.present_gpu.argtypes=[c.c_void_p,c.c_void_p,c.c_ssize_t];self.present_gpu.restype=c.c_bool
            self.close_gpu=gpu_library.xm2v_present_win32_close;self.close_gpu.argtypes=[];self.close_gpu.restype=None
            self.gpu_error=gpu_library.xm2v_last_error;self.gpu_error.argtypes=[];self.gpu_error.restype=c.c_char_p
        self.log_path.parent.mkdir(parents=True,exist_ok=True);self.log=self.log_path.open('x')

    def check(self):
        if self.failure is not None:raise RuntimeError('Native presentation failed: '+str(self.failure))
        if self.started and self.native.running()<=0:raise RuntimeError('Native presentation window closed or failed')

    def present(self,metadata,raw_pixels,*,gpu_texture=None,gpu_queue=None):
        phase_started=time.perf_counter_ns() if self.profile else 0
        size=validate_metadata(metadata,allow_test=self.allow_test);self.check()
        if len(raw_pixels)!=size:raise ValueError('Native GPU readback extent differs from its metadata')
        identity=(metadata['source_epoch'],metadata['source_token'],metadata['window_id'])
        if self.identity is not None and identity!=self.identity:raise ValueError('Native presentation source changed')
        sequence=metadata['presentation_sequence']
        if sequence<=self.last_raw:raise ValueError('Native presentation sequence did not advance')
        self.identity=identity;self.last_raw=sequence
        tiled='window_tiles' in metadata
        if self.tiled is not None and self.tiled!=tiled:raise ValueError('Native window presentation mode changed')
        if tiled and (self.native.abi<9 or self.gpu_enabled):
            raise ValueError('Separate native windows require a CPU-copy viewer with ABI 9')
        self.tiled=tiled
        row=metadata['stride']
        if self.native.abi>=4:
            if self.pixel_storage is None or len(self.pixel_storage)!=size:self.pixel_storage=(c.c_ubyte*size)()
            source=c.c_char_p(raw_pixels);pixel_proof=PixelProof();anchor=self.pixel_storage
            if not self.native.prepare_pixels(source,size,anchor,size,metadata['width'],metadata['height'],row,c.byref(pixel_proof)):
                raise RuntimeError('Native GPU-pixel preparation failed')
            pixels=memoryview(anchor).cast('B');digest=bytes(pixel_proof.hash).hex()
            alpha=pixel_proof.alpha_nonzero;nonzero=pixel_proof.nonzero
        else:
            pixels=b''.join(raw_pixels[offset:offset+row] for offset in range(size-row,-1,-row))
            digest=hashlib.sha256(pixels).hexdigest();anchor=c.create_string_buffer(pixels)
            alpha=metadata['width']*metadata['height']-pixels[3::4].count(0);nonzero=size-pixels.count(0)
        if digest!=self.last_digest:
            if metadata['sequence']!=self.content_sequence+1:raise ValueError('Native changed-frame sequence did not advance exactly once')
            self.content_sequence=metadata['sequence'];self.last_digest=digest
        # If an identical newer readback replaces a pending image before paint,
        # its receipt still names the same changed content, while input keeps
        # the newer actual source transaction and raw presentation sequence.
        display_metadata=dict(metadata,sequence=self.content_sequence)
        if self.profile:self.measure_phase('diagnostic_pixels_prepare',phase_started)
        if not self.started:
            options=int(self.allow_test)|(2 if self.gpu_enabled else 0)|(8 if tiled else 0)|(16 if self.dark and self.native.abi>=8 else 0)
            if not self.native.start(bool(self.input_descriptor),options):raise RuntimeError('Native C++ window creation failed')
            self.started=True;self.thread=threading.Thread(target=self.pump,daemon=True);self.thread.start()
        with self.gate:
            self.frames[sequence]=(display_metadata,digest)
            while len(self.frames)>1024:self.frames.popitem(last=False)
        if self.gpu_enabled:
            if not gpu_texture or not gpu_queue:raise ValueError('GPU presentation requires the actual texture and completed rendering queue')
            phase_started=time.perf_counter_ns() if self.profile else 0
            if not self.present_gpu(gpu_texture,gpu_queue,self.native.gpu_window()):raise RuntimeError('Native Vulkan presentation failed: '+str(self.gpu_error()))
            if self.profile:self.measure_phase('gpu_swapchain_present_host_wall',phase_started)
            digest_anchor=c.create_string_buffer(bytes.fromhex(digest))
            if not self.native.gpu_complete(sequence,metadata['width'],metadata['height'],digest_anchor):raise RuntimeError('Native GPU composition receipt refused')
        elif tiled:
            tiles=(WindowTile*len(metadata['window_tiles']))(*(WindowTile(**tile) for tile in metadata['window_tiles']))
            if not self.native.present_tiles(anchor,metadata['width'],metadata['height'],row,sequence,tiles,len(tiles)):
                raise RuntimeError('Native C++ viewer refused the window atlas')
        elif not self.native.present(anchor,metadata['width'],metadata['height'],row,sequence):raise RuntimeError('Native C++ window refused the GPU frame')
        proof={name:metadata[name] for name in IDENTITY}
        proof.update(kind='windows-owned-native-gpu-frame',sha256=digest,nonzero=nonzero,alpha_nonzero=alpha,
            rgb_nonzero_bytes=nonzero-alpha,presenter_pid=os.getpid(),physical_scanout_verified=False,input_enabled=bool(self.input_descriptor))
        if self.gpu_enabled:proof.update(presentation_backend='vulkan-swapchain',diagnostic_readback_retained=True)
        self.sample_count+=1
        if self.snapshot_dir:
            self.last_snapshot=(dict(metadata,sha256=digest,sample=self.sample_count),bytes(pixels))
            if self.sample_count==1:
                self.snapshot('first',self.last_snapshot)
                # On request, the frame on screen now: create <snapshot dir>/request and 'latest.bgra'/'latest.json' appear (then request
                # is removed). Lets a driver see the window without a screen capture or touching the person's mouse and keyboard.
                def serve():
                    request=self.snapshot_dir/'request'
                    while True:
                        if request.exists():
                            self.snapshot('latest',self.last_snapshot)
                            try:request.unlink()
                            except OSError:pass
                        time.sleep(.2)
                threading.Thread(target=serve,daemon=True,name='snapshot-requests').start()
        self.check()
        return proof,bytes(pixels) if self.sample_count==1 or self.sample_count%60==0 else None

    def measure_phase(self,name,started):
        elapsed=time.perf_counter_ns()-started;entry=self.phase_timings.setdefault(name,[0,0,0])
        entry[0]+=1;entry[1]+=elapsed;entry[2]=max(entry[2],elapsed)

    def snapshot(self,name,snapshot):
        self.snapshot_dir.mkdir(parents=True,exist_ok=True);metadata,pixels=snapshot
        (self.snapshot_dir/(name+'.bgra')).write_bytes(pixels)
        (self.snapshot_dir/(name+'.json')).write_text(json.dumps(metadata,indent=2))

    def clock(self):
        if self.clock_started or not self.timing_base:return
        epoch=self.identity[0];base=self.timing_base;path=base.with_name(f'{base.stem}-{epoch}{base.suffix}')
        try:config=json.loads(path.read_text())
        except FileNotFoundError:return
        if config.get('version')!=1 or config.get('kind')!='macrun-native-display-clock' or config.get('source_epoch')!=epoch:
            raise ValueError('Native display clock belongs to another source')
        host=local_stream_host(config['host']);secret=bytes.fromhex(config['token']);port=config['port']
        if len(secret)!=32 or type(port) is not int or not 1<=port<=65535:raise ValueError('Invalid native clock endpoint')
        anchor=c.create_string_buffer(secret)
        if not self.native.enable_timing_udp(host.encode(),port,anchor):raise RuntimeError('Native display clock could not start')
        self.clock_started=True

    def pump(self):
        try:
            while not self.stop.is_set():
                self.check();self.clock()
                receipt=Receipt()
                while self.native.receipt(c.byref(receipt)):
                    with self.gate:metadata,digest=self.frames[receipt.sequence]
                    if bytes(receipt.hash).hex()!=digest:raise ValueError('C++ displayed GPU-buffer hash differs from its actual readback')
                    row=dict(kind='windows-native-vulkan-swapchain-dwm-flush' if self.gpu_enabled else 'windows-native-direct-cpp-gdi-dwm-flush',pid=os.getpid(),sequence=metadata['sequence'],
                        presentation_sequence=receipt.sequence,sha256=digest,source_epoch=metadata['source_epoch'],
                        source_commit=metadata['source_commit'],source_epoch_verified=metadata.get('source_epoch_verified',False),
                        drawn_qpc_ns=receipt.drawn,composition_barrier_return_qpc_ns=receipt.completed,physical_scanout_verified=False,
                        source=metadata['source'],source_alive=metadata.get('source_alive'),presentation_pixels_crossed_wsl=False)
                    if self.tiled:
                        row['tile_windows'] = [tile['window'] for tile in metadata['window_tiles']]
                    if self.gpu_enabled:
                        row.update(receipt_hash_origin='same-source-texture diagnostic readback',
                            independent_presented_image_hash=False,presentation_image_uploaded_from_cpu=False)
                    self.log.write(json.dumps(row)+'\n');self.log.flush();self.last_receipt=receipt.sequence;self.receipts+=1
                event=Input();window=c.c_uint32()
                def read_input():
                    if self.tiled:
                        return self.native.input_window(c.byref(event),c.byref(window))
                    return self.native.input(c.byref(event))
                while read_input():
                    if not self.input_descriptor:raise RuntimeError('Native input was not enabled')
                    with self.gate:metadata,_=self.frames[event.sequence]
                    if self.input_client is None and self.input_worker is None:
                        if os.name=='nt' and os.environ.get('LUMENWING_INPUT_PIPE')=='1':
                            from wsl_input import ViewerInput
                            self.input_worker=ViewerInput(self.input_descriptor,metadata['source_epoch'],self.input_log)
                        else:
                            config=json.loads(self.input_descriptor.read_text())
                            if config.get('source_epoch')!=metadata['source_epoch']:raise ValueError('Input endpoint belongs to another source')
                            self.input_client=InputClient.from_config(config)
                    if self.tiled and not any(tile['window']==window.value for tile in metadata['window_tiles']):
                        continue  # An event queued while this native window was closing.
                    record=dict(window=window.value if self.tiled else metadata['window_id'],source_token=metadata['source_token'],source_epoch=metadata['source_epoch'],at=time.time())
                    if event.type==5:record.update(event='scroll-wheel',x=event.x,y=event.y,lines=event.lines)
                    elif event.type in (6,7):record.update(event='key-down' if event.type==6 else 'key-up',vk=event.vk,scan=event.scan,chars=event.text,flags=event.flags)
                    elif event.type==8:record.update(event='close-window',x=event.x,y=event.y)  # A native popup's close box (native_viewer.cpp WM_CLOSE).
                    else:
                        record.update(event={1:'left-down',2:'left-up',3:'mouse-moved',4:'left-dragged'}[event.type],x=event.x,y=event.y)
                        if event.type==1:record['clicks']=event.clicks
                    if self.input_worker is not None:
                        self.input_worker.submit(record,event.sequence)
                        continue
                    self.input_client.send(record)
                    if self.input_log:
                        with self.input_log.open('a') as stream:stream.write(json.dumps(dict(record,presentation_sequence=event.sequence,sent_ns=time.time_ns()))+'\n')
                time.sleep(.004)
        except Exception as error:self.failure=error

    def close(self):
        if self.started:
            deadline=time.monotonic()+.5
            # The C++ queue is bounded to its newest pending image. Let its
            # final drawing barrier return before recording the final snapshot.
            while self.last_receipt!=self.last_raw and self.failure is None and time.monotonic()<deadline:time.sleep(.004)
        self.stop.set()
        if self.thread:self.thread.join(2)
        if self.input_worker:self.input_worker.close()
        if self.input_client:self.input_client.close()
        if self.gpu_enabled:self.close_gpu()
        self.native.close()
        if self.snapshot_dir and self.last_snapshot:self.snapshot('last',self.last_snapshot)
        self.log.close()
