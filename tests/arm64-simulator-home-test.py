"""The real PosterBoard absolute mobile path reaches only its selected device."""
import os
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl'),'/root/macrun-tools/arm64-deps']
from arm64_mach import MachVM
from arm64_simulator_home import stage_mobile_home

DEVICE='D766F277-7283-4DF7-9DC1-39B47B790A95'


class MobileHome(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name)/'home';self.home.mkdir()
        self.data=self.home/'private/var/root/Library/Developer/CoreSimulator/Devices'/DEVICE/'data'
        self.data.mkdir(parents=True)
        (self.data.parent/'device.plist').write_bytes(plistlib.dumps({'UDID':DEVICE}))
        self.kernel=MachVM.__new__(MachVM)
        self.kernel.writable_root=str(self.home)
        self.kernel.file_roots=([self.home],None)
        self.kernel.inherited_bundles=();self.kernel.main_path=None
        self.kernel.view_allowed=[str(self.home)]

    def test_native_posterboard_cache_can_be_created_and_read(self):
        stage_mobile_home(self.home,DEVICE)
        path='/private/var/mobile/Library/SpringBoard'
        target=self.kernel.writable_host(path)
        self.assertEqual(target,str(self.data/'Library/SpringBoard'))
        Path(target).mkdir(parents=True)
        cache=path+'/LockScreenColorConfigurations.plist'
        actual=Path(self.kernel.writable_host(cache));actual.write_bytes(b'native cache')
        self.assertEqual(self.kernel.host_path(cache),str(actual))
        self.assertEqual(Path(self.kernel.host_path(cache)).read_bytes(),b'native cache')
        self.assertEqual(self.kernel.writable_host(cache.replace('/private/var/','/var/',1)),str(actual))

    def test_staging_is_idempotent_and_preserves_existing_home(self):
        alias=stage_mobile_home(self.home,DEVICE)
        before=alias.lstat().st_ino
        self.assertEqual(stage_mobile_home(self.home,DEVICE).lstat().st_ino,before)
        alias.unlink();alias.mkdir()
        with self.assertRaises(ValueError):stage_mobile_home(self.home,DEVICE)
        self.assertTrue(alias.is_dir())

    def test_wrong_device_metadata_and_symlinked_data_are_rejected(self):
        (self.data.parent/'device.plist').write_bytes(plistlib.dumps({'UDID':'other'}))
        with self.assertRaises(ValueError):stage_mobile_home(self.home,DEVICE)
        self.data.rmdir();self.data.symlink_to(self.home)
        with self.assertRaises(ValueError):stage_mobile_home(self.home,DEVICE)

    def test_alias_cannot_grant_writes_outside_home_or_writable_prefixes(self):
        alias=self.home/'private/var/mobile'
        alias.symlink_to('/System')
        self.assertIsNone(self.kernel.writable_host('/private/var/mobile/cache'))
        alias.unlink();alias.symlink_to('/private/var/root/escape')
        escape=self.home/'private/var/root/escape'
        escape.symlink_to(os.path.relpath(self.temp.name,escape.parent))
        self.assertIsNone(self.kernel.writable_host('/private/var/mobile/cache'))

    def test_parent_alias_does_not_follow_the_leaf_for_unlink(self):
        stage_mobile_home(self.home,DEVICE)
        (self.data/'link').symlink_to('/System')
        self.assertEqual(self.kernel.writable_host('/private/var/mobile/link'),str(self.data/'link'))
        self.assertIsNone(self.kernel.writable_host('/private/var/mobile/link/child'))

    def test_alias_cycle_stops_at_lookup_limit(self):
        (self.home/'private/var/mobile').symlink_to('/private/var/mobile')
        self.assertIsNone(self.kernel.writable_host('/private/var/mobile/cache'))


if __name__=='__main__':unittest.main()
