import importlib.util,struct,subprocess,tempfile,unittest,os
from unittest.mock import patch
from pathlib import Path
spec=importlib.util.spec_from_file_location('cache_experiment',Path(__file__).resolve().parents[1]/'wsl/arm64-cache-experiment.py')
runtime=importlib.util.module_from_spec(spec); spec.loader.exec_module(runtime)
from dyld_cache import Cache,Pager,export_trie

class CacheTests(unittest.TestCase):
    BASE=0x180000000; NAME='/usr/lib/libProbe.dylib'
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
    def test_larger_cache_groups_preserve_cross_group_bytes_and_protection(self):
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        path=self.fixture(); data=bytearray(path.read_bytes())
        data.extend(bytes((index//4096)%251 for index in range(len(data),2*1024*1024)))
        struct.pack_into('<Q',data,232,len(data))
        struct.pack_into('<Q',data,632,len(data));path.write_bytes(data)
        with patch.dict(os.environ,LUMENWING_CACHE_MAP_CHUNK='1048576'), Cache(path) as cache:
            machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
            pager=Pager(cache,machine,max_bytes=2*1024*1024)
            address=self.BASE+1048576-16;pager.ensure(address,64)
            self.assertEqual(bytes(machine.mem_read(address,64)),cache.read(address,64))
            self.assertEqual(pager.mapped_bytes,2*1024*1024)
            self.assertEqual(len(list(machine.mem_regions())),2)
            self.assertTrue(all(protection==5 for start,end,protection in machine.mem_regions()))
    def test_larger_cache_group_respects_memory_budget(self):
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        path=self.fixture();data=bytearray(path.read_bytes());data.extend(bytes(1048576-len(data)))
        struct.pack_into('<Q',data,232,len(data));struct.pack_into('<Q',data,632,len(data));path.write_bytes(data)
        with patch.dict(os.environ,LUMENWING_CACHE_MAP_CHUNK='1048576'), Cache(path) as cache:
            machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM);pager=Pager(cache,machine,max_bytes=65536)
            with self.assertRaisesRegex(ValueError,'budget exceeded'):pager.ensure(self.BASE+9000,1)
            self.assertEqual(list(machine.mem_regions()),[])
            self.assertEqual(pager.budget.used,0)
    def test_invalid_cache_group_rejected_before_mapping(self):
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        with patch.dict(os.environ,LUMENWING_CACHE_MAP_CHUNK='70000'),Cache(self.fixture()) as cache:
            machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM)
            with self.assertRaisesRegex(ValueError,'power of two'):Pager(cache,machine)
            self.assertEqual(list(machine.mem_regions()),[])
    def fixture(self,code=None,slide=False,subcache=False):
        code=code or struct.pack('<II',0xd2800540,0xd65f03c0) # mov x0,42; ret
        data=bytearray(16384 if slide else 8192); data[:16]=b'dyld_v1  arm64e\0'
        struct.pack_into('<II',data,16,568,2 if slide else 1)
        struct.pack_into('<QQ',data,224,self.BASE,16384)
        struct.pack_into('<II',data,312,624,2 if slide else 1)
        struct.pack_into('<I',data,364,(27<<16)|(2<<8))
        struct.pack_into('<II',data,392,900,1 if subcache else 0)
        struct.pack_into('<II',data,448,800,1)
        struct.pack_into('<QQQQQQII',data,624,self.BASE,8192,0,0,0,0,5,5)
        if slide:
            struct.pack_into('<QQQQQQII',data,680,self.BASE+8192,4096,8192,12288,26,0,3,3)
            struct.pack_into('<III4xQH',data,12288,5,4096,1,self.BASE,8)
            struct.pack_into('<Q',data,8192+8,0x180|(2<<52))
            struct.pack_into('<Q',data,8192+24,0x280|(1<<63))
        struct.pack_into('<QQQII',data,800,self.BASE+4096,0,0,848,0)
        name=self.NAME.encode()+b'\0'; data[848:848+len(name)]=name
        trie=b'\0\1_probe\0\x0a\x03\0\x80\x02\0'
        struct.pack_into('<8I',data,4096,0xfeedfacf,0x100000c,0x80000002,6,3,160,0,0)
        struct.pack_into('<II16sQQQQIIII',data,4128,0x19,72,b'__TEXT',self.BASE+4096,4096,4096,4096,5,5,0,0)
        # Cached export tries belong to __LINKEDIT. Keep its page separate
        # from __TEXT, just as the split-cache reader now requires.
        struct.pack_into('<II16sQQQQIIII',data,4200,0x19,72,b'__LINKEDIT',self.BASE,4096,0,4096,1,1,0,0)
        struct.pack_into('<IIII',data,4272,0x80000033,16,1024,len(trie))
        data[1024:1024+len(trie)]=trie; data[4352:4352+len(code)]=code
        path=self.root/'dyld_shared_cache_arm64e'
        if subcache:
            uuid=bytes(range(16)); data[900:916]=uuid; struct.pack_into('<Q',data,916,8192); data[924:928]=b'.01\0'
            sub=bytearray(4096); sub[:568]=data[:568]; sub[88:104]=uuid
            struct.pack_into('<II',sub,312,624,1)
            struct.pack_into('<QQQQQQII',sub,624,self.BASE+8192,4096,0,0,0,0,5,5)
            path.with_name(path.name+'.01').write_bytes(sub)
        path.write_bytes(data); return path
    def assemble(self,body):
        source=self.root/'probe.S'; output=self.root/'probe.o'; source.write_text('.text\n.globl _probe\n_probe:\n'+body+'\n')
        subprocess.run(['clang-15','-target','arm64e-apple-macos11','-march=armv8.3-a','-c',str(source),'-o',str(output)],check=True,capture_output=True)
        data=output.read_bytes(); count=struct.unpack_from('<I',data,16)[0]; position=32
        for _ in range(count):
            command,size=struct.unpack_from('<II',data,position)
            if command==0x19:
                sections=struct.unpack_from('<I',data,position+64)[0]
                for index in range(sections):
                    section=position+72+index*80
                    if data[section:section+16].split(b'\0')[0]==b'__text':
                        length,offset=struct.unpack_from('<QI',data,section+40); return data[offset:offset+length]
            position+=size
        raise ValueError('Compiled probe has no code section')
    def test_inventory_export_and_demand_paged_execution(self):
        path=self.fixture()
        with Cache(path) as cache:
            self.assertEqual(cache.os_version,'27.2.0'); self.assertEqual(len(cache.images),1)
            self.assertEqual(cache.lookup(self.NAME,'_probe'),self.BASE+4352)
            self.assertIsNone(cache.lookup(self.NAME,'_missing'))
        with runtime.CachedExecution(path) as execution:
            self.assertEqual(execution.call(self.NAME,'_probe'),42)
            self.assertEqual(execution.pager.mapped_bytes,4096)
    def test_split_cache_uuid_and_mapping(self):
        path=self.fixture(subcache=True)
        with Cache(path) as cache:
            self.assertEqual(len(cache.files),2)
            self.assertEqual(cache.read(self.BASE+8192,16),b'dyld_v1  arm64e\0')
        sub=path.with_name(path.name+'.01'); data=bytearray(sub.read_bytes()); data[88]=255; sub.write_bytes(data)
        with self.assertRaisesRegex(ValueError,'UUID mismatch'): Cache(path)
    def test_slide_v5_chain_is_decoded_and_authentication_is_explicit(self):
        with Cache(self.fixture(slide=True)) as cache:
            mapping=cache.mapping(self.BASE+8192)
            with self.assertRaisesRegex(ValueError,'explicit unsigned'): cache.page(mapping,0)
            data=cache.page(mapping,0,True)
            self.assertEqual(struct.unpack_from('<Q',data,8)[0],self.BASE+0x180)
            self.assertEqual(struct.unpack_from('<Q',data,24)[0],self.BASE+0x280)
    def test_bad_slide_chain_and_vm_read_are_rejected(self):
        path=self.fixture(slide=True); data=bytearray(path.read_bytes()); struct.pack_into('<H',data,12312,4095); path.write_bytes(data)
        with Cache(path) as cache:
            with self.assertRaisesRegex(ValueError,'chain'): cache.page(cache.mapping(self.BASE+8192),0,True)
            with self.assertRaisesRegex(ValueError,'outside'): cache.read(0x44,4)
    def test_subfile_path_traversal_is_rejected(self):
        path=self.fixture(subcache=True); data=bytearray(path.read_bytes()); data[924:935]=b'../outside\0'; path.write_bytes(data)
        with self.assertRaisesRegex(ValueError,'Unsafe'): Cache(path)
    def test_alias_and_canonical_paths_share_one_cached_image(self):
        alias='/usr/lib/libAlias.dylib'
        edges=[self.NAME.encode(),alias.encode()]
        node_offset=2+sum(len(edge)+2 for edge in edges)
        trie=b'\0\2'+b''.join(edge+b'\0'+bytes([node_offset]) for edge in edges)+b'\1\0\0'
        path=self.fixture(); data=bytearray(path.read_bytes())
        struct.pack_into('<QQ',data,264,self.BASE+3000,len(trie)); data[3000:3000+len(trie)]=trie; path.write_bytes(data)
        with Cache(path) as cache:
            self.assertEqual(cache.canonical(alias),self.NAME)
            self.assertIs(cache.image(alias),cache.image(self.NAME))
            self.assertEqual(cache.lookup(alias,'_probe'),self.BASE+4352)
            self.assertEqual(cache.canonical('/unknown'),'/unknown')
    def test_malformed_dylib_alias_tries_are_rejected(self):
        cases=[(b'\0\1x\0\0','Cyclic'),(b'\x40\0','terminal exceeds'),
               (b'\1\x80\0','Truncated'),(b'\2\0\0\0','terminal payload'),
               (b'\1\1\0','index out of range')]
        for trie,message in cases:
            with self.subTest(trie=trie):
                path=self.fixture(); data=bytearray(path.read_bytes())
                struct.pack_into('<QQ',data,264,self.BASE+3000,len(trie)); data[3000:3000+len(trie)]=trie; path.write_bytes(data)
                with self.assertRaisesRegex(ValueError,message): Cache(path)
    def test_reused_alias_index_is_isolated_and_changes_when_trie_bytes_change(self):
        path=self.fixture(); data=bytearray(path.read_bytes())
        old=b'/usr/lib/libAlias.dylib'; new=b'/usr/lib/libOther.dylib'
        def write_alias(alias):
            trie=b'\0\1'+alias+b'\0'+bytes([len(alias)+4])+b'\1\0\0'
            struct.pack_into('<QQ',data,264,self.BASE+3000,len(trie)); data[3000:3000+len(trie)]=trie
            path.write_bytes(data)
        write_alias(old)
        with Cache(path) as cache:
            self.assertEqual(cache.canonical(old.decode()),self.NAME)
            cache.aliases.clear()
        with Cache(path) as cache:
            self.assertEqual(cache.canonical(old.decode()),self.NAME)
        write_alias(new)
        with Cache(path) as cache:
            self.assertEqual(cache.canonical(new.decode()),self.NAME)
            self.assertNotIn(old.decode(),cache.aliases)
    def test_reused_image_index_owns_names_and_detects_path_only_edits(self):
        path=self.fixture()
        with Cache(path) as cache:
            cache.images.clear()
        with Cache(path) as cache:
            self.assertEqual(cache.images,{self.NAME:self.BASE+4096})
        data=bytearray(path.read_bytes()); replacement='/usr/lib/libNextc.dylib'
        self.assertEqual(len(replacement),len(self.NAME))
        data[848:848+len(replacement)]=replacement.encode(); path.write_bytes(data)
        with Cache(path) as cache:
            self.assertEqual(cache.images,{replacement:self.BASE+4096})

    def test_sim_host_cache_inherited_from_before_live_reload_still_has_a_path(self):
        from sim_cache import SimHostCache

        path = self.fixture().resolve()
        inherited = SimHostCache.__new__(SimHostCache)
        inherited.__dict__['path'] = path
        self.assertEqual(inherited.path, path)
        with Cache(path) as cache:
            self.assertEqual(cache.path, path)

    @unittest.skipUnless(os.name=='posix' and os.uname().sysname=='Linux', 'requires Linux catalog cache')
    def test_persisted_catalog_rejects_changed_asset_identity(self):
        import dyld_cache
        path=self.fixture()
        with patch.dict(os.environ,TMPDIR=str(self.root)),patch.object(dyld_cache,'DISK_CATALOG_MIN_IMAGES',1):
            with Cache(path) as cache:
                self.assertEqual(cache.images,{self.NAME:self.BASE+4096})
            dyld_cache._CATALOG_INDEX.clear()
            with patch.object(Cache,'read_images',side_effect=AssertionError('catalog was reparsed')):
                with Cache(path) as cache:
                    self.assertEqual(cache.images,{self.NAME:self.BASE+4096})
            data=bytearray(path.read_bytes()); replacement='/usr/lib/libNewer.dylib'
            self.assertEqual(len(replacement),len(self.NAME))
            data[848:848+len(replacement)]=replacement.encode(); path.write_bytes(data)
            with Cache(path) as cache:
                self.assertEqual(cache.images,{replacement:self.BASE+4096})
    def test_cyclic_export_and_bad_terminal_rejected(self):
        with self.assertRaisesRegex(ValueError,'Cyclic'): export_trie(b'\0\1x\0\0',0)
        with self.assertRaisesRegex(ValueError,'terminal'): export_trie(b'\x20\0',0)
    def test_cache_paging_budget_and_code_write_protection(self):
        with runtime.CachedExecution(self.fixture(),max_bytes=0) as execution:
            with self.assertRaisesRegex(ValueError,'budget'): execution.call(self.NAME,'_probe')
        code=self.assemble('str x0,[x1]\nret')
        with runtime.CachedExecution(self.fixture(code)) as execution:
            with self.assertRaises(runtime.UcError): execution.call(self.NAME,'_probe',[42,self.BASE+4352])
        with runtime.CachedExecution(self.fixture()) as execution:
            with self.assertRaisesRegex(ValueError,'read-only'):
                execution.bridge.invoke('_memset',self.BASE+4352,0,1,{})
    def test_unsigned_pac_branch_link_and_return(self):
        code=self.assemble('''pacibsp
stp x29,x30,[sp,#-16]!
adr x16, target
mov x17,#1
blrab x16,x17
ldp x29,x30,[sp],#16
retab
target:
pacia x0,x1
mov x0,#42
ret''')
        path=self.fixture(code)
        with runtime.CachedExecution(path,unsigned_auth=False) as execution:
            with self.assertRaisesRegex(ValueError,'PAC authentication is not implemented'): execution.call(self.NAME,'_probe')
        with runtime.CachedExecution(path,unsigned_auth=True) as execution:
            self.assertEqual(execution.call(self.NAME,'_probe'),42)
            self.assertGreaterEqual(execution.result['unsignedPACInstructions'],4)
    def test_real_applearchive_keyset_roundtrip_and_cleanup(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists(): self.skipTest('Apple system cache not provisioned')
        with runtime.CachedExecution(path,unsigned_auth=True) as execution:
            call=lambda name,*args:execution.call('/usr/lib/libAppleArchive.dylib','_'+name,args)
            pointer=call('AAFieldKeySetCreate'); self.assertNotEqual(pointer,0)
            for name in ('TYP','PAT'): self.assertEqual(call('AAFieldKeySetInsertKey',pointer,int.from_bytes(name.encode(),'little')),0)
            self.assertEqual(call('AAFieldKeySetGetKeyCount',pointer),2)
            output=execution.bridge.alloc(bytes(32)); self.assertEqual(call('AAFieldKeySetSerialize',pointer,32,output),0)
            self.assertEqual(execution.bridge.cstring(output),b'TYP,PAT')
            clone=call('AAFieldKeySetClone',pointer); call('AAFieldKeySetRemoveKey',clone,int.from_bytes(b'TYP','little'))
            self.assertEqual(call('AAFieldKeySetGetKeyCount',clone),1); self.assertEqual(call('AAFieldKeySetGetKeyCount',pointer),2)
            call('AAFieldKeySetDestroy',clone); call('AAFieldKeySetDestroy',pointer)
            self.assertEqual(execution.bridge.allocations,{})
            self.assertLess(execution.pager.mapped_bytes,1024*1024)
    def test_real_security_cache_v2_tls_zerofill(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists(): self.skipTest('Apple system cache not provisioned')
        with runtime.CachedExecution(path,unsigned_auth=True) as execution:
            image=execution.cache.image('/System/Library/Frameworks/Security.framework/Versions/A/Security')
            self.assertTrue(execution.cache.new_format_tlvs)
            execution.bridge.register_tls(image)
            descriptors=[(address,size) for name,address,size,flags in image.sections if flags&255==0x13 and size]
            self.assertEqual(sum(size//24 for address,size in descriptors),1)
            pointer=execution.bridge.invoke('__tlv_bootstrap',descriptors[0][0],0,0,{})
            self.assertEqual(execution.bridge.read(pointer,1),b'\0')
            self.assertEqual(execution.bridge.tls_registrations[0]['sourceFormat'],'cache-v2')
    def test_real_mil_preserves_old_tls_format_inside_new_cache(self):
        path=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
        if not path.exists(): self.skipTest('Apple system cache not provisioned')
        with runtime.CachedExecution(path,unsigned_auth=True) as execution:
            image=execution.cache.image('/System/Library/PrivateFrameworks/MIL.framework/Versions/A/MIL')
            execution.bridge.register_tls(image)
            self.assertEqual(execution.bridge.tls_registrations[0]['sourceFormat'],'disk-v1')
            self.assertEqual(execution.bridge.tls_registrations[0]['bytes'],16)

if __name__=='__main__': unittest.main(verbosity=2)
