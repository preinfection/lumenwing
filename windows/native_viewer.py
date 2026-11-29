"""Authenticated frame transport for the C++ native Windows window and input loop."""
import argparse,collections,ctypes as c,hashlib,json,os,socket,sys,threading,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_surface_stream import stream_connection,receive_frame,local_stream_host
from arm64_input_stream import InputClient

class Receipt(c.Structure):
    _fields_=[('sequence',c.c_uint64),('drawn',c.c_uint64),('completed',c.c_uint64),('hash',c.c_ubyte*32)]
class Input(c.Structure):
    _fields_=[('sequence',c.c_uint64),('type',c.c_uint32),('vk',c.c_uint32),('scan',c.c_uint32),('flags',c.c_uint32),
              ('x',c.c_double),('y',c.c_double),('lines',c.c_int32),('clicks',c.c_int32),('text',c.c_wchar*8)]
class Timing(c.Structure):
    _fields_=[('sequence',c.c_uint64),('qpc_ns',c.c_uint64),('unix_ns',c.c_uint64),('period_ns',c.c_uint64)]
class PixelProof(c.Structure):
    _fields_=[('hash',c.c_ubyte*32),('nonzero',c.c_uint64),('alpha_nonzero',c.c_uint64)]

def load(path):
    native=c.CDLL(str(Path(path).resolve()))
    native.macrun_viewer_abi.restype=c.c_int;native.macrun_viewer_abi.argtypes=[]
    abi=native.macrun_viewer_abi()
    if abi not in (1,2,3,4,5):raise ValueError('Native Windows viewer ABI is unsupported')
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
    return native

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library',required=True,type=Path);parser.add_argument('--stream-descriptor',required=True,type=Path)
    parser.add_argument('--presentation-log',required=True,type=Path)
    parser.add_argument('--input-directory',type=Path);parser.add_argument('--send-input',action='store_true')
    parser.add_argument('--input-stream-descriptor',type=Path)
    parser.add_argument('--input-log',type=Path)
    parser.add_argument('--timing-file',type=Path,help='publish actual native DXGI vblank observations for the guest display link')
    parser.add_argument('--timing-descriptor-base',type=Path,help='send native DXGI observations directly to the actual source guest')
    args=parser.parse_args()
    if os.name!='nt':parser.error('Native Windows viewer requires Windows')
    if args.send_input and not (args.input_directory or args.input_stream_descriptor):parser.error('Input requires the exact source directory or authenticated relay')
    if args.input_directory and args.input_stream_descriptor:parser.error('Choose one input transport')
    native=load(args.library);frames=collections.OrderedDict();gate=threading.Lock();finished=threading.Event()
    if args.timing_file and native.abi<2:parser.error('Display timing requires native viewer ABI 2')
    if args.timing_descriptor_base and native.abi<3:parser.error('Native clock transport requires viewer ABI 3')
    if args.timing_file and args.timing_descriptor_base:parser.error('Choose one display timing transport')
    errors=[];started=False;peer=None;epoch=None;token=None;input_sequence=0;end_seen=None;input_client=None
    timing_started=False;timing_sequence=0
    def receive():
        nonlocal peer,started,epoch,token
        try:
            while True:
                try:host,port,secret=stream_connection(args.stream_descriptor);break
                except FileNotFoundError:time.sleep(.05)
            peer=socket.create_connection((host,port),timeout=30);peer.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            peer.sendall(secret);peer.settimeout(None)
            while True:
                frame=receive_frame(peer,mutable_pixels=True);meta=frame.metadata
                if meta.get('source')!='guest' or meta.get('source_epoch_verified') is not True:
                    raise ValueError('Native viewer requires verified genuine guest frames')
                current=meta.get('source_epoch');source_token=meta.get('source_token')
                if type(current) is not int or current<=0 or not isinstance(source_token,str) or source_token.split(':')[0]!=str(current):
                    raise ValueError('Native viewer source identity is invalid')
                if epoch is None:epoch=current;token=source_token
                if current!=epoch or source_token!=token:raise ValueError('Native viewer source identity changed')
                if meta['stride']!=meta['width']*4:raise ValueError('Native viewer requires packed BGRA')
                digest=hashlib.sha256(frame.pixels).hexdigest()
                with gate:
                    if meta['sequence'] in frames:raise ValueError('Native viewer received a duplicate frame sequence')
                    frames[meta['sequence']]=(dict(meta),digest)
                    while len(frames)>1024:frames.popitem(last=False)
                if not started:
                    if not native.start(args.send_input,0):raise RuntimeError('Native window creation failed')
                    started=True
                anchor=(c.c_ubyte*len(frame.pixels)).from_buffer(frame.pixels)
                if not native.present(anchor,meta['width'],meta['height'],meta['stride'],meta['sequence']):
                    raise RuntimeError('Native window refused the frame')
        except EOFError:pass
        except Exception as error:errors.append(error)
        finally:finished.set()
    worker=threading.Thread(target=receive,daemon=True);worker.start()
    args.presentation_log.parent.mkdir(parents=True,exist_ok=True)
    try:
        with args.presentation_log.open('x') as log:
            while not finished.is_set() or started and native.running()>0:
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
                        drawn_qpc_ns=receipt.drawn,composition_barrier_return_qpc_ns=receipt.completed,physical_scanout_verified=False)
                    log.write(json.dumps(row)+'\n');log.flush()
                event=Input()
                while started and native.input(c.byref(event)):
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
        if errors:raise errors[0]
    finally:
        if input_client:input_client.close()
        if peer:
            try:peer.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            peer.close()
        native.close()
        if args.timing_file:args.timing_file.unlink(missing_ok=True)

if __name__=='__main__':main()
