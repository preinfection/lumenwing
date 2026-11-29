"""Actual guest SVC dispatch: argument ABI, preserved state and fallback."""
import ctypes as c
import random
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
from unicorn import arm64_const as r
from arm64_metal_interrupt import NativeSetters,Resources
import arm64_pac


class NativeMetalInterrupt(unittest.TestCase):
    def test_sparse_remote_guest_binding_preserves_state_and_refuses_atomically(self):
        import os
        from arm64_metal_remote_queue import NativeQueue
        from arm64_metal_rpc import Backing
        if not os.environ.get('LUMENWING_METAL_REMOTE_COMMANDS'):self.skipTest('Native remote queue required')
        queue=NativeQueue(os.environ['LUMENWING_METAL_REMOTE_COMMANDS']);helper=None
        try:
            if queue.stage_buffer is None:self.skipTest('Sparse source queue required')
            machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);machine.mem_map(0x1000,4096)
            machine.mem_write(0x1000,struct.pack('<I',0xd4001001));fallback=[]
            self.assertTrue(arm64_pac.install_native_interrupt(machine,lambda *args:fallback.append(args[1])))
            helper=NativeSetters(machine,os.environ['LUMENWING_METAL_NATIVE_SETTERS'],SimpleNamespace(),
                ['_xm2v_render_encoder_set_vertex_buffer'],remote_queue=queue)
            if helper.abi<5:self.skipTest('Sparse native interrupt ABI required')
            if not helper.state.stage_buffer:self.skipTest('Sparse source staging is not enabled')
            backing=Backing(bytes(9000));source=c.create_string_buffer(9000);source[4097:4100]=b'ABC'
            queue.buffer(101,backing);helper.set(4096,7,1);helper.set(4097,101,4)
            helper.mirror(4097,c.addressof(source),backing.address,9000);helper.attach()
            regs=[getattr(r,'UC_ARM64_REG_X'+str(i)) for i in range(29)]+[r.UC_ARM64_REG_FP,r.UC_ARM64_REG_LR,r.UC_ARM64_REG_SP]
            regs += [getattr(r,'UC_ARM64_REG_Q'+str(i)) for i in range(32)]+[r.UC_ARM64_REG_FPCR,r.UC_ARM64_REG_FPSR]
            for index,reg in enumerate(regs):machine.reg_write(reg,(index+1)*0x123456)
            for reg,value in ((r.UC_ARM64_REG_X0,4096),(r.UC_ARM64_REG_X1,4097),(r.UC_ARM64_REG_X2,17),
                (r.UC_ARM64_REG_X3,2),(r.UC_ARM64_REG_X15,0),(r.UC_ARM64_REG_X16,32752),(r.UC_ARM64_REG_NZCV,0xf0000000)):
                machine.reg_write(reg,value)
            before={reg:machine.reg_read(reg) for reg in regs};machine.emu_start(0x1000,0x1004)
            self.assertEqual(machine.reg_read(r.UC_ARM64_REG_X0),1)
            for reg,value in before.items():
                if reg!=r.UC_ARM64_REG_X0:self.assertEqual(machine.reg_read(reg),value)
            self.assertEqual(machine.reg_read(r.UC_ARM64_REG_NZCV),0xd0000000)
            self.assertEqual(backing.data,source.raw);self.assertEqual(backing.shadow,source.raw)
            self.assertEqual(queue.snapshot_stats()['bindings'],1);self.assertFalse(fallback)
            queue.clear();fill=queue.function('xm2v_render_encoder_set_cull_mode')
            fill.argtypes=[c.c_void_p,c.c_uint64];fill.restype=c.c_bool
            for _ in range(8191):self.assertTrue(fill(7,0))
            old=bytes(backing.data);source[0]=b'Z';machine.reg_write(r.UC_ARM64_REG_X0,4096)
            machine.emu_start(0x1000,0x1004)
            self.assertEqual(fallback,[2]);self.assertEqual(bytes(backing.data),old)
            self.assertEqual(bytes(backing.shadow),old);self.assertEqual(helper.state.calls,1)
        finally:
            if helper is not None:helper.close()
            queue.close()

    def test_operation_selection_rejects_unknown_and_can_disable_all(self):
        import os
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        symbols=['_xm2v_render_encoder_set_scissor']
        with patch.dict(os.environ,LUMENWING_METAL_NATIVE_OPERATIONS=''):
            helper=NativeSetters(machine,os.environ['LUMENWING_METAL_NATIVE_SETTERS'],SimpleNamespace(),symbols)
            self.assertEqual(helper.operations[0].operation,0)
        with patch.dict(os.environ,LUMENWING_METAL_NATIVE_OPERATIONS='unrecognized'):
            with self.assertRaisesRegex(ValueError,'Unknown native Metal operations'):
                NativeSetters(machine,os.environ['LUMENWING_METAL_NATIVE_SETTERS'],SimpleNamespace(),symbols)

    def test_actual_guest_setter_calls_preserve_abi_and_fallback(self):
        import os
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
        machine.mem_map(0x1000,0x1000)
        machine.mem_map(0x3000,0x1000)
        machine.mem_write(0x1000,struct.pack('<I',0xd4001001))
        fallback=[]
        self.assertTrue(arm64_pac.install_native_interrupt(machine,lambda *args:fallback.append(args[1])))
        self.assertEqual(machine.native_pac_interrupt[1].macrun_interrupt_abi(),3)
        names=('scissor','viewport','stencil_reference_values','blend_color','cull_mode',
               'front_facing_winding','depth_stencil','vertex_sampler','fragment_sampler',
               'vertex_buffer','fragment_buffer','draw_primitives','draw_indexed_primitives','pipeline')
        parameters=((c.c_uint64,)*4,(c.c_double,)*6,(c.c_uint32,)*2,(c.c_float,)*4,
                    (c.c_uint64,),(c.c_uint64,),(c.c_void_p,),
                    (c.c_void_p,c.c_uint32),(c.c_void_p,c.c_uint32),
                    (c.c_void_p,c.c_uint64,c.c_uint32),(c.c_void_p,c.c_uint64,c.c_uint32),
                    (c.c_uint64,)*5,(c.c_uint64,)*3+(c.c_void_p,)+(c.c_uint64,)*2+(c.c_int64,c.c_uint64),
                    (c.c_void_p,))
        calls=[];functions={};symbols={}
        for index,(name,types) in enumerate(zip(names,parameters)):
            kind=c.CFUNCTYPE(c.c_bool,c.c_void_p,*types)
            def capture(*args,_index=index):calls.append((_index,args));return True
            prefix='xm2v_render_encoder_'+('' if index in (11,12) else 'set_')
            functions[prefix+name]=kind(capture)
            symbols[str(index)]='_'+prefix+name
        native=NativeSetters(machine,os.environ['LUMENWING_METAL_NATIVE_SETTERS'],SimpleNamespace(**functions),symbols)
        native.set(4096,0x7770,1);native.set(4097,0x8880,2);native.set(4098,0x9990,3)
        source=c.create_string_buffer(bytes(range(128)))
        destination=c.create_string_buffer(128)
        native.set(4099,0xaaaa,4)
        native.set(4100,0xbbbb,5)
        native.mirror(4099,c.addressof(source),c.addressof(destination),128)
        native.attach()
        randoms=random.Random(3171)
        try:
            for repeat in range(100):
                for index in range(14):
                    values=[4096]+[randoms.getrandbits(32) for _ in range(4)]
                    if index==6:values[1]=4097
                    if index in (7,8):values[1]=4098
                    if index in (9,10):values[1]=4099;source[repeat]=bytes([repeat])
                    if index==12:values[4]=4099
                    if index==13:values[1]=4100
                    for i,value in enumerate(values):machine.reg_write(getattr(r,f'UC_ARM64_REG_X{i}'),value)
                    machine.reg_write(r.UC_ARM64_REG_X5,0x1122)
                    machine.reg_write(r.UC_ARM64_REG_X6,0x3344)
                    machine.reg_write(r.UC_ARM64_REG_X7,(1<<64)-17)
                    machine.reg_write(r.UC_ARM64_REG_SP,0x3000)
                    machine.mem_write(0x3000,struct.pack('<Q',0x5566))
                    floats=[randoms.uniform(-100,100) for _ in range(6)]
                    expected_floats=[]
                    for i,value in enumerate(floats):
                        fmt='f' if index==3 else 'd'
                        raw=struct.pack('<'+fmt,value)
                        expected_floats.append(struct.unpack('<'+fmt,raw)[0])
                        machine.reg_write(getattr(r,f'UC_ARM64_REG_Q{i}'),int.from_bytes(raw,'little')|(0x1122334455667788<<64))
                    machine.reg_write(r.UC_ARM64_REG_X15,index)
                    machine.reg_write(r.UC_ARM64_REG_X16,32752)
                    machine.reg_write(r.UC_ARM64_REG_NZCV,0xf0000000)
                    machine.emu_start(0x1000,0x1004)
                    self.assertEqual(machine.reg_read(r.UC_ARM64_REG_X0),1)
                    self.assertEqual(machine.reg_read(r.UC_ARM64_REG_NZCV),0xd0000000)
                    self.assertEqual(machine.reg_read(r.UC_ARM64_REG_X4),values[4])
                    kind,args=calls[-1]
                    self.assertEqual(kind,index)
                    self.assertEqual(args[0],0x7770)
                    expected={0:tuple(values[1:]),1:tuple(expected_floats),2:tuple(values[1:3]),
                              3:tuple(expected_floats[:4]),4:(values[1],),5:(values[1],),
                              6:(0x8880,),7:(0x9990,values[2]),8:(0x9990,values[2]),
                              9:(0xaaaa,values[2],values[3]),10:(0xaaaa,values[2],values[3]),
                              11:tuple(values[1:])+(0x1122,),
                              12:tuple(values[1:4])+(0xaaaa,0x1122,0x3344,-17,0x5566),
                              13:(0xbbbb,)}[index]
                    self.assertEqual(args[1:],expected)
                    if index in (9,10):self.assertEqual(destination.raw,source.raw[:128])
            self.assertFalse(fallback)
            self.assertEqual(native.state.calls,1400)
            native.remove(4096)
            machine.reg_write(r.UC_ARM64_REG_X0,4096)
            machine.emu_start(0x1000,0x1004)
            self.assertEqual(fallback,[2])
            self.assertEqual(native.state.error,0)
        finally:native.close()

if __name__=='__main__':unittest.main(verbosity=2)
