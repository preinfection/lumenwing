"""OWN real CALayer colour changes -> actual commits -> native companion frames.

No window, no Xcode, no mock UI. Both source encoding and pixel rendering execute
original Apple QuartzCore; host only transports exact commit/attachment bytes.
"""
import gc,importlib.util,json,os,plistlib,re,subprocess,sys,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('native_fixture',ROOT/'tests/arm64-native-runtime-test.py')
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
def source_guest(source,symbols,**kwargs):
    from dyld_cache import Cache
    with Cache(native.CACHE) as cache:
        defines=''.join(f'#define N{name} {cache.lookup(native.SYSTEM,name):#x}ULL\n' for name in symbols)
    with tempfile.TemporaryDirectory(prefix='own-ca-colour-source-') as temp:
        root=Path(temp);contents=root/'OwnColourSource.app/Contents';executable=contents/'MacOS/OwnColourSource';executable.parent.mkdir(parents=True)
        (contents/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='org.macrun.tests.OwnColourSource',CFBundleExecutable='OwnColourSource',
                CFBundleName='OwnColourSource',CFBundlePackageType='APPL',CFBundleInfoDictionaryVersion='6.0',CFBundleVersion='1')))
        (root/'main.c').write_text(defines+source)
        subprocess.run([*native.BASE,'-O1','-fno-stack-protector','-Wl,-e,_main',str(root/'main.c'),'-o',str(executable)],capture_output=True,text=True,check=True)
        tools='/root/macrun-tools/'
        try:return native.runtime.run_image(executable,library_root=[root,tools+'xcode-system-resources-27.2',tools+'os-files-27.2'],
            host_bridge=True,shared_cache=str(native.CACHE),unsigned_pac=True,native_runtime=True,instructions=10**11,timeout_us=180000000,**kwargs)
        except native.runtime.ExecutionBlocked as error:return error.result
