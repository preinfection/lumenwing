"""A host-fork checkpoint must not become a new guest PID or IPC audit peer."""
import json,os,struct,sys,unittest
from pathlib import Path
sys.path[:0]=['/root/macrun-tools/arm64-deps',str(Path(__file__).resolve().parents[1]/'wsl')]
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,arm64_const as regs
from arm64_ipc import IPCKernel
from arm64_source_identity import source_token
NDR=bytes((0,0,0,0,1,0,0,0))

class CheckpointIdentity(unittest.TestCase):
    def test_real_host_fork_keeps_guest_pid_audit_and_parent(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);machine.mem_map(0x10000,0x4000)
        kernel=IPCKernel(machine,4*1024*1024)
        def observe():
            kernel.bsd_trap(20,0x10000)
            pid=machine.reg_read(regs.UC_ARM64_REG_X0)
            kernel.bsd_trap(39,0x10000)
            ppid=machine.reg_read(regs.UC_ARM64_REG_X0)
            token=struct.unpack('<8I',kernel._audit())
            return dict(pid=pid,ppid=ppid,pgid=kernel.guest_pgid,audit=token,source_token=source_token(kernel))
        before=observe();read_fd,write_fd=os.pipe();child=os.fork()
        if child==0:
            os.close(read_fd)
            try:os.write(write_fd,json.dumps(dict(host=os.getpid(),guest=observe())).encode())
            finally:os._exit(0)
        os.close(write_fd)
        try:
            payload=json.loads(os.read(read_fd,8192));_,status=os.waitpid(child,0)
        finally:os.close(read_fd)
        self.assertEqual(status,0)
        self.assertNotEqual(payload['host'],before['pid'])
        self.assertEqual(payload['guest'],json.loads(json.dumps(before)))
        self.assertEqual(before['audit'][5],before['pid'])

if __name__=='__main__':unittest.main()
