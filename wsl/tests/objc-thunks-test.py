#!/usr/bin/env python3
"""Correctness test suite for native x86-64 Objective-C runtime thunks.

Verifies:
  1. `arm64_aapcs64` pack/unpack and Objective-C `@encode` parsing across GPRs,
     SIMD/FP scalars, HFAs (`CGPoint`, `CGRect`, `simd_float4`), 16B `NSRange`,
     >16B indirect structs (`X8`), and Apple Darwin ARM64 packed stack slots.
  2. `arm64_thunks_init` / `arm64_objc_thunks` dyld auto-registration for all 8
     required symbols (`objc_msgSend`, `objc_msgSendSuper`, `objc_msgSend_stret`,
     `objc_retain`, `objc_release`, `objc_autorelease`,
     `objc_retainAutoreleaseReturnValue`, `objc_unsafeClaimAutoreleaseReturnValue`)
     while leaving `wsl/arm64_dyld.py` completely unmodified.
  3. Bit-for-bit return-value and side-effect equivalence between thunked calls
     (dispatched natively in x86-64 via Darling's `libobjc.A.dylib`) and pure
     emulated ARM64 calls across 18 distinct selectors, nil receivers, and ARC
     retain/release/autorelease/return-value handoff entry points.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
WSL_DIR = REPO_ROOT / "wsl"
sys.path.insert(0, "/root/macrun-tools/arm64-deps")
sys.path.insert(0, str(WSL_DIR))

from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn import arm64_const as regs

import arm64_aapcs64 as aapcs64
import arm64_dyld
import arm64_thunks_init  # noqa: F401 - activates dyld auto-registration
import arm64_objc_thunks as thunks


# Shared method implementations compiled BOTH as x86-64 native code (registered
# into Darling's x86-64 libobjc.A.dylib) AND as ARM64 Mach-O code (executed in
# pure Unicorn emulation when thunks are disabled).
SHARED_METHODS_C = r"""
#include <stdint.h>
#include <stdbool.h>

typedef struct { double x, y; } Point2D;
typedef struct { double x, y, w, h; } Rect4D;
typedef struct { uint64_t loc, len; } Range2Q;
typedef struct { int64_t a, b, c, d; } Big4Q;

int64_t imp_constant42(void *self, void *cmd) {
    (void)self; (void)cmd;
    return 42;
}

int64_t imp_negateInt(void *self, void *cmd, int64_t x) {
    (void)self; (void)cmd;
    return -x;
}

int64_t imp_addInt_toInt(void *self, void *cmd, int64_t a, int64_t b) {
    (void)self; (void)cmd;
    return a + b;
}

int64_t imp_sumTen(
    void *self, void *cmd,
    int64_t a, int64_t b, int64_t c, int64_t d, int64_t e, int64_t f,
    signed char g, short h, int32_t i, int64_t j
) {
    (void)self; (void)cmd;
    return a + b + c + d + e + f + (int64_t)g + (int64_t)h + (int64_t)i + j;
}

double imp_fmaDouble(void *self, void *cmd, double a, double b, double c) {
    (void)self; (void)cmd;
    return a * b + c;
}

float imp_mixFloat(void *self, void *cmd, float f, double d, int32_t bias) {
    (void)self; (void)cmd;
    return (float)((double)f * d + (double)bias);
}

Point2D imp_translatePoint(void *self, void *cmd, Point2D p, double dx, double dy) {
    (void)self; (void)cmd;
    Point2D out = { p.x + dx, p.y + dy };
    return out;
}

Rect4D imp_insetRect(void *self, void *cmd, Rect4D r, double dx, double dy) {
    (void)self; (void)cmd;
    Rect4D out = { r.x + dx, r.y + dy, r.w - 2.0 * dx, r.h - 2.0 * dy };
    return out;
}

Range2Q imp_makeRange(void *self, void *cmd, uint64_t loc, uint64_t len) {
    (void)self; (void)cmd;
    Range2Q out = { loc ^ 0x5a5aULL, len + 0x100ULL };
    return out;
}

Big4Q imp_makeBigStruct(void *self, void *cmd, int64_t seed, int64_t scale) {
    (void)self; (void)cmd;
    Big4Q out = { seed, seed * scale, seed - scale, seed ^ scale };
    return out;
}

int64_t imp_base_tierValue(void *self, void *cmd) {
    (void)self; (void)cmd;
    return 100;
}

int64_t imp_child_tierValue(void *self, void *cmd) {
    (void)self; (void)cmd;
    return 250;
}

int64_t imp_bonusWithFactor(void *self, void *cmd, int64_t factor) {
    (void)self; (void)cmd;
    return 250 * factor + 7;
}
"""


# Pure ARM64 mini-libobjc dylib used ONLY for the unthunked baseline run so
# emulated ARM64 execution runs 100% inside Unicorn TCG with zero host bridges.
EMULATED_ARM64_RUNTIME_C = SHARED_METHODS_C + r"""
typedef unsigned long usize;

struct emu_method {
    const char *name;
    void *imp;
};

struct emu_class {
    struct emu_class *isa;
    struct emu_class *superclass;
    const char *name;
    usize instance_size;
    int method_count;
    struct emu_method methods[24];
};

struct emu_obj {
    struct emu_class *isa;
    int64_t rc;
};

static uint8_t g_emu_heap[262144] __attribute__((aligned(16)));
static usize g_emu_bump = 16;

static void *emu_alloc(usize sz) {
    usize q = (sz + 15ULL) & ~15ULL;
    void *p = g_emu_heap + g_emu_bump;
    g_emu_bump += q;
    for (usize i = 0; i < q; i++) ((uint8_t *)p)[i] = 0;
    return p;
}

static int emu_streq(const char *a, const char *b) {
    if (a == b) return 1;
    if (!a || !b) return 0;
    while (*a && *b) {
        if (*a != *b) return 0;
        a++; b++;
    }
    return *a == *b;
}

/* Selector intern pool */
static const char *g_emu_sels[128];
static int g_emu_sel_cnt = 0;

const char *sel_registerName(const char *name) {
    if (!name) return 0;
    for (int i = 0; i < g_emu_sel_cnt; i++) {
        if (emu_streq(g_emu_sels[i], name)) return g_emu_sels[i];
    }
    usize n = 0; while (name[n]) n++;
    char *copy = (char *)emu_alloc(n + 1);
    for (usize i = 0; i <= n; i++) copy[i] = name[i];
    g_emu_sels[g_emu_sel_cnt++] = copy;
    return copy;
}

extern struct emu_class OBJC_CLASS_$_NSObject;
extern struct emu_class OBJC_METACLASS_$_NSObject;
extern struct emu_class OBJC_CLASS_$_BenchBase;
extern struct emu_class OBJC_METACLASS_$_BenchBase;
extern struct emu_class OBJC_CLASS_$_BenchChild;
extern struct emu_class OBJC_METACLASS_$_BenchChild;

uint64_t _objc_empty_cache[2] = {0, 0};

void *objc_retain(void *obj) {
    if (!obj) return 0;
    struct emu_obj *o = (struct emu_obj *)obj;
    /* Class objects have isa pointing to metaclass; instances have rc >= 1 */
    if (o->rc > 0) o->rc++;
    return obj;
}

