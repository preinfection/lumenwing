"""Native x86-64 Swift runtime thunking for ARM64 Unicorn guests.

Routes hot Swift ARC, BridgeObject, dynamic-type, protocol-conformance, and
dynamic-cast entry points to a cffi-compiled x86-64 C engine:
  - swift_allocObject, swift_deallocObject, swift_deallocClassInstance
  - swift_retain, swift_retain_n, swift_release, swift_release_n
  - swift_tryRetain, swift_isUniquelyReferenced_nonNull
  - swift_bridgeObjectRetain, swift_bridgeObjectRelease
  - swift_dynamicCast, swift_conformsToProtocol
  - swift_getObjectType

Why cffi C rather than dlopen'ing Darling's libswiftCore.dylib:
  1. /usr/local/libexec/darling/usr/lib/swift/libswiftCore.dylib is a Darwin
     x86-64 Mach-O MH_DYLIB (0xfeedfacf), not an ELF shared object loadable by
     the Linux host Python/Unicorn process (/root/darling/src has no swift tree).
  2. Darling's snapshot omits _swift_isUniquelyReferenced_nonNull (12/14 symbols).
  3. Unicorn guest pointers live in emulated guest VA space, not host VA space,
     and ARM64 Darwin BridgeObject/ISA masks and swiftself (x20 vs r13) differ
     from x86-64 Darwin.

Fast path architecture:
  - A host mmap arena is mapped directly into Unicorn via `mem_map_ptr`, giving
    both ARM64 guest loads/stores and x86-64 C thunks zero-copy shared RAM access
    with O(1) segregated 16-byte size-class free lists.
  - Objects outside the arena (GuestHeap, Apple libsystem_malloc, static __DATA)
    fall back transparently to Unicorn's C `uc_mem_read` / `uc_mem_write`.
  - A C `UC_HOOK_BLOCK` callback installed directly through `libunicorn.so`
    executes the entire thunk inside `emu_start` without entering Python,
    scanning `UC_HOOK_CODE` lists, or calling `uc_emu_stop()`.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import struct
import sys
import threading
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Iterable, Optional, Tuple

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
if '/root/macrun-tools/arm64-deps' not in sys.path and os.path.isdir('/root/macrun-tools/arm64-deps'):
    sys.path.insert(0, '/root/macrun-tools/arm64-deps')

from swift_abi import (
    ARM64_SWIFT_ISA_MASK,
    ARM64_VA_MASK,
    BRIDGE_NON_NATIVE_OBJC_BIT,
    BRIDGE_OBJECT_POINTER_MASK,
    BRIDGE_TAGGED_VALUE_BIT,
    DYNAMIC_CAST_DESTROY_ON_FAILURE,
    DYNAMIC_CAST_TAKE_ON_SUCCESS,
    DYNAMIC_CAST_UNCONDITIONAL,
    FAST_IS_SWIFT_LEGACY,
    FAST_IS_SWIFT_STABLE,
    HeapObjectHeader,
    IMMORTAL_REF_COUNTS,
    INITIAL_INLINE_REF_COUNTS,
    IS_DEINITING_MASK,
    InlineRefCounts,
    METADATA_KIND_CLASS,
    METADATA_KIND_EXISTENTIAL,
    METADATA_KIND_MAX_ENUMERATED,
    METADATA_KIND_METATYPE,
    METADATA_KIND_OBJC_CLASS_WRAPPER,
    PURE_SWIFT_DEALLOC_MASK,
    STRONG_EXTRA_REF_COUNT_ONE,
    SWIFT_CLASS_USES_SWIFT_REFCOUNTING,
    TYPE_REF_DIRECT_OBJC_CLASS_NAME,
    TYPE_REF_DIRECT_TYPE_DESCRIPTOR,
    TYPE_REF_INDIRECT_OBJC_CLASS,
    TYPE_REF_INDIRECT_TYPE_DESCRIPTOR,
    UINT64_MASK,
    UNOWNED_REF_COUNT_ONE,
    USE_SLOW_RC_MASK,
    normalize_metadata_kind,
    resolve_relative_pointer,
)

SWIFT_CORE_LIBRARY = '/usr/lib/swift/libswiftCore.dylib'

# Canonical ordering of the 14 target Swift runtime symbols (op indices 0..13).
TARGET_SYMBOLS: Tuple[str, ...] = (
    'swift_allocObject',
    'swift_deallocObject',
    'swift_deallocClassInstance',
    'swift_retain',
    'swift_retain_n',
    'swift_release',
    'swift_release_n',
    'swift_tryRetain',
    'swift_isUniquelyReferenced_nonNull',
    'swift_bridgeObjectRetain',
    'swift_bridgeObjectRelease',
    'swift_dynamicCast',
    'swift_conformsToProtocol',
    'swift_getObjectType',
)

MACHO_TARGET_SYMBOLS: Tuple[str, ...] = tuple('_' + s for s in TARGET_SYMBOLS)
SYMBOL_TO_OP: Dict[str, int] = {}
for _idx, _sym in enumerate(TARGET_SYMBOLS):
    SYMBOL_TO_OP[_sym] = _idx
    SYMBOL_TO_OP['_' + _sym] = _idx

# Default guest virtual addresses (disjoint from HostBridge 0x60_0000_0000,
# stack 0x70_0000_0000, GUEST_HEAP 0x5400_0000_0000, and shared cache 0x1_8000_0000).
# Placed 1 MiB below dyld_shared_cache (0x180000000) so all libswiftCore symbols
# (0x180628000..0x180700000) are within ARM64's +-128 MiB direct `b` range (~7.5 MiB),
# allowing QEMU TCG to chain `b` directly (`tb_add_jump`) without indirect TB lookups.
DEFAULT_THUNK_CODE_BASE = 0x17FF00000
DEFAULT_THUNK_CODE_SIZE = 0x4000  # 16 KiB (ARM64 page aligned)
DEFAULT_ARENA_GUEST_BASE = 0x580000000000
DEFAULT_ARENA_SIZE = 16 * 1024 * 1024  # 16 MiB host-backed arena

# Offsets inside the thunk code page
DESTROY_TRAMPOLINE_OFFSET = 0x200
OBJC_RETAIN_TRAMPOLINE_OFFSET = 0x280
OBJC_DESTRUCT_TRAMPOLINE_OFFSET = 0x2C0

# Verified ARM64 instruction sequences (assembled via llvm-mc-15 -triple=arm64-apple-macos)
ARM64_RET = b'\xc0\x03\x5f\xd6'

# Preserves caller-saved scratch registers x9..x15 plus swiftself (x20) and LR (x30),
# sets x20 = x17 (HeapObject * swiftself), calls HeapMetadata::destroy in x16, restores & returns.
DESTROY_TRAMPOLINE_BYTES = b''.join((
    b'\xef\x0f\x1b\xf8',  # str x15, [sp, #-80]!
    b'\xee\x37\x01\xa9',  # stp x14, x13, [sp, #16]
    b'\xec\x2f\x02\xa9',  # stp x12, x11, [sp, #32]
    b'\xea\x27\x03\xa9',  # stp x10, x9,  [sp, #48]
    b'\xf4\x7b\x04\xa9',  # stp x20, x30, [sp, #64]
    b'\xf4\x03\x11\xaa',  # mov x20, x17
    b'\x00\x02\x3f\xd6',  # blr x16
    b'\xf4\x7b\x44\xa9',  # ldp x20, x30, [sp, #64]
    b'\xea\x27\x43\xa9',  # ldp x10, x9,  [sp, #48]
    b'\xec\x2f\x42\xa9',  # ldp x12, x11, [sp, #32]
    b'\xee\x37\x41\xa9',  # ldp x14, x13, [sp, #16]
    b'\xef\x07\x45\xf8',  # ldr x15, [sp], #80
    b'\xc0\x03\x5f\xd6',  # ret
))

# Calls guest _objc_retain (x17) with untagged ObjC pointer in x0, then restores
# original tagged BridgeObject word (saved from x16 into callee-saved x19) into x0.
OBJC_RETAIN_TRAMPOLINE_BYTES = b''.join((
    b'\xf3\x7b\xbf\xa9',  # stp x19, x30, [sp, #-16]!
    b'\xf3\x03\x10\xaa',  # mov x19, x16
    b'\x20\x02\x3f\xd6',  # blr x17
    b'\xe0\x03\x13\xaa',  # mov x0, x19
    b'\xf3\x7b\xc1\xa8',  # ldp x19, x30, [sp], #16
    b'\xc0\x03\x5f\xd6',  # ret
))

# Calls guest _objc_destructInstance (x8) on x0, then branches to slot 1 (_swift_deallocObject @ +0x020).
# Branch PC is base + 0x2c0 + 11*4 = base + 0x2ec -> delta = 0x020 - 0x2ec = -0x2cc = -179 insns.
_BRANCH_TO_DEALLOC_SLOT = struct.pack('<I', 0x14000000 | ((-179) & 0x3FFFFFF))
OBJC_DESTRUCT_TRAMPOLINE_BYTES = b''.join((
    b'\xf3\x53\xbe\xa9',  # stp x19, x20, [sp, #-32]!
    b'\xf5\x7b\x01\xa9',  # stp x21, x30, [sp, #16]
    b'\xf3\x03\x00\xaa',  # mov x19, x0
    b'\xf4\x03\x10\xaa',  # mov x20, x16
    b'\xf5\x03\x11\xaa',  # mov x21, x17
    b'\x00\x01\x3f\xd6',  # blr x8
    b'\xe0\x03\x13\xaa',  # mov x0, x19
    b'\xe1\x03\x14\xaa',  # mov x1, x20
    b'\xe2\x03\x15\xaa',  # mov x2, x21
    b'\xf5\x7b\x41\xa9',  # ldp x21, x30, [sp, #16]
    b'\xf3\x53\xc2\xa8',  # ldp x19, x20, [sp], #32
    _BRANCH_TO_DEALLOC_SLOT,
))


# ---------------------------------------------------------------------------
# Native x86-64 C implementation compiled via cffi
# ---------------------------------------------------------------------------

_CFFI_CDEF = r"""
typedef struct SwiftShimCtx SwiftShimCtx;

typedef uint64_t (*py_conformance_cb_t)(uint64_t shim_id, uint64_t type_meta, uint64_t proto_desc);
typedef int (*py_dynamic_cast_cb_t)(
    uint64_t shim_id,
    uint64_t dest,
    uint64_t src,
    uint64_t src_type,
    uint64_t target_type,
    uint64_t flags
);

struct SwiftShimRegIds {
    int x0, x1, x2, x3, x4;
    int x8, x16, x17, x20;
    int lr, sp, pc;
};

struct SwiftShimFns {
    uintptr_t uc_reg_read;
    uintptr_t uc_reg_write;
    uintptr_t uc_reg_read_batch;
    uintptr_t uc_reg_write_batch;
    uintptr_t uc_mem_read;
    uintptr_t uc_mem_write;
    uintptr_t uc_emu_stop;
};

struct SwiftShimStats {
    uint64_t call_counts[16];
    uint64_t arena_allocs;
    uint64_t arena_deallocs;
    uint64_t arena_live_objects;
    uint64_t arena_live_bytes;
    uint64_t arena_peak_bytes;
    uint64_t arena_bump_offset;
    uint64_t objc_retains;
    uint64_t objc_releases;
    uint64_t conformance_cache_hits;
    uint64_t conformance_cache_misses;
};

SwiftShimCtx *swift_shim_create(
    uintptr_t uc_handle,
    uint64_t shim_id,
    uint64_t thunk_code_base,
    uint64_t arena_guest_base,
    size_t arena_size,
    const struct SwiftShimRegIds *regs,
    const struct SwiftShimFns *fns,
    py_conformance_cb_t conformance_cb,
    py_dynamic_cast_cb_t dynamic_cast_cb
);

void swift_shim_destroy(SwiftShimCtx *ctx);
uintptr_t swift_shim_arena_host_ptr(SwiftShimCtx *ctx);
uintptr_t swift_shim_code_hook_fn_ptr(void);
uintptr_t swift_shim_cache_hook_fn_ptr(void);

void swift_shim_set_objc_entrypoints(
    SwiftShimCtx *ctx,
    uint64_t objc_retain_addr,
    uint64_t objc_release_addr,
    uint64_t objc_destruct_addr
);

void swift_shim_add_intercept(SwiftShimCtx *ctx, uint64_t address, int op_id, uint64_t orig_entry);
void swift_shim_cache_conformance(SwiftShimCtx *ctx, uint64_t type_meta, uint64_t proto_desc, uint64_t witness_table);
void swift_shim_register_objc_object(SwiftShimCtx *ctx, uint64_t obj_addr, int64_t initial_rc);
int64_t swift_shim_get_objc_rc(SwiftShimCtx *ctx, uint64_t obj_addr);
void swift_shim_get_stats(SwiftShimCtx *ctx, struct SwiftShimStats *out_stats);
void swift_shim_reset_stats(SwiftShimCtx *ctx);
int swift_shim_last_error(SwiftShimCtx *ctx);

/* Direct Python-callable C entry points for unit tests & direct host invocation */
uint64_t swift_shim_alloc_object(SwiftShimCtx *ctx, uint64_t metadata, uint64_t required_size, uint64_t align_mask);
void swift_shim_dealloc_object(SwiftShimCtx *ctx, uint64_t obj, uint64_t allocated_size, uint64_t align_mask);
void swift_shim_dealloc_class_instance(SwiftShimCtx *ctx, uint64_t obj, uint64_t allocated_size, uint64_t align_mask);
uint64_t swift_shim_retain(SwiftShimCtx *ctx, uint64_t obj);
uint64_t swift_shim_retain_n(SwiftShimCtx *ctx, uint64_t obj, uint32_t n);
uint64_t swift_shim_release(SwiftShimCtx *ctx, uint64_t obj);
uint64_t swift_shim_release_n(SwiftShimCtx *ctx, uint64_t obj, uint32_t n);
uint64_t swift_shim_try_retain(SwiftShimCtx *ctx, uint64_t obj);
uint32_t swift_shim_is_uniquely_referenced_nonnull(SwiftShimCtx *ctx, uint64_t obj);
uint64_t swift_shim_bridge_retain(SwiftShimCtx *ctx, uint64_t raw, int *used_guest_objc);
uint64_t swift_shim_bridge_release(SwiftShimCtx *ctx, uint64_t raw, int *used_guest_objc);
uint64_t swift_shim_get_object_type(SwiftShimCtx *ctx, uint64_t obj);
uint64_t swift_shim_conforms_to_protocol(SwiftShimCtx *ctx, uint64_t type_meta, uint64_t proto_desc);
uint32_t swift_shim_dynamic_cast(
    SwiftShimCtx *ctx,
    uint64_t dest,
    uint64_t src,
    uint64_t src_type,
    uint64_t target_type,
    uint64_t flags,
    uint64_t *destroy_out
);
"""

_CFFI_SOURCE = r"""
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

