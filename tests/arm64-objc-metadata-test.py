"""Metadata fixtures for cache layouts observed in the real system cache."""
import importlib.util,struct,unittest,sys
from pathlib import Path
from types import SimpleNamespace

spec=importlib.util.spec_from_file_location('objc_metadata',Path(__file__).resolve().parents[1]/'wsl/arm64_objc.py')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)

class Memory:
    def __init__(self): self.data=bytearray(0x10000)
    def mem_read(self,address,length):
        if address<0 or address+length>len(self.data): raise ValueError('Unmapped fixture address')
        return self.data[address:address+length]
    def mem_write(self,address,data):
        if address<0 or address+len(data)>len(self.data): raise ValueError('Unmapped fixture address')
        self.data[address:address+len(data)]=data

class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.memory=Memory()
        self.bridge=SimpleNamespace(machine=self.memory,read=self.memory.mem_read,cstring=self.cstring)
        self.runtime=module.ObjCRuntime(self.bridge)
    def cstring(self,address):
        result=bytearray()
        for index in range(4096):
            value=self.memory.mem_read(address+index,1)[0]
            if value==0: return bytes(result)
            result.append(value)
        raise ValueError('Unterminated fixture string')
    def test_fixed_up_empty_list_needs_no_stride(self):
        self.memory.mem_write(0x100,struct.pack('<II',3,0))
        self.assertEqual(self.runtime.methods(0x100),{})
        self.memory.mem_write(0x100,struct.pack('<II',3,1))
        with self.assertRaisesRegex(ValueError,'layout'): self.runtime.methods(0x100)
    def test_cache_v4_uses_selector_pool_for_names_and_types(self):
        self.bridge.cache=SimpleNamespace(selector_base=0x4000,objc_opt_version=4,mapping=lambda p:True)
        self.memory.mem_write(0x4100,b'answer\0'); self.memory.mem_write(0x4200,b'i16@0:8\0')
        self.memory.mem_write(0x100,struct.pack('<IIiii',0xc000000c,1,0x100,0x200,0x3000-0x110))
        self.assertEqual(self.runtime.methods(0x100),{'answer':0x3000})
        # A field-relative decoder would incorrectly read this unterminated area.
        self.assertEqual(self.runtime.selectors['answer'],0x4100)
    def test_relative_nullable_type_and_noncache_method(self):
        self.memory.mem_write(0x400,b'answer\0')
        self.memory.mem_write(0x100,struct.pack('<IIiii',0xc000000c,1,0x400-0x108,0,0x3000-0x110))
        self.assertEqual(self.runtime.methods(0x100),{'answer':0x3000})
    def test_relative_lists_filter_loaded_images_and_keep_precedence(self):
        self.bridge.cache=SimpleNamespace(selector_base=0x4000,objc_opt_version=4,mapping=lambda p:True,
                                         objc_images=[0x9000,0xa000],active_images={0x9000})
        self.memory.mem_write(0x4100,b'answer\0')
        for pointer,imp in ((0x200,0x3000),(0x300,0x3500)):
            self.memory.mem_write(pointer,struct.pack('<IIiii',0xc000000c,1,0x100,0,imp-pointer-16))
        self.memory.mem_write(0x100,struct.pack('<IIQQ',8,2,((0x200-0x108)<<16)|0,((0x300-0x110)<<16)|1))
        self.assertEqual(self.runtime.methods(0x101),{'answer':0x3000})
        self.bridge.cache.active_images.add(0xa000)
        self.assertEqual(self.runtime.methods(0x101),{'answer':0x3000})
    def test_optimized_load_selects_class_list_instead_of_category_override(self):
        self.bridge.cache=SimpleNamespace(selector_base=0x4000,objc_opt_version=4,mapping=lambda p:True,
                                         objc_images=[0x9000],active_images={0x9000})
        self.memory.mem_write(0x4100,b'load\0')
        for pointer,imp in ((0x200,0x3000),(0x300,0x3500)):
            self.memory.mem_write(pointer,struct.pack('<IIiii',0xc000000c,1,0x100,0,imp-pointer-16))
        self.memory.mem_write(0x100,struct.pack('<IIQQ',8,2,(0x200-0x108)<<16,(0x300-0x110)<<16))
        self.runtime.records[0x1000]=dict(name='Probe',meta=0x2000,superclass=0)
        self.runtime.records[0x2000]=dict(method_pointer=0x101,original_methods={'load':0x3000})
        self.runtime.nonlazy_classes['probe']=[0x1000]
        def alloc(data): self.memory.mem_write(0x5000,data); return 0x5000
        self.bridge.alloc=alloc
        calls=self.runtime.take_load_calls(SimpleNamespace(path='probe'))
        self.assertEqual([(c.address,c.label) for c in calls],[(0x3500,'Probe +load')])
    def test_swift_metadata_is_recorded_but_realization_is_not_faked(self):
        self.memory.mem_write(0x1000,struct.pack('<5Q',0x1100,0,0,0,0x2002))
        self.memory.mem_write(0x1100,struct.pack('<5Q',0x1100,0,0,0,0x2102))
        self.memory.mem_write(0x3000,b'Swifty\0')
        self.memory.mem_write(0x2000,struct.pack('<IIII7QQ',0x40,0,16,0,0,0x3000,0,0,0,0,0,0x5000))
        self.memory.mem_write(0x2100,struct.pack('<IIII7Q',1,0,40,0,0,0x3000,0,0,0,0,0))
        self.runtime.register_class(0x1000)
        self.assertEqual(self.runtime.names['Swifty'],0x1000)
        self.assertEqual(self.runtime.records[0x1000]['metadata_initializer'],0x5000)
        # First use schedules the guest initializer as init(cls, nil). Nothing
        # is realized or initialized until that guest code has returned.
        sequence=self.runtime.ensure_initialized(0x1000,lambda:42)
        self.assertEqual([(c.address,c.arguments,c.label) for c in sequence.calls],[(0x5000,(0x1000,0),'Swifty Swift metadata initializer')])
        self.assertNotIn(0x1000,self.runtime.realized); self.assertNotIn(0x1000,self.runtime.initialized)
        with self.assertRaisesRegex(ValueError,'returned 0x1000 without realizing it through _objc_realizeClassFromSwift'):
            self.runtime.swift.finish(0x1000,0x1000)
        self.assertNotIn(0x1000,self.runtime.realized); self.assertNotIn(0x1000,self.runtime.initialized)
        with self.assertRaisesRegex(ValueError,'Swifty returned 0x1000 without realizing'):
            self.runtime.ensure_initialized(0x1000,lambda:42)
    def test_total_method_entry_budget_and_changed_lists_are_rejected(self):
        self.memory.mem_write(0x400,b'answer\0')
        self.memory.mem_write(0x100,struct.pack('<IIiii',0xc000000c,1,0x400-0x108,0,0x3000-0x110))
        self.assertEqual(self.runtime.methods(0x100),{'answer':0x3000})
        self.memory.mem_write(0x104,struct.pack('<I',2))
        with self.assertRaisesRegex(ValueError,'changed after registration'): self.runtime.methods(0x100)
        self.runtime.method_entry_count=module.MAX_METHOD_ENTRIES-1
        self.memory.mem_write(0x500,struct.pack('<II',0xc000000c,2))
        with self.assertRaisesRegex(ValueError,'metadata exceeds budget'): self.runtime.methods(0x500)
    def test_category_with_absent_weak_target_is_recorded_and_not_loaded(self):
        self.bridge.registrations=[]
        self.memory.mem_write(0x100,struct.pack('<Q',0x200))
        self.memory.mem_write(0x200,struct.pack('<4Q',0x400,0,0,0))
        self.memory.mem_write(0x400,b'OptionalCategory\0')
        image=SimpleNamespace(path='optional',sections=[('__objc_catlist',0x100,8,0),('__objc_nlcatlist',0x100,8,0)])
        self.runtime.register_image(image)
        self.assertEqual(self.runtime.ignored_categories,[dict(image='optional',category='OptionalCategory',reason='missing weak-linked target')])
        self.assertEqual(self.runtime.nonlazy_categories['optional'],[])
        self.assertEqual(self.runtime.records,{})
    def test_duplicate_class_names_keep_both_metadata_records_and_first_lookup(self):
        self.memory.mem_write(0x3000,b'Duplicate\0')
        for cls,meta,ro,meta_ro in ((0x1000,0x1100,0x2000,0x2100),(0x1200,0x1300,0x2200,0x2300)):
            self.memory.mem_write(cls,struct.pack('<5Q',meta,0,0,0,ro))
            self.memory.mem_write(meta,struct.pack('<5Q',meta,0,0,0,meta_ro))
            self.memory.mem_write(ro,struct.pack('<IIII7Q',2,0,16,0,0,0x3000,0,0,0,0,0))
            self.memory.mem_write(meta_ro,struct.pack('<IIII7Q',3,0,40,0,0,0x3000,0,0,0,0,0))
            self.runtime.register_class(cls)
        self.assertEqual(self.runtime.names['Duplicate'],0x1000)
        self.assertIn(0x1200,self.runtime.records)
        self.assertEqual(self.runtime.duplicate_classes,[dict(name='Duplicate',first='0x1000',duplicate='0x1200')])
    def test_large_instance_metadata_does_not_allocate_instance_storage(self):
        self.memory.mem_write(0x3000,b'Large\0')
        self.memory.mem_write(0x1000,struct.pack('<5Q',0x1100,0,0,0,0x2000))
        self.memory.mem_write(0x1100,struct.pack('<5Q',0x1100,0,0,0,0x2100))
        self.memory.mem_write(0x2000,struct.pack('<IIII7Q',2,8,3920344,0,0,0x3000,0,0,0,0,0))
        self.memory.mem_write(0x2100,struct.pack('<IIII7Q',3,0,40,0,0,0x3000,0,0,0,0,0))
        self.runtime.register_class(0x1000)
        self.assertEqual(self.runtime.records[0x1000]['size'],3920344)
        with self.assertRaisesRegex(ValueError,'instance allocation exceeds budget'): self.runtime.dispatch(0x1000,'alloc')
        self.assertEqual(self.runtime.instances,{})

if __name__=='__main__': unittest.main(verbosity=2)
