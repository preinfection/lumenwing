#!/usr/bin/env python3
import importlib.util, plistlib, struct, tempfile, unittest
from pathlib import Path
p=Path(__file__).resolve().parents[1]/'wsl/xcode-audit.py'
spec=importlib.util.spec_from_file_location('xcode_audit',p)
mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

def command(kind,name,base=24):
    value=name.encode()+b'\0'; size=(base+len(value)+7)//8*8
    return struct.pack('<III',kind,size,base)+bytes(base-12)+value+bytes(size-base-len(value))
def binary(libs=(),rpaths=(),cpu=0x1000007):
    commands=[command(0x80000018 if weak else 0xc,name) for name,weak in libs]
    commands += [command(0x8000001c,r,12) for r in rpaths]
    commands += [struct.pack('<6I',0x32,24,1,0x000d0000,0,0)]
    body=b''.join(commands)
    return struct.pack('<8I',0xfeedfacf,cpu,3,2,len(commands),len(body),0,0)+body

class XcodeAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.app=self.root/'Xcode.app'; self.layer=self.root/'darling'
        (self.app/'Contents/MacOS').mkdir(parents=True)
        (self.app/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleExecutable='Xcode',CFBundleIdentifier='com.apple.dt.Xcode',CFBundleShortVersionString='fixture')))
    def write(self,relative,data):
        path=self.app/relative; path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(data); return path
    def test_thin_loads_and_weak_dependencies(self):
        file=self.write('Contents/MacOS/Xcode',binary([('/System/Foo',False),('/System/Optional',True)],['@executable_path/../SharedFrameworks']))
        image=mod.read_macho(file)[0]
        self.assertEqual(image['arch'],'x86_64'); self.assertEqual(image['minOS'],'13.0.0')
        self.assertFalse(image['libraries'][0]['weak']); self.assertTrue(image['libraries'][1]['weak'])
    def test_rpath_resolves_only_exact_relative_library(self):
        self.write('Contents/MacOS/Xcode',binary([('@rpath/Foo.framework/Foo',False)],['@executable_path/../SharedFrameworks']))
        self.write('Contents/SharedFrameworks/Foo.framework/Foo',binary())
        result=mod.audit(self.app,self.layer)
        self.assertEqual(result['dependencyGaps'],[])
        self.assertEqual(result['summary']['runtimeStatus'],'not-tested')
    def test_missing_main_library_is_reported_with_requester(self):
        self.write('Contents/MacOS/Xcode',binary([('/System/Library/PrivateFrameworks/Test.framework/Test',False)]))
        result=mod.audit(self.app,self.layer)
        self.assertEqual(result['dependencyGaps'][0]['state'],'missing-system')
        self.assertEqual(result['dependencyGaps'][0]['requiredBy'],['Contents/MacOS/Xcode'])
    def test_file_presence_does_not_claim_implementation(self):
        target=self.layer/'System/Test'; target.parent.mkdir(parents=True); target.write_bytes(binary())
        self.write('Contents/MacOS/Xcode',binary([('/System/Test',False)]))
        result=mod.audit(self.app,self.layer)
        self.assertEqual(result['binaries'][0]['dependencies'][0]['state'],'system-present-untested')
        self.assertEqual(result['summary']['symbolStatus'],'not-tested')
    def test_existing_x86_library_cannot_satisfy_arm_import(self):
        target=self.layer/'System/Test'; target.parent.mkdir(parents=True); target.write_bytes(binary())
        self.write('Contents/MacOS/Xcode',binary([('/System/Test',False)],cpu=0x100000c))
        result=mod.audit(self.app,self.layer)
        self.assertEqual(result['dependencyGaps'][0]['state'],'architecture-mismatch')
    def test_arm_helper_does_not_block_x86_main(self):
        self.write('Contents/MacOS/Xcode',binary())
        self.write('Contents/Developer/Toolchains/test/arm-helper',binary(cpu=0x100000c))
        result=mod.audit(self.app,self.layer)
        self.assertFalse(result['architectureBlocker']); self.assertEqual(result['summary']['binaryCount'],2)
    def test_arm_main_is_an_architecture_blocker(self):
        self.write('Contents/MacOS/Xcode',binary([('/System/AppleSiliconFramework',False)],cpu=0x100000c))
        result=mod.audit(self.app,self.layer)
        self.assertTrue(result['architectureBlocker'])
        self.assertEqual(result['inspectionArchitecture'],'arm64')
        self.assertEqual(result['dependencyGaps'][0]['path'],'/System/AppleSiliconFramework')
    def test_truncated_command_rejected(self):
        p=self.write('bad',binary([('/System/Test',False)])[:-1])
        with self.assertRaises(ValueError): mod.read_macho(p)
    def test_java_is_not_a_fat_macho(self):
        p=self.write('java',bytes.fromhex('cafebabe00000034')+bytes(100))
        self.assertIsNone(mod.read_macho(p))
    def test_fat_architectures(self):
        a,b=binary(),binary(cpu=0x100000c); offset=4096
        header=struct.pack('>II',0xcafebabe,2)+struct.pack('>5I',0x1000007,3,offset,len(a),12)+struct.pack('>5I',0x100000c,0,offset*2,len(b),12)
        p=self.write('fat',header+bytes(offset-len(header))+a+bytes(offset-len(a))+b)
        self.assertEqual([s['arch'] for s in mod.read_macho(p)],['x86_64','arm64'])

if __name__=='__main__': unittest.main(verbosity=2)
