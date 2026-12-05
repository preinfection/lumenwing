"""Native API checks for the simulator's collected unsupported requests."""
import importlib.util,os
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location('native_ipc',Path(__file__).with_name('arm64-ipc-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
RAW=r'''
static long sys(long n,long a,long b,long c,long d,long e,long f,int*failed){
 register long x0 __asm__("x0")=a,x1 __asm__("x1")=b,x2 __asm__("x2")=c,x3 __asm__("x3")=d,x4 __asm__("x4")=e,x5 __asm__("x5")=f,x16 __asm__("x16")=n;long carry;
 __asm__ volatile("svc #0x80\ncset %[carry],cs":[carry]"=r"(carry),"+r"(x0),"+r"(x1),"+r"(x2),"+r"(x3),"+r"(x4),"+r"(x5),"+r"(x16)::"memory","cc");*failed=carry;return x0;
}
'''
class Batch(unittest.TestCase):
 def test_native_receive_status_tracks_real_queue_and_send_once(self):
  r=native.guest(r'''
#define ATTR ((int(*)(u32,u32,int,void*,u32*))N_mach_port_get_attributes)
int main(void){
 u32 p=port(1),mail=port(1),status[10],count=10;
 if(send(p,41)||ATTR(TASK,p,2,status,&count)||count!=10)return 90;
 if(status[0]||status[1]||status[2]!=1||status[3]!=5||status[4]!=1||status[5]||!status[6]||status[7]||status[8])return 91;
 struct msg request={19|(21<<8),32,mail,p,0,128,42};if(MSG(&request,1,32,0,0,0,0))return 92;
 count=10;if(ATTR(TASK,p,2,status,&count)||status[5]!=1)return 93;
 struct msg got;if(recv(p,&got,0,0))return 94;
 count=10;if(ATTR(TASK,p,2,status,&count)||status[1]!=1||status[4])return 95;
 count=9;if(ATTR(TASK,p,2,status,&count)!=5||count!=9)return 96;
 count=10;if(ATTR(TASK,0,2,status,&count)!=17)return 97;
 return 42;
}''')
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_native_proc_queries_list_actual_created_and_deleted_workloops(self):
  r=native.guest(RAW+r'''
int main(void){
 int failed=0;u32 pid=((u32(*)(void))N_getpid)();char buffer[4096];
 if(sys(336,2,0,11,0,(long)buffer,4096,&failed)!=3||!failed)return 90;
 if(sys(336,2,0,11,0,(long)buffer,4,&failed)!=12||!failed)return 91;
 long before=sys(336,2,pid,27,0,0,0,&failed);if(failed)return 92;
 struct params{u32 version,flags;u64 id;} p={1,0,0xabc123};
 if(sys(530,1,0,(long)&p,16,0,0,&failed)||failed)return 93;
 long count=sys(336,2,pid,27,0,0,0,&failed);if(failed||count!=before+1)return 94;
 u64 ids[64];for(int i=0;i<64;i++)((volatile u64*)ids)[i]=0xabcdef;
 if(sys(336,2,pid,27,0,(long)ids,sizeof(ids),&failed)!=count||failed)return 95;
 int found=0;for(int i=0;i<count;i++)if(ids[i]==p.id)found++;if(found!=1||ids[count]!=0xabcdef)return 96;
 if(sys(336,2,pid,27,0,(long)ids,7,&failed)!=12||!failed)return 97;
 if(sys(336,2,pid,27,0,0,8,&failed)!=22||!failed)return 98;
 if(sys(530,2,0,(long)&p,16,0,0,&failed)||failed)return 99;
 if(sys(336,2,pid,27,0,0,0,&failed)!=before||failed)return 100;
 return 42;
}''',symbols=('_getpid',))
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_native_permanent_overwrite_preserves_neighbors_and_rejects_removal(self):
  r=native.guest(r'''
#define ALLOC ((int(*)(u32,u64*,u64,int))N_mach_vm_allocate)
#define FREE ((int(*)(u32,u64,u64))N_mach_vm_deallocate)
int main(void){
 u64 p=0;if(ALLOC(TASK,&p,32768,1))return 90;
 *(volatile u32*)p=41;*(volatile u32*)(p+16384)=42;
 u64 q=p+16384;if(ALLOC(TASK,&q,16384,0x4080)||q!=p+16384||*(volatile u32*)q)return 91;
 if(*(volatile u32*)p!=41)return 92;*(volatile u32*)q=43;
 if(FREE(TASK,q,16384)!=2||*(volatile u32*)q!=43)return 93;
 u64 again=q;if(ALLOC(TASK,&again,16384,0x4000)!=2||*(volatile u32*)q!=43)return 94;
 if(FREE(TASK,p,16384)||*(volatile u32*)q!=43)return 95;
 return 42;
}''',symbols=('_mach_vm_allocate','_mach_vm_deallocate'))
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

 def test_native_unavailable_vm_ledger_and_validation_category_preserve_output(self):
  from unittest.mock import patch
  with patch.dict(os.environ,{'LUMENWING_CODESIGN':'1'}):
   r=native.guest(RAW+r'''
int main(void){
 volatile u32 info[128];for(int i=0;i<128;i++)info[i]=0xabcdef;
 u32 count=128;
 if(((int(*)(u32,int,void*,u32*))N_task_info)(TASK,17,(void*)info,&count)!=46||count!=128)return 94;
 count=4;if(((int(*)(u32,int,void*,u32*))N_task_info)(TASK,17,(void*)info,&count)!=4||count!=4)return 95;
 count=128;
 if(((int(*)(u32,int,void*,u32*))N_task_info)(TASK,22,(void*)info,&count)!=46||count!=128)return 90;
 count=35;if(((int(*)(u32,int,void*,u32*))N_task_info)(TASK,22,(void*)info,&count)!=4)return 91;
 for(int i=0;i<128;i++)if(info[i]!=0xabcdef)return 92;
 int failed=0;long e=sys(169,0,17,(long)info,4,0,0,&failed);
 if(!failed||(e!=22&&e!=45)||info[0]!=0xabcdef)return 93;
 return 42;
}''',symbols=('_task_info',))
  self.assertEqual(r.get('exitCode'),42,r.get('error'))

if __name__=='__main__':unittest.main(verbosity=2)
