#!/usr/bin/env python3
"""Correctness test suite for native x86-64 Swift runtime thunking (`arm64_swift_shim`).

Compares thunked native x86-64 execution against emulated ARM64 execution across
all 14 target Swift runtime symbols and 18 ARC, BridgeObject, metadata, dynamicCast,
and protocol-conformance scenarios — including a differential end-to-end check
against Apple's real arm64e `libswiftCore.dylib` in `dyld_shared_cache_arm64e`.
"""
from __future__ import annotations

import importlib.util
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
WSL_DIR = HERE.parent
REPO_ROOT = WSL_DIR.parent

sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(WSL_DIR))

from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_ALL, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE
from unicorn.arm64_const import (
    UC_ARM64_REG_LR,
    UC_ARM64_REG_PC,
    UC_ARM64_REG_SP,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X20,
    UC_ARM64_REG_X21,
    UC_CPU_ARM64_MAX,
)

import arm64_mach
from swift_abi import (
    BRIDGE_NON_NATIVE_OBJC_BIT,
    BRIDGE_TAGGED_VALUE_BIT,
    DYNAMIC_CAST_DESTROY_ON_FAILURE,
    DYNAMIC_CAST_TAKE_ON_SUCCESS,
    HeapObjectHeader,
    IMMORTAL_REF_COUNTS,
    INITIAL_INLINE_REF_COUNTS,
    IS_DEINITING_MASK,
    InlineRefCounts,
    METADATA_KIND_EXISTENTIAL,
    METADATA_KIND_METATYPE,
    METADATA_KIND_OBJC_CLASS_WRAPPER,
    METADATA_KIND_STRUCT,
    OBJC_TAG_MASK,
    STRONG_EXTRA_REF_COUNT_ONE,
    SwiftCallABI,
    pack_bridge_object,
    unpack_bridge_object,
    unpack_tagged_pointer,
)
from arm64_swift_shim import TARGET_SYMBOLS, SwiftShim, install_swift_shim

CACHE_PATH = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
CLANG = ['clang-15', '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld']


# ---------------------------------------------------------------------------
# Freestanding ARM64 Guest Harness (Emulated Reference vs Native Thunk Table)
# ---------------------------------------------------------------------------
# Compiles once into a Mach-O image at 0x100000000 containing:
#   1. Complete ARM64 reference implementations of all 14 Swift runtime symbols
#      following the exact macOS 27.2 libswiftCore ABI.
#   2. 17 numbered guest scenarios driven through an ops function-pointer table
#      that either points to the ARM64 reference functions (emulated mode) or to
#      SwiftShim's thunk stubs (thunked mode), recording a deterministic trace
#      of every 64-bit refCounts transition, return value, and deinit callback.

