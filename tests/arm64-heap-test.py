"""Guest heap behaviour exercised by compiled ARM64 code through CacheBridge.

The C fixture below is compiled freestanding and relocation-free, placed in a
minimal synthetic dyld shared cache, and executed by the real CachedExecution
-> Runner -> CacheBridge path. Every allocator call is a guest branch to the
bridge's own malloc-family thunk. Assertions are about observable behaviour
(contents, alignment, errno, return values, live-allocation ownership and the
permanent bridge data), not about the free-list layout.
"""
import importlib.util,random,struct,subprocess,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('cache_experiment',ROOT/'wsl/arm64-cache-experiment.py')
runtime=importlib.util.module_from_spec(spec); spec.loader.exec_module(runtime)
from arm64_heap import GuestHeap,HeapError

SOURCE=r'''
typedef unsigned long size_t;
typedef unsigned long u64;
typedef unsigned char u8;

struct api {
    void *(*malloc)(size_t);
    void *(*calloc)(size_t, size_t);
    void *(*realloc)(void *, size_t);
    void *(*reallocf)(void *, size_t);
    void (*free)(void *);
    size_t (*malloc_size)(const void *);
    size_t (*malloc_good_size)(size_t);
    void *(*type_malloc)(size_t, u64);
    void *(*type_calloc)(size_t, size_t, u64);
    void *(*type_realloc)(void *, size_t, u64);
    int (*posix_memalign)(void **, size_t, size_t);
    void *(*aligned_alloc)(size_t, size_t);
    void *(*valloc)(size_t);
    void *(*type_aligned_alloc)(size_t, size_t, u64);
    int *(*error)(void);
};

#define CHECK(condition) do { if (!(condition)) return __LINE__; } while (0)
#define ALIGNED(p, n) ((((u64)(p)) & ((n) - 1)) == 0)
#define HUGE ((size_t)1 << 40)
#define TYPE_ID 0x5157ea1d00c0ffeeUL

/* Byte i of a pattern is a pure function of (seed, i). The first 256 bytes are
 * written in full; beyond that every 512th byte and the last byte. Checks of
 * any prefix up to 256 bytes, or of the full original length, read only written
 * bytes. */
static u8 pattern(u64 seed, size_t i) { return (u8)(seed * 29 + i * 131 + (i >> 8)); }
static void fill(void *p, size_t n, u64 seed) {
    volatile u8 *b = (volatile u8 *)p;
    for (size_t i = 0; i < n; i += i < 256 ? 1 : 512) b[i] = pattern(seed, i);
    if (n) b[n - 1] = pattern(seed, n - 1);
}
static int same(const void *p, size_t n, u64 seed) {
    const volatile u8 *b = (const volatile u8 *)p;
    for (size_t i = 0; i < n; i += i < 256 ? 1 : 512) if (b[i] != pattern(seed, i)) return 0;
    return n == 0 || b[n - 1] == pattern(seed, n - 1);
}
static int zero(const void *p, size_t n) {
    const volatile u64 *w = (const volatile u64 *)p;
    const volatile u8 *b = (const volatile u8 *)p;
    size_t i = 0;
    for (; i + 8 <= n; i += 8) if (w[i / 8]) return 0;
    for (; i < n; i++) if (b[i]) return 0;
    return 1;
}
static void dirty(void *p, size_t n) {
    volatile u64 *w = (volatile u64 *)p;
    for (size_t i = 0; i < n / 8; i++) w[i] = 0xa5a5a5a5a5a5a5a5UL ^ i;
}
static size_t alignment_at(int i) {
    return i == 0 ? 8 : i == 1 ? 16 : i == 2 ? 32 : i == 3 ? 64 : i == 4 ? 256 : i == 5 ? 4096 : 16384;
}
static size_t calloc_size_at(int i) {
    return i == 0 ? 1 : i == 1 ? 17 : i == 2 ? 4096 : i == 3 ? 32768 : i == 4 ? 65536 : 300000;
}

/* 1: allocate/free cycles whose cumulative size is many times the arena,
 * interleaved with long-lived small blocks that must never be overwritten. */
static int reuse(const struct api *api, u64 *cumulative) {
    void *keep[8];
    for (int k = 0; k < 8; k++) keep[k] = 0;
    u64 total = 0;
    for (int i = 0; i < 96; i++) {
        size_t size = 196608 + (size_t)(i % 5) * 16384 + (size_t)i * 16 + (size_t)(i % 3);
        u8 *p = api->malloc(size);
        CHECK(p && ALIGNED(p, 16) && api->malloc_size(p) >= size);
        fill(p, size, (u64)i);
        int slot = i % 8;
        if (keep[slot]) { CHECK(same(keep[slot], 24 + slot * 8, 100 + slot)); api->free(keep[slot]); }
        keep[slot] = api->malloc(24 + slot * 8);
        CHECK(keep[slot] && ALIGNED(keep[slot], 16));
        fill(keep[slot], 24 + slot * 8, 100 + slot);
        CHECK(same(p, size, (u64)i));
        for (int k = 0; k < 8; k++) if (keep[k]) CHECK(same(keep[k], 24 + k * 8, 100 + k));
        api->free(p);
        total += size;
    }
    for (int k = 0; k < 8; k++) { CHECK(same(keep[k], 24 + k * 8, 100 + k)); api->free(keep[k]); }
    *cumulative = total;
    return 0;
}

/* 2: sizes, minimum/zero-size objects, good_size and every aligned entry point. */
static int alignment(const struct api *api) {
    void *small[65];
    for (int n = 0; n <= 64; n++) {
        small[n] = api->malloc((size_t)n);
        CHECK(small[n] && ALIGNED(small[n], 16));
        CHECK(api->malloc_size(small[n]) >= (size_t)(n ? n : 1));
        CHECK(api->malloc_good_size((size_t)n) >= (size_t)n);
        fill(small[n], (size_t)n, (u64)n);
        for (int k = 0; k < n; k++) CHECK(small[k] != small[n]);
    }
    for (int n = 0; n <= 64; n++) { CHECK(same(small[n], (size_t)n, (u64)n)); api->free(small[n]); }
    size_t good = api->malloc_good_size(1000);
    u8 *g = api->malloc(good);
    CHECK(good >= 1000 && g && api->malloc_size(g) >= good);
    api->free(g);

    void *aligned[7];
    for (int i = 0; i < 7; i++) {
        void *p = (void *)1;
        size_t want = alignment_at(i);
        CHECK(api->posix_memalign(&p, want, 40 + (size_t)i) == 0);
        CHECK(p && ALIGNED(p, want < 16 ? 16 : want));
        fill(p, 40 + (size_t)i, (u64)i);
        aligned[i] = p;
    }
    for (int i = 0; i < 7; i++) { CHECK(same(aligned[i], 40 + (size_t)i, (u64)i)); api->free(aligned[i]); }
    void *a = api->aligned_alloc(64, 128);
    void *b = api->type_aligned_alloc(256, 512, TYPE_ID);
    void *v = api->valloc(100);
    void *z = api->aligned_alloc(32, 0);
    CHECK(a && ALIGNED(a, 64) && b && ALIGNED(b, 256) && v && ALIGNED(v, 16384) && z && ALIGNED(z, 32));
    CHECK(api->malloc_size(v) >= 100 && api->malloc_size(b) >= 512);
    api->free(a); api->free(b); api->free(v); api->free(z);

    /* Rejected alignment requests: posix_memalign reports through its return
     * value and leaves *memptr and errno alone; aligned_alloc sets errno. */
    int *err = api->error();
    void *untouched = (void *)0x1234;
    *err = 777;
    CHECK(api->posix_memalign(&untouched, 3, 16) == 22 && untouched == (void *)0x1234 && *err == 777);
    CHECK(api->posix_memalign(&untouched, 24, 16) == 22 && untouched == (void *)0x1234 && *err == 777);
    CHECK(api->posix_memalign(&untouched, 4, 16) == 22 && *err == 777);
    CHECK(api->posix_memalign(&untouched, 16, HUGE) == 12 && untouched == (void *)0x1234 && *err == 777);
    CHECK(api->aligned_alloc(64, 100) == 0 && *err == 22);
    *err = 777;
    CHECK(api->aligned_alloc(3, 48) == 0 && *err == 22);
    *err = 777;
    CHECK(api->type_aligned_alloc(64, HUGE, TYPE_ID) == 0 && *err == 12);
    return 0;
}

/* 3: realloc growth, shrink, moves and the zero-size / NULL forms. */
static int resize(const struct api *api) {
    int *err = api->error();
    *err = 555;
    u8 *p = api->realloc(0, 40);                 /* realloc(NULL, n) == malloc(n) */
    CHECK(p && ALIGNED(p, 16));
    fill(p, 40, 1);
    u8 *blocker = api->malloc(32);
    CHECK(blocker);
    p = api->realloc(p, 4000);
    CHECK(p && ALIGNED(p, 16) && same(p, 40, 1) && api->malloc_size(p) >= 4000);
    fill(p, 4000, 2);
    p = api->realloc(p, 100);                    /* shrink keeps the prefix */
    CHECK(p && same(p, 100, 2) && api->malloc_size(p) >= 100);
    fill(p, 100, 3);
    p = api->type_realloc(p, 300000, TYPE_ID);   /* large growth */
    CHECK(p && ALIGNED(p, 16) && same(p, 100, 3) && api->malloc_size(p) >= 300000);
    fill(p, 300000, 4);
    p = api->realloc(p, 300001);                 /* tiny growth */
    CHECK(p && same(p, 300000, 4) && api->malloc_size(p) >= 300001);
    p = api->realloc(p, 64);
    CHECK(p && same(p, 64, 4));
    /* Grow a block whose neighbour was freed: in-place growth is allowed but
     * not required, so only contents and ownership are observable. */
    u8 *q = api->malloc(48);
    u8 *r = api->malloc(48);
    CHECK(q && r);
    fill(q, 48, 5); fill(r, 48, 6);
    api->free(r);
    q = api->realloc(q, 96);
    CHECK(q && same(q, 48, 5));
    /* realloc(p, 0) returns a unique minimum object and releases p. */
    u8 *m = api->realloc(p, 0);
    CHECK(m && api->malloc_size(m) >= 1);
    u8 *f = api->reallocf(q, 0);
    CHECK(f && f != m);
    CHECK(*err == 555);                          /* success never writes errno */
    api->free(m); api->free(f); api->free(blocker);
    api->free(0);                                /* free(NULL) is a no-op */
    CHECK(*err == 555);
    return 0;
}

/* 4: failure paths, errno, and the preservation/release rules. */
static int failures(const struct api *api, void **leftover) {
    int *err = api->error();
    *err = 0;
    CHECK(api->malloc(HUGE) == 0 && *err == 12);
    *err = 0;
    CHECK(api->type_malloc(~(size_t)0, TYPE_ID) == 0 && *err == 12);
    *err = 0;
    CHECK(api->calloc((size_t)1 << 33, (size_t)1 << 33) == 0 && *err == 12);
    *err = 0;
    CHECK(api->calloc(~(size_t)0, 2) == 0 && *err == 12);
    *err = 0;
    CHECK(api->type_calloc((size_t)1 << 62, 8, TYPE_ID) == 0 && *err == 12);
    *err = 0;
    CHECK(api->valloc(HUGE) == 0 && *err == 12);
    void *c0 = api->calloc(0, 16), *c1 = api->calloc(16, 0);
    CHECK(c0 && c1 && c0 != c1);
    api->free(c0); api->free(c1);

    /* realloc failure keeps the original allocation and its contents. */
    u8 *p = api->malloc(64);
    CHECK(p);
    fill(p, 64, 7);
    size_t before = api->malloc_size(p);
    *err = 0;
    CHECK(api->realloc(p, HUGE) == 0 && *err == 12);
    CHECK(api->malloc_size(p) == before && same(p, 64, 7));
    /* Capacity (not overflow) failure: the bounded arena cannot hold it. */
    u8 *hold = api->malloc(600000);
    CHECK(hold);
    fill(hold, 600000, 8);
    *err = 0;
    CHECK(api->realloc(p, 700000) == 0 && *err == 12);
    CHECK(api->malloc_size(p) == before && same(p, 64, 7) && same(hold, 600000, 8));
    *err = 0;
    CHECK(api->malloc(700000) == 0 && *err == 12);
    *err = 0;
    CHECK(api->type_realloc(p, 700000, TYPE_ID) == 0 && *err == 12 && same(p, 64, 7));
    api->free(hold);
    api->free(p);                                /* still a valid live block */

    /* reallocf failure releases the original (verified by the host). */
    u8 *g = api->malloc(80);
    CHECK(g);
    fill(g, 80, 9);
    *err = 0;
    CHECK(api->reallocf(g, HUGE) == 0 && *err == 12);
    *err = 0;
    CHECK(api->reallocf(0, HUGE) == 0 && *err == 12);

    /* malloc_size does not claim pointers the heap does not own. */
    u8 *s = api->malloc(256);
    CHECK(s);
    CHECK(api->malloc_size(s + 16) == 0 && api->malloc_size((void *)&s) == 0 && api->malloc_size(0) == 0);
    *leftover = s;                               /* the host checks it is the only survivor */
    return 0;
}

/* 5: calloc must zero memory recycled from dirtied, freed blocks. */
static int recycled_calloc(const struct api *api, u64 *filled) {
    void *blocks[64];
    int count = 0;
    int *err = api->error();
    *err = 0;
    for (; count < 64; count++) {               /* exhaust the arena with dirty data */
        blocks[count] = api->malloc(32768);
        if (!blocks[count]) break;
        dirty(blocks[count], 32768);
    }
    CHECK(count > 8 && count < 64 && *err == 12);
    *filled = (u64)count * 32768;
    for (int i = 0; i < count; i++) api->free(blocks[i]);
    for (int i = 0; i < 6; i++) {
        size_t size = calloc_size_at(i);
        u8 *p = api->calloc(1, size);
        CHECK(p && zero(p, api->malloc_size(p)));
        dirty(p, size & ~(size_t)7);
        api->free(p);
        u8 *q = api->type_calloc(size, 1, TYPE_ID);
        CHECK(q && zero(q, size));
        api->free(q);
    }
    u8 *many = api->calloc(1000, 300);
    CHECK(many && zero(many, 300000));
    api->free(many);
    return 0;
}

/* Misuse injections; each must be rejected by the bridge. */
static int misuse(const struct api *api, u64 mode, void *foreign) {
    u8 *p = api->malloc(64);
    u8 *q = api->malloc(64);
    if (!p || !q) return __LINE__;
    if (mode == 1) { api->free(p); api->free(p); }
    if (mode == 2) api->free(p + 16);
    if (mode == 3) api->free(foreign);
    if (mode == 4) api->realloc(p + 32, 128);
    if (mode == 5) { u8 local[16]; local[0] = 1; api->free(local); }
    if (mode == 6) { api->free(q); api->realloc(q, 32); }
    return 0;
}

u64 probe(const struct api *api, u64 scenario, u64 *out, void *foreign) {
    if (scenario == 1) return reuse(api, out);
    if (scenario == 2) return alignment(api);
    if (scenario == 3) return resize(api);
    if (scenario == 4) return failures(api, (void **)out);
    if (scenario == 5) return recycled_calloc(api, out);
    if (scenario >= 100) return misuse(api, scenario - 100, foreign);
    return 0xbad;
}
'''

