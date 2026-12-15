"""IOSurface attachment values captured from the native simulator renderer."""
import importlib.util,struct,sys,unittest
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl'),'/root/macrun-tools/arm64-deps']
from arm64_iosurface import set_value_request

CAPTURE=bytes.fromhex('110000000000000000000000d300000002000082010000010c000008696f6b69742d666c6f6174000800008a00000000000008402c0000896b5061706572626f617264494f537572666163654465766963655363616c6550726f706572746965734b6579')

def request(value,size):
    name=b'headroom\0'
    return struct.pack('<3I3I',17,0,0,0xd3,0x82000002,0x01000001)+struct.pack('<I',0x0800000c)+b'iokit-float\0'+struct.pack('<I',0x8a000000|size)+value+struct.pack('<I',0x89000000|len(name))+name+b'\0'*3

class AttachmentValues(unittest.TestCase):
    def test_native_device_scale_double_capture(self):
        self.assertEqual(set_value_request(CAPTURE),(17,'kPaperboardIOSurfaceDeviceScalePropertiesKey',3.0))

    def test_existing_headroom_float_and_new_double_retain_precision(self):
        for size,fmt,value in ((4,'<f',1.25),(8,'<d',1.0000000000000002)):
            with self.subTest(size=size):
                self.assertEqual(set_value_request(request(struct.pack(fmt,value),size)),(17,'headroom',value))

    def test_malformed_float_width_and_truncated_payload_are_rejected(self):
        with self.assertRaises(ValueError):set_value_request(request(b'\0'*12,12))
        for size in range(40,52):
            with self.subTest(length=size):
                with self.assertRaises(ValueError):set_value_request(CAPTURE[:size])

    def test_unknown_dictionary_symbol_is_rejected(self):
        with self.assertRaises(ValueError):set_value_request(CAPTURE.replace(b'iokit-float',b'other-float'))

@unittest.skipUnless(Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e').exists(),'Apple cache not provisioned')
class NativeAttachments(unittest.TestCase):
    def test_native_iosurface_client_serializes_both_float_widths(self):
        spec=importlib.util.spec_from_file_location('surface_fixture',Path(__file__).with_name('arm64-iosurface-test.py'))
        fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
        result,kernel=fixture.guest(False,source=r'''
typedef void *obj;
int main(void){
    obj d=((obj(*)(obj,long,void*,void*))N_CFDictionaryCreateMutable)(0,0,(void*)N_kCFTypeDictionaryKeyCallBacks,(void*)N_kCFTypeDictionaryValueCallBacks);
    obj keys[]={*(obj*)N_kIOSurfaceWidth,*(obj*)N_kIOSurfaceHeight,*(obj*)N_kIOSurfaceBytesPerElement};
    for(int i=0;i<3;i++){int n=4;obj value=((obj(*)(obj,int,const void*))N_CFNumberCreate)(0,3,&n);((void(*)(obj,obj,obj))N_CFDictionarySetValue)(d,keys[i],value);}
    obj surface=((obj(*)(obj))N_IOSurfaceCreate)(d);if(!surface)return 90;
    float headroom=1.25f;double scale=3.0;
    const char *names[]={"headroom","kPaperboardIOSurfaceDeviceScalePropertiesKey"};
    for(int i=0;i<2;i++){
        obj key=((obj(*)(obj,const char*,unsigned))N_CFStringCreateWithCString)(0,names[i],0x08000100);
        obj value=((obj(*)(obj,int,const void*))N_CFNumberCreate)(0,i?13:12,i?(void*)&scale:(void*)&headroom);
        ((void(*)(obj,obj,obj))N_IOSurfaceSetValue)(surface,key,value);
    }
    return 42;
}''',extra_symbols={fixture.CF:['_CFStringCreateWithCString'],fixture.IOSURFACE:['_IOSurfaceSetValue']})
        self.assertEqual(result.get('exitCode'),42,result.get('error'))
        values={e['key']:e['value'] for e in kernel.events if e.get('kind')=='iosurface' and e.get('action')=='set value'}
        self.assertEqual(values['headroom'],1.25)
        self.assertEqual(values['kPaperboardIOSurfaceDeviceScalePropertiesKey'],3.0)

if __name__=='__main__':unittest.main()
