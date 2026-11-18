#!/usr/bin/env python3
"""Real CoreText must resolve the fonts real Xcode's license body asks for. r49 drew that body in LastResort boxes because these files were missing from the OS files, and nothing failed.
A small guest, no window: real CTFontCreateWithName, the PostScript name it resolved to, and the glyph for 'A'. Needs the OS files; skipped without them."""
import importlib.util,subprocess,sys,tempfile,unittest
from pathlib import Path
HERE=Path(__file__).resolve().parent
TOOLS=Path('/root/macrun-tools')
ROOTS=[TOOLS/'xcode-system-resources-27.2',TOOLS/'mobiledevice-27.2/root',TOOLS/'os-files-27.2']
spec=importlib.util.spec_from_file_location('runtime_tests',HERE/'arm64-native-runtime-test.py')
tests=importlib.util.module_from_spec(spec);spec.loader.exec_module(tests)
SOURCE=tests.RAW+r'''
typedef const void *ref;
static void *(*open_library)(const char*,int);static void *(*symbol)(void*,const char*);
static long length(const char *s){long n=0;while(s[n])n++;return n;}
static void out(const char *s){int failed=0;sys(4,1,(long)s,length(s),0,0,0,&failed);}
static void number(long v){char t[24];int i=23;t[i]=0;if(!v)t[--i]='0';while(v){t[--i]='0'+v%10;v/=10;}out(t+i);}
int main(void){
    open_library=(void*)N_dlopen;symbol=(void*)N_dlsym;
    void *cf=open_library("/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",1);
    void *ct=open_library("/System/Library/Frameworks/CoreText.framework/Versions/A/CoreText",1);
    if(!cf||!ct)return 90;
    ref (*make)(ref,const char*,unsigned)=symbol(cf,"CFStringCreateWithCString");
    int (*get)(ref,char*,long,unsigned)=symbol(cf,"CFStringGetCString");
    ref (*font)(ref,double,const void*)=symbol(ct,"CTFontCreateWithName");
    ref (*post)(ref)=symbol(ct,"CTFontCopyPostScriptName");
    int (*glyphs)(ref,const unsigned short*,unsigned short*,long)=symbol(ct,"CTFontGetGlyphsForCharacters");
    if(!make||!get||!font||!post||!glyphs)return 91;
    static const char *names[]={"HelveticaNeue","TimesNewRomanPSMT","ArialMT","Helvetica",0};
    for(int i=0;names[i];i++){
        ref f=font(make(0,names[i],0x08000100),12.0,0);
        char name[256];name[0]=0;get(post(f),name,256,0x08000100);
        unsigned short c='A',g=0;int ok=glyphs(f,&c,&g,1);
        out(names[i]);out(" ");out(name);out(" ");number(ok);out(" ");number(g);out("\n");
    }
    return 42;
}'''

@unittest.skipUnless((TOOLS/'os-files-27.2').exists() and tests.CACHE.exists(),'OS files not provisioned')
class Fonts(unittest.TestCase):
    def test_license_body_fonts_resolve_to_themselves_with_real_glyphs(self):
        from dyld_cache import Cache
        with Cache(tests.CACHE) as cache:
            defines=''.join(f'#define N{n} {cache.lookup(tests.SYSTEM,n):#x}ULL\n' for n in ('_dlopen','_dlsym'))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'main.c').write_text(defines+SOURCE)
            subprocess.run([*tests.BASE,'-O1','-fno-stack-protector','-fno-builtin','-Wl,-e,_main',str(root/'main.c'),'-o',str(root/'main')],check=True,capture_output=True,text=True)
            result=tests.runtime.run_image(root/'main',library_root=[root,*ROOTS],host_bridge=True,shared_cache=str(tests.CACHE),unsigned_pac=True,native_runtime=True,instructions=10**12,timeout_us=240000000,memory_mb=4096)
        self.assertEqual(result.get('exitCode'),42,str(result.get('error'))[:300])
        rows=[line.split(' ') for line in str(result.get('stdout')).splitlines() if line]
        self.assertEqual(len(rows),4)
        for asked,resolved,ok,glyph in rows:
            self.assertEqual(resolved,asked);self.assertEqual(ok,'1');self.assertNotEqual(glyph,'0')
        self.assertEqual([r['path'] for r in result.get('missingFiles',[]) if '/Library/Fonts/' in r['path'] and r['path'].endswith(('.ttc','.ttf','.otf'))],[])

if __name__=='__main__':unittest.main(verbosity=2)
