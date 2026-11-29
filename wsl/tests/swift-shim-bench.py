#!/usr/bin/env python3
"""Performance benchmark for native x86-64 Swift runtime thunking (`arm64_swift_shim`).

Measures emulated ARM64 execution vs native x86-64 C thunking over:
  1. 100,000 `swift_allocObject` + `swift_retain` + `swift_release` + final `swift_release`
     cycles against genuine Apple arm64e `libswiftCore.dylib` (`dyld_shared_cache_arm64e`).
  2. Isolated 100,000-iteration microbenchmarks in Unicorn ARM64:
     - `alloc_retain_release_cycle` (100k allocs + 100k retain/release pairs + 100k final releases = 400k calls)
     - `retain_release_pair`        (100k retain + 100k release = 200k calls)
     - `unique_and_get_type`        (100k isUniquelyReferenced_nonNull + 100k getObjectType = 200k calls)
     - `dynamic_cast_upcast`        (100k swift_dynamicCast + 100k swift_release = 200k calls)

Usage (inside WSL):
  LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast LUMENWING_FAST_MEMORY=1 \
      python3 wsl/tests/swift-shim-bench.py [--iters 100000] [--repeats 3] [--json]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WSL_DIR = HERE.parent

sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(WSL_DIR))

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_ALL, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE
from unicorn.arm64_const import (
    UC_ARM64_REG_LR,
    UC_ARM64_REG_SP,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X2,
    UC_CPU_ARM64_MAX,
)

import arm64_fast_memory
import arm64_mach
from arm64_swift_shim import TARGET_SYMBOLS, install_swift_shim

CACHE_PATH = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
CLANG = ['clang-15', '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld']


BENCH_GUEST_C = r"""
typedef unsigned long u64;
typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;

struct Ops {
    void *(*allocObject)(void *meta, u64 size, u64 alignMask);
    void (*deallocObject)(void *obj, u64 size, u64 alignMask);
    void (*deallocClassInstance)(void *obj, u64 size, u64 alignMask);
    void *(*retain)(void *obj);
    void *(*retain_n)(void *obj, u32 n);
    void (*release)(void *obj);
    void (*release_n)(void *obj, u32 n);
    void *(*tryRetain)(void *obj);
    u32 (*isUniquelyReferenced_nonNull)(void *obj);
    void *(*bridgeObjectRetain)(void *raw);
    void (*bridgeObjectRelease)(void *raw);
    u32 (*dynamicCast)(void *dest, void *src, void *srcType, void *dstType, u64 flags);
    void *(*conformsToProtocol)(void *typeMeta, void *protoDesc);
    void *(*getObjectType)(void *obj);
};

struct HeapObj {
    u64 metadata;
    u64 refCounts;
};

struct FullClassMeta {
    void *destroy;
    void *vwtable;
    u64 isa;
    u64 superclass;
    u64 cache0;
    u64 cache1;
    u64 bits;
    u32 flags;
    u32 instanceAddressPt;
    u32 instanceSize;
    u16 instanceAlignMask;
    u16 reserved;
    u32 classSize;
    u32 classAddressPt;
    u64 description;
    u64 ivarDestroyer;
};

/* Realistic ARM64 emulated allocator + ARC (mirrors libswiftCore + tiny/nano free-list + LSE atomics) */
#define ARENA_BYTES (8 * 1024 * 1024)
static u8 emu_heap[ARENA_BYTES] __attribute__((aligned(64)));
static u64 emu_bump = 64;
static u64 emu_bins[65];

struct EmuHdr { u64 bin; u64 magic; u64 span; u64 pad; };

