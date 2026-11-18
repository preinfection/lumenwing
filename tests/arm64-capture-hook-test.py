#!/usr/bin/env python3
"""The capture hook must fire on code Unicorn translated before the hook was added: r49's capture never fired for this reason. Real Unicorn, a small hand-written ARM64 call."""
import os,struct,sys,types,unittest
HERE=os.path.dirname(os.path.abspath(__file__))
sys.path[:0]=['/root/macrun-tools/arm64-deps',os.path.join(HERE,'..','wsl')]
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_CODE
from arm64_window_capture import poll_capture_request
BASE=0x10000
class CaptureHook(unittest.TestCase):
    def machine(self):
        m=Uc(UC_ARCH_ARM64,UC_MODE_ARM);m.mem_map(BASE,0x1000)
        m.mem_write(BASE,struct.pack('<2I',0x94000040,0xd503201f)) # bl +0x100; nop, the sentinel
        m.mem_write(BASE+0x100,struct.pack('<2I',0x91000400,0xd65f03c0)) # add x0,x0,#1; ret
        return m
    def test_a_run_already_holding_the_hook_reaches_translated_code_once_polled(self):
        m=self.machine();m.emu_start(BASE,BASE+4)
        hits=[];hook=m.hook_add(UC_HOOK_CODE,lambda uc,a,s,u:hits.append(a),begin=BASE+0x100,end=BASE+0x100)
        kernel=types.SimpleNamespace(machine=m,native_capture_event_hook=hook,current=types.SimpleNamespace(ident=2))
        m.emu_start(BASE,BASE+4);self.assertEqual(hits,[],'Unicorn changed: the hook now reaches translated code, so this fix may be unneeded')
        poll_capture_request(kernel)
        self.assertTrue(kernel.native_capture_entry_forgotten)
        m.emu_start(BASE,BASE+4);self.assertEqual(hits,[BASE+0x100])
    def test_no_hook_means_no_flush(self):
        m=self.machine()
        kernel=types.SimpleNamespace(machine=m,current=types.SimpleNamespace(ident=2))
        poll_capture_request(kernel)
        self.assertFalse(hasattr(kernel,'native_capture_entry_forgotten'))
if __name__=='__main__':unittest.main(verbosity=2)