API=('_malloc','_calloc','_realloc','_reallocf','_free','_malloc_size','_malloc_good_size','_malloc_type_malloc',
     '_malloc_type_calloc','_malloc_type_realloc','_posix_memalign','_aligned_alloc','_valloc','_malloc_type_aligned_alloc','___error')
BASE=0x180000000; NAME='/usr/lib/libHeapProbe.dylib'
REAL_CACHE=Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
ALLOCATING=('_malloc','_calloc','_realloc','_reallocf','_malloc_type_malloc','_malloc_type_calloc','_malloc_type_realloc',
            '_aligned_alloc','_valloc','_malloc_type_aligned_alloc')

def uleb(value):
    out=bytearray()
    while True:
        byte=value&0x7f; value>>=7
        out.append(byte|(0x80 if value else 0))
        if not value: return bytes(out)

def compile_probe(directory):
    source=directory/'heap-probe.c'; output=directory/'heap-probe.o'; source.write_text(SOURCE)
    subprocess.run(['clang-15','-target','arm64-apple-macos11','-O1','-ffreestanding','-fno-builtin','-fno-stack-protector',
        '-fno-jump-tables','-fno-unwind-tables','-fno-asynchronous-unwind-tables','-c',str(source),'-o',str(output)],check=True,capture_output=True)
    data=output.read_bytes(); count=struct.unpack_from('<I',data,16)[0]; position=32; text=symtab=None
    for _ in range(count):
        command,size=struct.unpack_from('<II',data,position)
        if command==0x19:
            for index in range(struct.unpack_from('<I',data,position+64)[0]):
                section=position+72+index*80
                name=data[section:section+16].split(b'\0')[0]; address,length,offset=struct.unpack_from('<QQI',data,section+32)
                relocations=struct.unpack_from('<I',data,section+60)[0]
                if name==b'__text': text=(address,data[offset:offset+length],relocations)
                elif length and name not in (b'__compact_unwind',b'__eh_frame'):
                    raise AssertionError(f'Heap probe unexpectedly emitted section {name!r}')
        elif command==0x2: symtab=struct.unpack_from('<IIII',data,position+8)
        position+=size
    if text is None or symtab is None: raise AssertionError('Heap probe object lacks __text or a symbol table')
    if text[2]: raise AssertionError('Heap probe code must be relocation-free (it would reference unrelocated data)')
    symoff,nsyms,stroff,strsize=symtab
    for index in range(nsyms):
        strx,kind,sect,desc,value=struct.unpack_from('<IBBHQ',data,symoff+index*16)
        if data[stroff+strx:].split(b'\0',1)[0]==b'_probe': return text[1],value-text[0]
    raise AssertionError('Heap probe entry symbol is missing')

