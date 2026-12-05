"""AF_UNIX sockets of a task are real host sockets: a path bound by one task is reached by another, and nothing is made up."""
import os,pathlib,shutil,struct,sys,tempfile,types,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
import arm64_sockets

class Memory(bytearray):
    def mem_write(self,address,data):self[address:address+len(data)]=data

class Kernel:
    idle_budget_end=None
    def __init__(self,root):self.root=root;self.files={};self.machine=Memory(65536);self.result=None;self.blocked=None
    def read(self,address,size):return bytes(self.machine[address:address+size])
    def writable_pointer(self,address,size):return 0<address and address+size<=len(self.machine)
    def lowest_descriptor(self):
        fd=3
        while fd in self.files:fd+=1
        return fd
    def writable_host(self,path):return self.root+path if path.startswith('/private/') else None
    def host_path(self,path):host=self.root+path;return host if os.path.exists(host) else None
    def bsd_return(self,pc,event,value,error=0):self.result=(value,error)
    def block(self,pc,wait,deadline,poll):self.blocked=poll
    def wake(self,thread,value,failed):self.result=(0,value) if failed else (value,0)

class Sockets(unittest.TestCase):
    def setUp(self):
        self.root=tempfile.mkdtemp(prefix='sockets-'+'x'*120);os.makedirs(self.root+'/private/tmp');self.addCleanup(shutil.rmtree,self.root)
        self.a=Kernel(self.root);self.b=Kernel(self.root)
    def call(self,k,number,*args):
        k.result=k.blocked=None
        support=types.SimpleNamespace(kernel=k,cloexec=set())
        self.assertTrue(arm64_sockets.call(support,number,list(args)+[0]*(8-len(args)),0,{}))
        return k.result
    def put(self,k,address,data):k.machine.mem_write(address,data);return address
    def address(self,k,path):data=arm64_sockets.sockaddr(path.encode());self.put(k,0x1000,data);return 0x1000,len(data)
    def test_datagram_to_a_bound_path_longer_than_a_host_sun_path(self):
        fd,error=self.call(self.a,97,1,2,0);self.assertEqual(error,0)
        self.assertEqual(self.call(self.a,104,fd,*self.address(self.a,'/private/tmp/syslog')),(0,0))
        self.assertEqual(self.call(self.a,92,fd,4,4),(0,0)) # F_SETFL O_NONBLOCK
        self.assertEqual(self.call(self.a,29,fd,0x2000,64),(0,35))
        self.assertEqual(arm64_sockets.state(self.a.files[fd],-1),(False,0,False))
        out,_=self.call(self.b,97,1,2,0);self.put(self.b,0x2000,b'hello')
        self.assertEqual(self.call(self.b,133,out,0x2000,5,0,*self.address(self.b,'/private/tmp/syslog')),(5,0))
        self.assertEqual(arm64_sockets.state(self.a.files[fd],-1),(True,5,False))
        self.assertEqual(self.call(self.a,29,fd,0x3000,64),(5,0));self.assertEqual(self.a.read(0x3000,5),b'hello')
    def test_stream_accept_waits_then_reads_and_sees_the_end(self):
        fd,_=self.call(self.a,97,1,1,0);self.call(self.a,104,fd,*self.address(self.a,'/private/tmp/s'));self.assertEqual(self.call(self.a,106,fd,5),(0,0))
        self.assertIsNone(self.call(self.a,30,fd));poll=self.a.blocked;self.assertIsNotNone(poll)
        out,_=self.call(self.b,97,1,1,0);self.assertEqual(self.call(self.b,98,out,*self.address(self.b,'/private/tmp/s')),(0,0))
        poll(types.SimpleNamespace(deadline=0));conn,error=self.a.result;self.assertEqual(error,0)
        self.put(self.b,0x2000,b'abc');self.assertEqual(self.call(self.b,4,out,0x2000,3),(3,0))
        self.assertEqual(self.call(self.a,3,conn,0x3000,10),(3,0));self.assertEqual(self.a.read(0x3000,3),b'abc')
        self.put(self.a,0x4000,struct.pack('<I',4));self.assertEqual(self.call(self.a,118,conn,0,2,0x5000,0x4000),(0,0))
        self.assertEqual(struct.unpack('<i',self.a.read(0x5000,4))[0],os.getpid())
        self.b.files[out]['handle'].close();self.assertEqual(arm64_sockets.state(self.a.files[conn],-1),(True,0,True))
    def test_connect_nocancel_reaches_an_actual_socket(self):
        listener,_=self.call(self.a,97,1,1,0);self.addCleanup(self.a.files[listener]['handle'].close)
        self.assertEqual(self.call(self.a,104,listener,*self.address(self.a,'/private/tmp/nocancel')),(0,0))
        self.assertEqual(self.call(self.a,106,listener,5),(0,0))
        client,_=self.call(self.b,97,1,1,0);self.addCleanup(self.b.files[client]['handle'].close)
        self.assertEqual(self.call(self.b,409,client,*self.address(self.b,'/private/tmp/nocancel')),(0,0))
        accepted,error=self.call(self.a,30,listener);self.assertEqual(error,0);self.addCleanup(self.a.files[accepted]['handle'].close)
        self.put(self.b,0x2000,b'real');self.assertEqual(self.call(self.b,4,client,0x2000,4),(4,0))
        self.assertEqual(self.call(self.a,3,accepted,0x3000,4),(4,0));self.assertEqual(self.a.read(0x3000,4),b'real')
    def test_bound_stream_read_watch_waits_for_an_actual_listener(self):
        address=self.address(self.a,'/private/tmp/listener')
        fd,error=self.call(self.a,97,1,1,0);self.assertEqual(error,0)
        self.assertEqual(self.call(self.a,104,fd,*address),(0,0))
        listener=self.a.files[fd];self.addCleanup(listener['handle'].close)
        knote=types.SimpleNamespace(filter=-1,active=False,disabled=False,ident=fd)
        self.a.kqueue=types.SimpleNamespace(file_notes=True,knotes={1:knote},workloops={})
        self.assertEqual(arm64_sockets.state(listener,-1),(False,0,False))
        self.assertEqual(arm64_sockets.descriptors(self.a),[])
        self.assertEqual(self.call(self.a,30,fd),(0,22))

        # A duplicate can put the shared socket into listen after a watch exists.
        listener['handle'].sock.listen(8)
        self.assertFalse(listener['listening'])
        self.assertEqual(arm64_sockets.state(listener,-1),(False,0,False))
        self.assertEqual(arm64_sockets.descriptors(self.a),[listener['handle'].fileno()])
        client,error=self.call(self.b,97,1,1,0);self.assertEqual(error,0)
        self.addCleanup(self.b.files[client]['handle'].close)
        self.assertEqual(self.call(self.b,98,client,*self.address(self.b,'/private/tmp/listener')),(0,0))
        self.assertEqual(arm64_sockets.state(listener,-1),(True,1,False))
        accepted,error=self.call(self.a,30,fd);self.assertEqual(error,0)
        self.addCleanup(self.a.files[accepted]['handle'].close)
        self.assertTrue(arm64_sockets.read_pollable(self.a.files[accepted]))
        self.assertEqual(arm64_sockets.state(listener,-1),(False,0,False))
    def test_errors_are_the_real_ones(self):
        self.assertEqual(self.call(self.a,97,2,1,0),(0,47));self.assertEqual(self.call(self.a,97,32,2,2),(0,47))
        self.assertEqual(self.call(self.a,97,17,3,0),(0,47))
        self.assertEqual(self.call(self.a,104,9,0x1000,16),(0,9))
        fd,_=self.call(self.a,97,1,2,0);self.assertEqual(self.call(self.a,98,fd,*self.address(self.a,'/private/tmp/none')),(0,2))
        self.assertEqual(self.call(self.a,104,fd,*self.address(self.a,'/System/x')),(0,2))
        with self.assertRaisesRegex(ValueError,'not implemented'):self.call(self.a,105,fd,0xffff,0x9999,0,0)
    def test_defunct_eligibility_is_retained_and_only_root_can_disable_it(self):
        from unittest.mock import patch
        fd,error=self.call(self.a,97,1,1,0);self.assertEqual(error,0)
        self.addCleanup(self.a.files[fd]['handle'].close)
        self.put(self.a,0x1000,struct.pack('<i',0))
        with patch.object(arm64_sockets.os,'geteuid',return_value=501):
            self.assertEqual(self.call(self.a,105,fd,0xffff,0x1100,0x1000,4),(0,1))
            self.put(self.a,0x1000,struct.pack('<i',-1))
            self.assertEqual(self.call(self.a,105,fd,0xffff,0x1100,0x1000,4),(0,0))
        self.put(self.a,0x1100,struct.pack('<I',2));self.put(self.a,0x1200,b'xxxx')
        self.assertEqual(self.call(self.a,118,fd,0xffff,0x1100,0x1200,0x1100),(0,0))
        self.assertEqual(self.a.read(0x1200,4),b'\x01\x00xx')
        self.assertEqual(struct.unpack('<I',self.a.read(0x1100,4))[0],2)
        self.put(self.a,0x1000,struct.pack('<i',0))
        with patch.object(arm64_sockets.os,'geteuid',return_value=0):
            self.assertEqual(self.call(self.a,105,fd,0xffff,0x1100,0x1000,4),(0,0))
        self.assertFalse(self.a.files[fd]['defunct_ok'])
        self.assertEqual(self.call(self.a,105,fd,0xffff,0x1100,0x1000,3),(0,22))
    def test_the_rest_of_the_files_are_not_touched(self):
        self.a.files[5]=dict(path='x',handle=None)
        self.assertFalse(arm64_sockets.call(types.SimpleNamespace(kernel=self.a,cloexec=set()),3,[5]+[0]*7,0,{}))
        self.assertEqual(self.call(self.a,106,5,1),(0,38))

if __name__=='__main__':unittest.main(verbosity=2)