void objc_release(void *obj) {
    if (!obj) return;
    struct emu_obj *o = (struct emu_obj *)obj;
    if (o->rc > 0) o->rc--;
}

static void *g_emu_pool[1024];
static int g_emu_pool_top = 0;
static int g_emu_ret_opt = 0;

void *objc_autoreleasePoolPush(void) {
    return (void *)(usize)(g_emu_pool_top + 1);
}

void objc_autoreleasePoolPop(void *token) {
    int target = (int)((usize)token - 1);
    while (g_emu_pool_top > target) {
        void *obj = g_emu_pool[--g_emu_pool_top];
        objc_release(obj);
    }
}

void *objc_autorelease(void *obj) {
    if (!obj) return 0;
    g_emu_pool[g_emu_pool_top++] = obj;
    return obj;
}

void *emu_retainAutoreleaseRV_impl(void *obj, uint64_t lr) {
    if (!obj) return 0;
    if (lr && *(const uint32_t *)(usize)lr == 0xaa1d03fdU) {
        g_emu_ret_opt = 0;
        return obj;
    }
    g_emu_ret_opt = 0;
    return objc_autorelease(objc_retain(obj));
}

void *objc_unsafeClaimAutoreleasedReturnValue(void *obj) {
    if (!obj) return 0;
    g_emu_ret_opt = 0;
    return obj;
}

void *objc_unsafeClaimAutoreleaseReturnValue(void *obj) {
    return objc_unsafeClaimAutoreleasedReturnValue(obj);
}

/* NSObject base methods */
static void *nsobj_alloc(struct emu_class *cls, const char *cmd) {
    (void)cmd;
    struct emu_obj *inst = (struct emu_obj *)emu_alloc(cls->instance_size < 16 ? 16 : cls->instance_size);
    inst->isa = cls;
    inst->rc = 1;
    return inst;
}
static void *nsobj_init(void *self, const char *cmd) { (void)cmd; return self; }
static void *nsobj_self(void *self, const char *cmd) { (void)cmd; return self; }
static void *nsobj_class_inst(struct emu_obj *self, const char *cmd) { (void)cmd; return self->isa; }
static void *nsobj_class_cls(void *self, const char *cmd) { (void)cmd; return self; }
static void *nsobj_superclass_inst(struct emu_obj *self, const char *cmd) { (void)cmd; return self->isa->superclass; }
static void *nsobj_superclass_cls(struct emu_class *self, const char *cmd) { (void)cmd; return self->superclass; }
static bool nsobj_isEqual(void *self, const char *cmd, void *other) { (void)cmd; return self == other; }
static uint64_t nsobj_hash(void *self, const char *cmd) { (void)cmd; return (uint64_t)(usize)self; }
static uint64_t nsobj_retainCount(struct emu_obj *self, const char *cmd) { (void)cmd; return self->rc > 0 ? (uint64_t)self->rc : 1ULL; }

static void *emu_lookup_imp(struct emu_class *cls, const char *sel);

static bool nsobj_isMemberOfClass(struct emu_obj *self, const char *cmd, struct emu_class *cls) {
    (void)cmd;
    return self->isa == cls;
}
static bool nsobj_isKindOfClass(struct emu_obj *self, const char *cmd, struct emu_class *cls) {
    (void)cmd;
    for (struct emu_class *c = self->isa; c; c = c->superclass) {
        if (c == cls) return true;
    }
    return false;
}
static bool nsobj_respondsToSelector(struct emu_obj *self, const char *cmd, const char *sel) {
    (void)cmd;
    if (!sel) return false;
    return emu_lookup_imp(self->isa, sel) != 0;
}

struct emu_class OBJC_METACLASS_$_NSObject = {
    &OBJC_METACLASS_$_NSObject, &OBJC_CLASS_$_NSObject, "NSObject", 40, 3,
    { {"alloc", (void *)nsobj_alloc}, {"class", (void *)nsobj_class_cls}, {"superclass", (void *)nsobj_superclass_cls} }
};
struct emu_class OBJC_CLASS_$_NSObject = {
    &OBJC_METACLASS_$_NSObject, 0, "NSObject", 16, 10,
    {
        {"init", (void *)nsobj_init},
        {"self", (void *)nsobj_self},
        {"class", (void *)nsobj_class_inst},
        {"superclass", (void *)nsobj_superclass_inst},
        {"isEqual:", (void *)nsobj_isEqual},
        {"hash", (void *)nsobj_hash},
        {"isKindOfClass:", (void *)nsobj_isKindOfClass},
        {"isMemberOfClass:", (void *)nsobj_isMemberOfClass},
        {"respondsToSelector:", (void *)nsobj_respondsToSelector},
        {"retainCount", (void *)nsobj_retainCount},
    }
};

struct emu_class OBJC_METACLASS_$_BenchBase = {
    &OBJC_METACLASS_$_NSObject, &OBJC_METACLASS_$_NSObject, "BenchBase", 40, 0, {}
};
struct emu_class OBJC_CLASS_$_BenchBase = {
    &OBJC_METACLASS_$_BenchBase, &OBJC_CLASS_$_NSObject, "BenchBase", 16, 11,
    {
        {"constant42", (void *)imp_constant42},
        {"negateInt:", (void *)imp_negateInt},
        {"addInt:toInt:", (void *)imp_addInt_toInt},
        {"sumTen:b:c:d:e:f:g:h:i:j:", (void *)imp_sumTen},
        {"fmaDouble:mul:add:", (void *)imp_fmaDouble},
        {"mixFloat:doubleVal:bias:", (void *)imp_mixFloat},
        {"translatePoint:dx:dy:", (void *)imp_translatePoint},
        {"insetRect:dx:dy:", (void *)imp_insetRect},
        {"makeRangeWithLocation:length:", (void *)imp_makeRange},
        {"makeBigStructWithSeed:scale:", (void *)imp_makeBigStruct},
        {"tierValue", (void *)imp_base_tierValue},
    }
};

struct emu_class OBJC_METACLASS_$_BenchChild = {
    &OBJC_METACLASS_$_NSObject, &OBJC_METACLASS_$_BenchBase, "BenchChild", 40, 0, {}
};
struct emu_class OBJC_CLASS_$_BenchChild = {
    &OBJC_METACLASS_$_BenchChild, &OBJC_CLASS_$_BenchBase, "BenchChild", 16, 2,
    {
        {"tierValue", (void *)imp_child_tierValue},
        {"bonusWithFactor:", (void *)imp_bonusWithFactor},
    }
};

static void *emu_lookup_imp(struct emu_class *cls, const char *sel) {
    for (struct emu_class *c = cls; c; c = c->superclass) {
        for (int i = 0; i < c->method_count; i++) {
            if (emu_streq(c->methods[i].name, sel)) return c->methods[i].imp;
        }
    }
    return 0;
}

void *emu_resolve_msgsend(struct emu_obj *self, const char *sel) {
    if (!self || !sel) return 0;
    return emu_lookup_imp(self->isa, sel);
}

struct emu_super {
    void *receiver;
    struct emu_class *super_class;
};