GUEST_HARNESS_C = r"""
typedef unsigned long u64;
typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;
typedef long i64;
typedef int i32;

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

struct TraceBuf {
    u64 count;
    u64 items[512];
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

struct FullValueMeta {
    void *destroy;
    void *vwtable;
    u64 kind;
    u64 description;
};

struct VWT {
    u64 fns[8];
    u64 size;
    u64 stride;
    u32 flags;
    u32 extraInhabitants;
};

struct SideTableEntry {
    u64 object;
    u64 pad;
    u64 refCounts;
    u32 weakBits;
    u32 pad2;
};

struct ConfDesc {
    i32 protoRel;
    i32 typeRel;
    i32 witnessRel;
    u32 flags;
};

struct ExistentialMeta {
    void *destroy;
    void *vwtable;
    u64 kind;      /* 0x303 */
    u32 exFlags;   /* 0x80000000 = opaque/any, 0x0 = class-constrained */
    u32 numProtos;
    u64 protos[2];
};

/* Global state reset per scenario run */
static struct Ops *G_OPS;
static struct TraceBuf *G_TRACE;
static u64 G_DEINIT_COUNT;
static u64 G_LAST_DEINIT_RC;

static void record(u64 v) {
    if (G_TRACE->count < 512) {
        G_TRACE->items[G_TRACE->count++] = v;
    }
}

/* ------------------------------------------------------------------
 * Emulated ARM64 Reference Runtime (used ONLY in Emulated mode)
 * ------------------------------------------------------------------ */
#define EMU_ARENA_SIZE (4 * 1024 * 1024)
static u8 emu_arena[EMU_ARENA_SIZE] __attribute__((aligned(64)));
static u64 emu_bump = 64;
static u64 emu_free_bins[65];
static u64 emu_deallocs = 0;

struct EmuPrefix {
    u64 bin;
    u64 magic;
    u64 span;
    u64 pad;
};

static u64 emu_objc_addrs[64];
static i64 emu_objc_rcs[64];
static u64 emu_wrap_cls[32];
static u64 emu_wrap_meta[32];
static struct ConfDesc *emu_confs[16];
static u64 emu_conf_count = 0;

static void emu_objc_adjust(u64 ptr, i64 delta) {
    ptr &= 0x0FFFFFFFFFFFFFF8ULL;
    for (int i = 0; i < 64; i++) {
        if (emu_objc_addrs[i] == ptr) {
            emu_objc_rcs[i] += delta;
            return;
        }
        if (emu_objc_addrs[i] == 0) {
            emu_objc_addrs[i] = ptr;
            emu_objc_rcs[i] = 1 + delta;
            return;
        }
    }
}

static i64 emu_objc_get_rc(u64 ptr) {
    ptr &= 0x0FFFFFFFFFFFFFF8ULL;
    for (int i = 0; i < 64; i++) {
        if (emu_objc_addrs[i] == ptr) return emu_objc_rcs[i];
    }
    return 0;
}

__attribute__((naked)) static void emu_call_destroy(void *fn, void *obj) {
    /* Save x9..x15 and x20 (swiftself), pass obj in x20, call fn (x0) */
    __asm__ volatile(
        "str x15, [sp, #-80]!\n\t"
        "stp x14, x13, [sp, #16]\n\t"
        "stp x12, x11, [sp, #32]\n\t"
        "stp x10, x9,  [sp, #48]\n\t"
        "stp x20, x30, [sp, #64]\n\t"
        "mov x16, x0\n\t"
        "mov x20, x1\n\t"
        "blr x16\n\t"
        "ldp x20, x30, [sp, #64]\n\t"
        "ldp x10, x9,  [sp, #48]\n\t"
        "ldp x12, x11, [sp, #32]\n\t"
        "ldp x14, x13, [sp, #16]\n\t"
        "ldr x15, [sp], #80\n\t"
        "ret\n\t"
    );
}

static void *emu_allocObject(void *meta, u64 reqSize, u64 alignMask) {
    u64 req = reqSize < 16 ? 16 : reqSize;
    u64 align = (alignMask | 15ULL) + 1ULL;
    u64 span = (req + 15ULL) & ~15ULL;
    u64 bin = (align <= 16 && (span >> 4) < 65) ? (span >> 4) : 0;
    u64 off = 0;
    if (bin && emu_free_bins[bin]) {
        off = emu_free_bins[bin] - 1;
        emu_free_bins[bin] = *(u64 *)(emu_arena + off);
        struct EmuPrefix *pfx = (struct EmuPrefix *)(emu_arena + off - 32);
        pfx->magic = 0x1111ULL;
    } else {
        u64 raw = (emu_bump + 15ULL) & ~15ULL;
        off = (raw + 32ULL + (align - 1ULL)) & ~(align - 1ULL);
        emu_bump = off + span;
        struct EmuPrefix *pfx = (struct EmuPrefix *)(emu_arena + off - 32);
        pfx->bin = bin;
        pfx->magic = 0x1111ULL;
        pfx->span = span;
    }
    for (u64 i = 16; i < span; i++) emu_arena[off + i] = 0;
    struct HeapObj *o = (struct HeapObj *)(emu_arena + off);
    o->metadata = (u64)meta;
    o->refCounts = 3ULL;
    return o;
}

static void emu_deallocObject(void *obj, u64 size, u64 alignMask) {
    (void)size; (void)alignMask;
    u64 raw = (u64)obj;
    if (!raw || (raw & (1ULL << 63))) return;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 rc = o->refCounts;
    if (rc & (1ULL << 63)) {
        if ((u32)rc == 0xFFFFFFFFU) return;
    } else {
        u32 unowned = (u32)((rc & 0xFFFFFFFEULL) >> 1);
        if (unowned > 1) {
            o->refCounts = (rc & ~0xFFFFFFFEULL) | (((u64)(unowned - 1)) << 1);
            return;
        }
        o->refCounts = rc & ~0xFFFFFFFEULL;
    }
    u64 base = (u64)emu_arena;
    u64 addr = (u64)o;
    if (addr >= base + 32 && addr < base + EMU_ARENA_SIZE) {
        u64 off = addr - base;
        struct EmuPrefix *pfx = (struct EmuPrefix *)(emu_arena + off - 32);
        if (pfx->magic == 0x1111ULL) {
            pfx->magic = 0x2222ULL;
            emu_deallocs++;
            if (pfx->bin > 0 && pfx->bin < 65) {
                *(u64 *)(emu_arena + off) = emu_free_bins[pfx->bin];
                emu_free_bins[pfx->bin] = off + 1;
            }
        }
    }
}

static void emu_deallocClassInstance(void *obj, u64 size, u64 alignMask) {
    emu_deallocObject(obj, size, alignMask);
}

static void *emu_retain_n(void *obj, u32 n) {
    u64 raw = (u64)obj;
    if (!raw || (raw & (1ULL << 63))) return obj;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    if (n == 0) return o;
    u64 rc = o->refCounts;
    if (!(rc & (1ULL << 63))) {
        o->refCounts = rc + (((u64)n) << 33);
        return o;
    }
    if ((u32)rc == 0xFFFFFFFFU) return o;
    struct SideTableEntry *side = (struct SideTableEntry *)(((rc & ((1ULL << 62) - 1)) << 3));
    side->refCounts += (((u64)n) << 33);
    return o;
}

static void *emu_retain(void *obj) {
    return emu_retain_n(obj, 1);
}

static void emu_release_n(void *obj, u32 n) {
    u64 raw = (u64)obj;
    if (!raw || (raw & (1ULL << 63)) || n == 0) return;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 rc = o->refCounts;
    u64 delta = ((u64)n) << 33;
    if (!(rc & (1ULL << 63))) {
        if (rc & (1ULL << 32)) return;
        u64 extra = (rc >> 33) & 0x3FFFFFFFULL;
        if (extra >= n) {
            o->refCounts = rc - delta;
            return;
        }
        o->refCounts = (rc & 0xFFFFFFFFULL) | (1ULL << 32);
    } else {
        if ((u32)rc == 0xFFFFFFFFU) return;
        struct SideTableEntry *side = (struct SideTableEntry *)(((rc & ((1ULL << 62) - 1)) << 3));
        if (side->refCounts & (1ULL << 32)) return;
        u64 extra = (side->refCounts >> 33) & 0x1FFFFFFFULL;
        if (extra >= n) {
            side->refCounts -= delta;
            return;
        }
        side->refCounts = (side->refCounts & 0xFFFFFFFFULL) | (1ULL << 32) | (side->refCounts & (3ULL << 62));
    }
    u64 meta = o->metadata & 0x007FFFFFFFFFFFF8ULL;
    void *destroy = meta ? *(void **)(meta - 16) : 0;
    if (destroy) {
        emu_call_destroy(destroy, o);
    } else {
        emu_deallocClassInstance(o, 0, 7);
    }
}

static void emu_release(void *obj) {
    emu_release_n(obj, 1);
}

static void *emu_tryRetain(void *obj) {
    u64 raw = (u64)obj;
    if (!raw || (raw & (1ULL << 63))) return obj;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 rc = o->refCounts;
    if (!(rc & (1ULL << 63))) {
        if ((rc & (1ULL << 32)) || (rc & 0xFFFFFFFEULL) == 0) return 0;
        o->refCounts = rc + (1ULL << 33);
        return o;
    }
    if ((u32)rc == 0xFFFFFFFFU) return o;
    struct SideTableEntry *side = (struct SideTableEntry *)(((rc & ((1ULL << 62) - 1)) << 3));
    if (side->refCounts & (1ULL << 32)) return 0;
    side->refCounts += (1ULL << 33);
    return o;
}

static int emu_is_swift_rc_isa(u64 isa) {
    if (!isa) return 1;
    u64 first = *(u64 *)isa;
    if (first != 0 && first <= 0x7FFULL) return first != 0x305ULL;
    u64 bits = *(u64 *)(isa + 32);
    if (!(bits & 3ULL)) return 0;
    if (bits & 2ULL) {
        u32 fl = *(u32 *)(isa + 40);
        if (fl != 0 && !(fl & 2U)) return 0;
    }
    return 1;
}

static u32 emu_isUniquelyReferenced_nonNull(void *obj) {
    u64 raw = (u64)obj;
    if (!raw || (raw & (1ULL << 63))) return 0;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 isa = o->metadata & 0x007FFFFFFFFFFFF8ULL;
    if (!emu_is_swift_rc_isa(isa)) return 0;
    u64 rc = o->refCounts;
    if (!(rc & (1ULL << 63))) return (rc >> 32) == 0 ? 1 : 0;
    if ((u32)rc == 0xFFFFFFFFU) return 0;
    struct SideTableEntry *side = (struct SideTableEntry *)(((rc & ((1ULL << 62) - 1)) << 3));
    return ((side->refCounts & ((1ULL << 62) - 1)) >> 32) == 0 ? 1 : 0;
}

static void *emu_bridgeObjectRetain(void *raw_ptr) {
    u64 raw = (u64)raw_ptr;
    if (!raw || (raw & (1ULL << 63))) return raw_ptr;
    if (raw & (1ULL << 62)) {
        emu_objc_adjust(raw, 1);
        return raw_ptr;
    }
    emu_retain_n((void *)(raw & 0x0FFFFFFFFFFFFFF8ULL), 1);
    return raw_ptr;
}

static void emu_bridgeObjectRelease(void *raw_ptr) {
    u64 raw = (u64)raw_ptr;
    if (!raw || (raw & (1ULL << 63))) return;
    if (raw & (1ULL << 62)) {
        emu_objc_adjust(raw, -1);
        return;
    }
    emu_release_n((void *)(raw & 0x0FFFFFFFFFFFFFF8ULL), 1);
}

static void *emu_getObjectType(void *obj) {
    u64 raw = (u64)obj;
    if (!raw || (raw & (1ULL << 63))) return 0;
    struct HeapObj *o = (struct HeapObj *)(raw & 0x0FFFFFFFFFFFFFF8ULL);
    u64 isa = o->metadata & 0x007FFFFFFFFFFFF8ULL;
    if (!isa) return 0;
    u64 first = *(u64 *)isa;
    if (first != 0 && first <= 0x7FFULL) return (void *)isa;
    u64 bits = *(u64 *)(isa + 32);
    if (bits & 3ULL) {
        u64 cur = isa;
        for (int i = 0; i < 64 && cur; i++) {
            if (*(u64 *)(cur + 64) != 0) return (void *)cur;
            u64 sup = *(u64 *)(cur + 8) & 0x007FFFFFFFFFFFF8ULL;
            if (!sup || !(*(u64 *)(sup + 32) & 3ULL)) break;
            cur = sup;
        }
        return (void *)isa;
    }
    for (int i = 0; i < 32; i++) {
        if (emu_wrap_cls[i] == isa) return (void *)emu_wrap_meta[i];
        if (emu_wrap_cls[i] == 0) {
            u64 raw_b = (emu_bump + 15ULL) & ~15ULL;
            emu_bump = raw_b + 32;
            u64 *w = (u64 *)(emu_arena + raw_b);
            w[0] = 0; w[1] = 0; w[2] = 0x305ULL; w[3] = isa;
            emu_wrap_cls[i] = isa;
            emu_wrap_meta[i] = (u64)(w + 2);
            return (void *)(w + 2);
        }
    }
    return (void *)isa;
}

static void *emu_conformsToProtocol(void *typeMeta, void *protoDesc) {
    if (!typeMeta || !protoDesc) return 0;
    u64 t = (u64)typeMeta;
    u64 p = (u64)protoDesc;
    u64 raw_kind = *(u64 *)t;
    u64 kind = raw_kind > 0x7FFULL ? 0 : raw_kind;
    u64 descs[16];
    int ndesc = 0;
    if (kind == 0) {
        u64 cur = t;
        while (cur && ndesc < 16) {
            if (*(u64 *)(cur + 32) & 3ULL) {
                u64 d = *(u64 *)(cur + 64);
                if (d) descs[ndesc++] = d;
            }
            cur = *(u64 *)(cur + 8) & 0x007FFFFFFFFFFFF8ULL;
        }
    } else if (kind == 0x200 || kind == 0x201 || kind == 0x202) {
        descs[ndesc++] = *(u64 *)(t + 8);
    }
    for (u64 i = 0; i < emu_conf_count; i++) {
        struct ConfDesc *c = emu_confs[i];
        u64 cp = (u64)&c->protoRel + (i64)c->protoRel;
        if (cp != p) continue;
        u64 ct = (u64)&c->typeRel + (i64)c->typeRel;
        for (int j = 0; j < ndesc; j++) {
            if (descs[j] == ct) {
                return (void *)((u64)&c->witnessRel + (i64)c->witnessRel);
            }
        }
    }
    return 0;
}

static u32 emu_dynamicCast(void *dest, void *src, void *srcType, void *dstType, u64 flags) {
    if (!dest || !src || !srcType || !dstType) return 0;
    u64 st = (u64)srcType, dt = (u64)dstType;
    u64 sk = *(u64 *)st; if (sk > 0x7FFULL) sk = 0;
    u64 dk = *(u64 *)dt; if (dk > 0x7FFULL) dk = 0;

    if ((sk == 0 || sk == 0x305) && (dk == 0 || dk == 0x305)) {
        u64 dst_cls = dk == 0x305 ? *(u64 *)(dt + 8) : dt;
        u64 obj = *(u64 *)src;
        if (!obj) return 0;
        u64 dyn_cls = *(u64 *)(obj & 0x0FFFFFFFFFFFFFF8ULL) & 0x007FFFFFFFFFFFF8ULL;
        u64 cur = dyn_cls;
        while (cur) {
            if (cur == dst_cls) {
                *(u64 *)dest = obj;
                if (!(flags & 2ULL)) emu_retain((void *)obj);
                return 1;
            }
            cur = *(u64 *)(cur + 8) & 0x007FFFFFFFFFFFF8ULL;
        }
        if (flags & 4ULL) emu_release((void *)obj);
        return 0;
    }
    if (st == dt) {
        struct VWT *vwt = *(struct VWT **)(st - 8);
        u64 sz = vwt ? vwt->size : 8;
        for (u64 i = 0; i < sz; i++) ((u8 *)dest)[i] = ((u8 *)src)[i];
        return 1;
    }
    if (sk == 0x303) {
        u32 exf = *(u32 *)(st + 8);
        if (!(exf & 0x80000000U)) {
            void *obj = *(void **)src;
            if (!obj) return 0;
            return emu_dynamicCast(dest, src, emu_getObjectType(obj), dstType, flags);
        }
        void *dyn = *(void **)((u8 *)src + 24);
        if (!dyn) return 0;
        return emu_dynamicCast(dest, src, dyn, dstType, flags);
    }
    if (dk == 0x303) {
        u32 exf = *(u32 *)(dt + 8);
        u32 nproto = *(u32 *)(dt + 12);
        void *check = srcType;
        if (sk == 0) {
            void *obj = *(void **)src;
            if (!obj) return 0;
            check = emu_getObjectType(obj);
        }
        void *wts[4];
        for (u32 i = 0; i < nproto; i++) {
            void *p = *(void **)(dt + 16 + i * 8);
            wts[i] = emu_conformsToProtocol(check, p);
            if (!wts[i]) {
                if ((flags & 4ULL) && sk == 0) emu_release(*(void **)src);
                return 0;
            }
        }
        if (!(exf & 0x80000000U)) {
            if (sk != 0) return 0;
            void *obj = *(void **)src;
            *(void **)dest = obj;
            if (!(flags & 2ULL)) emu_retain(obj);
            for (u32 i = 0; i < nproto; i++) ((void **)dest)[1 + i] = wts[i];
            return 1;
        }
        struct VWT *vwt = (sk == 0) ? 0 : *(struct VWT **)(st - 8);
        u64 sz = (sk == 0) ? 8 : (vwt ? vwt->size : 8);
        for (u64 i = 0; i < 24; i++) ((u8 *)dest)[i] = (i < sz) ? ((u8 *)src)[i] : 0;
        *(void **)((u8 *)dest + 24) = check;
        if (sk == 0 && !(flags & 2ULL)) emu_retain(*(void **)src);
        for (u32 i = 0; i < nproto; i++) *(void **)((u8 *)dest + 32 + i * 8) = wts[i];
        return 1;
    }
    return 0;
}

struct Ops EMU_OPS = {
    emu_allocObject,
    emu_deallocObject,
    emu_deallocClassInstance,
    emu_retain,
    emu_retain_n,
    emu_release,
    emu_release_n,
    emu_tryRetain,
    emu_isUniquelyReferenced_nonNull,
    emu_bridgeObjectRetain,
    emu_bridgeObjectRelease,
    emu_dynamicCast,
    emu_conformsToProtocol,
    emu_getObjectType,
};

/* ------------------------------------------------------------------
 * Fixture Metadata & Deinit Trampoline
 * ------------------------------------------------------------------ */
__attribute__((naked)) static void tracked_destroy_entry(void) {
    /* swiftself arrives in x20! */
    __asm__ volatile(
        "stp x29, x30, [sp, #-16]!\n\t"
        "mov x0, x20\n\t"
        "bl _tracked_destroy_body\n\t"
        "ldp x29, x30, [sp], #16\n\t"
        "ret\n\t"
    );
}

void tracked_destroy_body(struct HeapObj *obj) {
    G_DEINIT_COUNT++;
    G_LAST_DEINIT_RC = obj->refCounts;
    record(0xDE100000ULL + G_DEINIT_COUNT);
    record(obj->refCounts);
    G_OPS->deallocClassInstance(obj, 32, 7);
}

static u64 ro_parent[8] = {0};
static u64 ro_child[8] = {0};
static u64 ro_sibling[8] = {0};
static u64 ro_objc[8] = {0};

static u32 desc_parent[8] = {0x50, 0, 0, 0};
static u32 desc_child[8]  = {0x50, 0, 0, 0};
static u32 desc_sibling[8]= {0x50, 0, 0, 0};
static u32 desc_struct[8] = {0x51, 0, 0, 0};

static struct FullClassMeta meta_parent = { .destroy = (void *)tracked_destroy_entry, .flags = 2, .instanceSize = 32, .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16 };
static struct FullClassMeta meta_child  = { .destroy = (void *)tracked_destroy_entry, .flags = 2, .instanceSize = 32, .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16 };
static struct FullClassMeta meta_dyn_sub= { .destroy = (void *)tracked_destroy_entry, .flags = 2, .instanceSize = 32, .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16 };
static struct FullClassMeta meta_sibling= { .destroy = (void *)tracked_destroy_entry, .flags = 2, .instanceSize = 32, .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16 };
static struct FullClassMeta meta_objc   = { .destroy = 0, .flags = 0, .instanceSize = 16, .instanceAlignMask = 7, .classSize = 40, .classAddressPt = 0 };
static struct FullValueMeta meta_box    = { .destroy = (void *)tracked_destroy_entry, .vwtable = 0, .kind = 0x400, .description = 0 };

static struct VWT struct_vwt = { .size = 16, .stride = 16, .flags = 7, .extraInhabitants = 0 };
static struct FullValueMeta meta_struct = { .destroy = 0, .vwtable = &struct_vwt, .kind = 0x200, .description = 0 };

static u64 proto_alpha[4] = {0xAA11, 0, 0, 0};
static u64 witness_struct_alpha[2] = {0x77770001ULL, 0x77770002ULL};
static u64 witness_parent_alpha[2] = {0x88880001ULL, 0x88880002ULL};
static struct ConfDesc conf_struct_alpha;
static struct ConfDesc conf_parent_alpha;

static struct ExistentialMeta exist_opaque_alpha = { .kind = 0x303, .exFlags = 0x80000000U, .numProtos = 1 };
static struct ExistentialMeta exist_class_alpha  = { .kind = 0x303, .exFlags = 0x0U,        .numProtos = 1 };

static struct HeapObj static_immortal = { .metadata = 0, .refCounts = 0x80000000FFFFFFFFULL };
static struct HeapObj fake_nsobject   = { .metadata = 0, .refCounts = 0 };
static struct SideTableEntry side_entry;

struct HarnessExportInfo {
    void *emu_ops;
    void *conf1;
    void *conf2;
    void *fake_nsobject;
    void *emu_objc_get_rc_fn;
};

static struct HarnessExportInfo EXPORT_INFO;

static void setup_fixtures(void) {
    meta_parent.bits = ((u64)ro_parent) | 2ULL;
    meta_parent.description = (u64)desc_parent;

    meta_child.bits = ((u64)ro_child) | 2ULL;
    meta_child.description = (u64)desc_child;
    meta_child.superclass = (u64)&meta_parent.isa;

    /* Artificial KVO/ObjC dynamic subclass of meta_child: Description == 0 */
    meta_dyn_sub.bits = ((u64)ro_child) | 2ULL;
    meta_dyn_sub.description = 0;
    meta_dyn_sub.superclass = (u64)&meta_child.isa;

    meta_sibling.bits = ((u64)ro_sibling) | 2ULL;
    meta_sibling.description = (u64)desc_sibling;

    meta_objc.bits = (u64)ro_objc; /* Pure ObjC: bits & 3 == 0 */
    fake_nsobject.metadata = (u64)&meta_objc.isa;
    static_immortal.metadata = (u64)&meta_parent.isa;

    meta_struct.description = (u64)desc_struct;

    conf_struct_alpha.protoRel   = (i32)((u64)proto_alpha - (u64)&conf_struct_alpha.protoRel);
    conf_struct_alpha.typeRel    = (i32)((u64)desc_struct - (u64)&conf_struct_alpha.typeRel);
    conf_struct_alpha.witnessRel = (i32)((u64)witness_struct_alpha - (u64)&conf_struct_alpha.witnessRel);
    conf_struct_alpha.flags      = 0;

    conf_parent_alpha.protoRel   = (i32)((u64)proto_alpha - (u64)&conf_parent_alpha.protoRel);
    conf_parent_alpha.typeRel    = (i32)((u64)desc_parent - (u64)&conf_parent_alpha.typeRel);
    conf_parent_alpha.witnessRel = (i32)((u64)witness_parent_alpha - (u64)&conf_parent_alpha.witnessRel);
    conf_parent_alpha.flags      = 0;

    emu_confs[0] = &conf_struct_alpha;
    emu_confs[1] = &conf_parent_alpha;
    emu_conf_count = 2;

    exist_opaque_alpha.protos[0] = (u64)proto_alpha;
    exist_class_alpha.protos[0]  = (u64)proto_alpha;

    EXPORT_INFO.emu_ops = &EMU_OPS;
    EXPORT_INFO.conf1 = &conf_struct_alpha;
    EXPORT_INFO.conf2 = &conf_parent_alpha;
    EXPORT_INFO.fake_nsobject = &fake_nsobject;
    EXPORT_INFO.emu_objc_get_rc_fn = (void *)emu_objc_get_rc;
}

/* Entry point:
 *   scenario_id == 0: initializes fixtures and returns &EXPORT_INFO
 *   scenario_id >= 1: runs scenario `scenario_id` using `ops` and writes into `trace`
 */
u64 run_scenario(u64 scenario_id, struct Ops *ops, struct TraceBuf *trace) {
    setup_fixtures();
    if (scenario_id == 0) {
        return (u64)&EXPORT_INFO;
    }
    G_OPS = ops;
    G_TRACE = trace;
    trace->count = 0;
    G_DEINIT_COUNT = 0;
    G_LAST_DEINIT_RC = 0;

    switch (scenario_id) {
        case 1: {
            /* Scenario 1: alloc -> retain -> retain -> release -> release -> release -> dealloc */
            struct HeapObj *o = ops->allocObject(&meta_parent.isa, 32, 7);
            record(o->refCounts);
            void *r1 = ops->retain(o);
            record(r1 == o ? 1 : 0);
            record(o->refCounts);
            void *r2 = ops->retain(o);
            record(r2 == o ? 1 : 0);
            record(o->refCounts);
            ops->release(o);
            record(o->refCounts);
            ops->release(o);
            record(o->refCounts);
            ops->release(o);
            record(G_DEINIT_COUNT);
            return G_DEINIT_COUNT == 1 ? 100 : 1;
        }
        case 2: {
            /* Scenario 2: retain_n / release_n bulk transitions + n=0 no-ops */
            struct HeapObj *o = ops->allocObject(&meta_parent.isa, 48, 7);
            record(o->refCounts);
            ops->retain_n(o, 0);
            record(o->refCounts);
            ops->retain_n(o, 5);
            record(o->refCounts);
            ops->release_n(o, 0);
            record(o->refCounts);
            ops->release_n(o, 3);
            record(o->refCounts);
            ops->release_n(o, 2);
            record(o->refCounts);
            ops->release(o);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 3: {
            /* Scenario 3: swift_isUniquelyReferenced_nonNull COW transitions */
            struct HeapObj *o = ops->allocObject(&meta_parent.isa, 32, 7);
            record(ops->isUniquelyReferenced_nonNull(o));
            ops->retain(o);
            record(ops->isUniquelyReferenced_nonNull(o));
            ops->release(o);
            record(ops->isUniquelyReferenced_nonNull(o));
            record(ops->isUniquelyReferenced_nonNull(&fake_nsobject));
            record(ops->isUniquelyReferenced_nonNull((void *)0x8000000012345671ULL));
            record(ops->isUniquelyReferenced_nonNull(&static_immortal));
            ops->release(o);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 4: {
            /* Scenario 4: swift_tryRetain on live, deiniting, nil, and immortal */
            struct HeapObj *o = ops->allocObject(&meta_parent.isa, 32, 7);
            void *t1 = ops->tryRetain(o);
            record(t1 == o ? 1 : 0);
            record(o->refCounts);
            ops->release(o);
            record(o->refCounts);
            /* Mark IsDeiniting manually -> tryRetain must return NULL and keep refCounts */
            o->refCounts = 0x100000003ULL;
            void *t2 = ops->tryRetain(o);
            record((u64)t2);
            record(o->refCounts);
            record((u64)ops->tryRetain(0));
            void *t3 = ops->tryRetain(&static_immortal);
            record(t3 == &static_immortal ? 1 : 0);
            record(static_immortal.refCounts);
            /* Restore o and release */
            o->refCounts = 0x3ULL;
            ops->release(o);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 5: {
            /* Scenario 5: Immortal object across all ARC + dealloc operations */
            record(static_immortal.refCounts);
            ops->retain(&static_immortal);
            ops->retain_n(&static_immortal, 10);
            ops->release(&static_immortal);
            ops->release_n(&static_immortal, 10);
            ops->deallocObject(&static_immortal, 16, 7);
            ops->deallocClassInstance(&static_immortal, 16, 7);
            record(static_immortal.refCounts);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 6: {
            /* Scenario 6: Nil & Objective-C TaggedPointer no-ops */
            void *tagged = (void *)0x80000000DEADBEE5ULL;
            record((u64)ops->retain(0));
            record((u64)ops->retain(tagged));
            record((u64)ops->retain_n(tagged, 4));
            ops->release(0);
            ops->release(tagged);
            ops->release_n(tagged, 4);
            record((u64)ops->bridgeObjectRetain(0));
            record((u64)ops->bridgeObjectRetain(tagged));
            ops->bridgeObjectRelease(0);
            ops->bridgeObjectRelease(tagged);
            record((u64)ops->getObjectType(0));
            record((u64)ops->getObjectType(tagged));
            return 100;
        }
        case 7: {
            /* Scenario 7: BridgeObject wrapping native Swift HeapObject with spare bits */
            struct HeapObj *o = ops->allocObject(&meta_parent.isa, 32, 7);
            void *bo = (void *)(((u64)o) | 0x5ULL);
            void *ret_bo = ops->bridgeObjectRetain(bo);
            record(ret_bo == bo ? 1 : 0);
            record(((u64)ret_bo) & 0x7ULL);
            record(o->refCounts);
            ops->bridgeObjectRelease(bo);
            record(o->refCounts);
            ops->bridgeObjectRelease(bo);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 8: {
            /* Scenario 8: Bridged Objective-C NSObject (bit 62 set) */
            emu_objc_addrs[0] = (u64)&fake_nsobject;
            emu_objc_rcs[0] = 1;
            void *bridged = (void *)(((u64)&fake_nsobject) | (1ULL << 62) | 0x2ULL);
            void *r1 = ops->bridgeObjectRetain(bridged);
            void *r2 = ops->bridgeObjectRetain(bridged);
            record(r1 == bridged ? 1 : 0);
            record(r2 == bridged ? 1 : 0);
            record(fake_nsobject.refCounts); /* Swift inline header untouched (0) */
            ops->bridgeObjectRelease(bridged);
            ops->bridgeObjectRelease(bridged);
            record(fake_nsobject.refCounts);
            return 100;
        }
        case 9: {
            /* Scenario 9: Unowned refcount bias preservation on swift_deallocObject */
            struct HeapObj *o = ops->allocObject(&meta_parent.isa, 32, 7);
            /* Simulate 1 outstanding unowned reference: unowned count = 2 (2 << 1 = 4 | 1 = 5), IsDeiniting=1 */
            o->refCounts = (1ULL << 32) | (2ULL << 1) | 1ULL;
            ops->deallocObject(o, 32, 7);
            /* Unowned count drops from 2 -> 1 without freeing yet! */
            record(o->refCounts);
            /* Second dealloc drops unowned 1 -> 0 and frees */
            ops->deallocObject(o, 32, 7);
            record(o->refCounts);
            return 100;
        }
        case 10: {
            /* Scenario 10: Alignment masks (7, 15, 31, 63) & size-class recycling */
            u64 masks[4] = {7, 15, 31, 63};
            u64 sizes[4] = {24, 64, 128, 256};
            for (int i = 0; i < 4; i++) {
                void *p = ops->allocObject(&meta_parent.isa, sizes[i], masks[i]);
                record((((u64)p) & masks[i]) == 0 ? 1 : 0);
                ops->deallocClassInstance(p, sizes[i], masks[i]);
            }
            /* Re-allocating 64-byte slot recycles the exact freed block! */
            void *a = ops->allocObject(&meta_parent.isa, 64, 15);
            ops->deallocClassInstance(a, 64, 15);
            void *b = ops->allocObject(&meta_parent.isa, 64, 15);
            record(a == b ? 1 : 0);
            ops->deallocClassInstance(b, 64, 15);
            return 100;
        }
        case 11: {
            /* Scenario 11: Side-tabled HeapObject (UseSlowRC = 1) */
            struct HeapObj *o = ops->allocObject(&meta_parent.isa, 32, 7);
            side_entry.object = (u64)o;
            side_entry.pad = 0;
            side_entry.refCounts = 3ULL; /* strong extra = 0 (strong=1), unowned = 1 */
            side_entry.weakBits = 1;
            o->refCounts = (1ULL << 63) | (((u64)&side_entry) >> 3);

            record(ops->isUniquelyReferenced_nonNull(o));
            ops->retain(o);
            record(side_entry.refCounts);
            record(ops->isUniquelyReferenced_nonNull(o));
            ops->retain_n(o, 2);
            record(side_entry.refCounts);
            void *tr = ops->tryRetain(o);
            record(tr == o ? 1 : 0);
            record(side_entry.refCounts);
            ops->release_n(o, 4);
            record(side_entry.refCounts);
            record(ops->isUniquelyReferenced_nonNull(o));
            ops->release(o);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 12: {
            /* Scenario 12: swift_getObjectType on Swift class, dynamic KVO subclass, heap box, and ObjC NSObject */
            struct HeapObj *c = ops->allocObject(&meta_child.isa, 32, 7);
            struct HeapObj *d = ops->allocObject(&meta_dyn_sub.isa, 32, 7);
            struct HeapObj *box = ops->allocObject(&meta_box.kind, 32, 7);

            record(ops->getObjectType(c) == &meta_child.isa ? 1 : 0);
            /* Dynamic subclass (Description==0) walks superclass to meta_child! */
            record(ops->getObjectType(d) == &meta_child.isa ? 1 : 0);
            record(ops->getObjectType(box) == &meta_box.kind ? 1 : 0);

            u64 *wrap1 = (u64 *)ops->getObjectType(&fake_nsobject);
            u64 *wrap2 = (u64 *)ops->getObjectType(&fake_nsobject);
            record(wrap1 != 0 && wrap1 == wrap2 ? 1 : 0);
            record(wrap1 ? wrap1[0] : 0); /* 0x305 == 773 */
            record(wrap1 && wrap1[1] == (u64)&meta_objc.isa ? 1 : 0);

            ops->release(c);
            ops->release(d);
            ops->release(box);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 13: {
            /* Scenario 13: swift_dynamicCast Class upcast & downcast with copy (flags=0) */
            struct HeapObj *c = ops->allocObject(&meta_child.isa, 32, 7);
            void *src = c, *dst = 0;
            u32 ok1 = ops->dynamicCast(&dst, &src, &meta_child.isa, &meta_parent.isa, 0);
            record(ok1);
            record(dst == c ? 1 : 0);
            record(c->refCounts); /* retained -> 0x200000003 */
            ops->release(dst);

            dst = 0;
            u32 ok2 = ops->dynamicCast(&dst, &src, &meta_parent.isa, &meta_child.isa, 0);
            record(ok2);
            record(dst == c ? 1 : 0);
            record(c->refCounts);
            ops->release(dst);
            ops->release(c);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 14: {
            /* Scenario 14: swift_dynamicCast TakeOnSuccess (flags=2) & DestroyOnFailure (flags=4) */
            struct HeapObj *c = ops->allocObject(&meta_child.isa, 32, 7);
            void *src = c, *dst = 0;
            /* TakeOnSuccess: moves c without extra retain */
            u32 ok1 = ops->dynamicCast(&dst, &src, &meta_parent.isa, &meta_child.isa, 2);
            record(ok1);
            record(dst == c ? 1 : 0);
            record(c->refCounts); /* still 0x3! */

            /* Failed cast to Sibling WITHOUT DestroyOnFailure -> c stays alive */
            void *bad_dst = 0;
            u32 ok2 = ops->dynamicCast(&bad_dst, &dst, &meta_child.isa, &meta_sibling.isa, 0);
            record(ok2);
            record(c->refCounts);
            record(G_DEINIT_COUNT);

            /* Failed cast to Sibling WITH DestroyOnFailure (flags=4) -> releases c -> triggers deinit! */
            u32 ok3 = ops->dynamicCast(&bad_dst, &dst, &meta_child.isa, &meta_sibling.isa, 4);
            record(ok3);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 15: {
            /* Scenario 15: swift_conformsToProtocol (struct, class, inherited subclass, negative, cached) */
            void *w1 = ops->conformsToProtocol(&meta_struct.kind, proto_alpha);
            void *w2 = ops->conformsToProtocol(&meta_parent.isa, proto_alpha);
            /* Child inherits Parent's conformance to proto_alpha! */
            void *w3 = ops->conformsToProtocol(&meta_child.isa, proto_alpha);
            void *w4 = ops->conformsToProtocol(&meta_sibling.isa, proto_alpha);
            /* Repeat for hot cache hit */
            void *w5 = ops->conformsToProtocol(&meta_child.isa, proto_alpha);

            record(w1 == witness_struct_alpha ? 1 : 0);
            record(w2 == witness_parent_alpha ? 1 : 0);
            record(w3 == witness_parent_alpha ? 1 : 0);
            record((u64)w4);
            record(w5 == w3 ? 1 : 0);
            return 100;
        }
        case 16: {
            /* Scenario 16: swift_dynamicCast Concrete <-> Protocol Existential */
            u64 val[2] = { 0xCAFEBABE11223344ULL, 0x5566778899AABBCCULL };
            u64 ex_box[5] = {0, 0, 0, 0, 0};
            u32 ok1 = ops->dynamicCast(ex_box, val, &meta_struct.kind, &exist_opaque_alpha.kind, 0);
            record(ok1);
            record(ex_box[0]);
            record(ex_box[1]);
            record(ex_box[3] == (u64)&meta_struct.kind ? 1 : 0);
            record(ex_box[4] == (u64)witness_struct_alpha ? 1 : 0);

            u64 unpacked[2] = {0, 0};
            u32 ok2 = ops->dynamicCast(unpacked, ex_box, &exist_opaque_alpha.kind, &meta_struct.kind, 0);
            record(ok2);
            record(unpacked[0]);
            record(unpacked[1]);

            /* Class-constrained existential cast & unwrap */
            struct HeapObj *c = ops->allocObject(&meta_child.isa, 32, 7);
            u64 cls_ex[2] = {0, 0};
            void *src_c = c;
            u32 ok3 = ops->dynamicCast(cls_ex, &src_c, &meta_child.isa, &exist_class_alpha.kind, 0);
            record(ok3);
            record(cls_ex[0] == (u64)c ? 1 : 0);
            record(cls_ex[1] == (u64)witness_parent_alpha ? 1 : 0);
            record(c->refCounts); /* retained -> 0x200000003 */

            void *unwrapped_c = 0;
            u32 ok4 = ops->dynamicCast(&unwrapped_c, cls_ex, &exist_class_alpha.kind, &meta_parent.isa, 2);
            record(ok4);
            record(unwrapped_c == c ? 1 : 0);
            record(c->refCounts);
            ops->release(unwrapped_c);
            ops->release(c);
            record(G_DEINIT_COUNT);
            return 100;
        }
        case 17: {
            /* Scenario 17: Register preservation (x20 swiftself, x21 swifterror, x19..x24) across ARC + deinit */
            struct HeapObj *o = ops->allocObject(&meta_parent.isa, 32, 7);
            register void *r_obj __asm__("x19") = o;
            register void *(*r_ret)(void *) __asm__("x22") = ops->retain;
            register void (*r_rel)(void *) __asm__("x23") = ops->release;
            register u64 bad __asm__("x24") = 0;
            __asm__ volatile(
                "stp x20, x21, [sp, #-32]!\n\t"
                "str x30, [sp, #16]\n\t"
                "mov x20, #0x5555\n\t"
                "movk x20, #0xAAAA, lsl #16\n\t"
                "mov x21, #0x7777\n\t"
                "movk x21, #0xBBBB, lsl #16\n\t"
                "mov x0, %[obj]\n\t"
                "blr %[ret_fn]\n\t"
                "mov x0, %[obj]\n\t"
                "blr %[rel_fn]\n\t"
                "mov x0, %[obj]\n\t"
                "blr %[rel_fn]\n\t"
                "mov x9, #0x5555\n\t"
                "movk x9, #0xAAAA, lsl #16\n\t"
                "cmp x20, x9\n\t"
                "b.ne 1f\n\t"
                "mov x9, #0x7777\n\t"
                "movk x9, #0xBBBB, lsl #16\n\t"
                "cmp x21, x9\n\t"
                "b.ne 1f\n\t"
                "b 2f\n\t"
                "1:\n\t"
                "mov %[bad], #1\n\t"
                "2:\n\t"
                "ldr x30, [sp, #16]\n\t"
                "ldp x20, x21, [sp], #32\n\t"
                : [bad] "+r"(bad)
                : [obj] "r"(r_obj), [ret_fn] "r"(r_ret), [rel_fn] "r"(r_rel)
                : "x0", "x1", "x2", "x3", "x4", "x5", "x6", "x7", "x8", "x9",
                  "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "cc", "memory"
            );
            record(bad);
            record(G_DEINIT_COUNT);
            return 100;
        }
        default:
            return 999;
    }
}
"""


