import importlib.util, subprocess, tempfile, unittest, struct
from types import SimpleNamespace
from pathlib import Path
p=Path(__file__).resolve().parents[1]/'wsl/arm64-experiment.py'
spec=importlib.util.spec_from_file_location('arm64_experiment',p); module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
class Arm64ProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
    def compile(self,body):
        source=self.root/'probe.S'; output=self.root/'probe'
        source.write_text('.text\n.globl _main\n.p2align 2\n_main:\n'+body+'\n')
        subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-Wl,-e,_main',str(source),'-o',str(output)],check=True)
        return output
    def test_arithmetic_and_main_return(self):
        binary=self.compile('mov x0, #6\nmov x1, #7\nmul x0, x0, x1\nret')
        self.assertEqual(module.run_image(binary)['exitCode'],42)
    def test_darwin_write_and_exit(self):
        binary=self.compile('mov x0, #1\nadr x1, message\nmov x2, #12\nmov x16, #4\nsvc #0x80\nmov x0, #7\nmov x16, #1\nsvc #0x80\nmessage:\n.ascii "hello arm64\\n"')
        result=module.run_image(binary)
        self.assertEqual(result['stdout'],'hello arm64\n'); self.assertEqual(result['exitCode'],7)
    def test_bad_fd_sets_darwin_error_result(self):
        binary=self.compile('mov x0, #9\nmov x2, #0\nmov x16, #4\nsvc #0x80\nb.cc success\nret\nsuccess:\nmov x0, #99\nret')
        self.assertEqual(module.run_image(binary)['exitCode'],9)
    def test_unsupported_syscall_is_explicit(self):
        binary=self.compile('mov x16, #999\nsvc #0x80\nret')
        with self.assertRaisesRegex(ValueError,'Unsupported Darwin syscall 999'): module.run_image(binary)
    def test_runaway_probe_has_instruction_budget(self):
        binary=self.compile('b _main')
        with self.assertRaisesRegex(ValueError,'budget'): module.run_image(binary,instructions=20)
    def test_real_xcode_is_not_claimed_supported(self):
        binary=Path('/root/macrun-apps/Xcode27_2/Xcode.app/Contents/MacOS/Xcode')
        if not binary.exists(): self.skipTest('Xcode bundle not installed')
        with self.assertRaisesRegex(ValueError,'Dynamic imports require'): module.run_image(binary)
    def test_dynamic_arm64_library_binding_and_rebasing(self):
        library=self.root/'library.S'
        library.write_text('''.text
.globl dyld_stub_binder
dyld_stub_binder:
    brk #0
.globl _probe_write
_probe_write:
    mov x0, #1
    adrp x1, message_pointer@PAGE
    ldr x1, [x1, message_pointer@PAGEOFF]
    mov x2, #14
    mov x16, #4
    svc #0x80
    ret
.data
.p2align 3
message_pointer:
    .quad message
message:
    .ascii "dynamic arm64\\n"
''')
        dylib=self.root/'libProbe.dylib'
        subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-dynamiclib','-Wl,-install_name,@rpath/libProbe.dylib',str(library),'-o',str(dylib)],check=True)
        caller=self.root/'caller.S'; caller.write_text('''.text
.globl _main
_main:
    stp x29, x30, [sp, #-16]!
    bl _probe_write
    ldp x29, x30, [sp], #16
    mov x0, #0
    ret
''')
        binary=self.root/'dynamic-probe'
        subprocess.run(['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-Wl,-e,_main','-Wl,-rpath,@loader_path',str(caller),str(dylib),'-o',str(binary)],check=True)
        result=module.run_image(binary,library_root=self.root)
        self.assertEqual(result['stdout'],'dynamic arm64\n'); self.assertEqual(result['exitCode'],0)
        self.assertEqual(result['libraries'],[str(dylib)])
        dylib.unlink()
        with self.assertRaisesRegex(ValueError,'ARM64 runtime library unavailable'): module.run_image(binary,library_root=self.root)
    def test_modern_chained_pointer_binding_and_rebasing(self):
        from arm64_dyld import chained_fixups
        base=0x200000000; target=0x300000100
        blob=struct.pack('<7I',0,28,60,64,1,1,0)+struct.pack('<II',1,8)+struct.pack('<IHHQIH',24,4096,6,0,0,1)+struct.pack('<H',0)+struct.pack('<I',1)+b'_target\0'
        image=SimpleNamespace(data=blob,chains=(0,len(blob)),segments=[(0,4096,0,0,3)],slide=base,dependencies=[SimpleNamespace(exports={'_target':target})],path=Path('fixture'),exports={})
        image.address=lambda segment,offset:base+offset
        machine=module.Uc(module.UC_ARCH_ARM64,module.UC_MODE_ARM); machine.mem_map(base,4096)
        machine.mem_write(base,struct.pack('<QQ',0x88|(2<<51),(1<<63)|(3<<24)))
        chained_fixups(machine,image,[image],image)
        self.assertEqual(struct.unpack('<QQ',bytes(machine.mem_read(base,16))),(base+0x88,target+3))
    def test_chained_pointer_bad_ordinal_rejected(self):
        from arm64_dyld import chained_fixups
        base=0x200000000
        blob=struct.pack('<7I',0,28,60,64,1,1,0)+struct.pack('<II',1,8)+struct.pack('<IHHQIH',24,4096,6,0,0,1)+struct.pack('<H',0)+struct.pack('<I',1)+b'_target\0'
        image=SimpleNamespace(data=blob,chains=(0,len(blob)),segments=[(0,4096,0,0,3)],slide=base,dependencies=[],path=Path('fixture'),exports={})
        image.address=lambda segment,offset:base+offset
        machine=module.Uc(module.UC_ARCH_ARM64,module.UC_MODE_ARM); machine.mem_map(base,4096)
        machine.mem_write(base,struct.pack('<Q',(1<<63)|3))
        with self.assertRaisesRegex(ValueError,'ordinal exceeds'): chained_fixups(machine,image,[image],image)
    def test_arm64e_authenticated_and_plain_chains_for_all_user_formats(self):
        from arm64_dyld import chained_fixups
        for pointer_format in (1,9,12):
            with self.subTest(pointer_format=pointer_format):
                base=0x200000000; target=0x300000100
                blob=struct.pack('<7I',0,28,60,64,1,1,0)+struct.pack('<II',1,8)+struct.pack('<IHHQIH',24,4096,pointer_format,0,0,1)+struct.pack('<H',0)+struct.pack('<I',1)+b'_target\0'
                image=SimpleNamespace(data=blob,chains=(0,len(blob)),segments=[(0,4096,0,0,3)],slide=base,
                    dependencies=[SimpleNamespace(exports={'_target':target})],path=Path('fixture'),exports={},unsigned_auth=True)
                image.address=lambda segment,offset:base+offset
                machine=module.Uc(module.UC_ARCH_ARM64,module.UC_MODE_ARM); machine.mem_map(base,4096)
                pointers=[(1<<63)|(1<<51)|0x88, # authenticated rebase
                          (1<<63)|(1<<62)|(1<<51)|(0x1234<<32), # authenticated bind with diversity
                          (1<<62)|(1<<51)|(((1<<19)-3)<<32), # plain bind with signed -3 addend
                          0xa8] # plain rebase
                machine.mem_write(base,struct.pack('<4Q',*pointers))
                chained_fixups(machine,image,[image],image)
                self.assertEqual(struct.unpack('<4Q',bytes(machine.mem_read(base,32))),(base+0x88,target,target-3,base+0xa8))
                image.unsigned_auth=False
                with self.assertRaisesRegex(ValueError,'explicit unsigned'): chained_fixups(machine,image,[image],image)
