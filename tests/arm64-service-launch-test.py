"""A real embedded XPC service launched as a real child on the first lookup: real libxpc on both sides, a real bundle on disk, no service code of ours.

The client is a real app bundle using xpc_connection_create by name, as real Xcode reaches com.apple.dt.Xcode.LicenseAgreementXPCService. The service is a separate real
executable in that bundle's XPCServices, using real xpc_main. Not Xcode and not Apple's helper.
"""
import importlib.util,os,pathlib,plistlib,tempfile,unittest
from unittest import mock
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('xpc_link_test',ROOT/'tests'/'arm64-xpc-link-test.py')
link=importlib.util.module_from_spec(spec);spec.loader.exec_module(link)
base=link.base
base.SYMBOLS+=['_xpc_connection_create','_xpc_main','_xpc_connection_set_instance','_xpc_handle_subservice',
               '_xpc_connection_get_pid']
base.PRELUDE+=r"""
#define CREATE ((void*(*)(const char*,void*))N_xpc_connection_create)
#define XPC_MAIN ((void(*)(void(*)(void*)))N_xpc_main)
#define SET_INSTANCE ((void(*)(void*,const unsigned char*))N_xpc_connection_set_instance)
#define HANDLE_SUBSERVICE ((void(*)(const char*,void(*)(void*)))N_xpc_handle_subservice)
#define PEER_PID ((int(*)(void*))N_xpc_connection_get_pid)
"""
SERVICE='com.macrun.test.embedded'
os.environ['LUMENWING_LAUNCH_SERVICES']=SERVICE
CLIENT=r"""static void ignore(void*b,void*e){}
static Block quiet=BLOCK(ignore);
int main(){void*c=CREATE("SERVICE",0);if(!c)return 60;
HANDLER(c,&quiet);RESUME(c);
void*m=DICT(0,0,0);SETI(m,"x",41);
void*r=SYNC(c,m);if(!r)return 61;
if(TYPE(r)!=(void*)N__xpc_type_dictionary)return 62;
return GETI(r,"answer")==42?42:63;}""".replace('SERVICE',SERVICE)
# The real connection error: a dictionary would mean it reached something.
CLIENT_FAILS=CLIENT.replace('if(TYPE(r)!=(void*)N__xpc_type_dictionary)return 62;','return TYPE(r)==(void*)N__xpc_type_dictionary?64:43;')
HELPER=r"""static void*peer;
static void on_message(void*b,void*m){
  if(TYPE(m)!=(void*)N__xpc_type_dictionary)return;
  void*r=REPLY(m);if(!r)return;SETI(r,"answer",GETI(m,"x")+1);SEND(peer,r);}
static Block message=BLOCK(on_message);
static void on_peer(void*p){peer=p;HANDLER(p,&message);RESUME(p);}
int main(){XPC_MAIN(on_peer);return 70;}"""


