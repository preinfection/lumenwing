"""Unused Mach reply rights must notify their actual waiting receiver."""
import importlib.util
from pathlib import Path
import unittest
import socket
from types import SimpleNamespace

spec=importlib.util.spec_from_file_location('native_ipc',Path(__file__).with_name('arm64-ipc-test.py'))
native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
from arm64_ipc import IPCKernel,Right,Message
from arm64_task_link import Link,TaskWorld

class SendOnce(unittest.TestCase):
    def test_task_exit_returns_actual_service_receive_right_and_queued_message(self):
        def kernel():
            k=IPCKernel.__new__(IPCKernel)
            k.ports={};k.ipc_ports={};k.next_port=0x2003;k.ipc_sequence=0
            k._expire=lambda:None;k.expire_earliest_deadline=lambda:None;k.record=lambda event:None
            return k
        owner,server=kernel(),kernel();ow,sw=TaskWorld(owner),TaskWorld(server)
        a,b=socket.socketpair();left=ow.add(a,'server');right=sw.add(b,'launchd')
        try:
            service=owner.new_port('guest',receive=True,send=True);owner._port(service)
            notify=owner.new_port('guest',receive=True,send=False);owner._port(notify)
            request=Right(notify,18,21);owner._consume(request);owner.ports[service]['pdrequest']=request
            payload=Message(19,service,0,0,123,b'actual queued payload')
            owner._enqueue(service,payload)
            receive=Right(service,16,16);owner._consume(receive)
            moved=right.bring(left.export(receive));server_name=server._copyout_right(moved)
            left.poll()
            sw.terminate_receive_rights();right.flush();left.poll()
            notice,=owner.ipc_ports[notify]['queue']
            self.assertEqual(notice.id,69)
            returned=owner._copyout_right(notice.descriptors[0]['right'])
            self.assertEqual(returned,service)
            self.assertTrue(owner.ports[service]['receive'])
            queued,=owner.ipc_ports[service]['queue']
            self.assertEqual((queued.id,queued.body),(123,b'actual queued payload'))
            self.assertFalse(server.ports[server_name].get('receive'))
            b.close();left.poll()
            self.assertTrue(owner.ports[service]['receive'])
        finally:a.close();b.close()

    def test_task_exit_notifies_for_each_unused_reply_and_no_extra_on_disconnect(self):
        k=IPCKernel.__new__(IPCKernel)
        k.ports={};k.ipc_ports={};k.next_port=0x2003;k.ipc_sequence=0;k.record=lambda event:None
        world=TaskWorld.__new__(TaskWorld);world.kernel=k;world.links=[]
        a,b=socket.socketpair();link=Link(world,a,'exiting server');world.links.append(link)
        try:
            reply=k.new_port('guest',receive=True,send=False);k._port(reply)
            for _ in range(3):
                once=Right(reply,18,21);k._consume(once);link.export(once)
            # One right is discarded explicitly; the other two still belong
            # to the peer when its actual socket closes.
            link.on_release(reply,0,1)
            b.close();link.poll()
            self.assertEqual([m.id for m in k.ipc_ports[reply]['queue']],[71,71,71])
            self.assertEqual(k.ports[reply]['transit_refs'],0)
            self.assertEqual(world.links,[])
            self.assertEqual(link.exported,{})
        finally:a.close();b.close()

    def test_remote_deallocate_notifies_over_the_real_task_link(self):
        def kernel():
            k=IPCKernel.__new__(IPCKernel)
            k.ports={};k.ipc_ports={};k.next_port=0x2003;k.ipc_sequence=0
            return k
        receiver,sender=kernel(),kernel();a,b=socket.socketpair()
        left=Link(SimpleNamespace(kernel=receiver,lost=lambda link:None),a,'server')
        right=Link(SimpleNamespace(kernel=sender,lost=lambda link:None),b,'client')
        try:
            reply=receiver.new_port('guest',receive=True,send=False);receiver._port(reply)
            once=Right(reply,18,21);receiver._consume(once)
            arrived=right.bring(left.export(once));name=sender._copyout_right(arrived)
            self.assertEqual(sender.port_deallocate(sender.SELF,name),0)
            left.poll()
            notices=list(receiver.ipc_ports[reply]['queue'])
            self.assertEqual([(m.id,m.destination_type,m.body) for m in notices],[(71,18,b'')])
            self.assertEqual(receiver.ports[reply]['transit_refs'],0)
            self.assertEqual(left.exported[reply][1],0)
            self.assertEqual(sender.ports[name]['send_once'],0)
            self.assertEqual(sender.ports[name]['link_onces'],0)
        finally:left.sock.close();right.sock.close()

    def test_native_deallocate_and_mod_refs_send_one_notification_each(self):
        result=native.guest(r'''
int main(void) {
    for(int useMod=0;useMod<2;useMod++){
        u32 mailbox=port(1),reply=port(0);
        struct msg request={19|(21<<8),32,mailbox,reply,0,128,42};
        if(MSG(&request,1,32,0,0,0,0))return 90;
        struct msg received={0};if(recv(mailbox,&received,0,0))return 91;
        if(MOD(TASK,received.remote,2,0))return 92;
        if(MOD(TASK,received.remote,2,1)!=18)return 93;
        if(MOD(TASK,received.remote,2,-2)!=18)return 94;
        int error=useMod?MOD(TASK,received.remote,2,-1):
            ((int(*)(u32,u32))N_mach_port_deallocate)(TASK,received.remote);
        if(error)return 95;
        struct msg notice={0};if(recv(reply,&notice,0x100,10))return 96;
        if(notice.id!=71||notice.size!=24||notice.remote)return 97;
        if(MOD(TASK,reply,2,0)!=17)return 98;
        if(recv(reply,&notice,0x100,1)!=0x10004003)return 99;
    }
    return 42;
}''')
        self.assertEqual(result.get('exitCode'),42,result.get('error'))

if __name__=='__main__':unittest.main(verbosity=2)
