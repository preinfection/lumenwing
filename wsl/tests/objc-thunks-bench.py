#!/usr/bin/env python3
"""100k-call benchmark: Emulated ARM64 `objc_msgSend` vs Native x86-64 Thunked `objc_msgSend`.

Measures per-call latency and throughput over 100,000 Objective-C message sends
across two primary execution patterns:
  1. Pre-Unicorn boundary dispatch (`uc.emu_start(objc_msgSend, sentinel)` per call):
     Emulated ARM64 `objc_msgSend` (full Unicorn entry/lookup/method/exit) vs
     Thunked x86-64 `objc_msgSend` (caught BEFORE entering Unicorn, dispatched
     natively via Darling's x86-64 `libobjc.A.dylib`).
  2. In-guest ARM64 Mach-O execution loop (100,000 calls inside compiled guest code):
     Standard `macrun` guest execution vs Thunked zero-exit C `UC_HOOK_CODE` +
     Darling x86-64 `libobjc.A.dylib` dispatch (including mixed integer, `CGRect`
     HFA, `objc_msgSendSuper`, and `objc_retain`/`objc_release` traffic).

Usage (inside WSL):
  PYTHONPATH=/root/macrun-tools/arm64-deps:wsl python3 wsl/tests/objc-thunks-bench.py [--calls 100000] [--repeats 3] [--json]
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import statistics
import struct
import subprocess
import sys
import tempfile
import time

REPO_ROOT = Path(__file__).resolve().parents[2]
WSL_DIR = REPO_ROOT / "wsl"
sys.path.insert(0, "/root/macrun-tools/arm64-deps")
sys.path.insert(0, str(WSL_DIR))

from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn import arm64_const as regs

import arm64_aapcs64 as aapcs64
import arm64_dyld
import arm64_fast_memory
from arm64_runner import Runner
import arm64_thunks_init  # noqa: F401
import arm64_objc_thunks as thunks


NATIVE_METHODS_C = r"""
#include <stdint.h>

typedef struct { double x, y, w, h; } Rect4D;

int64_t bench_add(void *self, void *cmd, int64_t a, int64_t b) {
    (void)self; (void)cmd;
    return a + b + 3;
}

Rect4D bench_inset(void *self, void *cmd, Rect4D r, double dx, double dy) {
    (void)self; (void)cmd;
    Rect4D out = { r.x + dx, r.y + dy, r.w - 2.0 * dx, r.h - 2.0 * dy };
    return out;
}

int64_t bench_base_val(void *self, void *cmd) {
    (void)self; (void)cmd;
    return 11;
}

typedef int (*uc_reg_read_fn)(void *uc, int regid, void *value);
typedef int (*uc_reg_write_fn)(void *uc, int regid, const void *value);
typedef int (*uc_emu_start_fn)(void *uc, uint64_t begin, uint64_t until, uint64_t timeout, uint64_t count);
typedef uint64_t (*dispatch_before_fn)(void *ctx, void *uc, uint64_t address);

uint64_t drive_emulated_boundary_100k(
    void *uc,
    uint64_t entry_addr,
    uint64_t obj,
    uint64_t sel_add,
    uint64_t sentinel,
    uint64_t calls,
    uc_reg_write_fn reg_write,
    uc_reg_read_fn reg_read,
    uc_emu_start_fn emu_start,
    int r_x0, int r_x1, int r_x2, int r_x3, int r_lr
) {
    uint64_t acc = 0;
    for (uint64_t i = 0; i < calls; i++) {
        reg_write(uc, r_x0, &obj);
        reg_write(uc, r_x1, &sel_add);
        reg_write(uc, r_x2, &i);
        uint64_t a3 = 7;
        reg_write(uc, r_x3, &a3);
        reg_write(uc, r_lr, &sentinel);
        emu_start(uc, entry_addr, sentinel, 0, 0);
        uint64_t rv = 0;
        reg_read(uc, r_x0, &rv);
        acc += rv;
    }
    return acc;
}