class ServiceLaunch(unittest.TestCase):
    def bundle(self,root,client,helper=HELPER,xpc_settings=None):
        if True:
            contents=root/'Test.app/Contents'
            macos=contents/'MacOS';macos.mkdir(parents=True)
            bundle=contents/'XPCServices'/f'{SERVICE}.xpc'/'Contents';(bundle/'MacOS').mkdir(parents=True)
            with open(bundle/'Info.plist','wb') as stream:
                plistlib.dump(dict(CFBundleIdentifier=SERVICE,CFBundleExecutable='helper',CFBundlePackageType='XPC!',XPCService=dict(ServiceType='Application',_MacrunArray=['one','two'],_MacrunFlag=False,**(xpc_settings or {}))),stream)
            with open(contents/'Info.plist','wb') as stream:
                plistlib.dump(dict(CFBundleIdentifier='com.macrun.test.app',CFBundleExecutable='App',CFBundlePackageType='APPL'),stream)
            base.compile_guest(bundle/'MacOS','helper',helper)
            return base.compile_guest(macos,'App',client)
    def test_a_real_embedded_service_starts_on_the_first_lookup_and_replies(self):
        with tempfile.TemporaryDirectory() as name:
            app=self.bundle(pathlib.Path(name),CLIENT)
            process=base.ProcessSupport(spawn_children=True)
            try:result=base.run(app,pathlib.Path(name),process)
            except Exception as error:
                # The parent stops waiting for a child that ended: what the child said is the useful part.
                for child in process.children.values():
                    try:child['data']+=os.read(child['pipe'],1<<20)
                    except OSError:pass
                result=getattr(error,'result',{}) or {}
                calls=[str(h)[:400] for h in result.get('machTraps',[]) if isinstance(h,dict) and h.get('kind')=='bootstrap'][-10:]
                print('WHO',os.getpid(),'report pipe',process.child_report,'identity',getattr(process,'task_identity',None),'stderr',str(result.get('stderr'))[:600],'lookups',str(result.get('serviceLookups'))[:500]);print('BOOTSTRAP','\n'.join(calls))
                self.fail(f"{str(error)[:300]}\nchildren: {[str(child['data'])[:1800] for child in process.children.values()]}\nfinished: {str(process.finished_children)[:1800]}")
            lookups=[h for h in result.get('hostCalls',[]) if h.get('kind')=='bootstrap'][-8:]
            self.assertEqual(result['exitCode'],42,(result.get('stderr'),result.get('childProcesses'),lookups))

    def test_instance_base_and_subservice_reach_the_same_native_child(self):
        client=r"""static void ignore(void*b,void*e){}
static Block quiet=BLOCK(ignore);
static int request(const char*name, const unsigned char *instance){
  void*c=CREATE(name,0);if(!c)return -1;
  SET_INSTANCE(c,instance);HANDLER(c,&quiet);RESUME(c);
  void*m=DICT(0,0,0);SETI(m,"x",41);
  void*r=SYNC(c,m);
  if(!r||TYPE(r)!=(void*)N__xpc_type_dictionary||GETI(r,"answer")!=42)return -2;
  return PEER_PID(c);
}
int main(){
  static const unsigned char first[16]={0x34,0x12,1}, second[16]={0x34,0x12,2};
  int primary=request("SERVICE",first);
  int alias=request("SERVICE.bootstrap",first);
  int independent=request("SERVICE.bootstrap",second);
  return primary>0&&primary==alias&&independent>0&&independent!=primary?42:63;
}""".replace('SERVICE',SERVICE)
        helper=HELPER.replace('int main(){XPC_MAIN(on_peer);return 70;}',
            'int main(){HANDLE_SUBSERVICE("bootstrap",on_peer);XPC_MAIN(on_peer);return 70;}')
        with tempfile.TemporaryDirectory() as name:
            root=pathlib.Path(name)
            app=self.bundle(root,client,helper,dict(_MultipleInstances=True,_AdditionalSubServices={'bootstrap':True}))
            result=base.run(app,root,base.ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],42,result.get('stderr'))

    def test_a_bundle_the_view_shows_registers_its_real_services_under_its_guest_path(self):
        # r70: real CoreDevice, by its bundle path, with a real XPC service inside.
        import types
        from arm64_launchd import Launchd
        with tempfile.TemporaryDirectory() as temp:
            guest='/Library/Developer/PrivateFrameworks/Kit.framework'
            service=pathlib.Path(temp+guest)/'Versions/A/XPCServices/Helper.xpc/Contents';service.mkdir(parents=True)
            with open(service/'Info.plist','wb') as stream:plistlib.dump(dict(CFBundleIdentifier='com.example.helper'),stream)
            kernel=types.SimpleNamespace(file_roots=None,record=lambda event:None,host_path=lambda path:temp+path if path.startswith('/Library/') else None)
            launchd=Launchd(kernel);launchd._measured_xpc_services={'unused':[]}
            launchd.register_embedded_services({guest:2},800)
            self.assertEqual(launchd.pid_domain_services['com.example.helper']['bundle'],guest+'/Versions/A/XPCServices/Helper.xpc')
            with self.assertRaisesRegex(ValueError,'outside the measured'):launchd.register_embedded_services({'/elsewhere/X.framework':2},800)
    def test_routine_712_with_the_real_request_answers_no_such_service(self):
        # r70's real bytes, from real libxpc launch_version_for_user_service_4coresim asking about real CoreDeviceService.
        import types
        from arm64_launchd import Launchd,decode_dictionary
        real=bytes.fromhex('435058400500000000f00000640000000300000068616e646c6500000040000000000000000000006e616d65000000000090000027000000636f6d2e6170706c652e436f72654465766963652e436f72654465766963655365727669636500007479706500000000004000000200000000000000')
        kernel=types.SimpleNamespace(record=lambda event:None,_audit=lambda:bytes(32))
        reply=Launchd(kernel).handle(dict(id=0x400002c8,body=real,descriptors=[]))
        self.assertEqual(decode_dictionary(bytes(reply['body']),[])['error'],124)

    def test_routine_712_peer_pid_has_no_fabricated_launchd_job_attributes(self):
        import types
        from arm64_launchd import Launchd,decode_dictionary,encode_dictionary
        kernel=types.SimpleNamespace(record=lambda event:None,_audit=lambda:bytes(32))
        launchd=Launchd(kernel)
        def query(pid):
            return launchd.handle(dict(id=0x400002c8,body=encode_dictionary({'pid':pid}),descriptors=[]))
        reply=decode_dictionary(query(123)['body'],[])
        self.assertEqual(reply['error'],113)
        self.assertNotIn('attrs',reply)
        launchd.launched_services={'real-helper':dict(pid=124)}
        with self.assertRaisesRegex(ValueError,'managed service'):query(124)
        for pid in (0,-1,True):
            with self.subTest(pid=pid),self.assertRaises(ValueError):query(pid)

    def test_remove_unknown_job_does_not_remove_an_owned_service(self):
        import types
        from arm64_launchd import Launchd,decode_dictionary,encode_dictionary
        events=[]
        kernel=types.SimpleNamespace(record=events.append,_audit=lambda:bytes(32))
        launchd=Launchd(kernel)
        launchd.services['owned-service']=123
        real=bytes.fromhex('435058400500000000f00000c80000000500000068616e646c6500000040000000000000000000006c65676163792d736572766963652d6c6f6f6b757000000000200000010000006e616d65000000000090000047000000636f6d2e6170706c652e436f726553696d756c61746f722e53696d4465766963652e44373636463237372d373238332d344446372d394443312d33394234374237393041393500007479706500000000004000000700000000000000617474656d70742d756e6c6f61642d70726f746563746564000000000020000001000000')
        request=decode_dictionary(real,[])
        message=dict(id=0x40000321,body=real,descriptors=[])
        reply=launchd.handle(message)
        self.assertEqual(decode_dictionary(bytes(reply['body']),[])['error'],3)
        self.assertEqual(launchd.services,{'owned-service':123})
        request['name']='owned-service';message['body']=encode_dictionary(request)
        reply=launchd.handle(message)
        self.assertEqual(decode_dictionary(bytes(reply['body']),[])['error'],3)
        self.assertEqual(launchd.services,{'owned-service':123})
        request['type']=5;message['body']=encode_dictionary(request)
        with self.assertRaisesRegex(ValueError,'measured shape'):
            launchd.handle(message)

    @unittest.skipUnless(hasattr(os,'pidfd_open'),'Linux pidfd required')
    def test_remove_job_terminates_only_its_verified_native_child(self):
        import types,subprocess,sys
        from arm64_launchd import Launchd,decode_dictionary,encode_dictionary
        from arm64_process import _CURRENT_PROCESS
        first=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])
        second=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])
        try:
            kernel=types.SimpleNamespace(record=lambda e:None,_audit=lambda:bytes(32),ports={})
            process=types.SimpleNamespace(kernel=kernel,children={first.pid:{'path':'fixture'},second.pid:{'path':'fixture'}})
            launchd=Launchd(kernel)
            def entry(pid,port):
                fields=pathlib.Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
                return dict(pid=pid,port=port,start_ticks=int(fields[19]))
            launchd.services={'first':123,'second':456}
            launchd.launched_services={'first':entry(first.pid,123),'second':entry(second.pid,456)}
            launchd.submitted_jobs={'first':dict(pid=first.pid,names=['first'],job={'Program':'fixture'})}
            token=_CURRENT_PROCESS.set(process)
            try:
                request={'handle':0,'type':7,'name':'first','legacy-service-lookup':True,'attempt-unload-protected':True,'wait':True}
                reply=launchd.handle(dict(id=0x40000321,body=encode_dictionary(request),descriptors=[]))
            finally:_CURRENT_PROCESS.reset(token)
            self.assertEqual(decode_dictionary(bytes(reply['body']),[])['error'],0)
            self.assertEqual(first.wait(timeout=5),-15)
            self.assertIsNone(second.poll())
            self.assertEqual(launchd.services,{'second':456})
            self.assertEqual(launchd.submitted_jobs,{})
        finally:
            for child in (first,second):
                if child.poll() is None:child.terminate()
                child.wait(timeout=5)
    def test_kill_of_a_job_that_is_not_running_answers_no_such_process(self):
        # r73's real bytes, from real xpc_connection_kill for real Xcode's Git service, signal 9, own pid 0x282dcb.
        import struct,types
        from arm64_launchd import Launchd,decode_dictionary
        real=bytes.fromhex('435058400500000000f000009c0000000400000068616e646c65000000400000cb2d2800000000006e616d6500000000009000004a000000636f6d2e6170706c652e64742e58636f64652e736f75726365636f6e74726f6c2e4769742e42413741423935372d383043412d343131352d393941412d46343837453043304446423900000074797065000000000040000005000000000000007369676e616c0000003000000900000000000000')
        audit=struct.pack('<8I',0,0,0,0,0,0x282dcb,0,0)
        kernel=types.SimpleNamespace(record=lambda event:None,_audit=lambda:audit)
        launchd=Launchd(kernel)
        reply=launchd.handle(dict(id=0x4000032c,body=real,descriptors=[],sender_audit=audit))
        self.assertEqual(decode_dictionary(bytes(reply['body']),[])['error'],3)
        launchd.launched_services={'com.apple.dt.Xcode.sourcecontrol.Git.BA7AB957-80CA-4115-99AA-F487E0C0DFB9':{}}
        with self.assertRaisesRegex(ValueError,'launched service'):launchd.handle(dict(id=0x4000032c,body=real,descriptors=[],sender_audit=audit))
    def test_an_extension_check_in_from_this_process_is_received(self):
        # r76's real bytes, from real launch_extension_check_in_live_4UIKit, own pid 0x286cb5.
        import struct,types
        from arm64_launchd import Launchd,decode_dictionary
        real=bytes.fromhex('435058400500000000f000003c0000000300000068616e646c65000000400000b56c28000000000073656c6600000000002000000100000074797065000000000040000005000000'+'00000000')
        audit=struct.pack('<8I',0,0,0,0,0,0x286cb5,0,0)
        kernel=types.SimpleNamespace(record=lambda event:None,_audit=lambda:audit)
        launchd=Launchd(kernel)
        reply=launchd.handle(dict(id=0x400002cc,body=real,descriptors=[],sender_audit=audit))
        self.assertEqual(decode_dictionary(bytes(reply['body']),[])['error'],0)
        other=struct.pack('<8I',0,0,0,0,0,0x1234,0,0)
        with self.assertRaisesRegex(ValueError,'measured shape'):launchd.handle(dict(id=0x400002cc,body=real,descriptors=[],sender_audit=other))
    def test_a_job_that_is_not_here_is_neither_loaded_nor_enabled(self):
        # r76's real bytes, from real SMJobIsEnabled for com.apple.smbd, under real FinderKit's sidebar.
        import types
        from arm64_launchd import Launchd,decode_dictionary
        real=bytes.fromhex('435058400500000000f000004c0000000300000068616e646c6500000040000000000000000000006e616d6500000000009000000f000000636f6d2e6170706c652e736d6264000074797065000000000040000001000000000000000000')[:92]
        kernel=types.SimpleNamespace(record=lambda event:None,_audit=lambda:bytes(32))
        launchd=Launchd(kernel)
        answer=decode_dictionary(bytes(launchd.handle(dict(id=0x4000032b,body=real,descriptors=[]))['body']),[])
        self.assertIs(answer['loaded'],False);self.assertIs(answer['enabled'],False)
        launchd.launched_services={'com.apple.smbd':{}}
        with self.assertRaisesRegex(ValueError,'launched service'):launchd.handle(dict(id=0x4000032b,body=real,descriptors=[]))
    def test_check_in_of_a_name_no_plist_claims_is_unknown(self):
        # r72's real bytes, from real bootstrap_check_in3 for com.apple.dt.Xcode.ServiceProvider, with its domain port.
        import types
        from arm64_launchd import Launchd,decode_dictionary
        real=bytes.fromhex('435058400500000000f00000840000000500000068616e646c650000004000000000000000000000666c6167730000000040000000000000000000006e616d65000000000090000023000000636f6d2e6170706c652e64742e58636f64652e5365727669636550726f766964657200007479706500000000004000000700000000000000646f6d61696e2d706f72740000d00000')
        kernel=types.SimpleNamespace(record=lambda event:None,_audit=lambda:bytes(32))
        reply=Launchd(kernel).handle(dict(id=0x400000ce,body=real,descriptors=[dict(kind='port',name=0x103,disposition=17)]))
        self.assertEqual(decode_dictionary(bytes(reply['body']),[])['error'],1102)
    def test_lookup_relaunches_ended_embedded_service_instead_of_sending_dead_port(self):
        import types
        from unittest.mock import patch
        from arm64_launchd import Launchd, encode_dictionary
        import arm64_service_launch as launch

        name = 'com.apple.CoreSimulator.CoreSimulatorService'
        kernel = types.SimpleNamespace(ports={81: {'kind':'dead'}, 96:{'kind':'guest','receive':True}},
                                       record=lambda event: None, _audit=lambda:bytes(32), task_world=object())
        launchd = Launchd(kernel)
        launchd.services[name] = 81
        launchd.launched_services = {name:{'port':81,'pid':199}}
        launchd.pid_domain_services = {name:{'bundle':'/native-service'}}
        request = dict(id=0x40000324, body=encode_dictionary({'type':5,'handle':556,'name':name,'flags':0,'lookup-handle':0}),descriptors=[])
        with patch.object(launch.ProcessSupport,'task_ended',return_value=False), patch.object(launch,'start') as start:
            reply=launchd.handle(request)
            self.assertNotIn('descriptors',reply)
            start.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            bundle = pathlib.Path(directory)/'native-service'/'Contents'
            executable = bundle/'MacOS'/'native'
            executable.parent.mkdir(parents=True)
            executable.touch()
            (bundle/'Info.plist').write_bytes(plistlib.dumps({'CFBundleExecutable':'native','XPCService':{}}))
            kernel.host_path = lambda guest: str(pathlib.Path(directory)/guest.lstrip('/'))
            with patch.object(launch.ProcessSupport,'task_ended',return_value=True), patch.object(launch,'allowed',return_value=True), \
                 patch.object(launch,'start',return_value=96) as start:
                reply=launchd.handle(request)
                self.assertEqual(reply['descriptors'],[{'name':96,'disposition':20}])
                start.assert_called_once()
    def test_a_launched_daemon_gets_the_port_its_clients_hold_through_bootstrap_check_in(self):
        # Real diskarbitrationd checks in through real bootstrap_check_in3, which reads the reply's "port". Bytes as above, with the name marked launched.
        import types
        from arm64_launchd import Launchd
        real=bytes.fromhex('435058400500000000f00000840000000500000068616e646c650000004000000000000000000000666c6167730000000040000000000000000000006e616d65000000000090000023000000636f6d2e6170706c652e64742e58636f64652e5365727669636550726f766964657200007479706500000000004000000700000000000000646f6d61696e2d706f72740000d00000')
        kernel=types.SimpleNamespace(record=lambda event:None,_audit=lambda:bytes(32))
        launchd=Launchd(kernel);job=dict(checked_in=False,port=0x777);launchd.launched_services={'com.apple.dt.Xcode.ServiceProvider':job}
        request=dict(id=0x400000ce,body=real,descriptors=[dict(kind='port',name=0x103,disposition=17)])
        reply=launchd.handle(request)
        self.assertEqual(reply['descriptors'],[dict(name=0x777,disposition=16)]);self.assertTrue(job['checked_in'])
        with self.assertRaisesRegex(ValueError,'Second bootstrap_check_in'):launchd.handle(request)
    def test_remote_event_lookup_returns_unsupported_without_publisher(self):
        from types import SimpleNamespace
        from arm64_launchd import Launchd,encode_dictionary,decode_dictionary
        from arm64_scout import ENOTSUP
        launchd=Launchd(SimpleNamespace(record=lambda e:None,_audit=lambda:bytes(32)))
        request=dict(stream='com.apple.remoted.service',name='com.apple.testmanagerd.control')
        reply=launchd.handle(dict(id=0x40000191,body=encode_dictionary(request),descriptors=[]))
        self.assertEqual(decode_dictionary(bytes(reply['body']),[])['error'],ENOTSUP)

    def test_local_agent_and_remote_daemon_share_a_filename(self):
        from types import SimpleNamespace
        from arm64_service_launch import daemon_plist,job_claims_event
        with tempfile.TemporaryDirectory() as temp:
            root=pathlib.Path(temp)
            kernel=SimpleNamespace(host_path=lambda path:str(root/path.lstrip('/')),
                                   view_directories=lambda path,host:[host])
            name='com.apple.testmanagerd'
            agent=root/'System/Library/LaunchAgents'/f'{name}.plist'
            daemon=root/'System/Library/LaunchDaemons'/f'{name}.plist'
            remote='com.apple.dt.xctestd.remote.runner'
            for path,services in ((daemon,[remote]),(agent,[name,name+'.control'])):
                path.parent.mkdir(parents=True)
                path.write_bytes(plistlib.dumps(dict(MachServices=dict.fromkeys(services,True))))
            self.assertEqual(daemon_plist(kernel,name),str(agent))
            self.assertEqual(daemon_plist(kernel,name+'.control'),str(agent))
            self.assertEqual(daemon_plist(kernel,remote),str(daemon))
            self.assertIsNone(daemon_plist(kernel,name+'.unknown'))
            server=SimpleNamespace(kernel=kernel,launched_services={name:dict(pid=91)})
            self.assertFalse(job_claims_event(server,91,'com.apple.remoted.service'))
            info=plistlib.loads(agent.read_bytes())
            info['RemoteServices']={name+'.control':{}}
            agent.write_bytes(plistlib.dumps(info))
            self.assertTrue(job_claims_event(server,91,'com.apple.remoted.service'))
            self.assertFalse(job_claims_event(server,92,'com.apple.remoted.service'))
            self.assertFalse(job_claims_event(server,91,'unrelated'))

    def test_a_daemon_plist_is_found_by_the_name_it_claims(self):
        # The real icon agent's plist claims com.apple.iconservices under another file name. Measured in the real OS image.
        import types
        from arm64_service_launch import daemon_plist
        with tempfile.TemporaryDirectory() as temp:
            for label,claim in (('com.apple.iconservices.iconservicesagent','com.apple.iconservices'),('com.apple.trustd','com.apple.trustd')):
                with open(os.path.join(temp,label+'.plist'),'wb') as stream:plistlib.dump(dict(Label=label,MachServices={claim:True}),stream)
            kernel=types.SimpleNamespace(host_path=lambda path:temp if path=='/System/Library/LaunchDaemons' else None,
                                         view_directories=lambda path,host:[host])
            self.assertEqual(os.path.basename(daemon_plist(kernel,'com.apple.iconservices')),'com.apple.iconservices.iconservicesagent.plist')
            self.assertEqual(os.path.basename(daemon_plist(kernel,'com.apple.trustd')),'com.apple.trustd.plist')
            self.assertIsNone(daemon_plist(kernel,'com.apple.nothing'))
            self.assertIsNone(daemon_plist(types.SimpleNamespace(host_path=lambda path:None),'com.apple.trustd'))
    def test_daemon_overlay_keeps_underlying_jobs_and_shadows_only_matching_names(self):
        import types
        from arm64_service_launch import daemon_plist,daemon_plists
        with tempfile.TemporaryDirectory() as temp:
            upper=pathlib.Path(temp)/'upper';lower=pathlib.Path(temp)/'lower'
            upper.mkdir();lower.mkdir()
            for folder,filename,service in ((upper,'configd.plist','configd.override'),
                                            (lower,'configd.plist','configd.hidden'),
                                            (lower,'notifyd.plist','notification.center')):
                (folder/filename).write_bytes(plistlib.dumps(dict(MachServices={service:True})))
            kernel=types.SimpleNamespace(host_path=lambda path:str(upper) if path=='/System/Library/LaunchDaemons' else None,
                                         view_directories=lambda path,host:[str(upper),str(lower)])
            self.assertEqual(daemon_plist(kernel,'configd.override'),str(upper/'configd.plist'))
            self.assertEqual(daemon_plist(kernel,'notification.center'),str(lower/'notifyd.plist'))
            self.assertIsNone(daemon_plist(kernel,'configd.hidden'))
            self.assertEqual(len(list(daemon_plists(kernel,'/System/Library/LaunchDaemons'))),2)
    def test_a_job_with_many_names_runs_once_and_holds_every_port(self):
        # Real lsd's plist claims 13 names for one process. Real launchd runs it once, holding a right for each.
        import types
        from arm64_launchd import Launchd
        import arm64_service_launch as launch
        with tempfile.TemporaryDirectory() as temp:
            plists=os.path.join(temp,'daemons');os.mkdir(plists)
            program=os.path.join(temp,'lsd');open(program,'wb').close()
            with open(os.path.join(plists,'com.apple.lsd.plist'),'wb') as stream:
                plistlib.dump(dict(Label='com.apple.lsd',ProgramArguments=['/usr/libexec/lsd','runAsRoot'],MachServices={'com.apple.lsd.mapdb':True,'com.apple.lsd.modifydb':True,'com.apple.lsd.open':True}),stream)
            names=iter(range(0x100,0x10000,0x100))
            ports={}
            def new_port(kind, **fields):
                identifier=next(names)
                ports[identifier]=dict(fields,kind=kind)
                return identifier
            kernel=types.SimpleNamespace(new_port=new_port,ports=ports,_port=lambda name:ports[name],record=lambda event:None,
                                         host_path=lambda path:plists if path=='/System/Library/LaunchDaemons' else program if path=='/usr/libexec/lsd' else None,
                                         view_directories=lambda path,host:[host])
            launchd=Launchd(kernel)
            spawned=[];recorded_pid=os.getpid() # start() records the actual /proc identity.
            def spawn(number,request,event):spawned.append(request);event['childPid']=recorded_pid
            process=types.SimpleNamespace(spawn_children=True,spawn_child=spawn)
            token=launch._CURRENT_PROCESS.set(process)
            try:
                with mock.patch.dict(os.environ,LUMENWING_LAUNCH_SERVICES='com.apple.lsd.mapdb'):
                    first=launch.launch_daemon(launchd,'com.apple.lsd.mapdb')
                    second=launch.launch_daemon(launchd,'com.apple.lsd.modifydb')
                    again=launch.launch_daemon(launchd,'com.apple.lsd.mapdb')
            finally:launch._CURRENT_PROCESS.reset(token)
            self.assertEqual(len(spawned),1)
            self.assertEqual(first,again);self.assertNotEqual(first,second)
            self.assertEqual(sorted(launchd.services),['com.apple.lsd.mapdb','com.apple.lsd.modifydb','com.apple.lsd.open'])
            self.assertEqual({entry['pid'] for entry in launchd.launched_services.values()},{recorded_pid})
            self.assertTrue(launch.job_claims_event(types.SimpleNamespace(kernel=kernel,launched_services=launchd.launched_services),recorded_pid,'none') is False)
    def test_a_service_not_on_the_list_is_unavailable_and_nothing_starts(self):
        # r61: real Xcode looks up ViewBridgeAuxiliary on its way to its window, and goes on without it. Launching everything would cost a guest each.
        with mock.patch.dict(os.environ,LUMENWING_LAUNCH_SERVICES='com.macrun.test.other'):
            with tempfile.TemporaryDirectory() as name:
                app=self.bundle(pathlib.Path(name),CLIENT_FAILS)
                result=base.run(app,pathlib.Path(name),base.ProcessSupport(spawn_children=True))
                self.assertEqual(result['exitCode'],43,result.get('stderr'))
                self.assertFalse(result.get('childProcesses'))
    def test_with_a_live_folder_a_child_leaves_for_its_image_and_the_parent_folder_stays_clean(self):
        # r61: the live runner took the exec request for a stop, in the child, and wrote into the parent's folder.
        with tempfile.TemporaryDirectory() as name,tempfile.TemporaryDirectory() as live:
            app=self.bundle(pathlib.Path(name),CLIENT)
            with mock.patch.dict(os.environ,LUMENWING_LIVE_DIR=live):
                result=base.run(app,pathlib.Path(name),base.ProcessSupport(spawn_children=True))
            self.assertEqual(result['exitCode'],42,result.get('stderr'))
            self.assertFalse((pathlib.Path(live)/'stop.json').exists())
            self.assertTrue(list(pathlib.Path(live).glob('child-*')))

if __name__=='__main__':unittest.main()
