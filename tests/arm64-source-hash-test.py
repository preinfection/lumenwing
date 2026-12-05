import sys,tempfile,types,unittest,hashlib,io,os
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_live as live
class Hashes(unittest.TestCase):
 def test_hash_cache_reuses_unchanged_source_and_invalidates_actual_changes(self):
  with tempfile.TemporaryDirectory() as folder:
   path=Path(folder)/'source.py';data=b'a'*(3*65536+7);path.write_bytes(data)
   module=types.SimpleNamespace(__file__=str(path));name='arm64_hash_fixture'
   with patch.object(live.sys,'modules',{name:module}),patch.dict(live.__dict__,{'_SOURCE_HASH_CACHE':{}}):
    self.assertEqual(live.source_hashes(),{name:hashlib.sha256(data).hexdigest()[:16]})
    with patch('builtins.open',side_effect=AssertionError('unchanged source reread')):
     self.assertEqual(live.source_hashes(),{name:hashlib.sha256(data).hexdigest()[:16]})
    replacement=Path(folder)/'new.py';replacement.write_bytes(data[:-1]+b'b');replacement.replace(path)
    self.assertEqual(live.source_hashes(),{name:hashlib.sha256(data[:-1]+b'b').hexdigest()[:16]})
    path.write_bytes(b'edited')
    self.assertEqual(live.source_hashes(),{name:hashlib.sha256(b'edited').hexdigest()[:16]})
 def test_rejected_read_rewinds_even_after_partial_progress_and_hashes_every_byte(self):
  data=b'actual module bytes'*10000;requests=[]
  class Reader(io.BytesIO):
   def read(self,size=-1):
    requests.append(size)
    if size>4096:super().read(17);raise OSError(12,'host allocation pressure')
    return super().read(size)
  with tempfile.TemporaryDirectory() as folder:
   path=Path(folder)/'source.py';path.write_bytes(data);name='arm64_hash_fixture'
   with patch.object(live.sys,'modules',{name:types.SimpleNamespace(__file__=str(path))}),patch.dict(live.__dict__,{'_SOURCE_HASH_CACHE':{}}),patch('builtins.open',side_effect=lambda *a,**k:Reader(data)):
    self.assertEqual(live.source_hashes(),{name:hashlib.sha256(data).hexdigest()[:16]})
   self.assertEqual(requests[:5],[65536,32768,16384,8192,4096]);self.assertTrue(all(0<n<=65536 for n in requests))
 def test_real_source_read_failure_is_reported_and_never_cached(self):
  with tempfile.TemporaryDirectory() as folder:
   path=Path(folder)/'source.py';path.write_bytes(b'x');name='arm64_hash_fixture'
   with patch.object(live.sys,'modules',{name:types.SimpleNamespace(__file__=str(path))}),patch.dict(live.__dict__,{'_SOURCE_HASH_CACHE':{}}),patch('builtins.open',side_effect=OSError(5,'read failed')):
    with self.assertRaisesRegex(OSError,'Hashing live module arm64_hash_fixture'):live.source_hashes()
    self.assertFalse(live._SOURCE_HASH_CACHE)
if __name__=='__main__':unittest.main(verbosity=2)