typedef uint64_t (*py_conformance_cb_t)(uint64_t shim_id, uint64_t type_meta, uint64_t proto_desc);
typedef int (*py_dynamic_cast_cb_t)(
    uint64_t shim_id,
    uint64_t dest,
    uint64_t src,
    uint64_t src_type,
    uint64_t target_type,
    uint64_t flags
);

typedef int (*uc_reg_read_fn)(void *uc, int regid, void *value);
typedef int (*uc_reg_write_fn)(void *uc, int regid, const void *value);
typedef int (*uc_reg_read_batch_fn)(void *uc, const int *regs, void *const *vals, int count);
typedef int (*uc_reg_write_batch_fn)(void *uc, const int *regs, void *const *vals, int count);
typedef int (*uc_mem_read_fn)(void *uc, uint64_t address, void *bytes, uint64_t size);
typedef int (*uc_mem_write_fn)(void *uc, uint64_t address, const void *bytes, uint64_t size);
typedef int (*uc_emu_stop_fn)(void *uc);

struct SwiftShimRegIds {
    int x0, x1, x2, x3, x4;
    int x8, x16, x17, x20;
    int lr, sp, pc;
};

struct SwiftShimFns {
    uintptr_t uc_reg_read;
    uintptr_t uc_reg_write;
    uintptr_t uc_reg_read_batch;
    uintptr_t uc_reg_write_batch;
    uintptr_t uc_mem_read;
    uintptr_t uc_mem_write;
    uintptr_t uc_emu_stop;
};

struct SwiftShimStats {
    uint64_t call_counts[16];
    uint64_t arena_allocs;
    uint64_t arena_deallocs;
    uint64_t arena_live_objects;
    uint64_t arena_live_bytes;
    uint64_t arena_peak_bytes;
    uint64_t arena_bump_offset;
    uint64_t objc_retains;
    uint64_t objc_releases;
    uint64_t conformance_cache_hits;
    uint64_t conformance_cache_misses;
};

enum SwiftOp {
    OP_ALLOC_OBJECT = 0,
    OP_DEALLOC_OBJECT = 1,
    OP_DEALLOC_CLASS_INSTANCE = 2,
    OP_RETAIN = 3,
    OP_RETAIN_N = 4,
    OP_RELEASE = 5,
    OP_RELEASE_N = 6,
    OP_TRY_RETAIN = 7,
    OP_IS_UNIQUELY_REFERENCED = 8,
    OP_BRIDGE_RETAIN = 9,
    OP_BRIDGE_RELEASE = 10,
    OP_DYNAMIC_CAST = 11,
    OP_CONFORMS_TO_PROTOCOL = 12,
    OP_GET_OBJECT_TYPE = 13
};

#define VA_MASK                 0x0000FFFFFFFFFFFFULL
#define SWIFT_ISA_MASK          0x007FFFFFFFFFFFF8ULL
#define OBJC_TAG_BIT            (1ULL << 63)
#define BRIDGE_OBJC_BIT         (1ULL << 62)
#define BRIDGE_PTR_MASK         0x0FFFFFFFFFFFFFF8ULL

#define RC_PURE_SWIFT           0x1ULL
#define RC_UNOWNED_ONE          0x2ULL
#define RC_UNOWNED_MASK         0xFFFFFFFEULL
#define RC_IS_DEINITING         (1ULL << 32)
#define RC_STRONG_ONE           (1ULL << 33)
#define RC_USE_SLOW             (1ULL << 63)
#define RC_INITIAL              (RC_PURE_SWIFT | RC_UNOWNED_ONE)
#define RC_SIDE_MASK            ((1ULL << 62) - 1ULL)

#define BLOCK_LIVE_MAGIC        0x535746544C495645ULL /* "SWFTLIVE" */
#define BLOCK_FREE_MAGIC        0x5357465446524545ULL /* "SWFTFREE" */
#define NUM_SIZE_BINS           65  /* 16-byte quanta up to 1024 bytes */

#define CONF_CACHE_SIZE         4096
#define CONF_CACHE_MASK         (CONF_CACHE_SIZE - 1)

#define OBJC_WRAP_CACHE_SIZE    1024
#define OBJC_WRAP_CACHE_MASK    (OBJC_WRAP_CACHE_SIZE - 1)

#define OBJC_RC_TABLE_SIZE      4096
#define OBJC_RC_TABLE_MASK      (OBJC_RC_TABLE_SIZE - 1)

#define MAX_INTERCEPTS          32

struct FreeNode {
    uint64_t next_offset;
};

struct BlockPrefix {
    uint64_t raw_offset_and_bin; /* high 16 bits: bin index (0 = non-binned), low 48: raw start offset */
    uint64_t magic;
    uint64_t span;
    uint64_t pad;
}; /* 32 bytes -> preserves 16- and 32-byte alignment! */

struct ConfEntry {
    uint64_t type_meta;
    uint64_t proto_desc;
    uint64_t witness_table; /* 0 = cached negative when type_meta != 0; ~0ULL = empty slot */
};

struct ObjCWrapEntry {
    uint64_t objc_cls;
    uint64_t wrapper_meta;
};

struct ObjCRCEntry {
    uint64_t obj_addr;
    int64_t rc;
};

struct InterceptEntry {
    uint64_t address;
    uint64_t orig_entry;
    int op_id;
};

#define META_CACHE_SIZE         1024
#define META_CACHE_MASK         (META_CACHE_SIZE - 1)
#define CAST_CACHE_SIZE         1024
#define CAST_CACHE_MASK         (CAST_CACHE_SIZE - 1)

struct MetaCacheEntry {
    uint64_t meta;
    uint64_t destroy_fn;
    uint64_t resolved_type;
    uint64_t unwrapped_cls;
    uint8_t is_swift_rc;
    uint8_t is_class;
};

struct CastCacheEntry {
    uint64_t dyn_cls;
    uint64_t dst_cls;
    uint8_t inherits;
};

typedef struct SwiftShimCtx SwiftShimCtx;

struct SwiftShimCtx {
    void *uc;
    uint64_t shim_id;
    uint64_t thunk_code_base;
    uint64_t destroy_trampoline;
    uint64_t objc_retain_trampoline;
    uint64_t objc_destruct_trampoline;

    uint8_t *arena_host;
    size_t arena_size;
    uint64_t arena_guest_base;
    uint64_t arena_guest_end;
    size_t bump_offset;
    uint64_t free_bins[NUM_SIZE_BINS]; /* 1-based offset + 1 (0 = empty) */

    uint64_t objc_retain_addr;
    uint64_t objc_release_addr;
    uint64_t objc_destruct_addr;
    uint64_t cache_dealloc_obj_addr;
    uint64_t cache_dealloc_cls_addr;

    struct SwiftShimRegIds regs;
    uc_reg_read_fn uc_reg_read;
    uc_reg_write_fn uc_reg_write;
    uc_reg_read_batch_fn uc_reg_read_batch;
    uc_reg_write_batch_fn uc_reg_write_batch;
    uc_mem_read_fn uc_mem_read;
    uc_mem_write_fn uc_mem_write;
    uc_emu_stop_fn uc_emu_stop;

    py_conformance_cb_t conformance_cb;
    py_dynamic_cast_cb_t dynamic_cast_cb;

    struct InterceptEntry intercepts[MAX_INTERCEPTS];
    int intercept_count;

    struct ConfEntry conf_cache[CONF_CACHE_SIZE];
    struct ObjCWrapEntry wrap_cache[OBJC_WRAP_CACHE_SIZE];
    struct ObjCRCEntry objc_rc[OBJC_RC_TABLE_SIZE];
    struct MetaCacheEntry meta_cache[META_CACHE_SIZE];
    struct CastCacheEntry cast_cache[CAST_CACHE_SIZE];

    struct SwiftShimStats stats;
    int last_error;
};

static inline uint64_t mix64(uint64_t k) {
    k ^= k >> 33;
    k *= 0xff51afd7ed558ccdULL;
    k ^= k >> 33;
    k *= 0xc4ceb9fe1a85ec53ULL;
    k ^= k >> 33;
    return k;
}

static inline uint8_t *arena_ptr(SwiftShimCtx *ctx, uint64_t addr, size_t len) {
    uint64_t clean = addr & VA_MASK;
    if (__builtin_expect(clean >= ctx->arena_guest_base && clean + len <= ctx->arena_guest_end, 1)) {
        return ctx->arena_host + (clean - ctx->arena_guest_base);
    }
    return NULL;
}

static inline int guest_read(SwiftShimCtx *ctx, uint64_t addr, void *buf, size_t len) {
    uint8_t *p = arena_ptr(ctx, addr, len);
    if (__builtin_expect(p != NULL, 1)) {
        memcpy(buf, p, len);
        return 0;
    }
    return ctx->uc_mem_read(ctx->uc, addr & VA_MASK, buf, len);
}

static inline int guest_write(SwiftShimCtx *ctx, uint64_t addr, const void *buf, size_t len) {
    uint8_t *p = arena_ptr(ctx, addr, len);
    if (__builtin_expect(p != NULL, 1)) {
        memcpy(p, buf, len);
        return 0;
    }
    return ctx->uc_mem_write(ctx->uc, addr & VA_MASK, buf, len);
}

static inline uint64_t guest_read_u64(SwiftShimCtx *ctx, uint64_t addr, int *err) {
    uint8_t *p = arena_ptr(ctx, addr, 8);
    if (__builtin_expect(p != NULL, 1)) {
        uint64_t v;
        memcpy(&v, p, 8);
        return v;
    }
    uint64_t v = 0;
    int rc = ctx->uc_mem_read(ctx->uc, addr & VA_MASK, &v, 8);
    if (rc && err) *err = rc;
    return v;
}

static inline uint32_t guest_read_u32(SwiftShimCtx *ctx, uint64_t addr, int *err) {
    uint8_t *p = arena_ptr(ctx, addr, 4);
    if (__builtin_expect(p != NULL, 1)) {
        uint32_t v;
        memcpy(&v, p, 4);
        return v;
    }
    uint32_t v = 0;
    int rc = ctx->uc_mem_read(ctx->uc, addr & VA_MASK, &v, 4);
    if (rc && err) *err = rc;
    return v;
}

static inline void guest_write_u64(SwiftShimCtx *ctx, uint64_t addr, uint64_t val) {
    uint8_t *p = arena_ptr(ctx, addr, 8);
    if (__builtin_expect(p != NULL, 1)) {
        memcpy(p, &val, 8);
        return;
    }
    ctx->uc_mem_write(ctx->uc, addr & VA_MASK, &val, 8);
}

/* Internal permanent metadata allocation inside the high end or bump of arena */
static uint64_t arena_alloc_permanent(SwiftShimCtx *ctx, size_t size) {
    size_t aligned = (size + 15ULL) & ~15ULL;
    size_t start = (ctx->bump_offset + 15ULL) & ~15ULL;
    if (start + aligned > ctx->arena_size) {
        return 0;
    }
    memset(ctx->arena_host + start, 0, aligned);
    ctx->bump_offset = start + aligned;
    ctx->stats.arena_bump_offset = ctx->bump_offset;
    return ctx->arena_guest_base + start;
}