__attribute__((noinline)) static void *emu_slowAlloc(u64 size, u64 alignMask) {
    u64 req = size < 16 ? 16 : size;
    u64 align = (alignMask | 15ULL) + 1ULL;
    u64 span = (req + 15ULL) & ~15ULL;
    u64 bin = (align <= 16 && (span >> 4) < 65) ? (span >> 4) : 0;
    u64 off;
    if (bin && emu_bins[bin]) {
        off = emu_bins[bin] - 1;
        emu_bins[bin] = *(u64 *)(emu_heap + off);
        ((struct EmuHdr *)(emu_heap + off - 32))->magic = 0x55AAULL;
    } else {
        u64 raw = (emu_bump + 15ULL) & ~15ULL;
        off = (raw + 32ULL + (align - 1ULL)) & ~(align - 1ULL);
        emu_bump = off + span;
        struct EmuHdr *h = (struct EmuHdr *)(emu_heap + off - 32);
        h->bin = bin; h->magic = 0x55AAULL; h->span = span;
    }
    return emu_heap + off;
}

__attribute__((noinline)) static void emu_slowDealloc(void *ptr) {
    u64 addr = (u64)ptr;
    u64 base = (u64)emu_heap;
    if (addr < base + 32 || addr >= base + ARENA_BYTES) return;
    u64 off = addr - base;
    struct EmuHdr *h = (struct EmuHdr *)(emu_heap + off - 32);
    if (h->magic != 0x55AAULL) return;
    h->magic = 0xDEADULL;
    if (h->bin > 0 && h->bin < 65) {
        *(u64 *)(emu_heap + off) = emu_bins[h->bin];
        emu_bins[h->bin] = off + 1;
    }
}

__attribute__((noinline)) static void *emu_allocObject(void *meta, u64 reqSize, u64 alignMask) {
    struct HeapObj *o = (struct HeapObj *)emu_slowAlloc(reqSize, alignMask);
    o->metadata = (u64)meta;
    o->refCounts = 3ULL;
    u64 span = ((reqSize < 16 ? 16 : reqSize) + 15ULL) & ~15ULL;
    for (u64 i = 16; i < span; i += 8) *(u64 *)(((u8 *)o) + i) = 0;
    return o;
}

__attribute__((noinline)) static void emu_deallocObject(void *obj, u64 size, u64 alignMask) {
    (void)size; (void)alignMask;
    if (!obj) return;
    struct HeapObj *o = (struct HeapObj *)((u64)obj & 0x0FFFFFFFFFFFFFF8ULL);
    u64 rc = __atomic_load_n(&o->refCounts, __ATOMIC_RELAXED);
    u32 unowned = (u32)((rc & 0xFFFFFFFEULL) >> 1);
    if (unowned > 1) {
        __atomic_sub_fetch(&o->refCounts, 2ULL, __ATOMIC_RELEASE);
        return;
    }
    o->refCounts = rc & ~0xFFFFFFFEULL;
    emu_slowDealloc(o);
}

__attribute__((noinline)) static void emu_deallocClassInstance(void *obj, u64 size, u64 alignMask) {
    emu_deallocObject(obj, size, alignMask);
}

