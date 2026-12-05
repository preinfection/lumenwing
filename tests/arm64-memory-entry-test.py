"""Real Mach copy entries and libxpc data messages, independent of a UI claim."""
import importlib.util,pathlib,sys,unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'wsl'))
spec=importlib.util.spec_from_file_location('native_memory_entry',ROOT/'tests/arm64-native-runtime-test.py')
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)

class SharedEntryInbox(unittest.TestCase):
    def test_a_commit_reads_a_shared_entrys_live_bytes_and_stops_on_anything_else(self):
        from arm64_ca_render import Manager
        class Kernel:
            ports={7:dict(kind='memory_object',shared_address=0x1000,size=0x4000,data_offset=16),8:dict(kind='memory_object',snapshot=b'x',size=1)}
            memory=bytearray(b'\x05'*0x3ff0)
            def read(self,address,size):
                assert address==0x1010 and size==0x3ff0
                return self.memory
            def record(self,event):self.event=event
        kernel=Kernel();inbox=Manager(kernel);contexts={1:dict(id=1,port=9)}
        inbox.enqueue(contexts,dict(id=40002,remote=0,local=9,body=b'b',descriptors=[dict(kind='port',name=7)]))
        self.assertEqual(kernel.event['memory'][0]['bytes'],0x3ff0)
        self.assertEqual(kernel.event['memory'][0]['nonzero'],0x3ff0)
        with self.assertRaisesRegex(ValueError,'not a shared memory entry'):
            inbox.enqueue(contexts,dict(id=40002,remote=0,local=9,body=b'b',descriptors=[dict(kind='port',name=8)]))

