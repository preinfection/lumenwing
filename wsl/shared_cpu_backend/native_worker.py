"""Offline IPC worker. Separate OS clients share a JIT, never service answers.

Code transfers copy bounded immutable pages; data can use size-sealed memfds.
It is not the simulator adapter and does not open original device data.
"""
import argparse,array,base64,ctypes,hmac,json,os,selectors,socket,stat,struct,signal
from pathlib import Path
from native_cpu import NativeCpu,State,unsigned,ABI_VERSION

from guest_debugger import Debugger,DebugPaused

MAX_PACKET=65536
MAX_CLIENTS=16
MAX_CONTEXTS=16
MAX_PAGES=4096 # 16 MiB per client for this offline milestone.
PROFILES={'offline':(MAX_CLIENTS,MAX_PAGES,MAX_CLIENTS*MAX_PAGES),
          'native-loader':(8,196608,524288),
          'simulator-fixture':(64,524288,12582912),
          'simulator-original':(64,524288,12582912)} # Copied-home fixture only, with independent RSS/swap enforcement.

def state_dict(s):
    return {name:([list(v) for v in s.q] if name=='q' else list(s.x) if name=='x' else getattr(s,name)) for name,_ in State._fields_}
def parse_state(d):
    if not isinstance(d,dict) or set(d)!={n for n,_ in State._fields_}:raise ValueError('Exact state schema required')
    s=State()
    for name,typ in State._fields_:
        v=d[name]
        if name=='x':
            if type(v) is not list or len(v)!=31:raise ValueError('Invalid register count')
            for i,x in enumerate(v):s.x[i]=unsigned(x)
        elif name=='q':
            if type(v) is not list or len(v)!=32:raise ValueError('Invalid vector count')
            for i,pair in enumerate(v):
                if type(pair) is not list or len(pair)!=2:raise ValueError('Invalid vector')
                for j,x in enumerate(pair):s.q[i][j]=unsigned(x)
        else:setattr(s,name,unsigned(v,32 if ctypes.sizeof(typ)==4 else 64))
    if s.reserved:raise ValueError('Unsupported state extension')
    return s
def decode_data(value):
    if type(value) is not str:raise ValueError('Expected base64 bytes')
    data=base64.b64decode(value,validate=True)
    if not 0<len(data)<=32768:raise ValueError('Page transfer size exceeded')
    return data

