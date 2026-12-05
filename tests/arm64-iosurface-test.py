"""Unmodified Apple IOSurface API on real shared CPU buffers; pixels are SYNTHETIC fixtures."""
import ctypes,importlib.util,json,os,pathlib,plistlib,struct,subprocess,sys,tempfile,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'wsl'))
spec=importlib.util.spec_from_file_location('surface_experiment',ROOT/'wsl/arm64-experiment.py')
runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
from arm64_surface_frames import Reader
IOSURFACE='/System/Library/Frameworks/IOSurface.framework/Versions/A/IOSurface'
CF='/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation'
CACHE='/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e'
SOURCE=r'''
typedef void* obj;typedef unsigned long u64;typedef unsigned u32;
#define SET(k,v) do {int n=v;obj num=((obj(*)(obj,int,const void*))N_CFNumberCreate)(0,3,&n);((void(*)(obj,obj,obj))N_CFDictionarySetValue)(d,*(obj*)N_##k,num);((void(*)(obj))N_CFRelease)(num);}while(0)
int main(void){
 obj d=((obj(*)(obj,long,void*,void*))N_CFDictionaryCreateMutable)(0,0,(void*)N_kCFTypeDictionaryKeyCallBacks,(void*)N_kCFTypeDictionaryValueCallBacks);
 SET(kIOSurfaceWidth,4);SET(kIOSurfaceHeight,3);SET(kIOSurfaceBytesPerElement,4);SET(kIOSurfacePixelFormat,0x42475241);
 obj s=((obj(*)(obj))N_IOSurfaceCreate)(d);if(!s)return 90;
 if(((u64(*)(obj))N_IOSurfaceGetWidth)(s)!=4||((u64(*)(obj))N_IOSurfaceGetHeight)(s)!=3)return 97;
 if(((u64(*)(obj))N_IOSurfaceGetBytesPerRow)(s)!=64||((u64(*)(obj))N_IOSurfaceGetAllocSize)(s)<192)return 98;
#if DRAW
 u32 seed=0;if(((int(*)(obj,u32,u32*))N_IOSurfaceLock)(s,0,&seed))return 91;
 unsigned char*p=((void*(*)(obj))N_IOSurfaceGetBaseAddress)(s);if(!p)return 92;
 u64 stride=((u64(*)(obj))N_IOSurfaceGetBytesPerRow)(s);
 for(unsigned y=0;y<3;y++)for(unsigned x=0;x<4;x++){u64 i=y*stride+x*4;p[i]=x*30;p[i+1]=y*50;p[i+2]=80;p[i+3]=255;}
 if(((int(*)(obj,u32,u32*))N_IOSurfaceUnlock)(s,0,&seed))return 93;
 /* r69: real CoreImage's own request, 80 bytes per row, not a multiple of 64. */
 {obj first=d;d=((obj(*)(obj,long,void*,void*))N_CFDictionaryCreateMutable)(0,0,(void*)N_kCFTypeDictionaryKeyCallBacks,(void*)N_kCFTypeDictionaryValueCallBacks);
  SET(kIOSurfaceWidth,36);SET(kIOSurfaceHeight,40);SET(kIOSurfaceBytesPerElement,2);SET(kIOSurfaceBytesPerRow,80);SET(kIOSurfacePixelFormat,1279340600);
  obj image=((obj(*)(obj))N_IOSurfaceCreate)(d);if(!image)return 116;
  if(((unsigned long(*)(obj))N_IOSurfaceGetBytesPerRow)(image)!=80)return 117;d=first;}
 /* r68: real CA::Render::Surface. */
 ((void(*)(obj))N_IOSurfaceIncrementUseCount)(s);((void(*)(obj))N_IOSurfaceIncrementUseCount)(s);
 if(((int(*)(obj))N_IOSurfaceGetUseCount)(s)!=2)return 114;
 ((void(*)(obj))N_IOSurfaceDecrementUseCount)(s);((void(*)(obj))N_IOSurfaceDecrementUseCount)(s);
 if(((int(*)(obj))N_IOSurfaceGetUseCount)(s)!=0)return 115;
 u32 old=9;if(((int(*)(obj,u32,u32*))N_IOSurfaceSetPurgeable)(s,3,&old)||old!=0)return 110;
 if(((int(*)(obj,u32,u32*))N_IOSurfaceSetPurgeable)(s,1,&old)||old!=0)return 111;
 if(((int(*)(obj,u32,u32*))N_IOSurfaceSetPurgeable)(s,3,&old)||old!=1)return 112;
 if(((int(*)(obj,u32,u32*))N_IOSurfaceSetPurgeable)(s,0,&old)||old!=1)return 113;
 if(((u32(*)(obj))N_IOSurfaceGetSeed)(s)!=seed)return 99;
 u32 port=((u32(*)(obj))N_IOSurfaceCreateMachPort)(s);if(!port)return 94;
 obj other=((obj(*)(u32))N_IOSurfaceLookupFromMachPort)(port);if(!other)return 95;
 if(((u32(*)(obj))N_IOSurfaceGetID)(s)!=((u32(*)(obj))N_IOSurfaceGetID)(other))return 96;
 unsigned char*q=((void*(*)(obj))N_IOSurfaceGetBaseAddress)(other);
 if(q!=p||q[2]!=80||q[2*stride+1]!=100)return 100;
 if(((int(*)(obj,u32,u32*))N_IOSurfaceLock)(s,0,&seed))return 101;
 p[0]=9;p[1]=8;p[2]=7;
 if(((int(*)(obj,u32,u32*))N_IOSurfaceUnlock)(s,0,&seed))return 102;
#endif
 return 42;
}'''

