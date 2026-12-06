"""wsl/native_trie (Rust) must answer exactly as dyld_cache.ExportTrie.walk_python: every record, every absence, every error.
Build first: cd wsl/native_trie && cargo build --release. Real tries come from the run's dyld shared cache when it is present."""
import os,sys,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
import dyld_cache

LIB=Path(__file__).resolve().parents[1]/'wsl'/'native_trie'/'target'/'release'/'liblumenwing_trie.so'
CACHE=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
IMAGES=('/usr/lib/libSystem.B.dylib','/usr/lib/system/libsystem_c.dylib','/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation',
        '/usr/lib/swift/libswiftCore.dylib','/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit')

def uleb(value):
    out=bytearray()
    while True:
        byte=value&127;value>>=7
        out.append(byte|(128 if value else 0))
        if not value:return bytes(out)

def node(terminal=b'',edges=()):
    """One trie node: ULEB terminal size, terminal, child count, (edge NUL, ULEB child offset)*."""
    body=uleb(len(terminal))+terminal+bytes([len(edges)])
    for edge,child in edges:body+=edge+b'\0'+uleb(child)
    return body

def outcome(call):
    try:return ('ok',call())
    except ValueError as error:return ('error',str(error) if not isinstance(error,UnicodeDecodeError) else 'utf8')

@unittest.skipUnless(LIB.exists(),'build wsl/native_trie first (cargo build --release)')
class NativeTrie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['LUMENWING_NATIVE_TRIE']='1';os.environ['LUMENWING_NATIVE_TRIE_LIB']=str(LIB)
        dyld_cache._NativeTrie.checked=False;dyld_cache._NativeTrie.library=None
        assert dyld_cache._NativeTrie.load() is not None,'native trie library did not load'
    def same(self,data,names,base=0x180000000):
        trie=dyld_cache.ExportTrie(data,base)
        for name in names:
            native,python=outcome(lambda:trie.walk(name)),outcome(lambda:trie.walk_python(name))
            if python[0]=='error' and native[0]=='error' and python[1]=='utf8':continue # same failure, Python's UnicodeDecodeError text
            self.assertEqual(native,python,f'{name!r}')
    def test_hand_built_tries_and_every_error(self):
        # root -> "_a" (regular, address), "_b" (re-export with alias), "_c" (resolver), "_d" (absolute, kind 2)
        leaf=lambda terminal:node(terminal)
        a=leaf(uleb(0)+uleb(0x1234));b=leaf(uleb(8)+uleb(2)+b'_alias\0');c=leaf(uleb(16)+uleb(0x40)+uleb(0x80));d=leaf(uleb(2)+uleb(0x99))
        same_name=leaf(uleb(8)+uleb(1)+b'\0')
        edges=[(b'_a',0),(b'_b',0),(b'_c',0),(b'_d',0),(b'_e',0)];root=node(b'',edges)
        while True: # place children after the root, offsets fixed up until stable
            offsets=[];position=len(root)
            for child in (a,b,c,d,same_name):offsets.append(position);position+=len(child)
            new=node(b'',[(e,o) for (e,_),o in zip(edges,offsets)])
            if len(new)==len(root):root=new;break
            root=new
        data=root+a+b+c+d+same_name+b'\0' # trailing byte: Python requires end < len(data)
        self.same(data,['_a','_b','_c','_d','_e','_','','_aa','_z','_aé'])
        bad=[node(uleb(3)+uleb(1)),                       # kind 3: Unknown export kind
             node(uleb(0)+uleb(1)+b'x'),                  # Unexpected export terminal payload
             node(b'',[(b'',3)])+b'\0\0',                 # Empty export edge
             node(b'',[(b'_',7),(b'_',7)])+b'\0'*8,       # Ambiguous
             node(b'',[(b'_x',99)]),                      # child out of range: Cyclic/out-of-range
             node(b'',[(b'_x',0)])+b'\0',                 # cycle back to the root
             bytes([0x05,0x00]),                          # Terminal exceeds bounds
             bytes([0x80]*11),                            # Oversized integer
             bytes([0x00,0x01,ord('_')]),                 # Unterminated edge string
             bytes([0x00,0x01,0xff,0x00,0x00]),           # invalid UTF-8 edge
             b'']                                         # empty table
        for data in bad:self.same(data,['','_','_x','_a'])
    @unittest.skipUnless(CACHE.exists(),'no dyld shared cache here')
    def test_every_name_in_real_apple_tries(self):
        cache=dyld_cache.Cache(CACHE);checked=0;python_s=native_s=0.0
        try:
            for path in IMAGES:
                image=cache.image(path)
                if image is None or image.export_trie is None:continue
                own,reexports=dyld_cache.export_trie(image.export_trie.data,image.address)[:2]
                names=list(own)+list(reexports)
                names+=[n+'X' for n in names[:300]]+[n[:-1] for n in names[:300] if n]+['_definitely_not_exported_lw']
                trie=dyld_cache.ExportTrie(image.export_trie.data,image.address)
                started=time.perf_counter();python=[outcome(lambda n=n:trie.walk_python(n)) for n in names];python_s+=time.perf_counter()-started
                started=time.perf_counter();native=[outcome(lambda n=n:trie.walk(n)) for n in names];native_s+=time.perf_counter()-started
                for name,p,n in zip(names,python,native):self.assertEqual(n,p,f'{path} {name!r}')
                checked+=len(names)
        finally:cache.close() if hasattr(cache,'close') else None
        self.assertGreater(checked,10000)
        print(f'\n{checked} lookups identical; Python {python_s:.2f} s, Rust {native_s:.2f} s ({python_s/max(native_s,1e-9):.0f}x)',file=sys.stderr)

if __name__=='__main__':unittest.main()