void *emu_resolve_msgsend_super(struct emu_super *sup, const char *sel, void **out_recv) {
    if (!sup || !sup->receiver || !sup->super_class || !sel) return 0;
    *out_recv = sup->receiver;
    return emu_lookup_imp(sup->super_class, sel);
}
"""

EMULATED_ARM64_TRAMPOLINES_S = r"""
.text
.p2align 2
.globl _objc_msgSend
_objc_msgSend:
    cbz x0, Lnil
    stp x29, x30, [sp, #-160]!
    stp x0, x1, [sp, #16]
    stp x2, x3, [sp, #32]
    stp x4, x5, [sp, #48]
    stp x6, x7, [sp, #64]
    str x8,     [sp, #80]
    stp d0, d1, [sp, #96]
    stp d2, d3, [sp, #112]
    stp d4, d5, [sp, #128]
    stp d6, d7, [sp, #144]
    bl _emu_resolve_msgsend
    mov x17, x0
    ldp x0, x1, [sp, #16]
    ldp x2, x3, [sp, #32]
    ldp x4, x5, [sp, #48]
    ldp x6, x7, [sp, #64]
    ldr x8,     [sp, #80]
    ldp d0, d1, [sp, #96]
    ldp d2, d3, [sp, #112]
    ldp d4, d5, [sp, #128]
    ldp d6, d7, [sp, #144]
    ldp x29, x30, [sp], #160
    cbz x17, Lnil
    br x17

.globl _objc_msgSend_stret
_objc_msgSend_stret:
    b _objc_msgSend

.globl _objc_msgSendSuper
_objc_msgSendSuper:
    cbz x0, Lnil
    stp x29, x30, [sp, #-176]!
    stp x0, x1, [sp, #16]
    stp x2, x3, [sp, #32]
    stp x4, x5, [sp, #48]
    stp x6, x7, [sp, #64]
    str x8,     [sp, #80]
    stp d0, d1, [sp, #96]
    stp d2, d3, [sp, #112]
    stp d4, d5, [sp, #128]
    stp d6, d7, [sp, #144]
    add x2, sp, #160
    str xzr, [x2]
    bl _emu_resolve_msgsend_super
    mov x17, x0
    ldr x0,     [sp, #160]
    ldr x1,     [sp, #24]
    ldp x2, x3, [sp, #32]
    ldp x4, x5, [sp, #48]
    ldp x6, x7, [sp, #64]
    ldr x8,     [sp, #80]
    ldp d0, d1, [sp, #96]
    ldp d2, d3, [sp, #112]
    ldp d4, d5, [sp, #128]
    ldp d6, d7, [sp, #144]
    ldp x29, x30, [sp], #176
    cbz x17, Lnil
    br x17

.globl _objc_retainAutoreleaseReturnValue
_objc_retainAutoreleaseReturnValue:
    mov x1, x30
    b _emu_retainAutoreleaseRV_impl

.globl dyld_stub_binder
dyld_stub_binder:
    ret

Lnil:
    mov x0, #0
    mov x1, #0
    movi v0.2d, #0
    movi v1.2d, #0
    movi v2.2d, #0
    movi v3.2d, #0
    ret
"""

# Guest ARM64 caller exercising all 18 selectors + nil receivers + all ARC thunks
# and recording deterministic 64-bit slots into an output buffer for exact comparison.
GUEST_HARNESS_C = r"""
#include <stdint.h>
#include <stdbool.h>

typedef struct { double x, y; } Point2D;
typedef struct { double x, y, w, h; } Rect4D;
typedef struct { uint64_t loc, len; } Range2Q;
typedef struct { int64_t a, b, c, d; } Big4Q;
typedef struct { void *receiver; void *super_class; } ObjCSuper;

extern void *objc_msgSend(void);
extern void *objc_msgSendSuper(void);
extern void *objc_msgSend_stret(void);
extern void *objc_retain(void *);
extern void objc_release(void *);
extern void *objc_autorelease(void *);
extern void *objc_retainAutoreleaseReturnValue(void *);
extern void *objc_unsafeClaimAutoreleasedReturnValue(void *);

extern uint64_t g_out_results[64];
extern void *g_cls_NSObject;
extern void *g_cls_BenchBase;
extern void *g_cls_BenchChild;
extern void *g_fn_pool_push;
extern void *g_fn_pool_pop;

uint64_t g_out_results[64];
void *g_cls_NSObject = 0;
void *g_cls_BenchBase = 0;
void *g_cls_BenchChild = 0;
void *g_fn_pool_push = 0;
void *g_fn_pool_pop = 0;

static inline uint64_t f64_bits(double d) {
    union { double d; uint64_t u; } v;
    v.d = d;
    return v.u;
}
static inline uint64_t f32_bits(float f) {
    union { float f; uint32_t u; } v;
    v.f = f;
    return (uint64_t)v.u;
}

__attribute__((noinline))
static void *producer_returning_autoreleased(void *obj) {
    /* Tail-call style return-value handoff */
    return objc_retainAutoreleaseReturnValue(obj);
}

int main(void) {
    void *(*msg_id0)(void *, const char *) = (void *)objc_msgSend;
    bool  (*msg_bool1)(void *, const char *, void *) = (void *)objc_msgSend;
    uint64_t (*msg_u64_0)(void *, const char *) = (void *)objc_msgSend;
    int64_t (*msg_i64_0)(void *, const char *) = (void *)objc_msgSend;
    int64_t (*msg_i64_1)(void *, const char *, int64_t) = (void *)objc_msgSend;
    int64_t (*msg_i64_2)(void *, const char *, int64_t, int64_t) = (void *)objc_msgSend;
    int64_t (*msg_sum10)(void *, const char *, int64_t, int64_t, int64_t, int64_t, int64_t, int64_t,
                         signed char, short, int32_t, int64_t) = (void *)objc_msgSend;
    double (*msg_fma)(void *, const char *, double, double, double) = (void *)objc_msgSend;
    float  (*msg_mix)(void *, const char *, float, double, int32_t) = (void *)objc_msgSend;
    Point2D (*msg_pt)(void *, const char *, Point2D, double, double) = (void *)objc_msgSend;
    Rect4D  (*msg_rect)(void *, const char *, Rect4D, double, double) = (void *)objc_msgSend;
    Range2Q (*msg_range)(void *, const char *, uint64_t, uint64_t) = (void *)objc_msgSend;
    Big4Q   (*msg_big)(void *, const char *, int64_t, int64_t) = (void *)objc_msgSend;
    Big4Q   (*msg_big_stret)(void *, const char *, int64_t, int64_t) = (void *)objc_msgSend_stret;
    int64_t (*msg_super0)(ObjCSuper *, const char *) = (void *)objc_msgSendSuper;

    /* 1. +alloc / -init */
    void *base = msg_id0(msg_id0(g_cls_BenchBase, "alloc"), "init");
    void *child = msg_id0(msg_id0(g_cls_BenchChild, "alloc"), "init");

    /* Selector 1: -self */
    g_out_results[0] = (msg_id0(child, "self") == child) ? 1ULL : 0ULL;
    /* Selector 2: -class and +class */
    g_out_results[1] = (msg_id0(child, "class") == msg_id0(g_cls_BenchChild, "class")) ? 1ULL : 0ULL;
    /* Selector 3: -superclass */
    g_out_results[2] = (msg_id0(child, "superclass") == g_cls_BenchBase) ? 1ULL : 0ULL;
    /* Selector 4: -isKindOfClass: */
    g_out_results[3] = ((uint64_t)msg_bool1(child, "isKindOfClass:", g_cls_BenchBase) << 2) |
                       ((uint64_t)msg_bool1(child, "isKindOfClass:", g_cls_NSObject) << 1) |
                       ((uint64_t)msg_bool1(base, "isKindOfClass:", g_cls_BenchChild));
    /* Selector 5: -isMemberOfClass: */
    g_out_results[4] = ((uint64_t)msg_bool1(child, "isMemberOfClass:", g_cls_BenchChild) << 1) |
                       ((uint64_t)msg_bool1(child, "isMemberOfClass:", g_cls_BenchBase));
    /* Selector 6: -respondsToSelector: */
    g_out_results[5] = ((uint64_t)msg_bool1(child, "respondsToSelector:", (void *)"addInt:toInt:") << 1) |
                       ((uint64_t)msg_bool1(child, "respondsToSelector:", (void *)"totallyMissingSelector:"));
    /* Selector 7: -isEqual: */
    g_out_results[6] = ((uint64_t)msg_bool1(child, "isEqual:", child) << 1) |
                       ((uint64_t)msg_bool1(child, "isEqual:", base));
    /* Selector 8: -hash */
    g_out_results[7] = (msg_u64_0(child, "hash") == (uint64_t)(uintptr_t)child) ? 1ULL : 0ULL;
    /* Selector 9: -constant42 */
    g_out_results[8] = (uint64_t)msg_i64_0(child, "constant42");
    /* Selector 10: -negateInt: */
    g_out_results[9] = (uint64_t)msg_i64_1(child, "negateInt:", -1234567890123LL);
    /* Selector 11: -addInt:toInt: */
    g_out_results[10] = (uint64_t)msg_i64_2(child, "addInt:toInt:", -500, 542);
    /* Selector 12: -sumTen:b:c:d:e:f:g:h:i:j: (6 GPR + 4 Darwin packed stack args) */
    g_out_results[11] = (uint64_t)msg_sum10(child, "sumTen:b:c:d:e:f:g:h:i:j:",
                                            10, 20, 30, 40, 50, 60,
                                            (signed char)-5, (short)-300, 100000, 9000000000LL);
    /* Selector 13: -fmaDouble:mul:add: */
    g_out_results[12] = f64_bits(msg_fma(child, "fmaDouble:mul:add:", 2.5, 4.0, 0.75));
    /* Selector 14: -mixFloat:doubleVal:bias: */
    g_out_results[13] = f32_bits(msg_mix(child, "mixFloat:doubleVal:bias:", 1.5f, 2.25, -3));
    /* Selector 15: -translatePoint:dx:dy: (16B 2x double HFA) */
    Point2D pt = msg_pt(child, "translatePoint:dx:dy:", (Point2D){10.5, -20.25}, 3.5, 4.25);
    g_out_results[14] = f64_bits(pt.x);
    g_out_results[15] = f64_bits(pt.y);
    /* Selector 16: -insetRect:dx:dy: (32B 4x double HFA) */
    Rect4D rc = msg_rect(child, "insetRect:dx:dy:", (Rect4D){10.0, 20.0, 100.0, 50.0}, 2.5, 5.0);
    g_out_results[16] = f64_bits(rc.x);
    g_out_results[17] = f64_bits(rc.y);
    g_out_results[18] = f64_bits(rc.w);
    g_out_results[19] = f64_bits(rc.h);
    /* Selector 17: -makeRangeWithLocation:length: (16B 2x uint64 struct in X0, X1) */
    Range2Q rg = msg_range(child, "makeRangeWithLocation:length:", 0x123456789ULL, 0xfedcba00ULL);
    g_out_results[20] = rg.loc;
    g_out_results[21] = rg.len;
    /* Selector 18: -makeBigStructWithSeed:scale: (32B struct via X8 AND via objc_msgSend_stret) */
    Big4Q bg1 = msg_big(child, "makeBigStructWithSeed:scale:", 77, 9);
    Big4Q bg2 = msg_big_stret(child, "makeBigStructWithSeed:scale:", 77, 9);
    g_out_results[22] = (uint64_t)bg1.a;
    g_out_results[23] = (uint64_t)bg1.b;
    g_out_results[24] = (uint64_t)bg1.c;
    g_out_results[25] = (uint64_t)bg1.d;
    g_out_results[26] = (bg1.a == bg2.a && bg1.b == bg2.b && bg1.c == bg2.c && bg1.d == bg2.d) ? 1ULL : 0ULL;

    /* Selector 19 & Super: -tierValue on child vs objc_msgSendSuper to BenchBase + category -bonusWithFactor: */
    ObjCSuper sup = { child, g_cls_BenchBase };
    g_out_results[27] = (uint64_t)msg_i64_0(child, "tierValue");
    g_out_results[28] = (uint64_t)msg_super0(&sup, "tierValue");
    g_out_results[29] = (uint64_t)msg_i64_1(child, "bonusWithFactor:", 3);

    /* Nil receiver checks (integer + float/HFA zeroing) */
    g_out_results[30] = (uint64_t)msg_i64_2(0, "addInt:toInt:", 99, 100);
    Rect4D nil_rc = msg_rect(0, "insetRect:dx:dy:", (Rect4D){1.0, 2.0, 3.0, 4.0}, 1.0, 1.0);
    g_out_results[31] = f64_bits(nil_rc.x) | f64_bits(nil_rc.y) | f64_bits(nil_rc.w) | f64_bits(nil_rc.h);

    /* ARC runtime thunks: retain, release, autorelease, retainAutoreleaseReturnValue, unsafeClaimAutoreleasedReturnValue */
    g_out_results[32] = msg_u64_0(child, "retainCount"); /* 1 */
    objc_retain(child);
    g_out_results[33] = msg_u64_0(child, "retainCount"); /* 2 */
    objc_release(child);
    g_out_results[34] = msg_u64_0(child, "retainCount"); /* 1 */

    /* Unoptimized return-value handoff (no mov x29, x29 marker) + autorelease pool */
    void *(*push_pool)(void) = (void *)g_fn_pool_push;
    void (*pop_pool)(void *) = (void *)g_fn_pool_pop;
    void *pool = push_pool();
    void *rv_unopt = producer_returning_autoreleased(child);
    void *claimed1 = objc_unsafeClaimAutoreleasedReturnValue(rv_unopt);
    g_out_results[35] = (claimed1 == child) ? msg_u64_0(child, "retainCount") : 999ULL; /* 2 inside pool */
    objc_autorelease(objc_retain(child));
    g_out_results[36] = msg_u64_0(child, "retainCount"); /* 3 inside pool */
    pop_pool(pool);
    g_out_results[37] = msg_u64_0(child, "retainCount"); /* back to 1 after pool pop! */

    /* Optimized ARM64 return-value handoff WITH `mov x29, x29` (`0xaa1d03fd`) marker! */
    void *pool2 = push_pool();
    register void *x0_arg __asm__("x0") = child;
    __asm__ volatile(
        "bl _objc_retainAutoreleaseReturnValue\n\t"
        "mov x29, x29\n\t"
        "bl _objc_unsafeClaimAutoreleasedReturnValue\n\t"
        : "+r"(x0_arg)
        :
        : "x1", "x2", "x3", "x4", "x5", "x6", "x7", "x8", "x16", "x17", "x30", "memory", "cc"
    );
    g_out_results[38] = (x0_arg == child) ? msg_u64_0(child, "retainCount") : 999ULL; /* 1: +0 fast handoff! */
    pop_pool(pool2);
    g_out_results[39] = msg_u64_0(child, "retainCount"); /* still 1 */

    objc_release(child);
    objc_release(base);
    return 42;
}
"""


class AAPCS64UnitTests(unittest.TestCase):
    """Unit tests for `wsl/arm64_aapcs64.py`."""

    def setUp(self):
        self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        self.stack_base = 0x70000000
        self.stack_size = 0x10000
        self.uc.mem_map(self.stack_base, self.stack_size, UC_PROT_ALL)
        self.uc.reg_write(regs.UC_ARM64_REG_SP, self.stack_base + 0x8000)

    def test_pack_and_unpack_mixed_gpr_simd_and_darwin_stack_spills(self):
        types = [
            aapcs64.ID,
            aapcs64.SEL,
            aapcs64.INT64,
            aapcs64.UINT32,
            aapcs64.BOOL,
            aapcs64.INT64,
            aapcs64.INT64,
            aapcs64.INT64,
            # Stack-spilled scalars (natural alignment on Darwin ARM64):
            aapcs64.INT8,
            aapcs64.INT16,
            aapcs64.INT32,
            aapcs64.INT64,
            # SIMD scalars + HFA:
            aapcs64.FLOAT32,
            aapcs64.FLOAT64,
            aapcs64.HFA(aapcs64.FLOAT64, 4),
        ]
        expected = (
            0x4800001000,
            0x4800002000,
            -987654321012,
            0xDEADBEEF,
            True,
            11,
            22,
            33,
            -7,
            -12345,
            -2000000000,
            777777777777,
            1.25,
            -6.5,
            (10.0, 20.0, 300.5, 400.25),
        )
        sp = aapcs64.pack_args(self.uc, types, expected, lr=0x7FFF00000000)
        self.assertEqual(sp & 0xF, 0)
        # Verify Darwin compact stack layout: i8 at +0, i16 at +2, i32 at +4, i64 at +8.
        s_i8, _, s_i16, s_i32, s_i64 = struct.unpack("<bBhiq", bytes(self.uc.mem_read(sp, 16)))
        self.assertEqual((s_i8, s_i16, s_i32, s_i64), (-7, -12345, -2000000000, 777777777777))

        got = aapcs64.unpack_args(self.uc, types)
        self.assertEqual(got, expected)

    def test_return_marshaling_for_hfa_nsrange_and_indirect_x8_struct(self):
        rect_t = aapcs64.HFA(aapcs64.FLOAT64, 4)
        aapcs64.write_return(self.uc, rect_t, (1.5, 2.5, 3.5, 4.5))
        self.assertEqual(aapcs64.read_return(self.uc, rect_t), (1.5, 2.5, 3.5, 4.5))

        range_t = aapcs64.Composite(16, 8)
        raw_range = struct.pack("<QQ", 0x1122334455667788, 0x99AABBCCDDEEFF00)
        aapcs64.write_return(self.uc, range_t, raw_range)
        self.assertEqual(aapcs64.read_return(self.uc, range_t), raw_range)

        big_t = aapcs64.Composite(32, 8)
        sret_buf = self.stack_base + 0x2000
        self.uc.reg_write(regs.UC_ARM64_REG_X8, sret_buf)
        raw_big = struct.pack("<4q", -10, 20, -30, 40)
        aapcs64.write_return(self.uc, big_t, raw_big)
        self.assertEqual(aapcs64.read_return(self.uc, big_t), raw_big)

        aapcs64.clear_nil_return(self.uc)
        self.assertEqual(self.uc.reg_read(regs.UC_ARM64_REG_X0), 0)
        self.assertEqual(self.uc.reg_read(regs.UC_ARM64_REG_X1), 0)
        self.assertEqual(aapcs64.read_return(self.uc, rect_t), (0.0, 0.0, 0.0, 0.0))

    def test_objc_signature_parser_flattens_nested_cgrect_hfa(self):
        sig = aapcs64.parse_objc_signature("{CGRect={CGPoint=dd}{CGSize=dd}}48@0:8{CGRect={CGPoint=dd}{CGSize=dd}}16d48")
        self.assertEqual(sig.return_type, aapcs64.HFA(aapcs64.FLOAT64, 4))
        self.assertEqual(
            sig.arg_types,
            (aapcs64.ID, aapcs64.SEL, aapcs64.HFA(aapcs64.FLOAT64, 4), aapcs64.FLOAT64),
        )


@unittest.skipUnless(os.path.isfile(thunks.DARLING_LIBOBJC_PATH), "Darling x86-64 libobjc not installed")
class ObjCThunksCorrectnessTests(unittest.TestCase):
    """End-to-end correctness tests comparing thunked x86-64 dispatch vs emulated ARM64 dispatch."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.work = Path(cls._tmp.name)

        # 1. Compile native x86-64 shared library of the test methods and register in Darling's libobjc.
        x64_c = cls.work / "methods_x64.c"
        x64_so = cls.work / "methods_x64.so"
        x64_c.write_text(SHARED_METHODS_C, encoding="utf-8")
        subprocess.run(["gcc", "-O2", "-shared", "-fPIC", str(x64_c), "-o", str(x64_so)], check=True)
        cls.native_methods_lib = ctypes.CDLL(str(x64_so))

        rt = thunks.DarlingLibObjC.get()
        cls.rt = rt
        cls.darling_base = rt.allocate_class_pair(rt.nsobject_class, "ThunkTestBenchBase", 0, allow_suffix=True)
        fn_addr = lambda name: ctypes.cast(getattr(cls.native_methods_lib, name), ctypes.c_void_p).value
        base_methods = [
            ("constant42", "q@:", "imp_constant42"),
            ("negateInt:", "q@:q", "imp_negateInt"),
            ("addInt:toInt:", "q@:qq", "imp_addInt_toInt"),
            ("sumTen:b:c:d:e:f:g:h:i:j:", "q@:qqqqqqcsiq", "imp_sumTen"),
            ("fmaDouble:mul:add:", "d@:ddd", "imp_fmaDouble"),
            ("mixFloat:doubleVal:bias:", "f@:fdi", "imp_mixFloat"),
            ("translatePoint:dx:dy:", "{Point2D=dd}@:{Point2D=dd}dd", "imp_translatePoint"),
            ("insetRect:dx:dy:", "{Rect4D=dddd}@:{Rect4D=dddd}dd", "imp_insetRect"),
            ("makeRangeWithLocation:length:", "{Range2Q=QQ}@:QQ", "imp_makeRange"),
            ("makeBigStructWithSeed:scale:", "{Big4Q=qqqq}@:qq", "imp_makeBigStruct"),
            ("tierValue", "q@:", "imp_base_tierValue"),
        ]
        for sel_name, enc, c_sym in base_methods:
            rt.add_method(cls.darling_base, sel_name, fn_addr(c_sym), enc)
        rt.register_class_pair(cls.darling_base)

        cls.darling_child = rt.allocate_class_pair(cls.darling_base, "ThunkTestBenchChild", 0, allow_suffix=True)
        rt.add_method(cls.darling_child, "tierValue", fn_addr("imp_child_tierValue"), "q@:")
        rt.add_method(cls.darling_child, "bonusWithFactor:", fn_addr("imp_bonusWithFactor"), "q@:q")
        rt.register_class_pair(cls.darling_child)

        # Native autoreleasePoolPush/Pop ARM64-callable host stubs? Even simpler:
        # provide tiny ARM64 functions in libPoolHelper or call Darling's pool from Python/C!
        # Let's expose poolPush / poolPop in the ARM64 runtime dylib for emulated, and
        # via a 2-slot native callback or C pool wrapper for thunked!
        # Wait: let's compile the ARM64 emulated libobjc dylib and the ARM64 guest harness binary!
        emu_c = cls.work / "emu_objc.c"
        emu_s = cls.work / "emu_tramp.S"
        (cls.work / "usr" / "lib").mkdir(parents=True, exist_ok=True)
        emu_dylib = cls.work / "usr" / "lib" / "libobjc.A.dylib"
        emu_c.write_text(EMULATED_ARM64_RUNTIME_C, encoding="utf-8")
        emu_s.write_text(EMULATED_ARM64_TRAMPOLINES_S, encoding="utf-8")
        subprocess.run(
            [
                "clang-15", "-target", "arm64-apple-macos11", "-ffreestanding", "-O2", "-nostdlib", "-fno-builtin", "-fuse-ld=lld",
                "-fno-stack-protector", "-dynamiclib", "-Wl,-install_name,/usr/lib/libobjc.A.dylib",
                str(emu_c), str(emu_s), "-o", str(emu_dylib),
            ],
            check=True,
        )
        cls.emu_dylib = emu_dylib

        harness_c = cls.work / "harness.c"
        harness_bin = cls.work / "harness"
        harness_c.write_text(GUEST_HARNESS_C, encoding="utf-8")
        subprocess.run(
            [
                "clang-15", "-target", "arm64-apple-macos11", "-ffreestanding", "-O2", "-nostdlib", "-fno-builtin", "-fuse-ld=lld",
                "-fno-stack-protector", "-Wl,-e,_main",
                str(harness_c), str(emu_dylib), "-o", str(harness_bin),
            ],
            check=True,
        )
        cls.harness_bin = harness_bin

    @classmethod
    def tearDownClass(cls):
        thunks.set_enabled(True)
        cls._tmp.cleanup()

    def _run_harness(self, *, use_thunks: bool) -> tuple[list[int], dict]:
        thunks.set_enabled(use_thunks)
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX)

        # Map main binary segments
        main_img = arm64_dyld.Image(self.harness_bin, 0)
        entry = None
        # Find LC_MAIN entryoff
        raw = bytes(main_img.data)
        ncmds = struct.unpack_from("<I", raw, 16)[0]
        pos = 32
        entryoff = 0
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", raw, pos)
            if cmd == 0x80000028:
                entryoff = struct.unpack_from("<Q", raw, pos + 8)[0]
            pos += cmdsize

        mapped = 0
        for vm, length, fileoff, filesize, prot in main_img.segments:
            if not prot or not length:
                continue
            base = vm & ~0xFFF
            span = ((vm - base + length + 0xFFF) // 0x1000) * 0x1000
            uc.mem_map(base, span, UC_PROT_ALL)
            mapped += span
            if filesize:
                uc.mem_write(vm, bytes(main_img.data[fileoff : fileoff + filesize]))
            if fileoff <= entryoff < fileoff + filesize and (prot & 4):
                entry = vm + entryoff - fileoff
        main_img.close()

        loader = arm64_dyld.Loader(uc, self.harness_bin, self.work, mapped)
        loader.initialize()

        def sym(image, name):
            addr = arm64_dyld.find_export(image, name)
            if addr is None:
                raise KeyError(f"Missing export {name}")
            return addr

        main_loaded = loader.main
        libobjc_loaded = loader.images[1]
        out_addr = sym(main_loaded, "_g_out_results")
        cls_nsobj_slot = sym(main_loaded, "_g_cls_NSObject")
        cls_base_slot = sym(main_loaded, "_g_cls_BenchBase")
        cls_child_slot = sym(main_loaded, "_g_cls_BenchChild")
        pool_push_slot = sym(main_loaded, "_g_fn_pool_push")
        pool_pop_slot = sym(main_loaded, "_g_fn_pool_pop")

        if use_thunks:
            mgr = thunks.ObjCThunkManager.for_machine(uc, create=True)
            mgr.reset_stats()
            # Install tiny pool push/pop helper hooks so the guest harness exercises Darling's real AutoreleasePoolPage!
            pool_page = 0x6002010000
            uc.mem_map(pool_page, 0x1000, UC_PROT_ALL)
            uc.mem_write(pool_page, struct.pack("<I", 0xD65F03C0))       # ret
            uc.mem_write(pool_page + 16, struct.pack("<I", 0xD65F03C0))  # ret

            def pool_hook(u, address, size, user):
                if address == pool_page:
                    tok = self.rt.push_autorelease_pool()
                    u.reg_write(regs.UC_ARM64_REG_X0, tok)
                elif address == pool_page + 16:
                    tok = u.reg_read(regs.UC_ARM64_REG_X0)
                    self.rt.pop_autorelease_pool(tok)

            uc.hook_add(1 << 2, pool_hook, begin=pool_page, end=pool_page + 32)  # UC_HOOK_CODE = 4
            uc.mem_write(cls_nsobj_slot, struct.pack("<Q", self.rt.nsobject_class))
            uc.mem_write(cls_base_slot, struct.pack("<Q", self.darling_base))
            uc.mem_write(cls_child_slot, struct.pack("<Q", self.darling_child))
            uc.mem_write(pool_push_slot, struct.pack("<Q", pool_page))
            uc.mem_write(pool_pop_slot, struct.pack("<Q", pool_page + 16))
        else:
            uc.mem_write(cls_nsobj_slot, struct.pack("<Q", sym(libobjc_loaded, "_OBJC_CLASS_$_NSObject")))
            uc.mem_write(cls_base_slot, struct.pack("<Q", sym(libobjc_loaded, "_OBJC_CLASS_$_BenchBase")))
            uc.mem_write(cls_child_slot, struct.pack("<Q", sym(libobjc_loaded, "_OBJC_CLASS_$_BenchChild")))
            uc.mem_write(pool_push_slot, struct.pack("<Q", sym(libobjc_loaded, "_objc_autoreleasePoolPush")))
            uc.mem_write(pool_pop_slot, struct.pack("<Q", sym(libobjc_loaded, "_objc_autoreleasePoolPop")))

        stack = 0x7000000000
        stack_size = 0x40000
        sentinel = 0x7FFF00000000
        uc.mem_map(stack, stack_size, UC_PROT_ALL)
        uc.mem_map(sentinel, 0x1000, UC_PROT_ALL)
        uc.reg_write(regs.UC_ARM64_REG_SP, stack + stack_size - 32)
        uc.reg_write(regs.UC_ARM64_REG_LR, sentinel)

        uc.emu_start(entry, sentinel)
        exit_code = uc.reg_read(regs.UC_ARM64_REG_X0)
        self.assertEqual(exit_code, 42)

        results = list(struct.unpack("<40Q", bytes(uc.mem_read(out_addr, 40 * 8))))
        stats = thunks.ObjCThunkManager.for_machine(uc, create=False).stats() if use_thunks else {}
        loader.close()
        return results, stats

    def test_arm64_dyld_file_is_untouched_and_all_8_symbols_are_registered(self):
        # Verify wsl/arm64_dyld.py source has not been modified to import or reference thunks.
        dyld_src = (WSL_DIR / "arm64_dyld.py").read_text(encoding="utf-8")
        self.assertNotIn("objc_thunks", dyld_src)
        self.assertNotIn("thunks_init", dyld_src)
        completed = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "diff", "--name-only", "HEAD", "--", "wsl/arm64_dyld.py"],
            capture_output=True,
            text=True,
        )
        if completed.returncode == 0:
            self.assertEqual(completed.stdout.strip(), "")
        self.assertTrue(getattr(arm64_dyld, "_objc_thunks_registered", False))

        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        mgr = thunks.ObjCThunkManager.for_machine(uc, create=True)
        for sym_name in thunks.THUNKED_SYMBOLS:
            addr_plain = mgr.thunk_address(sym_name)
            addr_under = mgr.thunk_address("_" + sym_name)
            self.assertIsNotNone(addr_plain, sym_name)
            self.assertEqual(addr_plain, addr_under)
            self.assertTrue(mgr.thunk_base <= addr_plain < mgr.thunk_end)

    def test_battery_of_19_selectors_and_arc_thunks_match_emulated_arm64_bit_for_bit(self):
        emu_vals, _ = self._run_harness(use_thunks=False)
        thunk_vals, stats = self._run_harness(use_thunks=True)

        labels = [
            "0: -[NSObject self]",
            "1: -[NSObject class] == +[NSObject class]",
            "2: -[NSObject superclass]",
            "3: -[NSObject isKindOfClass:]",
            "4: -[NSObject isMemberOfClass:]",
            "5: -[NSObject respondsToSelector:]",
            "6: -[NSObject isEqual:]",
            "7: -[NSObject hash]",
            "8: -[BenchBase constant42]",
            "9: -[BenchBase negateInt:]",
            "10: -[BenchBase addInt:toInt:]",
            "11: -[BenchBase sumTen:b:c:d:e:f:g:h:i:j:] (Darwin stack spill)",
            "12: -[BenchBase fmaDouble:mul:add:]",
            "13: -[BenchBase mixFloat:doubleVal:bias:]",
            "14: -[BenchBase translatePoint:dx:dy:] .x (CGPoint HFA)",
            "15: -[BenchBase translatePoint:dx:dy:] .y (CGPoint HFA)",
            "16: -[BenchBase insetRect:dx:dy:] .x (CGRect 32B HFA)",
            "17: -[BenchBase insetRect:dx:dy:] .y (CGRect 32B HFA)",
            "18: -[BenchBase insetRect:dx:dy:] .w (CGRect 32B HFA)",
            "19: -[BenchBase insetRect:dx:dy:] .h (CGRect 32B HFA)",
            "20: -[BenchBase makeRangeWithLocation:length:] .loc (16B struct)",
            "21: -[BenchBase makeRangeWithLocation:length:] .len (16B struct)",
            "22: -[BenchBase makeBigStructWithSeed:scale:] .a (32B X8 indirect)",
            "23: -[BenchBase makeBigStructWithSeed:scale:] .b",
            "24: -[BenchBase makeBigStructWithSeed:scale:] .c",
            "25: -[BenchBase makeBigStructWithSeed:scale:] .d",
            "26: objc_msgSend_stret == X8 indirect Big4Q",
            "27: -[BenchChild tierValue] (override)",
            "28: objc_msgSendSuper -[BenchBase tierValue]",
            "29: -[BenchChild bonusWithFactor:]",
            "30: nil receiver integer return == 0",
            "31: nil receiver CGRect HFA D0..D3 == 0.0",
            "32: initial retainCount == 1",
            "33: retainCount after objc_retain == 2",
            "34: retainCount after objc_release == 1",
            "35: unoptimized objc_retainAutoreleaseReturnValue + unsafeClaim rc == 2",
            "36: objc_autorelease inside pool rc == 3",
            "37: retainCount after autoreleasePoolPop == 1",
            "38: optimized `mov x29, x29` retainAutoreleaseRV + unsafeClaim rc == 1",
            "39: final retainCount == 1",
        ]
        for idx, label in enumerate(labels):
            self.assertEqual(
                thunk_vals[idx],
                emu_vals[idx],
                f"Mismatch at {label}: thunk={thunk_vals[idx]:#x} vs emulated={emu_vals[idx]:#x}",
            )

        # Spot-check expected semantic values as well (not trivially zero).
        self.assertEqual(thunk_vals[8], 42)
        self.assertEqual(thunk_vals[9], 1234567890123)
        self.assertEqual(thunk_vals[10], 42)
        self.assertEqual(thunk_vals[11], 10 + 20 + 30 + 40 + 50 + 60 - 5 - 300 + 100000 + 9000000000)
        self.assertEqual(struct.unpack("<d", struct.pack("<Q", thunk_vals[12]))[0], 10.75)
        self.assertEqual((thunk_vals[27], thunk_vals[28], thunk_vals[29]), (250, 100, 757))
        self.assertEqual((thunk_vals[32], thunk_vals[33], thunk_vals[34], thunk_vals[35], thunk_vals[37], thunk_vals[38]), (1, 2, 1, 2, 1, 1))

        # Verify every single one of the 8 required runtime symbols fired natively!
        by_sym = stats["bySymbol"]
        for sym_name in thunks.THUNKED_SYMBOLS:
            self.assertGreater(by_sym[sym_name], 0, f"Expected thunk hits for {sym_name}, got {by_sym}")
        self.assertEqual(stats["fallbackDispatches"], 0)
        self.assertGreater(stats["nativeDispatches"], 30)

    def test_pre_unicorn_entry_catches_call_before_entering_tcg(self):
        thunks.set_enabled(True)
        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        mgr = thunks.ObjCThunkManager.for_machine(uc, create=True)
        mgr.reset_stats()

        stack = 0x70000000
        sentinel = 0x7FFF00000000
        uc.mem_map(stack, 0x10000, UC_PROT_ALL)
        uc.mem_map(sentinel, 0x1000, UC_PROT_ALL)

        # Count any actual guest instruction execution inside Unicorn: must be ZERO!
        executed_insns = []
        uc.hook_add(1 << 2, lambda u, a, s, d: executed_insns.append(a), begin=1, end=mgr.thunk_base - 1)

        msg_send_thunk = mgr.thunk_address("_objc_msgSend")
        sel_alloc = self.rt.sel_registerName("alloc")
        sel_init = self.rt.sel_registerName("init")
        sel_add = self.rt.sel_registerName("addInt:toInt:")
        release_thunk = mgr.thunk_address("_objc_release")

        # 1. [ThunkTestBenchChild alloc] before Unicorn execution
        aapcs64.pack_args(uc, [aapcs64.ID, aapcs64.SEL], [self.darling_child, sel_alloc], sp=stack + 0x8000, lr=sentinel)
        uc.emu_start(msg_send_thunk, sentinel)
        obj = aapcs64.read_return(uc, aapcs64.ID)
        self.assertNotEqual(obj, 0)

        # 2. [obj init]
        aapcs64.pack_args(uc, [aapcs64.ID, aapcs64.SEL], [obj, sel_init], sp=stack + 0x8000, lr=sentinel)
        uc.emu_start(msg_send_thunk, sentinel)
        obj = aapcs64.read_return(uc, aapcs64.ID)

        # 3. [obj addInt:1000 toInt:337]
        aapcs64.pack_args(
            uc,
            [aapcs64.ID, aapcs64.SEL, aapcs64.INT64, aapcs64.INT64],
            [obj, sel_add, 1000, 337],
            sp=stack + 0x8000,
            lr=sentinel,
        )
        uc.emu_start(msg_send_thunk, sentinel)
        self.assertEqual(aapcs64.read_return(uc, aapcs64.INT64), 1337)

        # 4. objc_release(obj)
        aapcs64.pack_args(uc, [aapcs64.ID], [obj], sp=stack + 0x8000, lr=sentinel)
        uc.emu_start(release_thunk, sentinel)

        self.assertEqual(executed_insns, [])
        self.assertEqual(mgr.stats()["nativeDispatches"], 4)

    def test_guest_macho_objc_subclass_inherits_darling_nsobject_and_mutates_ivars(self):
        thunks.set_enabled(True)
        src = r"""
typedef _Bool BOOL;
__attribute__((objc_root_class))
@interface NSObject {
    Class isa;
}
+ (id)new;
+ (id)self;
- (unsigned long)retainCount;
- (BOOL)isKindOfClass:(Class)cls;
@end

@interface GuestCounter : NSObject {
    long _value;
}
- (void)add:(long)delta;
- (long)current;
@end

@implementation GuestCounter
- (void)add:(long)delta { _value += delta; }
- (long)current { return _value; }
@end

@interface GuestCounter (Triple)
- (long)tripledPlus:(long)extra;
@end

@implementation GuestCounter (Triple)
- (long)tripledPlus:(long)extra { return [self current] * 3 + extra; }
@end

extern void *objc_retain(void *);
extern void objc_release(void *);

int main(void) {
    GuestCounter *c = [GuestCounter new];
    if (!c) return 90;
    if (![c isKindOfClass:(Class)[NSObject self]]) return 91;
    objc_retain(c);
    if ([c retainCount] != 2) return 92;
    objc_release(c);
    if ([c retainCount] != 1) return 93;
    [c add:10];
    [c add:3];
    long ans = [c tripledPlus:3];
    objc_release(c);
    return (int)ans;
}
"""
        m_file = self.work / "guest_counter.m"
        bin_file = self.work / "guest_counter"
        m_file.write_text(src, encoding="utf-8")
        sys_s = self.work / "stub_sys.S"
        sys_dylib = self.work / "libSystem.B.dylib"
        sys_s.write_text(".text\n.globl dyld_stub_binder\ndyld_stub_binder:\n ret\n", encoding="utf-8")
        subprocess.run(
            [
                "clang-15", "-target", "arm64-apple-macos11", "-nostdlib", "-fuse-ld=lld",
                "-dynamiclib", "-Wl,-install_name,/usr/lib/libSystem.B.dylib",
                str(sys_s), "-o", str(sys_dylib),
            ],
            check=True,
        )
        subprocess.run(
            [
                "clang-15", "-target", "arm64-apple-macos11", "-O1", "-nostdlib", "-fno-builtin",
                "-Xclang", "-fno-objc-convert-messages-to-runtime-calls",
                "-fuse-ld=lld", "-fno-stack-protector", "-Wl,-e,_main",
                str(m_file), str(sys_dylib), str(self.emu_dylib), "-o", str(bin_file),
            ],
            check=True,
        )

        uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        uc.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX)
        main_img = arm64_dyld.Image(bin_file, 0)
        raw = bytes(main_img.data)
        ncmds = struct.unpack_from("<I", raw, 16)[0]
        pos = 32
        entryoff = 0
        for _ in range(ncmds):
            cmd, cmdsize = struct.unpack_from("<II", raw, pos)
            if cmd == 0x80000028:
                entryoff = struct.unpack_from("<Q", raw, pos + 8)[0]
            pos += cmdsize
        entry = None
        mapped = 0
        for vm, length, fileoff, filesize, prot in main_img.segments:
            if not prot or not length:
                continue
            base = vm & ~0xFFF
            span = ((vm - base + length + 0xFFF) // 0x1000) * 0x1000
            uc.mem_map(base, span, UC_PROT_ALL)
            mapped += span
            if filesize:
                uc.mem_write(vm, bytes(main_img.data[fileoff : fileoff + filesize]))
            if fileoff <= entryoff < fileoff + filesize and (prot & 4):
                entry = vm + entryoff - fileoff
        main_img.close()

        # Bind _OBJC_CLASS_$_NSObject to Darling's real NSObject via a minimal root without emu_dylib's NSObject symbol:
        empty_root = self.work / "stub_root"
        (empty_root / "usr" / "lib").mkdir(parents=True, exist_ok=True)
        stub_s = self.work / "stub_objc.S"
        stub_dylib = empty_root / "usr" / "lib" / "libobjc.A.dylib"
        stub_s.write_text(
            ".text\n.globl _objc_msgSend\n_objc_msgSend:\n.globl _objc_retain\n_objc_retain:\n"
            ".globl _objc_release\n_objc_release:\n.globl dyld_stub_binder\ndyld_stub_binder:\n ret\n"
            ".data\n.globl _OBJC_CLASS_$_NSObject\n_OBJC_CLASS_$_NSObject: .quad 0\n"
            ".globl _OBJC_METACLASS_$_NSObject\n_OBJC_METACLASS_$_NSObject: .quad 0\n"
            ".globl __objc_empty_cache\n__objc_empty_cache: .quad 0, 0\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                "clang-15", "-target", "arm64-apple-macos11", "-nostdlib", "-fuse-ld=lld",
                "-dynamiclib", "-Wl,-install_name,/usr/lib/libobjc.A.dylib",
                str(stub_s), "-o", str(stub_dylib),
            ],
            check=True,
        )

        from arm64_bridge import HostBridge
        bridge = HostBridge(uc, {1: bytearray(), 2: bytearray()})
        loader = arm64_dyld.Loader(uc, bin_file, empty_root, mapped, bridge=bridge)
        loader.initialize()

        stack = 0x7000000000
        sentinel = 0x7FFF00000000
        uc.mem_map(stack, 0x40000, UC_PROT_ALL)
        uc.mem_map(sentinel, 0x1000, UC_PROT_ALL)
        uc.reg_write(regs.UC_ARM64_REG_SP, stack + 0x38000)
        uc.reg_write(regs.UC_ARM64_REG_LR, sentinel)

        uc.emu_start(entry, sentinel)
        self.assertEqual(uc.reg_read(regs.UC_ARM64_REG_X0), 42)
        mgr = thunks.ObjCThunkManager.for_machine(uc, create=False)
        st = mgr.stats()
        self.assertGreater(st["nativeDispatches"], 0)
        self.assertGreater(st["guestImpDispatches"], 0)
        loader.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