uint64_t drive_pre_unicorn_100k(
    void *ctx,
    void *uc,
    uint64_t thunk_addr,
    uint64_t obj,
    uint64_t sel_add,
    uint64_t sentinel,
    uint64_t calls,
    uc_reg_write_fn reg_write,
    uc_reg_read_fn reg_read,
    dispatch_before_fn dispatch_fn,
    int r_x0, int r_x1, int r_x2, int r_x3, int r_lr
) {
    uint64_t acc = 0;
    for (uint64_t i = 0; i < calls; i++) {
        reg_write(uc, r_x0, &obj);
        reg_write(uc, r_x1, &sel_add);
        reg_write(uc, r_x2, &i);
        uint64_t a3 = 7;
        reg_write(uc, r_x3, &a3);
        reg_write(uc, r_lr, &sentinel);
        dispatch_fn(ctx, uc, thunk_addr);
        uint64_t rv = 0;
        reg_read(uc, r_x0, &rv);
        acc += rv;
    }
    return acc;
}

typedef int64_t (*darling_msg_add_fn)(void *self, void *cmd, int64_t a, int64_t b);

uint64_t drive_raw_darling_100k(void *msg_send_fn, uint64_t obj, uint64_t sel_add, uint64_t calls) {
    darling_msg_add_fn fn = (darling_msg_add_fn)msg_send_fn;
    void *o = (void *)(uintptr_t)obj;
    void *s = (void *)(uintptr_t)sel_add;
    uint64_t acc = 0;
    for (uint64_t i = 0; i < calls; i++) {
        acc += (uint64_t)fn(o, s, (int64_t)i, 7);
    }
    return acc;
}
"""

EMULATED_LIBOBJC_C = NATIVE_METHODS_C + r"""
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
    struct emu_method methods[16];
};

struct emu_obj {
    struct emu_class *isa;
    int64_t rc;
};

static uint8_t g_heap[65536] __attribute__((aligned(16)));
static usize g_bump = 16;

static int streq(const char *a, const char *b) {
    if (a == b) return 1;
    if (!a || !b) return 0;
    while (*a && *b) { if (*a != *b) return 0; a++; b++; }
    return *a == *b;
}

static void *nsobj_alloc(struct emu_class *cls, const char *cmd) {
    (void)cmd;
    struct emu_obj *o = (struct emu_obj *)(g_heap + g_bump);
    g_bump += 32;
    o->isa = cls;
    o->rc = 1;
    return o;
}
static void *nsobj_init(void *self, const char *cmd) { (void)cmd; return self; }
static void *nsobj_self(void *self, const char *cmd) { (void)cmd; return self; }

void *objc_retain(void *obj) {
    if (obj) ((struct emu_obj *)obj)->rc++;
    return obj;
}
void objc_release(void *obj) {
    if (obj) ((struct emu_obj *)obj)->rc--;
}

extern struct emu_class OBJC_CLASS_$_NSObject;
extern struct emu_class OBJC_METACLASS_$_NSObject;
extern struct emu_class OBJC_CLASS_$_BenchBase;
extern struct emu_class OBJC_METACLASS_$_BenchBase;
extern struct emu_class OBJC_CLASS_$_BenchTarget;
extern struct emu_class OBJC_METACLASS_$_BenchTarget;

struct emu_class OBJC_METACLASS_$_NSObject = {
    &OBJC_METACLASS_$_NSObject, &OBJC_CLASS_$_NSObject, "NSObject", 40, 1,
    { {"alloc", (void *)nsobj_alloc} }
};
struct emu_class OBJC_CLASS_$_NSObject = {
    &OBJC_METACLASS_$_NSObject, 0, "NSObject", 16, 2,
    { {"init", (void *)nsobj_init}, {"self", (void *)nsobj_self} }
};
struct emu_class OBJC_METACLASS_$_BenchBase = {
    &OBJC_METACLASS_$_NSObject, &OBJC_METACLASS_$_NSObject, "BenchBase", 40, 0, {}
};
struct emu_class OBJC_CLASS_$_BenchBase = {
    &OBJC_METACLASS_$_BenchBase, &OBJC_CLASS_$_NSObject, "BenchBase", 16, 1,
    { {"baseVal", (void *)bench_base_val} }
};
struct emu_class OBJC_METACLASS_$_BenchTarget = {
    &OBJC_METACLASS_$_NSObject, &OBJC_METACLASS_$_BenchBase, "BenchTarget", 40, 0, {}
};
struct emu_class OBJC_CLASS_$_BenchTarget = {
    &OBJC_METACLASS_$_BenchTarget, &OBJC_CLASS_$_BenchBase, "BenchTarget", 16, 2,
    { {"addInt:toInt:", (void *)bench_add}, {"insetRect:dx:dy:", (void *)bench_inset} }
};

