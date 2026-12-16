"""Small synthetic archives and staged roots, independent of the user's Apple files."""
import gzip
import os
from hashlib import sha256
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import provision
import restore


class StageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.base, self.system, self.cryptex, self.tools = [
            self.root / name for name in ('base', 'system', 'cryptex', 'tools')]
        for path in (self.base, self.system, self.cryptex):
            path.mkdir()

    @staticmethod
    def write(file, data):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return len(data)

    def test_members(self):
        content = b'example bytes'
        archive = self.root/'input.zip'
        with zipfile.ZipFile(archive, 'w') as target:
            target.writestr('a.dmg',content)
        spec = dict(component='a.dmg', bytes=len(content), sha256=sha256(content).hexdigest())
        with zipfile.ZipFile(archive) as source:
            restore.extract(source, spec, self.root/'ok')
            with self.assertRaisesRegex(ValueError,'size'):
                restore.extract(source, dict(spec,bytes=0),self.root/'wrong-size')
            with self.assertRaisesRegex(ValueError,'Unexpected'):
                restore.extract(source, dict(spec,sha256='0'*64),self.root/'corrupt')
        self.assertEqual((self.root/'ok').read_bytes(),content)

    def test_system(self):
        version='System/Library/CoreServices/SystemVersion.plist'
        plist=plistlib.dumps(dict(ProductBuildVersion='26B123'))
        layout={version:self.write(self.system/version,plist),
                'System/Example':self.write(self.base/'System/Example',b'ABC'),
                'System/Link':'Example'}
        agent=dict(Program='/usr/libexec/testmanagerd',
                   MachServices={'com.apple.testmanagerd.control':True,'com.apple.testmanagerd':True})
        self.write(self.system/'System/Library/LaunchAgents/com.apple.testmanagerd.plist',plistlib.dumps(agent))
        for name in ['usr/libexec/testmanagerd','bin/sh','bin/bash','bin/zsh','usr/bin/env','usr/bin/arch','usr/bin/touch']:
            self.write(self.system/name,b'placeholder')
        self.write(self.root/'macos-layout.json.gz',gzip.compress(json.dumps(layout).encode()))
        self.write(self.cryptex/'System/Library/dyld/cache',b'foo')
        caches=[dict(name='cache',bytes=3,sha256=sha256(b'foo').hexdigest())]
        def stage(**options):
            provision.system_files(self.base,self.system,self.cryptex,self.tools,**options)
        with patch.object(provision,'HERE',self.root),patch.object(provision,'cache_files',return_value=caches):
            stage(check=True)
            self.assertFalse(self.tools.exists())
            self.write(self.cryptex/'System/Library/dyld/cache',b'bad')
            with self.assertRaisesRegex(ValueError,'Wrong dyld'):
                stage()
            self.write(self.cryptex/'System/Library/dyld/cache',b'foo')
            stage()
            self.assertEqual((self.tools/provision.OS.name/'System/Link').read_bytes(),b'ABC')
            with self.assertRaises(FileExistsError):
                stage()

    @unittest.skipUnless(os.environ.get('LUMENWING_TEST_PACKAGES')=='1',
                         'requires the installed Xcode 27.2 packages')
    def test_packages(self):
        # The source is read-only. The only destination is this test's temporary tree.
        provision.packages(self.tools)
        first=self.tools/'first-launch-27.2'
        self.assertTrue((first/'Library/Developer/CoreSimulator/Profiles').is_dir())
        self.assertFalse((first/'Library/Developer/PrivateFrameworks').exists())
        self.assertFalse((first/'Library/Preferences/com.apple.dt.Xcode.plist').exists())
        self.assertTrue((first/'System/Library/CoreServices/CoreTypes.bundle').is_dir())
        self.assertTrue((self.tools/'xcode-system-resources-27.2/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/CoreSimulator').is_file())
        mobile=self.tools/'mobiledevice-27.2/root/System/Library/PrivateFrameworks/MobileDevice.framework/Versions/A/MobileDevice'
        self.assertTrue(mobile.resolve(strict=True).is_relative_to(self.tools))
        before=sha256(mobile.read_bytes()).digest()
        with self.assertRaises(FileExistsError):
            provision.packages(self.tools)
        self.assertEqual(before,sha256(mobile.read_bytes()).digest())

    def test_native_tampering(self):
        payload=b'local-test'
        name='linux/dynarmic-unicorn/libunicorn.so.2'
        self.write(self.root/'native-27.2.json',json.dumps({name:sha256(payload).hexdigest()}).encode())
        dest=self.tools/'native'
        with patch.object(provision,'HERE',self.root):
            self.write(self.base/name,b'incorrect')
            with self.assertRaisesRegex(ValueError,'checksum'):
                provision.stage_native(self.base,dest)
            self.assertFalse(dest.exists())
            self.write(self.base/name,payload)
            provision.stage_native(self.base,dest)
            provision.stage_native(self.base,dest)
            extra='linux/fallback/libunicorn.so.2'
            self.write(self.base/extra,payload)
            self.write(self.root/'native-27.2.json',json.dumps({
                name:sha256(payload).hexdigest(),extra:sha256(payload).hexdigest()}).encode())
            provision.stage_native(self.base,dest)
            self.assertEqual((dest/'fallback/libunicorn.so.2').read_bytes(),payload)
            installed=dest/'dynarmic-unicorn/libunicorn.so.2'
            installed.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Existing'):
                provision.stage_native(self.base,dest)
            self.assertEqual(installed.read_bytes(),b'changed')


if __name__=='__main__':
    unittest.main()
