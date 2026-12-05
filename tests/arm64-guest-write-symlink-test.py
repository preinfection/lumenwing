import sys,tempfile,unittest,os,importlib.util
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
spec=importlib.util.spec_from_file_location('experiment',Path(__file__).resolve().parents[1]/'wsl/arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
from arm64_mach import MachVM
from arm64_memory import Budget
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
class Paths(unittest.TestCase):
 def test_absolute_parent_link_stays_in_guest_and_real_append_reaches_target(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);base=root/'private/var/root';base.mkdir(parents=True)
   (base/'real').mkdir();(base/'logs').symlink_to('/private/var/root/real')
   k=MachVM(Uc(UC_ARCH_ARM64,UC_MODE_ARM),Budget(1048576));k.writable_root=str(root);k.file_roots=([root],None)
   fd,error=k.open_path('/private/var/root/logs/app.log',0x20a,{})
   self.assertEqual(error,0);self.assertEqual(k.write_file(fd,b'first'),(5,0));k.files.pop(fd)['handle'].close()
   fd,error=k.open_path('/private/var/root/logs/app.log',0xa,{})
   self.assertEqual(error,0);self.assertEqual(k.write_file(fd,b'second'),(6,0));k.files.pop(fd)['handle'].close()
   self.assertEqual((base/'real/app.log').read_bytes(),b'firstsecond')
   (base/'escape').symlink_to('/etc')
   self.assertIsNone(k.writable_host('/private/var/root/escape/app.log'))
   self.assertEqual(k.open_path('/private/var/root/escape/app.log',0x20a,{}),(0,30))
   (base/'loop').symlink_to('/private/var/root/loop')
   self.assertIsNone(k.writable_host('/private/var/root/loop/app.log'))
   self.assertEqual(k.writable_host('/private/var/root/logs'),str(base/'logs'))
if __name__=='__main__':unittest.main(verbosity=2)