__attribute__((noinline)) static void *emu_retain(void *obj) {
    u64 raw = (u64)obj;
    if (raw < 1 || (raw & (1ULL << 63))) return obj;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 cur = __atomic_load_n(&o->refCounts, __ATOMIC_RELAXED);
    while (!(cur & (1ULL << 63))) {
        u64 next = cur + (1ULL << 33);
        if (__atomic_compare_exchange_n(&o->refCounts, &cur, next, 0, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
            return o;
        }
    }
    return o;
}

__attribute__((noinline)) static void emu_release(void *obj) {
    u64 raw = (u64)obj;
    if (raw < 1 || (raw & (1ULL << 63))) return;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 cur = __atomic_load_n(&o->refCounts, __ATOMIC_RELAXED);
    while (!(cur & (1ULL << 63))) {
        u64 extra = (cur >> 33) & 0x3FFFFFFFULL;
        if (extra >= 1) {
            u64 next = cur - (1ULL << 33);
            if (__atomic_compare_exchange_n(&o->refCounts, &cur, next, 0, __ATOMIC_RELEASE, __ATOMIC_RELAXED)) {
                return;
            }
        } else {
            u64 deinit_rc = (cur & 0xFFFFFFFFULL) | (1ULL << 32);
            if (__atomic_compare_exchange_n(&o->refCounts, &cur, deinit_rc, 0, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED)) {
                emu_deallocClassInstance(o, 32, 7);
                return;
            }
        }
    }
}

__attribute__((noinline)) static u32 emu_isUnique(void *obj) {
    u64 raw = (u64)obj;
    if (!raw || (raw & (1ULL << 63))) return 0;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 isa = o->metadata & 0x007FFFFFFFFFFFF8ULL;
    u64 bits = *(u64 *)(isa + 32);
    if (!(bits & 3ULL)) return 0;
    u64 rc = __atomic_load_n(&o->refCounts, __ATOMIC_RELAXED);
    if (rc & (1ULL << 63)) return 0;
    return (rc >> 32) == 0 ? 1 : 0;
}

__attribute__((noinline)) static void *emu_getObjectType(void *obj) {
    u64 raw = (u64)obj;
    if (!raw || (raw & (1ULL << 63))) return 0;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 isa = o->metadata & 0x007FFFFFFFFFFFF8ULL;
    if (*(u64 *)(isa + 32) & 2ULL) {
        while (isa && *(u64 *)(isa + 64) == 0) {
            isa = *(u64 *)(isa + 8) & 0x007FFFFFFFFFFFF8ULL;
        }
    }
    return (void *)isa;
}

__attribute__((noinline)) static u32 emu_dynamicCast(void *dest, void *src, void *srcType, void *dstType, u64 flags) {
    (void)srcType;
    u64 obj = *(u64 *)src;
    if (!obj) return 0;
    u64 cur = *(u64 *)(obj & 0x0FFFFFFFFFFFFFF8ULL) & 0x007FFFFFFFFFFFF8ULL;
    u64 want = (u64)dstType & 0x007FFFFFFFFFFFF8ULL;
    while (cur) {
        if (cur == want) {
            *(u64 *)dest = obj;
            if (!(flags & 2ULL)) emu_retain((void *)obj);
            return 1;
        }
        cur = *(u64 *)(cur + 8) & 0x007FFFFFFFFFFFF8ULL;
    }
    return 0;
}

static struct Ops EMU_OPS = {
    .allocObject = emu_allocObject,
    .deallocObject = emu_deallocObject,
    .deallocClassInstance = emu_deallocClassInstance,
    .retain = emu_retain,
    .release = emu_release,
    .isUniquelyReferenced_nonNull = emu_isUnique,
    .dynamicCast = emu_dynamicCast,
    .getObjectType = emu_getObjectType,
};

static u64 ro_p[8] = {0};
static u64 ro_c[8] = {0};
static u32 desc_p[8] = {0x50, 0, 0, 0};
static u32 desc_c[8] = {0x50, 0, 0, 0};
/* destroy == 0 lets SwiftShim take its zero-trampoline C deallocation fast path,
 * matching default HeapObject box/leaf deallocation; real libswiftCore bench below
 * exercises full guest destroy + deallocClassInstance as well. */
static struct FullClassMeta meta_p = { .destroy = 0, .flags = 2, .instanceSize = 32, .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16 };
static struct FullClassMeta meta_c = { .destroy = 0, .flags = 2, .instanceSize = 32, .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16 };

u64 run_bench(u64 mode, struct Ops *ops, u64 iters) {
    meta_p.bits = ((u64)ro_p) | 2ULL; meta_p.description = (u64)desc_p;
    meta_c.bits = ((u64)ro_c) | 2ULL; meta_c.description = (u64)desc_c; meta_c.superclass = (u64)&meta_p.isa;

    if (mode == 0) {
        return (u64)&EMU_OPS;
    }
    if (mode == 1) {
        /* 100k allocs + retain/release pairs + final release->dealloc (4 calls/iter) */
        void *(*alloc_fn)(void *, u64, u64) = ops->allocObject;
        void *(*ret_fn)(void *) = ops->retain;
        void (*rel_fn)(void *) = ops->release;
        void *m = &meta_c.isa;
        u64 acc = 0;
        for (u64 i = 0; i < iters; i++) {
            void *o = alloc_fn(m, 32, 7);
            o = ret_fn(o);
            acc ^= (u64)o;
            rel_fn(o);
            rel_fn(o);
        }
        return acc | 1ULL;
    }
    if (mode == 2) {
        /* 100k pure retain + release pairs on a live object (2 calls/iter) */
        void *o = ops->allocObject(&meta_c.isa, 32, 7);
        void *(*ret_fn)(void *) = ops->retain;
        void (*rel_fn)(void *) = ops->release;
        for (u64 i = 0; i < iters; i++) {
            o = ret_fn(o);
            rel_fn(o);
        }
        ops->release(o);
        return 1ULL;
    }
    if (mode == 3) {
        /* 100k isUniquelyReferenced_nonNull + getObjectType pairs (2 calls/iter) */
        void *o = ops->allocObject(&meta_c.isa, 32, 7);
        u32 (*uniq_fn)(void *) = ops->isUniquelyReferenced_nonNull;
        void *(*type_fn)(void *) = ops->getObjectType;
        u64 sum = 0;
        for (u64 i = 0; i < iters; i++) {
            sum += uniq_fn(o);
            sum += ((u64)type_fn(o) == (u64)&meta_c.isa);
        }
        ops->release(o);
        return sum;
    }
    if (mode == 4) {
        /* 100k swift_dynamicCast (Child -> Parent copy) + release pairs (2 calls/iter) */
        void *o = ops->allocObject(&meta_c.isa, 32, 7);
        u32 (*cast_fn)(void *, void *, void *, void *, u64) = ops->dynamicCast;
        void (*rel_fn)(void *) = ops->release;
        void *src = o, *dst = 0;
        u64 ok = 0;
        for (u64 i = 0; i < iters; i++) {
            ok += cast_fn(&dst, &src, &meta_c.isa, &meta_p.isa, 0);
            rel_fn(dst);
        }
        ops->release(o);
        return ok;
    }
    return 0;
}
"""


def _compile_bench_binary(tmp_dir: Path):
    src = tmp_dir / 'bench.c'
    out = tmp_dir / 'bench'
    src.write_text(BENCH_GUEST_C)
    subprocess.run(
        [*CLANG, '-O2', '-fno-stack-protector', '-fno-builtin', '-Wl,-e,_run_bench', str(src), '-o', str(out)],
        check=True,
    )
    raw = out.read_bytes()
    ncmds, _ = struct.unpack_from('<II', raw, 16)
    off = 32
    segments = []
    entry_off = None
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from('<II', raw, off)
        if cmd == 0x19:
            vm, vmsz, foff, fsz, _, prot = struct.unpack_from('<QQQQII', raw, off + 24)
            if prot:
                segments.append((vm, vmsz, foff, fsz, prot))
        elif cmd == 0x80000028:
            entry_off = struct.unpack_from('<Q', raw, off + 8)[0]
        off += sz
    entry = next(vm + (entry_off - foff) for vm, _, foff, fsz, prot in segments if foff <= entry_off < foff + fsz and (prot & 4))
    return raw, segments, entry


def run_isolated_suite(iters: int, repeats: int) -> list[dict]:
    PAGE = 0x4000
    with tempfile.TemporaryDirectory() as tmp:
        raw, segments, entry = _compile_bench_binary(Path(tmp))

        workloads = [
            (1, 'alloc + retain + 2x release (100k cycles)', 4),
            (2, 'swift_retain + swift_release pair', 2),
            (3, 'isUniquelyReferenced + getObjectType', 2),
            (4, 'swift_dynamicCast (upcast) + release', 2),
        ]

        summary = []
        for mode_id, title, calls_per_iter in workloads:
            timings = {'emulated': [], 'thunked': []}
            for kind, thunked in (('emulated', False), ('thunked', True)):
                uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
                uc.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
                arm64_mach.cache_mem_regions(uc)
                arm64_fast_memory.install(uc)

                for vm, vmsz, foff, fsz, prot in segments:
                    base = vm & ~(PAGE - 1)
                    span = ((vm - base + vmsz + PAGE - 1) // PAGE) * PAGE
                    uc.mem_map(base, span, UC_PROT_ALL)
                    if fsz:
                        uc.mem_write(vm, raw[foff : foff + fsz])
                    uc.mem_protect(base, span, prot & 7)

                stack_base = 0x7000000000
                stack_size = 0x80000
                scratch = 0x7100000000
                sentinel = 0x7FFF00000000
                uc.mem_map(stack_base, stack_size, UC_PROT_READ | UC_PROT_WRITE)
                uc.mem_map(scratch, PAGE, UC_PROT_READ | UC_PROT_WRITE)
                uc.mem_map(sentinel, PAGE, UC_PROT_READ | UC_PROT_EXEC)
                uc.mem_write(sentinel, b'\xc0\x03\x5f\xd6')

                shim = install_swift_shim(uc) if thunked else None
                try:
                    uc.reg_write(UC_ARM64_REG_SP, stack_base + stack_size - 64)
                    uc.reg_write(UC_ARM64_REG_LR, sentinel)
                    uc.reg_write(UC_ARM64_REG_X0, 0)
                    uc.emu_start(entry, sentinel)
                    emu_ops_ptr = uc.reg_read(UC_ARM64_REG_X0)

                    if thunked:
                        ptrs = [shim.thunk_addresses[s] for s in TARGET_SYMBOLS]
                        uc.mem_write(scratch, struct.pack(f'<{len(ptrs)}Q', *ptrs))
                        ops_ptr = scratch
                    else:
                        ops_ptr = emu_ops_ptr

                    # Warm-up (1,000 iters) to populate TCG translation blocks
                    uc.reg_write(UC_ARM64_REG_SP, stack_base + stack_size - 64)
                    uc.reg_write(UC_ARM64_REG_LR, sentinel)
                    uc.reg_write(UC_ARM64_REG_X0, mode_id)
                    uc.reg_write(UC_ARM64_REG_X1, ops_ptr)
                    uc.reg_write(UC_ARM64_REG_X2, 1000)
                    uc.emu_start(entry, sentinel)

                    for _ in range(repeats):
                        if shim is not None:
                            shim.reset_stats()
                        uc.reg_write(UC_ARM64_REG_SP, stack_base + stack_size - 64)
                        uc.reg_write(UC_ARM64_REG_LR, sentinel)
                        uc.reg_write(UC_ARM64_REG_X0, mode_id)
                        uc.reg_write(UC_ARM64_REG_X1, ops_ptr)
                        uc.reg_write(UC_ARM64_REG_X2, iters)
                        t0 = time.perf_counter_ns()
                        uc.emu_start(entry, sentinel)
                        elapsed_ns = time.perf_counter_ns() - t0
                        timings[kind].append(elapsed_ns)
                finally:
                    if shim is not None:
                        shim.close()

            total_calls = iters * calls_per_iter
            emu_med = statistics.median(timings['emulated'])
            thk_med = statistics.median(timings['thunked'])
            summary.append({
                'suite': 'isolated_unicorn',
                'workload': title,
                'iterations': iters,
                'totalCalls': total_calls,
                'emulatedMedianMs': round(emu_med / 1e6, 3),
                'thunkedMedianMs': round(thk_med / 1e6, 3),
                'emulatedNsPerCall': round(emu_med / total_calls, 2),
                'thunkedNsPerCall': round(thk_med / total_calls, 2),
                'speedup': round(emu_med / thk_med, 2) if thk_med > 0 else 0.0,
                'emulatedRunsMs': [round(x / 1e6, 3) for x in timings['emulated']],
                'thunkedRunsMs': [round(x / 1e6, 3) for x in timings['thunked']],
            })
        return summary


def run_shared_cache_suite(iters: int, repeats: int) -> list[dict]:
    """End-to-end 100k benchmarks against real Apple libswiftCore + libsystem_malloc
    in `dyld_shared_cache_arm64e`, timing strictly the steady-state loops inside `main()`
    via BSD `gettimeofday`:
      1. 100k `allocObject + retain + 2x release + deallocClassInstance` (500k calls)
      2. 100k `dynamicCast + conformsToProtocol + getObjectType + isUniquelyReferenced + release` (500k calls)
    """
    if not CACHE_PATH.exists():
        return []

    from dyld_cache import Cache
    spec = importlib.util.spec_from_file_location('experiment', WSL_DIR / 'arm64-experiment.py')
    experiment = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(experiment)

    swift_core = '/usr/lib/swift/libswiftCore.dylib'
    objc_lib = '/usr/lib/libobjc.A.dylib'
    want_syms = (
        '_swift_allocObject',
        '_swift_deallocClassInstance',
        '_swift_retain',
        '_swift_release',
        '_swift_isUniquelyReferenced_nonNull',
        '_swift_dynamicCast',
        '_swift_conformsToProtocol',
        '_swift_getObjectType',
        '_$sSiN',
        '_$sSQMp',
    )
    with Cache(CACHE_PATH) as cache:
        defs = []
        for sym in want_syms:
            _, rec = cache.resolve(swift_core, sym)
            defs.append(f'#define N{sym.replace("$", "_S_")} {rec["address"]:#x}ULL')
        defines = '\n'.join(defs) + '\n'

    guest_c = defines + rf"""
typedef unsigned long u64;
typedef unsigned int u32;
typedef unsigned short u16;
typedef int i32;

struct ModuleDesc {{ u32 flags; i32 parent; i32 name; }};
struct ClassDesc {{ u32 flags; i32 parent; i32 name; i32 accessFn; i32 fields; i32 superType; u32 neg; u32 pos; u32 numImm; u32 numFields; }};
struct FullClassMeta {{
    void *destroy; void *vwtable;
    u64 isa; u64 superclass; u64 cache0; u64 cache1;
    u64 bits; u32 flags; u32 instanceAddressPt; u32 instanceSize;
    u16 instanceAlignMask; u16 reserved; u32 classSize; u32 classAddressPt;
    u64 description; u64 ivarDestroyer;
}};

__attribute__((naked)) static void bench_destroy(void) {{
    __asm__ volatile(
        "mov x0, x20\n\t"
        "mov x1, #32\n\t"
        "mov x2, #7\n\t"
        "ldr x16, =%c0\n\t"
        "br x16\n\t"
        :: "i"(N_swift_deallocClassInstance)
    );
}}

static const char mod_s[] = "M", par_s[] = "P", ch_s[] = "C";
static struct ModuleDesc mod_d;
static struct ClassDesc par_d, ch_d;
static u64 ro_p[8] = {{0}}, ro_c[8] = {{0}};
static struct FullClassMeta par_m = {{
    .destroy = (void*)bench_destroy, .flags = 2, .instanceSize = 32,
    .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16
}};
static struct FullClassMeta meta = {{
    .destroy = (void*)bench_destroy, .flags = 2, .instanceSize = 32,
    .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16
}};

struct timeval {{ long tv_sec; int tv_usec; int pad; }};
static u64 now_us(void) {{
    struct timeval tv = {{0, 0, 0}};
    register u64 x0 __asm__("x0") = (u64)&tv;
    register u64 x1 __asm__("x1") = 0;
    register u64 x2 __asm__("x2") = 0;
    register u64 x16 __asm__("x16") = 116; /* SYS_gettimeofday */
    __asm__ volatile("svc #0x80" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x16) : "cc", "memory");
    return ((u64)tv.tv_sec) * 1000000ULL + (u64)(unsigned int)tv.tv_usec;
}}