# Nested helper apps and ordered library roots; written by Claude 3 against the real DeviceHub failure.
CLANG=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld']
LIB='''.text
.globl dyld_stub_binder
dyld_stub_binder:
    brk #0
.globl _value
_value:
    mov x0, #42
    ret
'''
MAIN='''.text
.globl _main
_main:
    stp x29, x30, [sp, #-16]!
    bl _value
    ldp x29, x30, [sp], #16
    ret
'''
class NestedAppRoot(unittest.TestCase):
    def build(self,root,library_dir,rpath):
        library_dir.mkdir(parents=True,exist_ok=True); (root/'lib.S').write_text(LIB); (root/'main.S').write_text(MAIN)
        dylib=library_dir/'libProbe.dylib'
        subprocess.run(CLANG+['-dynamiclib','-Wl,-install_name,@rpath/libProbe.dylib',str(root/'lib.S'),'-o',str(dylib)],check=True)
        macos=root/'Outer.app/Contents/Applications/Inner.app/Contents/MacOS'; macos.mkdir(parents=True)
        binary=macos/'Inner'
        subprocess.run(CLANG+['-Wl,-e,_main','-Wl,-rpath,'+rpath,str(root/'main.S'),str(dylib),'-o',str(binary)],check=True)
        return binary,dylib
    def test_nested_app_loads_container_framework(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); unrelated=root/'unrelated-library-root'; unrelated.mkdir()
            binary,dylib=self.build(root,root/'Outer.app/Contents/Frameworks','@loader_path/../../../../Frameworks')
            result=module.run_image(binary,library_root=unrelated)
            self.assertEqual(result['exitCode'],42); self.assertEqual(result['libraries'],[str(dylib.resolve())])
    def test_library_outside_outermost_app_is_still_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); unrelated=root/'unrelated-library-root'; unrelated.mkdir()
            binary,dylib=self.build(root,root/'Outside','@loader_path/../../../../../../Outside')
            with self.assertRaisesRegex(ValueError,'ARM64 runtime library unavailable: @rpath/libProbe.dylib'):
                module.run_image(binary,library_root=unrelated)
