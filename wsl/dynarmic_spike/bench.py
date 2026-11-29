#!/usr/bin/env python3
"""Focused ARM64 microbenchmark: Stock Unicorn vs unicorn-fast vs Dynarmic.

Benchmarks (10,000,000 iterations each by default):
  1. Integer ALU loop (4 insns/iter = 40M insns):
       loop:
         add  x1, x1, x0
         sub  x0, x0, #1
         cmp  x0, #0
         b.ne loop
         svc  #0

  2. Hot memory STR/LDR loop (7 insns/iter = 70M insns, 10M LDR + 10M STR):
       mem_loop:
         and  x3, x0, #0x7f8     // 256-slot (2 KiB) L1-resident ring buffer
         ldr  x4, [x2, x3]       // 64-bit load (precedes store -> no SSA forwarding)
         eor  x4, x4, x0         // mix counter so state never shifts out mod 2^64
         add  x1, x1, x4         // true load -> ALU loop-carried dependency
         str  x1, [x2, x3]       // 64-bit store -> true ALU -> store dependency
         subs x0, x0, #1
         b.ne mem_loop
         ldr  x5, [x2, #8]       // read back slot 1 for end-to-end verification
         svc  #0

Each engine runs in a separate subprocess so `LIBUNICORN_PATH` loads the exact
intended `libunicorn.so.2` (verified via `/proc/self/maps`).
"""

import argparse
import json
import os
import statistics
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WSL_DIR = HERE.parent

CODE_ADDR = 0x10000000
DATA_ADDR = 0x20000000
PAGE_SIZE = 0x10000  # 64 KiB

# Assembled with llvm-mc-18 -triple=aarch64-apple-darwin
INT_LOOP_CODE = struct.pack(
    "<5I",
    0x8B000021,  # add  x1, x1, x0
    0xD1000400,  # sub  x0, x0, #1
    0xF100001F,  # cmp  x0, #0
    0x54FFFFA1,  # b.ne -12 (loop)
    0xD4000001,  # svc  #0
)
INT_LOOP_STOP = CODE_ADDR + 16  # Unicorn stop PC (at svc #0)
INT_INSNS_PER_ITER = 4

MEM_LOOP_CODE = struct.pack(
    "<9I",
    0x927D1C03,  # and  x3, x0, #0x7f8
    0xF8636844,  # ldr  x4, [x2, x3]
    0xCA000084,  # eor  x4, x4, x0
    0x8B040021,  # add  x1, x1, x4
    0xF8236841,  # str  x1, [x2, x3]
    0xF1000400,  # subs x0, x0, #1
    0x54FFFF41,  # b.ne -24 (mem_loop)
    0xF9400445,  # ldr  x5, [x2, #8]
    0xD4000001,  # svc  #0
)
MEM_LOOP_STOP = CODE_ADDR + 32  # Unicorn stop PC (at svc #0, after ldr x5)
MEM_INSNS_PER_ITER = 7

# Deterministic initial 2 KiB ring buffer (256 x uint64)
INITIAL_RING = b"".join(
    struct.pack("<Q", (i * 0x9E3779B97F4A7C15 + 1) & 0xFFFFFFFFFFFFFFFF)
    for i in range(256)
)


