"""Real multi-process clients; all artifacts/data are offline disposable fixtures."""
import array,base64,fcntl,hashlib,json,mmap,os,secrets,socket,struct,subprocess,sys,tempfile,time
from pathlib import Path
from native_cpu import NativeCpu,State
from native_worker import state_dict

class Client:
    def __init__(self,directory,token=None):
        directory=Path(directory);self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET);self.socket.settimeout(10)
        self.socket.connect(str(directory/'cpu.sock'));result=self.call({'token':token or (directory/'token').read_text().strip()})
        assert result['peer_pid']==os.getpid()
    def close(self):self.socket.close()
    def call(self,request,fail=False,fd=None):
        packet=json.dumps(request).encode();assert len(packet)<=65536
        if fd is None:assert self.socket.send(packet)==len(packet)
        else:assert self.socket.sendmsg([packet],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))])==len(packet)
        response=json.loads(self.socket.recv(65536))
        if fail:assert response['ok'] is False;return response
        assert response['ok'],response;return response['value']
    def op(self,op,context=None,**kwargs):return self.call(dict(op=op,**({'context':context} if context is not None else {}),**kwargs))
    def map(self,context,address,data,kind):return self.op('map',context,address=address,data=base64.b64encode(data).decode(),kind=kind)

def fixture(path):
    blob=Path(path).read_bytes();assert blob[:8]==b'MRCODE1\0';entry,count,reserved=struct.unpack_from('<QII',blob,8);assert not reserved
    offset=24;pages=[]
    for _ in range(count):
        address,=struct.unpack_from('<Q',blob,offset);offset+=8;pages.append((address,blob[offset:offset+4096]));offset+=4096
    assert offset==len(blob);return entry,pages

def apple_client(directory,path,index):
    entry,pages=fixture(path);client=Client(directory);context=client.op('create')['context']
    for address,data in pages:client.map(context,address,data,0)
    trap=struct.pack('<I',0xd4000001|(0xfffe<<5))+bytes(4092);client.map(context,0x4000,trap,0)
    text=b'a'*(13*index+1)+b'\0'
    fd=os.memfd_create('offline-apple-input',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING);os.ftruncate(fd,8192)
    memory=mmap.mmap(fd,8192);memory[:len(text)]=text
    fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_GROW)
    for address,offset in [(0x10000,0),(0x20000,4096)]:client.call(dict(op='map_shared',context=context,address=address,offset=offset,size=4096,writable=True),fd=fd)
    os.close(fd)
    state=state_dict(State());state['pc']=entry;state['sp']=0x21000;state['x'][0]=0x10000;state['x'][30]=0x4000
    for _ in range(17):
        client.op('set',context,state=state);result=client.op('run',context,budget=100000)
        assert result['reason']==0 and result['detail']==0xfffe and result['state']['x'][0]==13*index+1,result
    print(json.dumps({'pid':os.getpid(),'context':context,'calls':17,'result':13*index+1}),flush=True)
    # Keep contexts alive together until the parent has checked shared JIT statistics.
    assert sys.stdin.readline().strip()=='release';client.close();memory.close()

def must_fail(fn):
    try:fn()
    except (RuntimeError,ValueError,TypeError):return
    raise AssertionError('Expected rejection')

def abi_checks(library):
    cpu=NativeCpu(library);context=cpu.create();must_fail(lambda:cpu.run(context,0));must_fail(lambda:cpu.run(-1,100))
    must_fail(lambda:cpu.map(context,0,bytes(4096),8));must_fail(lambda:cpu.run(True,100))
    state=State();state.reserved=1;must_fail(lambda:cpu.set(context,state))
    cpu.destroy(context);must_fail(lambda:cpu.get(context));cpu.close();must_fail(cpu.create)