class Worker:
    def __init__(self,library,profile='offline',debugger=None):
        self.max_clients,self.max_pages,self.total_limit=PROFILES[profile];self.total_pages=0;self.cpu=NativeCpu(library)
        self.debugger=debugger
        if debugger is not None:self.cpu.attach_guest_clock(debugger.clock.fd)
        self.max_code_domains=2 if profile in ('simulator-fixture','simulator-original') else 1
        self.cache_affinity_capacity=6 if profile in ('simulator-fixture','simulator-original') else 0
    def check_pages(self,client,pages):
        used=sum(client['contexts'].values())
        if used+pages>self.max_pages:raise ValueError(f'Page quota exceeded: used={used} requested={pages} limit={self.max_pages}')
        if self.total_pages+pages>self.total_limit:raise ValueError(f'Aggregate page quota exceeded: used={self.total_pages} requested={pages} limit={self.total_limit}')
    def mapped(self,client,context,pages):client['contexts'][context]+=pages;self.total_pages+=pages
    def dispatch(self,client,request,fds=()):
        if type(request) is not dict:raise ValueError('Expected request object')
        op=request.get('op')
        if type(op) is not str:raise ValueError('Expected operation name')
        if op.startswith('debug_'):
            if fds or self.debugger is None:raise ValueError('Debugger unavailable or unexpected descriptors')
            d=self.debugger
            if op=='debug_status' and set(request)=={'op'}:return d.status()
            if op=='debug_pause' and set(request)=={'op','reason'}:
                return d.pause(client['pid'] if client.get('role')!='debugger' else 0,request['reason'])
            if op=='debug_resume' and set(request)<={'op','generation'}:
                if not d.clock.paused:return d.status() # already released by the CLI or a disconnect
                if client.get('role')!='debugger' and client['pid']!=d.holder:raise ValueError('Pause belongs to another client')
                return d.resume(request.get('generation'))
            if op=='debug_snapshot' and set(request)<={'op','cursor'}:
                if client.get('role')!='debugger':raise ValueError('Debugger connection required')
                cursor=unsigned(request.get('cursor',0));rows=[]
                for peer in self.clients.values():
                    for context in peer['contexts']:rows.append((peer['pid'],context))
                return dict(status=d.status(),contexts=[dict(pid=pid,context=ctx,state=state_dict(self.cpu.get(ctx))) for pid,ctx in rows[cursor:cursor+8]],next=cursor+8 if cursor+8<len(rows) else None)
            raise ValueError('Invalid debugger operation schema')
        if op=='stats' and set(request)=={'op'} and not fds:return self.cpu.stats()
        if client.get('role')=='debugger':raise ValueError('Debugger connection cannot mutate guest contexts')
        if self.debugger is not None and not self.debugger.permitted(client,op):raise DebugPaused()

        if len(fds)!=(1 if op in ('map_shared','map_shared_memory','map_shared_file','map_private_file','host_write_fd','notify_backing','notify_file') else 0):raise ValueError('Unexpected shared memory descriptors')
        if op=='create':
            if len(client['contexts'])>=MAX_CONTEXTS:raise ValueError('Context quota exceeded')
            context=self.cpu.create();client['contexts'][context]=0;return {'context':context}
        if op=='stats':return self.cpu.stats()
        context=unsigned(request.get('context'));pages=client['contexts'].get(context)
        if pages is None:raise ValueError('Context does not belong to this connection')
        if op=='code_domain':
            domain=unsigned(request.get('domain'),32)
            if domain>=self.max_code_domains:raise ValueError('Code domain outside selected worker profile')
            self.cpu.code_domain(context,domain);return {}
        if op=='cache_affinity':
            enabled=request.get('enabled')
            if type(enabled) is not bool:raise ValueError('Expected cache affinity boolean')
            if enabled and not self.cache_affinity_capacity:raise ValueError('Cache affinity unavailable in selected worker profile')
            self.cpu.cache_affinity(context,enabled);return {}
        if op=='native_clock':
            if set(request)!={'op','context','enabled','poll_ns'}:raise ValueError('Exact native clock schema required')
            self.cpu.native_clock(context,request['enabled'],request['poll_ns']);return {}
        if op=='memory_batch':
            if set(request)!={'op','context','operations'}:raise ValueError('Exact memory batch schema required')
            operations=request['operations']
            if type(operations) is not list or not 1<=len(operations)<=64:raise ValueError('Memory batch count exceeded')
            checked=[];total=0
            # Validate the complete envelope before any write. Actual memory
            # operations retain their existing native permission/range checks.
            for item in operations:
                if type(item) is not dict:raise ValueError('Expected memory batch item')
                action=item.get('op');expected={'op','address','size' if action=='read' else 'data'}
                if action not in ('read','write') or set(item)!=expected:raise ValueError('Invalid memory batch operation')
                address=unsigned(item['address'])
                value=unsigned(item['size']) if action=='read' else decode_data(item['data'])
                size=value if action=='read' else len(value)
                if not 1<=size<=32768 or address+size>1<<64:raise ValueError('Memory batch transfer bounds')
                total+=size
                if total>32768:raise ValueError('Memory batch total exceeded')
                checked.append((action,address,value))
            values=[]
            # Ordered, exactly-once operations, not an atomic transaction.
            # On a memory fault earlier successful writes remain committed;
            # the caller receives the real failing index and never retries.
            for index,(action,address,value) in enumerate(checked):
                try:
                    if action=='read':values.append({'data':base64.b64encode(self.cpu.read(context,address,value)).decode()})
                    else:self.cpu.write(context,address,value);values.append({})
                except (ValueError,RuntimeError) as error:
                    raise RuntimeError(f'Memory batch operation {index}: {error}') from error
            return values
        if op=='mutable_image_scope':
            if set(request)!={'op','context','block','images'}:raise ValueError('Exact mutable-image scope schema required')
            self.cpu.mutable_image_scope(context,request['block'],request['images']);return {}
        if op=='dyld_metadata':
            if set(request)!={'op','context','records'}:raise ValueError('Exact dyld metadata schema required')
            self.cpu.dyld_metadata(context,request['records']);return {}
        if op=='dyld_metadata_counts':
            if set(request)!={'op','context'}:raise ValueError('Exact dyld metadata counter schema required')
            return self.cpu.dyld_metadata_counts(context)
        if op=='destroy':self.cpu.destroy(context);self.total_pages-=pages;del client['contexts'][context];return {}
        if op=='get':return state_dict(self.cpu.get(context))
        if op=='set':self.cpu.set(context,parse_state(request.get('state')));return {}
        if op=='regions':
            cursor=unsigned(request.get('cursor',0));limit=unsigned(request.get('limit',128))
            if not 1<=limit<=128:raise ValueError('Region reporting page limit exceeded')
            regions=self.cpu.regions(context);return dict(regions=regions[cursor:cursor+limit],next=cursor+limit if cursor+limit<len(regions) else None)
        if op=='hooks':self.cpu.hooks(context,request.get('ranges'));return {}
        if op=='clear_exclusive':self.cpu.clear_exclusive(context);return {}
        if op=='keys_off':self.cpu.keys_off(context,request.get('enabled'));return {}
        if op=='notify_file':self.cpu.notify_file(fds[0],unsigned(request.get('offset')),unsigned(request.get('size')));return {}
        if op=='notify_backing':self.cpu.notify_backing(fds[0],unsigned(request.get('offset')),unsigned(request.get('size')));return {}
        if op in ('run_state','step_state'):
            expected={'op','context','state'} | ({'budget'} if op=='run_state' else set())
            if set(request)!=expected:raise ValueError('Exact combined execution schema required')
            # All request and ownership checks precede the architectural state
            # change. The selector never interleaves another request here.
            if op=='run_state':
                budget=unsigned(request['budget'])
                if not 1<=budget<=1000000:raise ValueError('Worker execution slice exceeded')
            state=parse_state(request['state'])
            self.cpu.set(context,state)
            result=self.cpu.run(context,budget) if op=='run_state' else self.cpu.step(context)
            return {'reason':result.reason,'detail':result.detail,'fault_address':result.fault_address,'fault_access':result.fault_access,'fault_size':result.fault_size,'fault_value':result.fault_value,'state':state_dict(result.state)}
        if op in ('run','step'):
            if op=='run':
                budget=unsigned(request.get('budget'))
                if not 1<=budget<=1000000:raise ValueError('Worker execution slice exceeded')
                result=self.cpu.run(context,budget)
            else:result=self.cpu.step(context)
            return {'reason':result.reason,'detail':result.detail,'fault_address':result.fault_address,'fault_access':result.fault_access,'fault_size':result.fault_size,'fault_value':result.fault_value,'state':state_dict(result.state)}
        address=unsigned(request.get('address'))
        if op=='protect':self.cpu.protect(context,address,unsigned(request.get('size')),unsigned(request.get('protection'),32));return {}
        if op=='host_write_fd':self.cpu.host_write_fd(context,address,fds[0],unsigned(request.get('offset')),unsigned(request.get('size')));return {}
        if op=='notify_write':self.cpu.notify_write(context,address,unsigned(request.get('size')));return {}
        if op=='map_shared_file':
            size=unsigned(request.get('size'));offset=unsigned(request.get('offset'));protection=unsigned(request.get('protection'),32)
            if address%4096 or not size or size%4096:raise ValueError('Unaligned shared file range')
            self.check_pages(client,size//4096)
            self.cpu.shared_file(context,address,fds[0],offset,size,protection);self.mapped(client,context,size//4096);return {}
        if op=='map_private_file':
            size=unsigned(request.get('size'));offset=unsigned(request.get('offset'));protection=unsigned(request.get('protection'),32)
            if address%4096 or not size or size%4096:raise ValueError('Unaligned private file range')
            self.check_pages(client,size//4096)
            self.cpu.private_file(context,address,fds[0],offset,size,protection);self.mapped(client,context,size//4096);return {}
        if op=='map_shared_memory':
            size=unsigned(request.get('size'));offset=unsigned(request.get('offset'));protection=unsigned(request.get('protection'),32)
            if address%4096 or not size or size%4096:raise ValueError('Unaligned shared page range')
            self.check_pages(client,size//4096)
            self.cpu.shared_memory(context,address,fds[0],offset,size,protection);self.mapped(client,context,size//4096);return {}
        if op=='map_shared':
            size=unsigned(request.get('size'));offset=unsigned(request.get('offset'));writable=request.get('writable')
            if address%4096 or not size or size%4096:raise ValueError('Unaligned shared page range')
            self.check_pages(client,size//4096)
            self.cpu.map_shared(context,address,fds[0],offset,size,writable);self.mapped(client,context,size//4096);return {}
        if op in ('map','map_memory'):
            data=decode_data(request.get('data'))
            if address%4096 or len(data)%4096:raise ValueError('Unaligned page range')
            self.check_pages(client,len(data)//4096)
            if op=='map':self.cpu.map(context,address,data,unsigned(request.get('kind'),32))
            else:self.cpu.map_memory(context,address,data,unsigned(request.get('protection'),32))
            self.mapped(client,context,len(data)//4096);return {}
        if op=='unmap':
            size=unsigned(request.get('size'));self.cpu.unmap(context,address,size);self.mapped(client,context,-(size//4096));return {}
        if op=='read':
            size=unsigned(request.get('size'))
            if not 1<=size<=32768:raise ValueError('Transfer size exceeded')
            return {'data':base64.b64encode(self.cpu.read(context,address,size)).decode()}
        if op=='write':self.cpu.write(context,address,decode_data(request.get('data')));return {}
        if op=='host_write':self.cpu.host_write(context,address,decode_data(request.get('data')));return {}
        raise ValueError('Unknown worker operation')
    def release(self,client):
        for context,pages in client['contexts'].items():self.cpu.destroy(context);self.total_pages-=pages
        client['contexts'].clear()

def serve(directory,library,profile='offline',debugger_enabled=False):
    def stopped(number,frame):raise SystemExit(128+number)
    signal.signal(signal.SIGTERM,stopped)
    directory=Path(directory);info=directory.stat()
    if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:raise ValueError('Worker directory must be owned mode 0700')
    tokenfile=directory/'token';info=tokenfile.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o600:raise ValueError('Private token required')
    token=tokenfile.read_text().strip()
    if len(token)!=64:raise ValueError('Expected 256-bit token')
    endpoint=directory/'cpu.sock';listener=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    debugger=Debugger(directory) if debugger_enabled else None
    worker=Worker(library,profile,debugger);selector=selectors.DefaultSelector();clients={};worker.clients=clients;bound=False
    def drop(conn):
        client=clients.pop(conn);selector.unregister(conn);conn.close();worker.release(client)
        # A pause held by a guest that has gone can never be released by it.
        # Resume rather than leave the whole guest system stopped for good.
        if debugger is not None and debugger.clock.paused and debugger.holder==client['pid'] and client.get('role')!='debugger':
            debugger.resume()
    try:
        listener.bind(str(endpoint));bound=True;os.chmod(endpoint,0o600);listener.listen(worker.max_clients);listener.setblocking(False);selector.register(listener,selectors.EVENT_READ)
        own_stat=Path('/proc/self/stat').read_text().rsplit(')',1)[1].split()
        (directory/'ready.json').write_text(json.dumps({'pid':os.getpid(),'start_ticks':int(own_stat[19]),'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'abi':ABI_VERSION,'socket':str(endpoint),'profile':profile,'code_domains':worker.max_code_domains,'cache_affinity_capacity':worker.cache_affinity_capacity,'shared_regular_files':True,'limits':dict(clients=worker.max_clients,per_client_pages=worker.max_pages,total_pages=worker.total_limit),'simulator_integrated':False,'debugger_clock':debugger.clock.descriptor() if debugger else None}))
        while True:
            for key,events in selector.select(timeout=1):
                conn=key.fileobj
                if conn is listener:
                    conn,_=listener.accept();pid,uid,gid=struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    if uid!=os.getuid() or len(clients)>=worker.max_clients+4:conn.close();continue
                    conn.setblocking(False);clients[conn]={'pid':pid,'authenticated':False,'contexts':{},'pending':None};selector.register(conn,selectors.EVENT_READ);continue
                client=clients[conn]
                try:
                    if events & selectors.EVENT_WRITE:
                        pending=client['pending']
                        if conn.send(pending)!=len(pending):raise OSError('Incomplete sequenced packet')
                        client['pending']=None;selector.modify(conn,selectors.EVENT_READ);continue
                    packet,ancillary,flags,_=conn.recvmsg(MAX_PACKET,socket.CMSG_SPACE(4*4),socket.MSG_CMSG_CLOEXEC)
                    fds=[]
                    try:
                        for level,kind,data in ancillary:
                            if level==socket.SOL_SOCKET and kind==socket.SCM_RIGHTS:
                                received=array.array('i');received.frombytes(data[:len(data)//received.itemsize*received.itemsize]);fds.extend(received)
                        if not packet or flags & (socket.MSG_TRUNC|socket.MSG_CTRUNC):drop(conn);continue
                        request=json.loads(packet)
                        if not client['authenticated']:
                            if fds or type(request) is not dict or type(request.get('token')) is not str or not hmac.compare_digest(request['token'],token):drop(conn);continue
                            role=request.get('role','guest')
                            if set(request)-{'token','role'} or role not in ('guest','debugger') or (role=='debugger' and debugger is None):drop(conn);continue
                            if role=='guest' and sum(c.get('role')=='guest' for c in clients.values())>=worker.max_clients:drop(conn);continue
                            if role=='debugger' and sum(c.get('role')=='debugger' for c in clients.values())>=4:drop(conn);continue
                            client['role']=role
                            if debugger and role=='guest':debugger.member(client['pid'])
                            client['authenticated']=True;response={'ok':True,'value':{'abi':ABI_VERSION,'peer_pid':client['pid'],'combined_execution':True,'memory_batch':True,'native_dyld_metadata':worker.cpu.native_dyld_metadata_available,'native_selector':worker.cpu.native_selector_available,'native_mutable_image':worker.cpu.native_mutable_image_available,'native_clock':worker.cpu.native_clock_available,'debugger_clock':debugger.clock.descriptor() if debugger else None}}
                        else:
                            try:response={'ok':True,'value':worker.dispatch(client,request,fds)}
                            except DebugPaused:response={'ok':False,'paused':True,'not_executed':True,'holder':debugger.holder}
                            except (ValueError,RuntimeError,TypeError,KeyError) as error:response={'ok':False,'error':str(error)}
                    finally:
                        for fd in fds:os.close(fd)
                    encoded=json.dumps(response,separators=(',',':')).encode()
                    if len(encoded)>MAX_PACKET:raise ValueError('Response exceeded protocol bounds')
                    # One bounded response per connection. Wait for writable space;
                    # a slow client must not discard a valid native trap response.
                    client['pending']=encoded;selector.modify(conn,selectors.EVENT_WRITE)
                except BlockingIOError:
                    continue
                except (OSError,ValueError,TypeError):
                    if conn in clients:drop(conn)
    finally:
        if debugger is not None:debugger.close()
        for conn in list(clients):drop(conn)
        selector.close();listener.close();worker.cpu.close()
        if bound and endpoint.exists():endpoint.unlink() # Only this worker's newly-created socket.

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--directory',required=True);parser.add_argument('--library',required=True);parser.add_argument('--profile',choices=PROFILES,default='offline');parser.add_argument('--debugger',action='store_true');args=parser.parse_args();serve(args.directory,args.library,args.profile,args.debugger)
