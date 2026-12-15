"""Darwin directory syscalls against real Linux directory references and VFS."""
from pathlib import Path
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl'),'/root/macrun-tools/arm64-deps']
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,arm64_const as regs
from arm64_ipc import IPCKernel
from arm64_thread_directories import attach

class Directories(unittest.TestCase):
    def setUp(self):
        mode=patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'0','LUMENWING_THREAD_DIRECTORIES':'1'})
        mode.start();self.addCleanup(mode.stop)
        folder=tempfile.TemporaryDirectory(prefix='lumenwing-cwd-');self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        for name in ('one','two','one/child'):(self.root/name).mkdir()
        (self.root/'one/value').write_text('one');(self.root/'two/value').write_text('two')
        self.k=k=IPCKernel.__new__(IPCKernel)
        k.file_roots=([self.root],None);k.inherited_bundles=();k.main_path=None
        k.writable_root=str(self.root);k.view_allowed=[str(self.root)]
        k.process_support=SimpleNamespace(working_directory='/')
        k.current=SimpleNamespace(ident=1);k.threads={1:k.current,2:SimpleNamespace(ident=2)}
        k.files={};k.next_descriptor=3
        k.machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);k.machine.mem_map(0x10000,0x10000)
        k.read=k.machine.mem_read;k.record=lambda event:None;k._expire=lambda:None
        k.bsd_finish=lambda pc,value,failed=False:setattr(self,'answer',(value,failed))
        attach(k);self.addCleanup(self.release)
    def release(self):
        for thread in self.k.threads.values():self.k.directories.clear_thread(thread)
        ref=self.k.process_support.__dict__.pop('_process_directory',None)
        if ref:ref.close()
        for entry in self.k.files.values():
            ref=entry.get('_native_directory')
            if ref:ref.close()
            handle=entry.get('handle')
            if handle:handle.close()
    def call(self,number,value):
        if isinstance(value,str):
            self.k.machine.mem_write(0x10000,value.encode()+b'\0');value=0x10000
        for index,arg in enumerate([value&((1<<64)-1)]+[0]*7):
            self.k.machine.reg_write(getattr(regs,f'UC_ARM64_REG_X{index}'),arg)
        self.answer=None;self.k.bsd_trap(number,0)
        return self.answer
    def directory(self,name):
        fd,error=self.k.open_path(name,0,{})
        self.assertEqual(error,0)
        return fd
    def test_thread_scope_relative_lookup_and_reset(self):
        self.assertEqual(self.call(12,'/two'),(0,False))
        fd=self.directory('/one')
        self.assertEqual(self.call(349,fd),(0,False))
        self.assertEqual(Path(self.k.host_path('value')).read_text(),'one')
        self.k.current=self.k.threads[2]
        self.assertEqual(Path(self.k.host_path('value')).read_text(),'two')
        self.k.current=self.k.threads[1]
        self.assertEqual(self.call(348,'child'),(0,False))
        self.assertEqual(self.k.working_directory,'/one/child')
        self.assertEqual(self.call(349,-1),(0,False))
        self.assertEqual(self.k.working_directory,'/two')
        self.assertEqual(self.call(349,-1),(9,True))
    def test_errors_do_not_change_directory(self):
        self.assertEqual(self.call(349,999),(9,True))
        self.k.files[999]={'directory':False}
        self.assertEqual(self.call(349,999),(20,True))
        self.assertEqual(self.call(348,'/absent'),(2,True))
        self.assertEqual(self.call(348,'/one/value'),(20,True))
        self.assertEqual(self.k.working_directory,'/')
    def test_held_fd_survives_rename_and_guest_close(self):
        fd=self.directory('/one')
        self.assertEqual(self.call(349,fd),(0,False))
        entry=self.k.files.pop(fd);entry['_native_directory'].close()
        if entry.get('handle'):entry['handle'].close()
        (self.root/'one').rename(self.root/'renamed')
        self.assertEqual(self.k.working_directory,'/renamed')
        self.assertEqual(Path(self.k.host_path('value')).read_text(),'one')
    def test_process_fchdir_and_exec_promotion(self):
        fd=self.directory('/two')
        self.assertEqual(self.call(13,fd),(0,False))
        self.assertEqual(self.call(348,'/one'),(0,False))
        self.k.directories.promote_for_exec()
        self.k.current=self.k.threads[2]
        self.assertEqual(self.k.working_directory,'/one')
        self.assertNotIn('_thread_directory',self.k.threads[1].__dict__)
    def test_default_keeps_other_launch_modes_unchanged(self):
        other=SimpleNamespace()
        with patch.dict(os.environ,{'LUMENWING_THREAD_DIRECTORIES':'0'}):attach(other)
        self.assertNotIn('directories',other.__dict__)

if __name__=='__main__':unittest.main()
