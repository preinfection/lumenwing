"""Authenticated frame transport for the C++ native Windows window and input loop."""
import argparse,collections,ctypes as c,hashlib,json,os,re,socket,sys,threading,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_surface_stream import stream_connection,receive_frame,local_stream_host
from arm64_input_stream import InputClient
from arm64_simulator_input import SimulatorInputClient, frame_binding

SHA256 = re.compile('[0-9a-f]{64}')

class Receipt(c.Structure):
    _fields_=[('sequence',c.c_uint64),('drawn',c.c_uint64),('completed',c.c_uint64),('hash',c.c_ubyte*32)]
class Snapshot(c.Structure):
    _fields_=[('receipt',Receipt),('captured',c.c_uint64),('bytes',c.c_uint64),
              ('width',c.c_int),('height',c.c_int)]
class Input(c.Structure):
    _fields_=[('sequence',c.c_uint64),('type',c.c_uint32),('vk',c.c_uint32),('scan',c.c_uint32),('flags',c.c_uint32),
              ('x',c.c_double),('y',c.c_double),('lines',c.c_int32),('clicks',c.c_int32),('text',c.c_wchar*8)]
class Timing(c.Structure):
    _fields_=[('sequence',c.c_uint64),('qpc_ns',c.c_uint64),('unix_ns',c.c_uint64),('period_ns',c.c_uint64)]
class PixelProof(c.Structure):
    _fields_=[('hash',c.c_ubyte*32),('nonzero',c.c_uint64),('alpha_nonzero',c.c_uint64)]

class WindowTile(c.Structure):
    _fields_=[('window',c.c_uint32),('x',c.c_int),('y',c.c_int),('width',c.c_int),('height',c.c_int),
              ('screen_x',c.c_int),('screen_y',c.c_int),('level',c.c_int)]


def load(path):
    native=c.CDLL(str(Path(path).resolve()))
    native.macrun_viewer_abi.restype=c.c_int;native.macrun_viewer_abi.argtypes=[]
    abi=native.macrun_viewer_abi()
    if abi not in (1,2,3,4,5,6,7,8,9):raise ValueError('Native Windows viewer ABI is unsupported')
    native.abi=abi
    def fn(name,result,*args):
        value=getattr(native,'macrun_viewer_'+name);value.restype=result;value.argtypes=args;return value
    native.start=fn('start',c.c_int,c.c_int,c.c_int)
    native.present=fn('present',c.c_int,c.c_void_p,c.c_int,c.c_int,c.c_int,c.c_uint64)
    native.receipt=fn('receipt',c.c_int,c.POINTER(Receipt));native.input=fn('input',c.c_int,c.POINTER(Input))
    native.running=fn('running',c.c_int);native.close=fn('close',None)
    if abi>=2:
        native.enable_timing=fn('enable_timing',c.c_int);native.timing=fn('timing',c.c_int,c.POINTER(Timing))
    if abi>=3:native.enable_timing_udp=fn('enable_timing_udp',c.c_int,c.c_char_p,c.c_uint16,c.c_void_p)
    if abi>=4:native.prepare_pixels=fn('prepare_pixels',c.c_int,c.c_void_p,c.c_uint64,c.c_void_p,c.c_uint64,c.c_int,c.c_int,c.c_int,c.POINTER(PixelProof))
    if abi>=5:
        native.gpu_window=fn('gpu_window',c.c_void_p)
        native.gpu_complete=fn('gpu_complete',c.c_int,c.c_uint64,c.c_int,c.c_int,c.c_void_p)
    if abi>=6:native.input_timed=fn('input_timed',c.c_int,c.POINTER(Input),c.POINTER(c.c_uint64))
    if abi>=7:native.snapshot=fn('snapshot',c.c_int,c.POINTER(Snapshot),c.c_void_p,c.c_uint64,c.c_uint64)
    if abi>=8:
        native.set_icon_file=fn('set_icon_file',c.c_int,c.c_wchar_p)
        native.present_tiles=fn('present_tiles',c.c_int,c.c_void_p,c.c_int,c.c_int,c.c_int,c.c_uint64,c.POINTER(WindowTile),c.c_uint32)
        native.input_window=fn('input_window',c.c_int,c.POINTER(Input),c.POINTER(c.c_uint32))
    return native


