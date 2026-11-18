"""Real Apple CoreGraphics alpha composition; synthetic numeric inputs, no UI claim."""
import importlib.util,pathlib,plistlib,subprocess,tempfile,unittest,sys
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'wsl'))
spec=importlib.util.spec_from_file_location('composite_runtime',ROOT/'wsl/arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
CACHE='/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e'
CG='/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics'
SOURCE=r'''
typedef void* obj;typedef struct{double x,y,w,h;} Rect;
static unsigned char source[4]={0,0,0,128};
static unsigned char target[8];
int main(void){
 obj space=((obj(*)(void))N_CGColorSpaceCreateDeviceRGB)();
 obj src=((obj(*)(void*,unsigned long,unsigned long,unsigned long,unsigned long,obj,unsigned))N_CGBitmapContextCreate)(source,1,1,8,4,space,0x2002);
 obj dst=((obj(*)(void*,unsigned long,unsigned long,unsigned long,unsigned long,obj,unsigned))N_CGBitmapContextCreate)(target,2,1,8,8,space,0x2002);
 if(!src||!dst)return 90;
 obj image=((obj(*)(obj))N_CGBitmapContextCreateImage)(src);if(!image)return 91;
 ((void(*)(obj,Rect,obj))N_CGContextDrawImage)(dst,(Rect){0,0,1,1},image);
 ((void(*)(obj))N_CGContextFlush)(dst);
 if(target[0]||target[1]||target[2]||target[3]!=128)return 92;
 obj white=((obj(*)(double,double,double,double))N_CGColorCreateGenericRGB)(1,1,1,1);
 if(!white)return 93;
 ((void(*)(obj,obj))N_CGContextSetFillColorWithColor)(dst,white);
 ((void(*)(obj,Rect))N_CGContextFillRect)(dst,(Rect){0,0,2,1});
 ((void(*)(obj,Rect,obj))N_CGContextDrawImage)(dst,(Rect){0,0,1,1},image);
 ((void(*)(obj))N_CGContextFlush)(dst);
 for(int i=0;i<3;i++)if(target[i]<126||target[i]>129)return 94;
 if(target[3]!=255)return 95;
 for(int i=4;i<8;i++)if(target[i]!=255)return 96;
 ((void(*)(obj))N_CGColorRelease)(white);
 ((void(*)(obj))N_CGImageRelease)(image);
 ((void(*)(obj))N_CGContextRelease)(src);((void(*)(obj))N_CGContextRelease)(dst);
 ((void(*)(obj))N_CGColorSpaceRelease)(space);
 return 42;
}
'''
class NativeCompositeTests(unittest.TestCase):
 def test_real_black_alpha_stays_transparent_then_composites_over_native_fill(self):
  from dyld_cache import Cache
  names=['CGColorSpaceCreateDeviceRGB','CGBitmapContextCreate','CGBitmapContextCreateImage','CGContextDrawImage','CGContextFlush','CGColorCreateGenericRGB','CGContextSetFillColorWithColor','CGContextFillRect','CGColorRelease','CGImageRelease','CGContextRelease','CGColorSpaceRelease']
  with Cache(CACHE) as cache:defines=''.join(f'#define N_{n} {cache.lookup(CG,"_"+n):#x}ULL\n' for n in names)
  with tempfile.TemporaryDirectory() as folder:
   root=pathlib.Path(folder);exe=root/'Composite.app/Contents/MacOS/Composite';exe.parent.mkdir(parents=True)
   (exe.parents[1]/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='org.macrun.Composite',CFBundleExecutable='Composite',CFBundlePackageType='APPL',CFBundleName='Composite')))
   (root/'main.c').write_text(defines+SOURCE);(root/'stub.S').write_text('.text\n.globl _unused\n_unused:\n ret\n')
   base=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld']
   subprocess.run([*base,'-dynamiclib','-Wl,-install_name,'+CG,str(root/'stub.S'),'-o',str(root/'stub.dylib')],check=True,capture_output=True)
   subprocess.run([*base,'-O1','-fno-stack-protector','-Wl,-e,_main','-Wl,-needed_library,'+str(root/'stub.dylib'),str(root/'main.c'),'-o',str(exe)],check=True,capture_output=True)
   result=runtime.run_image(exe,library_root=[root,'/root/macrun-tools/os-files-27.2'],host_bridge=True,shared_cache=CACHE,unsigned_pac=True,native_runtime=True,memory_mb=2048,instructions=10**10,timeout_us=60000000)
  self.assertEqual(result['exitCode'],42)
  self.assertTrue(all(c['status']=='completed' for c in result['guestCallbacks']))
if __name__=='__main__':unittest.main(verbosity=2)