def build_cache(path,code,entry):
    """Minimal one-image arm64e shared cache in the layout dyld_cache.Cache reads."""
    code_offset=4352; trie_offset=code_offset+((len(code)+15)&~15)
    terminal=b'\0'+uleb(code_offset-4096+entry)
    trie=b'\0\1_probe\0\x0a'+uleb(len(terminal))+terminal+b'\0'
    segment=((trie_offset+len(trie)-4096)+4095)&~4095; total=4096+segment
    data=bytearray(total); data[:16]=b'dyld_v1  arm64e\0'
    struct.pack_into('<II',data,16,568,1); struct.pack_into('<QQ',data,224,BASE,total)
    struct.pack_into('<II',data,312,624,1); struct.pack_into('<I',data,364,(27<<16)|(2<<8))
    struct.pack_into('<II',data,392,900,0); struct.pack_into('<II',data,448,800,1)
    struct.pack_into('<QQQQQQII',data,624,BASE,total,0,0,0,0,5,5)
    struct.pack_into('<QQQII',data,800,BASE+4096,0,0,848,0)
    name=NAME.encode()+b'\0'; data[848:848+len(name)]=name
    struct.pack_into('<8I',data,4096,0xfeedfacf,0x100000c,0x80000002,6,2,88,0,0)
    struct.pack_into('<II16sQQQQIIII',data,4128,0x19,72,b'__TEXT',BASE+4096,segment,4096,segment,5,5,0,0)
    struct.pack_into('<IIII',data,4200,0x80000033,16,trie_offset,len(trie))
    data[code_offset:code_offset+len(code)]=code; data[trie_offset:trie_offset+len(trie)]=trie
    path.write_bytes(data); return path

