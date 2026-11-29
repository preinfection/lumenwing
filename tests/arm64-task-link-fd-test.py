"""Unix stream framing keeps real descriptor rights aligned and bounded."""
import array,os,pathlib,socket,struct,sys,threading,time,types,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'wsl'))
from arm64_task_link import Link

class Transfer(unittest.TestCase):
    def links(self):
        a,b=socket.socketpair();world=types.SimpleNamespace(kernel=types.SimpleNamespace(),lost=lambda link:None)
        return Link(world,a,'a'),Link(world,b,'b')
    def test_large_partial_frame_keeps_descriptors_between_plain_frames(self):
        left,right=self.links();original=[os.memfd_create('fd-test',os.MFD_CLOEXEC) for _ in range(2)]
        rows=[];errors=[];received=[]
        try:
            for fd,data in zip(original,[b'first pages',b'second pages']):os.write(fd,data)
            def probe(label,payload):
                received.extend(right.current_fds)
                rows.append((label,len(payload),[os.pread(fd,32,0) for fd in right.current_fds]))
            right.on_probe=probe
            def send():
                try:
                    left.send('probe','before',b'a')
                    left.outgoing_fds=[os.dup(fd) for fd in original]
                    left.send('probe','shared',b'z'*(2*1024*1024))
                    left.send('probe','after',b'b')
                except BaseException as error:errors.append(error)
            worker=threading.Thread(target=send);worker.start();deadline=time.monotonic()+5
            while len(rows)<3 and time.monotonic()<deadline:right.poll();time.sleep(.001)
            worker.join(1);self.assertFalse(worker.is_alive());self.assertFalse(errors)
            self.assertEqual(rows,[('before',1,[]),('shared',2*1024*1024,[b'first pages',b'second pages']),('after',1,[])])
            for fd in received:
                with self.assertRaises(OSError):os.fstat(fd)
        finally:
            left.close_descriptors();right.close_descriptors();left.sock.close();right.sock.close()
            for fd in original:os.close(fd)
    def test_invalid_frame_closes_received_descriptor_rights(self):
        left,right=self.links();fd=os.memfd_create('fd-test',os.MFD_CLOEXEC)
        before=len(os.listdir('/proc/self/fd'))
        try:
            left.sock.sendmsg([struct.pack('<II',128*1024*1024+1,1)],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))])
            with self.assertRaisesRegex(ValueError,'frame bounds'):right.poll()
            self.assertEqual(right.incoming_fds,[]);self.assertEqual(len(os.listdir('/proc/self/fd')),before)
        finally:left.sock.close();right.sock.close();os.close(fd)

if __name__=='__main__':unittest.main(verbosity=2)