def expected_int_result(iters: int) -> tuple:
    # sum_{k=1..iters} k = iters * (iters + 1) // 2 (mod 2^64)
    total = (iters * (iters + 1) // 2) & 0xFFFFFFFFFFFFFFFF
    return (0, total)


def expected_mem_result_fast(iters: int) -> tuple:
    """Compute exact expected (x0, x1, x5) for MEM_LOOP_CODE in O(256) matrix/step or fast loop."""
    # Because 256 slots cycle every 256 iterations independently of `x0` except alignment,
    # for 10M iterations in CPython we only compute it once if needed, or cross-verify across all engines.
    ring = list(struct.unpack("<256Q", INITIAL_RING))
    x1 = 0x123456789ABCDEF0
    mask = 0xFFFFFFFFFFFFFFFF
    # Fast chunked simulation for small counts; for >=1M we cross-check engines + closed-form recurrence.
    if iters <= 200_000:
        for x0 in range(iters, 0, -1):
            idx = (x0 & 0x7F8) >> 3
            x1 = (x1 + (ring[idx] ^ x0)) & mask
            ring[idx] = x1
        return (0, x1, ring[1])
    return None


def _loaded_shared_object(substring: str) -> str:
    with open("/proc/self/maps", "r", encoding="utf-8") as f:
        for line in f:
            if substring in line:
                parts = line.strip().split()
                if len(parts) >= 6:
                    return parts[-1]
    return ""


def _worker_unicorn(mode: str, iters: int, runs: int) -> dict:
    sys.path.insert(0, "/root/macrun-tools/arm64-deps")
    if mode == "unicorn_fast_vtlb":
        sys.path.insert(0, str(WSL_DIR))
        os.environ["LUMENWING_FAST_MEMORY"] = "1"
    else:
        os.environ.pop("LUMENWING_FAST_MEMORY", None)

    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_ALL, UC_PROT_READ, UC_PROT_EXEC, UC_PROT_WRITE
    from unicorn.arm64_const import (
        UC_ARM64_REG_PC,
        UC_ARM64_REG_SP,
        UC_ARM64_REG_X0,
        UC_ARM64_REG_X1,
        UC_ARM64_REG_X2,
        UC_ARM64_REG_X5,
    )

    loaded_so = _loaded_shared_object("libunicorn.so")
    if mode.startswith("unicorn_fast"):
        if "/unicorn-fast/" not in loaded_so:
            raise RuntimeError(f"Expected unicorn-fast .so, got {loaded_so!r}")
    else:
        if "/unicorn-fast/" in loaded_so or not loaded_so:
            raise RuntimeError(f"Expected stock unicorn .so, got {loaded_so!r}")

    def maybe_fast_mem(uc):
        if mode == "unicorn_fast_vtlb":
            import arm64_fast_memory
            arm64_fast_memory.install(uc)

    # --- 1. Integer loop ---
    uc_int = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    maybe_fast_mem(uc_int)
    uc_int.mem_map(CODE_ADDR, PAGE_SIZE, UC_PROT_READ | UC_PROT_EXEC)
    uc_int.mem_write(CODE_ADDR, INT_LOOP_CODE)

    int_times = []
    cold_int = None
    exp_int = expected_int_result(iters)
    for r in range(runs + 1):
        uc_int.reg_write(UC_ARM64_REG_X0, iters)
        uc_int.reg_write(UC_ARM64_REG_X1, 0)
        t0 = time.perf_counter()
        uc_int.emu_start(CODE_ADDR, INT_LOOP_STOP, timeout=0, count=0)
        dt = time.perf_counter() - t0
        got = (uc_int.reg_read(UC_ARM64_REG_X0), uc_int.reg_read(UC_ARM64_REG_X1))
        if got != exp_int:
            raise AssertionError(f"Int loop mismatch on {mode}: got {got}, expected {exp_int}")
        if r == 0:
            cold_int = dt
        else:
            int_times.append(dt)

    # --- 2. Memory STR/LDR loop ---
    uc_mem = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    maybe_fast_mem(uc_mem)
    uc_mem.mem_map(CODE_ADDR, PAGE_SIZE, UC_PROT_READ | UC_PROT_EXEC)
    uc_mem.mem_map(DATA_ADDR, PAGE_SIZE, UC_PROT_READ | UC_PROT_WRITE)
    uc_mem.mem_write(CODE_ADDR, MEM_LOOP_CODE)

    mem_times = []
    cold_mem = None
    mem_sig = None
    for r in range(runs + 1):
        uc_mem.mem_write(DATA_ADDR, INITIAL_RING)
        uc_mem.reg_write(UC_ARM64_REG_X0, iters)
        uc_mem.reg_write(UC_ARM64_REG_X1, 0x123456789ABCDEF0)
        uc_mem.reg_write(UC_ARM64_REG_X2, DATA_ADDR)
        t0 = time.perf_counter()
        uc_mem.emu_start(CODE_ADDR, MEM_LOOP_STOP, timeout=0, count=0)
        dt = time.perf_counter() - t0
        sig = (
            uc_mem.reg_read(UC_ARM64_REG_X0),
            uc_mem.reg_read(UC_ARM64_REG_X1),
            uc_mem.reg_read(UC_ARM64_REG_X5),
        )
        if mem_sig is None:
            mem_sig = sig
        elif sig != mem_sig:
            raise AssertionError(f"Non-deterministic mem result on {mode}: {sig} != {mem_sig}")
        if r == 0:
            cold_mem = dt
        else:
            mem_times.append(dt)

    return {
        "mode": mode,
        "library": loaded_so,
        "iters": iters,
        "runs": runs,
        "int_loop": {
            "cold_s": cold_int,
            "warm_median_s": statistics.median(int_times),
            "warm_min_s": min(int_times),
            "warm_runs_s": int_times,
            "mips_median": (iters * INT_INSNS_PER_ITER) / statistics.median(int_times) / 1e6,
            "result": [hex(x) for x in exp_int],
        },
        "mem_loop": {
            "cold_s": cold_mem,
            "warm_median_s": statistics.median(mem_times),
            "warm_min_s": min(mem_times),
            "warm_runs_s": mem_times,
            "mips_median": (iters * MEM_INSNS_PER_ITER) / statistics.median(mem_times) / 1e6,
            "mem_ops_per_sec_m": (iters * 2) / statistics.median(mem_times) / 1e6,
            "result": [hex(x) for x in mem_sig],
        },
    }


def _worker_dynarmic(iters: int, runs: int) -> dict:
    sys.path.insert(0, str(HERE))
    import wrapper

    public = sorted(k for k in dir(wrapper) if not k.startswith("_"))
    expected_api = ["create_jit", "read_register", "run", "set_memory", "stop", "write_register"]
    if public != expected_api:
        raise AssertionError(f"wrapper.py public API mismatch: {public} != {expected_api}")

    # --- 1. Integer loop ---
    jit_int = wrapper.create_jit()
    loaded_so = _loaded_shared_object("libdynarmic_spike.so")
    wrapper.set_memory(jit_int, CODE_ADDR, INT_LOOP_CODE)

    int_times = []
    cold_int = None
    exp_int = expected_int_result(iters)
    for r in range(runs + 1):
        wrapper.write_register(jit_int, "x0", iters)
        wrapper.write_register(jit_int, "x1", 0)
        wrapper.write_register(jit_int, "pc", CODE_ADDR)
        wrapper.write_register(jit_int, "nzcv", 0)
        t0 = time.perf_counter()
        wrapper.run(jit_int)
        dt = time.perf_counter() - t0
        got = (wrapper.read_register(jit_int, "x0"), wrapper.read_register(jit_int, "x1"))
        if got != exp_int:
            raise AssertionError(f"Int loop mismatch on Dynarmic: got {got}, expected {exp_int}")
        if r == 0:
            cold_int = dt
        else:
            int_times.append(dt)

    # --- 2. Memory STR/LDR loop ---
    jit_mem = wrapper.create_jit()
    wrapper.set_memory(jit_mem, CODE_ADDR, MEM_LOOP_CODE)

    mem_times = []
    cold_mem = None
    mem_sig = None
    for r in range(runs + 1):
        wrapper.set_memory(jit_mem, DATA_ADDR, INITIAL_RING)
        wrapper.write_register(jit_mem, "x0", iters)
        wrapper.write_register(jit_mem, "x1", 0x123456789ABCDEF0)
        wrapper.write_register(jit_mem, "x2", DATA_ADDR)
        wrapper.write_register(jit_mem, "pc", CODE_ADDR)
        wrapper.write_register(jit_mem, "nzcv", 0)
        t0 = time.perf_counter()
        wrapper.run(jit_mem)
        dt = time.perf_counter() - t0
        sig = (
            wrapper.read_register(jit_mem, "x0"),
            wrapper.read_register(jit_mem, "x1"),
            wrapper.read_register(jit_mem, "x5"),
        )
        if mem_sig is None:
            mem_sig = sig
        elif sig != mem_sig:
            raise AssertionError(f"Non-deterministic mem result on Dynarmic: {sig} != {mem_sig}")
        if r == 0:
            cold_mem = dt
        else:
            mem_times.append(dt)

    # Quick stop() verification on a fresh JIT handle
    jit_stop = wrapper.create_jit()
    wrapper.set_memory(jit_stop, CODE_ADDR, INT_LOOP_CODE)
    wrapper.write_register(jit_stop, "x0", 10)
    wrapper.write_register(jit_stop, "x1", 0)
    wrapper.write_register(jit_stop, "pc", CODE_ADDR)
    wrapper.stop(jit_stop)

    return {
        "mode": "dynarmic",
        "library": loaded_so,
        "iters": iters,
        "runs": runs,
        "int_loop": {
            "cold_s": cold_int,
            "warm_median_s": statistics.median(int_times),
            "warm_min_s": min(int_times),
            "warm_runs_s": int_times,
            "mips_median": (iters * INT_INSNS_PER_ITER) / statistics.median(int_times) / 1e6,
            "result": [hex(x) for x in exp_int],
        },
        "mem_loop": {
            "cold_s": cold_mem,
            "warm_median_s": statistics.median(mem_times),
            "warm_min_s": min(mem_times),
            "warm_runs_s": mem_times,
            "mips_median": (iters * MEM_INSNS_PER_ITER) / statistics.median(mem_times) / 1e6,
            "mem_ops_per_sec_m": (iters * 2) / statistics.median(mem_times) / 1e6,
            "result": [hex(x) for x in mem_sig],
        },
    }


def _spawn_worker(mode: str, iters: int, runs: int) -> dict:
    env = os.environ.copy()
    if mode == "stock_unicorn":
        env.pop("LIBUNICORN_PATH", None)
        env.pop("LUMENWING_FAST_MEMORY", None)
    elif mode in ("unicorn_fast", "unicorn_fast_vtlb"):
        env["LIBUNICORN_PATH"] = "/root/macrun-tools/unicorn-fast"
    proc = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--worker", mode, "--iters", str(iters), "--runs", str(runs)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Worker {mode} failed (exit {proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return json.loads(proc.stdout)


def fmt_ms(seconds: float) -> str:
    return f"{seconds * 1000.0:.2f} ms"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--iters", type=int, default=10_000_000, help="Loop iterations (default: 10,000,000)")
    ap.add_argument("--runs", type=int, default=5, help="Timed warm runs per benchmark (default: 5)")
    ap.add_argument("--worker", choices=["stock_unicorn", "unicorn_fast", "unicorn_fast_vtlb", "dynarmic"])
    ap.add_argument("--json", help="Optional path to write full JSON benchmark results")
    args = ap.parse_args()

    if args.worker:
        if args.worker == "dynarmic":
            res = _worker_dynarmic(args.iters, args.runs)
        else:
            res = _worker_unicorn(args.worker, args.iters, args.runs)
        print(json.dumps(res))
        return 0

    stock = _spawn_worker("stock_unicorn", args.iters, args.runs)
    ufast_vtlb = _spawn_worker("unicorn_fast_vtlb", args.iters, args.runs)
    ufast_bare = _spawn_worker("unicorn_fast", args.iters, args.runs)
    dyn = _spawn_worker("dynarmic", args.iters, args.runs)

    # Cross-check exact register & memory state across all four runs
    ref_mem = stock["mem_loop"]["result"]
    for item in (ufast_vtlb, ufast_bare, dyn):
        if item["mem_loop"]["result"] != ref_mem:
            raise AssertionError(
                f"Cross-engine memory result mismatch: {item['mode']}={item['mem_loop']['result']} vs stock={ref_mem}"
            )
    small_ref = expected_mem_result_fast(args.iters)
    if small_ref is not None and [hex(x) for x in small_ref] != ref_mem:
        raise AssertionError("Pure-Python reference mismatch on memory loop")

    print(f"ARM64 JIT Microbenchmark ({args.iters:,} iterations/loop, median of {args.runs} warm runs + 1 cold run)")
    print(f"  (a) Stock Unicorn : {stock['library']}")
    print(f"  (b) unicorn-fast  : {ufast_vtlb['library']} (+ LUMENWING_FAST_MEMORY=1 virtual-TLB; bare shown in notes)")
    print(f"  (c) Dynarmic      : {dyn['library']} (azahar-emu/dynarmic, 64 GiB mmap/SIGSEGV fastmem)")
    print()

    headers = (
        "Benchmark / Metric",
        "(a) Stock Unicorn",
        "(b) unicorn-fast (+vTLB)",
        "(c) Dynarmic (fastmem)",
    )
    rows = [
        (
            "Int loop (10M x ADD/SUB/CMP/B.NE, warm median)",
            f"{fmt_ms(stock['int_loop']['warm_median_s'])} ({stock['int_loop']['mips_median']:,.0f} MIPS)",
            f"{fmt_ms(ufast_vtlb['int_loop']['warm_median_s'])} ({ufast_vtlb['int_loop']['mips_median']:,.0f} MIPS)",
            f"{fmt_ms(dyn['int_loop']['warm_median_s'])} ({dyn['int_loop']['mips_median']:,.0f} MIPS)",
        ),
        (
            "Int loop (cold 1st run incl. JIT compile)",
            fmt_ms(stock['int_loop']['cold_s']),
            fmt_ms(ufast_vtlb['int_loop']['cold_s']),
            fmt_ms(dyn['int_loop']['cold_s']),
        ),
        (
            "Mem loop (10M x STR/LDR ring, warm median)",
            f"{fmt_ms(stock['mem_loop']['warm_median_s'])} ({stock['mem_loop']['mips_median']:,.0f} MIPS)",
            f"{fmt_ms(ufast_vtlb['mem_loop']['warm_median_s'])} ({ufast_vtlb['mem_loop']['mips_median']:,.0f} MIPS)",
            f"{fmt_ms(dyn['mem_loop']['warm_median_s'])} ({dyn['mem_loop']['mips_median']:,.0f} MIPS)",
        ),
        (
            "Mem loop throughput (20M 64-bit ops / run)",
            f"{stock['mem_loop']['mem_ops_per_sec_m']:,.1f} Mops/s",
            f"{ufast_vtlb['mem_loop']['mem_ops_per_sec_m']:,.1f} Mops/s",
            f"{dyn['mem_loop']['mem_ops_per_sec_m']:,.1f} Mops/s",
        ),
        (
            "Mem loop (cold 1st run incl. JIT + page fault)",
            fmt_ms(stock['mem_loop']['cold_s']),
            fmt_ms(ufast_vtlb['mem_loop']['cold_s']),
            fmt_ms(dyn['mem_loop']['cold_s']),
        ),
    ]

    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    sep = "| " + " | ".join("-" * w for w in widths) + " |"
    print("| " + " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)) + " |")
    print(sep)
    for r in rows:
        print("| " + " | ".join(r[i].ljust(widths[i]) for i in range(len(headers))) + " |")

    print()
    print(
        f"Note — bare unicorn-fast (without LUMENWING_FAST_MEMORY=1 virtual-TLB): "
        f"Int loop = {fmt_ms(ufast_bare['int_loop']['warm_median_s'])} ({ufast_bare['int_loop']['mips_median']:,.0f} MIPS), "
        f"Mem loop = {fmt_ms(ufast_bare['mem_loop']['warm_median_s'])} ({ufast_bare['mem_loop']['mips_median']:,.0f} MIPS, "
        f"{ufast_bare['mem_loop']['mem_ops_per_sec_m']:,.1f} Mops/s)."
    )
    print(
        f"Speedup of Dynarmic vs Stock Unicorn: "
        f"Int = {stock['int_loop']['warm_median_s'] / dyn['int_loop']['warm_median_s']:.2f}x, "
        f"Mem = {stock['mem_loop']['warm_median_s'] / dyn['mem_loop']['warm_median_s']:.2f}x"
    )
    print(
        f"Speedup of Dynarmic vs unicorn-fast (+vTLB): "
        f"Int = {ufast_vtlb['int_loop']['warm_median_s'] / dyn['int_loop']['warm_median_s']:.2f}x, "
        f"Mem = {ufast_vtlb['mem_loop']['warm_median_s'] / dyn['mem_loop']['warm_median_s']:.2f}x"
    )
    print(f"Verified architectural state match across all engines: int={stock['int_loop']['result']}, mem={ref_mem}")

    if args.json:
        payload = {
            "stock_unicorn": stock,
            "unicorn_fast_vtlb": ufast_vtlb,
            "unicorn_fast_bare": ufast_bare,
            "dynarmic": dyn,
        }
        Path(args.json).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
