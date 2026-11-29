"""Compiled ARM64 Swift-ABI class realization fixtures executed as guest code.

Each fixture is C compiled by clang-15 into a Mach-O whose classes carry the
Swift-stable ABI bit (class bits|2) and RO_HAS_SWIFT_INITIALIZER, with a real
guest initializer at class_ro_t+72. Initializers mutate guest state/metadata
and call the libobjc entry _objc_realizeClassFromSwift exactly as libswiftCore
does. The bridge is the integrated arm64_bridge.HostBridge; the test subclass
only records the instance and asserts the realization export is present
(no test-side hook can hide a missing integration).

The optional real-cache test runs genuine macOS 27.2 (26B123) initializers.
"""
import importlib.util,json,os,struct,subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('experiment',ROOT/'wsl/arm64-experiment.py')
module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
import arm64_bridge
from arm64_swift_metadata import BRIDGE_FUNCTIONS

ORIGINAL_BRIDGE=arm64_bridge.HostBridge
class ContractBridge(ORIGINAL_BRIDGE):
    """Observes the integrated HostBridge; adds no exports or dispatch.

    The realization hooks must come from arm64_bridge.py itself. If the
    integration is missing, construction fails instead of being shimmed.
    """
    last=None
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        missing=[name for group,name in BRIDGE_FUNCTIONS if name not in self.exports[group]]
        if missing: raise AssertionError('arm64_bridge.HostBridge lacks Swift realization exports: '+', '.join(missing))
        ContractBridge.last=self

HEADER=r'''
typedef unsigned long uptr;
struct method { const char *name; const char *types; void *imp; };
struct ro { unsigned flags, start, size, reserved; const void *layout; const char *name;
            const void *methods, *protocols, *ivars, *weak, *properties; void *initializer; };
struct cls { struct cls *isa, *superclass; void *cache, *vtable; uptr bits; };
struct category { const char *name; struct cls *cls; const void *instance_methods, *class_methods, *protocols, *properties; };
#define MLIST(n) struct { unsigned entsize, count; struct method m[n]; }
#define SECTION(s) __attribute__((section("__DATA," s),used))
extern long objc_msgSend(void);
extern struct cls *_objc_realizeClassFromSwift(struct cls *, void *);
#define SEND(r,s) ((long(*)(void *,const char *))objc_msgSend)((r),(s))
static char trace[64]; static int length;
static void note(char c){ if(length<63) trace[length++]=c; }
static int same(const char *a){ int i=0; for(;a[i];i++) if(trace[i]!=a[i]) return 0; return i==length; }
/* Root non-Swift class: superclass of every Swift-flagged fixture class. */
static struct ro BaseMetaRO={3,40,40,0,0,"Base"};
static struct ro BaseRO={2,8,8,0,0,"Base"};
extern struct cls Base, BaseMeta;
struct cls BaseMeta={&BaseMeta,&Base,0,0,(uptr)&BaseMetaRO};
struct cls Base={&BaseMeta,0,0,0,(uptr)&BaseRO};
#define SWIFT_RO(var,name,size,methods,init) static struct ro var={0x40,8,size,0,0,name,methods,0,0,0,0,(void *)(init)}
#define META_RO(var,name,methods) static struct ro var={1,40,40,0,0,name,methods}
#define SWIFT_CLASS(var,meta,super,ro) struct cls var={&meta,super,0,0,(uptr)&ro+2}
#define META(var,ro) struct cls var={&BaseMeta,&BaseMeta,0,0,(uptr)&ro}
'''

class SwiftRealizationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name); self.counter=0
        arm64_bridge.HostBridge=ContractBridge; self.addCleanup(setattr,arm64_bridge,'HostBridge',ORIGINAL_BRIDGE)
        self.objc_stub=self.runtime('objc',['_objc_msgSend','__objc_realizeClassFromSwift'])
        self.system_stub=self.runtime('system',[])
    def build(self,source,extension='c',dylib=None,install_name=None,libraries=(),defines=()):
        self.counter+=1; path=self.root/f'fixture{self.counter}.{extension}'; path.write_text(source)
        output=self.root/(dylib or f'fixture{self.counter}')
        command=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-O1','-fno-builtin',*[f'-D{d}' for d in defines]]
        command+=['-dynamiclib','-Wl,-install_name,'+install_name] if dylib else ['-Wl,-e,_main']
        command+=[str(path),*[str(p) for p in libraries],'-o',str(output)]
        completed=subprocess.run(command,capture_output=True,text=True)
        if completed.returncode: raise RuntimeError('Fixture compilation failed:\n'+completed.stderr)
        return output
    def runtime(self,group,names):
        name=next(path for path,value in arm64_bridge.CORE_LIBRARIES.items() if value==group)
        symbols=[*names,*(['dyld_stub_binder'] if group=='system' else [])]
        return self.build('.text\n'+''.join(f'.globl {s}\n{s}:\n ret\n' for s in symbols),'S',dylib=group+'.dylib',install_name=name)
    def run_fixture(self,body,defines=()):
        binary=self.build(HEADER+body,libraries=[self.objc_stub,self.system_stub],defines=defines)
        return module.run_image(binary,library_root=self.root,host_bridge=True,instructions=200000)
    def blocked(self,body,pattern,defines=()):
        with self.assertRaisesRegex(module.ExecutionBlocked,pattern) as caught: self.run_fixture(body,defines)
        return caught.exception.result
    @property
    def objc(self): return ContractBridge.last.objc
    def labels(self,result): return [(c['label'],c['status']) for c in result['guestCallbacks']]

    SIMPLE=r'''
static long state; static int bad;
static long answer(void *self,const char *sel){ note('a'); return state+1; }
static void initialize(void *self,const char *sel){ note('+'); }
static MLIST(2) SimpleMetaMethods={24,2,{{"answer","q16@0:8",answer},{"initialize","v16@0:8",initialize}}};
META_RO(SimpleMetaRO,"Simple",&SimpleMetaMethods);
extern struct cls Simple, SimpleMeta; struct cls *SimpleInit(struct cls *, void *);
SWIFT_RO(SimpleRO,"Simple",16,0,SimpleInit);
META(SimpleMeta,SimpleMetaRO); SWIFT_CLASS(Simple,SimpleMeta,&Base,SimpleRO);
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Simple};
struct cls *SimpleInit(struct cls *cls, void *arg){
    note('I'); if(cls!=&Simple || arg) bad=1;
    SimpleRO.size=48; state=41;              /* observable metadata + state */
    if(_objc_realizeClassFromSwift(cls,cls)!=cls) bad=2;
    note('R'); return cls;
}
int main(void){
    if(SEND(&Simple,"answer")!=42 || SEND(&Simple,"answer")!=42) return 90;
    if(bad) return 91;
    return same("IR+aa")?42:92;
}'''
    def test_initializer_realizes_once_then_initialize_then_message(self):
        result=self.run_fixture(self.SIMPLE)
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(self.labels(result),[('Simple Swift metadata initializer','completed'),('Simple +initialize','completed')])
        objc=self.objc; cls=objc.names['Simple']
        self.assertIn(cls,objc.realized); self.assertIn(cls,objc.initialized)
        self.assertEqual(objc.records[cls]['size'],48) # refreshed after the initializer ran
        self.assertEqual([e['status'] for e in objc.swift.events],['realized'])
        calls=[e['symbol'] for e in result['hostCalls']]
        self.assertEqual(calls.count('__objc_realizeClassFromSwift'),1)
        realize=next(e for e in result['hostCalls'] if e['symbol']=='__objc_realizeClassFromSwift')
        self.assertEqual(realize['arguments'][:2],[hex(cls),hex(cls)]); self.assertEqual(realize['return'],hex(cls))

    def test_superclass_initializer_runs_before_subclass_and_each_runs_once(self):
        result=self.run_fixture(r'''
static int bad;
static long answer(void *self,const char *sel){ return 42; }
static void parent_initialize(void *self,const char *sel){ note('1'); }
static void child_initialize(void *self,const char *sel){ note('2'); }
static MLIST(2) ParentMetaMethods={24,2,{{"answer","q16@0:8",answer},{"initialize","v16@0:8",parent_initialize}}};
static MLIST(1) ChildMetaMethods={24,1,{{"initialize","v16@0:8",child_initialize}}};
META_RO(ParentMetaRO,"Parent",&ParentMetaMethods); META_RO(ChildMetaRO,"Child",&ChildMetaMethods);
extern struct cls Parent, ParentMeta, Child, ChildMeta;
struct cls *ParentInit(struct cls *, void *); struct cls *ChildInit(struct cls *, void *);
SWIFT_RO(ParentRO,"Parent",16,0,ParentInit); SWIFT_RO(ChildRO,"Child",24,0,ChildInit);
META(ParentMeta,ParentMetaRO); SWIFT_CLASS(Parent,ParentMeta,&Base,ParentRO);
struct cls ChildMeta={&BaseMeta,&ParentMeta,0,0,(uptr)&ChildMetaRO};
SWIFT_CLASS(Child,ChildMeta,&Parent,ChildRO);
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Child,&Parent};
struct cls *ParentInit(struct cls *cls, void *arg){ note('P'); _objc_realizeClassFromSwift(cls,cls); return cls; }
struct cls *ChildInit(struct cls *cls, void *arg){ note('C'); _objc_realizeClassFromSwift(cls,cls); return cls; }
int main(void){
    if(SEND(&Child,"answer")!=42 || SEND(&Parent,"answer")!=42 || SEND(&Child,"answer")!=42) return 90;
    return same("PC12")?42:91;
}''')
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([l for l,s in self.labels(result)],['Parent Swift metadata initializer','Child Swift metadata initializer','Parent +initialize','Child +initialize'])

    RECURSION=r'''
static int bad;
static long answer(void *self,const char *sel){ note('a'); return 42; }
static void initialize(void *self,const char *sel){ note('+'); }
static MLIST(2) LoopMetaMethods={24,2,{{"answer","q16@0:8",answer},{"initialize","v16@0:8",initialize}}};
META_RO(LoopMetaRO,"Loop",&LoopMetaMethods);
extern struct cls Loop, LoopMeta; struct cls *LoopInit(struct cls *, void *);
SWIFT_RO(LoopRO,"Loop",16,0,LoopInit); META(LoopMeta,LoopMetaRO); SWIFT_CLASS(Loop,LoopMeta,&Base,LoopRO);
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Loop};
struct cls *LoopInit(struct cls *cls, void *arg){
    note('I');
#ifdef EARLY
    SEND(cls,"answer");                       /* before realization: a cycle */
#endif
    _objc_realizeClassFromSwift(cls,cls);
    if(SEND(cls,"answer")!=42) bad=1;         /* after realization: allowed */
    note('R'); return cls;
}
int main(void){ if(SEND(&Loop,"answer")!=42 || bad) return 90; return same("I+aRa")?42:91; }'''
    def test_message_after_in_place_realization_reenters_without_rerunning_initializer(self):
        result=self.run_fixture(self.RECURSION)
        self.assertEqual(result['exitCode'],42)
        # +initialize nests inside the still-running metadata initializer.
        self.assertEqual(self.labels(result),[('Loop Swift metadata initializer','completed'),('Loop +initialize','completed')])
    def test_message_before_realization_is_an_explicit_cycle(self):
        result=self.blocked(self.RECURSION,'Recursive realization of Swift class Loop before its metadata initializer realized it',defines=['EARLY'])
        objc=self.objc; cls=objc.names['Loop']
        self.assertNotIn(cls,objc.realized); self.assertNotIn(cls,objc.initialized)
        self.assertEqual(self.labels(result),[('Loop Swift metadata initializer','running')])

    REPLACE=r'''
static int bad;
static long old_answer(void *self,const char *sel){ return 1; }
static long new_answer(void *self,const char *sel){ return 2; }
static long extra(void *self,const char *sel){ return 7; }
static void old_initialize(void *self,const char *sel){ note('O'); }
static void new_initialize(void *self,const char *sel){ note('N'); }
static MLIST(2) OldMetaMethods={24,2,{{"answer","q16@0:8",old_answer},{"initialize","v16@0:8",old_initialize}}};
static MLIST(2) NewMetaMethods={24,2,{{"answer","q16@0:8",new_answer},{"initialize","v16@0:8",new_initialize}}};
static MLIST(1) ExtraMethods={24,1,{{"extra","q16@0:8",extra}}};
META_RO(OldMetaRO,"Moved",&OldMetaMethods); META_RO(NewMetaRO,NEW_NAME,&NewMetaMethods);
extern struct cls Old, OldMeta, New, NewMeta; struct cls *OldInit(struct cls *, void *);
SWIFT_RO(OldRO,"Moved",16,0,OldInit);
static struct ro NewRO={0,8,32,0,0,NEW_NAME};  /* the relocated, realized copy */
META(OldMeta,OldMetaRO); SWIFT_CLASS(Old,OldMeta,&Base,OldRO);
META(NewMeta,NewMetaRO); SWIFT_CLASS(New,NewMeta,&Base,NewRO);
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Old};
static struct category Extra={"Extra",&Old,0,&ExtraMethods};
SECTION("__objc_catlist") static struct category *categories[]={&Extra};
struct cls *OldInit(struct cls *cls, void *arg){
    if(_objc_realizeClassFromSwift(&New,cls)!=&New) bad=1;
    return &New;
}
int main(void){
    if(SEND(&Old,"answer")!=2) return 90;     /* old pointer dispatches to New */
    if(SEND(&Old,"extra")!=7 || SEND(&New,"extra")!=7) return 91;
    if(SEND(&New,"answer")!=2 || bad) return 92;
    return same("N")?42:93;
}'''
    def test_relocated_class_keeps_name_category_and_metaclass_identity(self):
        result=self.run_fixture(self.REPLACE,defines=['NEW_NAME="Moved"'])
        self.assertEqual(result['exitCode'],42)
        objc=self.objc; new=objc.names['Moved']
        [(old,target)]=objc.remapped.items()
        self.assertEqual(target,new); self.assertNotEqual(old,new); self.assertEqual(objc.object_class(old),new)
        old_meta=objc.records[objc.records[old]['meta']]; new_meta=objc.records[objc.records[new]['meta']]
        self.assertNotEqual(objc.records[old]['meta'],objc.records[new]['meta'])
        self.assertEqual(new_meta['methods']['extra'],old_meta['methods']['extra']) # category identity
        self.assertNotEqual(new_meta['methods']['answer'],old_meta['methods']['answer'])
        self.assertEqual(objc.duplicate_classes,[])
        self.assertIn(new,objc.initialized); self.assertNotIn(old,objc.initialized)
        # Events are start-ordered: the initializer's event opens first and the
        # relocation is recorded while it is still running (nested inside it).
        outer,inner=objc.swift.events
        # _objc_realizeClassFromSwift(New, Old) already remapped Old->New, so
        # validating the returned class must not record a second remap.
        self.assertEqual(outer['status'],'realized'); self.assertNotIn('remapped',outer)
        self.assertEqual(outer['returned'],hex(new))
        self.assertEqual((inner['status'],inner['cls'],inner['previously']),('relocated',hex(new),hex(old)))
        self.assertEqual([l for l,s in self.labels(result)],['Moved Swift metadata initializer','Moved +initialize'])
    def test_relocation_that_changes_the_class_name_is_rejected(self):
        self.blocked(self.REPLACE,"Replacement class changes its name: 'Moved' -> 'Other'",defines=['NEW_NAME="Other"'])
        self.assertEqual(self.objc.remapped,{})

    ARGUMENTS=r'''
struct quad { long a,b,c,d; };
static long state;
static long many(void *self,const char *sel,long a,long b,long c,long d,long e,long f,double x,double y,double z,double w){
    return (a==1&&b==2&&c==3&&d==4&&e==5&&f==6&&x==1.5&&y==2.5&&z==3.5&&w==4.5&&state==9)?42:80;
}
static struct quad large(void *self,const char *sel,long seed){ struct quad q={seed,seed+1,seed+2,state}; return q; }
static MLIST(2) ArgsMetaMethods={24,2,{{"many:","q@:qqqqqqdddd",many},{"large:","{quad}@:q",large}}};
META_RO(ArgsMetaRO,"Args",&ArgsMetaMethods);
extern struct cls Args, ArgsMeta, Big, BigMeta; struct cls *ArgsInit(struct cls *, void *);
SWIFT_RO(ArgsRO,"Args",16,0,ArgsInit); META(ArgsMeta,ArgsMetaRO); SWIFT_CLASS(Args,ArgsMeta,&Base,ArgsRO);
META_RO(BigMetaRO,"Big",&ArgsMetaMethods); SWIFT_RO(BigRO,"Big",16,0,ArgsInit);
META(BigMeta,BigMetaRO); SWIFT_CLASS(Big,BigMeta,&Base,BigRO);
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Args,&Big};
__attribute__((noinline)) static double clobber(long a,long b,long c,long d,long e,long f,long g,double x,double y){ return a+b+c+d+e+f+g+x*y; }
struct cls *ArgsInit(struct cls *cls, void *arg){
    volatile double sink=clobber(11,12,13,14,15,16,17,8.25,9.75); (void)sink;
    state=9; _objc_realizeClassFromSwift(cls,cls); return cls;
}
int main(void){
    long r=((long(*)(void *,const char *,long,long,long,long,long,long,double,double,double,double))objc_msgSend)
        (&Args,"many:",1,2,3,4,5,6,1.5,2.5,3.5,4.5);
    if(r!=42) return (int)r;
    struct quad q=((struct quad(*)(void *,const char *,long))objc_msgSend)(&Big,"large:",30);  /* x8 indirect result */
    return (q.a==30&&q.b==31&&q.c==32&&q.d==9)?42:81;
}'''
    def test_original_integer_float_and_indirect_result_registers_survive_initializer(self):
        result=self.run_fixture(self.ARGUMENTS)
        self.assertEqual(result['exitCode'],42)
        self.assertEqual([l for l,s in self.labels(result)],['Args Swift metadata initializer','Big Swift metadata initializer'])

    INVALID=r'''
static long answer(void *self,const char *sel){ return 42; }
static MLIST(1) BadMetaMethods={24,1,{{"answer","q16@0:8",answer}}};
META_RO(BadMetaRO,"Bad",&BadMetaMethods);
extern struct cls Bad, BadMeta; struct cls *BadInit(struct cls *, void *);
SWIFT_RO(BadRO,"Bad",16,0,BadInit); META(BadMeta,BadMetaRO); SWIFT_CLASS(Bad,BadMeta,&Base,BadRO);
static struct cls Stray={&BadMeta,&Base,0,0,0};
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Bad};
static int runs;
struct cls *BadInit(struct cls *cls, void *arg){
    runs++;
#if MODE==1
    _objc_realizeClassFromSwift(cls,cls); return 0;
#elif MODE==2
    return cls;
#elif MODE==3
    _objc_realizeClassFromSwift(cls,cls); return cls->isa;
#elif MODE==4
    _objc_realizeClassFromSwift(cls,cls); return &Stray;
#elif MODE==5
    _objc_realizeClassFromSwift(0,cls); return cls;
#elif MODE==6
    _objc_realizeClassFromSwift(cls,0); return cls;
#endif
}
int main(void){ return SEND(&Bad,"answer"); }'''
    def test_invalid_initializer_results_fail_without_realizing_or_initializing(self):
        cases={1:'Swift metadata initializer for Bad returned nil',
               2:'Swift metadata initializer for Bad returned 0x[0-9a-f]+ without realizing it through _objc_realizeClassFromSwift',
               3:'Swift metadata initializer for Bad returned metaclass 0x[0-9a-f]+',
               4:'Swift metadata initializer for Bad returned unregistered class pointer 0x[0-9a-f]+',
               5:'Swift requested that class 0x[0-9a-f]+ be ignored, but libobjc does not support that.',
               6:r'Runtime-constructed Swift class registration \(_objc_realizeClassFromSwift\(0x[0-9a-f]+, nil\), objc4 readClass\) is not implemented'}
        for mode,pattern in cases.items():
            with self.subTest(mode=mode):
                self.blocked(self.INVALID,pattern,defines=[f'MODE={mode}'])
                objc=self.objc; cls=objc.names['Bad']
                self.assertNotIn(cls,objc.initialized); self.assertNotIn(cls,objc.initializing)
                if mode in (2,5,6): self.assertNotIn(cls,objc.realized)
                if mode<=4:
                    # The recorded failure is sticky: no second initializer call.
                    self.assertEqual(objc.swift.events[-1]['status'],'failed')
                    with self.assertRaisesRegex(ValueError,pattern): objc.ensure_initialized(cls,lambda:0)
                    self.assertEqual(len(objc.swift.events),1)

    def test_initializer_on_non_swift_class_is_not_called(self):
        # objc4 realizeClassMaybeSwift takes the Swift path only for Swift classes.
        result=self.run_fixture(r'''
static long answer(void *self,const char *sel){ return 42; }
static MLIST(1) PlainMetaMethods={24,1,{{"answer","q16@0:8",answer}}};
META_RO(PlainMetaRO,"Plain",&PlainMetaMethods);
extern struct cls Plain, PlainMeta; struct cls *PlainInit(struct cls *, void *);
SWIFT_RO(PlainRO,"Plain",16,0,PlainInit); META(PlainMeta,PlainMetaRO);
struct cls Plain={&PlainMeta,&Base,0,0,(uptr)&PlainRO};
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Plain};
struct cls *PlainInit(struct cls *cls, void *arg){ note('X'); return cls; }
int main(void){ return SEND(&Plain,"answer")==42 && same("")?42:90; }''')
        self.assertEqual(result['exitCode'],42); self.assertEqual(result['guestCallbacks'],[])
        self.assertIn(self.objc.names['Plain'],self.objc.realized)

    def test_category_on_swift_resilient_stub_attaches_on_stub_relocation(self):
        result=self.run_fixture(r'''
struct stub { uptr isa; void *initializer; };
static long answer(void *self,const char *sel){ return 40; }
static long extra(void *self,const char *sel){ return 2; }
static MLIST(1) RealMetaMethods={24,1,{{"answer","q16@0:8",answer}}};
static MLIST(1) ExtraMethods={24,1,{{"extra","q16@0:8",extra}}};
META_RO(RealMetaRO,"Resilient",&RealMetaMethods);
extern struct cls Real, RealMeta; struct cls *RealInit(struct cls *, void *);
SWIFT_RO(RealRO,"Resilient",16,0,RealInit); META(RealMeta,RealMetaRO); SWIFT_CLASS(Real,RealMeta,&Base,RealRO);
static struct stub Stub={1,0};
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Real};
static struct category Extra={"Extra",(struct cls *)&Stub,0,&ExtraMethods};
SECTION("__objc_catlist") static struct category *categories[]={&Extra};
struct cls *RealInit(struct cls *cls, void *arg){ _objc_realizeClassFromSwift(cls,&Stub); return cls; }
int main(void){ return (int)(SEND(&Real,"answer")+SEND(&Real,"extra")); }''')
        self.assertEqual(result['exitCode'],42)
        objc=self.objc; real=objc.names['Resilient']
        self.assertEqual(objc.swift.stub_categories,{})
        self.assertEqual([objc.object_class(stub) for stub in objc.remapped],[real])
        self.assertTrue(any('<stub>(Extra)' in c for r in result['objcRegistrations'] for c in r['categories']))

    def test_nonlazy_swift_class_with_initializer_is_rejected_like_objc4(self):
        self.blocked(r'''
static void load(void *self,const char *sel){}
static MLIST(1) EagerMetaMethods={24,1,{{"load","v16@0:8",load}}};
META_RO(EagerMetaRO,"Eager",&EagerMetaMethods);
extern struct cls Eager, EagerMeta; struct cls *EagerInit(struct cls *, void *);
SWIFT_RO(EagerRO,"Eager",16,0,EagerInit); META(EagerMeta,EagerMetaRO); SWIFT_CLASS(Eager,EagerMeta,&Base,EagerRO);
SECTION("__objc_classlist") static struct cls *classes[]={&Base,&Eager};
SECTION("__objc_nlclslist") static struct cls *nonlazy[]={&Eager};
struct cls *EagerInit(struct cls *cls, void *arg){ return cls; }
int main(void){ return 42; }''','Swift class Eager with a metadata initializer is not allowed to be non-lazy')