def shared_memory_checks(directory):
    client=Client(directory);context=client.op('create')['context']
    fd=os.memfd_create('offline-private-guest',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING);os.ftruncate(fd,8192)
    memory=mmap.mmap(fd,8192)
    request=dict(op='map_shared',context=context,address=0x10000,offset=4096,size=4096,writable=True)
    try:
        # An unsealed file can be truncated by another process; refuse it.
        client.call(request,fail=True,fd=fd)
        fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_GROW)
        client.call(request,fd=fd)
        memory[4096:4104]=struct.pack('<Q',123)
        program=struct.pack('<4I',0xf9400020,0x91000400,0xf9000020,0xd4000001)+bytes(4080)
        client.map(context,0x4000,program,0)
        state=state_dict(State());state['pc']=0x4000;state['x'][1]=0x10000
        client.op('set',context,state=state);result=client.op('run',context,budget=100)
        assert result['reason']==0 and result['state']['x'][0]==124
        assert struct.unpack_from('<Q',memory,4096)[0]==124
        # Client descriptor lifetime does not invalidate the worker's mmap.
        os.close(fd);fd=None;memory[4096:4104]=struct.pack('<Q',400)
        client.op('set',context,state=state);assert client.op('run',context,budget=100)['state']['x'][0]==401
        assert struct.unpack_from('<Q',memory,4096)[0]==401
        client.op('unmap',context,address=0x10000,size=4096)
        state['pc']=0x4000;state['x'][0]=0xfeedface;client.op('set',context,state=state)
        result=client.op('run',context,budget=100)
        assert result['reason']==2 and result['state']['x'][0]==0xfeedface and result['state']['pc']==0x4000
    finally:
        memory.close()
        if fd is not None:os.close(fd)
        client.close()

def main(library,fixture_path):
    abi_checks(library);worker=None;children=[]
    with tempfile.TemporaryDirectory(prefix='mr-shared-') as directory:
        root=Path(directory);os.chmod(root,0o700);token=root/'token';token.write_text(secrets.token_hex(32));os.chmod(token,0o600)
        log=open(root/'worker.log','w+')
        try:
            worker=subprocess.Popen([sys.executable,str(Path(__file__).with_name('native_worker.py')),'--directory',directory,'--library',library],stdout=log,stderr=log)
            deadline=time.monotonic()+20
            while not (root/'ready.json').exists():
                if worker.poll() is not None:log.seek(0);raise RuntimeError(log.read())
                if time.monotonic()>deadline:raise TimeoutError('Worker readiness deadline')
                time.sleep(.02)
            bad=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET);bad.settimeout(2);bad.connect(str(root/'cpu.sock'));bad.send(json.dumps({'token':'wrong'}).encode());assert bad.recv(32)==b'';bad.close()
            a=Client(root);b=Client(root);context=a.op('create')['context']
            assert not b.call({'op':'get','context':context},fail=True)['ok']
            assert not a.call({'op':'run','context':context,'budget':1000001},fail=True)['ok']
            assert not a.call({'op':'get','context':True},fail=True)['ok']
            a.close();b.close()
            shared_memory_checks(root)
            rows=[]
            for index in range(8):
                child=subprocess.Popen([sys.executable,__file__,'--client',directory,fixture_path,str(index)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                children.append(child)
            for child in children:
                line=child.stdout.readline()
                if not line:raise RuntimeError(child.stderr.read())
                rows.append(json.loads(line))
            inspector=Client(root);stats=inspector.op('stats');assert stats['contexts']==8 and stats['jit_instances']==1,stats
            assert len({r['pid'] for r in rows})==8 and len({r['context'] for r in rows})==8
            for child in children:
                out,err=child.communicate('release\n',timeout=10);assert child.returncode==0,(out,err)
            deadline=time.monotonic()+3
            while inspector.op('stats')['contexts'] and time.monotonic()<deadline:time.sleep(.02)
            assert inspector.op('stats')['contexts']==0;inspector.close()
            return dict(passed=True,groups=['C ABI bounds/lifetime','wrong-token rejection','cross-client context refusal','bounded execution','sealed memfd zero-copy load/store','unsealed memfd refusal','descriptor lifetime and precise unmap fault','actual Apple code over IPC','disconnect cleanup'],real_client_processes=8,apple_calls=136,jit_instances=1,worker_stats=stats,simulator_integrated=False,native_display_verified=False)
        finally:
            for child in children:
                if child.poll() is None:child.terminate();child.wait(timeout=5)
            if worker is not None and worker.poll() is None:worker.terminate();worker.wait(timeout=5)
            log.close()

if __name__=='__main__':
    if len(sys.argv)==5 and sys.argv[1]=='--client':apple_client(sys.argv[2],sys.argv[3],int(sys.argv[4]))
    elif len(sys.argv)==3:print(json.dumps(main(sys.argv[1],sys.argv[2])),flush=True)
    else:raise SystemExit('worker_test.py LIBRARY APPLE_FIXTURE')
