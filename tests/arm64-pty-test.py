"""PTY controls must operate on real descriptors without exposing other ttys."""
import errno,os,select,stat,struct,sys,termios,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_pty as pty
import tempfile
from unittest.mock import patch


class PTYTests(unittest.TestCase):
    def setUp(self):
        self.memory=bytearray(4096)
        self.kernel=SimpleNamespace(files={},DARWIN_ERRNO={},lowest_descriptor=self.lowest,
            writable_pointer=lambda p,n:0<p<=len(self.memory)-n,
            read=self.read,machine=SimpleNamespace(mem_write=self.write))

    def lowest(self):return next(n for n in range(3,1024) if n not in self.kernel.files)
    def read(self,p,n):
        if not 0<p<=len(self.memory)-n:raise ValueError('bad pointer')
        return bytes(self.memory[p:p+n])
    def write(self,p,data):self.memory[p:p+len(data)]=data
    def ready(self,handle):self.assertTrue(select.select([handle.fileno()],[],[],1)[0])
    def receive(self,handle,size):self.ready(handle);return handle.read(size)
    def tearDown(self):
        for entry in self.kernel.files.values():entry['handle'].close()

    def pair(self):
        master,error=pty.open_path(self.kernel,'/dev/ptmx',0x20002)
        self.assertEqual(error,0)
        self.assertEqual(pty.ioctl(self.kernel,master,0x20007454,0),0)
        self.assertEqual(pty.ioctl(self.kernel,master,0x20007452,0),0)
        name=self.kernel.files[master]['pty_slave']
        slave,error=pty.open_path(self.kernel,name,0x20002)
        self.assertEqual(error,0)
        return master,slave

    def test_rpc_helper_reopens_console_without_inheriting_master(self):
        with tempfile.TemporaryDirectory() as registry, patch.dict(os.environ,LUMENWING_PROC_REGISTRY=registry):
            master,slave=self.pair()
            name=self.kernel.files[master]['pty_slave']
            pid=os.fork()
            if pid==0:
                try:
                    for entry in self.kernel.files.values():entry['handle'].close()
                    self.kernel.files.clear()
                    fd,error=pty.open_path(self.kernel,name,0x20002)
                    if error:os._exit(2)
                    self.kernel.files[fd]['handle'].write(b'from debugger\n')
                    os._exit(0)
                except BaseException:os._exit(3)
            self.assertEqual(os.waitpid(pid,0)[1],0)
            self.assertEqual(self.receive(self.kernel.files[master]['handle'],64),b'from debugger\r\n')

    def test_only_current_run_and_live_owner_can_supply_a_slave(self):
        with tempfile.TemporaryDirectory() as registry, patch.dict(os.environ,LUMENWING_PROC_REGISTRY=registry):
            master,slave=self.pair()
            entry=self.kernel.files.pop(master)
            name=entry['pty_slave']
            try:
                self.assertEqual(pty.open_path(self.kernel,name,2,check=True),(0,0))
                with tempfile.TemporaryDirectory() as other, patch.dict(os.environ,LUMENWING_PROC_REGISTRY=other):
                    self.assertIsNone(pty.open_path(self.kernel,name,2))
                with patch.object(pty,'host_identity',return_value=('stale',0)):
                    self.assertIsNone(pty.open_path(self.kernel,name,2))
                self.assertIsNone(pty.open_path(self.kernel,name+'/../0',2))
            finally:entry['handle'].close()
            self.assertIsNone(pty.open_path(self.kernel,name,2))

    def test_redirected_debug_console_has_no_controlling_group(self):
        master,slave=self.pair()
        self.memory[16:20]=struct.pack('<i',123)
        for request in (0x40047477,0x80047476):
            self.assertEqual(pty.ioctl(self.kernel,slave,request,16),25)
            self.assertEqual(pty.ioctl(self.kernel,slave,request,0),14)
            self.assertEqual(pty.ioctl(self.kernel,999,request,16),9)
        self.assertEqual(self.memory[16:20],struct.pack('<i',123))

    def test_spawn_open_action_writes_to_owned_slave(self):
        from arm64_process import ProcessSupport
        master,slave=self.pair()
        terminal=self.kernel.files[master]
        self.kernel.files.pop(slave)['handle'].close()
        self.kernel.host_path=lambda path: terminal['pty_host_slave'] if path==terminal['pty_slave'] else None
        self.kernel.writable_host=lambda path: None
        self.kernel.descriptor_limit=lambda:1024
        process=ProcessSupport()
        process.kernel=self.kernel
        action=('open',1,terminal['pty_slave'],0x20601,0)
        self.assertEqual(process.check_file_actions([action]),0)
        self.assertEqual(set(self.kernel.files),{master})
        self.assertEqual(process.check_file_actions([('open',1,'/dev/ttys99999',2,0)]),2)
        process.cloexec=set()
        process.apply_file_actions([action],False)
        self.kernel.files[1]['handle'].write(b'child')
        self.assertEqual(self.receive(terminal['handle'],5),b'child')

    def test_real_terminal_transfers_output_and_hangup(self):
        master,slave=self.pair();m=self.kernel.files[master]['handle'];s=self.kernel.files[slave]['handle']
        self.assertTrue(stat.S_ISCHR(os.fstat(s.fileno()).st_mode))
        self.assertEqual(s.write(b'hello\n'),6);self.assertEqual(self.receive(m,100),b'hello\r\n')
        s.close();self.assertEqual(m.read(100),b'')

    def test_raw_mode_changes_input_and_output_on_the_real_terminal(self):
        master,slave=self.pair();m=self.kernel.files[master]['handle'];s=self.kernel.files[slave]['handle']
        self.assertEqual(pty.ioctl(self.kernel,slave,0x40487413,128),0)
        i,o,c,l,cc,isp,osp=struct.unpack('<4Q20s4x2Q',self.read(128,72))
        l&=~(8|16|128|256|1024);o&=~1
        self.write(128,struct.pack('<4Q20s4x2Q',i,o,c,l,cc,isp,osp))
        self.assertEqual(pty.ioctl(self.kernel,slave,0x80487414,128),0)
        self.assertFalse(termios.tcgetattr(s.fileno())[3]&termios.ICANON)
        m.write(b'input');self.assertEqual(self.receive(s,5),b'input')
        s.write(b'output\n');self.assertEqual(self.receive(m,100),b'output\n')

    def test_pointer_errors_and_nonterminal_descriptors(self):
        master,slave=self.pair()
        self.assertEqual(pty.ioctl(self.kernel,master,0x40807453,0),14)
        self.assertEqual(pty.ioctl(self.kernel,slave,0x80487414,4090),14)
        self.assertEqual(pty.ioctl(self.kernel,slave,0x20007454,0),25)
        self.assertEqual(pty.ioctl(self.kernel,999,0x20007454,0),9)
        self.assertEqual(pty.ioctl(self.kernel,1,0x20007454,0),25)

    def test_window_size_and_terminal_device_type(self):
        master,slave=self.pair();self.write(128,struct.pack('<4H',30,100,0,0))
        self.assertEqual(pty.ioctl(self.kernel,slave,0x80087467,128),0)
        self.assertEqual(pty.ioctl(self.kernel,master,0x40087468,256),0)
        self.assertEqual(self.read(256,8),self.read(128,8))
        self.assertEqual(pty.ioctl(self.kernel,master,0x4004667a,256),0)
        self.assertEqual(struct.unpack('<i',self.read(256,4))[0],3)

    def test_pending_bytes_reports_real_data_and_validates_the_output_pointer(self):
        master,slave=self.pair();m=self.kernel.files[master]['handle'];s=self.kernel.files[slave]['handle']
        s.write(b'pending\n')
        self.ready(m) # devpts processes output asynchronously; wait for real readiness.
        self.assertEqual(pty.ioctl(self.kernel,master,0x4004667f,128),0)
        self.assertEqual(struct.unpack('<i',self.read(128,4))[0],9)
        self.assertEqual(pty.ioctl(self.kernel,master,0x4004667f,0),14)
        self.assertEqual(m.read(100),b'pending\r\n')
        self.assertEqual(pty.ioctl(self.kernel,master,0x4004667f,128),0)
        self.assertEqual(struct.unpack('<i',self.read(128,4))[0],0)
        self.assertEqual(pty.ioctl(self.kernel,999,0x4004667f,128),9)

    def test_unowned_devices_are_not_exposed_and_unknown_controls_still_fail(self):
        self.assertIsNone(pty.open_path(self.kernel,'/dev/ttys999999',2))
        self.assertIsNone(pty.open_path(self.kernel,'/dev/pts/0',2))
        master,slave=self.pair()
        with self.assertRaisesRegex(ValueError,'not implemented'):pty.ioctl(self.kernel,master,0x1234,0)
        with self.assertRaisesRegex(ValueError,'flags'):pty.open_path(self.kernel,'/dev/ptmx',0x202)


if __name__=='__main__':unittest.main()
