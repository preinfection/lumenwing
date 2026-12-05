"""Deferred transfers keep kernel objects alive beyond the sender's user ref."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
import socket
from types import SimpleNamespace

spec=importlib.util.spec_from_file_location('native_ipc',Path(__file__).with_name('arm64-ipc-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
import arm64_ipc
from arm64_ipc import Message,Right
from arm64_task_link import Link

class Lifetime(unittest.TestCase):
    def test_native_release_preserves_both_pending_memory_transfers(self):
        kernels=[];original=arm64_ipc.IPCKernel
        class Kernel(original):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs);kernels.append(self)
                for _ in range(2):
                    self.new_port('memory_object',snapshot=b'queued memory bytes',size=19,data_offset=0,protection=1,transit_refs=1,send_transit=1)
        with patch.object(arm64_ipc,'IPCKernel',Kernel):
            result=native.guest(r'''
int main(void){
 if(((int(*)(u32,u32))N_mach_port_deallocate)(TASK,0x2003))return 90;
 if(MOD(TASK,0x2103,0,-1))return 91;
 return 42;
}''')
        self.assertEqual(result.get('exitCode'),42,result.get('error'))
        k=kernels[-1];link=Link.__new__(Link);link.kernel=k
        for name in (0x2003,0x2103):
            self.assertEqual((k.ports[name]['urefs'],k.ports[name]['transit_refs']),(0,1))
            token=link.export(Right(name,17,19))
            self.assertEqual(token[0],'memory')
            self.assertEqual(token[1]['snapshot'],b'queued memory bytes')
            self.assertNotIn(name,k.ports)

    def test_failed_bind_keeps_current_and_following_messages_for_retry(self):
        first=Message(19,1,0,0,123,b'one');second=Message(19,1,0,0,124,b'two')
        port=dict(kind='guest',held=[first,second]);k=SimpleNamespace(ports={51:port})
        a,b=socket.socketpair();link=Link(SimpleNamespace(kernel=k,lost=lambda link:None),a,'peer');port['link']=link
        attempts=[];delivered=[]
        def forward(name,p,message):
            attempts.append(message.id)
            if len(attempts)==1:raise ValueError('fixture export unavailable before any side effect')
            delivered.append(message.id)
        link.forward=forward
        try:
            with self.assertRaises(ValueError):link.on_bind(51,61)
            self.assertEqual(port['held'],[first,second])
            link.poll()
            self.assertEqual(delivered,[123,124]);self.assertNotIn('held',port)
            self.assertEqual(link.retry_binds,[])
        finally:a.close();b.close()

if __name__=='__main__':unittest.main(verbosity=2)