SwiftShimCtx *swift_shim_create(
    uintptr_t uc_handle,
    uint64_t shim_id,
    uint64_t thunk_code_base,
    uint64_t arena_guest_base,
    size_t arena_size,
    const struct SwiftShimRegIds *regs,
    const struct SwiftShimFns *fns,
    py_conformance_cb_t conformance_cb,
    py_dynamic_cast_cb_t dynamic_cast_cb
) {
    SwiftShimCtx *ctx = (SwiftShimCtx *)calloc(1, sizeof(SwiftShimCtx));
    if (!ctx) return NULL;

    void *mem = mmap(NULL, arena_size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (mem == MAP_FAILED) {
        free(ctx);
        return NULL;
    }

    ctx->uc = (void *)uc_handle;
    ctx->shim_id = shim_id;
    ctx->thunk_code_base = thunk_code_base;
    ctx->destroy_trampoline = thunk_code_base + 0x200ULL;
    ctx->objc_retain_trampoline = thunk_code_base + 0x280ULL;
    ctx->objc_destruct_trampoline = thunk_code_base + 0x2C0ULL;

    ctx->arena_host = (uint8_t *)mem;
    ctx->arena_size = arena_size;
    ctx->arena_guest_base = arena_guest_base;
    ctx->arena_guest_end = arena_guest_base + arena_size;
    ctx->bump_offset = 64; /* keep offset 0 unused */

    ctx->regs = *regs;
    ctx->uc_reg_read = (uc_reg_read_fn)fns->uc_reg_read;
    ctx->uc_reg_write = (uc_reg_write_fn)fns->uc_reg_write;
    ctx->uc_reg_read_batch = (uc_reg_read_batch_fn)fns->uc_reg_read_batch;
    ctx->uc_reg_write_batch = (uc_reg_write_batch_fn)fns->uc_reg_write_batch;
    ctx->uc_mem_read = (uc_mem_read_fn)fns->uc_mem_read;
    ctx->uc_mem_write = (uc_mem_write_fn)fns->uc_mem_write;
    ctx->uc_emu_stop = (uc_emu_stop_fn)fns->uc_emu_stop;

    ctx->conformance_cb = conformance_cb;
    ctx->dynamic_cast_cb = dynamic_cast_cb;

    for (int i = 0; i < CONF_CACHE_SIZE; i++) {
        ctx->conf_cache[i].witness_table = ~0ULL;
    }
    return ctx;
}

void swift_shim_destroy(SwiftShimCtx *ctx) {
    if (!ctx) return;
    if (ctx->arena_host && ctx->arena_size) {
        munmap(ctx->arena_host, ctx->arena_size);
        ctx->arena_host = NULL;
    }
    free(ctx);
}

uintptr_t swift_shim_arena_host_ptr(SwiftShimCtx *ctx) {
    return (uintptr_t)ctx->arena_host;
}

void swift_shim_set_objc_entrypoints(
    SwiftShimCtx *ctx,
    uint64_t objc_retain_addr,
    uint64_t objc_release_addr,
    uint64_t objc_destruct_addr
) {
    ctx->objc_retain_addr = objc_retain_addr;
    ctx->objc_release_addr = objc_release_addr;
    ctx->objc_destruct_addr = objc_destruct_addr;
}

void swift_shim_add_intercept(SwiftShimCtx *ctx, uint64_t address, int op_id, uint64_t orig_entry) {
    if (op_id == OP_DEALLOC_OBJECT) ctx->cache_dealloc_obj_addr = address & VA_MASK;
    if (op_id == OP_DEALLOC_CLASS_INSTANCE) ctx->cache_dealloc_cls_addr = address & VA_MASK;
    for (int i = 0; i < ctx->intercept_count; i++) {
        if (ctx->intercepts[i].address == address) {
            ctx->intercepts[i].op_id = op_id;
            ctx->intercepts[i].orig_entry = orig_entry;
            return;
        }
    }
    if (ctx->intercept_count < MAX_INTERCEPTS) {
        int idx = ctx->intercept_count++;
        ctx->intercepts[idx].address = address;
        ctx->intercepts[idx].op_id = op_id;
        ctx->intercepts[idx].orig_entry = orig_entry;
    }
}

void swift_shim_get_stats(SwiftShimCtx *ctx, struct SwiftShimStats *out_stats) {
    *out_stats = ctx->stats;
}

void swift_shim_reset_stats(SwiftShimCtx *ctx) {
    uint64_t live_obj = ctx->stats.arena_live_objects;
    uint64_t live_bytes = ctx->stats.arena_live_bytes;
    uint64_t bump = ctx->stats.arena_bump_offset;
    memset(&ctx->stats, 0, sizeof(ctx->stats));
    ctx->stats.arena_live_objects = live_obj;
    ctx->stats.arena_live_bytes = live_bytes;
    ctx->stats.arena_peak_bytes = live_bytes;
    ctx->stats.arena_bump_offset = bump;
}

int swift_shim_last_error(SwiftShimCtx *ctx) {
    return ctx->last_error;
}

/* -------------------------------------------------------------------------
 * Host-tracked ObjC refcounts (used when guest libobjc is not active)
 * ------------------------------------------------------------------------- */
void swift_shim_register_objc_object(SwiftShimCtx *ctx, uint64_t obj_addr, int64_t initial_rc) {
    uint64_t clean = obj_addr & BRIDGE_PTR_MASK;
    if (!clean) return;
    uint64_t h = mix64(clean);
    for (uint32_t probe = 0; probe < OBJC_RC_TABLE_SIZE; probe++) {
        uint32_t slot = (uint32_t)((h + probe) & OBJC_RC_TABLE_MASK);
        if (ctx->objc_rc[slot].obj_addr == 0 || ctx->objc_rc[slot].obj_addr == clean) {
            ctx->objc_rc[slot].obj_addr = clean;
            ctx->objc_rc[slot].rc = initial_rc;
            return;
        }
    }
}

int64_t swift_shim_get_objc_rc(SwiftShimCtx *ctx, uint64_t obj_addr) {
    uint64_t clean = obj_addr & BRIDGE_PTR_MASK;
    if (!clean) return 0;
    uint64_t h = mix64(clean);
    for (uint32_t probe = 0; probe < OBJC_RC_TABLE_SIZE; probe++) {
        uint32_t slot = (uint32_t)((h + probe) & OBJC_RC_TABLE_MASK);
        if (ctx->objc_rc[slot].obj_addr == clean) return ctx->objc_rc[slot].rc;
        if (ctx->objc_rc[slot].obj_addr == 0) return 0;
    }
    return 0;
}

static void host_objc_adjust(SwiftShimCtx *ctx, uint64_t obj_addr, int64_t delta) {
    uint64_t clean = obj_addr & BRIDGE_PTR_MASK;
    if (!clean) return;
    uint64_t h = mix64(clean);
    for (uint32_t probe = 0; probe < OBJC_RC_TABLE_SIZE; probe++) {
        uint32_t slot = (uint32_t)((h + probe) & OBJC_RC_TABLE_MASK);
        if (ctx->objc_rc[slot].obj_addr == clean) {
            ctx->objc_rc[slot].rc += delta;
            return;
        }
        if (ctx->objc_rc[slot].obj_addr == 0) {
            ctx->objc_rc[slot].obj_addr = clean;
            ctx->objc_rc[slot].rc = 1 + delta;
            return;
        }
    }
}

/* -------------------------------------------------------------------------
 * 1. swift_allocObject / swift_deallocObject / swift_deallocClassInstance
 * ------------------------------------------------------------------------- */
uint64_t swift_shim_alloc_object(SwiftShimCtx *ctx, uint64_t metadata, uint64_t required_size, uint64_t align_mask) {
    size_t req = required_size < 16 ? 16 : (size_t)required_size;
    size_t align = (size_t)((align_mask | 15ULL) + 1ULL);
    if (align & (align - 1)) {
        /* Round up to next power of two if caller passed non-mask */
        size_t p = 16;
        while (p < align) p <<= 1;
        align = p;
    }
    size_t span = (req + 15ULL) & ~15ULL;
    size_t bin = (align <= 16 && (span >> 4) < NUM_SIZE_BINS) ? (span >> 4) : 0;

    size_t obj_offset = 0;
    size_t raw_offset = 0;

    if (__builtin_expect(bin != 0 && ctx->free_bins[bin] != 0, 1)) {
        obj_offset = (size_t)(ctx->free_bins[bin] - 1ULL);
        struct FreeNode *node = (struct FreeNode *)(ctx->arena_host + obj_offset);
        ctx->free_bins[bin] = node->next_offset;
        struct BlockPrefix *pfx = (struct BlockPrefix *)(ctx->arena_host + obj_offset - sizeof(struct BlockPrefix));
        pfx->magic = BLOCK_LIVE_MAGIC;
        raw_offset = (size_t)(pfx->raw_offset_and_bin & VA_MASK);
    } else {
        raw_offset = (ctx->bump_offset + 15ULL) & ~15ULL;
        obj_offset = (raw_offset + sizeof(struct BlockPrefix) + (align - 1ULL)) & ~(align - 1ULL);
        if (__builtin_expect(obj_offset + span > ctx->arena_size, 0)) {
            return 0;
        }
        ctx->bump_offset = obj_offset + span;
        ctx->stats.arena_bump_offset = ctx->bump_offset;
        struct BlockPrefix *pfx = (struct BlockPrefix *)(ctx->arena_host + obj_offset - sizeof(struct BlockPrefix));
        pfx->raw_offset_and_bin = ((uint64_t)bin << 48) | ((uint64_t)raw_offset & VA_MASK);
        pfx->magic = BLOCK_LIVE_MAGIC;
        pfx->span = span;
        pfx->pad = 0;
    }

    uint64_t *hdr = (uint64_t *)(ctx->arena_host + obj_offset);
    hdr[0] = metadata;
    hdr[1] = RC_INITIAL;

    ctx->stats.arena_allocs++;
    ctx->stats.arena_live_objects++;
    ctx->stats.arena_live_bytes += span;
    if (ctx->stats.arena_live_bytes > ctx->stats.arena_peak_bytes) {
        ctx->stats.arena_peak_bytes = ctx->stats.arena_live_bytes;
    }
    return ctx->arena_guest_base + obj_offset;
}

static void arena_free_object(SwiftShimCtx *ctx, uint64_t clean_addr) {
    if (clean_addr < ctx->arena_guest_base + sizeof(struct BlockPrefix) || clean_addr + 16 > ctx->arena_guest_end) {
        return;
    }
    size_t obj_offset = (size_t)(clean_addr - ctx->arena_guest_base);
    struct BlockPrefix *pfx = (struct BlockPrefix *)(ctx->arena_host + obj_offset - sizeof(struct BlockPrefix));
    if (__builtin_expect(pfx->magic != BLOCK_LIVE_MAGIC, 0)) {
        if (pfx->magic == BLOCK_FREE_MAGIC) {
            ctx->last_error = -2; /* double free */
        }
        return;
    }
    pfx->magic = BLOCK_FREE_MAGIC;
    size_t span = (size_t)pfx->span;
    size_t bin = (size_t)(pfx->raw_offset_and_bin >> 48);
    if (bin > 0 && bin < NUM_SIZE_BINS) {
        struct FreeNode *node = (struct FreeNode *)(ctx->arena_host + obj_offset);
        node->next_offset = ctx->free_bins[bin];
        ctx->free_bins[bin] = (uint64_t)obj_offset + 1ULL;
    }
    ctx->stats.arena_deallocs++;
    if (ctx->stats.arena_live_objects > 0) ctx->stats.arena_live_objects--;
    if (ctx->stats.arena_live_bytes >= span) ctx->stats.arena_live_bytes -= span;
}

static uint64_t get_or_create_objc_class_wrapper(SwiftShimCtx *ctx, uint64_t objc_cls);

static int is_dealloc_target(SwiftShimCtx *ctx, uint64_t target) {
    target &= VA_MASK;
    return target != 0 && (
        target == ctx->thunk_code_base + 0x20ULL ||
        target == ctx->thunk_code_base + 0x40ULL ||
        target == ctx->cache_dealloc_obj_addr ||
        target == ctx->cache_dealloc_cls_addr
    );
}

/* Recognize compiler-synthesized trivial class destroyers that only set (x0=x20, x1=sz, x2=align)
 * and tail-branch to swift_deallocClassInstance / swift_deallocObject with zero side effects. */
static int is_trivial_destroy_stub(SwiftShimCtx *ctx, uint64_t fn) {
    if (!fn) return 1;
    if (is_dealloc_target(ctx, fn)) return 1;
    uint32_t insns[8];
    if (guest_read(ctx, fn, insns, sizeof(insns)) != 0) return 0;
    int saw_mov_self = 0;
    uint64_t x16_lit = 0;
    for (int i = 0; i < 8; i++) {
        uint32_t w = insns[i];
        uint64_t pc = fn + (uint64_t)i * 4ULL;
        if (w == 0xD503237FU || w == 0xD503245FU || w == 0xD503201FU) continue; /* pacibsp / bti c / nop */
        if (w == 0xAA1403E0U) { saw_mov_self = 1; continue; } /* mov x0, x20 */
        /* movz/movn/movk into w1/x1/w2/x2/w16/x16 */
        if ((w & 0x1F800000U) == 0x12800000U) {
            uint32_t rd = w & 0x1FU;
            if (rd == 1 || rd == 2 || rd == 16) continue;
        }
        /* orr immediate into w1/x1/w2/x2 */
        if ((w & 0x7F800000U) == 0x32000000U) {
            uint32_t rd = w & 0x1FU;
            if (rd == 1 || rd == 2) continue;
        }
        /* PC-relative literal load: ldr x16, #imm19 */
        if ((w & 0xFF00001FU) == 0x58000010U) {
            int32_t imm19 = (int32_t)((w >> 5) & 0x7FFFFU);
            if (imm19 & (1 << 18)) imm19 -= (1 << 19);
            int lerr = 0;
            x16_lit = guest_read_u64(ctx, pc + (int64_t)imm19 * 4LL, &lerr);
            if (lerr) return 0;
            continue;
        }
        /* Unconditional direct tail branch: b #imm26 */
        if ((w & 0xFC000000U) == 0x14000000U) {
            int32_t imm26 = (int32_t)(w & 0x3FFFFFFU);
            if (imm26 & (1 << 25)) imm26 -= (1 << 26);
            uint64_t target = (uint64_t)((int64_t)pc + (int64_t)imm26 * 4LL);
            return saw_mov_self && is_dealloc_target(ctx, target);
        }
        /* Indirect tail branch: br x16 */
        if (w == 0xD61F0200U) {
            return saw_mov_self && is_dealloc_target(ctx, x16_lit);
        }
        return 0; /* Any other instruction (stp, bl, str, ldr, etc.) is a real custom deinit! */
    }
    return 0;
}

static const struct MetaCacheEntry *lookup_meta_info(SwiftShimCtx *ctx, uint64_t meta) {
    meta &= VA_MASK;
    if (!meta) return NULL;
    uint32_t slot = (uint32_t)(mix64(meta) & META_CACHE_MASK);
    struct MetaCacheEntry *e = &ctx->meta_cache[slot];
    if (__builtin_expect(e->meta == meta, 1)) {
        return e;
    }

    int err = 0;
    uint64_t destroy_fn = (meta >= 16) ? (guest_read_u64(ctx, meta - 16, &err) & VA_MASK) : 0;
    if (destroy_fn && is_trivial_destroy_stub(ctx, destroy_fn)) {
        destroy_fn = 0;
    }
    err = 0;
    uint64_t first = guest_read_u64(ctx, meta, &err);
    uint8_t is_class = 0;
    uint8_t is_swift_rc = 1;
    uint64_t unwrapped_cls = 0;
    uint64_t resolved_type = meta;

    if (!err && first != 0 && first <= 0x7FFULL) {
        if (first == 0x305ULL) {
            is_class = 1;
            is_swift_rc = 0;
            unwrapped_cls = guest_read_u64(ctx, meta + 8, &err) & SWIFT_ISA_MASK;
        } else {
            is_class = 0;
            is_swift_rc = 1;
        }
    } else {
        is_class = 1;
        unwrapped_cls = meta & SWIFT_ISA_MASK;
        uint64_t bits = guest_read_u64(ctx, unwrapped_cls + 32, &err);
        if (!err && !(bits & 0x3ULL)) {
            is_swift_rc = 0;
            resolved_type = get_or_create_objc_class_wrapper(ctx, unwrapped_cls);
        } else if (!err) {
            if (bits & 0x2ULL) {
                uint32_t flags = guest_read_u32(ctx, unwrapped_cls + 40, &err);
                if (!err && flags != 0 && !(flags & 0x2U)) {
                    is_swift_rc = 0;
                }
            }
            uint64_t cur = unwrapped_cls;
            for (int depth = 0; depth < 64 && cur; depth++) {
                int derr = 0;
                uint64_t desc = guest_read_u64(ctx, cur + 64, &derr);
                if (!derr && desc != 0) {
                    resolved_type = cur;
                    break;
                }
                uint64_t sup = guest_read_u64(ctx, cur + 8, &derr) & SWIFT_ISA_MASK;
                if (derr || !sup) break;
                uint64_t sup_bits = guest_read_u64(ctx, sup + 32, &derr);
                if (derr || !(sup_bits & 0x3ULL)) break;
                cur = sup;
            }
        }
    }

    e->meta = meta;
    e->destroy_fn = destroy_fn;
    e->resolved_type = resolved_type;
    e->unwrapped_cls = unwrapped_cls;
    e->is_swift_rc = is_swift_rc;
    e->is_class = is_class;
    return e;
}

void swift_shim_dealloc_object(SwiftShimCtx *ctx, uint64_t obj, uint64_t allocated_size, uint64_t align_mask) {
    (void)allocated_size;
    (void)align_mask;
    if (!obj || (obj & OBJC_TAG_BIT)) return;
    uint64_t ptr = obj & BRIDGE_PTR_MASK;
    uint8_t *fast = arena_ptr(ctx, ptr, 16);
    if (__builtin_expect(fast != NULL, 1)) {
        uint64_t rc;
        memcpy(&rc, fast + 8, 8);
        if (__builtin_expect(!(rc & RC_USE_SLOW), 1)) {
            uint32_t unowned = (uint32_t)((rc & RC_UNOWNED_MASK) >> 1);
            if (__builtin_expect(unowned > 1, 0)) {
                uint64_t next_rc = (rc & ~RC_UNOWNED_MASK) | (((uint64_t)(unowned - 1)) << 1);
                memcpy(fast + 8, &next_rc, 8);
                return;
            }
            uint64_t z = rc & ~RC_UNOWNED_MASK;
            memcpy(fast + 8, &z, 8);
            arena_free_object(ctx, ptr);
            return;
        }
        if ((uint32_t)rc == 0xFFFFFFFFU) return;
        arena_free_object(ctx, ptr);
        return;
    }
    int err = 0;
    uint64_t rc = guest_read_u64(ctx, ptr + 8, &err);
    if (err) return;
    if (rc & RC_USE_SLOW) {
        if ((uint32_t)rc == 0xFFFFFFFFU) return; /* Immortal */
        arena_free_object(ctx, ptr);
        return;
    }
    uint32_t unowned = (uint32_t)((rc & RC_UNOWNED_MASK) >> 1);
    if (unowned > 1) {
        /* Outstanding unowned references keep the storage block until unowned drops to 0. */
        uint64_t next_rc = (rc & ~RC_UNOWNED_MASK) | (((uint64_t)(unowned - 1)) << 1);
        guest_write_u64(ctx, ptr + 8, next_rc);
        return;
    }
    guest_write_u64(ctx, ptr + 8, rc & ~RC_UNOWNED_MASK);
    arena_free_object(ctx, ptr);
}

void swift_shim_dealloc_class_instance(SwiftShimCtx *ctx, uint64_t obj, uint64_t allocated_size, uint64_t align_mask) {
    swift_shim_dealloc_object(ctx, obj, allocated_size, align_mask);
}

/* -------------------------------------------------------------------------
 * 2. swift_retain / swift_retain_n / swift_release / swift_release_n / tryRetain / isUnique
 * ------------------------------------------------------------------------- */
uint64_t swift_shim_retain_n(SwiftShimCtx *ctx, uint64_t obj, uint32_t n) {
    if (!obj || (obj & OBJC_TAG_BIT)) return obj;
    uint64_t ptr = obj & BRIDGE_PTR_MASK;
    if (n == 0) return ptr;

    uint8_t *fast = arena_ptr(ctx, ptr, 16);
    if (__builtin_expect(fast != NULL, 1)) {
        uint64_t rc;
        memcpy(&rc, fast + 8, 8);
        if (__builtin_expect(!(rc & RC_USE_SLOW), 1)) {
            rc += ((uint64_t)n) << 33;
            memcpy(fast + 8, &rc, 8);
            return ptr;
        }
        if ((uint32_t)rc == 0xFFFFFFFFU) return ptr;
        uint64_t side = ((rc & RC_SIDE_MASK) << 3) & VA_MASK;
        int err = 0;
        uint64_t s_rc = guest_read_u64(ctx, side + 16, &err);
        if (!err) guest_write_u64(ctx, side + 16, s_rc + (((uint64_t)n) << 33));
        return ptr;
    }

    int err = 0;
    uint64_t rc = guest_read_u64(ctx, ptr + 8, &err);
    if (err) return ptr;
    if (!(rc & RC_USE_SLOW)) {
        guest_write_u64(ctx, ptr + 8, rc + (((uint64_t)n) << 33));
        return ptr;
    }
    if ((uint32_t)rc == 0xFFFFFFFFU) return ptr;
    uint64_t side = ((rc & RC_SIDE_MASK) << 3) & VA_MASK;
    uint64_t s_rc = guest_read_u64(ctx, side + 16, &err);
    if (!err) guest_write_u64(ctx, side + 16, s_rc + (((uint64_t)n) << 33));
    return ptr;
}

uint64_t swift_shim_retain(SwiftShimCtx *ctx, uint64_t obj) {
    return swift_shim_retain_n(ctx, obj, 1);
}

/* Returns 0 when handled completely in C (including direct C dealloc when destroy==0 or is a shim dealloc thunk),
 * or returns a guest ARM64 `destroy` function pointer that must be invoked with swiftself = ptr. */
uint64_t swift_shim_release_n(SwiftShimCtx *ctx, uint64_t obj, uint32_t n) {
    if (!obj || (obj & OBJC_TAG_BIT) || n == 0) return 0;
    uint64_t ptr = obj & BRIDGE_PTR_MASK;
    uint64_t delta = ((uint64_t)n) << 33;

    uint8_t *fast = arena_ptr(ctx, ptr, 16);
    uint64_t rc = 0;
    if (__builtin_expect(fast != NULL, 1)) {
        memcpy(&rc, fast + 8, 8);
        if (__builtin_expect(!(rc & RC_USE_SLOW), 1)) {
            if (__builtin_expect(rc & RC_IS_DEINITING, 0)) return 0;
            uint64_t extra = (rc >> 33) & 0x3FFFFFFFULL;
            if (__builtin_expect(extra >= (uint64_t)n, 1)) {
                rc -= delta;
                memcpy(fast + 8, &rc, 8);
                return 0;
            }
            /* Final strong reference dropped -> set IsDeiniting (bit 32) and zero StrongExtraRefCount. */
            uint64_t deinit_rc = (rc & 0xFFFFFFFFULL) | RC_IS_DEINITING;
            memcpy(fast + 8, &deinit_rc, 8);
            uint64_t meta = 0;
            memcpy(&meta, fast, 8);
            meta &= SWIFT_ISA_MASK;
            const struct MetaCacheEntry *mc = lookup_meta_info(ctx, meta);
            uint64_t destroy_fn = mc ? mc->destroy_fn : 0;
            if (!destroy_fn || is_dealloc_target(ctx, destroy_fn)) {
                swift_shim_dealloc_class_instance(ctx, ptr, 0, 7);
                return 0;
            }
            return destroy_fn;
        }
    } else {
        int err = 0;
        rc = guest_read_u64(ctx, ptr + 8, &err);
        if (err) return 0;
        if (!(rc & RC_USE_SLOW)) {
            if (rc & RC_IS_DEINITING) return 0;
            uint64_t extra = (rc >> 33) & 0x3FFFFFFFULL;
            if (extra >= (uint64_t)n) {
                guest_write_u64(ctx, ptr + 8, rc - delta);
                return 0;
            }
            uint64_t deinit_rc = (rc & 0xFFFFFFFFULL) | RC_IS_DEINITING;
            guest_write_u64(ctx, ptr + 8, deinit_rc);
            uint64_t meta = guest_read_u64(ctx, ptr, &err) & SWIFT_ISA_MASK;
            const struct MetaCacheEntry *mc = lookup_meta_info(ctx, meta);
            uint64_t destroy_fn = mc ? mc->destroy_fn : 0;
            if (!destroy_fn || is_dealloc_target(ctx, destroy_fn)) {
                swift_shim_dealloc_class_instance(ctx, ptr, 0, 7);
                return 0;
            }
            return destroy_fn;
        }
    }

    /* Slow RC: immortal or side-table */
    if ((uint32_t)rc == 0xFFFFFFFFU) return 0;
    uint64_t side = ((rc & RC_SIDE_MASK) << 3) & VA_MASK;
    int err = 0;
    uint64_t s_rc = guest_read_u64(ctx, side + 16, &err);
    if (err || (s_rc & RC_IS_DEINITING)) return 0;
    uint64_t extra = (s_rc >> 33) & 0x1FFFFFFFULL;
    if (extra >= (uint64_t)n) {
        guest_write_u64(ctx, side + 16, s_rc - delta);
        return 0;
    }
    uint64_t deinit_s_rc = (s_rc & 0xFFFFFFFFULL) | RC_IS_DEINITING | (s_rc & (3ULL << 62));
    guest_write_u64(ctx, side + 16, deinit_s_rc);
    uint64_t meta = guest_read_u64(ctx, ptr, &err) & SWIFT_ISA_MASK;
    const struct MetaCacheEntry *mc = lookup_meta_info(ctx, meta);
    uint64_t destroy_fn = mc ? mc->destroy_fn : 0;
    if (!destroy_fn || is_dealloc_target(ctx, destroy_fn)) {
        swift_shim_dealloc_class_instance(ctx, ptr, 0, 7);
        return 0;
    }
    return destroy_fn;
}

uint64_t swift_shim_release(SwiftShimCtx *ctx, uint64_t obj) {
    return swift_shim_release_n(ctx, obj, 1);
}

uint64_t swift_shim_try_retain(SwiftShimCtx *ctx, uint64_t obj) {
    if (!obj || (obj & OBJC_TAG_BIT)) return obj;
    uint64_t ptr = obj & BRIDGE_PTR_MASK;
    int err = 0;
    uint64_t rc = guest_read_u64(ctx, ptr + 8, &err);
    if (err) return 0;

    if (!(rc & RC_USE_SLOW)) {
        if ((rc & RC_IS_DEINITING) || (rc & RC_UNOWNED_MASK) == 0) {
            return 0;
        }
        guest_write_u64(ctx, ptr + 8, rc + RC_STRONG_ONE);
        return ptr;
    }
    if ((uint32_t)rc == 0xFFFFFFFFU) return ptr; /* Immortal */
    uint64_t side = ((rc & RC_SIDE_MASK) << 3) & VA_MASK;
    uint64_t s_rc = guest_read_u64(ctx, side + 16, &err);
    if (err || (s_rc & RC_IS_DEINITING)) return 0;
    guest_write_u64(ctx, side + 16, s_rc + RC_STRONG_ONE);
    return ptr;
}

static int is_swift_refcounted_isa(SwiftShimCtx *ctx, uint64_t isa) {
    if (!isa) return 1;
    const struct MetaCacheEntry *mc = lookup_meta_info(ctx, isa);
    return mc ? (int)mc->is_swift_rc : 1;
}

uint32_t swift_shim_is_uniquely_referenced_nonnull(SwiftShimCtx *ctx, uint64_t obj) {
    if (!obj || (obj & OBJC_TAG_BIT)) return 0;
    uint64_t ptr = obj & BRIDGE_PTR_MASK;
    uint8_t *fast = arena_ptr(ctx, ptr, 16);
    if (__builtin_expect(fast != NULL, 1)) {
        uint64_t isa, rc;
        memcpy(&isa, fast, 8);
        memcpy(&rc, fast + 8, 8);
        isa &= SWIFT_ISA_MASK;
        const struct MetaCacheEntry *mc = lookup_meta_info(ctx, isa);
        if (mc && !mc->is_swift_rc) return 0U;
        if (__builtin_expect(!(rc & RC_USE_SLOW), 1)) {
            return (rc >> 32) == 0 ? 1U : 0U;
        }
        if ((uint32_t)rc == 0xFFFFFFFFU) return 0U;
        int err = 0;
        uint64_t side = ((rc & RC_SIDE_MASK) << 3) & VA_MASK;
        uint64_t s_rc = guest_read_u64(ctx, side + 16, &err);
        if (err) return 0U;
        return ((s_rc & RC_SIDE_MASK) >> 32) == 0 ? 1U : 0U;
    }
    int err = 0;
    uint64_t isa = guest_read_u64(ctx, ptr, &err) & SWIFT_ISA_MASK;
    if (err) return 0;
    if (!is_swift_refcounted_isa(ctx, isa)) {
        return 0;
    }
    uint64_t rc = guest_read_u64(ctx, ptr + 8, &err);
    if (err) return 0;
    if (!(rc & RC_USE_SLOW)) {
        return (rc >> 32) == 0 ? 1U : 0U;
    }
    if ((uint32_t)rc == 0xFFFFFFFFU) return 0U; /* Immortal is shared, never uniquely referenced */
    uint64_t side = ((rc & RC_SIDE_MASK) << 3) & VA_MASK;
    uint64_t s_rc = guest_read_u64(ctx, side + 16, &err);
    if (err) return 0U;
    return ((s_rc & RC_SIDE_MASK) >> 32) == 0 ? 1U : 0U;
}

/* -------------------------------------------------------------------------
 * 3. swift_bridgeObjectRetain / swift_bridgeObjectRelease
 * ------------------------------------------------------------------------- */
uint64_t swift_shim_bridge_retain(SwiftShimCtx *ctx, uint64_t raw, int *used_guest_objc) {
    if (used_guest_objc) *used_guest_objc = 0;
    if (!raw || (raw & OBJC_TAG_BIT)) {
        return raw;
    }
    if (raw & BRIDGE_OBJC_BIT) {
        ctx->stats.objc_retains++;
        if (ctx->objc_retain_addr && used_guest_objc) {
            *used_guest_objc = 1;
            return raw;
        }
        host_objc_adjust(ctx, raw & BRIDGE_PTR_MASK, 1);
        return raw;
    }
    /* Native Swift HeapObject with optional spare bits: retain underlying ptr, preserve raw BridgeObject bits! */
    swift_shim_retain_n(ctx, raw & BRIDGE_PTR_MASK, 1);
    return raw;
}

/* Returns destroy_fn if native Swift object hit strong count 0 and has a guest destroy fn. */
uint64_t swift_shim_bridge_release(SwiftShimCtx *ctx, uint64_t raw, int *used_guest_objc) {
    if (used_guest_objc) *used_guest_objc = 0;
    if (!raw || (raw & OBJC_TAG_BIT)) {
        return 0;
    }
    if (raw & BRIDGE_OBJC_BIT) {
        ctx->stats.objc_releases++;
        if (ctx->objc_release_addr && used_guest_objc) {
            *used_guest_objc = 1;
            return 0;
        }
        host_objc_adjust(ctx, raw & BRIDGE_PTR_MASK, -1);
        return 0;
    }
    return swift_shim_release_n(ctx, raw & BRIDGE_PTR_MASK, 1);
}

/* -------------------------------------------------------------------------
 * 4. swift_getObjectType
 * ------------------------------------------------------------------------- */
static uint64_t get_or_create_objc_class_wrapper(SwiftShimCtx *ctx, uint64_t objc_cls) {
    uint64_t h = mix64(objc_cls);
    for (uint32_t probe = 0; probe < OBJC_WRAP_CACHE_SIZE; probe++) {
        uint32_t slot = (uint32_t)((h + probe) & OBJC_WRAP_CACHE_MASK);
        if (ctx->wrap_cache[slot].objc_cls == objc_cls) {
            return ctx->wrap_cache[slot].wrapper_meta;
        }
        if (ctx->wrap_cache[slot].objc_cls == 0) {
            /* Layout: [-16]=destroy(0), [-8]=vwtable(0), [+0]=Kind(0x305=773), [+8]=Class(objc_cls) */
            uint64_t block = arena_alloc_permanent(ctx, 32);
            if (!block) return objc_cls;
            uint64_t meta_addr = block + 16;
            uint64_t *words = (uint64_t *)arena_ptr(ctx, block, 32);
            words[0] = 0;
            words[1] = 0;
            words[2] = 0x305ULL; /* MetadataKind::ObjCClassWrapper == 773 */
            words[3] = objc_cls;
            ctx->wrap_cache[slot].objc_cls = objc_cls;
            ctx->wrap_cache[slot].wrapper_meta = meta_addr;
            return meta_addr;
        }
    }
    return objc_cls;
}

uint64_t swift_shim_get_object_type(SwiftShimCtx *ctx, uint64_t obj) {
    if (!obj || (obj & OBJC_TAG_BIT)) return 0;
    uint64_t ptr = obj & BRIDGE_PTR_MASK;
    uint64_t isa = 0;
    uint8_t *fast = arena_ptr(ctx, ptr, 8);
    if (__builtin_expect(fast != NULL, 1)) {
        memcpy(&isa, fast, 8);
    } else {
        int err = 0;
        isa = guest_read_u64(ctx, ptr, &err);
        if (err) return 0;
    }
    isa &= SWIFT_ISA_MASK;
    if (!isa) return 0;
    const struct MetaCacheEntry *mc = lookup_meta_info(ctx, isa);
    return mc ? mc->resolved_type : isa;
}

/* -------------------------------------------------------------------------
 * 5. swift_conformsToProtocol
 * ------------------------------------------------------------------------- */
void swift_shim_cache_conformance(SwiftShimCtx *ctx, uint64_t type_meta, uint64_t proto_desc, uint64_t witness_table) {
    uint64_t h = mix64(type_meta ^ (proto_desc * 0x9e3779b97f4a7c15ULL));
    for (uint32_t probe = 0; probe < CONF_CACHE_SIZE; probe++) {
        uint32_t slot = (uint32_t)((h + probe) & CONF_CACHE_MASK);
        if (ctx->conf_cache[slot].witness_table == ~0ULL ||
            (ctx->conf_cache[slot].type_meta == type_meta && ctx->conf_cache[slot].proto_desc == proto_desc)) {
            ctx->conf_cache[slot].type_meta = type_meta;
            ctx->conf_cache[slot].proto_desc = proto_desc;
            ctx->conf_cache[slot].witness_table = witness_table;
            return;
        }
    }
}

uint64_t swift_shim_conforms_to_protocol(SwiftShimCtx *ctx, uint64_t type_meta, uint64_t proto_desc) {
    type_meta &= VA_MASK;
    proto_desc &= VA_MASK;
    if (!type_meta || !proto_desc) return 0;

    uint64_t h = mix64(type_meta ^ (proto_desc * 0x9e3779b97f4a7c15ULL));
    for (uint32_t probe = 0; probe < 16; probe++) {
        uint32_t slot = (uint32_t)((h + probe) & CONF_CACHE_MASK);
        uint64_t wt = ctx->conf_cache[slot].witness_table;
        if (wt == ~0ULL) break;
        if (ctx->conf_cache[slot].type_meta == type_meta && ctx->conf_cache[slot].proto_desc == proto_desc) {
            ctx->stats.conformance_cache_hits++;
            return wt;
        }
    }

    ctx->stats.conformance_cache_misses++;
    uint64_t resolved = 0;
    if (ctx->conformance_cb) {
        resolved = ctx->conformance_cb(ctx->shim_id, type_meta, proto_desc);
    }
    swift_shim_cache_conformance(ctx, type_meta, proto_desc, resolved);
    return resolved;
}

/* -------------------------------------------------------------------------
 * 6. swift_dynamicCast
 * ------------------------------------------------------------------------- */
static uint64_t unwrap_class_metadata(SwiftShimCtx *ctx, uint64_t meta, int *is_class_out) {
    const struct MetaCacheEntry *mc = lookup_meta_info(ctx, meta);
    if (!mc) {
        *is_class_out = 0;
        return 0;
    }
    *is_class_out = (int)mc->is_class;
    return mc->unwrapped_cls;
}

static int class_inherits_from(SwiftShimCtx *ctx, uint64_t sub_cls, uint64_t target_cls) {
    sub_cls &= SWIFT_ISA_MASK;
    target_cls &= SWIFT_ISA_MASK;
    if (sub_cls == target_cls) return 1;
    uint32_t slot = (uint32_t)(mix64(sub_cls ^ (target_cls * 0x9e3779b97f4a7c15ULL)) & CAST_CACHE_MASK);
    struct CastCacheEntry *ce = &ctx->cast_cache[slot];
    if (__builtin_expect(ce->dyn_cls == sub_cls && ce->dst_cls == target_cls, 1)) {
        return (int)ce->inherits;
    }
    uint64_t cur = sub_cls;
    uint8_t found = 0;
    for (int depth = 0; depth < 128 && cur; depth++) {
        if (cur == target_cls) {
            found = 1;
            break;
        }
        int err = 0;
        uint64_t sup = guest_read_u64(ctx, cur + 8, &err) & SWIFT_ISA_MASK;
        if (err || sup == cur) break;
        cur = sup;
    }
    ce->dyn_cls = sub_cls;
    ce->dst_cls = target_cls;
    ce->inherits = found;
    return (int)found;
}

uint32_t swift_shim_dynamic_cast(
    SwiftShimCtx *ctx,
    uint64_t dest,
    uint64_t src,
    uint64_t src_type,
    uint64_t target_type,
    uint64_t flags,
    uint64_t *destroy_out
) {
    if (destroy_out) *destroy_out = 0;
    dest &= VA_MASK;
    src &= VA_MASK;
    src_type &= VA_MASK;
    target_type &= VA_MASK;
    if (!dest || !src || !src_type || !target_type) return 0;

    int src_is_cls = 0, dst_is_cls = 0;
    (void)unwrap_class_metadata(ctx, src_type, &src_is_cls);
    uint64_t dst_cls = unwrap_class_metadata(ctx, target_type, &dst_is_cls);

    /* Fast Path A: Class -> Class (covers Swift classes, ObjC classes, upcasts, downcasts) */
    if (src_is_cls && dst_is_cls) {
        int err = 0;
        uint64_t obj = guest_read_u64(ctx, src, &err);
        if (err || !obj) {
            if (flags & 0x1ULL) ctx->last_error = -3; /* Unconditional cast failed */
            return 0;
        }
        uint64_t dyn_cls = 0;
        if (!(obj & OBJC_TAG_BIT)) {
            dyn_cls = guest_read_u64(ctx, obj & BRIDGE_PTR_MASK, &err) & SWIFT_ISA_MASK;
        }
        if (dyn_cls && class_inherits_from(ctx, dyn_cls, dst_cls)) {
            guest_write_u64(ctx, dest, obj);
            if (!(flags & 0x2ULL)) { /* !TakeOnSuccess -> retain copy */
                if (is_swift_refcounted_isa(ctx, dyn_cls)) {
                    swift_shim_retain_n(ctx, obj, 1);
                } else {
                    host_objc_adjust(ctx, obj, 1);
                }
            }
            return 1;
        }
        /* Cast failed */
        if (flags & 0x4ULL) { /* DestroyOnFailure */
            if (dyn_cls && is_swift_refcounted_isa(ctx, dyn_cls)) {
                uint64_t dfn = swift_shim_release_n(ctx, obj, 1);
                if (destroy_out) *destroy_out = dfn;
            } else {
                host_objc_adjust(ctx, obj, -1);
            }
        }
        if (flags & 0x1ULL) ctx->last_error = -3;
        return 0;
    }

    /* Fast Path B: Identical non-class value metadata (copy or take via ValueWitnessTable size) */
    if (src_type == target_type) {
        int err = 0;
        uint64_t vwt = guest_read_u64(ctx, src_type - 8, &err) & VA_MASK;
        size_t sz = 8;
        if (!err && vwt) {
            uint64_t raw_sz = guest_read_u64(ctx, vwt + 64, &err);
            if (!err && raw_sz <= 4096) sz = (size_t)raw_sz;
        }
        if (sz > 0 && dest != src) {
            uint8_t stack_buf[256];
            uint8_t *tmp = sz <= sizeof(stack_buf) ? stack_buf : (uint8_t *)malloc(sz);
            if (tmp) {
                if (guest_read(ctx, src, tmp, sz) == 0) {
                    guest_write(ctx, dest, tmp, sz);
                }
                if (tmp != stack_buf) free(tmp);
            }
        }
        return 1;
    }

    /* General Path: Existential / Any / Protocol / Metatype / Optional handled via Python callback */
    if (ctx->dynamic_cast_cb) {
        int ok = ctx->dynamic_cast_cb(ctx->shim_id, dest, src, src_type, target_type, flags);
        if (!ok && (flags & 0x1ULL)) ctx->last_error = -3;
        return ok ? 1U : 0U;
    }
    return 0;
}

/* -------------------------------------------------------------------------
 * In-line Unicorn UC_HOOK_CODE C Dispatchers (zero Python exit on hot path!)
 * ------------------------------------------------------------------------- */
static void dispatch_op(SwiftShimCtx *ctx, void *uc, int op_id, int needs_set_pc) {
    ctx->uc = uc;
    ctx->stats.call_counts[op_id & 15]++;

    switch (op_id) {
        case OP_RETAIN: {
            uint64_t x0 = 0;
            ctx->uc_reg_read(uc, ctx->regs.x0, &x0);
            uint64_t res = swift_shim_retain_n(ctx, x0, 1);
            if (res != x0) ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_RETAIN_N: {
            uint64_t x0 = 0, x1 = 0;
            int r_ids[2] = { ctx->regs.x0, ctx->regs.x1 };
            void *r_vals[2] = { &x0, &x1 };
            ctx->uc_reg_read_batch(uc, r_ids, r_vals, 2);
            uint64_t res = swift_shim_retain_n(ctx, x0, (uint32_t)x1);
            if (res != x0) ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_RELEASE: {
            uint64_t x0 = 0;
            ctx->uc_reg_read(uc, ctx->regs.x0, &x0);
            uint64_t destroy_fn = swift_shim_release_n(ctx, x0, 1);
            if (__builtin_expect(destroy_fn != 0, 0)) {
                uint64_t ptr = x0 & BRIDGE_PTR_MASK;
                int w_ids[2] = { ctx->regs.x16, ctx->regs.x17 };
                void *w_vals[2] = { &destroy_fn, &ptr };
                ctx->uc_reg_write_batch(uc, w_ids, w_vals, 2);
                if (needs_set_pc) {
                    uint64_t tramp = ctx->destroy_trampoline;
                    ctx->uc_reg_write(uc, ctx->regs.pc, &tramp);
                }
                return;
            }
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_RELEASE_N: {
            uint64_t x0 = 0, x1 = 0;
            int r_ids[2] = { ctx->regs.x0, ctx->regs.x1 };
            void *r_vals[2] = { &x0, &x1 };
            ctx->uc_reg_read_batch(uc, r_ids, r_vals, 2);
            uint64_t destroy_fn = swift_shim_release_n(ctx, x0, (uint32_t)x1);
            if (__builtin_expect(destroy_fn != 0, 0)) {
                uint64_t ptr = x0 & BRIDGE_PTR_MASK;
                int w_ids[2] = { ctx->regs.x16, ctx->regs.x17 };
                void *w_vals[2] = { &destroy_fn, &ptr };
                ctx->uc_reg_write_batch(uc, w_ids, w_vals, 2);
                if (needs_set_pc) {
                    uint64_t tramp = ctx->destroy_trampoline;
                    ctx->uc_reg_write(uc, ctx->regs.pc, &tramp);
                }
                return;
            }
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_ALLOC_OBJECT: {
            uint64_t x0 = 0, x1 = 0, x2 = 0;
            int r_ids[3] = { ctx->regs.x0, ctx->regs.x1, ctx->regs.x2 };
            void *r_vals[3] = { &x0, &x1, &x2 };
            ctx->uc_reg_read_batch(uc, r_ids, r_vals, 3);
            uint64_t res = swift_shim_alloc_object(ctx, x0, x1, x2);
            ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_DEALLOC_OBJECT: {
            uint64_t x0 = 0, x1 = 0, x2 = 0;
            int r_ids[3] = { ctx->regs.x0, ctx->regs.x1, ctx->regs.x2 };
            void *r_vals[3] = { &x0, &x1, &x2 };
            ctx->uc_reg_read_batch(uc, r_ids, r_vals, 3);
            swift_shim_dealloc_object(ctx, x0, x1, x2);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_DEALLOC_CLASS_INSTANCE: {
            uint64_t x0 = 0, x1 = 0, x2 = 0;
            int r_ids[3] = { ctx->regs.x0, ctx->regs.x1, ctx->regs.x2 };
            void *r_vals[3] = { &x0, &x1, &x2 };
            ctx->uc_reg_read_batch(uc, r_ids, r_vals, 3);
            if (x0 && !(x0 & OBJC_TAG_BIT) && ctx->objc_destruct_addr) {
                int err = 0;
                uint64_t rc = guest_read_u64(ctx, (x0 & BRIDGE_PTR_MASK) + 8, &err);
                if (!err && !(rc & RC_USE_SLOW) && !(rc & RC_PURE_SWIFT)) {
                    uint64_t destruct = ctx->objc_destruct_addr;
                    uint64_t tramp = ctx->objc_destruct_trampoline;
                    int w_ids[3] = { ctx->regs.x8, ctx->regs.x16, ctx->regs.x17 };
                    void *w_vals[3] = { &destruct, &x1, &x2 };
                    ctx->uc_reg_write_batch(uc, w_ids, w_vals, 3);
                    ctx->uc_reg_write(uc, ctx->regs.pc, &tramp);
                    return;
                }
            }
            swift_shim_dealloc_class_instance(ctx, x0, x1, x2);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_TRY_RETAIN: {
            uint64_t x0 = 0;
            ctx->uc_reg_read(uc, ctx->regs.x0, &x0);
            uint64_t res = swift_shim_try_retain(ctx, x0);
            ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_IS_UNIQUELY_REFERENCED: {
            uint64_t x0 = 0;
            ctx->uc_reg_read(uc, ctx->regs.x0, &x0);
            uint64_t res = (uint64_t)swift_shim_is_uniquely_referenced_nonnull(ctx, x0);
            ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_BRIDGE_RETAIN: {
            uint64_t x0 = 0;
            ctx->uc_reg_read(uc, ctx->regs.x0, &x0);
            int use_guest_objc = 0;
            uint64_t res = swift_shim_bridge_retain(ctx, x0, &use_guest_objc);
            if (use_guest_objc) {
                uint64_t untagged = x0 & BRIDGE_PTR_MASK;
                uint64_t fn = ctx->objc_retain_addr;
                uint64_t tramp = ctx->objc_retain_trampoline;
                int w_ids[3] = { ctx->regs.x0, ctx->regs.x16, ctx->regs.x17 };
                void *w_vals[3] = { &untagged, &x0, &fn };
                ctx->uc_reg_write_batch(uc, w_ids, w_vals, 3);
                ctx->uc_reg_write(uc, ctx->regs.pc, &tramp);
                return;
            }
            if (res != x0) ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_BRIDGE_RELEASE: {
            uint64_t x0 = 0;
            ctx->uc_reg_read(uc, ctx->regs.x0, &x0);
            int use_guest_objc = 0;
            uint64_t destroy_fn = swift_shim_bridge_release(ctx, x0, &use_guest_objc);
            if (use_guest_objc) {
                uint64_t untagged = x0 & BRIDGE_PTR_MASK;
                uint64_t fn = ctx->objc_release_addr;
                ctx->uc_reg_write(uc, ctx->regs.x0, &untagged);
                ctx->uc_reg_write(uc, ctx->regs.pc, &fn);
                return;
            }
            if (__builtin_expect(destroy_fn != 0, 0)) {
                uint64_t ptr = x0 & BRIDGE_PTR_MASK;
                uint64_t tramp = ctx->destroy_trampoline;
                int w_ids[2] = { ctx->regs.x16, ctx->regs.x17 };
                void *w_vals[2] = { &destroy_fn, &ptr };
                ctx->uc_reg_write_batch(uc, w_ids, w_vals, 2);
                ctx->uc_reg_write(uc, ctx->regs.pc, &tramp);
                return;
            }
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_GET_OBJECT_TYPE: {
            uint64_t x0 = 0;
            ctx->uc_reg_read(uc, ctx->regs.x0, &x0);
            uint64_t res = swift_shim_get_object_type(ctx, x0);
            ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_CONFORMS_TO_PROTOCOL: {
            uint64_t x0 = 0, x1 = 0;
            int r_ids[2] = { ctx->regs.x0, ctx->regs.x1 };
            void *r_vals[2] = { &x0, &x1 };
            ctx->uc_reg_read_batch(uc, r_ids, r_vals, 2);
            uint64_t res = swift_shim_conforms_to_protocol(ctx, x0, x1);
            ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        case OP_DYNAMIC_CAST: {
            uint64_t x0 = 0, x1 = 0, x2 = 0, x3 = 0, x4 = 0;
            int r_ids[5] = { ctx->regs.x0, ctx->regs.x1, ctx->regs.x2, ctx->regs.x3, ctx->regs.x4 };
            void *r_vals[5] = { &x0, &x1, &x2, &x3, &x4 };
            ctx->uc_reg_read_batch(uc, r_ids, r_vals, 5);
            uint64_t destroy_fn = 0;
            uint64_t res = (uint64_t)swift_shim_dynamic_cast(ctx, x0, x1, x2, x3, x4, &destroy_fn);
            if (ctx->last_error == -3) {
                ctx->uc_emu_stop(uc);
                return;
            }
            ctx->uc_reg_write(uc, ctx->regs.x0, &res);
            if (destroy_fn != 0) {
                int err = 0;
                uint64_t obj = guest_read_u64(ctx, x1, &err) & BRIDGE_PTR_MASK;
                uint64_t tramp = ctx->destroy_trampoline;
                int w_ids[2] = { ctx->regs.x16, ctx->regs.x17 };
                void *w_vals[2] = { &destroy_fn, &obj };
                ctx->uc_reg_write_batch(uc, w_ids, w_vals, 2);
                ctx->uc_reg_write(uc, ctx->regs.pc, &tramp);
                return;
            }
            if (needs_set_pc) {
                uint64_t lr = 0;
                ctx->uc_reg_read(uc, ctx->regs.lr, &lr);
                ctx->uc_reg_write(uc, ctx->regs.pc, &lr);
            }
            return;
        }
        default:
            return;
    }
}

/* UC_HOOK_BLOCK handler for our dedicated thunk stub page (32-byte aligned slots, needs_set_pc = 0).
 * Using UC_HOOK_BLOCK instead of UC_HOOK_CODE avoids Unicorn's O(N) walk over 200+ libdyld
 * UC_HOOK_CODE entries on every Swift runtime call.
 * Slots 5 (OP_RELEASE) and 6 (OP_RELEASE_N) execute `mov x16,#0; b #4` in TB1 (+0), then enter
 * TB2 (+8) where this block hook fires right before `cbz x16,#8; b destroy_trampoline; ret`. */
static void swift_shim_code_hook(void *uc, uint64_t address, uint32_t size, void *user_data) {
    (void)size;
    SwiftShimCtx *ctx = (SwiftShimCtx *)user_data;
    uint64_t offset = address - ctx->thunk_code_base;
    uint64_t idx = offset >> 5;
    uint64_t sub = offset & 0x1FULL;
    if (idx < 14) {
        if ((idx == OP_RELEASE || idx == OP_RELEASE_N) ? (sub == 8) : (sub == 0)) {
            dispatch_op(ctx, uc, (int)idx, 0);
        }
    }
}

/* Hook for direct interception of dyld_shared_cache libswiftCore entry addresses -> needs_set_pc = 1 */
static void swift_shim_cache_hook(void *uc, uint64_t address, uint32_t size, void *user_data) {
    (void)size;
    SwiftShimCtx *ctx = (SwiftShimCtx *)user_data;
    for (int i = 0; i < ctx->intercept_count; i++) {
        if (ctx->intercepts[i].address == address) {
            dispatch_op(ctx, uc, ctx->intercepts[i].op_id, 1);
            return;
        }
    }
}

uintptr_t swift_shim_code_hook_fn_ptr(void) {
    return (uintptr_t)&swift_shim_code_hook;
}

uintptr_t swift_shim_cache_hook_fn_ptr(void) {
    return (uintptr_t)&swift_shim_cache_hook;
}
"""

_NATIVE_LIB = None
_NATIVE_FFI = None
_COMPILE_LOCK = threading.Lock()
_ACTIVE_SHIMS: Dict[int, weakref.ReferenceType] = {}
_NEXT_SHIM_ID = 1


def _load_native_module():
    """Compile (once per C source hash) and load the cffi x86-64 Swift shim shared library."""
    global _NATIVE_LIB, _NATIVE_FFI
    if _NATIVE_LIB is not None:
        return _NATIVE_FFI, _NATIVE_LIB
    with _COMPILE_LOCK:
        if _NATIVE_LIB is not None:
            return _NATIVE_FFI, _NATIVE_LIB
        import cffi
        import importlib.util

        digest = hashlib.sha256((_CFFI_CDEF + _CFFI_SOURCE).encode('utf-8')).hexdigest()[:16]
        cache_dir = Path(os.environ.get('LUMENWING_HELPER_DIR') or (Path.home() / '.cache' / 'macrun'))
        cache_dir.mkdir(parents=True, exist_ok=True)
        mod_name = f'_macrun_swift_shim_{digest}'

        existing = sorted(cache_dir.glob(f'{mod_name}*.so'))
        if not existing:
            build_dir = cache_dir / f'build_{mod_name}_{os.getpid()}'
            build_dir.mkdir(parents=True, exist_ok=True)
            ffi_builder = cffi.FFI()
            ffi_builder.cdef(_CFFI_CDEF)
            ffi_builder.set_source(
                mod_name,
                _CFFI_SOURCE,
                extra_compile_args=['-O3', '-fPIC', '-Wall', '-Wextra'],
            )
            built_so = Path(ffi_builder.compile(tmpdir=str(build_dir), verbose=False))
            target_so = cache_dir / built_so.name
            os.replace(built_so, target_so)
            existing = [target_so]

        spec = importlib.util.spec_from_file_location(mod_name, str(existing[0]))
        compiled = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(compiled)
        _NATIVE_FFI = compiled.ffi
        _NATIVE_LIB = compiled.lib
        return _NATIVE_FFI, _NATIVE_LIB


_CALLBACK_REFS = {}


def _ensure_callbacks(ffi):
    """Create persistent cffi C callback trampolines for cold-miss conformance & existential casts."""
    if 'conformance' in _CALLBACK_REFS:
        return _CALLBACK_REFS['conformance'], _CALLBACK_REFS['dynamic_cast']

    @ffi.callback('uint64_t(uint64_t, uint64_t, uint64_t)')
    def _on_conformance_miss(shim_id: int, type_meta: int, proto_desc: int) -> int:
        ref = _ACTIVE_SHIMS.get(int(shim_id))
        shim = ref() if ref is not None else None
        if shim is None:
            return 0
        try:
            return shim._resolve_conformance_cold(int(type_meta), int(proto_desc)) & UINT64_MASK
        except Exception:
            return 0

    @ffi.callback('int(uint64_t, uint64_t, uint64_t, uint64_t, uint64_t, uint64_t)')
    def _on_dynamic_cast_fallback(
        shim_id: int,
        dest: int,
        src: int,
        src_type: int,
        target_type: int,
        flags: int,
    ) -> int:
        ref = _ACTIVE_SHIMS.get(int(shim_id))
        shim = ref() if ref is not None else None
        if shim is None:
            return 0
        try:
            return 1 if shim._dynamic_cast_fallback(
                int(dest), int(src), int(src_type), int(target_type), int(flags)
            ) else 0
        except Exception:
            return 0

    _CALLBACK_REFS['conformance'] = _on_conformance_miss
    _CALLBACK_REFS['dynamic_cast'] = _on_dynamic_cast_fallback
    return _on_conformance_miss, _on_dynamic_cast_fallback


# ---------------------------------------------------------------------------
# High-Level SwiftShim Controller + Bridge / Shared-Cache Registration
# ---------------------------------------------------------------------------

class SwiftShim:
    """Manages native x86-64 Swift runtime thunks and shared guest arena for one Unicorn `Uc`."""

    def __init__(
        self,
        machine,
        *,
        bridge=None,
        cache=None,
        thunk_code_base: int = DEFAULT_THUNK_CODE_BASE,
        arena_guest_base: int = DEFAULT_ARENA_GUEST_BASE,
        arena_size: int = DEFAULT_ARENA_SIZE,
        hook_shared_cache: bool = True,
    ):
        global _NEXT_SHIM_ID
        import unicorn.unicorn_py3.unicorn as binding
        from unicorn import UC_HOOK_CODE, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE, arm64_const as regs

        self.machine = machine
        self.bridge = bridge
        self.cache = cache if cache is not None else getattr(bridge, 'cache', None)
        self.thunk_code_base = thunk_code_base
        self.thunk_code_size = DEFAULT_THUNK_CODE_SIZE
        self.arena_guest_base = arena_guest_base
        self.arena_size = arena_size
        self.ffi, self.lib = _load_native_module()
        conf_cb, cast_cb = _ensure_callbacks(self.ffi)

        self.shim_id = _NEXT_SHIM_ID
        _NEXT_SHIM_ID += 1
        _ACTIVE_SHIMS[self.shim_id] = weakref.ref(self)

        reg_struct = self.ffi.new(
            'struct SwiftShimRegIds *',
            {
                'x0': regs.UC_ARM64_REG_X0,
                'x1': regs.UC_ARM64_REG_X1,
                'x2': regs.UC_ARM64_REG_X2,
                'x3': regs.UC_ARM64_REG_X3,
                'x4': regs.UC_ARM64_REG_X4,
                'x8': regs.UC_ARM64_REG_X8,
                'x16': regs.UC_ARM64_REG_X16,
                'x17': regs.UC_ARM64_REG_X17,
                'x20': regs.UC_ARM64_REG_X20,
                'lr': regs.UC_ARM64_REG_LR,
                'sp': regs.UC_ARM64_REG_SP,
                'pc': regs.UC_ARM64_REG_PC,
            },
        )

        uclib = binding.uclib
        fn_ptr = lambda f: ctypes.cast(f, ctypes.c_void_p).value
        fn_struct = self.ffi.new(
            'struct SwiftShimFns *',
            {
                'uc_reg_read': fn_ptr(uclib.uc_reg_read),
                'uc_reg_write': fn_ptr(uclib.uc_reg_write),
                'uc_reg_read_batch': fn_ptr(uclib.uc_reg_read_batch),
                'uc_reg_write_batch': fn_ptr(uclib.uc_reg_write_batch),
                'uc_mem_read': fn_ptr(uclib.uc_mem_read),
                'uc_mem_write': fn_ptr(uclib.uc_mem_write),
                'uc_emu_stop': fn_ptr(uclib.uc_emu_stop),
            },
        )

        uc_ptr = ctypes.cast(machine._uch, ctypes.c_void_p).value
        self._ctx = self.lib.swift_shim_create(
            uc_ptr,
            self.shim_id,
            self.thunk_code_base,
            self.arena_guest_base,
            self.arena_size,
            reg_struct,
            fn_struct,
            conf_cb,
            cast_cb,
        )
        if self._ctx == self.ffi.NULL:
            raise MemoryError('Failed to allocate native SwiftShimCtx')

        # 1. Map host-backed Swift heap arena directly into Unicorn via mem_map_ptr.
        arena_host_ptr = int(self.lib.swift_shim_arena_host_ptr(self._ctx))
        machine.mem_map_ptr(
            self.arena_guest_base,
            self.arena_size,
            UC_PROT_READ | UC_PROT_WRITE,
            arena_host_ptr,
        )

        # 2. Map thunk stub (32-byte stride) + helper trampoline executable page.
        from unicorn import UC_HOOK_BLOCK
        machine.mem_map(self.thunk_code_base, self.thunk_code_size, UC_PROT_READ | UC_PROT_WRITE)
        self.thunk_addresses: Dict[str, int] = {}
        for idx, sym in enumerate(TARGET_SYMBOLS):
            slot_addr = self.thunk_code_base + idx * 32
            if idx in (5, 6):
                # +0: mov x16,#0; +4: b #4 (-> +8); +8: cbz x16,#8 (-> +16); +12: b destroy_trampoline; +16: ret
                b_delta = (DESTROY_TRAMPOLINE_OFFSET - (idx * 32 + 12)) >> 2
                slot_bytes = struct.pack(
                    '<5I',
                    0xD2800010,
                    0x14000001,
                    0xB4000050,
                    0x14000000 | (b_delta & 0x3FFFFFF),
                    0xD65F03C0,
                )
                machine.mem_write(slot_addr, slot_bytes)
            else:
                machine.mem_write(slot_addr, ARM64_RET)
            self.thunk_addresses[sym] = slot_addr
            self.thunk_addresses['_' + sym] = slot_addr

        machine.mem_write(self.thunk_code_base + DESTROY_TRAMPOLINE_OFFSET, DESTROY_TRAMPOLINE_BYTES)
        machine.mem_write(self.thunk_code_base + OBJC_RETAIN_TRAMPOLINE_OFFSET, OBJC_RETAIN_TRAMPOLINE_BYTES)
        machine.mem_write(self.thunk_code_base + OBJC_DESTRUCT_TRAMPOLINE_OFFSET, OBJC_DESTRUCT_TRAMPOLINE_BYTES)
        machine.mem_protect(self.thunk_code_base, self.thunk_code_size, UC_PROT_READ | UC_PROT_EXEC)

        # 3. Install direct C UC_HOOK_BLOCK on the thunk stub range (1 hook node in UC_HOOK_BLOCK_IDX).
        self._hook_handles = []
        self._uclib = uclib
        code_hook_ptr = int(self.lib.swift_shim_code_hook_fn_ptr())
        ctx_void_p = int(self.ffi.cast('uintptr_t', self._ctx))
        self._add_c_hook(
            UC_HOOK_BLOCK,
            code_hook_ptr,
            ctx_void_p,
            self.thunk_code_base,
            self.thunk_code_base + len(TARGET_SYMBOLS) * 32 - 1,
        )

        # Conformance descriptors explicitly registered by tests or scanned from Mach-O sections.
        self.registered_conformances: list[int] = []
        self._scanned_images: set[str] = set()
        self.shared_cache_intercepts: Dict[str, int] = {}

        # 4. Wire bridge exports & optional dyld_shared_cache libswiftCore intercepts.
        if bridge is not None:
            self._attach_bridge(bridge)
        if self.cache is not None and hook_shared_cache:
            self.install_shared_cache_intercepts(self.cache)

        machine._swift_shim = self

    def _add_c_hook(self, hook_type: int, fn_addr: int, user_addr: int, begin: int, end: int) -> int:
        handle = ctypes.c_size_t()
        status = self._uclib.uc_hook_add(
            self.machine._uch,
            ctypes.byref(handle),
            ctypes.c_int(hook_type),
            ctypes.c_void_p(fn_addr),
            ctypes.c_void_p(user_addr),
            ctypes.c_uint64(begin),
            ctypes.c_uint64(end),
        )
        if status != 0:
            raise RuntimeError(f'uc_hook_add failed for SwiftShim with status {status}')
        self._hook_handles.append(handle.value)
        return handle.value

    def _add_c_code_hook(self, fn_addr: int, user_addr: int, begin: int, end: int) -> int:
        from unicorn import UC_HOOK_CODE
        return self._add_c_hook(UC_HOOK_CODE, fn_addr, user_addr, begin, end)

    def _attach_bridge(self, bridge) -> None:
        """Expose libswiftCore thunk exports on HostBridge / CacheBridge without touching bridge files."""
        exports = dict(self.thunk_addresses)
        if hasattr(bridge, 'exports'):
            bridge.exports.setdefault('swiftCore', {}).update(exports)
        if hasattr(bridge, 'proxies') and not getattr(bridge, 'native_runtime', False):
            bridge.proxies[SWIFT_CORE_LIBRARY] = SimpleNamespace(path=SWIFT_CORE_LIBRARY, exports=exports)
        # If non-native bridge has _objc_retain / _objc_release thunks, use host-side ObjC tracking
        # unless native_runtime is enabled (in which case install_shared_cache_intercepts sets real objc4 addrs).
        bridge._swift_shim = self

    @staticmethod
    def _encode_jump_stub(source_addr: int, target_addr: int) -> bytes:
        delta = target_addr - source_addr
        if -(1 << 27) <= delta < (1 << 27) and (delta & 3) == 0:
            imm26 = (delta >> 2) & 0x3FFFFFF
            return struct.pack('<I', 0x14000000 | imm26)
        w0 = 0xD2800010 | (((target_addr >> 0) & 0xFFFF) << 5)
        w1 = 0xF2A00010 | (((target_addr >> 16) & 0xFFFF) << 5)
        w2 = 0xF2C00010 | (((target_addr >> 32) & 0xFFFF) << 5)
        w3 = 0xD61F0200  # br x16
        return struct.pack('<4I', w0, w1, w2, w3)

    def install_shared_cache_intercepts(self, cache) -> Dict[str, int]:
        """Redirect real `libswiftCore.dylib` symbol entries in `dyld_shared_cache` to native thunk slots."""
        resolved_addrs: list[Tuple[int, int, str]] = []
        for sym in MACHO_TARGET_SYMBOLS:
            try:
                found = cache.resolve(SWIFT_CORE_LIBRARY, sym)
            except Exception:
                found = None
            if found is None:
                continue
            _, rec = found
            addr = rec.get('address')
            if addr:
                op_id = SYMBOL_TO_OP[sym]
                self.lib.swift_shim_add_intercept(self._ctx, addr, op_id, addr)
                self.shared_cache_intercepts[sym] = addr
                resolved_addrs.append((addr, op_id, sym))

        # Wire real libobjc entry points when native_runtime is active
        if getattr(self.bridge, 'native_runtime', False):
            objc_lib = '/usr/lib/libobjc.A.dylib'
            objc_retain = cache.lookup(objc_lib, '_objc_retain') or 0
            objc_release = cache.lookup(objc_lib, '_objc_release') or 0
            objc_destruct = cache.lookup(objc_lib, '_objc_destructInstance') or 0
            self.lib.swift_shim_set_objc_entrypoints(self._ctx, objc_retain, objc_release, objc_destruct)

        pager = getattr(self.bridge, 'pager', None)
        if pager is not None and resolved_addrs:
            stubs = {
                addr: self._encode_jump_stub(addr, self.thunk_code_base + op_id * 32)
                for addr, op_id, _ in resolved_addrs
            }
            patched: set[int] = set()

            def _patch_mapped() -> None:
                whole = bool(getattr(pager, 'whole_views', None))
                for addr, stub_bytes in stubs.items():
                    if addr in patched:
                        continue
                    try:
                        mapping = cache.mapping(addr)
                    except ValueError:
                        continue
                    unit = mapping.slide.page_size if mapping.slide else 4096
                    page_base = mapping.address + ((addr - mapping.address) // unit) * unit
                    if (whole and not mapping.slide) or (page_base in pager.pages):
                        self.machine.mem_write(addr, stub_bytes)
                        patched.add(addr)

            _patch_mapped()
            orig_map_fault = pager.map_fault

            def _wrapped_map_fault(machine, access, address, size, value, user):
                ok = orig_map_fault(machine, access, address, size, value, user)
                if ok and len(patched) < len(stubs):
                    _patch_mapped()
                return ok

            pager.map_fault = _wrapped_map_fault
        elif resolved_addrs:
            cache_hook_ptr = int(self.lib.swift_shim_cache_hook_fn_ptr())
            ctx_void_p = int(self.ffi.cast('uintptr_t', self._ctx))
            for addr, op_id, _ in resolved_addrs:
                self.lib.swift_shim_add_intercept(self._ctx, addr, op_id, addr)
                self._add_c_code_hook(cache_hook_ptr, ctx_void_p, addr, addr)
        return dict(self.shared_cache_intercepts)

    def set_objc_entrypoints(
        self,
        *,
        objc_retain: int = 0,
        objc_release: int = 0,
        objc_destruct_instance: int = 0,
    ) -> None:
        self.lib.swift_shim_set_objc_entrypoints(
            self._ctx,
            objc_retain & UINT64_MASK,
            objc_release & UINT64_MASK,
            objc_destruct_instance & UINT64_MASK,
        )

    def register_objc_object(self, obj_addr: int, initial_rc: int = 1) -> None:
        self.lib.swift_shim_register_objc_object(self._ctx, obj_addr & UINT64_MASK, int(initial_rc))

    def objc_retain_count(self, obj_addr: int) -> int:
        return int(self.lib.swift_shim_get_objc_rc(self._ctx, obj_addr & UINT64_MASK))

    def register_conformance_descriptor(self, descriptor_addr: int) -> None:
        addr = descriptor_addr & ARM64_VA_MASK
        if addr and addr not in self.registered_conformances:
            self.registered_conformances.append(addr)

    def register_conformance(self, type_meta: int, proto_desc: int, witness_table: int) -> None:
        self.lib.swift_shim_cache_conformance(
            self._ctx,
            type_meta & ARM64_VA_MASK,
            proto_desc & ARM64_VA_MASK,
            witness_table & ARM64_VA_MASK,
        )

    # ------------------------------------------------------------------
    # Direct Python-callable wrappers over the native C implementation
    # ------------------------------------------------------------------

    def alloc_object(self, metadata: int, required_size: int, align_mask: int = 7) -> int:
        return int(self.lib.swift_shim_alloc_object(self._ctx, metadata, required_size, align_mask))

    def dealloc_object(self, obj: int, allocated_size: int = 0, align_mask: int = 7) -> None:
        self.lib.swift_shim_dealloc_object(self._ctx, obj, allocated_size, align_mask)

    def dealloc_class_instance(self, obj: int, allocated_size: int = 0, align_mask: int = 7) -> None:
        self.lib.swift_shim_dealloc_class_instance(self._ctx, obj, allocated_size, align_mask)

    def retain(self, obj: int) -> int:
        return int(self.lib.swift_shim_retain(self._ctx, obj))

    def retain_n(self, obj: int, n: int) -> int:
        return int(self.lib.swift_shim_retain_n(self._ctx, obj, n & 0xFFFFFFFF))

    def release(self, obj: int) -> int:
        return int(self.lib.swift_shim_release(self._ctx, obj))

    def release_n(self, obj: int, n: int) -> int:
        return int(self.lib.swift_shim_release_n(self._ctx, obj, n & 0xFFFFFFFF))

    def try_retain(self, obj: int) -> int:
        return int(self.lib.swift_shim_try_retain(self._ctx, obj))

    def is_uniquely_referenced_nonnull(self, obj: int) -> bool:
        return bool(self.lib.swift_shim_is_uniquely_referenced_nonnull(self._ctx, obj))

    def bridge_object_retain(self, raw: int) -> int:
        used = self.ffi.new('int *')
        return int(self.lib.swift_shim_bridge_retain(self._ctx, raw & UINT64_MASK, used))

    def bridge_object_release(self, raw: int) -> int:
        used = self.ffi.new('int *')
        return int(self.lib.swift_shim_bridge_release(self._ctx, raw & UINT64_MASK, used))

    def get_object_type(self, obj: int) -> int:
        return int(self.lib.swift_shim_get_object_type(self._ctx, obj & UINT64_MASK))

    def conforms_to_protocol(self, type_meta: int, proto_desc: int) -> int:
        return int(self.lib.swift_shim_conforms_to_protocol(self._ctx, type_meta, proto_desc))

    def dynamic_cast(
        self,
        dest: int,
        src: int,
        src_type: int,
        target_type: int,
        flags: int = 0,
    ) -> bool:
        destroy_out = self.ffi.new('uint64_t *')
        return bool(
            self.lib.swift_shim_dynamic_cast(
                self._ctx, dest, src, src_type, target_type, flags, destroy_out
            )
        )

    def read_header(self, obj: int) -> HeapObjectHeader:
        return HeapObjectHeader.read_from(self.machine, obj)

    # ------------------------------------------------------------------
    # Cold-miss conformance & existential dynamicCast helpers
    # ------------------------------------------------------------------

    def _guest_read(self, address: int, size: int) -> bytes:
        addr = address & ARM64_VA_MASK
        if self.bridge is not None and hasattr(self.bridge, 'read'):
            return bytes(self.bridge.read(addr, size))
        return bytes(self.machine.mem_read(addr, size))

    def _guest_read_u64(self, address: int) -> int:
        return struct.unpack('<Q', self._guest_read(address, 8))[0]

    def _nominal_descriptor_and_chain(self, type_meta: int) -> Tuple[list[int], list[int]]:
        """Return (metadata_chain, nominal_descriptor_chain) for `type_meta` (walking class superclasses)."""
        metas: list[int] = []
        descs: list[int] = []
        cur = type_meta & ARM64_VA_MASK
        if not cur:
            return metas, descs

        raw_kind = self._guest_read_u64(cur)
        kind = normalize_metadata_kind(raw_kind)
        if kind == METADATA_KIND_OBJC_CLASS_WRAPPER:
            cur = self._guest_read_u64(cur + 8) & ARM64_SWIFT_ISA_MASK
            kind = METADATA_KIND_CLASS

        if kind == METADATA_KIND_CLASS:
            for _ in range(64):
                if not cur:
                    break
                metas.append(cur)
                bits = self._guest_read_u64(cur + 32)
                if bits & (FAST_IS_SWIFT_LEGACY | FAST_IS_SWIFT_STABLE):
                    desc = self._guest_read_u64(cur + 64) & ARM64_VA_MASK
                    if desc:
                        descs.append(desc)
                sup = self._guest_read_u64(cur + 8) & ARM64_SWIFT_ISA_MASK
                if not sup or sup == cur:
                    break
                cur = sup
        elif kind in (0x200, 0x201, 0x202):  # Struct, Enum, Optional
            metas.append(cur)
            desc = self._guest_read_u64(cur + 8) & ARM64_VA_MASK
            if desc:
                descs.append(desc)
        else:
            metas.append(cur)
        return metas, descs

    def _scan_loaded_swift5_proto_sections(self) -> None:
        loader = getattr(self.bridge, 'loader', None)
        if loader is None:
            return
        for image in getattr(loader, 'images', ()):
            key = str(getattr(image, 'path', id(image)))
            if key in self._scanned_images:
                continue
            self._scanned_images.add(key)
            for label, start, size, _flags in getattr(image, 'sections', ()):
                if label != '__swift5_proto' or size < 4:
                    continue
                try:
                    raw = self._guest_read(start, size)
                except Exception:
                    continue
                count = size // 4
                for idx, (rel,) in enumerate(struct.iter_unpack('<i', raw[: count * 4])):
                    if rel:
                        self.register_conformance_descriptor((start + idx * 4 + rel) & ARM64_VA_MASK)

    def _witness_table_from_conformance(self, conf_addr: int, read_bytes) -> int:
        p_rel, t_rel, w_rel, flags = struct.unpack('<iiiI', read_bytes(conf_addr, 16))
        if w_rel != 0:
            wt = (conf_addr + 8 + w_rel) & ARM64_VA_MASK
            # Ensure page is faulted & slide-fixed if backed by Pager
            if self.bridge is not None and hasattr(self.bridge, 'read'):
                try:
                    self.bridge.read(wt, 8)
                except Exception:
                    pass
            return wt
        # Marker / empty-witness protocol conformance: materialize a 1-word witness table [conf_addr]
        slot = self.alloc_object(conf_addr, 16, 7)
        self.machine.mem_write(slot, struct.pack('<QQ', conf_addr, 0))
        return slot

    def _matches_conformance_descriptor(
        self,
        conf_addr: int,
        proto_desc: int,
        metas: list[int],
        descs: list[int],
    ) -> Optional[int]:
        data = self._guest_read(conf_addr, 16)
        p_rel, t_rel, w_rel, flags = struct.unpack('<iiiI', data)
        resolved_proto = resolve_relative_pointer(conf_addr, p_rel, self._guest_read_u64) & ARM64_VA_MASK
        if resolved_proto != (proto_desc & ARM64_VA_MASK):
            return None

        type_ref_kind = (flags >> 3) & 0x7
        t_field = conf_addr + 4
        matched = False
        if type_ref_kind == TYPE_REF_DIRECT_TYPE_DESCRIPTOR:
            target = (t_field + t_rel) & ARM64_VA_MASK
            matched = target in descs or target in metas
        elif type_ref_kind == TYPE_REF_INDIRECT_TYPE_DESCRIPTOR:
            ptr = (t_field + t_rel) & ARM64_VA_MASK
            target = self._guest_read_u64(ptr) & ARM64_VA_MASK
            matched = target in descs or target in metas
        elif type_ref_kind == TYPE_REF_INDIRECT_OBJC_CLASS:
            ptr = (t_field + t_rel) & ARM64_VA_MASK
            cls = self._guest_read_u64(ptr) & ARM64_SWIFT_ISA_MASK
            matched = cls in metas
        elif type_ref_kind == TYPE_REF_DIRECT_OBJC_CLASS_NAME and self.bridge is not None:
            name_ptr = (t_field + t_rel) & ARM64_VA_MASK
            try:
                cls_name = self.bridge.cstring(name_ptr).decode('utf-8', 'replace')
                objc = getattr(self.bridge, 'objc', None)
                if objc is not None and cls_name in getattr(objc, 'names', {}):
                    matched = objc.names[cls_name] in metas
            except Exception:
                matched = False

        if not matched:
            return None
        return self._witness_table_from_conformance(conf_addr, self._guest_read)

    def _resolve_conformance_cold(self, type_meta: int, proto_desc: int) -> int:
        metas, descs = self._nominal_descriptor_and_chain(type_meta)
        self._scan_loaded_swift5_proto_sections()

        # 1. Check registered / Mach-O __swift5_proto conformance descriptors
        for conf_addr in self.registered_conformances:
            wt = self._matches_conformance_descriptor(conf_addr, proto_desc, metas, descs)
            if wt:
                return wt

        # 2. Check dyld_shared_cache preoptimized Swift conformance tables
        if self.cache is not None:
            swift_opt = self.cache.swift_optimizations()
            base = self.cache.base
            region_end = base + self.cache.region_size
            if swift_opt is not None and base <= proto_desc < region_end:
                proto_off = proto_desc - base
                is_loaded = getattr(self.bridge, 'objc_image_loaded', None)
                if swift_opt.types is not None:
                    for desc in descs:
                        if base <= desc < region_end:
                            for off, img_idx in swift_opt.types.find_conformances(desc - base, proto_off):
                                if is_loaded is None or is_loaded(img_idx) or self._cache_image_active(off):
                                    return self._witness_table_from_conformance(base + off, self.cache.read)
                if swift_opt.metadata is not None:
                    for meta in metas:
                        if base <= meta < region_end:
                            for off, img_idx in swift_opt.metadata.find_conformances(meta - base, proto_off):
                                if is_loaded is None or is_loaded(img_idx) or self._cache_image_active(off):
                                    return self._witness_table_from_conformance(base + off, self.cache.read)
        return 0

    def _cache_image_active(self, conf_offset: int) -> bool:
        if self.cache is None:
            return False
        loader = getattr(self.bridge, 'loader', None)
        if loader is None:
            return True
        addr = self.cache.base + conf_offset
        return loader.image_containing(addr) is not None

    def _value_size(self, type_meta: int) -> int:
        raw_kind = self._guest_read_u64(type_meta)
        kind = normalize_metadata_kind(raw_kind)
        if kind in (METADATA_KIND_CLASS, METADATA_KIND_OBJC_CLASS_WRAPPER):
            return 8
        try:
            vwt = self._guest_read_u64(type_meta - 8) & ARM64_VA_MASK
            if vwt:
                sz = self._guest_read_u64(vwt + 64)
                if 0 <= sz <= 4096:
                    return int(sz)
        except Exception:
            pass
        return 8

    def _dynamic_cast_fallback(
        self,
        dest: int,
        src: int,
        src_type: int,
        target_type: int,
        flags: int,
    ) -> bool:
        """Handle Existential (`Any` / protocol) and Metatype casts."""
        src_kind = normalize_metadata_kind(self._guest_read_u64(src_type))
        dst_kind = normalize_metadata_kind(self._guest_read_u64(target_type))

        # Unwrap existential source (`OpaqueExistentialContainer`: [buf0, buf1, buf2, type, wtables...])
        if src_kind == METADATA_KIND_EXISTENTIAL:
            ex_flags, num_protos = struct.unpack('<II', self._guest_read(src_type + 8, 8))
            is_class_constrained = not bool(ex_flags & 0x80000000)
            if is_class_constrained:
                obj = self._guest_read_u64(src)
                if not obj:
                    return False
                dyn_type = self.get_object_type(obj)
                return self.dynamic_cast(dest, src, dyn_type, target_type, flags)
            dyn_type = self._guest_read_u64(src + 24) & ARM64_VA_MASK
            if not dyn_type:
                return False
            return self.dynamic_cast(dest, src, dyn_type, target_type, flags)

        # Cast concrete type into Existential (`Any` or protocol existential)
        if dst_kind == METADATA_KIND_EXISTENTIAL:
            ex_flags, num_protos = struct.unpack('<II', self._guest_read(target_type + 8, 8))
            is_class_constrained = not bool(ex_flags & 0x80000000)
            # Check all required protocol conformances (stored at target_type + 16)
            wtables: list[int] = []
            check_type = src_type
            if src_kind in (METADATA_KIND_CLASS, METADATA_KIND_OBJC_CLASS_WRAPPER):
                obj = self._guest_read_u64(src)
                if not obj:
                    return False
                check_type = self.get_object_type(obj) or src_type
            for i in range(num_protos):
                proto = self._guest_read_u64(target_type + 16 + i * 8) & ARM64_VA_MASK
                wt = self.conforms_to_protocol(check_type, proto)
                if not wt:
                    if flags & DYNAMIC_CAST_DESTROY_ON_FAILURE and src_kind == METADATA_KIND_CLASS:
                        obj = self._guest_read_u64(src)
                        if obj:
                            self.release(obj)
                    return False
                wtables.append(wt)

            if is_class_constrained:
                if src_kind not in (METADATA_KIND_CLASS, METADATA_KIND_OBJC_CLASS_WRAPPER):
                    return False
                obj = self._guest_read_u64(src)
                if not obj:
                    return False
                self.machine.mem_write(dest, struct.pack('<Q', obj))
                if not (flags & DYNAMIC_CAST_TAKE_ON_SUCCESS):
                    self.retain(obj)
                for i, wt in enumerate(wtables):
                    self.machine.mem_write(dest + 8 + i * 8, struct.pack('<Q', wt))
                return True

            # OpaqueExistentialContainer: 24-byte inline value buffer + Metadata * at +24 + WitnessTables at +32
            sz = self._value_size(src_type)
            if sz > 24:
                return False
            payload = self._guest_read(src, sz).ljust(24, b'\x00')
            self.machine.mem_write(dest, payload + struct.pack('<Q', check_type))
            if src_kind == METADATA_KIND_CLASS and not (flags & DYNAMIC_CAST_TAKE_ON_SUCCESS):
                obj = self._guest_read_u64(src)
                if obj:
                    self.retain(obj)
            for i, wt in enumerate(wtables):
                self.machine.mem_write(dest + 32 + i * 8, struct.pack('<Q', wt))
            return True

        # Metatype -> Metatype cast
        if src_kind == METADATA_KIND_METATYPE and dst_kind == METADATA_KIND_METATYPE:
            src_inst_meta = self._guest_read_u64(src) & ARM64_VA_MASK
            dst_inst_meta = self._guest_read_u64(target_type + 8) & ARM64_VA_MASK
            if src_inst_meta == dst_inst_meta:
                self.machine.mem_write(dest, struct.pack('<Q', src_inst_meta))
                return True
            # Subclass metatype check
            metas, _ = self._nominal_descriptor_and_chain(src_inst_meta)
            if dst_inst_meta in metas:
                self.machine.mem_write(dest, struct.pack('<Q', src_inst_meta))
                return True
            return False

        return False

    # ------------------------------------------------------------------
    # Telemetry & Lifecycle
    # ------------------------------------------------------------------

    def stats(self) -> dict:
        raw = self.ffi.new('struct SwiftShimStats *')
        self.lib.swift_shim_get_stats(self._ctx, raw)
        per_symbol = {sym: int(raw.call_counts[idx]) for idx, sym in enumerate(TARGET_SYMBOLS)}
        return {
            'calls': per_symbol,
            'totalCalls': sum(per_symbol.values()),
            'arenaAllocs': int(raw.arena_allocs),
            'arenaDeallocs': int(raw.arena_deallocs),
            'arenaLiveObjects': int(raw.arena_live_objects),
            'arenaLiveBytes': int(raw.arena_live_bytes),
            'arenaPeakBytes': int(raw.arena_peak_bytes),
            'arenaBumpOffset': int(raw.arena_bump_offset),
            'objcRetains': int(raw.objc_retains),
            'objcReleases': int(raw.objc_releases),
            'conformanceCacheHits': int(raw.conformance_cache_hits),
            'conformanceCacheMisses': int(raw.conformance_cache_misses),
        }

    def reset_stats(self) -> None:
        self.lib.swift_shim_reset_stats(self._ctx)

    def lookup_symbol_address(self, symbol: str) -> Optional[int]:
        """Return the guest VA of a thunked Swift runtime symbol (`_` prefix optional)."""
        return self.thunk_addresses.get(symbol)

    def is_symbol_thunked(self, symbol: str) -> bool:
        return symbol in self.thunk_addresses

    def is_arena_pointer(self, guest_addr: int) -> bool:
        """Return True if `guest_addr` falls inside the zero-copy host-backed Swift arena."""
        clean = guest_addr & BRIDGE_OBJECT_POINTER_MASK
        return self.arena_guest_base <= clean < (self.arena_guest_base + self.arena_size)

    def read_heap_object_header(self, guest_addr: int) -> Optional[HeapObjectHeader]:
        """Read and decode a 16-byte `HeapObject` header (`metadata`, `InlineRefCounts`) at `guest_addr`."""
        clean = guest_addr & BRIDGE_OBJECT_POINTER_MASK
        if clean == 0:
            return None
        raw = bytes(self.machine.mem_read(clean, 16))
        return HeapObjectHeader.from_bytes(raw)

    def active_arena_stats(self) -> dict:
        st = self.stats()
        return {
            'arenaBase': self.arena_guest_base,
            'arenaSize': self.arena_size,
            'liveObjects': st['arenaLiveObjects'],
            'liveBytes': st['arenaLiveBytes'],
            'peakBytes': st['arenaPeakBytes'],
            'utilization': round(st['arenaPeakBytes'] / float(self.arena_size), 6) if self.arena_size else 0.0,
        }

    def intercepted_symbol_count(self) -> int:
        return len(TARGET_SYMBOLS)

    def close(self) -> None:
        if getattr(self, '_ctx', None) not in (None, self.ffi.NULL):
            machine = getattr(self, 'machine', None)
            finalizer = getattr(machine, '_Uc__finalizer', None) if machine is not None else None
            uch_alive = (
                machine is not None
                and getattr(machine, '_uch', None) is not None
                and (finalizer is None or finalizer.alive)
            )
            if uch_alive:
                for h in self._hook_handles:
                    try:
                        self._uclib.uc_hook_del(machine._uch, ctypes.c_size_t(h))
                    except Exception:
                        pass
                try:
                    machine.mem_unmap(self.arena_guest_base, self.arena_size)
                except Exception:
                    pass
            self._hook_handles.clear()
            if machine is not None and getattr(machine, '_swift_shim', None) is self:
                try:
                    delattr(machine, '_swift_shim')
                except Exception:
                    pass
            _ACTIVE_SHIMS.pop(self.shim_id, None)
            self.lib.swift_shim_destroy(self._ctx)
            self._ctx = self.ffi.NULL

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def install_swift_shim(
    machine,
    bridge=None,
    cache=None,
    **kwargs,
) -> SwiftShim:
    """Install (or return existing) `SwiftShim` on a Unicorn `Uc` machine."""
    existing = getattr(machine, '_swift_shim', None)
    if existing is not None:
        return existing
    return SwiftShim(machine, bridge=bridge, cache=cache, **kwargs)


_BRIDGE_HOOK_INSTALLED = False


def register_swift_thunks() -> bool:
    """Idempotently hook HostBridge / CacheBridge initialization so any guest run
    created after importing `arm64_swift_shim` (or `arm64_thunks_init`) routes
    Swift runtime calls through the native x86-64 C shim unless disabled via
    `LUMENWING_SWIFT_SHIM=0`.
    """
    global _BRIDGE_HOOK_INSTALLED
    if _BRIDGE_HOOK_INSTALLED:
        return True
    if os.environ.get('LUMENWING_SWIFT_SHIM') == '0':
        return False

    try:
        import arm64_bridge
        import arm64_cache_bridge
    except ImportError:
        return False

    orig_host_init = arm64_bridge.HostBridge.__init__
    orig_cache_init = arm64_cache_bridge.CacheBridge.__init__

    def _wrapped_host_init(self, machine, streams, environment=None, *args, **kwargs):
        orig_host_init(self, machine, streams, environment, *args, **kwargs)
        if os.environ.get('LUMENWING_SWIFT_SHIM') == '0':
            return
        # CacheBridge.__init__ calls super().__init__ before setting self.cache / self.native_runtime;
        # defer CacheBridge installation until CacheBridge.__init__ finishes.
        if isinstance(self, arm64_cache_bridge.CacheBridge):
            return
        install_swift_shim(machine, bridge=self, hook_shared_cache=False)

    def _wrapped_cache_init(self, machine, streams, cache, pager, *args, **kwargs):
        orig_cache_init(self, machine, streams, cache, pager, *args, **kwargs)
        if os.environ.get('LUMENWING_SWIFT_SHIM') == '0':
            return
        install_swift_shim(machine, bridge=self, cache=cache, hook_shared_cache=True)

    arm64_bridge.HostBridge.__init__ = _wrapped_host_init
    arm64_cache_bridge.CacheBridge.__init__ = _wrapped_cache_init
    _BRIDGE_HOOK_INSTALLED = True
    return True


register_swift_thunks()
