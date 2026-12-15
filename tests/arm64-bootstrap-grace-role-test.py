"""Executable-role caching must preserve the native timer's eligibility and bounds."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_bootstrap_grace as grace

DEVICE='D766F277-7283-4DF7-9DC1-39B47B790A95'
SERVICE='/x/com.apple.CoreSimulator.CoreSimulatorService'

class GraceRoleTests(unittest.TestCase):
    def setUp(self):
        self.environment=patch.dict(os.environ,{'LUMENWING_BOOTSTRAP_GRACE_SECONDS':'120','LUMENWING_BOOT_DEVICE_UDID':DEVICE})
        self.environment.start();self.addCleanup(self.environment.stop)
        self.now=10**12
        clock=patch.object(grace.guest_time,'monotonic_ns',return_value=self.now)
        self.clock=clock.start();self.addCleanup(clock.stop)

    def test_other_executables_never_change_the_same_timer(self):
        class Note:
            ident=grace.IDENT;filter=-7;period=0
        note=Note();note.deadline=self.now+35*10**9
        timers=SimpleNamespace(kernel=SimpleNamespace(main_path=None),knotes={note:object()})
        item=grace.BootstrapGrace(timers)
        for path in (None,'', '/x/SpringBoard', '/x/chronod', '/x/com.apple.CoreSimulator.CoreSimulatorService.fake'):
            timers.kernel.main_path=path
            for _ in range(50):item.tick()
            self.assertFalse(item.applied)
            self.assertEqual(note.deadline,self.now+35*10**9)
        self.clock.assert_not_called()

    def test_exec_path_change_rechecks_eligibility_and_preserves_grace(self):
        with tempfile.TemporaryDirectory() as folder:
            journal=Path(folder)/'launchd.jsonl'
            journal.write_text(json.dumps({'at':0,'request':{'request':{'SubmitJob':{'Label':'com.apple.CoreSimulator.SimDevice.'+DEVICE}}}})+'\n')
            class Note:
                ident=grace.IDENT;filter=-7;period=0
            note=Note();note.deadline=self.now+35*10**9
            queue=object()
            timers=SimpleNamespace(kernel=SimpleNamespace(main_path='/x/chronod'),knotes={note:queue})
            with patch.dict(os.environ,{'LUMENWING_LAUNCHD_LOG':str(journal),'LUMENWING_LIVE_DIR':folder}):
                item=grace.BootstrapGrace(timers);item.tick()
                timers.kernel.main_path=Path(SERVICE);item.tick()
                self.assertTrue(item.applied)
                self.assertEqual(note.deadline,self.now+155*10**9)
                receipt=json.loads((Path(folder)/'bootstrap-grace.json').read_text())
                self.assertEqual(receipt['additional_seconds'],120)
                self.assertTrue(receipt['native_reply_required'])
                note.deadline=item.original
                item.prepare(queue,note)
                self.assertEqual(note.deadline,self.now+155*10**9)
                for _ in range(50):item.tick()
                self.assertEqual(note.deadline,self.now+155*10**9)

    def test_service_changed_to_other_process_does_not_scan_or_delay(self):
        timers=SimpleNamespace(kernel=SimpleNamespace(main_path=SERVICE),knotes={})
        item=grace.BootstrapGrace(timers);item.tick()
        self.assertEqual(self.clock.call_count,1)
        timers.kernel.main_path='/x/chronod'
        for _ in range(50):item.tick()
        self.assertEqual(self.clock.call_count,1)
        self.assertFalse(item.applied)

if __name__=='__main__':unittest.main(verbosity=2)
