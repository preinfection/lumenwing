"""BuildManifest build value: parsed once per file identity, then read from the cache; a changed file is parsed again."""
import os,plistlib,sys,tempfile,time,unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import arm64_build_manifest as manifest

class Cache(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory();root=Path(self.dir.name)
        self.plist=root/'BuildManifest.plist';self.store=root/'cache'/'build-manifest.json'
        self.env=mock.patch.dict(os.environ,{'LUMENWING_BUILD_MANIFEST_CACHE':str(self.store)});self.env.start()
    def tearDown(self):self.env.stop();self.dir.cleanup()
    def write(self,build):self.plist.write_bytes(plistlib.dumps({'ProductBuildVersion':build,'BuildIdentities':[{'x':1}]}))
    def test_second_read_does_not_parse_and_a_changed_file_is_parsed_again(self):
        self.write('26B123')
        self.assertEqual(manifest.cached_product_build_version(self.plist),'26B123')
        with mock.patch.object(manifest.plistlib,'load',side_effect=AssertionError('parsed again')):
            self.assertEqual(manifest.cached_product_build_version(self.plist),'26B123')
            self.assertEqual(manifest.cached_product_build_version(self.plist,compact=True),'26B123')
        time.sleep(0.01);self.write('26C5')
        os.utime(self.plist,ns=(time.time_ns(),time.time_ns()+1_000_000))
        self.assertEqual(manifest.cached_product_build_version(self.plist),'26C5')
    def test_corrupt_cache_and_absent_value_fall_back_to_the_parser(self):
        self.write('26B123');self.store.parent.mkdir(parents=True);self.store.write_text('{not json')
        self.assertEqual(manifest.cached_product_build_version(self.plist),'26B123')
        self.plist.write_bytes(plistlib.dumps({'Other':1}))
        self.assertIsNone(manifest.cached_product_build_version(self.plist))
    def test_a_nonstring_value_is_never_cached(self):
        self.plist.write_bytes(plistlib.dumps({'ProductBuildVersion':5}))
        self.assertEqual(manifest.cached_product_build_version(self.plist),5)
        self.assertFalse(self.store.exists() and '5' in self.store.read_text())

if __name__=='__main__':unittest.main()
