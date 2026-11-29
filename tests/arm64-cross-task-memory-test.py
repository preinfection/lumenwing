"""Original Apple Mach calls share live pages across two real guest processes."""
import importlib.util,pathlib,tempfile,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('spawn_fixture',ROOT/'tests/arm64-spawn-test.py')
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
base=fixture.base
base.SYMBOLS+=['_mach_vm_allocate','_mach_vm_deallocate','_mach_make_memory_entry','_mach_vm_map']
base.PRELUDE+=r'''
typedef unsigned long U64;
#define ALLOC ((int(*)(unsigned,U64*,U64,int))N_mach_vm_allocate)
#define FREE ((int(*)(unsigned,U64,U64))N_mach_vm_deallocate)
#define ENTRY ((int(*)(unsigned,U64*,U64,int,unsigned*,unsigned))N_mach_make_memory_entry)
#define MAP ((int(*)(unsigned,U64*,U64,U64,int,unsigned,U64,int,int,int,int))N_mach_vm_map)
#define DROP ((int(*)(unsigned,unsigned,int,int))N_mach_port_mod_refs)
typedef struct{H h;unsigned count,name,p1;unsigned short p2;unsigned char disposition,type;}__attribute__((packed)) MemMessage;
typedef struct{MemMessage m;char trailer[128];}MemReceive;
'''

class SharedPages(unittest.TestCase):
    def test_original_calls_share_both_directions_and_survive_sender_exit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=pathlib.Path(temporary)/'Test.app/Contents/MacOS';root.mkdir(parents=True)
            base.compile_guest(root,'Child',r'''
int main(){unsigned server=0,entry=0;U64 source=0,size=147456;
 if(LOOKUP(BOOT,"test.live-memory",&server)||ALLOC(TASK,&source,size,1))return 71;
 volatile unsigned char*p=(void*)source;for(unsigned i=0;i<9;i++)p[i*16384]=(unsigned char)(17+i);
 if(ENTRY(TASK,&size,source,0x400003,&entry,0))return 72;
 unsigned reply=port_with_send();if(!reply)return 73;
 MemMessage message={{0x80000000u|19u|(21u<<8),sizeof(MemMessage),server,reply,0,80},1,entry,0,0,19,0};
 if(MSG(&message,1,sizeof(message),0,0,0,0))return 74;
 PlainRecv ack={0};if(MSG(&ack,2,0,sizeof(ack),reply,0,0)||ack.m.h.id!=81)return 75;
 if(p[0]!=77||p[size-1]!=88)return 76;
 p[16384]=99;
 if(FREE(TASK,source,size)||DROP(TASK,entry,0,-1))return 77;
 return 21;
}''')
            source=r'''
int main(){unsigned service=port_with_send();if(!service||REGISTER(BOOT,"test.live-memory",service))return 51;
 int pid=-1,status=-1;char*argv[]={"child",0},*env[]={0};
 if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 52;
 MemReceive incoming={0};if(MSG(&incoming,2,0,sizeof(incoming),service,0,0)||incoming.m.h.id!=80)return 53;
 U64 address=0,private_copy=0,denied=0,size=147456;unsigned entry=incoming.m.name;
 if(MAP(TASK,&denied,size,0,1,entry,0,0,7,7,1)!=17)return 60;
 if(MAP(TASK,&address,size,0,1,entry,0,0,3,3,1))return 54;
 if(MAP(TASK,&private_copy,size,0,1,entry,0,1,3,3,1))return 61;
 volatile unsigned char*copy=(void*)private_copy;copy[0]=111;
 volatile unsigned char*p=(void*)address;for(unsigned i=0;i<9;i++)if(p[i*16384]!=(unsigned char)(17+i))return 55;
 p[0]=77;p[size-1]=88;
 Plain ack={{18,sizeof(Plain),incoming.m.h.remote,0,0,81},{0}};
 if(MSG(&ack,1,sizeof(ack),0,0,0,0))return 56;
 if(WAIT(pid,&status,0)!=pid||status!=(21<<8))return 57;
 if(p[0]!=77||p[16384]!=99||p[size-1]!=88||copy[0]!=111||copy[16384]!=18)return 58;
 if(DROP(TASK,entry,0,-1)||p[16384]!=99||FREE(TASK,address,size)||FREE(TASK,private_copy,size))return 59;
 return 42;
}'''.replace('CHILD',str(root/'Child'))
            result=base.run(base.compile_guest(root,'Parent',source),root,base.ProcessSupport(spawn_children=True))
            self.assertEqual(result.get('exitCode'),42,result.get('error'))

if __name__=='__main__':unittest.main(verbosity=2)
