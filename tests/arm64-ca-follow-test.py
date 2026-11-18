"""Source discovery contracts, TEST proc trees; no source/app is started."""
import json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_ca_follow import active_sources,measured_canvas,captured_source_ready,active_peer_clients,missing_history
from arm64_ca_companion import source_pause
class Discovery(unittest.TestCase):
    def test_no_native_guest_until_actual_source_capture_prefix_exists(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp);source=dict(folder=temp,pid=123);root=folder/'ca-commits';root.mkdir()
            self.assertFalse(captured_source_ready(source))
            (root/'0-commit.json').write_text('{}')
            (root/'capture-format.json').write_text(json.dumps(dict(source_epoch=122,valid_count=1)))
            self.assertFalse(captured_source_ready(source))
            (root/'capture-format.json').write_text(json.dumps(dict(source_epoch=123,valid_count=0)))
            self.assertFalse(captured_source_ready(source))
            (root/'capture-format.json').write_text(json.dumps(dict(source_epoch=123,valid_count=1)))
            self.assertTrue(captured_source_ready(source))
    def test_a_history_that_starts_late_is_named_and_never_replayed(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp);source=dict(folder=temp,pid=123);root=folder/'ca-commits'
            self.assertIsNone(missing_history(source))
            root.mkdir();(root/'capture-format.json').write_text(json.dumps(dict(first_manifest_index=3,source_epoch=123,valid_count=13)))
            (root/'3-commit.json').write_text('{}')
            self.assertEqual(missing_history(source),3);self.assertFalse(captured_source_ready(source))
            (root/'capture-format.json').write_text(json.dumps(dict(first_manifest_index=0,source_epoch=123,valid_count=1)))
            self.assertIsNone(missing_history(source))
    def test_explicit_peer_identity_must_match_exact_argv_and_live_state(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);proc=root/'proc';proc.mkdir();config=root/'peers.json'
            peers=[]
            for pid,arg,state in [(123,'client.py','R'),(124,'other.py','R'),(125,'client.py','Z')]:
                d=proc/str(pid);d.mkdir();(d/'cmdline').write_bytes(f'python3\0{arg}\0TEST\0'.encode());(d/'stat').write_text(f'{pid} (python3) {state} 1 0')
                peers.append(dict(pid=pid,required_args=['client.py','TEST']))
            config.write_text(json.dumps(peers));self.assertEqual(active_peer_clients(config,proc),[123])
            config.write_text('[{}]')
            with self.assertRaisesRegex(ValueError,'PID'):active_peer_clients(config,proc)
    def test_only_actual_native_extent_failure_can_enlarge_canvas(self):
        status=dict(error='Actual native root extent exceeds configured render canvas',native_root_bounds=[0,0,480,632],width=480,height=628)
        self.assertEqual(measured_canvas(status),(480,632))
        self.assertIsNone(measured_canvas(dict(status,error='unrelated native error')))
        self.assertIsNone(measured_canvas(dict(status,native_root_bounds=[-1,0,480,632])))
    def test_unresolved_stop_is_not_reported_as_interactive_idle(self):
        import os
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp);(folder/'stop.json').write_text(json.dumps(dict(stop=2,error='TEST unsupported request')))
            self.assertTrue(source_pause(folder)['paused'])
            (folder/'reload.json').write_text(json.dumps(dict(stop=2)))
            os.utime(folder/'stop.json',ns=(100,100));os.utime(folder/'reload.json',ns=(200,200))
            self.assertFalse(source_pause(folder)['paused'])
    def test_only_active_matching_xcode_captures_are_selected_in_run_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);live=root/'live';live.mkdir();proc=root/'proc';proc.mkdir()
            for run,pid,exe,state,trace in [('r9',901,'Xcode','S','xcode-r9.json'),('r10',1001,'Xcode','R','xcode-r10.json'),
                    ('r11',1101,'TestClient','R','xcode-r11.json'),('r12',1201,'Xcode','Z','xcode-r12.json'),
                    ('r13',1301,'Xcode','R','xcode-r-other.json')]:
                folder=live/run;folder.mkdir();(folder/'ca-capture-on').touch();(folder/'progress.json').write_text(json.dumps(dict(pid=pid)))
                task=proc/str(pid);task.mkdir();(task/'cmdline').write_bytes(f'python3\0runtime.py\0/test/Contents/MacOS/{exe}\0--trace\0/{trace}\0'.encode())
                (task/'stat').write_text(f'{pid} (python3) {state} 1 0')
            result=active_sources(live,proc)
            self.assertEqual([item['run'] for item in result],['r9','r10'])
if __name__=='__main__':unittest.main()