def permanent(bridge,*outputs):
    """Permanent bridge data, masking errno and the given 8-byte guest result slots
    (the only permanent words a guest is entitled to write)."""
    data=bytearray(bridge.read(bridge.DATA,bridge.next_data-bridge.DATA))
    offset=bridge.errno-bridge.DATA; data[offset:offset+4]=bytes(4)
    for pointer in outputs: offset=pointer-bridge.DATA; data[offset:offset+8]=bytes(8)
    return bytes(data)

class HeapProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(); root=Path(cls.temp.name)
        try: code,entry=compile_probe(root)
        except FileNotFoundError: raise unittest.SkipTest('clang-15 is not installed')
        cls.cache=build_cache(root/'dyld_shared_cache_arm64e',code,entry)
    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()
    def run_probe(self,scenario,setup=None,foreign=None,heap_region=None):
        """Run one scenario in a fresh emulator; returns (result, out, execution state)."""
        original=runtime.CacheBridge
        if heap_region is not None:
            def caller_owned(machine,*args,**kwargs):
                machine.mem_map(*heap_region); return original(machine,*args,heap_region=heap_region,**kwargs)
            runtime.CacheBridge=caller_owned
        try: execution=runtime.CachedExecution(self.cache)
        finally: runtime.CacheBridge=original
        self.addCleanup(execution.close)
        bridge=execution.bridge
        table=bridge.alloc(struct.pack(f'<{len(API)}Q',*(bridge.exports['system'][name] for name in API)))
        out=bridge.alloc(bytes(8))
        if setup is not None: setup(bridge)
        before=permanent(bridge,out); boundary=bridge.next_data; first=len(bridge.events)
        state=dict(execution=execution,bridge=bridge,before=before,boundary=boundary,table=table,out=out)
        arguments=[table,scenario,out,table if foreign is None else foreign]
        try: result=execution.call(NAME,'_probe',arguments,instructions=5000000,timeout_us=30000000)
        finally: state['events']=bridge.events[first:]
        return result,struct.unpack('<Q',bridge.read(out,8))[0],state
    def assertHeapHonest(self,state):
        """Permanent bridge data untouched; every returned block lies in the heap."""
        bridge=state['bridge']
        self.assertEqual(permanent(bridge,state['out'])[:len(state['before'])],state['before'])
        self.assertEqual(bridge.next_data,state['boundary'])
        heap=bridge.heap; low=heap.top-heap.limit
        if bridge.heap_region is None: low=max(low,state['boundary']) # Shared arena: above permanent data.
        for event in state['events']:
            if event['symbol'] in ALLOCATING and int(event.get('return','0x0'),16):
                pointer=int(event['return'],16)
                self.assertTrue(low<=pointer<heap.top,f'{event} returned memory outside the guest heap')
        bridge.heap.check()
    def test_repeated_reuse_far_beyond_cumulative_arena_capacity(self):
        result,cumulative,state=self.run_probe(1)
        self.assertEqual(result,0,f'guest check failed at fixture line {result}')
        bridge=state['bridge']
        self.assertGreater(cumulative,8*bridge.DATA_SIZE) # > 16 MiB through a 1 MiB heap in a 2 MiB arena.
        self.assertEqual(bridge.allocations,{})
        self.assertEqual(sum(event['symbol']=='_malloc' for event in state['events']),96+96)
        self.assertHeapHonest(state)
        stats=bridge.heap.stats()
        self.assertLessEqual(stats['peakHeapBytes'],bridge.HEAP_LIMIT)
        self.assertEqual(stats['heapBytes'],0) # Everything freed returns to the shared arena.
    def test_alignment_zero_size_and_aligned_entry_points(self):
        result,_,state=self.run_probe(2)
        self.assertEqual(result,0,f'guest check failed at fixture line {result}')
        self.assertEqual(state['bridge'].allocations,{})
        self.assertHeapHonest(state)
        errors=[event.get('allocatorError') for event in state['events'] if event['symbol'] in ('_posix_memalign','_aligned_alloc','_malloc_type_aligned_alloc')]
        self.assertEqual(errors.count('EINVAL'),5); self.assertEqual(errors.count('ENOMEM'),2)
    def test_realloc_growth_shrink_and_zero_size_preserve_contents(self):
        result,_,state=self.run_probe(3)
        self.assertEqual(result,0,f'guest check failed at fixture line {result}')
        self.assertEqual(state['bridge'].allocations,{}) # realloc(p,0)/reallocf(q,0) released the originals.
        self.assertHeapHonest(state)
    def test_failure_paths_keep_or_release_exactly_the_documented_blocks(self):
        result,leftover,state=self.run_probe(4)
        self.assertEqual(result,0,f'guest check failed at fixture line {result}')
        bridge=state['bridge']
        # realloc failures kept p until the guest freed it; reallocf released g.
        self.assertEqual(bridge.allocations,{leftover:256})
        failed=[event for event in state['events'] if event.get('allocatorError')=='ENOMEM']
        self.assertEqual(len(failed),12) # One per failing call in failures(); none elsewhere.
        self.assertTrue(all(event['return']=='0x0' for event in failed))
        self.assertHeapHonest(state)
    def test_calloc_zeroes_recycled_dirty_memory(self):
        result,filled,state=self.run_probe(5)
        self.assertEqual(result,0,f'guest check failed at fixture line {result}')
        self.assertGreaterEqual(filled,state['bridge'].HEAP_LIMIT//2)
        self.assertEqual(state['bridge'].allocations,{})
        self.assertHeapHonest(state)
    def test_invalid_double_interior_and_foreign_frees_are_rejected(self):
        cases={1:('already released by free',1),2:('interior pointer \\+0x10',2),3:('outside the guest heap',2),
               4:('interior pointer \\+0x20',2),5:('outside the guest heap',2),6:('already released by free',1)}
        for mode,(message,live) in cases.items():
            with self.subTest(mode=mode):
                state={}
                def keep(bridge): state['bridge']=bridge; state['before']=permanent(bridge)
                with self.assertRaisesRegex(ValueError,'Invalid/double guest (free|realloc): .*'+message):
                    self.run_probe(100+mode,setup=keep)
                bridge=state['bridge']; bridge.heap.check()
                self.assertEqual(len(bridge.allocations),live) # The rejected call changed nothing.
                self.assertEqual(permanent(bridge)[:len(state['before'])],state['before'])
                self.assertEqual(bridge.events[-1]['symbol'],'_realloc' if mode in (4,6) else '_free')
                self.assertIn('Invalid/double guest',bridge.events[-1]['blocked']) # The trace keeps the failure.
    def test_permanent_data_and_heap_share_the_arena_without_overlap(self):
        marker=bytes(range(256))*4
        def crowd(bridge):
            # Leave the heap only 448 KiB (128 KiB small region + 320 KiB large arena).
            room=bridge.DATA+bridge.DATA_SIZE-bridge.next_data-448*1024
            bridge.alloc(bytes(room-len(marker)-64)); state['marker']=bridge.alloc(marker)
        state={}
        result,_,run=self.run_probe(1,setup=crowd)
        self.assertEqual(result,0,f'guest check failed at fixture line {result}')
        bridge=run['bridge']
        self.assertEqual(bridge.read(state['marker'],len(marker)),marker)
        self.assertHeapHonest(run)
        # With live heap blocks at the floor, permanent data cannot grow into them...
        pointer=bridge.malloc(300000); self.assertNotEqual(pointer,0)
        with self.assertRaisesRegex(ValueError,'guest-data budget exceeded'): bridge.alloc(bytes(200*1024))
        # ...and an exhausted heap reports ENOMEM rather than touching permanent data.
        self.assertEqual(bridge.malloc(200*1024),0)
        self.assertEqual(struct.unpack('<i',bridge.read(bridge.errno,4))[0],12)
        bridge.free(pointer)
        self.assertNotEqual(bridge.alloc(bytes(200*1024)),0) # Space returns to the permanent side once freed.
        self.assertEqual(bridge.read(state['marker'],len(marker)),marker)

    def test_caller_owned_heap_region_runs_every_scenario(self):
        base,size=0x6100000000,1024*1024
        for scenario in (1,2,3,4,5):
            with self.subTest(scenario=scenario):
                result,out,state=self.run_probe(scenario,heap_region=(base,size))
                self.assertEqual(result,0,f'guest check failed at fixture line {result}')
                bridge=state['bridge']; self.assertEqual(bridge.heap_region,(base,size))
                self.assertEqual(bridge.allocations,{out:256} if scenario==4 else {})
                self.assertHeapHonest(state)
        for region,message in (((base+4096,size),'aligned'),((base,size),'not fully mapped'),
                               ((0x6001000000,size),'overlaps bridge data')):
            with self.subTest(region=region):
                original=runtime.CacheBridge
                runtime.CacheBridge=lambda machine,*args,**kwargs:original(machine,*args,heap_region=region,**kwargs)
                try:
                    with self.assertRaisesRegex(ValueError,message): runtime.CachedExecution(self.cache)
                finally: runtime.CacheBridge=original

class HeapModelTests(unittest.TestCase):
    """Randomized host-level operations checked only through observable contents."""
    def test_random_operations_never_overlap_or_lose_contents(self):
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM); base=0x10000000; size=512*1024; machine.mem_map(base,size)
        floor={'value':base+4096}
        heap=GuestHeap(machine,base+size,256*1024,lambda:floor['value'])
        rng=random.Random(20261103); live={}
        def stamp(pointer,length):
            data=bytes(rng.randrange(256) for _ in range(min(length,64)))
            machine.mem_write(pointer,data); live[pointer]=(length,data)
        for step in range(4000):
            choice=rng.random()
            if choice<0.45 or not live:
                length=rng.choice((0,1,15,16,17,100,1000,4096,20000)); alignment=rng.choice((16,16,16,64,4096))
                pointer=heap.allocate(length,'malloc',alignment=alignment)
                if pointer:
                    self.assertEqual(pointer%alignment,0); self.assertGreaterEqual(heap.size_of(pointer),max(length,1))
                    stamp(pointer,length)
            elif choice<0.8:
                pointer=rng.choice(list(live)); heap.release(pointer); del live[pointer]
            else:
                pointer=rng.choice(list(live)); length,data=live[pointer]; new=rng.choice((1,32,500,3000,30000))
                moved=heap.resize(pointer,new,'realloc')
                if moved:
                    kept=min(len(data),new); self.assertEqual(bytes(machine.mem_read(moved,kept)),data[:kept])
                    del live[pointer]; stamp(moved,new)
                else: self.assertEqual(heap.size_of(pointer),heap.block_size(length)) # Failure keeps the block.
            spans=sorted((p,heap.size_of(p)) for p in live)
            for (a,alen),(b,_) in zip(spans,spans[1:]): self.assertLessEqual(a+alen,b)
            if step%97==0:
                heap.check()
                for pointer,(length,data) in live.items(): self.assertEqual(bytes(machine.mem_read(pointer,len(data))),data)
        for pointer in list(live): heap.release(pointer)
        self.assertEqual(heap.stats()['heapBytes'],0)
        with self.assertRaises(HeapError): heap.release(base+size-16)
    def test_lower_bound_is_respected_when_permanent_data_grows(self):
        from unicorn import Uc,UC_ARCH_ARM64,UC_MODE_ARM
        machine=Uc(UC_ARCH_ARM64,UC_MODE_ARM); base=0x10000000; machine.mem_map(base,65536)
        top=base+65536; permanent_top={'value':top-8192-8192}
        heap=GuestHeap(machine,top,65536,lambda:permanent_top['value'],small_region=8192)
        self.assertNotEqual(heap.allocate(4096,'malloc'),0)
        self.assertEqual(heap.allocate(8192,'malloc'),0) # Only 4 KiB of the large arena remain above the permanent top.
        last=heap.allocate(4096-16,'malloc'); self.assertNotEqual(last,0)
        self.assertGreaterEqual(heap.floor,permanent_top['value'])
        self.assertNotEqual(heap.allocate(64,'malloc'),0) # The reserved small region still serves small requests.
        heap.release(last); permanent_top['value']=heap.floor # Owner claims the reclaimed space...
        self.assertEqual(heap.allocate(4096-16,'malloc'),0) # ...so the heap may no longer grow into it.
        heap.check()

