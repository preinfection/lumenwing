import struct,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from unittest import mock
from arm64_ca_relocation import locate_context_field,locate_context_fields,portal_relocations
class Relocation(unittest.TestCase):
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
    def test_a_commit_the_decoder_cannot_read_and_with_no_field_for_this_context_has_nothing_to_relocate(self):
        # r66: the first commit with the real catalogs holds object type 7, which this decoder does not read.
        import arm64_ca_decode
        with mock.patch.object(arm64_ca_decode,'decode',side_effect=ValueError('object type 7 (?) at 4934 is not read yet')):
            self.assertEqual(portal_relocations([(2,b'NOTHING HERE',None)],1),([],[]))
    def test_a_commit_the_decoder_cannot_read_but_that_may_hold_a_portal_still_stops(self):
        import arm64_ca_decode
        stream=b'LAYER ID'+struct.pack('<I',1)+b'\xff'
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
    def test_two_decoded_portals_onto_one_source_are_two_real_fields(self):
        # r58, real Xcode: commit 38, after a real click, holds two portals onto one source layer. It stopped the live renderer while the user was clicking.
        pattern=struct.pack('<QI',123,1)+b'\xff'
        self.assertEqual(locate_context_fields(b'A'+pattern+b'BB'+pattern,123,1,2),[9,9+len(pattern)+2])
    def test_a_match_the_decoder_did_not_find_still_stops_by_name(self):
        pattern=struct.pack('<QI',123,1)+b'\xff'
        with self.assertRaisesRegex(ValueError,'3 matches for 2 decoded portals'):locate_context_fields(pattern*3,123,1,2)
        with self.assertRaisesRegex(ValueError,'1 matches for 2 decoded portals'):locate_context_fields(pattern,123,1,2)
if __name__=='__main__':unittest.main()
