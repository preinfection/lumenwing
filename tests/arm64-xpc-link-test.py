"""Real Apple libxpc between two guest processes: a real listener in the parent, a real client in the child.

The blocks are laid out by hand, as the fixtures link no block runtime; libxpc and libdispatch call them as usual.
"""
import importlib.util,pathlib,tempfile,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('process_test',ROOT/'tests'/'arm64-process-test.py')
base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)
base.SYMBOLS+=['_xpc_dictionary_set_data','_xpc_dictionary_get_data','_posix_spawn','_waitpid','__NSConcreteGlobalBlock','_xpc_connection_create_mach_service','_xpc_connection_set_event_handler','_xpc_connection_resume','_xpc_connection_send_message',
               '_xpc_connection_send_message_with_reply_sync','_xpc_dictionary_create','_xpc_dictionary_create_reply','_xpc_dictionary_set_int64','_xpc_dictionary_get_int64','_xpc_get_type','__xpc_type_connection','__xpc_type_dictionary']
base.PRELUDE+=r"""
#define PSPAWN ((int(*)(int*,const char*,void*,void*,char**,char**))N_posix_spawn)
#define WAIT ((int(*)(int,int*,int))N_waitpid)
#define CONNECT ((void*(*)(const char*,void*,unsigned long))N_xpc_connection_create_mach_service)
#define HANDLER ((void(*)(void*,void*))N_xpc_connection_set_event_handler)
#define RESUME ((void(*)(void*))N_xpc_connection_resume)
#define SEND ((void(*)(void*,void*))N_xpc_connection_send_message)
#define SYNC ((void*(*)(void*,void*))N_xpc_connection_send_message_with_reply_sync)
#define DICT ((void*(*)(const char*const*,void*const*,unsigned long))N_xpc_dictionary_create)
#define REPLY ((void*(*)(void*))N_xpc_dictionary_create_reply)
#define SETI ((void(*)(void*,const char*,long))N_xpc_dictionary_set_int64)
#define GETI ((long(*)(void*,const char*))N_xpc_dictionary_get_int64)
#define TYPE ((void*(*)(void*))N_xpc_get_type)
#define SETD ((void(*)(void*,const char*,const void*,unsigned long))N_xpc_dictionary_set_data)
#define GETD ((const void*(*)(void*,const char*,unsigned long*))N_xpc_dictionary_get_data)
typedef struct{unsigned long reserved,size;}Desc;
typedef struct{void*isa;int flags,reserved;void*invoke;Desc*desc;}Block;
static Desc desc={0,sizeof(Block)};
#define BLOCK(fn) {(void*)N__NSConcreteGlobalBlock,1<<28,0,(void*)fn,&desc}
"""
ProcessSupport=base.ProcessSupport;run=base.run;compile_guest=base.compile_guest

