"""Preserve dead reply ports across task links, including forwarding and older messages."""
import struct
import socket
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_ipc import IPCKernel, Message, Right
from arm64_task_link import Link,TaskWorld


class HeaderKernel:
    _wire=IPCKernel._wire
    def _copyout_right(self,right):
        return right.name if right else 0
    def _trailer(self,*args):
        return b''


class DeadReplyTests(unittest.TestCase):
    def linked_kernels(self):
        kernels=[]
        for _ in range(2):
            k=IPCKernel.__new__(IPCKernel)
            k.ports={};k.ipc_ports={};k.next_port=0x2003;k.ipc_sequence=0
            k._expire=lambda:None;k.expire_earliest_deadline=lambda:None;k.record=lambda event:None
            kernels.append(k)
        client,server=kernels;cw,sw=TaskWorld(client),TaskWorld(server)
        a,b=socket.socketpair()
        return client,server,cw.add(a,'server'),sw.add(b,'client')

    def test_dropped_request_notifies_its_waiter_and_releases_descriptor_rights(self):
        for missing in (False,True):
            with self.subTest(missing=missing):
                client,server,left,right=self.linked_kernels()
                try:
                    target=0xdead03 if missing else server.new_port('dead')
                    reply=client.new_port('guest',receive=True,send=False);client._port(reply)
                    payload=client.new_port('guest',receive=True,send=True);client._port(payload)
                    once=Right(reply,18,21);client._consume(once)
                    send=Right(payload,17,19);client._consume(send)
                    request=Message(0x80001513,target,reply,0,128,b'real request',
                                    descriptors=[dict(kind='port',right=send,disposition=17)],reply=once)
                    left.send('msg',target,left.pack(request));right.poll();left.poll()
                    notices=list(client.ipc_ports[reply]['queue'])
                    self.assertEqual([(m.id,m.destination_type,m.body) for m in notices],[(71,18,b'')])
                    self.assertEqual(client.ports[reply]['transit_refs'],0)
                    right.sweep();right.flush();left.poll()
                    self.assertEqual(client.ports[payload]['transit_refs'],0)
                    self.assertEqual(client.ports[payload]['send_transit'],0)
                    self.assertEqual(client.ports[payload]['urefs'],1)
                    self.assertEqual(len(client.ipc_ports[reply]['queue']),1)
                finally:left.sock.close();right.sock.close()

    def test_live_target_retains_the_request_and_its_reply(self):
        client,server,left,right=self.linked_kernels()
        try:
            target=server.new_port('guest',receive=True,send=False);server._port(target)
            reply=client.new_port('guest',receive=True,send=False);client._port(reply)
            once=Right(reply,18,21);client._consume(once)
            left.send('msg',target,left.pack(Message(0x1513,target,reply,0,128,b'real request',reply=once)))
            right.poll();left.poll()
            request,=server.ipc_ports[target]['queue']
            self.assertEqual(request.body,b'real request')
            self.assertIsNotNone(request.reply)
            self.assertEqual(client.ports[reply]['transit_refs'],1)
            self.assertFalse(client.ipc_ports[reply]['queue'])
        finally:left.sock.close();right.sock.close()

    def test_native_destroyed_receive_right_survives_until_queued_reply_export(self):
        import importlib.util
        from unittest.mock import patch
        path=Path(__file__).with_name('arm64-ipc-test.py')
        spec=importlib.util.spec_from_file_location('native_dead_reply',path)
        native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
        import arm64_ipc
        kernels=[];original=arm64_ipc.IPCKernel
        class Kernel(original):
            def __init__(self,*args,**kw):
                super().__init__(*args,**kw);kernels.append(self)
        with patch.object(arm64_ipc,'IPCKernel',Kernel):
            result=native.guest(r'''
int main(void){
    for(int withSend=0;withSend<2;withSend++){
        u32 mailbox=port(1),reply=port(withSend);if(!mailbox||!reply)return 90;
        struct msg m={19|(21<<8),32,mailbox,reply,0,128,42};
        if(MSG(&m,1,32,0,0,0,0))return 91;
        if(MOD(TASK,reply,1,-1))return 92;
        if(withSend&&((int(*)(u32,u32))N_mach_port_deallocate)(TASK,reply))return 93;
    }
    return 42;
}''')
        self.assertEqual(result['exitCode'],42,result.get('error'))
        kernel=kernels[-1]
        messages=[m for state in kernel.ipc_ports.values() for m in state['queue'] if m.id==128]
        self.assertEqual(len(messages),2)
        link=Link.__new__(Link);link.kernel=kernel
        for message in messages:
            reply=message.reply.name;fields=link.pack(message)
            self.assertEqual((fields['reply'],fields['reply_kind']),(('dead',),18))
            self.assertNotIn(reply,kernel.ports)

    def bridge(self):
        link=Link.__new__(Link)
        link.kernel=SimpleNamespace(ports={51:dict(kind='dead',transit_refs=1,urefs=1)},
                                    remove_port=lambda *args:None)
        return link

    def test_dead_send_once_reply_survives_multiple_links(self):
        link=self.bridge()
        message=Message(19|(21<<8),41,51,0,128,b'payload',reply=Right(51,18,21))
        fields=link.pack(message)
        self.assertEqual(fields['reply'],('dead',))
        self.assertEqual(link.kernel.ports[51]['transit_refs'],0)
        incoming=link.unpack(61,fields)
        forwarded=link.unpack(71,link.pack(incoming))
        header=HeaderKernel()._wire(forwarded,71,0)
        bits,size,remote,local,voucher,number=struct.unpack_from('<6I',header)
        self.assertEqual((bits&255,remote,local,number),(18,0xffffffff,71,128))
        self.assertEqual(header[24:],b'payload'+b'\0')

    def test_absent_reply_stays_absent(self):
        link=self.bridge()
        msg=link.unpack(61,link.pack(Message(19,41,0,0,128,b'')))
        header=HeaderKernel()._wire(msg,61,0)
        self.assertEqual(struct.unpack_from('<I',header)[0]&255,0)
        self.assertEqual(struct.unpack_from('<I',header,8)[0],0)

    def test_live_reply_stays_live(self):
        link=self.bridge()
        link.export=lambda right:('fixture-live',right.name,right.kind) if right else None
        link.bring=lambda token:Right(token[1],token[2],token[2]) if token else None
        msg=Message(19|(21<<8),41,51,0,128,b'',reply=Right(51,18,21))
        result=link.unpack(61,link.pack(msg))
        self.assertEqual(result.dead_reply_kind,0)
        self.assertEqual(result.reply.name,51)

    def test_older_dead_reply_record_preserves_original_disposition(self):
        link=self.bridge()
        fields=link.pack(Message(19|(21<<8),41,51,0,128,b'',reply=Right(51,18,21)))
        del fields['reply_kind']
        self.assertEqual(link.unpack(61,fields).dead_reply_kind,18)


if __name__=='__main__':
    unittest.main()
