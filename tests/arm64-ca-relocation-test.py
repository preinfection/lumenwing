import hashlib,json,struct,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unittest import mock
from arm64_ca_relocation import NativePortalEvidence,locate_context_field,locate_context_fields,portal_relocations
class Relocation(unittest.TestCase):
    def test_self_host_after_references_uses_companion_pid(self):
        from arm64_ca_relocation import relocate_reference_host
        for flags,vm in [(1,8),(2,4)]:
            for prefix in (bytes(4), b''):
                start=prefix+struct.pack('<IIQ',flags,12,0)
                for refs in (4*(bytes([1])+bytes(vm+4)), bytes([3])+bytes(vm)):
                    header=start+refs+bytes([7])+bytes(vm)+bytes([36])+bytes(4)+bytes([34])
                    if flags==1 and not prefix and refs[0]==1:
                        self.assertEqual(len(header),83)  # Xcode alert context 12, commit 7344
                    tail=bytes([2,34])+struct.pack('<I',160315)
                    original=header+struct.pack('<I',160315)+tail
                    parts=[(1,original,'stream'),(1,b'other','payload')]
                    fixed,offsets=relocate_reference_host(parts,160315,5678)
                    self.assertEqual(offsets,[len(header)])
                    self.assertEqual(fixed[0][1],header+struct.pack('<I',5678)+tail)
                    self.assertEqual(fixed[1:],parts[1:])
                    self.assertEqual(parts[0][1],original)
                    for source,target in [(0,5678),(160315,0),(42,5678)]:
                        self.assertEqual(relocate_reference_host(parts,source,target),(parts,[]))

    def test_reference_host_stops_at_object_or_unsupported_data(self):
        from arm64_ca_relocation import relocate_reference_host
        for flags,ref,pid in [(9,1,bytes([55,0,0,0])),(1,2,bytes([55,0,0,0])),(1,1,bytes([55,0]))]:
            data=struct.pack('<IIQ',flags,12,0)+bytes([ref])+bytes(12)+bytes([34])+pid
            parts=[(1,data,'stream')]
            self.assertEqual(relocate_reference_host(parts,55,5678),(parts,[]))

    def test_gradient20_preserves_portal_offsets_for_all_wire_options(self):
        from arm64_ca_decode import Stream
        for double_precision in (False,True):
            for gradient_flags in (0,2,4,6):
                for object_flags in (0,8):
                    marker=struct.pack('<I',0xdecafbad)
                    data=bytes([20])+struct.pack('<I',object_flags)+marker
                    data+=struct.pack('<QII',2,5,gradient_flags)+struct.pack('<10f',*range(10))
                    if gradient_flags&2:data+=struct.pack('<2f',0,1)
                    if gradient_flags&4:data+=bytes(32)
                    data+=marker+struct.pack('<4d' if double_precision else '<4f',0,0,1,1)
                    data+=bytes([17])+struct.pack('<I',3)
                    if object_flags&8:data+=bytes([7])+struct.pack('<I',0)+marker
                    data+=bytes([1,5])+marker+bytes([85])
                    parser=Stream(data,sanity=True,double_precision=double_precision)
                    value=parser.obj()
                    self.assertEqual(value['gradient']['count'],2)
                    self.assertEqual(value['points'],[0,0,1,1])
                    self.assertEqual(value['colorspace'],dict(named=5))
                    self.assertEqual(value['color_function'] is not None,bool(object_flags&8))
                    self.assertEqual(parser.i8(),85)
                    with self.assertRaises(ValueError):Stream(data[:-8],sanity=True,double_precision=double_precision).obj()

    def test_native_tree_proof_patches_only_the_named_portal_in_the_exact_stream(self):
        portal=bytes.fromhex('2b1d000000665ea5af2f72b36266816bb02f72b36209000000ff00000000000000')
        owner,source=struct.unpack_from('<QQ',portal,5)
        unrelated=struct.pack('<I',9)+b'\xff'
        stream=unrelated+portal
        with tempfile.TemporaryDirectory() as folder:
            d=Path(folder)
            (d/'status.json').write_text(json.dumps(dict(status='completed',context=9,portal_context_relocation=False,frames=1,native_tree_dumps=1)))
            (d/'native-tree-1.txt').write_text(f'(portal-layer {owner:#x}\n (sourceLayer {source:#x})\n (sourceContext 9))')
            (d/'frame-1-receipt.json').write_text(json.dumps(dict(sequence=1,source_context=9,kind='native-quartzcore-companion',source_commit=4,
                inputs=[dict(bytes=len(stream),sha256=hashlib.sha256(stream).hexdigest())])))
            proof=NativePortalEvidence(d,9)
            self.assertEqual(proof.offsets(4,[(1,stream,'stream')],9,None),([len(unrelated)+21],[]))
            with self.assertRaisesRegex(ValueError,'bytes differ'):
                proof.offsets(4,[(1,stream[:-1]+b'\xff','stream')],9,None)

    def test_type_7_consumes_only_the_base_object_flags(self):
        from arm64_ca_decode import Stream
        parser=Stream(b'\x07'+struct.pack('<II',8,0xdecafbad)+b'\x55',sanity=True)
        self.assertEqual(parser.obj(),dict(type='Object7',flags=8,at=0))
        self.assertEqual(parser.i8(),0x55)

    def test_offsets_include_original_stream_header_and_only_the_u32_context(self):
        data=b'TEST HEADER'+struct.pack('<QI',0x123456789abc,17)+b'\xff'+b'TEST REST'
        where=locate_context_field(data,0x123456789abc,17)
        self.assertEqual(where,len(b'TEST HEADER')+8)
        copy=bytearray(data);struct.pack_into('<I',copy,where,19)
        self.assertEqual(copy[:where],data[:where]);self.assertEqual(copy[where+4:],data[where+4:])
    def test_missing_or_ambiguous_pattern_never_guesses(self):
        pattern=struct.pack('<QI',123,1)+b'\xff'
        with self.assertRaisesRegex(ValueError,'0 matches'):locate_context_field(b'TEST',123,1)
        with self.assertRaisesRegex(ValueError,'2 matches'):locate_context_field(pattern+pattern,123,1)
    def test_the_stream_header_context_is_not_taken_for_a_portal(self):
        # Live Xcode 2026-12-06, commit 7037: an inline stream with a sync descriptor, an unread command 4, and byte 255 right after
        # the header's own context id (offset 4). That stopped the live renderer while the user was clicking.
        import arm64_ca_decode
        stream=struct.pack('<II',1,1)+b'\xff\x54\x02\x4f'+bytes(32)
        with mock.patch.object(arm64_ca_decode,'decode',side_effect=ValueError('command 4 at 3638 is not read yet; decoded so far 11')):
            self.assertEqual(portal_relocations([(2,stream,None),(4,b'\x00',None)],1),([],[]))
            # With no descriptors the header context sits at 8, and the same bytes at 4 are no header: they still stop.
            with self.assertRaisesRegex(ValueError,'command 4'):portal_relocations([(2,stream,None)],1)
    def test_a_commit_the_decoder_cannot_read_and_with_no_field_for_this_context_has_nothing_to_relocate(self):
        # r66: the first commit with the real catalogs holds object type 7, which this decoder does not read.
        import arm64_ca_decode
        with mock.patch.object(arm64_ca_decode,'decode',side_effect=ValueError('object type 7 (?) at 4934 is not read yet')):
            self.assertEqual(portal_relocations([(2,b'NOTHING HERE',None)],1),([],[]))
    def test_a_commit_the_decoder_cannot_read_but_that_may_hold_a_portal_still_stops(self):
        import arm64_ca_decode
        stream=b'HEADER: LAYER ID'+struct.pack('<I',1)+b'\xff'  # past the header's own context field (8 here)
        with mock.patch.object(arm64_ca_decode,'decode',side_effect=ValueError('object type 7 (?) at 4934 is not read yet')):
            with self.assertRaisesRegex(ValueError,'object type 7'):portal_relocations([(2,stream,None)],1)
    def test_a_commit_the_decoder_cannot_read_gives_every_real_portal_by_its_exact_layout(self):
        # r73's real bytes, one real portal of six, real Xcode's workspace window, commit 273, after an object type 7.
        import arm64_ca_decode
        portal=bytes.fromhex('2b1d000000665ea5af2f72b36266816bb02f72b36209000000ff00000000000000')
        field=21
        with mock.patch.object(arm64_ca_decode,'decode',side_effect=ValueError('object type 7 (?) at 5012 is not read yet')):
            self.assertEqual(portal_relocations([(2,b'xx'+portal+portal,None)],9),([2+field,2+len(portal)+field],[]))
            # An array of nine whose first element is a reference has the same five bytes, and must not be taken for one.
            array=b'\x01'+struct.pack('<II',1,9)+b'\xff'
            with self.assertRaisesRegex(ValueError,'object type 7'):portal_relocations([(2,portal+array,None)],9)
            damaged=bytes((0,))+portal[1:]
            with self.assertRaisesRegex(ValueError,'object type 7'):portal_relocations([(2,damaged,None)],9)
    def test_scalar_after_zero_pair_is_not_a_portal_in_a_partial_stream(self):
        import arm64_ca_decode
        portal=bytes.fromhex('2b1d000000665ea5af2f72b36266816bb02f72b36219000000ff00000000000000')
        scalar=bytes.fromhex('00f1000000')+bytes(16)+bytes.fromhex('19000000ff0000004e')
        with mock.patch.object(arm64_ca_decode,'decode',side_effect=ValueError('object type 52')):
            raw = portal+scalar+portal
            self.assertEqual(portal_relocations([(2,raw,None)],25),([21,len(portal)+len(scalar)+21],[]))
            for ambiguous in (bytes([43])+scalar[1:],scalar[:20]+bytes([1])+scalar[21:]):
                with self.assertRaisesRegex(ValueError,'object type 52'):
                    portal_relocations([(2,portal+ambiguous,None)],25)
    def test_two_decoded_portals_onto_one_source_are_two_real_fields(self):
        # r58, real Xcode: commit 38, after a real click, holds two portals onto one source layer. It stopped the live renderer while the user was clicking.
        pattern=struct.pack('<QI',123,1)+b'\xff'
        self.assertEqual(locate_context_fields(b'A'+pattern+b'BB'+pattern,123,1,2),[9,9+len(pattern)+2])
    def test_a_match_the_decoder_did_not_find_still_stops_by_name(self):
        pattern=struct.pack('<QI',123,1)+b'\xff'
        with self.assertRaisesRegex(ValueError,'3 matches for 2 decoded portals'):locate_context_fields(pattern*3,123,1,2)
        with self.assertRaisesRegex(ValueError,'1 matches for 2 decoded portals'):locate_context_fields(pattern,123,1,2)
    def test_a_glass_menus_guest_pid_host_restriction_is_cleared(self):
        # The first 37 bytes of live Xcode's menu content commit (xcode-night11-1207 1428): header (wide), command 7 (root layer),
        # 36 (event mask), 34 = 7291 (Xcode's pid: only it may host this context), then 2 (set_object).
        from arm64_ca_relocation import clear_host_restrictions,host_restrictions
        stream=bytes.fromhex('010000000a00000063da37b76702d140'+'0751ebde9d101e1ddf'+'24deff5cee'+'227b1c0000'+'0251e1de9d101e1ddf7504000000')
        self.assertEqual(host_restrictions(stream),[31])
        parts,offsets=clear_host_restrictions([(2,stream,'1428-block0.bin'),(1,b'pixels','ool')])
        self.assertEqual(offsets,[31])
        self.assertEqual(parts[0][1],stream[:31]+bytes(4)+stream[35:])
        self.assertEqual(parts[1],(1,b'pixels','ool'))
        self.assertEqual(clear_host_restrictions(parts)[1],[])  # zero is no restriction: nothing to change
        # A stream without the command, or whose leading commands this does not read, is left alone.
        self.assertEqual(host_restrictions(stream[:16]+b'\x02'+stream[17:]),[])
if __name__=='__main__':unittest.main()
