"""Compiled Mach-O fixtures exercise guest calls, not invented Xcode features."""
import importlib.util,struct,subprocess,tempfile,unittest
from types import SimpleNamespace
from pathlib import Path
spec=importlib.util.spec_from_file_location('experiment',Path(__file__).resolve().parents[1]/'wsl/arm64-experiment.py')
module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)

class BridgeTests(unittest.TestCase):
    def test_find_unwind_sections_does_not_slide_a_disk_image_twice(self):
        """r49 died here: a disk image's section records already hold slid addresses, and real objc_addExceptionHandler read the doubled one. Cached images have slide 0, so their test could not show it."""
        import sys
        sys.path[:0]=['/root/macrun-tools/arm64-deps',str(Path(__file__).resolve().parents[1]/'wsl')]
        from arm64_cache_bridge import CacheBridge
        slide=0x5380000000
        image=SimpleNamespace(slide=slide,segments=[(0,0x4000,0,0x4000,5)],sections=[('__text',slide+0x1000,0x100,0),('__unwind_info',slide+0x38e50,0x948,0),('__eh_frame',slide+0x39798,0x3a8,0)])
        written={}
        bridge=SimpleNamespace(loader=SimpleNamespace(image_containing=lambda address:image),write=lambda address,data:written.update({address:data}),image_header=CacheBridge.image_header)
        self.assertEqual(CacheBridge.dyld_api(bridge,'__dyld_find_unwind_sections',slide+0x1234,0x7000,0,None),1)
        self.assertEqual(struct.unpack('<5Q',written[0x7000]),(slide,slide+0x39798,0x3a8,slide+0x38e50,0x948))
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.counter=0
    def build(self,source,extension='c',libraries=(),dylib=None,install_name=None,extra=(),target='arm64'):
        self.counter+=1; path=self.root/f'fixture{self.counter}.{extension}'; path.write_text(source)
        output=self.root/(dylib or f'fixture{self.counter}')
        command=['clang-15','-target',target+'-apple-macos11','-nostdlib','-fuse-ld=lld','-O0']
        if dylib: command+=['-dynamiclib','-Wl,-install_name,'+(install_name or '@rpath/'+dylib)]
        else: command+=['-Wl,-e,_main','-Wl,-rpath,@loader_path']
        command+=[str(path),*[str(p) for p in libraries],*extra,'-o',str(output)]
        completed=subprocess.run(command,capture_output=True,text=True)
        if completed.returncode: raise RuntimeError('Fixture compilation failed:\n'+completed.stderr)
        return output
    def runtime(self,group,names):
        from arm64_bridge import CORE_LIBRARIES
        name=next(path for path,value in CORE_LIBRARIES.items() if value==group)
        symbols=[*names,*(['dyld_stub_binder'] if group=='system' else [])]
        source='.text\n'+''.join(f'.globl {symbol}\n{symbol}:\n ret\n' for symbol in symbols)
        return self.build(source,'S',dylib=group+'.dylib',install_name=name)
    def run_guest(self,binary,**kwargs):
        return module.run_image(binary,library_root=self.root,host_bridge=True,**kwargs)
    def test_argc_argv_and_environment_are_passed_to_guest(self):
        runtime=self.runtime('system',['_getenv'])
        binary=self.build('''extern char *getenv(const char *);
int main(int argc, const char **argv) {
    const char *value=getenv("LUMENWING_TEST");
    if(argc!=3 || argv[3]!=0 || argv[1][0]!='a' || argv[2][0]!='b') return 90;
    if(!value || value[0]!='o' || value[1]!='k' || value[2]!=0) return 91;
    if(getenv("UNSET_TEST")!=0) return 92;
    return 42;
}''',libraries=[runtime])
        result=self.run_guest(binary,arguments=['alpha','beta'],environment={'LUMENWING_TEST':'ok'})
        self.assertEqual(result['exitCode'],42)
    def test_instruction_budget_accumulates_across_host_calls(self):
        runtime=self.runtime('system',['_getenv'])
        binary=self.build('extern char *getenv(const char *);int main(void){for(;;)getenv("x");}',libraries=[runtime])
        with self.assertRaisesRegex(module.ExecutionBlocked,'budget') as caught:
            self.run_guest(binary,instructions=100)
        result=caught.exception.result
        self.assertEqual(result['instructions'],100)
        self.assertGreater(len(result['hostCalls']),1); self.assertLess(len(result['hostCalls']),20)
    def test_quiet_calls_are_counted_but_failures_are_retained(self):
        from arm64_bridge import HostBridge
        machine=module.Uc(module.UC_ARCH_ARM64,module.UC_MODE_ARM)
        bridge=HostBridge(machine,{1:bytearray(),2:bytearray()})
        bridge.quiet_calls=frozenset(['_getenv'])
        pointer=bridge.alloc(b'UNSET\0'); entry=bridge.exports['system']['_getenv']
        for _ in range(5000):
            machine.reg_write(module.UC_ARM64_REG_X0,pointer)
            self.assertTrue(bridge.handle(entry))
        self.assertEqual(bridge.quiet_counts,{'_getenv':5000}); self.assertEqual(bridge.events,[])
        machine.reg_write(module.UC_ARM64_REG_X0,0)
        with self.assertRaisesRegex(ValueError,'NULL C string'): bridge.handle(entry)
        self.assertEqual(bridge.quiet_counts,{'_getenv':5000})
        self.assertEqual(len(bridge.events),1); self.assertIn('blocked',bridge.events[0])
    def test_cached_v2_tls_descriptor_offsets_initial_content_and_identity(self):
        from arm64_bridge import HostBridge
        machine=module.Uc(module.UC_ARCH_ARM64,module.UC_MODE_ARM)
        bridge=HostBridge(machine,{1:bytearray(),2:bytearray()}); machine.mem_map(0x200000,4096)
        descriptor=0x200100; template=0x200200
        machine.mem_write(template,struct.pack('<QQ',41,0))
        for index,offset in enumerate((0,8)):
            position=descriptor+index*24
            machine.mem_write(position,struct.pack('<QIIiI',0x9008,126,offset,template-position-16,16))
        image=SimpleNamespace(path='cached-probe',cache=SimpleNamespace(new_format_tlvs=True,lookup=lambda lib,symbol:0x9000),
            sections=[('__thread_vars',descriptor,48,0x13),('__thread_data',template,16,0x11)])
        bridge.register_tls(image)
        first=bridge.invoke('__tlv_bootstrap',descriptor,0,0,{})
        second=bridge.invoke('__tlv_bootstrap',descriptor+24,0,0,{})
        self.assertEqual(second,first+8); self.assertEqual(struct.unpack('<QQ',bridge.read(first,16)),(41,0))
        machine.mem_write(first,struct.pack('<Q',42)); bridge.register_tls(image)
        self.assertEqual(bridge.invoke('__tlv_bootstrap',descriptor,0,0,{}),first)
        self.assertEqual(struct.unpack('<Q',bridge.read(first,8))[0],42)
        from unicorn.arm64_const import UC_ARM64_REG_TPIDRRO_EL0
        machine.reg_write(UC_ARM64_REG_TPIDRRO_EL0,0x100001187003)
        other=bridge.invoke('__tlv_bootstrap',descriptor,0,0,{})
        self.assertNotEqual(other,first)
        self.assertEqual(struct.unpack('<QQ',bridge.read(other,16)),(41,0))
        self.assertEqual(struct.unpack('<Q',bridge.read(first,8))[0],42)
        self.assertEqual(bridge.tls_registrations[0]['sourceFormat'],'cache-v2')
    def test_dlopen_dlsym_executes_real_arm64_dylib(self):
        runtime=self.runtime('system',['_dlopen','_dlsym'])
        self.build('int answer(void) { return 42; }',dylib='libAnswer.dylib')
        binary=self.build('''extern void *dlopen(const char *,int); extern void *dlsym(void *,const char *);
int main(void) { void *h=dlopen("@rpath/libAnswer.dylib",2);
    if(!h) return 90; int (*f)(void)=dlsym(h,"answer"); if(!f) return 91; return f(); }
''',libraries=[runtime])
        result=self.run_guest(binary)
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(result['libraries'],[str(self.root/'libAnswer.dylib')])
    def test_missing_library_reports_real_error_and_dlerror_clears(self):
        runtime=self.runtime('system',['_dlopen','_dlerror'])
        binary=self.build('''extern void *dlopen(const char *,int); extern char *dlerror(void);
int main(void) { if(dlopen("@rpath/Missing.dylib",1)) return 90;
    char *e=dlerror(); if(!e || e[0]!='L') return 91; if(dlerror()) return 92; return 42; }
''',libraries=[runtime])
        self.assertEqual(self.run_guest(binary)['exitCode'],42)
    def test_cfconstantstring_utf16_is_converted_to_utf8(self):
        objc=self.runtime('objc',['_objc_msgSend']); cf=self.runtime('corefoundation',['___CFConstantStringClassReference'])
        text='你好🚀'; utf16=text.encode('utf-16le'); utf8=text.encode('utf8')
        source=''' .text
.globl _main
_main:
 stp x29,x30,[sp,#-16]!
 adrp x0, constant@PAGE
 add x0,x0,constant@PAGEOFF
 adrp x1, selector@PAGE
 add x1,x1,selector@PAGEOFF
 bl _objc_msgSend
 mov x1,x0
 mov x0,#1
 mov x2,#'''+str(len(utf8))+'''
 mov x16,#4
 svc #0x80
 ldp x29,x30,[sp],#16
 mov x0,#0
 ret
.section __DATA,__const
.p2align 3
constant:
 .quad ___CFConstantStringClassReference,0x7d0,characters,'''+str(len(utf16)//2)+'''
characters:
 .byte '''+','.join(str(byte) for byte in utf16)+'''
selector:
 .asciz "UTF8String"
'''
        system=self.runtime('system',[])
        result=self.run_guest(self.build(source,'S',[objc,cf,system]))
        self.assertEqual(result['stdout'],text); self.assertEqual(result['exitCode'],0)
    def test_guest_objc_inheritance_category_and_method_execution(self):
        objc=self.runtime('objc',['_objc_msgSend','__objc_empty_cache'])
        binary=self.build('''__attribute__((objc_root_class)) @interface Probe
+ (long)answer;
@end
@implementation Probe
+ (long)answer { return 40; }
@end
@interface Child : Probe @end
@implementation Child @end
@interface Child (Extra)
+ (long)extra;
@end
@implementation Child (Extra)
+ (long)extra { return [self answer]+2; }
@end
int main(void) { return (int)[Child extra]; }
''','m',[objc,self.runtime('system',[])])
        result=self.run_guest(binary)
        self.assertEqual(result['exitCode'],42)
        self.assertTrue(any('Child(Extra)' in item['categories'] for item in result['objcRegistrations']))
        # With the native Obj-C thunks on (default since 2026-11-19), guest IMPs run without passing through the Python hostCalls log.
        if __import__('os').environ.get('LUMENWING_OBJC_THUNKS')=='0': self.assertTrue(any('guestIMP' in call for call in result['hostCalls']))
    def test_unimplemented_appkit_call_retains_failure_trace(self):
        appkit=self.runtime('appkit',['_NSApplicationMain'])
        binary=self.build('extern int NSApplicationMain(int,const char **); int main(int c,const char **v){return NSApplicationMain(c,v);}',libraries=[appkit,self.runtime('system',[])])
        with self.assertRaisesRegex(module.ExecutionBlocked,'not implemented: _NSApplicationMain') as caught: self.run_guest(binary)
        result=caught.exception.result
        self.assertEqual(result['status'],'blocked'); self.assertIsNone(result['exitCode'])
        self.assertGreater(result['instructions'],0); self.assertEqual(result['hostCalls'][-1]['symbol'],'_NSApplicationMain')
    def test_tls_initial_value_zerofill_and_persistent_writes(self):
        system=self.runtime('system',['__tlv_bootstrap'])
        binary=self.build('''__thread int number=41; __thread int initially_zero;
int main(void) { if(initially_zero!=0 || number!=41) return 90;
    ++number; initially_zero=number; return initially_zero; }
''',libraries=[system])
        result=self.run_guest(binary)
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(result['tlsRegistrations'][0]['descriptors'],2)
    def test_weak_library_with_wrong_cpu_is_absent_and_recorded(self):
        optional=self.build('int optional(void){return 99;}',dylib='libOptional.dylib')
        system=self.runtime('system',[])
        binary=self.build('extern int optional(void) __attribute__((weak_import)); int main(void){return optional?optional():42;}',
                          libraries=[system],extra=['-Wl,-weak_library,'+str(optional)])
        self.build('int optional(void){return 99;}',dylib='libOptional.dylib',target='x86_64')
        result=self.run_guest(binary)
        self.assertEqual(result['exitCode'],42)
        self.assertIn('ARM64 library slice unavailable',result['unavailableWeakLibraries'][0]['reason'])
    def test_universal_library_selects_arm64_slice(self):
        arm=self.build('int answer(void){return 42;}',dylib='libAnswer.dylib').read_bytes()
        intel=self.build('int answer(void){return 99;}',dylib='libAnswer.dylib',target='x86_64').read_bytes()
        first=16384; second=(first+len(intel)+16383)&~16383
        header=struct.pack('>II',0xcafebabe,2)+struct.pack('>IIIII',0x1000007,3,first,len(intel),14)+struct.pack('>IIIII',0x100000c,0,second,len(arm),14)
        library=self.root/'libAnswer.dylib'; library.write_bytes(header+bytes(first-len(header))+intel+bytes(second-first-len(intel))+arm)
        system=self.runtime('system',['_dlopen','_dlsym'])
        binary=self.build('''extern void *dlopen(const char *,int); extern void *dlsym(void *,const char *);
int main(void){void *h=dlopen("@rpath/libAnswer.dylib",1); if(!h)return 90;
int (*f)(void)=dlsym(h,"answer"); return f?f():91;}''',libraries=[system])
        self.assertEqual(self.run_guest(binary)['exitCode'],42)
    def test_weak_parent_does_not_hide_missing_required_descendant(self):
        system=self.runtime('system',[])
        required=self.build('int required(void){return 40;}',dylib='libRequired.dylib')
        optional=self.build('extern int required(void); int optional(void){return required()+2;}',
                            dylib='libOptional.dylib',libraries=[required,system],extra=['-Wl,-rpath,@loader_path'])
        binary=self.build('extern int optional(void) __attribute__((weak_import)); int main(void){return optional?optional():99;}',
                          libraries=[system],extra=['-Wl,-weak_library,'+str(optional)])
        self.build('int required(void){return 40;}',dylib='libRequired.dylib',target='x86_64')
        with self.assertRaisesRegex(module.ExecutionBlocked,'ARM64 library slice unavailable'): self.run_guest(binary)
    def test_objc_superclass_in_another_dylib_is_fixed_before_registration(self):
        objc=self.runtime('objc',['_objc_msgSend','__objc_empty_cache']); system=self.runtime('system',[])
        parent=self.build('''__attribute__((objc_root_class)) @interface Parent
+ (long)answer;
@end
@implementation Parent
+ (long)answer { return 40; }
@end
''','m',[objc,system],dylib='libParent.dylib')
        binary=self.build('''__attribute__((objc_root_class)) @interface Parent
+ (long)answer;
@end
@interface Child : Parent
+ (long)extra;
@end
@implementation Child
+ (long)extra { return [self answer]+2; }
@end
int main(void) { return (int)[Child extra]; }
''','m',[objc,system,parent])
        self.assertEqual(self.run_guest(binary)['exitCode'],42)
    def test_objc_nil_dispatch_clears_integer_and_float_return_registers(self):
        objc=self.runtime('objc',['_objc_msgSend']); system=self.runtime('system',[])
        binary=self.build('''.text
.globl _main
_main:
 stp x29,x30,[sp,#-16]!
 mov x0,#0
 adrp x1,selector@PAGE
 add x1,x1,selector@PAGEOFF
 fmov d0,#1.0
 bl _objc_msgSend
 cbnz x1,failed
 fcmp d0,#0.0
 b.ne failed
 mov x0,#42
 b done
failed:
 mov x0,#90
done:
 ldp x29,x30,[sp],#16
 ret
.cstring
selector:
 .asciz "doubleValue"
''','S',[objc,system])
        self.assertEqual(self.run_guest(binary)['exitCode'],42)
    def test_dlopen_runs_real_constructor_before_returning(self):
        runtime=self.runtime('system',['_dlopen','_dlsym'])
        self.build('int value; __attribute__((constructor)) void init(void){value=42;} int answer(void){return value;}',dylib='libInit.dylib')
        binary=self.build('''extern void *dlopen(const char *,int); extern void *dlsym(void *,const char *);
int main(void){void *h=dlopen("@rpath/libInit.dylib",1); if(!h)return 90;
int (*answer)(void)=dlsym(h,"answer"); return answer?answer():91;}''',libraries=[runtime])
        result=self.run_guest(binary); self.assertEqual(result['exitCode'],42)
        self.assertTrue(any(c['status']=='completed' and 'libInit.dylib' in c['label'] for c in result['guestCallbacks']))
    def test_dlopen_constructor_can_load_another_initialized_library(self):
        runtime=self.runtime('system',['_dlopen','_dlsym'])
        self.build('int value; __attribute__((constructor)) void init(void){value=41;} int answer(void){return value;}',dylib='libInner.dylib')
        self.build('''extern void *dlopen(const char *,int); extern void *dlsym(void *,const char *);
int value; __attribute__((constructor)) void init(void){
 void *h=dlopen("@rpath/libInner.dylib",1); int (*answer)(void)=dlsym(h,"answer");
 if(answer)value=answer()+1;
} int answer(void){return value;}''',dylib='libOuter.dylib',libraries=[runtime],extra=['-Wl,-rpath,@loader_path'])
        binary=self.build('''extern void *dlopen(const char *,int); extern void *dlsym(void *,const char *);
int main(void){void *h=dlopen("@rpath/libOuter.dylib",1); int (*answer)(void)=dlsym(h,"answer");return answer?answer():90;}
''',libraries=[runtime])
        result=self.run_guest(binary); self.assertEqual(result['exitCode'],42)
        callbacks=result['guestCallbacks']; self.assertEqual(len(callbacks),2)
        self.assertTrue(all(c['status']=='completed' for c in callbacks))
    def test_whole_library_reexports_bind_to_the_original_implementation(self):
        implementation=self.build('int answer(void){return 42;}',dylib='libImplementation.dylib')
        facade=self.build('int unused(void){return 1;}',dylib='libFacade.dylib',extra=['-Wl,-reexport_library,'+str(implementation),'-Wl,-rpath,@loader_path'])
        binary=self.build('extern int answer(void); int main(void){return answer();}',libraries=[facade,self.runtime('system',[])],extra=['-L'+str(self.root)])
        self.assertEqual(self.run_guest(binary)['exitCode'],42)
    def test_export_resolver_runs_once_and_preserves_function_arguments(self):
        library=self.build(''' .text
.globl _answer
.symbol_resolver _answer
_answer:
 adrp x8,count@PAGE
 ldr w9,[x8,count@PAGEOFF]
 add w9,w9,#1
 str w9,[x8,count@PAGEOFF]
 adr x0,implementation
 ret
implementation:
.globl _implementation
_implementation:
 add x0,x0,#2
 ret
.globl _calls
_calls:
 adrp x8,count@PAGE
 ldr w0,[x8,count@PAGEOFF]
 ret
.data
.p2align 2
count: .long 0
''','S',dylib='libResolved.dylib')
        # ld64.lld 15 accepts .symbol_resolver but drops its export flag.
        # Supply a real STUB_AND_RESOLVER export table around the compiled code.
        from arm64_dyld import Image
        parsed=Image(library,0)
        resolver=parsed.export_trie.get('_answer')['address']; stub=parsed.export_trie.get('_implementation')['address']
        calls=parsed.export_trie.get('_calls')['address']; parsed.close()
        def leb(value):
            result=bytearray()
            while value>=128: result.append((value&127)|128); value>>=7
            result.append(value); return bytes(result)
        leaves=[leb(1+len(leb(stub))+len(leb(resolver)))+b'\x10'+leb(stub)+leb(resolver)+b'\0',
                leb(1+len(leb(calls)))+b'\0'+leb(calls)+b'\0']
        edges=[b'_answer\0',b'_calls\0']; root_size=2+sum(len(e)+1 for e in edges)
        trie=b'\0\2'; position=root_size
        for edge,leaf in zip(edges,leaves): trie+=edge+leb(position); position+=len(leaf)
        trie+=b''.join(leaves)
        data=bytearray(library.read_bytes()); export_offset=(len(data)+15)&~15
        data.extend(bytes(export_offset-len(data))+trie); position=32
        for _ in range(struct.unpack_from('<I',data,16)[0]):
            command,size=struct.unpack_from('<II',data,position)
            if command in (0x22,0x80000022): struct.pack_into('<II',data,position+40,export_offset,len(trie))
            elif command==0x80000033: struct.pack_into('<II',data,position+8,export_offset,len(trie))
            elif command==0x19 and data[position+8:position+24].split(b'\0')[0]==b'__LINKEDIT':
                start=struct.unpack_from('<Q',data,position+40)[0]
                struct.pack_into('<Q',data,position+48,len(data)-start)
                struct.pack_into('<Q',data,position+32,(len(data)-start+4095)&~4095)
            position+=size
        library.write_bytes(data)
        binary=self.build('''extern int answer(int); extern int calls(void);
int main(void){if(answer(40)!=42 || answer(39)!=41 || calls()!=1) return 90;return 42;}
''',libraries=[library,self.runtime('system',[])])
        result=self.run_guest(binary); self.assertEqual(result['exitCode'],42)
        self.assertEqual([c['label'] for c in result['guestCallbacks']],['_answer export resolver'])
    def test_startup_constructor_receives_arguments_and_environment(self):
        binary=self.build('''int value;
__attribute__((constructor)) void initialize(int argc,const char **argv,const char **envp){
 if(argc==2 && argv[1][0]=='t' && envp[0][0]=='L') value=42;
}
int main(void){return value;}''')
        result=self.run_guest(binary,arguments=['test'],environment={'LUMENWING_TEST':'ok'})
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(result['guestCallbacks'][0]['status'],'completed')
    def test_objc_load_calls_superclass_class_and_category_in_order(self):
        objc=self.runtime('objc',['_objc_msgSend','__objc_empty_cache']); system=self.runtime('system',[])
        binary=self.build('''static int value;
__attribute__((objc_root_class)) @interface Parent
+ (void)load;
@end
@implementation Parent
+ (void)load { value=value*10+1; }
@end
@interface Child:Parent @end
@implementation Child
+ (void)load { value=value*10+2; }
@end
@interface Child(Extra) @end
@implementation Child(Extra)
+ (void)load { value=value*10+3; }
@end
int main(void) { return value==123?42:90; }
''','m',[objc,system])
        result=self.run_guest(binary)
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([c['label'] for c in result['guestCallbacks']],['Parent +load','Child +load','Child(Extra) +load'])
    def test_class_initialize_executes_before_first_message(self):
        objc=self.runtime('objc',['_objc_msgSend','__objc_empty_cache'])
        binary=self.build('''static int value;
__attribute__((objc_root_class)) @interface InitProbe
+ (void)initialize; + (int)answer;
@end
@implementation InitProbe
+ (void)initialize { value=41; }
+ (int)answer { return value+1; }
@end
int main(void) { return [InitProbe answer]; }
''','m',[objc,self.runtime('system',[])])
        result=self.run_guest(binary)
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([c['label'] for c in result['guestCallbacks']],['InitProbe +initialize'])
    def test_initialize_is_inherited_reentrant_and_runs_once_per_class(self):
        objc=self.runtime('objc',['_objc_msgSend','__objc_empty_cache'])
        binary=self.build('''static int calls; static int value;
__attribute__((objc_root_class)) @interface Parent
+ (void)initialize; + (int)answer; + (int)marker;
@end
@implementation Parent
+ (void)initialize { calls++; value=value*10+[self marker]; }
+ (int)marker { return 1; }
+ (int)answer { return value; }
@end
@interface Child:Parent @end
@implementation Child
+ (int)marker { return 2; }
@end
int main(void) { if([Child answer]!=12) return 90;
 if([Parent answer]!=12 || [Child answer]!=12 || calls!=2) return 91; return 42; }
''','m',[objc,self.runtime('system',[])])
        result=self.run_guest(binary)
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([c['label'] for c in result['guestCallbacks']],['Parent +initialize','Child +initialize'])
    def test_fwrite_stderr_counts_and_guest_exit(self):
        system=self.runtime('system',['_fwrite','___stderrp','__exit'])
        binary=self.build('''extern void *__stderrp; extern unsigned long fwrite(const void *,unsigned long,unsigned long,void *);
extern void _exit(int);
int main(void){if(fwrite("hello",1,5,__stderrp)!=5) return 90;
if(fwrite((void *)0,0,9,__stderrp)!=0) return 91; _exit(7); return 92;}
''',libraries=[system])
        result=self.run_guest(binary)
        self.assertEqual(result['stderr'],'hello'); self.assertEqual(result['exitCode'],7)
    def test_real_xcode_startup_reaches_its_loader(self):
        binary=Path('/root/macrun-apps/Xcode27_2/Xcode.app/Contents/MacOS/Xcode')
        if not binary.exists(): self.skipTest('Real Xcode bundle is not present')
        with self.assertRaises(module.ExecutionBlocked) as caught:
            module.run_image(binary,library_root='/usr/local/libexec/darling',host_bridge=True)
        result=caught.exception.result
        self.assertGreater(result['instructions'],20)
        call=next(call for call in result['hostCalls'] if call['symbol']=='_dlopen')
        self.assertEqual(call['path'],'@rpath/Frameworks/libIDEApplicationLoader.dylib')
        self.assertTrue(Path(call['resolvedPath']).is_file())
        self.assertIsNone(result['exitCode']) # This test proves measured startup, not a working IDE.

if __name__=='__main__': unittest.main(verbosity=2)
