"""Typed null Mach descriptors survive native fence replies and task links."""
from pathlib import Path
import struct
import sys
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'wsl'),'/root/macrun-tools/arm64-deps']
from arm64_ipc import IPCKernel
from arm64_task_link import Link

NATIVE_FENCE_REPLY=bytes.fromhex(
    '0000008070000000000000000000000000000000759d000004000000'
    '0000000000000000010100010000000000000000000000000101000100000000'
    '000000000000000000001000000000000000000000001100'
    '00000000010000000000000000000000000000000000000000000000')


class NullDescriptors(unittest.TestCase):
    def kernel(self):
        kernel=IPCKernel.__new__(IPCKernel)
        kernel._audit=lambda:bytes(32)
        kernel._trailer=lambda *args:b''
        return kernel

    def test_all_null_dispositions_keep_their_received_type(self):
        kernel=self.kernel()
        for sent,received in ((16,16),(17,17),(18,18),(19,17),(20,17),(21,18)):
            with self.subTest(sent=sent):
                descriptor=kernel._parse_port_descriptor(0,sent)
                self.assertEqual((descriptor['name'],descriptor['disposition'],descriptor['right']),(0,received,None))

    def test_native_apply_fence_reply_keeps_its_null_receive_descriptor(self):
        # Actual iOS 27.2 QuartzCore __XApplyFenceTransaction, empty valid input:
        # two empty OOL arrays, a null RECEIVE right, and a null SEND right.
        # Native CA::Context::commit_transaction requires exactly these types.
        packet=NATIVE_FENCE_REPLY
        self.assertEqual(len(packet),112)
        kernel=self.kernel();base=0x10000
        kernel.read=lambda address,size:packet[address-base:address-base+size]
        message=kernel._parse((base,0,(112<<32)|0x80000000,0,40309<<32,0,0,0))
        # The real cross-process path must preserve the typed nulls too.
        sender=Link.__new__(Link);sender.kernel=kernel
        receiver=Link.__new__(Link);receiver.kernel=kernel
        message=receiver.unpack(0,sender.pack(message))
        # Copyout adds the destination's received type and clears the OOL
        # deallocate flags. The native reply's descriptor types remain intact.
        expected=bytearray(packet)
        struct.pack_into('<I',expected,0,0x80001100)
        expected[36]=expected[52]=0
        self.assertEqual(kernel._wire(message,0,0),expected)

    def test_actual_ios_client_accepts_null_receive_and_rejects_null_send(self):
        cache_path=Path('/root/macrun-tools/first-launch-27.2-slim/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot/System/Library/Caches/com.apple.dyld/dyld_sim_shared_cache_arm64')
        if not cache_path.is_file():self.skipTest('iOS 27.2 simulator cache is not provisioned')
        from dyld_cache import Cache
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM,UC_HOOK_CODE
        from unicorn.arm64_const import UC_ARM64_REG_X19,UC_ARM64_REG_X24
        with Cache(cache_path) as cache:code=bytes(cache.read(0x1c38b2000,8192))
        # Run only the real MIG reply-validation region, stopping before any
        # message destruction or subsequent transaction work can occur.
        for received_type,expected_stop,expected_status in ((16,0x1c38b35e4,0),(17,0x1c38b3518,-300)):
            with self.subTest(received_type=received_type):
                cpu=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
                cpu.mem_map(0x1c38b2000,8192);cpu.mem_write(0x1c38b2000,code)
                cpu.mem_map(0x100000,4096)
                packet=bytearray(NATIVE_FENCE_REPLY);packet[70]=received_type
                cpu.mem_write(0x100620,bytes(packet));cpu.reg_write(UC_ARM64_REG_X19,0x100000)
                cpu.reg_write(UC_ARM64_REG_X24,0);stopped=[]
                def stop(machine,address,size,user):stopped.append(address);machine.emu_stop()
                for address in (0x1c38b3518,0x1c38b35e4):cpu.hook_add(UC_HOOK_CODE,stop,begin=address,end=address)
                cpu.emu_start(0x1c38b2304,0,count=200)
                status=struct.unpack('<i',struct.pack('<I',cpu.reg_read(UC_ARM64_REG_X24)&0xffffffff))[0]
                self.assertEqual((stopped,status),([expected_stop],expected_status))

    def test_non_null_rights_still_use_the_validated_right_type(self):
        kernel=self.kernel()
        port=dict(kind='guest',receive=True,urefs=1,send=True,send_once=1)
        kernel._port=lambda name:port
        for sent,received in ((16,16),(17,17),(18,18),(19,17),(20,17),(21,18)):
            with self.subTest(sent=sent):
                descriptor=kernel._parse_port_descriptor(123,sent)
                self.assertEqual(descriptor['disposition'],received)
                self.assertEqual((descriptor['right'].name,descriptor['right'].kind),(123,received))


if __name__=='__main__':unittest.main(verbosity=2)
