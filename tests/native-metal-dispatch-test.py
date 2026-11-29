"""Actual compiled C++ dispatcher: argument ABI, ownership and upload ordering."""
import ctypes as c,os,struct,sys,unittest
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'windows'),str(root/'wsl')]
from arm64_metal_remote_queue import SPECS
from native_metal_dispatch import NativeDispatch

class Checks(unittest.TestCase):
    def test_all_signatures_upload_snapshots_and_failure_barriers(self):
        calls=[];functions=[];buffer=c.create_string_buffer(32);native=type('Native',(),{})()
        ctypes={'ptr':c.c_void_p,'u64':c.c_uint64,'u32':c.c_uint32,'i64':c.c_int64,'f32':c.c_float,'f64':c.c_double}
        for op,(name,kinds) in SPECS.items():
            def invoke(*args,op=op):calls.append((op,args,buffer.raw));return not(op==5 and args[1]==99)
            fn=c.CFUNCTYPE(c.c_bool,*[ctypes[k] for k in kinds])(invoke)
            functions.append(fn);setattr(native,'xm2v_render_encoder_'+name,fn)
        native.xm2v_buffer_length=c.CFUNCTYPE(c.c_uint64,c.c_void_p)(lambda p:len(buffer))
        native.xm2v_buffer_contents=c.CFUNCTYPE(c.c_void_p,c.c_void_p)(lambda p:c.addressof(buffer))
        dispatch=NativeDispatch(os.environ['LUMENWING_NATIVE_DISPATCH_TEST'],native)
        kinds=[('render_encoder',101),('buffer',102),('render_pipeline',103),('texture',104),('sampler',105),('depth_stencil',106)]
        for identity,(kind,pointer) in enumerate(kinds,1):dispatch.add(identity,pointer,kind)
        def command(op,args):return struct.pack('<10Q',op,*args,*([0]*(9-len(args))))
        expected=[];rows=[]
        for op,(name,kindspec) in SPECS.items():
            args=[1];values=[101]
            for index,kind in enumerate(kindspec[1:],1):
                if kind=='ptr':value={7:6,8:5,9:5,10:2,11:2,13:2,14:3,15:4,16:4}[op];args.append(value);values.append(100+value)
                elif kind=='f64':value=-3.25+index;args.append(struct.unpack('<Q',struct.pack('<d',value))[0]);values.append(value)
                elif kind=='f32':value=-3.25+index;args.append(struct.unpack('<I',struct.pack('<f',value))[0]);values.append(value)
                elif kind=='i64':args.append((1<<64)-7);values.append(-7)
                else:args.append(index);values.append(index)
            rows.append(command(op,args));expected.append((op,tuple(values)))
        try:
            rows.insert(9,command(17,[2,4,4,0,32]))
            dispatch.run(b''.join(rows),b'ABCD',len(rows))
            self.assertEqual([(op,args) for op,args,_ in calls],expected)
            self.assertEqual(buffer.raw[4:8],b'ABCD')
            self.assertEqual(calls[8][2][4:8],bytes(4))
            self.assertEqual(calls[9][2][4:8],b'ABCD')
            before=len(calls)
            with self.assertRaises(RuntimeError):dispatch.run(command(5,[1,0])+command(17,[2,31,4,0,32]),b'EFGH',2)
            self.assertEqual(len(calls),before);self.assertEqual(buffer.raw[4:8],b'ABCD')
            with self.assertRaises(RuntimeError):dispatch.run(command(5,[1,99])+command(5,[1,1]),b'',2)
            self.assertEqual(len(calls),before+1)
            dispatch.remove(1,'render_encoder')
            with self.assertRaises(RuntimeError):dispatch.run(command(5,[1,0]),b'',1)
            self.assertEqual(len(calls),before+1)
        finally:dispatch.close()

if __name__=='__main__':unittest.main()
