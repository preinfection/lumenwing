"""Validate the suspended guest transport without opening a network port."""
import socket
import struct
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_debug_task as debug


class TaskPortTests(unittest.TestCase):
    def test_single_step_is_limited_to_current_guest_thread(self):
        machine=SimpleNamespace()
        kernel=SimpleNamespace(current=SimpleNamespace(port=17),machine=machine)
        def set_state(thread,control,extra=0):
            request=b't'+struct.pack('<III',thread,3604,0)+debug.NDR
            request+=struct.pack('<IIQ504xQ',15,130,extra,control)
            return debug.serve(kernel,request)
        self.assertTrue(set_state(18,1).startswith(b'E'))
        # Unsupported debug registers return KERN_NOT_SUPPORTED.
        invalid=b'R'+debug.NDR+struct.pack('<i',46)
        self.assertEqual(set_state(17,2),invalid)
        self.assertEqual(set_state(17,1,1),invalid)
        self.assertFalse(hasattr(machine,'debug_step'))
        self.assertEqual(set_state(17,1),b'R'+debug.NDR+bytes(4))
        self.assertIs(machine.debug_step,kernel)
        self.assertEqual(set_state(17,0),b'R'+debug.NDR+bytes(4))
        self.assertIsNone(machine.debug_step)

    def test_task_resume_requires_balanced_suspensions(self):
        kernel=SimpleNamespace(current=SimpleNamespace(port=9))
        self.assertTrue(debug.serve(kernel,b'resume').startswith(b'E'))
        self.assertEqual(debug.serve(kernel,b'attach'),b'S'+struct.pack('<I',9))
        self.assertTrue(debug.serve(kernel,b'attach').startswith(b'E'))
        for action,count in [(b'suspend',1),(b'suspend',2),(b'resume',1),(b'resume',0)]:
            self.assertEqual(debug.serve(kernel,action),b'N'+struct.pack('<I',count))
        self.assertTrue(debug.serve(kernel,b'resume').startswith(b'E'))
        self.assertEqual(kernel.debug_suspend_count,0)

    def test_image_pages_and_resume_without_breakpoints(self):
        from unittest.mock import patch
        images=[SimpleNamespace(path='/'+'a'*4000),SimpleNamespace(path='/'+'b'*4000)]
        memory={}
        def put(data):
            address=0x10000+len(memory)*0x2000
            memory[address]=data
            return address
        bridge=SimpleNamespace(alloc=put,write=memory.__setitem__,
                loader=SimpleNamespace(listed_images=lambda:images),
                cache=SimpleNamespace(base=0x4000,read=lambda a,n:bytes(n)),
                image_header=lambda image:0x4000+images.index(image)*0x1000,
                image_path=lambda image:0x1234,image_uuid=lambda address:bytes(16))
        process=SimpleNamespace(transitions=[dict(path=images[0].path)])
        target=SimpleNamespace(process_support=process,debug_bridge=bridge)
        bridge.debug_kernel=SimpleNamespace(ports={7:dict(kind='debug_task',channel=None)})
        info=debug.image_info(target)
        self.assertEqual(memory[info][25],0)
        process.debug_resumed=True
        self.assertEqual(debug.image_info(target),info)
        self.assertEqual(memory[info][25],1)
        with patch.object(debug,'exchange',side_effect=lambda ch,data:debug.serve(target,data)) as send:
            entries,resumed=debug.images_for_task(bridge,7)
        self.assertEqual(send.call_count,2)
        self.assertEqual(resumed,1)
        self.assertEqual([e[0] for e in entries],[0x4000,0x5000])
        self.assertEqual(memory[entries[1][1]][16:],images[1].path.encode()+b'\0')

    def test_truncated_image_path_rejected(self):
        from unittest.mock import patch
        bridge=SimpleNamespace(debug_kernel=SimpleNamespace(ports={7:dict(kind='debug_task',channel=None)}))
        bad=struct.pack('<IIQ16sI',1,0,0x4000,bytes(16),100)+b'x'
        with patch.object(debug,'exchange',return_value=bad), self.assertRaises(ValueError):
            debug.images_for_task(bridge,7)

    def test_only_breakpoint_and_original_instruction_allowed(self):
        from unittest.mock import Mock
        machine=Mock(macrun_shared_backend=False)
        kernel=SimpleNamespace(machine=machine,debug_code=[(0x4000,0x8000)],debug_attached=True,
                read=lambda a,n:struct.pack('<I',0xd503201f),_overlapping_regions=lambda a,b:[(0x4000,0x7fff,5)])
        def write(address,word):
            return debug.serve(kernel,b'W'+struct.pack('<QI',address,word))
        self.assertEqual(write(0x8000,0xd4200000),b'E')
        self.assertEqual(write(0x4001,0xd4200000),b'E')
        self.assertEqual(write(0x4000,0xd4200000),b'K')
        self.assertEqual(write(0x4000,0x12345678),b'E')
        self.assertEqual(debug.serve(kernel,b'M'+struct.pack('<QQ',0x4000,4)),b'M'+struct.pack('<I',0xd4200000))
        self.assertEqual(write(0x4000,0xd503201f),b'K')
        self.assertEqual(kernel.debug_breakpoints,{})
        self.assertEqual(machine.ctl_remove_cache.call_count,2)

    def test_loaded_library_breakpoint_for_step_in(self):
        from unittest.mock import Mock
        image=SimpleNamespace(slide=0x1000,segments=[(0x8000,0x1000,0,0x800,5),(0xa000,0x1000,0,0x1000,3)])
        images=[image]
        bridge=SimpleNamespace(loader=SimpleNamespace(listed_images=lambda:images))
        machine=Mock(macrun_shared_backend=False)
        kernel=SimpleNamespace(machine=machine,debug_code=[],debug_bridge=bridge,debug_attached=False,
                               read=lambda a,n:struct.pack('<I',0xd503201f))
        def write(address,word=0xd4200000):
            return debug.serve(kernel,b'W'+struct.pack('<QI',address,word))
        self.assertEqual(write(0x9000),b'E')
        kernel.debug_attached=True
        for bad in (0,0x8000,0x9001,0x9800,0xb000):
            self.assertEqual(write(bad),b'E')
        self.assertEqual(write(0x97fc),b'K')
        self.assertEqual(write(0x97fc,0xd503201f),b'K')
        self.assertEqual(machine.hook_add.call_count,1)
        self.assertEqual(machine.hook_del.call_count,1)
        machine.mem_write.assert_not_called()
        images.clear()
        self.assertEqual(write(0x97fc),b'E')

    def test_region_lookup_uses_guest_ranges(self):
        kernel=SimpleNamespace(_regions=lambda:[(0x4000,0x7fff,5),(0xc000,0xffff,3)])
        def lookup(addr):
            return debug.serve(kernel,struct.pack('<II',4815,0)+debug.NDR+struct.pack('<QII',addr,1024,12))
        self.assertEqual(struct.unpack_from('<iQQIII',lookup(0x5000),9),(0,0x4000,0x4000,0,12,5))
        self.assertEqual(struct.unpack_from('<iQQIII',lookup(0x8000),9),(0,0xc000,0x4000,0,12,3))
        self.assertEqual(lookup(0x10000),b'R'+debug.NDR+struct.pack('<i',1))

    def test_suspend_counts_and_state_conversion(self):
        target=SimpleNamespace(current=SimpleNamespace(port=7))
        self.assertEqual(debug.serve(target,b'attach'),b'S'+struct.pack('<I',7))
        self.assertEqual(debug.serve(target,b'suspend'),b'N'+struct.pack('<I',1))
        self.assertEqual(debug.serve(target,b'suspend'),b'N'+struct.pack('<I',2))
        self.assertEqual(debug.serve(target,b'resume'),b'N'+struct.pack('<I',1))
        self.assertEqual(debug.serve(target,b'resume'),b'N'+struct.pack('<I',0))
        self.assertTrue(debug.serve(target,b'resume').startswith(b'E'))
        registers=struct.pack('<68I',*range(68))
        request=debug.NDR+struct.pack('<III',1,6,68)+registers+struct.pack('<I',68)
        port=dict(kind='debug_thread',channel=None)
        self.assertEqual(debug.rpc(None,port,3628,0,request),(False,debug.NDR+struct.pack('<iI',0,68)+registers))
        self.assertEqual(debug.rpc(None,port,3628,0,request[:-1]),(False,debug.NDR+struct.pack('<i',4)))

    def test_sibling_identity_and_info(self):
        client,server=socket.socketpair(type=socket.SOCK_SEQPACKET)
        self.addCleanup(client.close)
        self.addCleanup(server.close)
        target=SimpleNamespace(guest_pid=123,unbacked=[(0x4000,0x8000)],
                machine=SimpleNamespace(mem_regions=lambda:[(0x8000,0xbfff,5)]))
        ports={}
        def publish(kind,**props):
            ports[99]=dict(kind=kind,**props)
            return 99
        helper=SimpleNamespace(ports=ports,new_port=publish,
                process_support=SimpleNamespace(debug_targets={123:client,456:client}))
        def respond():
            for _ in range(3):
                server.sendall(debug.serve(target,server.recv(8192)))
        worker=threading.Thread(target=respond,daemon=True)
        worker.start()
        self.assertEqual(debug.obtain(helper,999),0)
        self.assertEqual(debug.obtain(helper,456),0)
        self.assertEqual(debug.obtain(helper,123),99)
        complex_reply,data=debug.rpc(helper,ports[99],3405,0,debug.NDR+struct.pack('<II',18,10))
        self.assertFalse(complex_reply)
        self.assertEqual(len(data),56)
        self.assertEqual(struct.unpack_from('<iIiQQ',data,8),(0,10,1,32768,16384))
        worker.join(2)
        self.assertFalse(worker.is_alive())


if __name__=='__main__':
    unittest.main()