class MemoryEntryTests(unittest.TestCase):
    def test_shared_aliases_keep_live_pages_after_source_and_partial_alias_unmaps(self):
        result=native.NativeRuntimeTests().guest(r'''
typedef unsigned long u64;typedef unsigned u32;
#define TASK (*(u32*)N_mach_task_self_)
#define ALLOC ((int(*)(u32,u64*,u64,int))N_mach_vm_allocate)
#define FREE ((int(*)(u32,u64,u64))N_mach_vm_deallocate)
#define ENTRY ((int(*)(u32,u64*,u64,int,u32*,u32))N_mach_make_memory_entry)
#define MAP ((int(*)(u32,u64*,u64,u64,int,u32,u64,int,int,int,int))N_mach_vm_map)
int main(void){
 u64 source=0,size=32768,a=0,b=0,c=0;u32 entry=0;
 if(ALLOC(TASK,&source,size,1))return 90;
 volatile unsigned char*p=(void*)source;p[0]=17;p[16384]=29;
 if(ENTRY(TASK,&size,source,0x400003,&entry,0))return 91;
 if(MAP(TASK,&a,size,0,1,entry,0,0,3,3,1)||MAP(TASK,&b,size,0,1,entry,0,0,3,3,1))return 92;
 volatile unsigned char*x=(void*)a,*y=(void*)b;x[0]=41;
 if(p[0]!=41||y[0]!=41||x[16384]!=29)return 93;
 if(MAP(TASK,&c,size,0,1,entry,0,1,3,3,1))return 102;
 volatile unsigned char*z=(void*)c;if(z[0]!=41||z[16384]!=29)return 103;
 if(FREE(TASK,a,16384))return 94;
 p[0]=53;if(y[0]!=53||z[0]!=41)return 95;
 if(FREE(TASK,source,size))return 96;
 if(y[0]!=53||y[16384]!=29||x[16384]!=29)return 97;
 x[16384]=61;if(y[16384]!=61)return 98;
 if(FREE(TASK,a+16384,16384))return 99;
 if(y[0]!=53||y[16384]!=61)return 100;
 if(FREE(TASK,b,size)||FREE(TASK,c,size))return 101;
 return 42;
}''',['_mach_task_self_','_mach_vm_allocate','_mach_vm_deallocate','_mach_make_memory_entry','_mach_vm_map'])
        self.assertEqual(result['exitCode'],42)
        maps=[e for e in result['machTraps'] if e.get('kind')=='memory_object' and e.get('action')=='map']
        self.assertEqual(len(maps),3)
        self.assertEqual([entry['copy'] for entry in maps],[False,False,True])

    def test_return_data_addr_maps_an_aligned_entry_through_real_libsystem(self):
        result=native.NativeRuntimeTests().guest(r'''
typedef unsigned long u64;typedef unsigned u32;
#define TASK (*(u32*)N_mach_task_self_)
#define ALLOC ((int(*)(u32,u64*,u64,int))N_mach_vm_allocate)
#define ENTRY ((int(*)(u32,u64*,u64,int,u32*,u32))N_mach_make_memory_entry)
#define MAP ((int(*)(u32,u64*,u64,u64,int,u32,u64,int,int,int,int))N_mach_vm_map)
int main(void){
 u64 source=0,size=16384,target=0;u32 entry=0;
 if(ALLOC(TASK,&source,size,1))return 90;
 unsigned char*p=(void*)source;p[0]=17;p[8192]=29;p[16383]=41;
 if(ENTRY(TASK,&size,source,0x200043,&entry,0))return 91;
 if(MAP(TASK,&target,size,0,0x2a100001,entry,0,0,1,1,2))return 92;
 if(target&16383)return 93;
 p=(void*)target;if(p[0]!=17||p[8192]!=29||p[16383]!=41)return 94;
 return 42;
}''',['_mach_task_self_','_mach_vm_allocate','_mach_make_memory_entry','_mach_vm_map'])
        self.assertEqual(result['exitCode'],42)
        maps=[e for e in result['machTraps'] if e.get('kind')=='memory_object' and e.get('action')=='map']
        self.assertTrue(maps[-1]['returnDataAddress'])

    def test_return_data_addr_maps_the_unaligned_range_and_keeps_shared_pages(self):
        result=native.NativeRuntimeTests().guest(r'''
typedef unsigned long u64;typedef unsigned u32;
#define TASK (*(u32*)N_mach_task_self_)
#define ALLOC ((int(*)(u32,u64*,u64,int))N_mach_vm_allocate)
#define FREE ((int(*)(u32,u64,u64))N_mach_vm_deallocate)
#define ENTRY ((int(*)(u32,u64*,u64,int,u32*,u32))N_mach_make_memory_entry)
#define MAP ((int(*)(u32,u64*,u64,u64,int,u32,u64,int,int,int,int))N_mach_vm_map)
int main(void) {
 const u64 page=16384, delta=page-16;
 u32 shared=0,copied=0;u64 source=0,size=100,target=0,snapshot=0,overrun=0;
 if (ALLOC(TASK,&source,2*page,1)) return 90;
 volatile unsigned char *data=(void *)(source+delta);
 data[0]=42;data[99]=71;
 if (ENTRY(TASK,&size,source+delta,0x500003,&shared,0)||size!=2*page-delta||!shared) return 91;
 size=100;
 if (ENTRY(TASK,&size,source+delta,0x300003,&copied,0)||!copied) return 92;
 if (MAP(TASK,&target,100,0,0x100001,shared,0,0,3,3,1)||(target&(page-1))!=delta) return 93;
 if (MAP(TASK,&snapshot,100,0,0x100001,copied,0,0,3,3,1)||(snapshot&(page-1))!=delta) return 94;
 volatile unsigned char *alias=(void *)target,*copy=(void *)snapshot;
 if (alias[0]!=42||alias[99]!=71||copy[0]!=42||copy[99]!=71) return 95;
 alias[99]=92;
 if (data[99]!=92||copy[99]!=71) return 96;
 if (MAP(TASK,&overrun,2*page,0,0x100001,shared,0,0,3,3,1)!=4||overrun) return 97;
 if (FREE(TASK,source,2*page)||alias[99]!=92) return 98;
 if (FREE(TASK,target,100)||FREE(TASK,snapshot,100)) return 99;
 return 42;
}''',['_mach_task_self_','_mach_vm_allocate','_mach_vm_deallocate','_mach_make_memory_entry','_mach_vm_map'])
        self.assertEqual(result.get('exitCode'),42,str(result.get('error')))
        mappings=[e for e in result['machTraps'] if e.get('kind')=='memory_object' and e.get('action')=='map']
        self.assertEqual([row['dataOffset'] for row in mappings],[16368,16368])

    def test_share_entry_names_live_pages_and_answers_xnus_size(self):
        result=native.NativeRuntimeTests().guest(r'''
typedef unsigned long u64;typedef unsigned u32;
#define TASK (*(u32*)N_mach_task_self_)
#define ALLOC ((int(*)(u32,u64*,u64,int))N_mach_vm_allocate)
#define ENTRY ((int(*)(u32,u64*,u64,int,u32*,u32))N_mach_make_memory_entry)
int main(void){
 u64 source=0,size=16384;u32 entry=0;
 if(ALLOC(TASK,&source,32768,1))return 90;
 if(ENTRY(TASK,&size,source,0x500003,&entry,0)||size!=16384||!entry)return 91;
 size=100;entry=0;
 if(ENTRY(TASK,&size,source+16,0x500003,&entry,0)||size!=16368||!entry)return 92; /* USE_DATA_ADDR: the page's size less the offset, as the copy branch */
 size=16384;entry=0;
 if(ENTRY(TASK,&size,16,0x500003,&entry,0)!=1||entry)return 93;                   /* nothing mapped there */
 return 42;
}''',['_mach_vm_allocate','_mach_make_memory_entry','_mach_task_self_'])
        self.assertEqual(result['exitCode'],42)

    def test_copy_entry_preserves_bytes_after_source_changes_and_unmaps(self):
        result=native.NativeRuntimeTests().guest(r'''
typedef unsigned long u64;typedef unsigned u32;
#define TASK (*(u32*)N_mach_task_self_)
#define ALLOC ((int(*)(u32,u64*,u64,int))N_mach_vm_allocate)
#define FREE ((int(*)(u32,u64,u64))N_mach_vm_deallocate)
#define ENTRY ((int(*)(u32,u64*,u64,int,u32*,u32))N_mach_make_memory_entry)
#define MAP ((int(*)(u32,u64*,u64,u64,int,u32,u64,int,int,int,int))N_mach_vm_map)
int main(void){
 u64 source=0,size=16384,mapped=0;u32 entry=0;
 if(ALLOC(TASK,&source,size,1))return 90;
 unsigned char*p=(void*)source;
 for(unsigned i=0;i<size;i++)p[i]=(unsigned char)(i*17+3);
 if(ENTRY(TASK,&size,source,0x200043,&entry,0)||size!=16384||!entry)return 91;
 p[0]=99;p[16383]=88;
 if(FREE(TASK,source,16384))return 92;
 if(MAP(TASK,&mapped,size,0,1,entry,0,0,3,3,1))return 93;
 p=(void*)mapped;
 for(unsigned i=0;i<size;i++)if(p[i]!=(unsigned char)(i*17+3))return 94;
 if(FREE(TASK,mapped,size)||((int(*)(u32,u32))N_mach_port_deallocate)(TASK,entry))return 95;
 size=16384;entry=0;
 if(ENTRY(TASK,&size,16,0x200003,&entry,0)!=1||entry)return 96;
 return 42;
}''',['_mach_task_self_','_mach_vm_allocate','_mach_vm_deallocate','_mach_make_memory_entry','_mach_vm_map','_mach_port_deallocate'])
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(len([e for e in result['machTraps'] if e.get('action')=='create copy']),1)

    def test_native_xpc_data_on_both_sides_of_inline_boundary(self):
        import arm64_ipc
        from arm64_xpc_peer import XPCPeerListener,reply
        from arm64_launchd import UInt
        original=arm64_ipc.IPCKernel;received=[]
        class Kernel(original):
            def bootstrap(self,*args,**kw):
                result=super().bootstrap(*args,**kw)
                def receive(connection,message,request):
                    data=request['payload'];length=request['length']
                    if data!=bytes((i*17+3)&255 for i in range(length)):
                        raise ValueError('Native XPC data bytes changed in transit')
                    if request['tail']!=314 or request['long']!='A'*40000:
                        raise ValueError('Memory-entry data lost neighboring XPC values')
                    received.append(length)
                    return reply({'length':UInt(length),'payload':data},kernel=self)
                self.fixture=XPCPeerListener(self,'org.macrun.memory-entry-test',receive)
                self.launchd.services[self.fixture.label]=self.fixture.port
                return result
        arm64_ipc.IPCKernel=Kernel
        try:
            result=native.NativeRuntimeTests().guest(r'''
typedef void* obj;
typedef struct block{void*isa;int flags,reserved;void(*invoke)(struct block*,obj);void*descriptor;} block_t;
static void ev(block_t*self,obj e){}
static block_t handler={0,0x50000000,0,ev,0};
static unsigned char big[200000];static char text[40001];
int main(void){
 for(unsigned i=0;i<sizeof big;i++)big[i]=(unsigned char)(i*17+3);
 for(volatile unsigned i=0;i<40000;i++)text[i]='A';
 obj c=((obj(*)(const char*,void*,unsigned long))N_xpc_connection_create_mach_service)("org.macrun.memory-entry-test",0,0);
 ((void(*)(obj,block_t*))N_xpc_connection_set_event_handler)(c,&handler);
 ((void(*)(obj))N_xpc_connection_resume)(c);
 unsigned sizes[]={16384,16385,200000};
 for(unsigned i=0;i<3;i++){
  obj m=((obj(*)(void*,void*,unsigned long))N_xpc_dictionary_create)(0,0,0);
  ((void(*)(obj,const char*,unsigned long))N_xpc_dictionary_set_uint64)(m,"length",sizes[i]);
  ((void(*)(obj,const char*,const void*,unsigned long))N_xpc_dictionary_set_data)(m,"payload",big,sizes[i]);
  ((void(*)(obj,const char*,const char*))N_xpc_dictionary_set_string)(m,"long",text);
  ((void(*)(obj,const char*,unsigned long))N_xpc_dictionary_set_uint64)(m,"tail",314);
  obj r=((obj(*)(obj,obj))N_xpc_connection_send_message_with_reply_sync)(c,m);
  if(!r||((unsigned long(*)(obj,const char*))N_xpc_dictionary_get_uint64)(r,"length")!=sizes[i])return 90+i;
  unsigned long length=0;
  const unsigned char*back=((const unsigned char*(*)(obj,const char*,unsigned long*))N_xpc_dictionary_get_data)(r,"payload",&length);
  if(!back||length!=sizes[i])return 93+i;
  for(unsigned j=0;j<length;j++)if(back[j]!=big[j])return 96+i;
  ((void(*)(obj))N_xpc_release)(r);((void(*)(obj))N_xpc_release)(m);
 }
 return 42;
}''',['_xpc_connection_create_mach_service','_xpc_connection_set_event_handler','_xpc_connection_resume','_xpc_dictionary_create','_xpc_dictionary_set_uint64','_xpc_dictionary_set_data','_xpc_dictionary_set_string','_xpc_connection_send_message_with_reply_sync','_xpc_dictionary_get_uint64','_xpc_dictionary_get_data','_xpc_release'])
        finally:arm64_ipc.IPCKernel=original
        self.assertEqual(result['exitCode'],42)
        self.assertEqual(received,[16384,16385,200000])
        self.assertEqual(len([e for e in result['machTraps'] if e.get('action')=='create copy']),2)

if __name__=='__main__':unittest.main(verbosity=2)