class XPCLink(unittest.TestCase):
    def test_real_libxpc_request_and_reply_between_tasks(self):
        with tempfile.TemporaryDirectory() as name:
            root=pathlib.Path(name)/'Test.app/Contents/MacOS';root.mkdir(parents=True)
            compile_guest(root,'Child',r"""static void ignore(void*b,void*e){}
            static Block quiet=BLOCK(ignore);
            int main(){void*c=CONNECT("com.macrun.test.xpc",0,0);if(!c)return 60;
            HANDLER(c,&quiet);RESUME(c);
            void*m=DICT(0,0,0);SETI(m,"x",41);
            void*r=SYNC(c,m);if(!r)return 61;
            if(TYPE(r)!=(void*)N__xpc_type_dictionary)return 62;
            return GETI(r,"answer")==42?35:63;}""")
            source=r"""static void on_message(void*b,void*m){
              if(TYPE(m)!=(void*)N__xpc_type_dictionary)return;
              void*r=REPLY(m);if(!r)return;SETI(r,"answer",GETI(m,"x")+1);
              extern void*peer_of(void);SEND(peer_of(),r);}
            static Block message=BLOCK(on_message);static void*peer;
            void*peer_of(void){return peer;}
            static void on_peer(void*b,void*p){
              if(TYPE(p)!=(void*)N__xpc_type_connection)return;
              peer=p;HANDLER(p,&message);RESUME(p);}
            static Block listen=BLOCK(on_peer);
            int main(){void*l=CONNECT("com.macrun.test.xpc",0,1);if(!l)return 50;
            HANDLER(l,&listen);RESUME(l);
            int pid=-1,status=0;char*argv[]={"kid",0},*env[]={0};
            if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 51;
            if(WAIT(pid,&status,0)!=pid)return 52;
            return status==(35<<8)?10:53;}""".replace('CHILD',str(root/'Child'))
            result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],10,(result.get('stderr'),result.get('childProcesses'),[h for h in result.get('hostCalls',[]) if h.get('kind')=='bootstrap'][-6:]))
    def test_a_large_real_xpc_value_crosses_tasks_as_a_memory_entry(self):
        # Real libxpc sends large data as a copied Mach memory entry, which real IconServices needs between tasks. Every byte is checked by the receiver, both ways.
        with tempfile.TemporaryDirectory() as name:
            root=pathlib.Path(name)/'Test.app/Contents/MacOS';root.mkdir(parents=True)
            compile_guest(root,'Child',r"""static void ignore(void*b,void*e){}
            static Block quiet=BLOCK(ignore);static unsigned char blob[200000];
            int main(){void*c=CONNECT("com.macrun.test.xpc",0,0);if(!c)return 60;
            HANDLER(c,&quiet);RESUME(c);
            for(int i=0;i<200000;i++)blob[i]=(unsigned char)(i*7+3);
            void*m=DICT(0,0,0);SETD(m,"blob",blob,200000);
            void*r=SYNC(c,m);if(!r)return 61;
            if(TYPE(r)!=(void*)N__xpc_type_dictionary)return 62;
            if(GETI(r,"good")!=200000)return 63;
            unsigned long size=0;const unsigned char*back=GETD(r,"back",&size);
            if(!back||size!=100000)return 64;
            for(int i=0;i<100000;i++)if(back[i]!=(unsigned char)(i*5+1))return 65;
            return 35;}""")
            source=r"""static unsigned char reply_blob[100000];static void on_message(void*b,void*m){
              if(TYPE(m)!=(void*)N__xpc_type_dictionary)return;
              void*r=REPLY(m);if(!r)return;
              unsigned long size=0;const unsigned char*data=GETD(m,"blob",&size);long good=0;
              if(data)for(unsigned long i=0;i<size;i++)if(data[i]==(unsigned char)(i*7+3))good++;
              SETI(r,"good",good);
              for(int i=0;i<100000;i++)reply_blob[i]=(unsigned char)(i*5+1);
              SETD(r,"back",reply_blob,100000);
              extern void*peer_of(void);SEND(peer_of(),r);}
            static Block message=BLOCK(on_message);static void*peer;
            void*peer_of(void){return peer;}
            static void on_peer(void*b,void*p){
              if(TYPE(p)!=(void*)N__xpc_type_connection)return;
              peer=p;HANDLER(p,&message);RESUME(p);}
            static Block listen=BLOCK(on_peer);
            int main(){void*l=CONNECT("com.macrun.test.xpc",0,1);if(!l)return 50;
            HANDLER(l,&listen);RESUME(l);
            int pid=-1,status=0;char*argv[]={"kid",0},*env[]={0};
            if(PSPAWN(&pid,"CHILD",0,0,argv,env))return 51;
            if(WAIT(pid,&status,0)!=pid)return 52;
            return status==(35<<8)?10:WEXIT(status);}""".replace('CHILD',str(root/'Child')).replace('WEXIT(status)','(status>>8)')
            result=run(compile_guest(root,'Parent',source),root,ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],10,(str(result.get('error'))[:400],str(result.get('stderr'))[-400:],[(c.get('exitCode'),str(c.get('error'))[:300]) for c in result.get('childProcesses') or []]))
            self.assertTrue([e for e in result.get('machTraps',[]) if e.get('kind')=='task-link' and e.get('action')=='memory entry copied'] or [e for e in result.get('machTraps',[]) if e.get('kind')=='memory_object' and 'copy' in str(e.get('action'))])

if __name__=='__main__':unittest.main()