def guest(draw,frame_dir=None,source=None,extra_symbols=None,native_runtime=True):
    from dyld_cache import Cache
    import arm64_ipc
    symbols={IOSURFACE:['_IOSurfaceIncrementUseCount','_IOSurfaceDecrementUseCount','_IOSurfaceGetUseCount','_IOSurfaceSetPurgeable','_IOSurfaceCreate','_IOSurfaceGetID','_IOSurfaceGetBaseAddress','_IOSurfaceGetWidth','_IOSurfaceGetHeight','_IOSurfaceGetBytesPerRow','_IOSurfaceGetAllocSize','_IOSurfaceLock','_IOSurfaceUnlock','_IOSurfaceGetSeed','_IOSurfaceCreateMachPort','_IOSurfaceLookupFromMachPort','_kIOSurfaceWidth','_kIOSurfaceHeight','_kIOSurfaceBytesPerElement','_kIOSurfaceBytesPerRow','_kIOSurfacePixelFormat'],
             CF:['_CFDictionaryCreateMutable','_CFDictionarySetValue','_CFNumberCreate','_CFRelease','_kCFTypeDictionaryKeyCallBacks','_kCFTypeDictionaryValueCallBacks']}
    if extra_symbols:
        for path,names in extra_symbols.items():symbols.setdefault(path,[]).extend(names)
    with Cache(CACHE) as cache:defines=''.join(f'#define N{name} {cache.lookup(path,name):#x}ULL\n' for path,names in symbols.items() for name in names)
    original=arm64_ipc.IPCKernel;kernels=[]
    class Kernel(original):
        def __init__(self,*a,**kw):super().__init__(*a,**kw);kernels.append(self)
        def record(self,event):
            super().record(event)
            if frame_dir is not None and event.get('kind')=='iosurface' and event.get('action')=='create' and event.get('id')==1:
                assert self.iosurfaces.publish(event['id'],window_id=1,frame_dir=frame_dir,source='synthetic') is None
                assert not (pathlib.Path(frame_dir)/'current.json').exists()
    arm64_ipc.IPCKernel=Kernel
    try:
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder);contents=root/'SurfaceProbe.app/Contents';executable=contents/'MacOS/SurfaceProbe'
            executable.parent.mkdir(parents=True)
            (contents/'Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='org.macrun.SurfaceProbe',CFBundleExecutable='SurfaceProbe',CFBundlePackageType='APPL',CFBundleName='SurfaceProbe',CFBundleVersion='1')))
            (root/'main.c').write_text(defines+f'#define DRAW {int(draw)}\n'+(SOURCE if source is None else source));(root/'stub.S').write_text('.text\n.globl _stub_unused\n_stub_unused:\n ret\n')
            base=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld']
            subprocess.run([*base,'-dynamiclib','-Wl,-install_name,'+IOSURFACE,str(root/'stub.S'),'-o',str(root/'stub.dylib')],check=True,capture_output=True)
            subprocess.run([*base,'-O1','-fno-stack-protector','-Wl,-e,_main','-Wl,-needed_library,'+str(root/'stub.dylib'),str(root/'main.c'),'-o',str(executable)],check=True,capture_output=True)
            # This API fixture has its own real .app bundle. It does not need
            # a full system-resource tree or claim an AppKit launch.
            try:result=runtime.run_image(executable,library_root=root,host_bridge=True,shared_cache=CACHE,unsigned_pac=True,native_runtime=native_runtime,memory_mb=32768 if native_runtime else 1024,instructions=10**11 if native_runtime else 5000000,timeout_us=30000000)
            except runtime.ExecutionBlocked as error:
                error.add_note(json.dumps(dict(context=error.result.get('blockedContext'),traps=error.result.get('machTraps',[])[-12:]),default=str))
                raise
        return result,kernels[-1]
    finally:arm64_ipc.IPCKernel=original

class NativeSurfaceTests(unittest.TestCase):
    def test_native_primary_hid_usage_matches_no_physical_chassis_device(self):
        result,_=guest(False,source=r'''
typedef void* obj;
int main(void){
    obj matching=((obj(*)(const char*))N_IOServiceMatching)("IOHIDDevice");
    if(!matching)return 90;
    const char *keys[]={"PrimaryUsagePage","PrimaryUsage"};
    int values[]={1,11};
    for(int i=0;i<2;i++){
        obj key=((obj(*)(obj,const char*,unsigned))N_CFStringCreateWithCString)(0,keys[i],0x08000100);
        obj value=((obj(*)(obj,int,const void*))N_CFNumberCreate)(0,3,&values[i]);
        if(!key||!value)return 91;
        ((void(*)(obj,obj,obj))N_CFDictionarySetValue)(matching,key,value);
        ((void(*)(obj))N_CFRelease)(key);
        ((void(*)(obj))N_CFRelease)(value);
    }
    return ((unsigned(*)(unsigned,obj))N_IOServiceGetMatchingService)(0,matching)?92:42;
}''',extra_symbols={CF:['_CFStringCreateWithCString'],
                    '/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit':['_IOServiceMatching','_IOServiceGetMatchingService']})
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_unavailable_device_tree_plane_has_no_iterator(self):
        result,kernel=guest(False,source=r'''
int main(void){
    unsigned iterator=0;
    int result=((int(*)(unsigned,const char*,unsigned,unsigned*))N_IORegistryCreateIterator)(0,"IODeviceTree",1,&iterator);
    return (unsigned)result==0xe00002c2U&&!iterator?42:90;
}''',extra_symbols={'/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit':['_IORegistryCreateIterator']},native_runtime=False)
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_unpublished_registry_entry_id_has_no_service(self):
        result,kernel=guest(False,source=r'''
int main(void){
    void* matching=((void*(*)(unsigned long))N_IORegistryEntryIDMatching)(778835616971358210UL);
    if(!matching)return 90;
    unsigned iterator=0;
    if(((int(*)(unsigned,void*,unsigned*))N_IOServiceGetMatchingServices)(0,matching,&iterator)||!iterator)return 91;
    if(((unsigned(*)(unsigned))N_IOIteratorNext)(iterator))return 92;
    return 42;
}''',extra_symbols={'/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit':['_IORegistryEntryIDMatching','_IOServiceGetMatchingServices','_IOIteratorNext']})
        self.assertEqual(result['exitCode'],42,result.get('error'))

    def test_native_power_connection_close_releases_the_real_connection(self):
        from unittest.mock import patch
        with patch.dict(os.environ,{'LUMENWING_SIM_PROCESSES':'1'}):
            result,kernel=guest(False,source=r'''
int main(void){
    void* matching=((void*(*)(const char*))N_IOServiceMatching)("IOPMrootDomain");if(!matching)return 90;
    unsigned service=((unsigned(*)(unsigned,void*))N_IOServiceGetMatchingService)(0,matching),connection=0;
    if(!service||((int(*)(unsigned,unsigned,unsigned,unsigned*))N_IOServiceOpen)(service,*(unsigned*)N_mach_task_self_,0,&connection)||!connection)return 91;
    if(((int(*)(unsigned))N_IOServiceClose)(connection))return 92;
    return 42;
}''',extra_symbols={'/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit':['_IOServiceMatching','_IOServiceGetMatchingService','_IOServiceOpen','_IOServiceClose'],
                    '/usr/lib/libSystem.B.dylib':['_mach_task_self_']})
        self.assertEqual(result['exitCode'],42,result.get('error'))
        closes=[e for e in result['machTraps'] if e.get('action')=='power client closed']
        self.assertEqual(len(closes),1)

    def test_native_shared_event_listeners_register_and_unregister_independently(self):
        result,kernel=guest(False,source=r'''
typedef void* obj;
static obj send(obj target,const char* name){
    obj sel=((obj(*)(const char*))N_sel_registerName)(name);
    return ((obj(*)(obj,obj))N_objc_msgSend)(target,sel);
}
int main(void){
    obj cls=((obj(*)(const char*))N_objc_getClass)("IOSurfaceSharedEventListener");if(!cls)return 90;
    obj first=send(send(cls,"alloc"),"init"),second=send(send(cls,"alloc"),"init");
    if(!first||!second||first==second)return 91;
    send(first,"release");send(second,"release");return 42;
}''',extra_symbols={'/usr/lib/libobjc.A.dylib':['_objc_getClass','_sel_registerName','_objc_msgSend']})
        self.assertEqual(result['exitCode'],42,result.get('error'))
        records=[e for e in result['machTraps'] if e.get('action','').startswith('surface event listener ')]
        self.assertEqual([e['action'] for e in records],['surface event listener registered']*2+['surface event listener removed']*2)
        self.assertEqual({e['listener'] for e in records[:2]},{e['listener'] for e in records[2:]})
        self.assertFalse(any(p.get('client',{}).get('event_listeners') for p in kernel.ports.values()))

    def test_native_surface_memory_mach_port_lookup_and_synthetic_export(self):
        with tempfile.TemporaryDirectory() as subscribed:
            result,kernel=guest(True,subscribed);self.assertEqual(result['exitCode'],42)
            # Both real guest unlocks publish through the production subscription.
            streamed=Reader(subscribed,allow_synthetic=True).poll()
            self.assertEqual(streamed.metadata['sequence'],2)
            self.assertEqual(streamed.pixels[:4],bytes((9,8,7,255)))
        manager=kernel.iosurfaces;surface=manager.get(1)
        self.assertTrue(surface.has_writes);self.assertEqual(surface.seed,3)
        raw=ctypes.string_at(surface.region.address,192)
        for y in range(3):
            for x in range(4):self.assertEqual(raw[y*64+x*4:y*64+x*4+4],bytes((9,8,7,255)) if x==y==0 else bytes((x*30,y*50,80,255)))
        with tempfile.TemporaryDirectory() as temporary:
            folder=os.environ.get('LUMENWING_SURFACE_TEST_EXPORT',temporary)
            manager.publish(1,window_id=1,frame_dir=folder,source='synthetic')
            with self.assertRaisesRegex(ValueError,'Synthetic frame rejected'):Reader(folder).poll()
            reader=Reader(folder,allow_synthetic=True);frame=reader.poll()
            self.assertEqual(frame.pixels,raw);self.assertEqual(frame.metadata['source'],'synthetic');self.assertIsNone(reader.poll())
            self.assertIsNone(manager.publish(1,window_id=1,frame_dir=folder,source='synthetic'))
            ctypes.memmove(surface.region.address,bytes((6,5,4,255)),4)
            manager.publish(1,window_id=1,frame_dir=folder,source='synthetic')
            self.assertEqual(reader.poll().pixels[:4],bytes((6,5,4,255)))
        ports=[e for e in result['machTraps'] if e.get('kind')=='iosurface' and e.get('action')=='create Mach port']
        self.assertIs(manager.from_port(int(ports[0]['port'],16)),surface)

    def test_allocation_without_guest_writes_publishes_nothing(self):
        result,kernel=guest(False);self.assertEqual(result['exitCode'],42)
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(kernel.iosurfaces.publish(1,window_id=1,frame_dir=folder))
            self.assertFalse((pathlib.Path(folder)/'current.json').exists())
            self.assertIsNone(Reader(folder).poll())

class SurfaceNotify(unittest.TestCase):
    # r76's real bytes, from real RenderBox's SurfacePool through real IOSurfaceClientSetSurfaceNotify, in a real icon service.
    REAL=bytes.fromhex('0100000003a6000000000000000014000000000001000000030000000000000000000000bca1638701000000c0b1c58074000000110000000000000018000000bca1638701000000c0b1c58074000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000')
    def iokit(self):
        import types
        from arm64_iokit import IOKit
        kernel=types.SimpleNamespace(record=lambda event:None,ports={})
        def new_port(kind,**fields):
            kernel.ports[len(kernel.ports)+0x100]=dict(kind=kind,urefs=1,**fields);return len(kernel.ports)+0xff
        kernel.new_port=new_port
        return IOKit(kernel)
    def test_registering_for_notifications_is_kept_and_answered_with_nothing(self):
        client=dict(cls='IOSurfaceRootUserClient');port=dict(kind='iokit_connect',client=client)
        complex_reply,reply=self.iokit().rpc(port,0x100,2866,0,self.REAL)
        self.assertFalse(complex_reply);self.assertEqual(reply[8:12],bytes(4)) # RetCode 0
        self.assertEqual(client['surface_notify']['wake'],0xa603)
    def test_any_other_async_method_stops_by_name(self):
        port=dict(kind='iokit_connect',client=dict(cls='IOSurfaceRootUserClient'))
        other=bytearray(self.REAL);other[52]=18
        with self.assertRaisesRegex(ValueError,'async method 18'):self.iokit().rpc(port,0x100,2866,0,bytes(other))
class Refused(unittest.TestCase):
    def test_a_refused_surface_is_named_in_the_live_folder_with_who_asked(self):
        import json,os,tempfile,types
        from arm64_iosurface import Manager,BAD_ARGUMENT
        events=[]
        kernel=types.SimpleNamespace(record=events.append,machine=types.SimpleNamespace(reg_read=lambda r:0))
        with tempfile.TemporaryDirectory() as live:
            os.environ['LUMENWING_LIVE_DIR']=live
            try:error,surface=Manager(kernel).create(dict(surfaces={}),dict(IOSurfaceWidth=0,IOSurfaceHeight=0,IOSurfaceBytesPerElement=4,IOSurfacePixelFormat=0x42475241))
            finally:del os.environ['LUMENWING_LIVE_DIR']
            self.assertEqual((error,surface),(BAD_ARGUMENT,None))
            line=json.loads(open(os.path.join(live,'iosurface-refused.jsonl')).read())
        self.assertEqual((line['action'],line['values']['IOSurfaceWidth']),('refused',0));self.assertEqual(events[0]['error'],hex(BAD_ARGUMENT))
class BulkAttachments(unittest.TestCase):
    # r70's real bytes, from real CoreImage.
    REAL=bytes(56)+bytes.fromhex('0000060000000000')+bytes(72)+bytes.fromhex('8400000000000000'+'2000000000000000'+'0100000000000000')
    def test_the_real_request_is_kept_on_its_surface(self):
        import types
        from arm64_iosurface import Manager
        surface=types.SimpleNamespace()
        result=Manager(types.SimpleNamespace()).connect_method(dict(surfaces={1:surface}),27,(),self.REAL,(0,0),0,0,(0,0))
        self.assertEqual(result,(0,b'',()));self.assertEqual(surface.bulk_attachments,self.REAL)
    def test_an_unknown_surface_stops_by_name(self):
        import types
        from arm64_iosurface import Manager
        with self.assertRaisesRegex(ValueError,'does not hold'):Manager(types.SimpleNamespace()).connect_method(dict(surfaces={}),27,(),self.REAL,(0,0),0,0,(0,0))
class ClientRelease(unittest.TestCase):
    def test_release_is_two_real_steps_and_the_surface_stays_held_after_the_first(self):
        import types
        from arm64_iosurface import BAD_ARGUMENT,Manager
        surface=types.SimpleNamespace(alloc_size=16384);manager=Manager(types.SimpleNamespace(record=lambda event:None));client=dict(surfaces={3:surface})
        self.assertEqual(manager.user_trap(client,4,[3,0,0,0,0,0]),0)
        self.assertIs(client['surfaces'][3],surface);self.assertFalse(hasattr(surface,'released'))
        self.assertEqual(manager.user_trap(client,5,[3,0,0,0,0,0]),0)
        self.assertEqual(client['surfaces'],{});self.assertTrue(surface.released)
        self.assertEqual(manager.user_trap(client,5,[3,0,0,0,0,0]),BAD_ARGUMENT)
class Purgeable(unittest.TestCase):
    def test_real_coreimages_0x101_is_volatile_and_a_new_flag_stops_by_name(self):
        import types
        from arm64_iosurface import Manager
        surface=types.SimpleNamespace();manager=Manager(types.SimpleNamespace());client=dict(surfaces={1:surface})
        self.assertEqual(manager.connect_method(client,20,(1,0x101),b'',(0,0),0,1,(0,0)),(0,b'',(0,)))
        self.assertEqual(surface.purgeable,1)
        self.assertEqual(manager.connect_method(client,20,(1,0),b'',(0,0),0,1,(0,0)),(0,b'',(1,)))
        self.assertEqual(manager.connect_method(client,20,(1,2),b'',(0,0),0,1,(0,0)),(0,b'',(0,)))
        self.assertEqual(manager.connect_method(client,20,(1,3),b'',(0,0),0,1,(0,0)),(0,b'',(2,)))
        with self.assertRaisesRegex(ValueError,'not implemented'):manager.connect_method(client,20,(1,0x401),b'',(0,0),0,1,(0,0))
class SetValue(unittest.TestCase):
    # The real bytes of r68's stop 1: real QuartzCore naming the surface of a real CoreUI image.
    REAL=bytes.fromhex('010000000000000000000000d30000000200008216000009436f7265554920696d61676520494f5375726661636500000d000089494f537572666163654e616d65000000')
    def test_the_real_request_reads_as_surface_key_value(self):
        from arm64_iosurface import set_value_request
        self.assertEqual(set_value_request(self.REAL),(1,'IOSurfaceName','CoreUI image IOSurface'))
    def test_a_number_value_reads_as_a_number(self):
        # r70: real CoreImage sets a number. Item words as measured: 0x04000020, then 8 bytes of payload.
        import struct
        from arm64_iosurface import set_value_request
        key=b'SomeKey\0'
        request=struct.pack('<I',7)+bytes(8)+struct.pack('<II',0xd3,0x82000002)+struct.pack('<IQ',0x04000020,5)+struct.pack('<I',0x89000000|len(key))+key
        self.assertEqual(set_value_request(request),(7,'SomeKey',5))
    def test_another_shape_stops_by_name(self):
        from arm64_iosurface import set_value_request
        with self.assertRaisesRegex(ValueError,'is not implemented'):set_value_request(self.REAL[:12]+bytes(16))
if __name__=='__main__':unittest.main(verbosity=2)
