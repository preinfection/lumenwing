import gzip, hashlib, importlib.util, lzma, os, stat, struct, tempfile, unittest, zlib
from pathlib import Path
p=Path(__file__).resolve().parents[1]/'wsl/xip-unpack.py'
spec=importlib.util.spec_from_file_location('xip',p); mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

def entry(name,data=b'',mode=stat.S_IFREG|0o644,ino=1,nlink=1):
    name=name.encode()+b'\0'
    fields=[ino,mode,0,0,nlink,0,len(data),0,0,0,0,len(name),0]
    header=b'070701'+b''.join(f'{n:08x}'.encode() for n in fields)
    return header+name+bytes((-(110+len(name)))%4)+data+bytes((-len(data))%4)
def archive(entries,compressed=True,wronghash=False,entry_name='Content',gzip_payload=False,mangle=None):
    raw=b''.join(entries)+entry('TRAILER!!!')
    chunk=lzma.compress(raw) if compressed else raw
    content=gzip.compress(raw) if gzip_payload else b'pbzx'+struct.pack('>Q',0x1000000)+struct.pack('>QQ',0,len(chunk))+chunk
    if mangle: content=mangle(content)
    checksum='0'*40 if wronghash else hashlib.sha1(content).hexdigest()
    xml=f'<xar><toc><file><name>{entry_name}</name><data><offset>0</offset><length>{len(content)}</length><encoding style="application/octet-stream"/><archived-checksum style="sha1">{checksum}</archived-checksum></data></file></toc></xar>'.encode()
    toc=zlib.compress(xml)
    return struct.pack('>IHHQQI',0x78617221,28,1,len(toc),len(xml),1)+toc+content
class XipTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
    def extract(self,data):
        source=self.root/'test.xip'; source.write_bytes(data); return mod.unpack(source,self.root/'out')
    def test_xz_payload_and_executable_mode(self):
        result=self.extract(archive([entry('.',mode=stat.S_IFDIR|0o755),entry('Xcode.app/run',b'hello',mode=stat.S_IFREG|0o755)]))
        self.assertEqual((self.root/'out/Xcode.app/run').read_bytes(),b'hello')
        self.assertTrue(result['contentChecksumVerified']); self.assertFalse(result['appleSignatureVerified'])
        self.assertTrue((self.root/'out/Xcode.app/run').stat().st_mode&0o100)
    def test_raw_chunk(self):
        self.extract(archive([entry('file',b'raw')],False)); self.assertEqual((self.root/'out/file').read_bytes(),b'raw')
    def test_package_payload_entry_is_extracted_and_checked(self):
        source=self.root/'system.pkg';source.write_bytes(archive([entry('Library/Developer/test',b'component')],entry_name='Payload'))
        result=mod.unpack(source,self.root/'out',entry_name='Payload')
        self.assertEqual((self.root/'out/Library/Developer/test').read_bytes(),b'component')
        self.assertEqual(result['entry'],'Payload');self.assertTrue(result['contentChecksumVerified'])
    def unpack_gzip(self,entries=None,**options):
        source=self.root/'component.pkg';source.write_bytes(archive(entries or [entry('System/fw',b'component')],entry_name='Payload',gzip_payload=True,**options))
        return mod.unpack(source,self.root/'out',entry_name='Payload')
    def test_gzip_payload_is_extracted_and_checked(self):
        data=os.urandom(1024)*40000  # Larger than one bounded output chunk.
        result=self.unpack_gzip([entry('System/fw',data,mode=stat.S_IFREG|0o755)])
        self.assertEqual((self.root/'out/System/fw').read_bytes(),data)
        self.assertTrue(result['contentChecksumVerified']);self.assertFalse(result['appleSignatureVerified'])
    def test_gzip_payload_checksum_mismatch_rejected(self):
        with self.assertRaisesRegex(ValueError,'SHA-1 mismatch'): self.unpack_gzip(wronghash=True)
    def test_gzip_payload_truncation_rejected(self):
        with self.assertRaises(ValueError): self.unpack_gzip(mangle=lambda content:content[:-12])
    def test_gzip_payload_trailing_data_rejected(self):
        with self.assertRaisesRegex(ValueError,'Trailing data'): self.unpack_gzip(mangle=lambda content:content+b'extra')
    def test_gzip_payload_keeps_traversal_check(self):
        with self.assertRaises(ValueError): self.unpack_gzip([entry('../escape',b'bad')])
    def test_gzip_is_not_accepted_for_xip_content(self):
        source=self.root/'test.xip';source.write_bytes(archive([entry('file',b'hi')],gzip_payload=True))
        with self.assertRaisesRegex(ValueError,'not pbzx'): mod.unpack(source,self.root/'out')
    def test_old_ascii_cpio(self):
        name=b'old-file\0'; data=b'odd'
        values=[(0,6),(1,6),(stat.S_IFREG|0o644,6),(0,6),(0,6),(1,6),(0,6),(0,11),(len(name),6),(len(data),11)]
        old=b'070707'+b''.join(format(v,f'0{width}o').encode() for v,width in values)+name+data
        self.extract(archive([old])); self.assertEqual((self.root/'out/old-file').read_bytes(),data)
    def test_preserves_symlink(self):
        self.extract(archive([entry('A/file',b'text'),entry('Current',b'A',stat.S_IFLNK|0o777)]))
        self.assertEqual(os.readlink(self.root/'out/Current'),'A')
    def test_late_hardlink_data(self):
        self.extract(archive([entry('a',ino=7,nlink=2),entry('b',b'contents',ino=7,nlink=2)]))
        a,b=self.root/'out/a',self.root/'out/b'
        self.assertEqual(a.read_bytes(),b'contents'); self.assertEqual(a.stat().st_ino,b.stat().st_ino)
    def test_xcode_canary_does_not_overwrite_real_hardlink_data(self):
        data=b'// real SDK header'+bytes(100)
        result=self.extract(archive([entry('WatchOS/header.h',data,ino=7,nlink=2),entry('MacOSX/header.h',b'NULLcanary'+bytes(len(data)-10),ino=7,nlink=2)]))
        a,b=self.root/'out/WatchOS/header.h',self.root/'out/MacOSX/header.h'
        self.assertEqual(a.read_bytes(),data); self.assertEqual(b.read_bytes(),data)
        self.assertEqual(a.stat().st_ino,b.stat().st_ino); self.assertEqual(result['hardlinkPlaceholders'],1)
    def test_canary_before_carrier_and_recycled_inode_group(self):
        data=b'contents longer than a canary'
        self.extract(archive([entry('a',b'NULLcanary'+bytes(len(data)-10),ino=7,nlink=2),entry('b',data,ino=7,nlink=2),
                              entry('c',b'independent group',ino=7,nlink=2),entry('d',ino=7,nlink=2)]))
        self.assertEqual((self.root/'out/a').read_bytes(),data)
        self.assertEqual((self.root/'out/c').read_bytes(),b'independent group')
        self.assertNotEqual((self.root/'out/a').stat().st_ino,(self.root/'out/c').stat().st_ino)
    def test_missing_carrier_rejected(self):
        with self.assertRaisesRegex(ValueError,'no real data carrier'):
            self.extract(archive([entry('a',b'NULLcanary'+bytes(20),ino=7,nlink=2)]))
    def test_conflicting_hardlink_payloads_rejected(self):
        with self.assertRaisesRegex(ValueError,'Inconsistent hardlink payload contents'):
            self.extract(archive([entry('a',b'first',ino=7,nlink=2),entry('b',b'other',ino=7,nlink=2)]))
    def test_single_link_literal_canary_is_a_real_file(self):
        data=b'NULLcanary'+bytes(20); self.extract(archive([entry('a',data)]))
        self.assertEqual((self.root/'out/a').read_bytes(),data)
    def test_traversal_rejected(self):
        with self.assertRaises(ValueError): self.extract(archive([entry('../escape',b'bad')]))
    def test_symlink_parent_escape_rejected(self):
        with self.assertRaises(ValueError): self.extract(archive([entry('outside',b'/tmp',stat.S_IFLNK|0o777),entry('outside/bad',b'bad')]))
    def test_checksum_mismatch_rejected(self):
        with self.assertRaises(ValueError): self.extract(archive([entry('file',b'hi')],wronghash=True))
    def test_truncated_archive_rejected(self):
        with self.assertRaises(ValueError): self.extract(archive([entry('file',b'hi')])[:-10])
if __name__=='__main__': unittest.main(verbosity=2)