class NativeCompanion(unittest.TestCase):
    def test_real_layer_colour_updates_change_native_frame_pixels(self):
        output=os.environ.get('MACRUN_COMPANION_TEST_OUT')
        temporary=None if output else tempfile.TemporaryDirectory(prefix='native-ca-companion-test-')
        folder=Path(output or temporary.name);folder.mkdir(parents=True,exist_ok=True);commits=folder/'source-commits'
        # Optional integration harness gate: the OWN source may send its next
        # actual native colour update only after another process rendered this
        # commit. No pixels/actions are supplied by this host scheduling gate.
        gate=os.environ.get('MACRUN_COMPANION_TEST_FRAME_GATE')
        if gate:
            import arm64_ipc
            original_init=arm64_ipc.IPCKernel.__init__
            def observed_init(kernel,*args,**kwargs):
                original_init(kernel,*args,**kwargs);original_record=kernel.record;count=0
                def record(event):
                    nonlocal count
                    original_record(event)
                    if event.get('kind')!='ca-render' or event.get('action')!='enqueue':return
                    count+=1;deadline=time.monotonic()+75
                    while not (Path(gate)/f'frame-{count}-receipt.json').exists():
                        if time.monotonic()>deadline:raise ValueError('OWN source timed out waiting for native frame acknowledgement')
                        time.sleep(.05)
                    with (folder/'source-gates.jsonl').open('a') as log:log.write(json.dumps(dict(commit=count,frame_seen_at=time.time(),source_epoch=os.getpid()))+'\n')
                kernel.record=record
            arm64_ipc.IPCKernel.__init__=observed_init
        with patch.dict(os.environ,dict(MACRUN_CA_CAPTURE_DIR=str(commits),MACRUN_CA_VIEW_DIR='',MACRUN_INPUT_DIR='',MACRUN_LIVE_DIR='')):
            result=source_guest(native.RAW+r'''
typedef void*id;typedef void*SEL;typedef unsigned u32;typedef struct{double x,y,w,h;}Rect;typedef struct{double x,y;}Point;
static long len(const char*s){long n=0;while(s[n])n++;return n;}
static void say(const char*s){int e;sys(4,1,(long)s,len(s),0,0,0,&e);}
static void num(unsigned v){char b[24];int i=23;b[i]=0;do{b[--i]='0'+v%10;v/=10;}while(v);say(b+i);say("\n");}
int main(void){
 void*(*open)(const char*,int)=(void*)N_dlopen;void*(*symbol)(void*,const char*)=(void*)N_dlsym;
 void*objc=open("/usr/lib/libobjc.A.dylib",1),*cg=open("/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics",1),*qc=open("/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore",1),*lib=open("/usr/lib/libSystem.B.dylib",1);
 if(!objc||!cg||!qc||!lib)return 90;
 SEL(*sel)(const char*)=symbol(objc,"sel_registerName");id(*cls)(const char*)=symbol(objc,"objc_getClass");void*send=symbol(objc,"objc_msgSend");
 id(*color)(double,double,double,double)=symbol(cg,"CGColorCreateGenericRGB");int(*sleep)(u32)=symbol(lib,"usleep");
 if(!sel||!cls||!send||!color||!sleep)return 91;
 #define M0(o,n) ((id(*)(id,SEL))send)(o,sel(n))
 #define M1(o,n,a) ((id(*)(id,SEL,id))send)(o,sel(n),a)
 void*sky=open("/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/SkyLight",1);
 u32(*connection)(void)=sky?symbol(sky,"SLSMainConnectionID"):0;if(!connection)return 93;
 id context=((id(*)(id,SEL,u32,id))send)(cls("CAContext"),sel("contextWithCGSConnection:options:"),connection(),0);if(!context)return 92;
 say("OWN_TEST_CONTEXT=");num(((u32(*)(id,SEL))send)(context,sel("contextId")));
 M0(cls("CATransaction"),"begin");id layer=M0(cls("CALayer"),"layer");
 ((void(*)(id,SEL,Rect))send)(layer,sel("setBounds:"),(Rect){0,0,64,48});
 ((void(*)(id,SEL,Point))send)(layer,sel("setPosition:"),(Point){32,24});
 M1(layer,"setBackgroundColor:",color(1,0,0,1));M1(context,"setLayer:",layer);
 M0(cls("CATransaction"),"commit");M0(cls("CATransaction"),"flush");sleep(500000);
 M0(cls("CATransaction"),"begin");M1(layer,"setBackgroundColor:",color(0,0,1,1));M0(cls("CATransaction"),"commit");M0(cls("CATransaction"),"flush");sleep(500000);
 M0(cls("CATransaction"),"begin");M1(layer,"setBackgroundColor:",color(1,0,0,1));M0(cls("CATransaction"),"commit");M0(cls("CATransaction"),"flush");sleep(500000);
 return 42;
}''',['_dlopen','_dlsym'],memory_mb=2048)
        (folder/'producer-trace.json').write_text(json.dumps(result,indent=1,default=str))
        self.assertEqual(result.get('exitCode'),42,str(result.get('error')))
        context=int(re.search(r'OWN_TEST_CONTEXT=(\d+)',result['stdout'])[1])
        manifests=[json.loads(path.read_text()) for path in commits.glob('*-commit.json')]
        count=sum(item['context']==context for item in manifests);self.assertGreaterEqual(count,3)
        tokens={item.get('source_token') for item in manifests};self.assertEqual(len(tokens),1)
        token=next(iter(tokens));self.assertIsInstance(token,str);self.assertEqual(int(token.split(':')[0]),os.getpid())
        self.assertEqual({item['source_epoch'] for item in manifests},{os.getpid()})
        if os.environ.get('MACRUN_COMPANION_TEST_PRODUCER_ONLY')=='1':return
        gc.collect()
        command=[sys.executable,str(ROOT/'wsl/arm64_ca_companion.py'),'--source',str(commits),'--out',str(folder/'companion'),
                 '--source-pid',str(os.getpid()),'--context',str(context),'--width','64','--height','48','--max-commits',str(count),'--wall-seconds','180',
                 '--source-label','OWN CALAYER COLOUR TEST (no window, not Xcode)']
        child=subprocess.run(command,capture_output=True,text=True,timeout=210)
        (folder/'companion-console.log').write_text(child.stdout+child.stderr)
        self.assertEqual(child.returncode,0,child.stdout[-2000:]+child.stderr[-1000:])
        receipts=[json.loads(path.read_text()) for path in sorted((folder/'companion').glob('frame-*-receipt.json'))]
        self.assertGreaterEqual(len(receipts),3);self.assertGreater(len({item['sha256'] for item in receipts}),1)
        self.assertTrue(all(item['source_token']==token for item in receipts))
        self.assertTrue(all(item['source_epoch']==os.getpid() and item['source_epoch_verified'] for item in receipts))
        self.assertTrue(all(item['source_executable'].endswith('/OwnColourSource.app/Contents/MacOS/OwnColourSource') for item in receipts))
        centres=[]
        for receipt in receipts:
            pixels=(folder/'companion/frames'/receipt['frame']).read_bytes();offset=(24*64+32)*4;centres.append(tuple(pixels[offset:offset+4]))
        self.assertTrue(any(r>b+64 and r>g+64 for b,g,r,a in centres),centres)
        self.assertTrue(any(b>r+64 and b>g+64 for b,g,r,a in centres),centres)
        (folder/'verification.json').write_text(json.dumps(dict(source='Own actual CALayer test, no window/Xcode',context=context,commits=count,
            frames=len(receipts),centre_bgra=centres,hashes=[item['sha256'] for item in receipts],source_token=token,source_epoch=os.getpid()),indent=1))
        if temporary:temporary.cleanup()
if __name__=='__main__':unittest.main()