CACHE=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
PROBE=Path(os.environ.get('LUMENWING_SWIFT_PROBE','/mnt/c/Users/ekfb2/Documents/Codex/2026-11-03/do/work/claude-3/real_init_probe.py'))
@unittest.skipUnless(CACHE.exists() and PROBE.exists(),'macOS 27.2 cache or real-initializer probe is unavailable')
class RealCacheTests(unittest.TestCase):
    def test_real_appintents_and_appkit_initializers_realize_through_libswiftcore(self):
        # Runs genuine cached code. Shipped runtime behaviour used here: the
        # 'max' CPU model for unsigned-PAC execution and MachVM.bootstrap's
        # commpage. Probe-only prerequisites (NOT shipped): the probe calling
        # MachVM.bootstrap itself, and an empty environ.
        with tempfile.TemporaryDirectory() as temp:
            output=Path(temp)/'probe.json'
            env=dict(os.environ,PROBE_THREAD='1',PROBE_ENVIRON='1',PYTHONDONTWRITEBYTECODE='1')
            completed=subprocess.run([sys.executable,str(PROBE),str(output),'0x1ed8fe640','0x1eeb63320'],env=env,capture_output=True,text=True,timeout=600)
            self.assertEqual(completed.returncode,0,completed.stderr[-2000:])
            results=json.loads(output.read_text())
        expected={'0x1ed8fe640':('_TtC10AppIntents14PreparedIntent','0x18ce1eb84'),'0x1eeb63320':('_TtC6AppKit29_NSIntelligenceCommandManager',None)}
        for result in results:
            name,initializer=expected[result['cls']]
            self.assertEqual(result['name'],name); self.assertEqual(result['status'],'completed',result.get('error'))
            self.assertIn('integratedBridgeAlias',result) # no probe-side invoke wrapper
            self.assertEqual(len(result['probeOnlyPrerequisites']),2)
            self.assertTrue(result['cpuModel'].startswith('max (runtime'))
            if initializer: self.assertEqual(result['initializer'],initializer)
            self.assertTrue(result['realized']); self.assertEqual([e['status'] for e in result['swiftEvents']],['realized'])
            realize=[h for h in result['hostCalls'] if h['symbol']=='__objc_realizeClassFromSwift']
            self.assertEqual([h['arguments'][:2] for h in realize],[[result['cls'],result['cls']]])

if __name__=='__main__': unittest.main(verbosity=2)
