"""Laptop only. Requires the full ARM64 compiler harness and Apple libSystem."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('spawn_base', Path(__file__).with_name('arm64-spawn-test.py'))
spawn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spawn)
spawn.base.SYMBOLS.extend(['_posix_spawn_file_actions_addchdir_np', '_posix_spawn_file_actions_addopen'])
spawn.base.PRELUDE += r"""
#define CD ((int(*)(void**,const char*))N_posix_spawn_file_actions_addchdir_np)
#define ADD ((int(*)(void**,int,const char*,int,unsigned))N_posix_spawn_file_actions_addopen)
"""


class GuestActions(unittest.TestCase):
    def run_guest(self, source, *, via_child=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'Tools.app/Contents/MacOS'
            (root/'start/child').mkdir(parents=True)
            (root/'start/child/f').write_bytes(b'Z')
            (root/'start/wrong').write_bytes(b'X')
            spawn.compile_guest(root, 'Child', r'''int main(void){
                char c=0;
                if(READ(9,&c,1)!=1||c!='Z')return 81;
                int fd=OPEN("f",0);
                if(fd<0||READ(fd,&c,1)!=1||c!='Z')return 82;
                return 42;
            }''')
            source = source.replace('START', str(root/'start')).replace('CHILD', str(root/'Child'))
            if via_child:
                # Run SETEXEC from a client of the bootstrap service. The
                # harness parent owns that service and cannot replace itself.
                helper = spawn.compile_guest(root, 'Client', source)
                source = r'''int main(void){
                    char *av[]={"client",0},*env[]={0}; int pid=-1,s;
                    if(PSPAWN(&pid,"CLIENT",0,0,av,env)||WAIT(pid,&s,0)!=pid)return 76;
                    return (s & 255) ? 77 : (s >> 8);
                }'''.replace('CLIENT',str(helper))
            result = spawn.run(spawn.compile_guest(root, 'Parent', source), root,
                               spawn.ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'], 42, result.get('stderr'))

    def test_ordered_spawn_and_parent_isolation(self):
        self.run_guest(r'''int main(void){
            void *fa=0; char *av[]={"kid",0},*env[]={0}; int pid=-1,s=-1;
            if(FA_INIT(&fa)||CD(&fa,"START")||CD(&fa,"child")||CD(&fa,"../child"))return 70;
            if(ADD(&fa,9,"f",0,0)||FA_DUP2(&fa,9,9))return 71;
            if(PSPAWN(&pid,"CHILD",&fa,0,av,env)||WAIT(pid,&s,0)!=pid)return 72;
            char c;
            if(READ(9,&c,1)!=-1||OPEN("f",0)>=0)return 73;
            return s==(42<<8)?42:74;
        }''')

    def test_missing_and_invalid_target_no_child(self):
        self.run_guest(r'''int main(void){
            void *a=0,*b=0; char *av[]={"kid",0},*env[]={0}; int pid=-1,s;
            if(FA_INIT(&a)||CD(&a,"START")||CD(&a,"child")||ADD(&a,9,"wrong",0,0))return 70;
            if(PSPAWN(&pid,"CHILD",&a,0,av,env)!=2||pid!=-1)return 71;
            if(FA_INIT(&b))return 72;
            int e=FA_DUP2(&b,1,-1);
            if(!e)e=PSPAWN(&pid,"CHILD",&b,0,av,env);
            if(e!=9||pid!=-1||WAIT(-1,&s,0)!=-1||ERRNO!=10)return 73;
            return 42;
        }''')

    def test_setexec_final_directory(self):
        self.run_guest(r'''int main(void){
            int (*init)(void**)=(void*)N_posix_spawnattr_init;
            int (*flags)(void**,short)=(void*)N_posix_spawnattr_setflags;
            void *fa=0,*attr=0; char *av[]={"kid",0},*env[]={0}; int pid=-1;
            if(FA_INIT(&fa)||CD(&fa,"START")||CD(&fa,"child")||ADD(&fa,9,"f",0,0))return 70;
            if(init(&attr)||flags(&attr,0x40))return 71;
            PSPAWN(&pid,"CHILD",&fa,&attr,av,env);
            return 72;
        }''', via_child=True)


if __name__ == '__main__':
    unittest.main()
