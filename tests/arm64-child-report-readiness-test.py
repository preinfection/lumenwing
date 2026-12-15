"""Only actual ready report pipes are read; no guest process is launched."""
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_process import ProcessSupport


@unittest.skipUnless(hasattr(os,'pipe2'),'requires Linux report pipes')
class Reports(unittest.TestCase):
    def setUp(self):
        self.fds=[];self.exits=[];self.process=ProcessSupport(spawn_children=True)
        self.process.kernel=SimpleNamespace(kqueue=SimpleNamespace(child_exited=lambda *args:self.exits.append(args)))
        self.env=patch.dict(os.environ,{'LUMENWING_BATCH_TASK_LINK_POLL':'1'});self.env.start()

    def tearDown(self):
        for fd in self.fds:
            try:os.close(fd)
            except OSError:pass
        self.env.stop()

    def child(self,pid):
        read,write=os.pipe2(os.O_NONBLOCK|os.O_CLOEXEC);self.fds.extend((read,write))
        self.process.children[pid]=dict(pipe=read,data=b'',path='/fixture/child')
        return read,write

    def test_idle_children_do_not_each_issue_a_read(self):
        for pid in range(64):self.child(pid)
        with patch.object(self.process,'read_child',wraps=self.process.read_child) as read:
            self.process.poll_children();self.assertEqual(read.call_count,0)
        with patch.dict(os.environ,{'LUMENWING_BATCH_TASK_LINK_POLL':'0'}),\
             patch.object(self.process,'read_child',wraps=self.process.read_child) as read:
            self.process.poll_children();self.assertEqual(read.call_count,64)

    def test_report_eof_and_native_exit_status_are_delivered(self):
        _,write=self.child(101);self.child(102)
        os.write(write,json.dumps({'exitCode':42}).encode());os.close(write);self.fds.remove(write)
        self.process.poll_children()
        self.assertEqual(self.process.children[101]['status'],42<<8)
        self.assertTrue(self.process.children[101]['eof']);self.assertEqual(self.exits,[(101,42<<8)])
        self.process.poll_children();self.assertEqual(len(self.exits),1)

    def test_partial_report_is_kept_until_its_real_eof(self):
        _,write=self.child(101);os.write(write,b'{"exitCode":')
        self.process.poll_children();self.assertEqual(self.exits,[])
        os.write(write,b'7}');os.close(write);self.fds.remove(write)
        self.process.poll_children();self.assertEqual(self.exits,[(101,7<<8)])

    def test_explicit_native_kill_keeps_its_signal_status(self):
        _,write=self.child(101)
        os.write(write,json.dumps({'error':'killed by signal 9 from pid 202'}).encode())
        os.close(write);self.fds.remove(write);self.process.poll_children()
        self.assertEqual(self.exits,[(101,9)])

    def test_a_report_descriptor_above_select_limit_is_not_lost(self):
        import fcntl
        read,write=self.child(101);high=fcntl.fcntl(read,fcntl.F_DUPFD_CLOEXEC,1100)
        self.fds.append(high);self.process.children[101]['pipe']=high
        os.write(write,b'{"exitCode":3}');os.close(write);self.fds.remove(write)
        self.process.poll_children();self.assertEqual(self.exits,[(101,3<<8)])


if __name__=='__main__':unittest.main()
