"""The virtual host has no mountable disks; registrations retain state without fabricating events."""
import os,struct,sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_diskarbitration import DiskArbitration,NDR_RECORD

class Kernel:
    SELF=1
    def __init__(self):self.ports={};self.records=[];self.released=[]
    def new_port(self,kind,**fields):
        name=len(self.ports)+1;self.ports[name]=dict(kind=kind,**fields);return name
    def _port(self,name):return self.ports[name]
    def record(self,entry):self.records.append(entry)
    def port_deallocate(self,task,name):self.released.append((task,name))

class Callbacks(unittest.TestCase):
    def setUp(self):
        self.kernel=Kernel();self.server=DiskArbitration(self.kernel)
        self.port=self.server.new_service(self.server.handle_session)
        self.server.sessions[self.port]=dict(client='native file coordinator',requests=[])
        self.message=dict(id=13,local=self.port,body=NDR_RECORD+struct.pack('<QQ4I',1,1,0,0,0,0),descriptors=[dict(kind='ool',data=b''),dict(kind='ool',data=b'')])
    def test_native_callback_registration_keeps_tokens_and_sends_only_its_mig_reply(self):
        reply=self.server.handle_session(self.message)
        self.assertEqual(reply,dict(id=113,body=NDR_RECORD+bytes(4)))
        self.assertEqual(self.server.sessions[self.port]['callbacks'],{(1,1):dict(kind=0,order=0,match=b'',watch=b'')})
        self.assertEqual(len(self.kernel.records),1)
    def test_bad_lengths_are_rejected_before_registration(self):
        for update in (dict(body=self.message['body'][:-1]),dict(descriptors=[]),dict(descriptors=[dict(kind='port',name=3),dict(kind='ool',data=b'')])):
            with self.subTest(update=update),self.assertRaises(ValueError):self.server.handle_session(dict(self.message,**update))
            self.assertNotIn('callbacks',self.server.sessions[self.port])
    def test_strict_mode_refuses_unknown_operations(self):
        with patch.dict(os.environ,{'LUMENWING_DISKARBITRATION_STRICT':'1'}),self.assertRaisesRegex(ValueError,'Unsupported'):
            self.server.handle_session(dict(self.message,id=999))
    def test_callback_port_update_is_one_way_and_releases_the_previous_right(self):
        first=self.kernel.new_port('guest');second=self.kernel.new_port('guest')
        message=dict(id=20,local=self.port,body=b'',descriptors=[dict(kind='port',name=first,disposition=17)])
        self.assertIsNone(self.server.handle_session(message))
        self.assertEqual(self.server.sessions[self.port]['client_port'],first)
        self.assertIsNone(self.server.handle_session(dict(message,descriptors=[dict(kind='port',name=second,disposition=17)])))
        self.assertEqual(self.kernel.released,[(1,first)])
        with self.assertRaisesRegex(ValueError,'Malformed'):
            self.server.handle_session(dict(message,body=b'bad'))
    def test_virtual_mount_is_not_reported_as_a_physical_disk(self):
        name=b'/dev/macrun-view\0'
        body=NDR_RECORD+struct.pack('<II',0,len(name))+name+bytes(-len(name)%4)
        reply=self.server.handle_session(dict(id=0,local=self.port,body=body,descriptors=[]))
        self.assertEqual(reply,dict(id=100,body=NDR_RECORD+struct.pack('<I',0xf8da0006)))
        with self.assertRaises(ValueError):
            self.server.handle_session(dict(id=0,local=self.port,body=body[:-1],descriptors=[]))

if __name__=='__main__':unittest.main()