@unittest.skipUnless(REAL_CACHE.exists(),'Apple system cache not provisioned')
class RealLibraryHeapTests(unittest.TestCase):
    def test_real_applearchive_keysets_reuse_heap_memory(self):
        with runtime.CachedExecution(REAL_CACHE,unsigned_auth=True) as execution:
            call=lambda name,*args:execution.call('/usr/lib/libAppleArchive.dylib','_'+name,args)
            output=execution.bridge.alloc(bytes(32))
            for iteration in range(60):
                pointer=call('AAFieldKeySetCreate'); self.assertNotEqual(pointer,0)
                for name in ('TYP','PAT'): self.assertEqual(call('AAFieldKeySetInsertKey',pointer,int.from_bytes(name.encode(),'little')),0)
                clone=call('AAFieldKeySetClone',pointer); self.assertNotEqual(clone,0)
                self.assertEqual(call('AAFieldKeySetSerialize',pointer,32,output),0)
                self.assertEqual(execution.bridge.cstring(output),b'TYP,PAT')
                call('AAFieldKeySetDestroy',clone); call('AAFieldKeySetDestroy',pointer)
                self.assertEqual(execution.bridge.allocations,{})
            stats=execution.bridge.heap.stats()
            self.assertGreaterEqual(stats['allocations'],120)
            self.assertEqual(stats['heapBytes'],0)
            self.assertGreater(stats['allocatedBytes'],10*stats['peakHeapBytes']) # Reused, not bump-allocated.
            execution.bridge.heap.check()

