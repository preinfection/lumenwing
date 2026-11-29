"""Fixed ABI queue equivalence, ownership and overflow-before-mutation checks."""
import ctypes as c
import os,random,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_metal_remote_queue import NativeQueue,SPECS
from arm64_metal_rpc import Backing

class Backend:
    def __init__(self):self.rows=[];self.blobs=[];self.uploaded=0;self.handles={}
    def handle(self,value):return {'handle':value} if value else {'null':True}
    def write(self,row):self.rows.append(row)
    def blob(self,data):self.blobs.append(bytes(data));return {'blob':len(self.blobs)-1,'size':len(data)}

@unittest.skipUnless(os.environ.get('LUMENWING_METAL_REMOTE_COMMANDS'),'compiled native queue required')
class Checks(unittest.TestCase):
    def test_sparse_source_snapshots_repair_local_aliases_and_refuse_before_mutation(self):
        queue=NativeQueue(os.environ['LUMENWING_METAL_REMOTE_COMMANDS'])
        if queue.stage_buffer is None:queue.close();self.skipTest('Sparse source queue required')
        backing=Backing(bytes(9000));source=c.create_string_buffer(9000);backend=Backend();a,b=101,102
        backend.handles={a:a,b:b}
        bind=queue.function('xm2v_render_encoder_set_vertex_buffer')
        bind.argtypes=[c.c_void_p,c.c_void_p,c.c_uint64,c.c_uint32];bind.restype=c.c_bool
        def stage(identity=a):return queue.stage_buffer(identity,source,backing.address,len(backing.data))
        try:
            queue.buffer(a,backing);queue.buffer(b,backing)
            source[4097:4100]=b'ABC';self.assertTrue(stage());self.assertTrue(bind(7,a,0,0))
            source[4097:4100]=b'DEF';self.assertTrue(stage(b));self.assertTrue(bind(7,b,0,0))
            self.assertEqual(backing.data,source.raw);self.assertEqual(backing.shadow,source.raw)
            queue.drain(backend);self.assertEqual([data[1:4] for data in backend.blobs],[b'ABC',b'DEF'])
            # Local Python-side data may differ even when source equals the last
            # snapshot. Repair it without publishing a spurious upload.
            backend.rows.clear();backing.data[0]=19
            self.assertTrue(stage());self.assertTrue(bind(7,a,0,0));queue.drain(backend)
            self.assertEqual(backing.data,source.raw)
            self.assertEqual([r.get('call','upload') for r in backend.rows],['render_encoder_set_vertex_buffer'])
            self.assertFalse(queue.stage_buffer(a,source,backing.address,8999))
            fill=queue.function('xm2v_render_encoder_set_cull_mode');fill.argtypes=[c.c_void_p,c.c_uint64];fill.restype=c.c_bool
            for _ in range(8191):self.assertTrue(fill(7,0))
            source[0]=b'Z';old=bytes(backing.data);shadow=bytes(backing.shadow)
            self.assertTrue(stage());self.assertFalse(bind(7,a,0,0))
            self.assertEqual(bytes(backing.data),old);self.assertEqual(bytes(backing.shadow),shadow)
            queue.drain(backend)
            # Refusal consumed the borrowed source; an unstaged bind sees only
            # the original local contents, never the refused source bytes.
            self.assertTrue(bind(7,a,0,0));self.assertEqual(bytes(backing.data),old);queue.drain(backend)
            self.assertTrue(stage());self.assertTrue(bind(7,a,0,0));queue.drain(backend)
            self.assertEqual(backing.data,source.raw);self.assertEqual(backing.shadow,source.raw)
            counts=queue.snapshot_stats();self.assertEqual(counts['bindings'],4)
            self.assertLess(counts['local_copy_bytes'],counts['source_bytes'])
        finally:queue.close()

    def test_exact_abi_order_and_bounded_fallback(self):
        queue=NativeQueue(os.environ['LUMENWING_METAL_REMOTE_COMMANDS']);backend=Backend();expected=[]
        pointer=c.c_void_p;u64=c.c_uint64;u32=c.c_uint32
        types=[[],[pointer,u64,u64,u64,u64],[pointer]+[c.c_double]*6,
               [pointer,u32,u32],[pointer]+[c.c_float]*4,[pointer,u64],
               [pointer,u64],[pointer,pointer],[pointer,pointer,u32],
               [pointer,pointer,u32]]
        # Operation ids 12 and 14 are shared with the guest interrupt ABI.
        types.extend([[pointer,pointer,u64,u32],[pointer,pointer,u64,u32],
                      [pointer]+[u64]*5,[pointer,u64,u64,u64,pointer,u64,u64,c.c_int64,u64],[pointer,pointer],
                      [pointer,pointer,u32],[pointer,pointer,u32]])
        randomizer=random.Random(79)
        try:
            with self.assertRaisesRegex(RuntimeError,'already belongs'):NativeQueue(os.environ['LUMENWING_METAL_REMOTE_COMMANDS'])
            for index in range(8192):
                operation=list(SPECS)[index%len(SPECS)];name,_=SPECS[operation]
                # SPECS keys match the fixed native interrupt operation ids.
                abi=types[operation];values=[]
                for kind in abi:
                    if kind in (c.c_float,c.c_double):values.append(kind(randomizer.uniform(-4000,4000)).value)
                    elif kind is pointer:values.append(0x6000000000000000+index)
                    else:values.append(kind(randomizer.getrandbits(64)).value)
                fn=queue.function('xm2v_render_encoder_'+name);fn.argtypes=abi;fn.restype=c.c_bool
                self.assertTrue(fn(*values));expected.append((name,values))
            self.assertEqual(queue.count(),8192)
            self.assertFalse(fn(*values));self.assertEqual(queue.count(),8192)
            queue.drain(backend);self.assertEqual(queue.count(),0)
            for row,(name,values) in zip(backend.rows,expected):
                self.assertEqual(row['call'],'render_encoder_'+name)
                actual=[node.get('handle',node.get('value')) for node in row['args']]
                self.assertEqual(actual,values)
            self.assertEqual(len(backend.rows),8192)
            self.assertTrue(fn(*values));queue.drain(backend);self.assertEqual(len(backend.rows),8193)
        finally:queue.close()
        other=NativeQueue(os.environ['LUMENWING_METAL_REMOTE_COMMANDS']);other.close()

    def test_buffer_snapshots_preserve_each_binding_and_shared_alias_order(self):
        queue=NativeQueue(os.environ['LUMENWING_METAL_REMOTE_COMMANDS'])
        if queue.abi!=2:queue.close();self.skipTest('C++ buffer queue ABI required')
        backend=Backend();backing=Backing(bytes(9000));a,b=0x6000000000000001,0x6000000000000002
        backend.handles={a:a,b:b}
        bind=queue.function('xm2v_render_encoder_set_vertex_buffer')
        bind.argtypes=[c.c_void_p,c.c_void_p,c.c_uint64,c.c_uint32];bind.restype=c.c_bool
        try:
            queue.buffer(a,backing);queue.buffer(b,backing)
            backing.data[4097:4100]=b'ABC';self.assertTrue(bind(7,a,0,0))
            backing.data[4097:4100]=b'DEF';self.assertTrue(bind(7,b,0,0))
            queue.drain(backend)
            self.assertEqual([row.get('call','upload') for row in backend.rows],
                             ['upload','render_encoder_set_vertex_buffer','upload','render_encoder_set_vertex_buffer'])
            self.assertEqual([data[1:4] for data in backend.blobs],[b'ABC',b'DEF'])
            self.assertEqual(backend.uploaded,8192)
            self.assertEqual(backing.data,backing.shadow)
            # One free row is insufficient for an upload plus its binding.
            fill=queue.function('xm2v_render_encoder_set_cull_mode');fill.argtypes=[c.c_void_p,c.c_uint64];fill.restype=c.c_bool
            for _ in range(8191):self.assertTrue(fill(7,0))
            backing.data[0]=1;shadow=bytes(backing.shadow)
            self.assertFalse(bind(7,a,0,0));self.assertEqual(queue.count(),8191)
            self.assertEqual(bytes(backing.shadow),shadow)
            queue.drain(backend);self.assertTrue(bind(7,a,0,0));queue.drain(backend)
            queue.forget_buffer(a);queue.forget_buffer(b)
            # More than 16 MiB of changed pages also declines without mutation.
            large=Backing(bytes(16*1024*1024+1));queue.buffer(a,large)
            large.data[:]=b'X'*len(large.data)
            self.assertFalse(bind(7,a,0,0));self.assertEqual(queue.count(),0)
            self.assertEqual(large.shadow,bytes(len(large.data)))
        finally:queue.close()

if __name__=='__main__':unittest.main(verbosity=2)