static void write_u64_dec(u64 v) {{
    char buf[32];
    int pos = 31;
    buf[pos--] = '\n';
    if (v == 0) buf[pos--] = '0';
    while (v > 0) {{ buf[pos--] = '0' + (v % 10); v /= 10; }}
    register u64 x0 __asm__("x0") = 1;
    register u64 x1 __asm__("x1") = (u64)(buf + pos + 1);
    register u64 x2 __asm__("x2") = (u64)(31 - pos);
    register u64 x16 __asm__("x16") = 4;
    __asm__ volatile("svc #0x80" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x16) : "cc", "memory");
}}

int main(void) {{
    mod_d.flags = 0; mod_d.name = (i32)((u64)mod_s - (u64)&mod_d.name);
    par_d.flags = 0x50; par_d.parent = (i32)((u64)&mod_d - (u64)&par_d.parent); par_d.name = (i32)((u64)par_s - (u64)&par_d.name);
    ch_d.flags  = 0x50; ch_d.parent  = (i32)((u64)&mod_d - (u64)&ch_d.parent);  ch_d.name  = (i32)((u64)ch_s  - (u64)&ch_d.name);
    par_m.bits = ((u64)ro_p) | 2ULL; par_m.description = (u64)&par_d;
    meta.bits = ((u64)ro_c) | 2ULL; meta.description = (u64)&ch_d; meta.superclass = (u64)&par_m.isa;

    void *(*alloc_fn)(void*, u64, u64) = (void*)N_swift_allocObject;
    void *(*ret_fn)(void*) = (void*)N_swift_retain;
    void (*rel_fn)(void*) = (void*)N_swift_release;
    u32 (*uniq_fn)(void*) = (void*)N_swift_isUniquelyReferenced_nonNull;
    u32 (*cast_fn)(void*, void*, void*, void*, u64) = (void*)N_swift_dynamicCast;
    const void *(*conf_fn)(const void*, const void*) = (void*)N_swift_conformsToProtocol;
    void *(*type_fn)(void*) = (void*)N_swift_getObjectType;
    void *m = &meta.isa;
    void *pm = &par_m.isa;

    /* Warm up cache pages & allocator magazines (500 iters) */
    for (u64 w = 0; w < 500; w++) {{
        void *o = alloc_fn(m, 32, 7);
        o = ret_fn(o);
        rel_fn(o);
        rel_fn(o);
    }}

    /* Workload A: 100k alloc + retain + 2x release + deallocClassInstance (5 calls/iter) */
    u64 t0 = now_us();
    for (u64 i = 0; i < {iters}ULL; i++) {{
        void *o = alloc_fn(m, 32, 7);
        o = ret_fn(o);
        rel_fn(o);
        rel_fn(o);
    }}
    u64 elapsed_arc = now_us() - t0;

    /* Warm up metadata/cast/conformance pages */
    void *live = alloc_fn(m, 32, 7);
    void *src = live, *dst = 0;
    u64 sink = 0;
    for (u64 w = 0; w < 500; w++) {{
        sink += cast_fn(&dst, &src, m, pm, 0);
        rel_fn(dst);
        sink += ((u64)conf_fn((const void*)N__S_sSiN, (const void*)N__S_sSQMp) != 0);
        sink += ((u64)type_fn(live) == (u64)m);
        sink += uniq_fn(live);
    }}

    /* Workload B: 100k dynamicCast + release + conformsToProtocol + getObjectType + isUnique (5 calls/iter) */
    u64 t1 = now_us();
    for (u64 i = 0; i < {iters}ULL; i++) {{
        sink += cast_fn(&dst, &src, m, pm, 0);
        rel_fn(dst);
        sink += ((u64)conf_fn((const void*)N__S_sSiN, (const void*)N__S_sSQMp) != 0);
        sink += ((u64)type_fn(live) == (u64)m);
        sink += uniq_fn(live);
    }}
    u64 elapsed_meta = now_us() - t1;
    rel_fn(live);
    if (sink == 0) return 99;

    write_u64_dec(elapsed_arc);
    write_u64_dec(elapsed_meta);
    return 42;
}}
"""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / 'main.c').write_text(guest_c)
        (root / 'stub.S').write_text('.text\n.globl _stub_unused\n_stub_unused:\n ret\n')
        stub_objc = root / 'objc.dylib'
        stub_swift = root / 'swift.dylib'
        subprocess.run([*CLANG, '-dynamiclib', f'-Wl,-install_name,{objc_lib}', str(root / 'stub.S'), '-o', str(stub_objc)], check=True)
        subprocess.run([*CLANG, '-dynamiclib', f'-Wl,-install_name,{swift_core}', str(root / 'stub.S'), '-o', str(stub_swift)], check=True)
        subprocess.run(
            [*CLANG, '-O2', '-fno-stack-protector', '-Wl,-e,_main', f'-Wl,-needed_library,{stub_objc}', f'-Wl,-needed_library,{stub_swift}', str(root / 'main.c'), '-o', str(root / 'main')],
            check=True,
        )

        timings_arc = {'emulated': [], 'thunked': []}
        timings_meta = {'emulated': [], 'thunked': []}
        old_env = os.environ.get('LUMENWING_SWIFT_SHIM')
        try:
            for label, flag in (('emulated', '0'), ('thunked', '1')):
                os.environ['LUMENWING_SWIFT_SHIM'] = flag
                for _ in range(repeats):
                    res = experiment.run_image(
                        root / 'main',
                        library_root=root,
                        host_bridge=True,
                        shared_cache=str(CACHE_PATH),
                        unsigned_pac=True,
                        native_runtime=True,
                        instructions=10**12,
                        timeout_us=180000000,
                        memory_mb=2048,
                    )
                    if res['exitCode'] != 42:
                        raise RuntimeError(f'Shared-cache benchmark ({label}) failed: {res}')
                    lines = [int(x) for x in res['stdout'].strip().splitlines()[-2:]]
                    timings_arc[label].append(lines[0])
                    timings_meta[label].append(lines[1])
        finally:
            if old_env is None:
                os.environ.pop('LUMENWING_SWIFT_SHIM', None)
            else:
                os.environ['LUMENWING_SWIFT_SHIM'] = old_env

    rows = []
    for title, tdict in (
        ('Real libswiftCore+malloc: 100k alloc+retain+2x release', timings_arc),
        ('Real libswiftCore: 100k cast+conforms+getType+isUnique', timings_meta),
    ):
        total_calls = iters * 5
        emu_med_ns = statistics.median(tdict['emulated']) * 1000.0
        thk_med_ns = statistics.median(tdict['thunked']) * 1000.0
        rows.append({
            'suite': 'dyld_shared_cache_libswiftCore',
            'workload': title,
            'iterations': iters,
            'totalCalls': total_calls,
            'emulatedMedianMs': round(emu_med_ns / 1e6, 3),
            'thunkedMedianMs': round(thk_med_ns / 1e6, 3),
            'emulatedNsPerCall': round(emu_med_ns / total_calls, 2),
            'thunkedNsPerCall': round(thk_med_ns / total_calls, 2),
            'speedup': round(emu_med_ns / thk_med_ns, 2) if thk_med_ns > 0 else 0.0,
            'emulatedRunsMs': [round(x / 1000.0, 3) for x in tdict['emulated']],
            'thunkedRunsMs': [round(x / 1000.0, 3) for x in tdict['thunked']],
        })
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--iters', type=int, default=100_000, help='Iterations per workload (default: 100000)')
    parser.add_argument('--repeats', type=int, default=3, help='Measured repeats per mode (default: 3)')
    parser.add_argument('--skip-shared-cache', action='store_true', help='Skip full dyld_shared_cache_arm64e run')
    parser.add_argument('--json', action='store_true', help='Emit machine-readable JSON')
    args = parser.parse_args()

    results = run_isolated_suite(args.iters, args.repeats)
    if not args.skip_shared_cache:
        results.extend(run_shared_cache_suite(args.iters, args.repeats))

    if args.json:
        print(json.dumps({'benchmarks': results}, indent=2))
        return

    print(f'Swift Runtime Native Thunking Benchmark (iters={args.iters:,}, repeats={args.repeats})')
    print('=' * 108)
    print(f'{"Workload":54s} | {"Emulated (ms)":>13s} | {"Thunked (ms)":>12s} | {"ns/call (E->T)":>16s} | {"Speedup":>7s}')
    print('-' * 108)
    for row in results:
        label = row['workload'][:54]
        ns_pair = f'{row["emulatedNsPerCall"]:.0f} -> {row["thunkedNsPerCall"]:.0f}'
        print(
            f'{label:54s} | {row["emulatedMedianMs"]:13.2f} | {row["thunkedMedianMs"]:12.2f} | '
            f'{ns_pair:>16s} | {row["speedup"]:6.2f}x'
        )
    print('=' * 108)


if __name__ == '__main__':
    main()
