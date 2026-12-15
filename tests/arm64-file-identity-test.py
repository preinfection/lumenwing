"""Real Linux generation handles back opt-in Darwin file IDs and path lookup."""
from pathlib import Path
import errno
import os
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl'),'/root/macrun-tools/arm64-deps']
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,arm64_const as regs
import arm64_file_identity as identity
from arm64_mach import MachVM
from arm64_ipc import IPCKernel


class FileIdentities(unittest.TestCase):
    def setUp(self):
        self.mode=patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1'});self.mode.start();self.addCleanup(self.mode.stop)
        self.folder=tempfile.TemporaryDirectory(prefix='lumenwing-file-id-');self.addCleanup(self.folder.cleanup)
        self.root=Path(self.folder.name)/'view';self.root.mkdir()
        if not identity.supported(self.root):self.skipTest('Host lacks usable FILEID_INO32_GEN handles')
        self.kernel=IPCKernel.__new__(IPCKernel)
        self.kernel.file_roots=([self.root],None);self.kernel.inherited_bundles=()
        self.kernel.main_path=None
        self.kernel.writable_root=str(self.root);self.kernel.view_allowed=[str(self.root)]
        self.kernel.files={};self.kernel.current=SimpleNamespace(ident=1)
        self.kernel.machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);self.kernel.machine.mem_map(0x10000,0x10000)
        self.kernel.read=self.kernel.machine.mem_read;self.kernel.record=lambda event:None
        self.kernel._expire=lambda:None
        self.kernel.bsd_finish=lambda pc,value,error=False:setattr(self,'answer',(value,error))
        self.kernel.bsd_return=lambda pc,event,value,error:self.kernel.bsd_finish(pc,error or value,bool(error))
        self.fsid=(os.stat(self.root).st_dev&0x7fffffff,0)
        self.kernel.machine.mem_write(0x10000,struct.pack('<2I',*self.fsid))
        self.addCleanup(self.close_files)

    def close_files(self):
        for entry in self.kernel.files.values():
            if entry.get('handle') is not None:entry['handle'].close()

    def create(self,name='file',content=b'actual object'):
        path=self.root/name;path.write_bytes(content);return path

    def object_id(self,path,follow=True):
        return identity.object_id(path,os.stat(path,follow_symlinks=follow),follow)

    def call(self,number,args):
        for index,value in enumerate([*args,*([0]*(8-len(args)))]):
            self.kernel.machine.reg_write(getattr(regs,f'UC_ARM64_REG_X{index}'),value)
        self.answer=None;IPCKernel.bsd_trap(self.kernel,number,0)
        return self.answer

    def lookup(self,objid,number=427,size=1024,buffer=0x12000,fsid_pointer=0x10000,options=0):
        return identity.syscall(self.kernel,number,(buffer,size,fsid_pointer,objid,options),{})

    def test_mode_and_capability_gates(self):
        path=self.create();info=os.stat(path)
        self.assertEqual(identity.capabilities(path),0x24001)
        with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'0'}):
            self.assertEqual(identity.capabilities(path),0)
            self.assertEqual(identity.object_id(path,info),info.st_ino)
            self.assertIsNone(identity.syscall(self.kernel,427,(0,0,0,0),{}))
        if Path('/proc/version').exists():self.assertEqual(identity.capabilities('/proc/version'),0)

    def test_stat_attributes_directory_and_permanent_ids_agree(self):
        path=self.create();objid=self.object_id(path);info=os.stat(path)
        self.assertEqual(struct.unpack_from('<Q',MachVM.stat_bytes(info,path),8)[0],objid)
        common=0x20|0x40|0x02000000|0x04000000
        attributes=self.kernel.attribute_payload('/file',str(path),info,common,0,0,0)
        self.assertEqual(struct.unpack('<4Q',attributes),(objid,objid,objid,self.object_id(self.root)))
        names=self.kernel.directory_listing(dict(path='/',host=str(self.root),directory=True))
        self.assertEqual(next(item[1] for item in names if item[0]=='file'),objid)
        attributes=self.kernel.attribute_payload('/',str(self.root),os.stat(self.root),0,0x40000000,0,0)
        self.assertTrue(struct.unpack_from('<I',attributes)[0]&0x40)

    def test_macos_file_identity_mode_round_trips_without_simulator_mode(self):
        with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'0','LUMENWING_FILE_IDENTITIES':'1'}):
            path=self.create();objid=self.object_id(path)
            self.assertEqual(identity.capabilities(path),0x24001)
            self.assertEqual(self.lookup(objid),(6,0))
            self.assertEqual(bytes(self.kernel.read(0x12000,6)),b'/file\0')
            path.rename(self.root/'renamed')
            self.assertEqual(self.object_id(self.root/'renamed'),objid)
            self.assertEqual(self.lookup(objid),(9,0))
            path=self.root/'renamed';path.unlink()
            self.assertEqual(self.lookup(objid),(0,70))

    def test_volume_root_alias_uses_only_the_admitted_guest_root(self):
        # Real DesktopServicesPriv NodeContextOpen requests FSID + object ID 2
        # regardless of the generation handle in the root's getattrlist reply.
        with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'0','LUMENWING_FILE_IDENTITIES':'1'}):
            self.assertEqual(self.lookup(self.object_id(self.root)),(2,0))
            for number in (427,217):
                with patch.object(identity,'_open',side_effect=AssertionError('host handle lookup')):
                    self.assertEqual(self.call(number,(0x12000,2,0x10000,2)),(2,False))
                self.assertEqual(bytes(self.kernel.read(0x12000,2)),b'/\0')
                self.kernel.machine.mem_write(0x12000,b'untouched')
                self.assertEqual(self.lookup(2,number,size=1),(0,63))
                with patch.object(self.kernel,'host_path',return_value=None):
                    self.assertEqual(self.lookup(2,number),(0,13))
                with patch.object(identity,'supported',return_value=False):
                    self.assertEqual(self.lookup(2,number),(0,45))
                self.assertEqual(bytes(self.kernel.read(0x12000,9)),b'untouched')
            for device,aux in ((self.fsid[0]^0x10000,0),(self.fsid[0],1)):
                self.kernel.machine.mem_write(0x10000,struct.pack('<2I',device,aux))
                self.assertEqual(self.lookup(2),(0,2))

    def test_real_syscall_round_trip_and_rename(self):
        path=self.create();objid=self.object_id(path)
        self.assertIn(427,MachVM.BSD_SYSCALLS);self.assertIn(217,MachVM.BSD_SYSCALLS)
        self.assertEqual(self.call(427,(0x12000,1024,0x10000,objid)),(6,False))
        self.assertEqual(bytes(self.kernel.read(0x12000,6)),b'/file\0')
        path.rename(self.root/'renamed');self.assertEqual(self.object_id(self.root/'renamed'),objid)
        self.assertEqual(self.lookup(objid,217,options=0x280),(9,0))
        self.assertEqual(bytes(self.kernel.read(0x12000,9)),b'/renamed\0')

    def test_fd_first_identity_survives_unlink_and_old_lookup_is_stale(self):
        path=self.create();handle=open(path,'rb');self.addCleanup(handle.close)
        objid=self.object_id(path);path.unlink()
        key=(os.fstat(handle.fileno()).st_dev,os.geteuid())
        previous=identity._capabilities.pop(key,None)
        try:
            info=os.fstat(handle.fileno())
            self.assertTrue(identity.supported(path,info,handle.fileno()))
            self.assertEqual(identity.object_id(path,info,descriptor=handle.fileno()),objid)
            self.assertEqual(struct.unpack_from('<Q',MachVM.stat_bytes(info,path,descriptor=handle.fileno()),8)[0],objid)
        finally:
            if previous is not None:identity._capabilities[key]=previous
        self.assertEqual(self.lookup(objid),(0,70))
        replacement=self.create();self.assertNotEqual(self.object_id(replacement),objid)
        self.assertEqual(self.lookup(objid),(0,70))

    def test_fgetattrlist_on_unlinked_fd_returns_same_all_three_ids(self):
        path=self.create();objid=self.object_id(path);handle=open(path,'rb');path.unlink()
        self.kernel.files[3]=dict(path='/file',host=str(path),handle=handle,directory=False)
        self.kernel.machine.mem_write(0x10100,struct.pack('<HHIIIII',5,0,0x02000060,0,0,0,0))
        self.assertEqual(self.call(228,(3,0x10100,0x12000,64,0)),(0,False))
        self.assertEqual(struct.unpack('<I3Q',bytes(self.kernel.read(0x12000,28))),(28,objid,objid,objid))

    def test_getattrlistbulk_accepts_advertised_permanent_id(self):
        path=self.create();objid=self.object_id(path)
        self.kernel.files[3]=dict(path='/',host=str(self.root),directory=True,position=0)
        self.kernel.machine.mem_write(0x10100,struct.pack('<HHIIIII',5,0,0x80000041,0,0,0,0))
        self.assertEqual(self.call(461,(3,0x10100,0x12000,1024,0)),(1,False))
        data=bytes(self.kernel.read(0x12000,64))
        self.assertEqual(struct.unpack_from('<Q',data,32)[0],objid)

    def test_symlink_id_names_link_and_openbyid_cannot_follow_outside_view(self):
        outside=Path(self.folder.name)/'outside';outside.write_bytes(b'not admitted')
        link=self.root/'link';link.symlink_to(outside)
        objid=self.object_id(link,False)
        self.assertEqual(self.lookup(objid),(6,0))
        self.assertEqual(bytes(self.kernel.read(0x12000,6)),b'/link\0')
        self.kernel.machine.mem_write(0x10100,struct.pack('<Q',objid))
        self.assertEqual(self.call(479,(0x10000,0x10100,0)),(2,True))
        self.assertFalse(self.kernel.files)
        self.assertEqual(self.lookup(self.object_id(outside)),(0,13))

    def test_openbyid_regular_object_checks_real_identity(self):
        path=self.create();objid=self.object_id(path)
        self.kernel.machine.mem_write(0x10100,struct.pack('<Q',objid))
        value,error=self.call(479,(0x10000,0x10100,0));self.assertFalse(error)
        self.assertEqual(self.kernel.files[value]['handle'].read(),b'actual object')

    def test_path_admission_is_rechecked_and_copyout_is_unchanged_on_failure(self):
        path=self.create();objid=self.object_id(path)
        self.kernel.machine.mem_write(0x12000,b'unchanged')
        with patch.object(self.kernel,'host_path',return_value=None):
            self.assertEqual(self.lookup(objid),(0,13))
        self.assertEqual(bytes(self.kernel.read(0x12000,9)),b'unchanged')
        self.kernel.machine.mem_write(0x10000,struct.pack('<2I',self.fsid[0]^0x10000,0))
        self.assertEqual(self.lookup(objid),(0,2))

    def test_bad_pointers_lengths_options_and_short_buffers_return_real_errors(self):
        objid=self.object_id(self.create())
        for size in (0,8193,(1<<64)-1):self.assertEqual(self.lookup(objid,size=size),(0,22))
        self.assertEqual(self.lookup(objid,size=5),(0,63))
        self.assertEqual(self.lookup(objid,fsid_pointer=0x30000),(0,14))
        self.assertEqual(self.lookup(objid,buffer=0x30000),(0,14))
        self.assertEqual(self.lookup(objid,217,options=0x100),(0,22))


if __name__=='__main__':unittest.main(verbosity=2)
