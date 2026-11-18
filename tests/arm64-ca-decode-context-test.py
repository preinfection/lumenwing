"""Native-read context command field boundaries; no rendering fixtures."""
import struct,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_ca_decode import Stream
class ContextCommands(unittest.TestCase):
    def test_named_colourspace_and_numeric_output_commands_preserve_boundaries(self):
        stream=bytes([10,1,36,39])+struct.pack('<Q',0x123456789abcdef0)+bytes([27])+struct.pack('<d',.75)+b'\0'
        result=Stream(stream).commands()
        self.assertEqual([item['op'] for item in result],[10,39,27,0])
        self.assertEqual(result[0]['colorspace'],dict(kind=1,name=36));self.assertEqual(result[1]['value'],0x123456789abcdef0);self.assertEqual(result[2]['value'],.75)
    def test_unknown_colourspace_cf_serialization_stops_without_skipping_bytes(self):
        with self.assertRaisesRegex(ValueError,'needs native CF-object'):Stream(bytes([10,2])).commands()
        with self.assertRaisesRegex(ValueError,'named colorspace'):Stream(bytes([10,1,39])).commands()
if __name__=='__main__':unittest.main()
