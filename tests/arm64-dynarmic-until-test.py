"""Unicorn-compatible exclusive execution endpoints, including unmapped pages."""
import struct
import os
from pathlib import Path
import sys
import unittest
from unicorn import Uc,UcError,UC_ARCH_ARM64,UC_MODE_ARM,UC_PROT_READ,UC_HOOK_MEM_FETCH_UNMAPPED,UC_ERR_FETCH_UNMAPPED
from unicorn.arm64_const import UC_ARM64_REG_X0,UC_ARM64_REG_LR,UC_ARM64_REG_PC
from unicorn.unicorn_py3.unicorn import uclib
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))


class Endpoints(unittest.TestCase):
    CODE=0x10000
    END=0x30000

    def machine(self):
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);machine.mem_map(self.CODE,4096)
        machine.mem_write(self.CODE,struct.pack('<I',0xd65f03c0)) # ret
        machine.reg_write(UC_ARM64_REG_LR,self.END)
        return machine

    def test_return_to_an_unmapped_endpoint_stops_without_fetching_it(self):
        machine=self.machine();fetches=[]
        machine.hook_add(UC_HOOK_MEM_FETCH_UNMAPPED,lambda *args:fetches.append(args[2]) or False)
        machine.emu_start(self.CODE,self.END)
        self.assertEqual(machine.reg_read(UC_ARM64_REG_PC),self.END);self.assertEqual(fetches,[])

    def test_endpoint_on_a_nonexecutable_page_is_not_executed(self):
        machine=self.machine();machine.mem_map(self.END,4096,UC_PROT_READ)
        machine.emu_start(self.CODE,self.END)
        self.assertEqual(machine.reg_read(UC_ARM64_REG_PC),self.END)

    def test_fallthrough_to_the_first_unmapped_byte_stops_at_the_boundary(self):
        machine=self.machine();begin=self.CODE+4092
        machine.mem_write(begin,struct.pack('<I',0xd2800540)) # mov x0,#42
        machine.emu_start(begin,self.CODE+4096)
        self.assertEqual(machine.reg_read(UC_ARM64_REG_X0),42)
        self.assertEqual(machine.reg_read(UC_ARM64_REG_PC),self.CODE+4096)

    def test_a_different_unmapped_branch_destination_still_faults(self):
        machine=self.machine();machine.reg_write(UC_ARM64_REG_LR,self.END+4096)
        with self.assertRaises(UcError) as error:machine.emu_start(self.CODE,self.END)
        self.assertEqual(error.exception.errno,UC_ERR_FETCH_UNMAPPED)
        self.assertEqual(machine.reg_read(UC_ARM64_REG_PC),self.END+4096)

    def test_changing_an_endpoint_does_not_leave_an_old_stop_in_translated_code(self):
        machine=self.machine()
        machine.mem_write(self.CODE,struct.pack('<II',0xd2800020,0xd2800040))
        machine.emu_start(self.CODE,self.CODE+4)
        self.assertEqual(machine.reg_read(UC_ARM64_REG_X0),1)
        machine.emu_start(self.CODE,self.CODE+8)
        self.assertEqual(machine.reg_read(UC_ARM64_REG_X0),2)

    @unittest.skipUnless(hasattr(uclib,'uc_macrun_set_quantum') and os.environ.get('LUMENWING_NATIVE_QUANTUM'),
                         'requires translated scheduling checkpoint')
    def test_a_completed_endpoint_does_not_generate_a_scheduler_yield(self):
        from arm64_native_quantum import NativeQuantum
        machine=self.machine();machine.emu_start(self.CODE,self.END)
        quantum=NativeQuantum(machine,os.environ['LUMENWING_NATIVE_QUANTUM'],lambda:None)
        try:
            quantum.arm();quantum.state.deadline=0 # Overdue scheduler request, not a guest clock change.
            machine.emu_start(self.CODE,self.END)
            self.assertEqual(machine.reg_read(UC_ARM64_REG_PC),self.END)
            self.assertEqual(quantum.state.yields,0)
        finally:quantum.close()


if __name__=='__main__':unittest.main()