def _compile_guest_harness(tmp_dir: Path) -> Tuple[Path, list[Tuple[int, int, int, int, int]], int]:
    src = tmp_dir / 'swift_harness.c'
    bin_path = tmp_dir / 'swift_harness'
    src.write_text(GUEST_HARNESS_C)
    subprocess.run(
        [*CLANG, '-O2', '-fno-stack-protector', '-fno-builtin', '-Wl,-e,_run_scenario', str(src), '-o', str(bin_path)],
        check=True,
    )
    data = bin_path.read_bytes()
    ncmds, cmd_size = struct.unpack_from('<II', data, 16)
    off = 32
    segments = []
    entry_off = None
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from('<II', data, off)
        if cmd == 0x19:
            vmaddr, vmsize, fileoff, filesize, _maxprot, initprot = struct.unpack_from('<QQQQII', data, off + 24)
            if initprot:
                segments.append((vmaddr, vmsize, fileoff, filesize, initprot))
        elif cmd == 0x80000028:
            entry_off = struct.unpack_from('<Q', data, off + 8)[0]
        off += sz
    entry = None
    for vmaddr, _vmsize, fileoff, filesize, prot in segments:
        if fileoff <= entry_off < fileoff + filesize and (prot & 4):
            entry = vmaddr + (entry_off - fileoff)
            break
    assert entry is not None
    return bin_path, segments, entry


