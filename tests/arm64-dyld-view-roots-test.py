"""Actual directory-link targets preserve containment, depth and fd lifetime."""
import errno
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_dyld import Loader,walk_bases


@unittest.skipUnless(sys.platform.startswith('linux'),'tests real Linux directory-link descriptors')
class Views(unittest.TestCase):
    def test_live_build_products_stay_inside_guest_home(self):
        from types import SimpleNamespace
        home=self.root/'private/var/root'
        home.mkdir(parents=True)
        (self.root/'var').symlink_to('private/var')
        loader=object.__new__(Loader)
        loader.product_root=self.root
        loader.roots=loader.allowed_roots=()
        name='/var/root/DerivedData/Checks.xctest/Contents/MacOS/Checks'
        self.assertIsNone(loader.resolve(name,None))
        product=self.root/'private'/name.lstrip('/')
        product.parent.mkdir(parents=True)
        product.touch()
        self.assertEqual(loader.resolve(name,None),product)
        self.assertEqual(loader.resolve('/private'+name,None),product)
        self.assertEqual(loader.resolve('@loader_path/Checks',SimpleNamespace(path=product)),product)
        (self.external/'Outside').touch()
        (home/'escape').symlink_to(self.external,target_is_directory=True)
        self.assertIsNone(loader.resolve('/var/root/escape/Outside',None))
        self.assertIsNone(loader.resolve('/var/root/../../../external/Outside',None))

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name);self.root=self.folder/'root';self.root.mkdir()
        self.external=self.folder/'external';self.external.mkdir()
    def test_absolute_relative_chained_and_internal_links_have_the_same_real_roots(self):
        (self.root/'inside').mkdir();(self.root/'file').write_text('data')
        (self.root/'absolute').symlink_to(self.external,target_is_directory=True)
        (self.root/'relative').symlink_to('../external',target_is_directory=True)
        (self.root/'chain').symlink_to('relative',target_is_directory=True)
        (self.root/'internal').symlink_to('inside',target_is_directory=True)
        (self.root/'filelink').symlink_to('file');(self.root/'missing').symlink_to('absent')
        (self.root/'loop').symlink_to('loop')
        self.assertEqual(walk_bases(self.root),[str(self.root),str(self.external)])
    def test_depth_limit_does_not_admit_links_below_the_requested_view(self):
        nested=self.root/'nested';nested.mkdir();(nested/'external').symlink_to(self.external,target_is_directory=True)
        self.assertEqual(walk_bases(self.root,1),[str(self.root)])
        self.assertEqual(walk_bases(self.root,2),[str(self.root),str(self.external)])
    def test_missing_proc_link_falls_back_and_does_not_leak_descriptors(self):
        (self.root/'external').symlink_to(self.external,target_is_directory=True)
        original=os.readlink
        def readlink(path,*args,**kwargs):
            if str(path).startswith('/proc/self/fd/'):raise OSError(errno.EACCES,'proc unavailable')
            return original(path,*args,**kwargs)
        before=len(os.listdir('/proc/self/fd'))
        with patch.object(os,'readlink',side_effect=readlink):
            for _ in range(5):self.assertEqual(walk_bases(self.root),[str(self.root),str(self.external)])
        self.assertEqual(len(os.listdir('/proc/self/fd')),before)
    def test_renamed_external_target_is_observed_on_the_next_walk(self):
        link=self.root/'external';link.symlink_to(self.external,target_is_directory=True)
        self.assertEqual(walk_bases(self.root),[str(self.root),str(self.external)])
        link.unlink();other=self.folder/'other';other.mkdir();link.symlink_to(other,target_is_directory=True)
        self.assertEqual(walk_bases(self.root),[str(self.root),str(other)])


if __name__=='__main__':unittest.main()
