"""Process queries must reflect this session's actual check-in registry."""
import struct,sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl'),'/root/macrun-tools/arm64-deps']
from arm64_launchservices import LaunchServices
from arm64_launchd import UInt


class Processes(unittest.TestCase):
    def setUp(self):
        self.server=LaunchServices.__new__(LaunchServices)
        self.server.kernel=SimpleNamespace(_audit=lambda:struct.pack('<8I',0,0,0,0,0,42,0,0),audit_session={'asid':100000},record=lambda event:None)
        self.server.seed=7
        self.server.order=[]
        self.server.applications={0x1001:dict(pid=42,session=100000,info={}),0x2002:dict(pid=99,session=100000,info={}),0x3003:dict(pid=777,session=100001,info={})}
        self.server.session_of=lambda connection,session: session
        self.server.sender_pid=42

    def call(self,command,**values):
        with patch('arm64_launchservices.reply',side_effect=lambda d:d):
            return self.server.handle({'session':100000},{'id':0x40000000},dict(command=command,session=100000,**values))

    def test_all_and_wildcard_only_return_checked_in_apps_from_this_session(self):
        for result in (self.call(310),self.call(310,includeNonRunningApplications=True),self.call(330,criteria={'pid':-1})):
            self.assertEqual(result['result'],[0x1001,0x2002]);self.assertEqual(result['seed'],7)
            self.assertTrue(all(type(v) is UInt for v in result['result']))

    def test_exact_and_missing_pid_do_not_invent_processes(self):
        self.assertEqual(self.call(330,criteria={'pid':99})['result'],[0x2002])
        self.assertEqual(self.call(330,criteria={'pid':0})['result'],[])
        self.assertEqual(self.call(330,criteria={'pid':777})['result'],[])

    def test_unknown_shapes_remain_explicitly_unsupported(self):
        for criteria in ({'name':'Xcode'},{'pid':True},{'pid':-2},{'pid':42,'other':1}):
            with self.assertRaisesRegex(ValueError,'criteria'):self.call(330,criteria=criteria)
        with self.assertRaisesRegex(ValueError,'differs'):self.call(310,extra=1)

    def test_current_check_in_record_stays_compatible(self):
        self.assertNotIn('LSApplicationPID', self.server.current(0x1001))

    def test_check_in_reply_keeps_hiservices_shape_narrow(self):
        self.server.next_asn=0
        request={'command':500,'session':100000,'info':{'ApplicationType':'Foreground'},'deathport':None}
        with patch('arm64_launchservices.reply',side_effect=lambda d:d):
            result=self.server.check_in({'session':100000},request)
        self.assertEqual(set(result['result']),{'LSASN','ApplicationType'})


if __name__=='__main__':unittest.main()