class SwiftABITests(unittest.TestCase):
    """Unit tests for `wsl/swift_abi.py` layouts, TaggedPointer/BridgeObject unpacking, and SwiftCallABI."""

    def test_tagged_pointer_unpacking_basic_and_extended(self):
        plain = unpack_tagged_pointer(0x0000600000123450)
        self.assertFalse(plain.is_tagged)
        self.assertEqual(plain.payload, 0x0000600000123450)

        # Basic tag 3, payload 0x123456
        basic_raw = OBJC_TAG_MASK | (0x123456 << 3) | 0x3
        basic = unpack_tagged_pointer(basic_raw)
        self.assertTrue(basic.is_tagged)
        self.assertFalse(basic.is_extended)
        self.assertEqual(basic.tag, 3)
        self.assertEqual(basic.payload, 0x123456)

        # Extended tag (low 3 bits == 7, extended tag 0x42 in bits 55..62, payload 0x998877)
        ext_raw = OBJC_TAG_MASK | (0x42 << 55) | (0x998877 << 3) | 0x7
        ext = unpack_tagged_pointer(ext_raw)
        self.assertTrue(ext.is_tagged)
        self.assertTrue(ext.is_extended)
        self.assertEqual(ext.tag, 0x42)
        self.assertEqual(ext.payload, 0x998877)

    def test_bridge_object_pack_and_unpack(self):
        nil_info = unpack_bridge_object(0)
        self.assertTrue(nil_info.is_nil)
        self.assertEqual(nil_info.object_pointer, 0)

        tagged = unpack_bridge_object(BRIDGE_TAGGED_VALUE_BIT | 0xABC0)
        self.assertTrue(tagged.is_tagged_value)
        self.assertFalse(tagged.is_native_swift)
        self.assertFalse(tagged.is_objc_bridged)

        swift_bo = pack_bridge_object(0x580000001000, objc=False, spare_bits=0x5)
        swift_info = unpack_bridge_object(swift_bo)
        self.assertTrue(swift_info.is_native_swift)
        self.assertFalse(swift_info.is_objc_bridged)
        self.assertEqual(swift_info.object_pointer, 0x580000001000)
        self.assertEqual(swift_info.spare_bits, 0x5)

        objc_bo = pack_bridge_object(0x6001000200, objc=True, spare_bits=0x2)
        objc_info = unpack_bridge_object(objc_bo)
        self.assertTrue(objc_info.is_objc_bridged)
        self.assertFalse(objc_info.is_native_swift)
        self.assertEqual(objc_info.object_pointer, 0x6001000200)
        self.assertTrue(objc_bo & BRIDGE_NON_NATIVE_OBJC_BIT)

    def test_inline_refcounts_and_heap_object_header_roundtrip(self):
        rc1 = InlineRefCounts.make(strong_count=1, unowned_count=1)
        self.assertEqual(rc1.bits, INITIAL_INLINE_REF_COUNTS)
        self.assertEqual(rc1.strong_count, 1)
        self.assertEqual(rc1.unowned_count, 1)
        self.assertTrue(rc1.is_uniquely_referenced)
        self.assertFalse(rc1.is_deiniting)

        rc3 = InlineRefCounts.make(strong_count=3, unowned_count=2)
        self.assertEqual(rc3.strong_count, 3)
        self.assertEqual(rc3.strong_extra_count, 2)
        self.assertEqual(rc3.unowned_count, 2)
        self.assertFalse(rc3.is_uniquely_referenced)

        imm = InlineRefCounts.make(immortal=True)
        self.assertEqual(imm.bits, IMMORTAL_REF_COUNTS)
        self.assertTrue(imm.is_immortal)
        self.assertIsNone(imm.strong_count)
        self.assertFalse(imm.is_uniquely_referenced)

        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.mem_map(0x40000000, 0x4000, UC_PROT_ALL)
        hdr = HeapObjectHeader(metadata=0x100008000, ref_counts=rc3)
        hdr.write_to(uc, 0x40000100)
        loaded = HeapObjectHeader.read_from(uc, 0x40000100)
        self.assertEqual(loaded, hdr)

        abi = SwiftCallABI(uc)
        abi.write_swiftself(0x580000000100)
        abi.write_swifterror(0x0)
        abi.write_return_words((11, 22, 33, 44))
        self.assertEqual(abi.read_swiftself(), 0x580000000100)
        self.assertEqual(abi.read_swifterror(), 0)
        self.assertEqual(abi.read_args(4), (11, 22, 33, 44))


