"""Authenticated local input relay bound to one live guest source identity."""
from arm64_host_wait import select_fds as _macrun_host_select
import argparse,hmac,json,os,secrets,select,socket,struct,time
from pathlib import Path
from arm64_surface_stream import local_stream_host,receive_exact

class InputClient:
    def __init__(self,descriptor):
        self._connect(json.loads(Path(descriptor).read_text()))
    @classmethod
    def from_config(cls,config):
        client=cls.__new__(cls)
        client._connect(config)
        return client
    def _connect(self,config):
        token=bytes.fromhex(config['token'])
        if config.get('version')!=1 or len(token)!=32 or type(config['port']) is not int or not 1<=config['port']<=65535:raise ValueError('Invalid input endpoint')
        self.peer=socket.create_connection((local_stream_host(config['host']),config['port']),timeout=5)
        self.peer.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1);self.peer.sendall(token)
        self.serial=0
    def send(self,record):
        self.serial+=1;data=json.dumps(dict(record,transport_sequence=self.serial),separators=(',',':')).encode()
        if len(data)>8192:raise ValueError('Input event exceeds 8 KiB')
        self.peer.sendall(struct.pack('!I',len(data))+data)
        if receive_exact(self.peer,1)!=b'Y':raise RuntimeError('Live source refused input')
    def close(self):self.peer.close()

def main():
    from arm64_ca_companion import source_alive
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',required=True,type=Path);parser.add_argument('--descriptor',required=True,type=Path)
    parser.add_argument('--host',required=True);parser.add_argument('--startup-seconds',type=int,default=240);args=parser.parse_args()
    if not 1<=args.startup_seconds<=3600:parser.error('Startup wait must be between 1 and 3600 seconds')
    source=args.source.resolve();deadline=time.monotonic()+args.startup_seconds
    while not (source/'capture/1-commit.json').exists():
        if time.monotonic()>=deadline or (source/'live/stop.json').exists():raise RuntimeError('Live source did not reach its first captured window')
        time.sleep(.1)
    first=json.loads((source/'capture/1-commit.json').read_text())
    epoch=first['source_epoch'];token=first['source_token'];window=first['window_mapping']['window']
    if os.environ.get('LUMENWING_DISPLAY_COMPOSITE')=='1':window=0x7fffffff # the whole display: the source hit-tests (arm64_window_input.route_display_input)
    separate_windows=os.environ.get('LUMENWING_NATIVE_WINDOWS')=='1'
    if not source_alive(epoch):raise RuntimeError('Input relay requires the actual live Xcode producer')
    secret=secrets.token_bytes(32);host=local_stream_host(args.host);folder=source/'input'
    with socket.socket() as listener:
        listener.bind((host,0));listener.listen(2);listener.settimeout(1)
        config=dict(version=1,host=host,port=listener.getsockname()[1],token=secret.hex(),source_epoch=epoch)
        temporary=args.descriptor.with_suffix('.tmp');temporary.write_text(json.dumps(config));os.replace(temporary,args.descriptor)
        try:
            while source_alive(epoch):
                try:peer,_=listener.accept()
                except TimeoutError:continue
                with peer:
                    peer.settimeout(1);peer.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                    try:
                        if not hmac.compare_digest(receive_exact(peer,32),secret):continue
                        serial=0;peer.settimeout(5)
                        while source_alive(epoch):
                            if not _macrun_host_select([peer],[],[],1)[0]:continue
                            length,=struct.unpack('!I',receive_exact(peer,4))
                            if not 0<length<=8192:raise ValueError('Invalid input packet length')
                            record=json.loads(receive_exact(peer,length))
                            target=record.get('window')
                            valid_target=target==window or separate_windows and type(target) is int and 0<target<0x7fffffff
                            if (record.get('transport_sequence')!=serial+1 or record.get('source_epoch')!=epoch or
                                record.get('source_token')!=token or not valid_target or
                                record.get('event') not in {'left-down','left-up','mouse-moved','left-dragged','scroll-wheel','key-down','key-up','close-window','inspect-modal','open-document','reopen'}):
                                peer.sendall(b'N');raise ValueError('Input event does not belong to this source window')
                            serial+=1;record.pop('transport_sequence');name=f'{time.time_ns():020d}-native-{serial:06d}'
                            path=folder/(name+'.tmp');path.write_text(json.dumps(record));os.replace(path,folder/(name+'.json'))
                            with (source/'native-input-receipts.jsonl').open('a') as log:
                                log.write(json.dumps(dict(sequence=serial,event=record['event'],source_epoch=epoch,window=target,accepted_ns=time.time_ns()))+'\n')
                            peer.sendall(b'Y')
                    except (EOFError,ConnectionError,TimeoutError):pass
        finally:args.descriptor.unlink(missing_ok=True)

if __name__=='__main__':main()
