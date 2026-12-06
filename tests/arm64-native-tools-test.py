"""Native compiler routing (wsl/arm64_native_tools.py): which spawns are routed, the arguments they get, and that it is off by default."""
import os,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_native_tools as native

XCODE='/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer'
FRONTEND=XCODE+'/Toolchains/XcodeDefault.xctoolchain/usr/bin/swift-frontend'

class Routing(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory();self.swift=Path(self.dir.name)
        (self.swift/'usr'/'bin').mkdir(parents=True);tool=self.swift/'usr'/'bin'/'swift-frontend'
        tool.write_text('#!/bin/sh\n');tool.chmod(0o755)
        self.env=mock.patch.dict(os.environ,{'LUMENWING_NATIVE_SWIFT':str(self.swift)});self.env.start()
    def tearDown(self):self.env.stop();self.dir.cleanup()
    def test_off_by_default_changes_nothing(self):
        with mock.patch.dict(os.environ,{'LUMENWING_NATIVE_TOOLS':''}):
            self.assertFalse(native.run(SimpleNamespace(),SimpleNamespace(host_path=FRONTEND)))
    def test_only_xcode_toolchain_compilers_are_routed(self):
        self.assertEqual(native.native_for(FRONTEND),str(self.swift/'usr'/'bin'/'swift-frontend'))
        self.assertIsNone(native.native_for(XCODE+'/Toolchains/XcodeDefault.xctoolchain/usr/bin/ld'))
        self.assertIsNone(native.native_for('/usr/local/bin/swift-frontend'))
        os.chmod(self.swift/'usr'/'bin'/'swift-frontend',0o644)
        self.assertIsNone(native.native_for(FRONTEND)) # a missing or non-executable native tool keeps Apple's
    def test_frontend_gets_apples_resource_directory_once(self):
        args=native.arguments(FRONTEND,[FRONTEND,'-frontend','-c','a.swift'])
        self.assertEqual(args[:3],['-frontend','-c','a.swift'])
        self.assertEqual(args[-2:],['-resource-dir',XCODE+'/Toolchains/XcodeDefault.xctoolchain/usr/lib/swift'])
        given=native.arguments(FRONTEND,[FRONTEND,'-frontend','-resource-dir','/x'])
        self.assertEqual(given,['-frontend','-resource-dir','/x'])

    def test_apple_only_options_are_dropped_with_their_wrappers(self):
        args=native.arguments(FRONTEND,[FRONTEND,'-frontend','-Xcc','-Xclang','-Xcc','-clang-vendor-feature=+thisNoAlignAttr',
                                        '-Xcc','-DKEEP','-stack-check','-c','a.swift','-resource-dir','/r'])
        self.assertEqual(args,['-frontend','-Xcc','-DKEEP','-c','a.swift','-resource-dir','/r'])
        args=native.arguments(FRONTEND,[FRONTEND,'-frontend','-Xcc','-ivfsstatcache','-Xcc','/dd/x.sdkstatcache','-Xcc','-fstack-check',
                                        '-Xcc','-fno-odr-hash-protocols','-Xcc','-DKEEP','-resource-dir','/r'])
        self.assertEqual(args,['-frontend','-Xcc','-DKEEP','-resource-dir','/r']) # the value of -ivfsstatcache goes with it

    def test_pcm_jobs_lose_the_scanners_cpu_list_others_keep_theirs(self):
        cpu=['-Xcc','-target-abi','-Xcc','darwinpcs','-Xcc','-target-cpu','-Xcc','apple-m1','-Xcc','-target-feature','-Xcc','+v8.5a']
        args=native.arguments(FRONTEND,[FRONTEND,'-frontend','-emit-pcm',*cpu,'-resource-dir','/r'])
        self.assertEqual(args,['-frontend','-emit-pcm','-Xcc','-target-abi','-Xcc','darwinpcs','-resource-dir','/r'])
        args=native.arguments(FRONTEND,[FRONTEND,'-frontend','-c',*cpu,'-resource-dir','/r'])
        self.assertEqual(args,['-frontend','-c',*cpu,'-resource-dir','/r'])

if __name__=='__main__':unittest.main()