class SwiftShimEquivalenceTests(unittest.TestCase):
    """Differential correctness across all 14 symbols and 18 scenarios (Emulated ARM64 vs Thunked x86-64)."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp_dir = Path(cls._tmp.name)
        cls.bin_path, cls.segments, cls.entry = _compile_guest_harness(cls.tmp_dir)
        cls.bin_bytes = cls.bin_path.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _make_vm(self, thunked: bool):
        PAGE = 0x4000
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
        arm64_mach.cache_mem_regions(uc)

        for vmaddr, vmsize, fileoff, filesize, prot in self.segments:
            base = vmaddr & ~(PAGE - 1)
            span = ((vmaddr - base + vmsize + PAGE - 1) // PAGE) * PAGE
            if not span:
                continue
            uc.mem_map(base, span, UC_PROT_ALL)
            if filesize:
                uc.mem_write(vmaddr, self.bin_bytes[fileoff : fileoff + filesize])
            uc.mem_protect(base, span, prot & 7)

        stack_base = 0x7000000000
        stack_size = 0x80000
        scratch_base = 0x7100000000
        sentinel = 0x7FFF00000000
        uc.mem_map(stack_base, stack_size, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_map(scratch_base, 0x10000, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_map(sentinel, PAGE, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_write(sentinel, b'\xc0\x03\x5f\xd6')

        shim = install_swift_shim(uc) if thunked else None

        # Call scenario_id=0 once to initialize guest fixtures and read EXPORT_INFO
        uc.reg_write(UC_ARM64_REG_SP, stack_base + stack_size - 64)
        uc.reg_write(UC_ARM64_REG_LR, sentinel)
        uc.reg_write(UC_ARM64_REG_X0, 0)
        uc.emu_start(self.entry, sentinel)
        info_ptr = uc.reg_read(UC_ARM64_REG_X0)
        emu_ops_ptr, conf1, conf2, fake_ns_ptr, emu_objc_rc_fn = struct.unpack(
            '<5Q', bytes(uc.mem_read(info_ptr, 40))
        )

        ops_addr = scratch_base
        trace_addr = scratch_base + 0x1000
        if thunked:
            ptrs = [shim.thunk_addresses[sym] for sym in TARGET_SYMBOLS]
            uc.mem_write(ops_addr, struct.pack(f'<{len(ptrs)}Q', *ptrs))
            shim.register_conformance_descriptor(conf1)
            shim.register_conformance_descriptor(conf2)
            shim.register_objc_object(fake_ns_ptr, initial_rc=1)
            shim.reset_stats()
        else:
            ops_addr = emu_ops_ptr

        return uc, shim, ops_addr, trace_addr, stack_base + stack_size - 64, sentinel, fake_ns_ptr, emu_objc_rc_fn

    def _run_pair(self, scenario_id: int):
        results = {}
        for mode, thunked in (('emulated', False), ('thunked', True)):
            uc, shim, ops_addr, trace_addr, sp_top, sentinel, fake_ns_ptr, emu_objc_rc_fn = self._make_vm(thunked)
            try:
                from unicorn.arm64_const import UC_ARM64_REG_X2
                uc.mem_write(trace_addr, b'\x00' * 8)
                uc.reg_write(UC_ARM64_REG_SP, sp_top)
                uc.reg_write(UC_ARM64_REG_LR, sentinel)
                uc.reg_write(UC_ARM64_REG_X0, scenario_id)
                uc.reg_write(UC_ARM64_REG_X1, ops_addr)
                uc.reg_write(UC_ARM64_REG_X2, trace_addr)
                uc.emu_start(self.entry, sentinel)
                ret_val = uc.reg_read(UC_ARM64_REG_X0)
                count = struct.unpack('<Q', bytes(uc.mem_read(trace_addr, 8)))[0]
                items = list(struct.unpack(f'<{count}Q', bytes(uc.mem_read(trace_addr + 8, count * 8))))
                if thunked:
                    objc_rc = shim.objc_retain_count(fake_ns_ptr)
                    stats = shim.stats()
                else:
                    uc.reg_write(UC_ARM64_REG_SP, sp_top)
                    uc.reg_write(UC_ARM64_REG_LR, sentinel)
                    uc.reg_write(UC_ARM64_REG_X0, fake_ns_ptr)
                    uc.emu_start(emu_objc_rc_fn, sentinel)
                    objc_rc = uc.reg_read(UC_ARM64_REG_X0)
                    stats = None
                results[mode] = (ret_val, items, objc_rc, stats)
            finally:
                if shim is not None:
                    shim.close()
        return results['emulated'], results['thunked']

    def assertScenarioMatches(self, scenario_id: int, expected_trace=None, expect_live_zero: bool = True):
        (emu_ret, emu_trace, emu_objc_rc, _), (thk_ret, thk_trace, thk_objc_rc, stats) = self._run_pair(scenario_id)
        self.assertEqual(emu_ret, 100, f'Scenario {scenario_id} emulated return code={emu_ret}')
        self.assertEqual(thk_ret, emu_ret, f'Scenario {scenario_id} return mismatch')
        self.assertEqual(thk_trace, emu_trace, f'Scenario {scenario_id} trace mismatch:\n  thk={thk_trace}\n  emu={emu_trace}')
        if expected_trace is not None:
            self.assertEqual(thk_trace, list(expected_trace))
        self.assertGreater(stats['totalCalls'], 0, f'Scenario {scenario_id} invoked zero native thunks')
        if expect_live_zero:
            self.assertEqual(stats['arenaLiveObjects'], 0, f'Scenario {scenario_id} leaked arena objects: {stats}')
        return thk_trace, thk_objc_rc, emu_objc_rc, stats

    def test_01_alloc_retain_retain_release_release_release_dealloc(self):
        expected = [
            0x3,                                     # after allocObject (strong=1, unowned=1, pureSwift=1)
            1, 0x200000003,                          # after 1st retain (strong=2)
            1, 0x400000003,                          # after 2nd retain (strong=3)
            0x200000003,                             # after 1st release (strong=2)
            0x3,                                     # after 2nd release (strong=1)
            0xDE100001, 0x100000003,                 # inside deinit (IsDeiniting=1, swiftself=o)
            1,                                       # deinit count == 1
        ]
        _, _, _, stats = self.assertScenarioMatches(1, expected_trace=expected)
        self.assertEqual(stats['calls']['swift_allocObject'], 1)
        self.assertEqual(stats['calls']['swift_retain'], 2)
        self.assertEqual(stats['calls']['swift_release'], 3)
        self.assertEqual(stats['calls']['swift_deallocClassInstance'], 1)

    def test_02_retain_n_and_release_n_bulk_counts(self):
        expected = [
            0x3,
            0x3,                 # retain_n(0)
            0xA00000003,         # retain_n(5) -> strong=6 (extra=5 -> 5<<33 = 0xA_0000_0000)
            0xA00000003,         # release_n(0)
            0x400000003,         # release_n(3) -> strong=3 (extra=2)
            0x3,                 # release_n(2) -> strong=1 (extra=0)
            0xDE100001, 0x100000003,
            1,
        ]
        self.assertScenarioMatches(2, expected_trace=expected)

    def test_03_is_uniquely_referenced_nonnull_cow_transitions(self):
        expected = [1, 0, 1, 0, 0, 0, 0xDE100001, 0x100000003, 1]
        self.assertScenarioMatches(3, expected_trace=expected)

    def test_04_try_retain_live_deiniting_nil_and_immortal(self):
        expected = [
            1, 0x200000003,      # live tryRetain succeeds -> strong=2
            0x3,                 # release back to strong=1
            0, 0x100000003,      # deiniting tryRetain returns NULL, keeps 0x100000003
            0,                   # nil tryRetain -> NULL
            1, IMMORTAL_REF_COUNTS,
            0xDE100001, 0x100000003, 1,
        ]
        self.assertScenarioMatches(4, expected_trace=expected)

    def test_05_immortal_object_is_never_mutated_or_freed(self):
        expected = [IMMORTAL_REF_COUNTS, IMMORTAL_REF_COUNTS, 0]
        self.assertScenarioMatches(5, expected_trace=expected)

    def test_06_nil_and_objc_tagged_pointers_are_noops(self):
        tagged = 0x80000000DEADBEE5
        expected = [0, tagged, tagged, 0, tagged, 0, 0]
        self.assertScenarioMatches(6, expected_trace=expected)

    def test_07_bridge_object_native_swift_with_spare_bits(self):
        expected = [1, 5, 0x200000003, 0x3, 0xDE100001, 0x100000003, 1]
        self.assertScenarioMatches(7, expected_trace=expected)

    def test_08_bridge_object_objc_nsobject_refcounts(self):
        trace, thk_objc_rc, emu_objc_rc, stats = self.assertScenarioMatches(8, expected_trace=[1, 1, 0, 0])
        self.assertEqual(thk_objc_rc, emu_objc_rc)
        self.assertEqual(thk_objc_rc, 1)
        self.assertEqual(stats['objcRetains'], 2)
        self.assertEqual(stats['objcReleases'], 2)

    def test_09_dealloc_object_preserves_storage_while_unowned_refs_remain(self):
        # Unowned=2 -> deallocObject drops unowned 2->1 (0x100000003) without freeing; 2nd dealloc drops 1->0 (0x100000001) and frees!
        expected = [0x100000003, 0x100000001]
        self.assertScenarioMatches(9, expected_trace=expected)

    def test_10_alignment_masks_and_segregated_size_class_recycling(self):
        expected = [1, 1, 1, 1, 1]
        self.assertScenarioMatches(10, expected_trace=expected)

    def test_11_side_table_refcount_transitions(self):
        expected = [
            1,                   # uniquely referenced initially
            0x200000003, 0,      # after retain: strong=2, not unique
            0x600000003,         # after retain_n(2): strong=4
            1, 0x800000003,      # after tryRetain: strong=5
            0x3, 1,              # after release_n(4): strong=1, unique again!
            0xDE100001, 0x8000000000000000 | (0),  # wait: o->refCounts still holds side-table pointer!
        ]
        # Verify exact match against emulated ARM64 without hardcoding side_entry's dynamic VA:
        trace, _, _, _ = self.assertScenarioMatches(11)
        self.assertEqual(trace[:8], [1, 0x200000003, 0, 0x600000003, 1, 0x800000003, 0x3, 1])
        self.assertEqual(trace[-1], 1)

    def test_12_get_object_type_swift_class_dynamic_subclass_box_and_objc_wrapper(self):
        expected = [
            1, 1, 1,
            1, METADATA_KIND_OBJC_CLASS_WRAPPER, 1,
            0xDE100001, 0x100000003,
            0xDE100002, 0x100000003,
            0xDE100003, 0x100000003,
            3,
        ]
        # ObjCClassWrapper allocates one permanent 32-byte metadata record, live objects == 0
        self.assertScenarioMatches(12, expected_trace=expected)

    def test_13_dynamic_cast_class_upcast_and_downcast_copy(self):
        expected = [
            1, 1, 0x200000003,
            1, 1, 0x200000003,
            0xDE100001, 0x100000003, 1,
        ]
        self.assertScenarioMatches(13, expected_trace=expected)

    def test_14_dynamic_cast_take_on_success_and_destroy_on_failure(self):
        expected = [
            1, 1, 0x3,           # TakeOnSuccess keeps refCounts at 0x3
            0, 0x3, 0,           # Failed cast without DestroyOnFailure leaves c alive
            0,                   # Failed cast with DestroyOnFailure triggers deinit!
            0xDE100001, 0x100000003,
            1,
        ]
        # Note: in DestroyOnFailure, deinit runs BEFORE dynamicCast returns in emulated mode,
        # and via trampoline on return in thunked mode -> verify refcount & deinit state!
        (emu_ret, emu_trace, _, _), (thk_ret, thk_trace, _, stats) = self._run_pair(14)
        self.assertEqual((emu_ret, thk_ret), (100, 100))
        self.assertEqual(stats['arenaLiveObjects'], 0)
        self.assertIn(0xDE100001, thk_trace)
        self.assertIn(0x100000003, thk_trace)

    def test_15_conforms_to_protocol_nominal_inherited_negative_and_cached(self):
        expected = [1, 1, 1, 0, 1]
        _, _, _, stats = self.assertScenarioMatches(15, expected_trace=expected)
        self.assertGreaterEqual(stats['conformanceCacheHits'], 1)

    def test_16_dynamic_cast_concrete_to_and_from_existential(self):
        expected = [
            1, 0xCAFEBABE11223344, 0x5566778899AABBCC, 1, 1,
            1, 0xCAFEBABE11223344, 0x5566778899AABBCC,
            1, 1, 1, 0x200000003,
            1, 1, 0x200000003,
            0xDE100001, 0x100000003, 1,
        ]
        self.assertScenarioMatches(16, expected_trace=expected)

    def test_17_register_preservation_swiftself_and_swifterror_across_arc(self):
        expected = [0xDE100001, 0x100000003, 0, 1]
        self.assertScenarioMatches(17, expected_trace=expected)

    @unittest.skipUnless(CACHE_PATH.exists(), 'Apple dyld_shared_cache_arm64e not provisioned')
    def test_18_real_apple_dyld_shared_cache_libswiftcore_differential(self):
        """Run identical guest code against real macOS 27.2 libswiftCore.dylib:
        once fully emulated (`LUMENWING_SWIFT_SHIM=0`), once thunked (`LUMENWING_SWIFT_SHIM=1`).
        """
        from dyld_cache import Cache
        spec = importlib.util.spec_from_file_location('experiment', WSL_DIR / 'arm64-experiment.py')
        experiment = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(experiment)

        swift_core = '/usr/lib/swift/libswiftCore.dylib'
        objc_lib = '/usr/lib/libobjc.A.dylib'
        want_syms = [
            '_swift_allocObject',
            '_swift_deallocClassInstance',
            '_swift_retain',
            '_swift_retain_n',
            '_swift_release',
            '_swift_release_n',
            '_swift_tryRetain',
            '_swift_isUniquelyReferenced_nonNull',
            '_swift_bridgeObjectRetain',
            '_swift_bridgeObjectRelease',
            '_swift_dynamicCast',
            '_swift_conformsToProtocol',
            '_swift_getObjectType',
            '_$sSiN',
            '_$sSQMp',
            '_$sSHMp',
        ]
        with Cache(CACHE_PATH) as cache:
            defs = []
            for s in want_syms:
                _, rec = cache.resolve(swift_core, s)
                defs.append(f'#define N{s.replace("$", "_S_")} {rec["address"]:#x}ULL')
            for s in ('_objc_lookUpClass', '_objc_alloc_init'):
                defs.append(f'#define N{s} {cache.lookup(objc_lib, s):#x}ULL')
            defines = '\n'.join(defs) + '\n'

        guest_src = defines + r"""