class MultipleLibraryRoots(unittest.TestCase):
    """Ordered library roots: /Library/Developer and /Library/Apple payloads live in different staging trees."""
    def library(self,root,value):
        target=root/'Library/Test'; target.mkdir(parents=True,exist_ok=True)
        source=target/'lib.S'; source.write_text(LIB.replace('#42','#%d'%value)); dylib=target/'libProbe.dylib'
        subprocess.run(CLANG+['-dynamiclib','-Wl,-install_name,/Library/Test/libProbe.dylib',str(source),'-o',str(dylib)],check=True)
        source.unlink(); return dylib
    def main_binary(self,root,dylib):
        (root/'main.S').write_text(MAIN); binary=root/'probe'
        subprocess.run(CLANG+['-Wl,-e,_main',str(root/'main.S'),str(dylib),'-o',str(binary)],check=True); return binary
    def test_absolute_install_name_found_in_second_root(self):
        with tempfile.TemporaryDirectory() as temp:
            t=Path(temp); first=t/'first'; first.mkdir(); second=t/'second'
            dylib=self.library(second,42); binary=self.main_binary(t,dylib)
            result=module.run_image(binary,library_root=[first,second])
            self.assertEqual(result['exitCode'],42); self.assertEqual(result['libraries'],[str(dylib.resolve())])
            with self.assertRaisesRegex(ValueError,'ARM64 runtime library unavailable: /Library/Test/libProbe.dylib'):
                module.run_image(binary,library_root=first)
    def test_first_root_wins(self):
        with tempfile.TemporaryDirectory() as temp:
            t=Path(temp); preferred=self.library(t/'first',41); self.library(t/'second',42)
            binary=self.main_binary(t,preferred)
            self.assertEqual(module.run_image(binary,library_root=[t/'first',t/'second'])['exitCode'],41)
            self.assertEqual(module.run_image(binary,library_root=[t/'second',t/'first'])['exitCode'],42)
if __name__=='__main__': unittest.main(verbosity=2)
