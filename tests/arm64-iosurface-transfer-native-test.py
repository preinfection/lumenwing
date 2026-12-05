"""Original Apple IOSurface APIs share live pixels across two real guest processes."""
import importlib.util,pathlib,sys,tempfile
rootrepo=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(rootrepo/'wsl'))
spec=importlib.util.spec_from_file_location('spawn',rootrepo/'tests/arm64-spawn-test.py');fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture);base=fixture.base
from dyld_cache import Cache
base.SYMBOLS+=['_dlopen']
cf='/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation';io='/System/Library/Frameworks/IOSurface.framework/Versions/A/IOSurface'
with Cache(base.CACHE) as cache:
 for lib,names in [(cf,['_CFDictionaryCreateMutable','_CFNumberCreate','_CFDictionarySetValue','_CFRelease','_kCFTypeDictionaryKeyCallBacks','_kCFTypeDictionaryValueCallBacks']),(io,['_IOSurfaceCreate','_IOSurfaceCreateMachPort','_IOSurfaceLookupFromMachPort','_IOSurfaceGetBaseAddress','_IOSurfaceGetID','_kIOSurfaceWidth','_kIOSurfaceHeight','_kIOSurfaceBytesPerElement','_kIOSurfacePixelFormat'])]:
  for n in names:base.PRELUDE+=f'\n#define N{n} {cache.lookup(lib,n):#x}ULL\n'
base.PRELUDE+=r'''
typedef void* obj;
static void libs(){((obj(*)(const char*,int))N_dlopen)("/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",1);((obj(*)(const char*,int))N_dlopen)("/System/Library/Frameworks/IOSurface.framework/Versions/A/IOSurface",1);}
#define BASE(s) ((unsigned char*(*)(obj))N_IOSurfaceGetBaseAddress)(s)
#define SID(s) ((unsigned(*)(obj))N_IOSurfaceGetID)(s)
#define SET(k,v) {int n=v;obj num=((obj(*)(obj,int,void*))N_CFNumberCreate)(0,3,&n);((void(*)(obj,obj,obj))N_CFDictionarySetValue)(d,*(obj*)N_##k,num);((void(*)(obj))N_CFRelease)(num);}
static obj surface(){obj d=((obj(*)(obj,long,obj,obj))N_CFDictionaryCreateMutable)(0,0,(obj)N_kCFTypeDictionaryKeyCallBacks,(obj)N_kCFTypeDictionaryValueCallBacks);SET(kIOSurfaceWidth,4);SET(kIOSurfaceHeight,3);SET(kIOSurfaceBytesPerElement,4);SET(kIOSurfacePixelFormat,0x42475241);return ((obj(*)(obj))N_IOSurfaceCreate)(d);}
typedef struct{H h;unsigned count,name,p1;unsigned short p2;unsigned char disposition,type;unsigned ident;}__attribute__((packed)) SurfaceMessage;
typedef struct{SurfaceMessage m;char trailer[128];} SurfaceReceive;
'''
with tempfile.TemporaryDirectory() as tmp:
 r=pathlib.Path(tmp)/'Test.app/Contents/MacOS';r.mkdir(parents=True)
 child=base.compile_guest(r,'Child',r'''
int main(){libs();obj s=surface();if(!s)return 71;BASE(s)[0]=17;unsigned server=0;if(LOOKUP(BOOT,"test.surface",&server))return 72;unsigned reply=port_with_send(),port=((unsigned(*)(obj))N_IOSurfaceCreateMachPort)(s);if(!port)return 73;SurfaceMessage m={{0x80000000u|19u|(21u<<8),sizeof(m),server,reply,0,80},1,port,0,0,19,0,SID(s)};if(MSG(&m,1,sizeof(m),0,0,0,0))return 74;PlainRecv ack={0};if(MSG(&ack,2,0,sizeof(ack),reply,0,0)||ack.m.h.id!=81)return 75;if(BASE(s)[0]!=77)return 76;BASE(s)[1]=99;return 21;}
''')
 parent=base.compile_guest(r,'Parent',r'''
int main(){libs();unsigned service=port_with_send();if(!service||REGISTER(BOOT,"test.surface",service))return 51;int pid=-1,status=-1;char*argv[]={"child",0},*env[]={0};if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 52;SurfaceReceive incoming={0};if(MSG(&incoming,2,0,sizeof(incoming),service,0,0))return 53;obj s=((obj(*)(unsigned))N_IOSurfaceLookupFromMachPort)(incoming.m.name);if(!s||SID(s)!=incoming.m.ident)return 54;if(BASE(s)[0]!=17)return 55;BASE(s)[0]=77;Plain ack={{18,sizeof(Plain),incoming.m.h.remote,0,0,81},{0}};if(MSG(&ack,1,sizeof(ack),0,0,0,0))return 56;if(WAIT(pid,&status,0)!=pid||status!=(21<<8))return 57;if(BASE(s)[0]!=77||BASE(s)[1]!=99)return 58;return 42;}
'''.replace('CHILD',str(child)))
 result=base.run(parent,r,base.ProcessSupport(spawn_children=True));print('exit',result.get('exitCode'),'error',result.get('error'));assert result.get('exitCode')==42