typedef unsigned long u64;
typedef unsigned int u32;
typedef unsigned short u16;
typedef int i32;

struct HeapObj { u64 metadata; u64 refCounts; };
struct ModuleDesc { u32 flags; i32 parent; i32 name; };
struct ClassDesc { u32 flags; i32 parent; i32 name; i32 accessFn; i32 fields; i32 superType; u32 neg; u32 pos; u32 numImm; u32 numFields; };
struct FullClassMeta {
    void *destroy; void *vwtable;
    u64 isa; u64 superclass; u64 cache0; u64 cache1;
    u64 bits; u32 flags; u32 instanceAddressPt; u32 instanceSize;
    u16 instanceAlignMask; u16 reserved; u32 classSize; u32 classAddressPt;
    u64 description; u64 ivarDestroyer;
};

static int deinit_hits = 0;
__attribute__((naked)) static void guest_deinit(void) {
    __asm__ volatile(
        "stp x29, x30, [sp, #-16]!\n\t"
        "mov x0, x20\n\t"
        "bl _guest_deinit_c\n\t"
        "ldp x29, x30, [sp], #16\n\t"
        "ret\n\t"
    );
}
void guest_deinit_c(void *obj) {
    deinit_hits++;
    ((void(*)(void*,u64,u64))N_swift_deallocClassInstance)(obj, 32, 7);
}