def simulator_record(event, qpc, metadata):
    record = dict(binding=frame_binding(metadata), frame_sequence=event.sequence,
                  collected_qpc_ns=qpc, width=metadata['width'], height=metadata['height'],
                  display_rotation=metadata['display_rotation'])
    if event.type in (6, 7):
        record.update(event='key-down' if event.type == 6 else 'key-up', scan=event.scan, vk=event.vk)
    else:
        record.update(event={1: 'left-down', 2: 'left-up', 4: 'left-dragged', 5: 'scroll-wheel'}[event.type],
                      x=event.x, y=event.y)
        if event.type == 5:
            record['lines'] = event.lines
    return record


def expected_frame_digest(frame):
    metadata = frame.metadata
    source_digest = metadata.get('source_frame_sha256')
    if (source_digest is not None and metadata.get('present_order_verified') is True
            and metadata.get('source_commit') is not None):
        if not isinstance(source_digest, str) or not SHA256.fullmatch(source_digest):
            raise ValueError('Ordered source frame SHA-256 is invalid')
        # The native receipt independently hashes the actual buffer after drawing.
        return source_digest
    return hashlib.sha256(frame.pixels).hexdigest()


def save_snapshot(directory, info, pixels, metadata, digest):
    from PIL import Image

    frame_binding(metadata)
    if metadata.get('source_commit') is None:
        raise ValueError('Screenshot requires an identified source presentation')
    if (info.receipt.sequence != metadata['sequence'] or (info.width,info.height) !=
            (metadata['width'],metadata['height']) or len(pixels) != info.width*info.height*4 or
            bytes(info.receipt.hash).hex() != digest or hashlib.sha256(pixels).hexdigest() != digest
            or not 0 < info.receipt.drawn <= info.receipt.completed <= info.captured):
        raise ValueError('Screenshot does not match the verified composed frame')
    saved = time.time_ns()
    filename = directory/f'simulator-{info.receipt.sequence:012d}-{saved}.png'
    image = Image.frombytes('RGB',(info.width,info.height),pixels,'raw','BGRX')
    with filename.open('xb') as png:
        image.save(png,format='PNG',compress_level=3)
    proof = dict(sequence=info.receipt.sequence,source_epoch=metadata['source_epoch'],
                 device_udid=metadata['device_udid'],window=metadata['window_id'],
                 source_commit=metadata['source_commit'],display_rotation=metadata['display_rotation'],
                 present_order_verified=True,sha256_bgra=digest,
                 drawn_qpc_ns=info.receipt.drawn,composition_barrier_return_qpc_ns=info.receipt.completed,
                 captured_qpc_ns=info.captured,saved_unix_ns=saved,
                 sha256_png=hashlib.sha256(filename.read_bytes()).hexdigest())
    if 'causal_input_sequence' in metadata:proof['causal_input_sequence']=metadata['causal_input_sequence']
    with filename.with_suffix('.json').open('x',encoding='utf-8') as sidecar:
        json.dump(proof,sidecar,indent=2)
    return filename


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library',required=True,type=Path);parser.add_argument('--stream-descriptor',required=True,type=Path)
    parser.add_argument('--frame-zstd-library',type=Path,help='decode compressed frame streams with this Zstandard library')
    parser.add_argument('--presentation-log',required=True,type=Path)
    parser.add_argument('--input-directory',type=Path);parser.add_argument('--send-input',action='store_true')
    parser.add_argument('--input-stream-descriptor',type=Path)
    parser.add_argument('--simulator-input-descriptor',type=Path,help='authenticated iOS Simulator input relay')
    parser.add_argument('--input-log',type=Path)
    parser.add_argument('--snapshot-directory',type=Path,help='save a verified display PNG on F11')
    parser.add_argument('--timing-file',type=Path,help='publish actual native DXGI vblank observations for the guest display link')
    parser.add_argument('--timing-descriptor-base',type=Path,help='send native DXGI observations directly to the actual source guest')
    args=parser.parse_args()
    if os.name!='nt':parser.error('Native Windows viewer requires Windows')
    simulator_input=args.simulator_input_descriptor is not None
    transports=(args.input_directory,args.input_stream_descriptor,args.simulator_input_descriptor)
    if args.send_input and not any(transports):parser.error('Input requires the exact source directory or authenticated relay')
    if sum(value is not None for value in transports)>1:parser.error('Choose one input transport')
    zstd=None
    if args.frame_zstd_library:
        from arm64_zstd import Zstandard
        zstd=Zstandard(args.frame_zstd_library)
    native=load(args.library);frames=collections.OrderedDict();gate=threading.Lock();finished=threading.Event()
    if simulator_input and native.abi<6:parser.error('Simulator input requires native viewer ABI 6')
    if args.snapshot_directory:
        if native.abi<7:parser.error('Screenshots require native viewer ABI 7')
        args.snapshot_directory.mkdir(parents=True,exist_ok=True)
    if args.timing_file and native.abi<2:parser.error('Display timing requires native viewer ABI 2')
    if args.timing_descriptor_base and native.abi<3:parser.error('Native clock transport requires viewer ABI 3')
    if args.timing_file and args.timing_descriptor_base:parser.error('Choose one display timing transport')
    errors=[];started=False;peer=None;epoch=None;token=None;input_sequence=0;end_seen=None;input_client=None
    stopping=threading.Event();input_stopping=threading.Event();simulator_client=None
    simulator_binding=None
    timing_started=False;timing_sequence=0
    def receive():
        nonlocal peer,started,epoch,token,simulator_binding
        last_sequence=0
        try:
            while not stopping.is_set():
                try:host,port,secret=stream_connection(args.stream_descriptor);break
                except FileNotFoundError:time.sleep(.05)
            else:return
            peer=socket.create_connection((host,port),timeout=30);peer.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            peer.sendall(secret);peer.settimeout(None)
            while not stopping.is_set():
                frame=receive_frame(peer,mutable_pixels=True,zstd=zstd);meta=frame.metadata
                received_qpc_ns=time.perf_counter_ns()
                if meta.get('source')!='guest' or meta.get('source_epoch_verified') is not True:
                    raise ValueError('Native viewer requires verified genuine guest frames')
                current=meta.get('source_epoch');source_token=meta.get('source_token')
                if type(current) is not int or current<=0 or not isinstance(source_token,str) or source_token.split(':')[0]!=str(current):
                    raise ValueError('Native viewer source identity is invalid')
                if epoch is None:epoch=current;token=source_token
                if current!=epoch or source_token!=token:raise ValueError('Native viewer source identity changed')
                if simulator_input or args.snapshot_directory:
                    binding=frame_binding(meta)
                    if simulator_binding is None:simulator_binding=binding
                    if binding!=simulator_binding:raise ValueError('Simulator display identity changed')
                    if meta['sequence']<=last_sequence:raise ValueError('Simulator display sequence did not advance')
                    last_sequence=meta['sequence']
                if meta['stride']!=meta['width']*4:raise ValueError('Native viewer requires packed BGRA')
                digest=expected_frame_digest(frame)
                if not started:
                    flags=4 if args.snapshot_directory else 0
                    if not native.start(2 if simulator_input else int(args.send_input),flags):raise RuntimeError('Native window creation failed')
                    started=True
                anchor=(c.c_ubyte*len(frame.pixels)).from_buffer(frame.pixels)
                with gate:
                    if meta['sequence'] in frames:raise ValueError('Native viewer received a duplicate frame sequence')
                    frames[meta['sequence']]=(dict(meta,receive_qpc_ns=received_qpc_ns,submit_qpc_ns=time.perf_counter_ns()),digest)
                    while len(frames)>1024:frames.popitem(last=False)
                if not native.present(anchor,meta['width'],meta['height'],meta['stride'],meta['sequence']):
                    raise RuntimeError('Native window refused the frame')
        except EOFError:pass
        except Exception as error:
            if not stopping.is_set():errors.append(error)
        finally:finished.set()

    def forward_simulator_input():
        nonlocal simulator_client
        event=Input();qpc=c.c_uint64();contact_meta=None
        try:
            while True:
                if not started or not native.input_timed(c.byref(event),c.byref(qpc)):
                    if input_stopping.wait(.004):break
                    continue
                with gate:
                    item=frames.get(event.sequence)
                if item is not None:
                    meta=item[0]
                elif event.type==2 and contact_meta and contact_meta['sequence']==event.sequence:
                    meta=contact_meta  # Focus lost after a long stationary press.
                else:
                    raise RuntimeError('Displayed frame for Simulator input is no longer available')
                if event.type in (1,4):contact_meta=meta
                elif event.type==2:contact_meta=None
                record=simulator_record(event,qpc.value,meta)
                if simulator_client is None:
                    simulator_client=SimulatorInputClient(args.simulator_input_descriptor,record['binding'],input_stopping)
                simulator_client.send(record)
                if args.input_log:
                    with args.input_log.open('a',encoding='utf-8') as log:
                        log.write(json.dumps(dict(kind='relay-accepted',input_sequence=simulator_client.serial,
                            frame_sequence=event.sequence,source_epoch=meta['source_epoch'],event=record['event'],
                            collected_qpc_ns=qpc.value,viewer_ack_qpc_ns=time.perf_counter_ns(),
                            viewer_ack_unix_ns=time.time_ns()))+'\n')
        except InterruptedError as error:
            if not input_stopping.is_set():errors.append(error)
        except Exception as error:errors.append(error)
        finally:
            if simulator_client is not None:simulator_client.close()

    def save_pending_snapshot():
        if not started or not args.snapshot_directory:return
        info=Snapshot()
        if not native.snapshot(c.byref(info),None,0,0):return
        pixels=(c.c_ubyte*info.bytes)()
        if not native.snapshot(c.byref(info),pixels,info.bytes,info.receipt.sequence):
            raise RuntimeError('Native viewer did not return the captured frame')
        with gate:metadata,digest=frames[info.receipt.sequence]
        print(save_snapshot(args.snapshot_directory,info,bytes(pixels),metadata,digest),flush=True)

    worker=threading.Thread(target=receive,daemon=True);worker.start()
    input_worker=None
    if simulator_input:
        input_worker=threading.Thread(target=forward_simulator_input,daemon=True);input_worker.start()
    args.presentation_log.parent.mkdir(parents=True,exist_ok=True)
    try:
        with args.presentation_log.open('x') as log:
            while not finished.is_set() or started and native.running()>0:
                if errors:raise errors[0]
                if started and native.running()<0:raise RuntimeError('Native window reported a drawing or input queue failure')
                if started and native.running()==0:break
                if started and (args.timing_file or args.timing_descriptor_base):
                    if not timing_started:
                        if args.timing_descriptor_base:
                            base=args.timing_descriptor_base;descriptor=base.with_name(f'{base.stem}-{epoch}{base.suffix}')
                            try:config=json.loads(descriptor.read_text())
                            except FileNotFoundError:config=None
                            if config is not None:
                                if config.get('version')!=1 or config.get('kind')!='macrun-native-display-clock' or config.get('source_epoch')!=epoch:
                                    raise ValueError('Display clock endpoint belongs to another source')
                                host=local_stream_host(config['host']);secret=bytes.fromhex(config['token']);port=config['port']
                                if len(secret)!=32 or type(port) is not int or not 1<=port<=65535:raise ValueError('Invalid native clock endpoint')
                                anchor=c.create_string_buffer(secret)
                                if not native.enable_timing_udp(host.encode(),port,anchor):raise RuntimeError('Native display clock transport could not start')
                                timing_started=True
                        else:
                            if not native.enable_timing():raise RuntimeError('Native display timing could not start')
                            timing_started=True
                    observed=Timing()
                    if args.timing_file and native.timing(c.byref(observed)) and observed.sequence!=timing_sequence:
                        timing_sequence=observed.sequence
                        sample=dict(version=1,kind='windows-dxgi-wait-for-vblank',pid=os.getpid(),sequence=observed.sequence,
                            sample_qpc_ns=observed.qpc_ns,sample_unix_ns=observed.unix_ns,period_ns=observed.period_ns,
                            native_cpp=True,interval_count=min(observed.sequence-1,120))
                        temporary=args.timing_file.with_suffix('.tmp');temporary.write_text(json.dumps(sample))
                        try:os.replace(temporary,args.timing_file)
                        except PermissionError:temporary.unlink(missing_ok=True)
                receipt=Receipt()
                while started and native.receipt(c.byref(receipt)):
                    with gate:meta,digest=frames[receipt.sequence]
                    if bytes(receipt.hash).hex()!=digest:raise ValueError('Native displayed-buffer hash differs from authenticated frame')
                    row=dict(kind='windows-native-cpp-gdi-dwm-flush',pid=os.getpid(),sequence=receipt.sequence,sha256=digest,
                        source_epoch=epoch,source_commit=meta['source_commit'],source_epoch_verified=True,
                        receive_qpc_ns=meta['receive_qpc_ns'],submit_qpc_ns=meta['submit_qpc_ns'],
                        drawn_qpc_ns=receipt.drawn,composition_barrier_return_qpc_ns=receipt.completed,physical_scanout_verified=False)
                    for key in ('present_order_verified','source_commit_monotonic_ns','causal_input_sequence'):
                        if key in meta:row[key]=meta[key]
                    log.write(json.dumps(row)+'\n');log.flush()
                save_pending_snapshot()
                event=Input()
                while not simulator_input and started and native.input(c.byref(event)):
                    with gate:meta,_=frames[event.sequence]
                    if not args.send_input:raise RuntimeError('Native input arrived when input is disabled')
                    input_sequence+=1
                    record=dict(window=meta['window_id'],source_token=meta['source_token'],source_epoch=meta['source_epoch'],at=time.time())
                    if event.type==5:record.update(event='scroll-wheel',x=event.x,y=event.y,lines=event.lines)
                    elif event.type in (6,7):record.update(event='key-down' if event.type==6 else 'key-up',vk=event.vk,scan=event.scan,chars=event.text,flags=event.flags)
                    else:
                        record.update(event={1:'left-down',2:'left-up',3:'mouse-moved',4:'left-dragged'}[event.type],x=event.x,y=event.y)
                        if event.type==1:record['clicks']=event.clicks
                    if args.input_stream_descriptor:
                        if input_client is None:input_client=InputClient(args.input_stream_descriptor)
                        input_client.send(record)
                    else:
                        args.input_directory.mkdir(parents=True,exist_ok=True)
                        temporary=args.input_directory/f'{time.time_ns():020d}-native-{input_sequence:06d}.tmp'
                        temporary.write_text(json.dumps(record));os.replace(temporary,temporary.with_suffix('.json'))
                    if args.input_log:
                        with args.input_log.open('a') as input_log:input_log.write(json.dumps(dict(sequence=input_sequence,frame_sequence=event.sequence,type=event.type,source_epoch=epoch,window=meta['window_id'],sent_ns=time.time_ns()))+'\n')
                if finished.is_set():
                    if end_seen is None:end_seen=time.monotonic()
                    if time.monotonic()-end_seen>=.1:break
                time.sleep(.004)
        save_pending_snapshot()
    finally:
        stopping.set()
        if input_client:input_client.close()
        if peer:
            try:peer.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            peer.close()
        worker.join(.5)
        native.close()
        if input_worker:
            input_stopping.set()
            input_worker.join(8)
            if input_worker.is_alive():
                if simulator_client:
                    try:simulator_client.peer.shutdown(socket.SHUT_RDWR)
                    except OSError:pass
                input_worker.join(2)
                errors.append(RuntimeError('Simulator input did not drain before window close'))
        if args.timing_file:args.timing_file.unlink(missing_ok=True)
    if errors:raise errors[0]

if __name__=='__main__':main()