@unittest.skipUnless(REAL_CACHE.exists(),'Apple system cache not provisioned')
class IntegratedDedicatedHeapTests(unittest.TestCase):
    """--guest-heap-mb through run_image's real loader, Mach bootstrap and runner."""
    HEAP_GUEST=r'''
extern void *malloc(unsigned long); extern void free(void *);
int main(void){
    unsigned long size=2UL*1024*1024; /* Larger than the 1 MiB shared-arena heap. */
    volatile unsigned char *block=malloc(size);
    if(!block) return 90;
    block[0]=0x5a; block[size-1]=0xa5;
    for(int i=0;i<6000;i++){ void *small=malloc(32); if(!small) return 91; free(small); }
    if(block[0]!=0x5a||block[size-1]!=0xa5) return 92;
    if(malloc(1UL<<40)) return 93; /* Beyond capacity: must fail, and must stay traced. */
    free((void *)block);
    return 42;
}'''
    # Returns the kern_return_t of a 40 MiB Mach VM allocation as the exit code.
    VM_GUEST='''.text
.globl _main
_main:
stp x29,x30,[sp,#-32]!
mov x16,#-28
svc #0x80
str xzr,[sp,#16]
add x1,sp,#16
mov x2,#0x2800000
mov x3,#1
mov x16,#-10
svc #0x80
ldp x29,x30,[sp],#32
ret
'''
    @classmethod
    def setUpClass(cls):
        spec=importlib.util.spec_from_file_location('integrated_experiment',ROOT/'wsl/arm64-experiment.py')
        cls.experiment=importlib.util.module_from_spec(spec); spec.loader.exec_module(cls.experiment)
        cls.temp=tempfile.TemporaryDirectory(); root=cls.root=Path(cls.temp.name)
        base=['clang-15','-target','arm64-apple-macos11','-nostdlib','-fuse-ld=lld','-O0']
        (root/'system.S').write_text('.text\n'+''.join(f'.globl {name}\n{name}:\n ret\n' for name in ('_malloc','_free','dyld_stub_binder')))
        (root/'heap.c').write_text(cls.HEAP_GUEST); (root/'vm.S').write_text(cls.VM_GUEST)
        try:
            subprocess.run([*base,'-dynamiclib','-Wl,-install_name,/usr/lib/libSystem.B.dylib',str(root/'system.S'),'-o',str(root/'system.dylib')],check=True,capture_output=True)
            subprocess.run([*base,'-Wl,-e,_main',str(root/'heap.c'),str(root/'system.dylib'),'-o',str(root/'heap')],check=True,capture_output=True)
            subprocess.run([*base,'-Wl,-e,_main',str(root/'vm.S'),'-o',str(root/'vm')],check=True,capture_output=True)
        except FileNotFoundError: raise unittest.SkipTest('clang-15 is not installed')
    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()
    def run_guest(self,name,**kwargs):
        return self.experiment.run_image(self.root/name,library_root=self.root,host_bridge=True,shared_cache=str(REAL_CACHE),
            unsigned_pac=True,instructions=5000000,timeout_us=30000000,**kwargs)
    def test_dedicated_heap_serves_blocks_the_default_arena_cannot(self):
        result=self.run_guest('heap',memory_mb=64,guest_heap_mb=4)
        self.assertEqual(result['exitCode'],42,result.get('stderr'))
        stats=result['guestHeap']; top=self.experiment.GUEST_HEAP+4*1024*1024
        self.assertEqual((stats['capacityBytes'],stats['top']),(4*1024*1024,hex(top)))
        self.assertEqual(stats['liveAllocations'],0)
        self.assertGreaterEqual(stats['peakHeapBytes'],2*1024*1024)
    def test_default_arena_reports_enomem_to_the_guest(self):
        result=self.run_guest('heap',memory_mb=64)
        self.assertEqual(result['exitCode'],90) # The guest observed NULL; nothing was mapped lazily.
        self.assertEqual(result['guestHeap']['capacityBytes'],1024*1024)
        failed=[event for event in result['hostCalls'] if event.get('allocatorError')]
        self.assertEqual([(event['symbol'],event['allocatorError'],event['return']) for event in failed],[('_malloc','ENOMEM','0x0')])
    def test_routine_calls_are_counted_and_only_failures_are_traced(self):
        result=self.run_guest('heap',memory_mb=64,guest_heap_mb=4)
        self.assertEqual({name:count for name,count in result['quietHostCalls'].items() if name in ('_malloc','_free')},{'_malloc':6002,'_free':6001})
        self.assertLessEqual(result['memoryBudget']['usedBytes'],result['memoryBudget']['limitBytes'])
        self.assertGreaterEqual(result['memoryBudget']['usedBytes'],4*1024*1024) # The heap's charge is visible.
        traced=[event for event in result['hostCalls'] if event['symbol'] in ('_malloc','_free')]
        self.assertEqual(len(traced),1)
        self.assertEqual((traced[0]['allocatorError'],traced[0]['return'],traced[0]['arguments'][0]),('ENOMEM','0x0',hex(1<<40)))
    def test_heap_is_charged_to_the_budget_shared_with_mach_vm(self):
        unheaped=self.run_guest('vm',memory_mb=64)
        self.assertEqual(unheaped['exitCode'],0)
        heaped=self.run_guest('vm',memory_mb=64,guest_heap_mb=32)
        self.assertEqual(heaped['exitCode'],6) # KERN_RESOURCE_SHORTAGE, only because the heap holds 32 MiB.
        # The refused request mapped nothing: all that remains is native libc's own startup mapping.
        self.assertEqual(unheaped['mappedMachVMBytes']-heaped['mappedMachVMBytes'],0x2800000)
    def test_heap_larger_than_the_budget_blocks_without_mapping(self):
        with self.assertRaisesRegex(self.experiment.ExecutionBlocked,'budget exceeded') as caught:
            self.run_guest('vm',memory_mb=16,guest_heap_mb=32)
        self.assertEqual(caught.exception.result['status'],'blocked')
    def test_failed_heap_mapping_rolls_back_its_budget_charge(self):
        import dyld_cache
        created=[]; pager=dyld_cache.Pager
        def recording(*args,**kwargs):
            created.append(pager(*args,**kwargs)); return created[-1]
        saved=self.experiment.GUEST_HEAP
        self.experiment.GUEST_HEAP=0x7000000000; dyld_cache.Pager=recording # Collides with the guest stack.
        try:
            with self.assertRaises(self.experiment.ExecutionBlocked) as caught: self.run_guest('vm',memory_mb=64,guest_heap_mb=4)
        finally: self.experiment.GUEST_HEAP=saved; dyld_cache.Pager=pager
        self.assertEqual(caught.exception.result['status'],'blocked')
        self.assertEqual(created[0].budget.used,0)
    def test_heap_address_range_excludes_loader_and_bootstrap_addresses(self):
        heap=self.experiment.GUEST_HEAP; end=heap+256*1024*1024 # Largest accepted --guest-heap-mb.
        for label,address in (('dlopen handles',0x6100000000),('bridge code',0x6000000000),('stack',0x7000000000),
                              ('Mach VM',0x100000000000),('initial pthread',0x510000000000),('atexit table',0x520000000000)):
            self.assertFalse(heap<=address<end,label)

if __name__=='__main__': unittest.main(verbosity=2)
