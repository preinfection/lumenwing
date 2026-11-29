"""Actual SkyLight current-mode lookup must initialize a CALocalDisplay timer.

This tests Apple framework execution and the stand-in's display data. It does
not measure Xcode, GPU rendering, frame delivery or Windows presentation.
"""
import json
import os
import runpy
import struct
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
fixture=runpy.run_path(str(ROOT/'tests/arm64-ca-companion-test.py'))


class DisplayMode(unittest.TestCase):
    def test_real_skylight_current_mode_resolves_and_supplies_refresh_period(self):
        from dyld_cache import Cache
        from arm64_progress import Table
        sky='/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/SkyLight'
        with Cache(fixture['native'].CACHE) as cache:
            table=Table(cache.image(sky))
            address=next(a for a,s in zip(table.addresses,table.strings)
                         if table.text(s)=='__ZL20SLSGetCALocalDisplayi')
        source=fixture['native'].RAW+f'\n#define LOCAL_DISPLAY {address:#x}ULL\n'+r'''
static void text(const char*s){long n=0;while(s[n])n++;int e;sys(4,1,(long)s,n,0,0,0,&e);}
static void number(unsigned long v){char b[32];int n=31;b[n]=0;do{b[--n]='0'+v%10;v/=10;}while(v);text(b+n);text("\n");}
int main(void){
 void*(*open)(const char*,int)=(void*)N_dlopen;
 void*(*symbol)(void*,const char*)=(void*)N_dlsym;
 void*qc=open("/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore",1);
 void*sky=open("/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/SkyLight",1);
 void*objc=open("/usr/lib/libobjc.A.dylib",1);
 if(!qc||!sky||!objc)return 90;
 int(*current)(unsigned,int*)=symbol(sky,"SLSGetCurrentDisplayMode");
 int(*info)(unsigned,int,void*,int)=symbol(sky,"SLSGetDisplayModeDescriptionOfLength");
 void*(*selector)(const char*)=symbol(objc,"sel_registerName");
 void*send=symbol(objc,"objc_msgSend");
 if(!current||!info||!selector||!send)return 91;
 int mode=-1;static unsigned char description[0xd4];
 if(current(1,&mode)||info(1,mode,description,sizeof(description)))return 92;
 text("MODE=");number(mode);
 void*display=((void*(*)(unsigned))LOCAL_DISPLAY)(1);
 if(!display)return 93;
 union {double d;unsigned long u;} period;
 period.d=((double(*)(void*,void*))send)(display,selector("refreshRate"));
 text("PERIOD_BITS=");number(period.u);
 return 42;
}
'''
        with patch.dict(os.environ,dict(LUMENWING_INPUT_DIR='',LUMENWING_LIVE_DIR='',LUMENWING_HOST_VBLANK_FILE='',LUMENWING_HOST_VBLANK_PAGE='0')):
            result=fixture['source_guest'](source,['_dlopen','_dlsym'],memory_mb=2048)
        self.assertEqual(result.get('exitCode'),42,result.get('error'))
        lines=dict(line.split('=',1) for line in result['stdout'].splitlines() if '=' in line)
        self.assertEqual(lines['MODE'],'0')
        period=struct.unpack('<d',int(lines['PERIOD_BITS']).to_bytes(8,'little'))[0]
        self.assertAlmostEqual(period,1/60,places=9)
        print(json.dumps(dict(real_skylight_mode_lookup=True,real_calocaldisplay_period_seconds=period)))

if __name__=='__main__':unittest.main(verbosity=2)