void *emu_lookup(struct emu_obj *self, const char *sel) {
    if (!self || !sel) return 0;
    for (struct emu_class *c = self->isa; c; c = c->superclass) {
        for (int i = 0; i < c->method_count; i++) {
            if (streq(c->methods[i].name, sel)) return c->methods[i].imp;
        }
    }
    return 0;
}

struct emu_super { void *receiver; struct emu_class *super_class; };
void *emu_lookup_super(struct emu_super *sup, const char *sel, void **out_recv) {
    if (!sup || !sup->receiver || !sup->super_class || !sel) return 0;
    *out_recv = sup->receiver;
    for (struct emu_class *c = sup->super_class; c; c = c->superclass) {
        for (int i = 0; i < c->method_count; i++) {
            if (streq(c->methods[i].name, sel)) return c->methods[i].imp;
        }
    }
    return 0;
}
"""

EMULATED_LIBOBJC_S = r"""
.text
.p2align 2
.globl _objc_msgSend
_objc_msgSend:
    cbz x0, 1f
    stp x29, x30, [sp, #-112]!
    stp x0, x1, [sp, #16]
    stp x2, x3, [sp, #32]
    stp d0, d1, [sp, #48]
    stp d2, d3, [sp, #64]
    stp d4, d5, [sp, #80]
    bl _emu_lookup
    mov x17, x0
    ldp x0, x1, [sp, #16]
    ldp x2, x3, [sp, #32]
    ldp d0, d1, [sp, #48]
    ldp d2, d3, [sp, #64]
    ldp d4, d5, [sp, #80]
    ldp x29, x30, [sp], #112
    cbz x17, 1f
    br x17
1:
    mov x0, #0
    mov x1, #0
    movi v0.2d, #0
    movi v1.2d, #0
    ret

.globl _objc_msgSendSuper
_objc_msgSendSuper:
    cbz x0, 1b
    stp x29, x30, [sp, #-64]!
    stp x0, x1, [sp, #16]
    stp x2, x3, [sp, #32]
    add x2, sp, #48
    str xzr, [x2]
    bl _emu_lookup_super
    mov x17, x0
    ldr x0, [sp, #48]
    ldr x1, [sp, #24]
    ldp x2, x3, [sp, #32]
    ldp x29, x30, [sp], #64
    cbz x17, 1b
    br x17

.globl dyld_stub_binder
dyld_stub_binder:
    ret
"""

GUEST_LOOP_C = r"""
#include <stdint.h>

typedef struct { double x, y, w, h; } Rect4D;
typedef struct { void *receiver; void *super_class; } ObjCSuper;

extern void *objc_msgSend(void);
extern void *objc_msgSendSuper(void);
extern void *objc_retain(void *);
extern void objc_release(void *);

uint64_t g_iters = 100000;
void *g_target_cls = 0;
void *g_base_cls = 0;
uint64_t g_checksum = 0;

int main(void) {
    void *(*msg_id0)(void *, const char *) = (void *)objc_msgSend;
    int64_t (*msg_add)(void *, const char *, int64_t, int64_t) = (void *)objc_msgSend;
    Rect4D  (*msg_inset)(void *, const char *, Rect4D, double, double) = (void *)objc_msgSend;
    int64_t (*msg_sup)(ObjCSuper *, const char *) = (void *)objc_msgSendSuper;

    void *obj = msg_id0(msg_id0(g_target_cls, "alloc"), "init");
    uint64_t n = g_iters;
    int64_t acc = 0;
    Rect4D r = { 0.0, 0.0, 1000.0, 1000.0 };
    ObjCSuper sup = { obj, g_base_cls };

    /* Each loop body performs 1 objc_msgSend; n iterations = n total calls */
    for (uint64_t i = 0; i < n; i++) {
        uint64_t kind = i & 3ULL;
        if (kind == 0) {
            acc += msg_add(obj, "addInt:toInt:", (int64_t)i, 7);
        } else if (kind == 1) {
            r = msg_inset(obj, "insetRect:dx:dy:", r, 0.5, -0.5);
            acc += (int64_t)r.x;
        } else if (kind == 2) {
            acc += msg_sup(&sup, "baseVal");
        } else {
            objc_retain(obj);
            objc_release(obj);
            acc += 1;
        }
    }
    objc_release(obj);
    g_checksum = (uint64_t)acc;
    return 0;
}
"""


def _map_main_and_load(uc, binary_path: Path, lib_root: Path):
    main_img = arm64_dyld.Image(binary_path, 0)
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

    loader = arm64_dyld.Loader(uc, binary_path, lib_root, mapped)
    loader.initialize()
    return entry, loader


def run_benchmarks(calls: int = 100_000, repeats: int = 3) -> dict:
    rt = thunks.DarlingLibObjC.get()

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "usr" / "lib").mkdir(parents=True, exist_ok=True)

        # Build native x86-64 methods and register BenchBase + BenchTarget in Darling's libobjc.
        x64_c = work / "native_methods.c"
        x64_so = work / "native_methods.so"
        x64_c.write_text(NATIVE_METHODS_C, encoding="utf-8")
        subprocess.run(["gcc", "-O3", "-shared", "-fPIC", str(x64_c), "-o", str(x64_so)], check=True)
        native_lib = ctypes.CDLL(str(x64_so))
        fn_addr = lambda s: ctypes.cast(getattr(native_lib, s), ctypes.c_void_p).value

        darling_base = rt.allocate_class_pair(rt.nsobject_class, "PerfBenchBase", 0, allow_suffix=True)
        rt.add_method(darling_base, "baseVal", fn_addr("bench_base_val"), "q@:")
        rt.register_class_pair(darling_base)

        darling_target = rt.allocate_class_pair(darling_base, "PerfBenchTarget", 0, allow_suffix=True)
        rt.add_method(darling_target, "addInt:toInt:", fn_addr("bench_add"), "q@:qq")
        rt.add_method(darling_target, "insetRect:dx:dy:", fn_addr("bench_inset"), "{Rect4D=dddd}@:{Rect4D=dddd}dd")
        rt.register_class_pair(darling_target)

        # Build ARM64 libobjc dylib + guest loop executable.
        emu_c = work / "emu_objc.c"
        emu_s = work / "emu_objc.S"
        emu_dylib = work / "usr" / "lib" / "libobjc.A.dylib"
        emu_c.write_text(EMULATED_LIBOBJC_C, encoding="utf-8")
        emu_s.write_text(EMULATED_LIBOBJC_S, encoding="utf-8")
        subprocess.run(
            [
                "clang-15", "-target", "arm64-apple-macos11", "-ffreestanding", "-O2",
                "-nostdlib", "-fno-builtin", "-fuse-ld=lld", "-fno-stack-protector",
                "-dynamiclib", "-Wl,-install_name,/usr/lib/libobjc.A.dylib",
                str(emu_c), str(emu_s), "-o", str(emu_dylib),
            ],
            check=True,
        )

        loop_c = work / "guest_loop.c"
        loop_bin = work / "guest_loop"
        loop_c.write_text(GUEST_LOOP_C, encoding="utf-8")
        subprocess.run(
            [
                "clang-15", "-target", "arm64-apple-macos11", "-ffreestanding", "-O2",
                "-nostdlib", "-fno-builtin", "-fuse-ld=lld", "-fno-stack-protector",
                "-Wl,-e,_main", str(loop_c), str(emu_dylib), "-o", str(loop_bin),
            ],
            check=True,
        )

        # ------------------------------------------------------------------
        # Benchmark 1: Boundary-Dispatched `objc_msgSend` over `calls` calls
        #   Identical C caller harness setting AAPCS64 regs X0..X3, LR and
        #   reading return X0 on both sides (no Python ctypes loop overhead):
        #   - Emulated: `uc_emu_start(emu_objc_msgSend, sentinel)` per call
        #   - Thunked:  `macrun_objc_dispatch_before_unicorn` catching the call
        #               BEFORE Unicorn execution -> Darling x86-64 libobjc
        # ------------------------------------------------------------------
        import unicorn.unicorn_py3.unicorn as uc_binding
        rw_p = ctypes.cast(uc_binding.uclib.uc_reg_write, ctypes.c_void_p).value
        rr_p = ctypes.cast(uc_binding.uclib.uc_reg_read, ctypes.c_void_p).value
        emu_p = ctypes.cast(uc_binding.uclib.uc_emu_start, ctypes.c_void_p).value
        disp_p = ctypes.cast(rt.lib.macrun_objc_dispatch_before_unicorn, ctypes.c_void_p).value

        drive_emu = native_lib.drive_emulated_boundary_100k
        drive_emu.argtypes = [
            ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64,
            ctypes.c_uint64, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        drive_emu.restype = ctypes.c_uint64

        drive_thk = native_lib.drive_pre_unicorn_100k
        drive_thk.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64,
            ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        drive_thk.restype = ctypes.c_uint64

        drive_raw = native_lib.drive_raw_darling_100k
        drive_raw.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64]
        drive_raw.restype = ctypes.c_uint64

        def bench_boundary(use_thunks: bool, *, with_guest_trace_hook: bool = True) -> tuple[list[float], int]:
            thunks.set_enabled(use_thunks)
            uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
            uc.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX)
            _, loader = _map_main_and_load(uc, loop_bin, work)
            libobjc_img = loader.images[1]
            stack = 0x7000000000
            sentinel = 0x7FFF00000000
            uc.mem_map(stack, 0x20000, UC_PROT_ALL)
            uc.mem_map(sentinel, 0x1000, UC_PROT_ALL)
            uc.reg_write(regs.UC_ARM64_REG_SP, stack + 0x18000)
            uc.reg_write(regs.UC_ARM64_REG_LR, sentinel)

            if use_thunks:
                mgr = thunks.ObjCThunkManager.for_machine(uc, create=True)
                msg_addr = mgr.thunk_address("_objc_msgSend")
                sel_alloc = rt.sel_registerName("alloc")
                sel_init = rt.sel_registerName("init")
                sel_add = rt.sel_registerName("addInt:toInt:")
                target_cls = darling_target
                ctx_void_p = ctypes.cast(ctypes.pointer(mgr.ctx), ctypes.c_void_p).value
            else:
                msg_addr = arm64_dyld.find_export(libobjc_img, "_objc_msgSend")
                sel_buf = stack + 0x1000
                uc.mem_write(sel_buf, b"alloc\x00")
                uc.mem_write(sel_buf + 32, b"init\x00")
                uc.mem_write(sel_buf + 64, b"addInt:toInt:\x00")
                sel_alloc, sel_init, sel_add = sel_buf, sel_buf + 32, sel_buf + 64
                target_cls = arm64_dyld.find_export(libobjc_img, "_OBJC_CLASS_$_BenchTarget")
                ctx_void_p = 0

            uc.reg_write(regs.UC_ARM64_REG_X0, target_cls)
            uc.reg_write(regs.UC_ARM64_REG_X1, sel_alloc)
            uc.reg_write(regs.UC_ARM64_REG_LR, sentinel)
            uc.emu_start(msg_addr, sentinel)
            obj = uc.reg_read(regs.UC_ARM64_REG_X0)

            uc.reg_write(regs.UC_ARM64_REG_X0, obj)
            uc.reg_write(regs.UC_ARM64_REG_X1, sel_init)
            uc.reg_write(regs.UC_ARM64_REG_LR, sentinel)
            uc.emu_start(msg_addr, sentinel)
            obj = uc.reg_read(regs.UC_ARM64_REG_X0)

            if not use_thunks and with_guest_trace_hook:
                # Standard non-native-runtime guest hook configuration (see arm64-experiment.py:412)
                state_insns = [0]
                uc.hook_add(UC_HOOK_CODE, lambda u, a, s, d: state_insns.__setitem__(0, state_insns[0] + 1))

            r_args = (
                regs.UC_ARM64_REG_X0,
                regs.UC_ARM64_REG_X1,
                regs.UC_ARM64_REG_X2,
                regs.UC_ARM64_REG_X3,
                regs.UC_ARM64_REG_LR,
            )

            # Warmup (1,000 calls)
            if use_thunks:
                drive_thk(ctx_void_p, uc._uch, msg_addr, obj, sel_add, sentinel, 1000, rw_p, rr_p, disp_p, *r_args)
            else:
                drive_emu(uc._uch, msg_addr, obj, sel_add, sentinel, 1000, rw_p, rr_p, emu_p, *r_args)

            times: list[float] = []
            checksum = 0
            for _ in range(repeats):
                t0 = time.perf_counter()
                if use_thunks:
                    checksum = int(drive_thk(ctx_void_p, uc._uch, msg_addr, obj, sel_add, sentinel, calls, rw_p, rr_p, disp_p, *r_args))
                else:
                    checksum = int(drive_emu(uc._uch, msg_addr, obj, sel_add, sentinel, calls, rw_p, rr_p, emu_p, *r_args))
                times.append(time.perf_counter() - t0)

            loader.close()
            return times, checksum

        def bench_raw_darling_msgsend() -> tuple[list[float], int]:
            sel_alloc = rt.sel_registerName("alloc")
            sel_init = rt.sel_registerName("init")
            sel_add = rt.sel_registerName("addInt:toInt:")
            msg_fn = ctypes.CFUNCTYPE(ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64)(rt.objc_msgsend_addr)
            obj = msg_fn(msg_fn(darling_target, sel_alloc), sel_init)
            drive_raw(rt.objc_msgsend_addr, obj, sel_add, 1000)
            times: list[float] = []
            checksum = 0
            for _ in range(repeats):
                t0 = time.perf_counter()
                checksum = int(drive_raw(rt.objc_msgsend_addr, obj, sel_add, calls))
                times.append(time.perf_counter() - t0)
            return times, checksum

        # ------------------------------------------------------------------
        # Benchmark 2: In-Guest Mixed Objective-C Loop over `calls` calls
        #   Emulated: Standard macrun Runner execution (instruction-traced guest
        #             emulation of ARM64 _objc_msgSend, _objc_msgSendSuper,
        #             _objc_retain, _objc_release, and method bodies)
        #   Thunked:  Fast-memory Runner execution with native C UC_HOOK_CODE
        #             thunks routing all 4 runtime symbols to Darling's x86-64
        #             libobjc.A.dylib with ZERO Unicorn exits!
        # ------------------------------------------------------------------
        def bench_in_guest_loop(use_thunks: bool) -> tuple[list[float], int, dict]:
            thunks.set_enabled(use_thunks)
            times: list[float] = []
            checksum = 0
            last_stats: dict = {}

            for _ in range(repeats):
                uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
                uc.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX)
                if use_thunks:
                    arm64_fast_memory.FastMemory(uc)
                entry, loader = _map_main_and_load(uc, loop_bin, work)
                main_img = loader.main
                libobjc_img = loader.images[1]

                iters_addr = arm64_dyld.find_export(main_img, "_g_iters")
                target_slot = arm64_dyld.find_export(main_img, "_g_target_cls")
                base_slot = arm64_dyld.find_export(main_img, "_g_base_cls")
                csum_addr = arm64_dyld.find_export(main_img, "_g_checksum")
                uc.mem_write(iters_addr, struct.pack("<Q", calls))

                if use_thunks:
                    mgr = thunks.ObjCThunkManager.for_machine(uc, create=True)
                    mgr.reset_stats()
                    uc.mem_write(target_slot, struct.pack("<Q", darling_target))
                    uc.mem_write(base_slot, struct.pack("<Q", darling_base))
                else:
                    # Standard non-native-runtime per-instruction hook as in arm64-experiment.py:412
                    state_insns = [0]
                    uc.hook_add(UC_HOOK_CODE, lambda u, a, s, d: state_insns.__setitem__(0, state_insns[0] + 1))
                    uc.mem_write(target_slot, struct.pack("<Q", arm64_dyld.find_export(libobjc_img, "_OBJC_CLASS_$_BenchTarget")))
                    uc.mem_write(base_slot, struct.pack("<Q", arm64_dyld.find_export(libobjc_img, "_OBJC_CLASS_$_BenchBase")))

                stack = 0x7000000000
                sentinel = 0x7FFF00000000
                uc.mem_map(stack, 0x40000, UC_PROT_ALL)
                uc.mem_map(sentinel, 0x1000, UC_PROT_ALL)
                uc.reg_write(regs.UC_ARM64_REG_SP, stack + 0x38000)
                uc.reg_write(regs.UC_ARM64_REG_LR, sentinel)

                runner = Runner(uc, None)
                runner.use_count = False
                run_state = {"instructions": 0}

                t0 = time.perf_counter()
                runner.run(entry, sentinel, run_state, 10**12, 300_000_000)
                dt = time.perf_counter() - t0
                times.append(dt)
                checksum = struct.unpack("<Q", bytes(uc.mem_read(csum_addr, 8)))[0]
                if use_thunks:
                    last_stats = thunks.ObjCThunkManager.for_machine(uc, create=False).stats()
                loader.close()

            return times, checksum, last_stats

        b_emu_times, b_emu_sum = bench_boundary(use_thunks=False, with_guest_trace_hook=True)
        b_unhooked_times, b_unhooked_sum = bench_boundary(use_thunks=False, with_guest_trace_hook=False)
        b_thk_times, b_thk_sum = bench_boundary(use_thunks=True)
        raw_times, raw_sum = bench_raw_darling_msgsend()
        expected_boundary_sum = sum(i + 7 + 3 for i in range(calls))
        assert b_emu_sum == expected_boundary_sum, (b_emu_sum, expected_boundary_sum)
        assert b_unhooked_sum == expected_boundary_sum, (b_unhooked_sum, expected_boundary_sum)
        assert b_thk_sum == b_emu_sum, (b_thk_sum, b_emu_sum)
        assert raw_sum == b_emu_sum, (raw_sum, b_emu_sum)

        g_emu_times, g_emu_sum, _ = bench_in_guest_loop(use_thunks=False)
        g_thk_times, g_thk_sum, g_thk_stats = bench_in_guest_loop(use_thunks=True)
        assert g_thk_sum == g_emu_sum, (g_thk_sum, g_emu_sum)

        b_emu_med = statistics.median(b_emu_times)
        b_unhooked_med = statistics.median(b_unhooked_times)
        b_thk_med = statistics.median(b_thk_times)
        raw_med = statistics.median(raw_times)
        g_emu_med = statistics.median(g_emu_times)
        g_thk_med = statistics.median(g_thk_times)

        return {
            "calls": calls,
            "repeats": repeats,
            "darlingLibobjc": thunks.DARLING_LIBOBJC_PATH,
            "boundaryDispatch": {
                "emulatedMedianSec": round(b_emu_med, 6),
                "emulatedRunsSec": [round(x, 6) for x in b_emu_times],
                "emulatedNsPerCall": round(b_emu_med * 1e9 / calls, 2),
                "thunkedMedianSec": round(b_thk_med, 6),
                "thunkedRunsSec": [round(x, 6) for x in b_thk_times],
                "thunkedNsPerCall": round(b_thk_med * 1e9 / calls, 2),
                "speedup": round(b_emu_med / b_thk_med, 2),
                "checksum": b_thk_sum,
            },
            "inGuestLoop": {
                "emulatedMedianSec": round(g_emu_med, 6),
                "emulatedRunsSec": [round(x, 6) for x in g_emu_times],
                "emulatedNsPerCall": round(g_emu_med * 1e9 / calls, 2),
                "thunkedMedianSec": round(g_thk_med, 6),
                "thunkedRunsSec": [round(x, 6) for x in g_thk_times],
                "thunkedNsPerCall": round(g_thk_med * 1e9 / calls, 2),
                "speedup": round(g_emu_med / g_thk_med, 2),
                "checksum": g_thk_sum,
                "thunkStats": g_thk_stats,
            },
            "cMicroKernelBreakdown": {
                "unhookedUnicornEmuStartNsPerCall": round(b_unhooked_med * 1e9 / calls, 2),
                "preUnicornThunkWithRegIoNsPerCall": round(b_thk_med * 1e9 / calls, 2),
                "rawDarlingX8664MsgSendNsPerCall": round(raw_med * 1e9 / calls, 2),
                "rawVsUnhookedUnicornSpeedup": round(b_unhooked_med / raw_med, 2),
            },
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=100_000, help="Number of Objective-C calls per run (default: 100000)")
    parser.add_argument("--repeats", type=int, default=3, help="Number of timing repeats (default: 3)")
    parser.add_argument("--json", action="store_true", help="Emit JSON output only")
    args = parser.parse_args()

    report = run_benchmarks(calls=args.calls, repeats=args.repeats)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    b = report["boundaryDispatch"]
    g = report["inGuestLoop"]
    m = report["cMicroKernelBreakdown"]
    print(f"=== Objective-C Native Thunks Benchmark ({report['calls']:,} calls, median of {report['repeats']} runs) ===")
    print(f"Darling x86-64 libobjc: {report['darlingLibobjc']}")
    print()
    print("1. Pre-Unicorn Boundary Dispatch (per-call guest entry in macrun guest config):")
    print(f"   Emulated ARM64 objc_msgSend : {b['emulatedMedianSec']:.4f} s  ({b['emulatedNsPerCall']:,.1f} ns/call)")
    print(f"   Thunked x86-64 objc_msgSend : {b['thunkedMedianSec']:.4f} s  ({b['thunkedNsPerCall']:,.1f} ns/call) -> {b['speedup']:.2f}x faster")
    print(f"   Checksum verified           : {b['checksum']:#x}")
    print()
    print("2. In-Guest Compiled Mach-O Mixed Loop (msgSend + CGRect HFA + msgSendSuper + retain/release):")
    print(f"   Emulated ARM64 loop         : {g['emulatedMedianSec']:.4f} s  ({g['emulatedNsPerCall']:,.1f} ns/call)")
    print(f"   Thunked x86-64 loop         : {g['thunkedMedianSec']:.4f} s  ({g['thunkedNsPerCall']:,.1f} ns/call) -> {g['speedup']:.2f}x faster")
    print(f"   Checksum verified           : {g['checksum']:#x}")
    print()
    print("3. Pure C Micro-Kernel Breakdown (no Python hooks):")
    print(f"   Unhooked Unicorn uc_emu_start : {m['unhookedUnicornEmuStartNsPerCall']:,.1f} ns/call")
    print(f"   Pre-Unicorn thunk + reg I/O   : {m['preUnicornThunkWithRegIoNsPerCall']:,.1f} ns/call")
    print(f"   Raw Darling x86-64 msgSend    : {m['rawDarlingX8664MsgSendNsPerCall']:,.2f} ns/call -> {m['rawVsUnhookedUnicornSpeedup']:.2f}x vs unhooked Unicorn")
    return 0


if __name__ == "__main__":
    sys.exit(main())