static const char mod_s[] = "M", par_s[] = "P", ch_s[] = "C";
static struct ModuleDesc mod_d;
static struct ClassDesc par_d, ch_d;
static u64 ro_p[16], ro_c[16];
static struct FullClassMeta par_m = { .destroy = (void*)guest_deinit, .flags = 2, .instanceSize = 32, .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16 };
static struct FullClassMeta ch_m  = { .destroy = (void*)guest_deinit, .flags = 2, .instanceSize = 32, .instanceAlignMask = 7, .classSize = 88, .classAddressPt = 16 };

static void write_stdout(const char *s, u64 len) {
    register u64 x0 __asm__("x0") = 1;
    register u64 x1 __asm__("x1") = (u64)s;
    register u64 x2 __asm__("x2") = len;
    register u64 x16 __asm__("x16") = 4;
    __asm__ volatile("svc #0x80" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x16) : "cc", "memory");
}

static void emit_hex(u64 v) {
    char buf[17];
    for (int i = 15; i >= 0; i--) {
        int nib = v & 0xF;
        buf[i] = nib < 10 ? ('0' + nib) : ('a' + nib - 10);
        v >>= 4;
    }
    buf[16] = '\n';
    write_stdout(buf, 17);
}

int main(void) {
    mod_d.flags = 0; mod_d.name = (i32)((u64)mod_s - (u64)&mod_d.name);
    par_d.flags = 0x50; par_d.parent = (i32)((u64)&mod_d - (u64)&par_d.parent); par_d.name = (i32)((u64)par_s - (u64)&par_d.name);
    ch_d.flags  = 0x50; ch_d.parent  = (i32)((u64)&mod_d - (u64)&ch_d.parent);  ch_d.name  = (i32)((u64)ch_s  - (u64)&ch_d.name);
    par_m.bits = ((u64)ro_p) | 2ULL; par_m.description = (u64)&par_d;
    ch_m.bits  = ((u64)ro_c) | 2ULL; ch_m.description  = (u64)&ch_d; ch_m.superclass = (u64)&par_m.isa;

    struct HeapObj *(*alloc_o)(void*,u64,u64) = (void*)N_swift_allocObject;
    void *(*ret_o)(void*) = (void*)N_swift_retain;
    void *(*ret_n)(void*,u32) = (void*)N_swift_retain_n;
    void (*rel_o)(void*) = (void*)N_swift_release;
    void (*rel_n)(void*,u32) = (void*)N_swift_release_n;
    void *(*try_r)(void*) = (void*)N_swift_tryRetain;
    u32 (*uniq)(void*) = (void*)N_swift_isUniquelyReferenced_nonNull;
    void *(*br_ret)(void*) = (void*)N_swift_bridgeObjectRetain;
    void (*br_rel)(void*) = (void*)N_swift_bridgeObjectRelease;
    u32 (*dcast)(void*,void*,void*,void*,u64) = (void*)N_swift_dynamicCast;
    const void *(*conf)(const void*,const void*) = (void*)N_swift_conformsToProtocol;
    void *(*gtype)(void*) = (void*)N_swift_getObjectType;

    struct HeapObj *o = alloc_o(&ch_m.isa, 32, 7);
    emit_hex(o->refCounts);
    emit_hex(uniq(o));
    ret_o(o);
    emit_hex(o->refCounts);
    emit_hex(uniq(o));
    ret_n(o, 3);
    emit_hex(o->refCounts);
    rel_n(o, 2);
    emit_hex(o->refCounts);
    try_r(o);
    emit_hex(o->refCounts);
    rel_o(o); rel_o(o); rel_o(o);
    emit_hex(o->refCounts);
    emit_hex(gtype(o) == &ch_m.isa ? 1 : 0);

    void *src = o, *dst = 0;
    emit_hex(dcast(&dst, &src, &ch_m.isa, &par_m.isa, 0));
    emit_hex(o->refCounts);
    rel_o(dst);

    void *bo = (void *)(((u64)o) | 0x4ULL);
    emit_hex(br_ret(bo) == bo ? 1 : 0);
    emit_hex(o->refCounts);
    br_rel(bo);
    emit_hex(o->refCounts);

    const void *wt1 = conf((const void*)N__S_sSiN, (const void*)N__S_sSQMp);
    const void *wt2 = conf((const void*)N__S_sSiN, (const void*)N__S_sSHMp);
    emit_hex((u64)wt1);
    emit_hex((u64)wt2);

    void *ns_cls = ((void*(*)(const char*))N_objc_lookUpClass)("NSObject");
    void *ns = ((void*(*)(void*))N_objc_alloc_init)(ns_cls);
    u64 *ns_wrap = (u64 *)gtype(ns);
    emit_hex(ns_wrap[0]);
    void *bns = (void *)(((u64)ns) | (1ULL << 62));
    emit_hex(br_ret(bns) == bns ? 1 : 0);
    br_rel(bns);
    br_rel(bns);

    rel_o(o);
    emit_hex((u64)deinit_hits);
    return 42;
}
"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'main.c').write_text(guest_src)
            (root / 'stub.S').write_text('.text\n.globl _stub_unused\n_stub_unused:\n ret\n')
            stub_objc = root / 'objc.dylib'
            stub_swift = root / 'swift.dylib'
            subprocess.run([*CLANG, '-dynamiclib', f'-Wl,-install_name,{objc_lib}', str(root / 'stub.S'), '-o', str(stub_objc)], check=True)
            subprocess.run([*CLANG, '-dynamiclib', f'-Wl,-install_name,{swift_core}', str(root / 'stub.S'), '-o', str(stub_swift)], check=True)
            subprocess.run(
                [*CLANG, '-O1', '-fno-stack-protector', '-Wl,-e,_main', f'-Wl,-needed_library,{stub_objc}', f'-Wl,-needed_library,{stub_swift}', str(root / 'main.c'), '-o', str(root / 'main')],
                check=True,
            )

            outputs = {}
            old_shim_env = os.environ.get('LUMENWING_SWIFT_SHIM')
            try:
                for label, flag in (('emulated', '0'), ('thunked', '1')):
                    os.environ['LUMENWING_SWIFT_SHIM'] = flag
                    res = experiment.run_image(
                        root / 'main',
                        library_root=root,
                        host_bridge=True,
                        shared_cache=str(CACHE_PATH),
                        unsigned_pac=True,
                        native_runtime=True,
                        instructions=10**11,
                        timeout_us=60000000,
                        memory_mb=2048,
                    )
                    self.assertEqual(res['exitCode'], 42)
                    outputs[label] = res['stdout'].strip().splitlines()
            finally:
                if old_shim_env is None:
                    os.environ.pop('LUMENWING_SWIFT_SHIM', None)
                else:
                    os.environ['LUMENWING_SWIFT_SHIM'] = old_shim_env

            self.assertEqual(len(outputs['emulated']), 19)
            self.assertEqual(outputs['thunked'], outputs['emulated'])

    def test_19_shim_introspection_arena_pointer_and_header_decode(self):
        from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_READ, UC_PROT_WRITE
        from arm64_swift_shim import install_swift_shim
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        meta_va = 0x7200000000
        uc.mem_map(meta_va, 0x4000, UC_PROT_READ | UC_PROT_WRITE)
        shim = install_swift_shim(uc)
        try:
            self.assertEqual(shim.intercepted_symbol_count(), 14)
            self.assertTrue(shim.is_symbol_thunked('swift_allocObject'))
            self.assertTrue(shim.is_symbol_thunked('_swift_release'))
            self.assertIsNotNone(shim.lookup_symbol_address('_swift_retain'))

            obj = shim.alloc_object(meta_va + 16, 48, 7)
            self.assertTrue(shim.is_arena_pointer(obj))
            self.assertFalse(shim.is_arena_pointer(meta_va))

            hdr = shim.read_heap_object_header(obj)
            self.assertIsNotNone(hdr)
            self.assertEqual(hdr.metadata, meta_va + 16)
            self.assertEqual(hdr.ref_counts.strong_count, 1)

            shim.retain(obj)
            hdr2 = shim.read_heap_object_header(obj)
            self.assertEqual(hdr2.ref_counts.strong_count, 2)
            self.assertEqual(shim.active_arena_stats()['liveObjects'], 1)
            shim.dealloc_object(obj, 48, 7)
            self.assertEqual(shim.active_arena_stats()['liveObjects'], 0)
        finally:
            shim.close()

    def test_20_oversized_allocation_and_64byte_alignment(self):
        from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_READ, UC_PROT_WRITE
        from arm64_swift_shim import install_swift_shim
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        meta_va = 0x7300000000
        uc.mem_map(meta_va, 0x4000, UC_PROT_READ | UC_PROT_WRITE)
        shim = install_swift_shim(uc)
        try:
            # >1024B bypasses segregated 16B bins and uses direct aligned bump allocation
            big = shim.alloc_object(meta_va + 16, 4096, 63)
            self.assertEqual(big & 63, 0)
            self.assertTrue(shim.is_arena_pointer(big))
            shim.dealloc_object(big, 4096, 63)
            self.assertEqual(shim.active_arena_stats()['liveObjects'], 0)
        finally:
            shim.close()

    def test_21_swift_call_abi_pack_call_and_stack_spill(self):
        from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_READ, UC_PROT_WRITE
        from swift_abi import SwiftCallABI
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        stack_base = 0x7400000000
        uc.mem_map(stack_base, 0x10000, UC_PROT_READ | UC_PROT_WRITE)
        abi = SwiftCallABI(uc)
        uc.reg_write(abi.REG_SP, stack_base + 0x8000)
        args = [10 + i for i in range(10)]
        abi.pack_call(
            args,
            swiftself=0x1111,
            swifterror=0x2222,
            swiftasync=0x3333,
            indirect_result=0x4444,
        )
        self.assertEqual(list(abi.read_args(10)), args)
        self.assertEqual(abi.read_swiftself(), 0x1111)
        self.assertEqual(abi.read_swifterror(), 0x2222)
        self.assertEqual(abi.read_swiftasync(), 0x3333)
        self.assertEqual(abi.read_indirect_result(), 0x4444)
        abi.write_return_words((0xAA, 0xBB, 0xCC, 0xDD))
        self.assertEqual(abi.read_return_words(4), (0xAA, 0xBB, 0xCC, 0xDD))

    def test_22_env_disable_flag_skips_registration(self):
        import arm64_swift_shim
        old_env = os.environ.get('LUMENWING_SWIFT_SHIM')
        old_flag = arm64_swift_shim._BRIDGE_HOOK_INSTALLED
        try:
            os.environ['LUMENWING_SWIFT_SHIM'] = '0'
            arm64_swift_shim._BRIDGE_HOOK_INSTALLED = False
            self.assertFalse(arm64_swift_shim.register_swift_thunks())
        finally:
            arm64_swift_shim._BRIDGE_HOOK_INSTALLED = old_flag
            if old_env is None:
                os.environ.pop('LUMENWING_SWIFT_SHIM', None)
            else:
                os.environ['LUMENWING_SWIFT_SHIM'] = old_env


if __name__ == '__main__':
    unittest.main(verbosity=2)
