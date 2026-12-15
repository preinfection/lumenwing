import ctypes
import json
import os
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_display_timing as timing
from arm64_mach import HostRegion

class TimingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'timing.json'
        self.sample=dict(version=1,kind='windows-dxgi-wait-for-vblank',
                         sample_unix_ns=1_000_000_000,period_ns=16_666_667,sequence=20,pid=123)
    def tearDown(self):self.tmp.cleanup()
    def read(self):
        self.path.write_text(json.dumps(self.sample))
        with patch.object(timing.time,'monotonic_ns',side_effect=[500_000_000,500_000_100]),patch.object(timing.time,'time_ns',return_value=1_010_000_000):
            return timing.host_timing(self.path)
    def test_observed_sample_uses_real_phase_and_period(self):
        result=self.read()
        self.assertEqual(result['phase'],490_000_050)
        self.assertEqual(result['period'],16_666_667)
        self.assertEqual(result['windows_pid'],123)
        self.assertEqual(result['sample_age_ns'],10_000_000)
    def test_stale_and_future_samples_are_not_extrapolated(self):
        for stamp in (100_000_000,1_020_000_000):
            self.sample['sample_unix_ns']=stamp
            self.assertIsNone(self.read())
    def test_unmeasured_and_invalid_periods_are_refused(self):
        for value in (0,1,1_000_000_000,True,'16666667'):
            self.sample['period_ns']=value
            self.assertIsNone(self.read())
    def test_wrong_provenance_or_short_sequence_is_refused(self):
        self.sample['kind']='nominal-timer'
        self.assertIsNone(self.read())
        self.sample['kind']='windows-dxgi-wait-for-vblank'
        self.sample['sequence']=19
        self.assertIsNone(self.read())
    def test_missing_and_partial_files_are_unavailable(self):
        self.assertIsNone(timing.host_timing(self.path))
        self.path.write_text('{')
        self.assertIsNone(timing.host_timing(self.path))
        self.path.write_text('[]')
        self.assertIsNone(timing.host_timing(self.path))
    def test_fixed_rate_page_matches_decoded_reader_offsets(self):
        page=timing.fixed_rate_page(dict(phase=123456789,period=16666667))
        self.assertEqual(len(page),144)
        self.assertEqual(page[136],1)
        self.assertEqual(struct.unpack_from('<Q',page,16)[0],123456789)
        # The raw Mach fields are 24 MHz mach ticks (guest_clock): ns*3//125.
        self.assertEqual(struct.unpack_from('<QQ',page,24),(16666667*3//125,123456789*3//125))
        self.assertEqual(struct.unpack_from('<Q',page,8)[0],16666667)
        self.assertEqual(timing.fixed_rate_page(None),bytes(144))
    def test_live_page_is_invalidated_when_hardware_source_stops(self):
        region=HostRegion(16384,False)
        server=SimpleNamespace(refresh_timing_memory=99)
        kernel=SimpleNamespace(launchd=SimpleNamespace(windowserver=server),
                               ports={99:dict(region=region,protection=1)},record=lambda item:None)
        observed=dict(phase=1234,period=16666667,sequence=20,windows_pid=77)
        with patch.dict(os.environ,{'LUMENWING_HOST_VBLANK_PAGE':'1','LUMENWING_HOST_VBLANK_FILE':'observed.json'}):
            with patch.object(timing,'host_timing',return_value=observed):
                timing.poll_refresh_page(kernel,force=True)
                self.assertEqual(ctypes.string_at(region.address+136,1),b'\x01')
            with patch.object(timing,'host_timing',return_value=None):
                timing.poll_refresh_page(kernel,force=True)
                self.assertEqual(ctypes.string_at(region.address,144),bytes(144))
        self.assertEqual(kernel.ports[99]['protection'],1)

if __name__=='__main__':unittest.main(verbosity=2)
