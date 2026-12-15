"""Saved-log review separates native failures from deliberate shutdown."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools/simulator'))
from diagnose import classify_error,inspect_saved_run


class SavedDiagnostics(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.trial=Path(self.directory.name);self.run=self.trial/'ios-standalone-fixture'
        (self.run/'live').mkdir(parents=True);(self.run/'procs').mkdir()
        self.group=self.trial/'cgroup';self.group.mkdir();(self.group/'cgroup.procs').write_text('')
        (self.trial/'trial.json').write_text(json.dumps({'launcher':100,'cgroup':str(self.group)}))

    def process(self,pid,name,report=None):
        folder=self.run/'live'/f'child-{pid}';folder.mkdir()
        (self.run/'procs'/str(pid)).write_text('/native/'+name)
        if report is not None:(folder/'child-report.json').write_text(json.dumps(report))
        return folder

    def test_shutdown_is_not_counted_as_a_widget_or_emulator_failure(self):
        self.process(101,'SpringBoard',{'error':'Signal 15 from outside this process reached in poll; this is a measurement limit, not a guest failure'})
        self.process(102,'CalendarWidgetExtension',{'error':'killed by signal 9 from pid 111'})
        self.process(103,'ContextService',{'error':'Cross-task transfer of a semaphore right is not implemented'})
        result=inspect_saved_run(self.trial)
        self.assertEqual(result['state'],'stopped')
        self.assertEqual(result['failure_counts'],{'external_stop_or_limit':1,'native_kill_request':1,'unsupported_emulation':1})

    def test_native_kill_is_not_treated_as_an_external_stop(self):
        self.assertEqual(classify_error('killed by signal 15 from pid 111'),'native_kill_request')
        self.assertEqual(classify_error('Guest called abort(): display unavailable'),'native_abort')
        self.assertEqual(classify_error('Guest CPU exception 7'),'other_failure')

    def test_root_app_failure_is_not_lost_when_no_child_failed(self):
        (self.run/'trace.json').write_text(json.dumps({'status':'blocked','exitCode':None,
                                                     'error':'Guest called abort(): root application failed'}))
        result=inspect_saved_run(self.run)
        self.assertEqual(result['root_result']['category'],'native_abort')
        self.assertEqual(result['failure_counts'],{})

    def test_missing_cgroup_does_not_prevent_stopped_log_review(self):
        (self.group/'cgroup.procs').unlink();self.group.rmdir()
        self.assertEqual(inspect_saved_run(self.trial)['state'],'stopped')

    def test_unreadable_cgroup_is_unknown_not_falsely_stopped(self):
        original=Path.read_text
        def read(path,*args,**kwargs):
            if path==self.group/'cgroup.procs':raise PermissionError('fixture')
            return original(path,*args,**kwargs)
        with patch.object(Path,'read_text',read):result=inspect_saved_run(self.trial)
        self.assertEqual(result['state'],'unknown')
        self.assertEqual(result['warnings'][0]['problem'],'PermissionError')

    def test_xcode_saved_source_can_be_read_without_trial_metadata(self):
        self.process(101,'ContextService',{'error':'Cross-task transfer of a semaphore right is not implemented'})
        result=inspect_saved_run(self.run)
        self.assertEqual(result['state'],'unknown')
        self.assertEqual(result['failure_counts'],{'unsupported_emulation':1})

    def test_a_historical_stop_with_successful_reload_is_marked_resumed(self):
        folder=self.process(101,'PosterBoard')
        (folder/'stop.json').write_text(json.dumps({'stop':2,'hostPid':101,'error':'old stop'}))
        (folder/'reload.json').write_text(json.dumps({'stop':2,'failed':[]}))
        self.assertTrue(inspect_saved_run(self.trial)['diagnostic_stops'][0]['resumed'])
        (folder/'stop.json').write_text(json.dumps({'stop':3,'hostPid':101,'error':'new stop'}))
        self.assertFalse(inspect_saved_run(self.trial)['diagnostic_stops'][0]['resumed'])

    def test_failed_reload_does_not_hide_a_stop(self):
        folder=self.process(101,'PosterBoard')
        (folder/'stop.json').write_text(json.dumps({'stop':1,'hostPid':101,'error':'stop'}))
        (folder/'reload.json').write_text(json.dumps({'stop':1,'failed':['source syntax error']}))
        self.assertFalse(inspect_saved_run(self.trial)['diagnostic_stops'][0]['resumed'])

    def test_partial_artifact_does_not_discard_other_failures(self):
        folder=self.process(101,'ContextService');(folder/'child-report.json').write_text('{')
        self.process(102,'chronod',{'error':'Guest called abort(): display unavailable'})
        result=inspect_saved_run(self.trial)
        self.assertEqual(result['failure_counts'],{'native_abort':1})
        self.assertEqual(len(result['warnings']),1)

    def test_widget_and_cache_events_never_establish_visual_success(self):
        folder=self.process(101,'chronod')
        (folder/'guest-watch.txt').write_text('00:00:00 Session operation getAllDescriptors watchdog fired. Cancelling session.\n')
        folder=self.process(102,'PosterBoard')
        (folder/'guest-watch.txt').write_text('00:00:00 PBFLockScreenColorConfigurationCache: wrote %lu configurations\n'
                                           '00:00:00 END PosterBoard descriptor filesystem copy: x0=0x1 x1=0x0\n')
        result=inspect_saved_run(self.trial)
        services={row['image']:row['counts'] for row in result['services']}
        self.assertEqual(services['chronod']['descriptor_watchdog_cancellations'],1)
        self.assertEqual(services['PosterBoard'],{'color_cache_writes':1,'descriptor_copy_successes':1})
        self.assertEqual(result['visual_verification'],'Not established by log inspection')

    def test_target_widget_timeouts_survive_later_unrelated_events(self):
        folder=self.process(101,'chronod')
        target='00:01:00 CalendarWidgetExtension getAllDescriptors watchdog fired. Cancelling session.\n'
        (folder/'guest-watch.txt').write_text(target+'00:02:00 unrelated getAllDescriptors event\n'*30)
        service=inspect_saved_run(self.trial)['services'][0]
        self.assertEqual(service['first_log_time'],'00:01:00')
        self.assertEqual(service['last_log_time'],'00:02:00')
        self.assertEqual(service['widget_sessions']['CalendarWidgetExtension'],[target.strip()])


if __name__=='__main__':unittest.main()
