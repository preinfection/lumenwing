#!/usr/bin/env python3
"""Focused benchmark harness for in-emulation MachVM / Unicorn memory-mapping churn.

Isolates the post-fast-memory hot path identified in /root/macrun-prof/spy-r81.raw:
  - MachVM.bsd_munmap (arm64_mach.py)
  - cache_mem_regions -> Uc.mem_regions -> UcTupledStruct.value (arm64_mach.py / unicorn.py)
  - MachVM.tagged_views / available / writable_pointer / unmap_owned / deallocate / protect

Usage (inside WSL):
  LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast LUMENWING_FAST_MEMORY=1 \
      python3 wsl/bench_vm_churn.py [--repeats 3] [--json]
"""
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
sys.path.insert(0, '/root/macrun-tools/arm64-deps')
sys.path.insert(0, str(HERE))

from unicorn import Uc, UC_ARCH_ARM64, UC_HOOK_INTR, UC_MODE_ARM, UC_PROT_ALL
from unicorn.arm64_const import (
    UC_ARM64_REG_LR,
    UC_ARM64_REG_NZCV,
    UC_ARM64_REG_PC,
    UC_ARM64_REG_SP,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X16,
    UC_CPU_ARM64_MAX,
)

import arm64_fast_memory
import arm64_mach
from arm64_memory import Budget
from arm64_runner import Runner

CACHE_PATH = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')

GUEST_C_SOURCE = r"""
typedef unsigned long u64;
typedef unsigned int u32;

static inline long sys_mmap_anon(u64 len, u32 prot) {
    register u64 x0 __asm__("x0") = 0;
    register u64 x1 __asm__("x1") = len;
    register u64 x2 __asm__("x2") = prot;
    register u64 x3 __asm__("x3") = 0x1002; /* MAP_PRIVATE | MAP_ANON */
    register u64 x4 __asm__("x4") = 0xffffffffULL;
    register u64 x5 __asm__("x5") = 0;
    register u64 x16 __asm__("x16") = 197;
    u64 carry;
    __asm__ volatile(
        "svc #0x80\n\t"
        "cset %0, cs"
        : "=r"(carry), "+r"(x0)
        : "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5), "r"(x16)
        : "cc", "memory"
    );
    return carry ? -1L : (long)x0;
}

static inline int sys_mprotect(u64 addr, u64 len, u32 prot) {
    register u64 x0 __asm__("x0") = addr;
    register u64 x1 __asm__("x1") = len;
    register u64 x2 __asm__("x2") = prot;
    register u64 x16 __asm__("x16") = 74;
    u64 carry;
    __asm__ volatile(
        "svc #0x80\n\t"
        "cset %0, cs"
        : "=r"(carry), "+r"(x0)
        : "r"(x1), "r"(x2), "r"(x16)
        : "cc", "memory"
    );
    return carry ? -1 : 0;
}

static inline int sys_munmap(u64 addr, u64 len) {
    register u64 x0 __asm__("x0") = addr;
    register u64 x1 __asm__("x1") = len;
    register u64 x16 __asm__("x16") = 73;
    u64 carry;
    __asm__ volatile(
        "svc #0x80\n\t"
        "cset %0, cs"
        : "=r"(carry), "+r"(x0)
        : "r"(x1), "r"(x16)
        : "cc", "memory"
    );
    return carry ? -1 : 0;
}

static inline int sys_getrlimit_nofile(u64 buf) {
    register u64 x0 __asm__("x0") = 8; /* RLIMIT_NOFILE */
    register u64 x1 __asm__("x1") = buf;
    register u64 x16 __asm__("x16") = 194;
    u64 carry;
    __asm__ volatile(
        "svc #0x80\n\t"
        "cset %0, cs"
        : "=r"(carry), "+r"(x0)
        : "r"(x1), "r"(x16)
        : "cc", "memory"
    );
    return carry ? -1 : 0;
}

static inline int trap_vm_allocate(u32 task, u64 *addr_Slot, u64 size, u32 flags) {
    register u64 x0 __asm__("x0") = task;
    register u64 x1 __asm__("x1") = (u64)addr_Slot;
    register u64 x2 __asm__("x2") = size;
    register u64 x3 __asm__("x3") = flags;
    register long x16 __asm__("x16") = -10;
    __asm__ volatile(
        "svc #0x80"
        : "+r"(x0)
        : "r"(x1), "r"(x2), "r"(x3), "r"(x16)
        : "cc", "memory"
    );
    return (int)x0;
}

static inline int trap_vm_protect(u32 task, u64 addr, u64 size, u32 set_max, u32 prot) {
    register u64 x0 __asm__("x0") = task;
    register u64 x1 __asm__("x1") = addr;
    register u64 x2 __asm__("x2") = size;
    register u64 x3 __asm__("x3") = set_max;
    register u64 x4 __asm__("x4") = prot;
    register long x16 __asm__("x16") = -14;
    __asm__ volatile(
        "svc #0x80"
        : "+r"(x0)
        : "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x16)
        : "cc", "memory"
    );
    return (int)x0;
}

static inline int trap_vm_deallocate(u32 task, u64 addr, u64 size) {
    register u64 x0 __asm__("x0") = task;
    register u64 x1 __asm__("x1") = addr;
    register u64 x2 __asm__("x2") = size;
    register long x16 __asm__("x16") = -12;
    __asm__ volatile(
        "svc #0x80"
        : "+r"(x0)
        : "r"(x1), "r"(x2), "r"(x16)
        : "cc", "memory"
    );
    return (int)x0;
}

/* Config passed at fixed page 0x6f00000000 in isolated mode, or globals in native mode:
 *   slot[0] = background kernel allocations to create
 *   slot[1] = churn iterations to execute
 *   slot[2] = scratch output slot for mach_vm_allocate
 */
int bench_entry(u64 *cfg) {
    const u64 page = 16384ULL;
    const u32 task = 0x1003U;
    u64 bg_allocs = cfg[0];
    u64 iters = cfg[1];
    u64 first_bg = 0;

    for (u64 i = 0; i < bg_allocs; i++) {
        long mapped = sys_mmap_anon(page, 3);
        if (mapped <= 0) return 90;
        if (i == 0) first_bg = (u64)mapped;
    }

    if (first_bg) {
        /* Trigger two real TBI tags (0x01 and 0x02), as objc4 / malloc tagged pointers do. */
        *(volatile u64 *)first_bg = 0xdecafbadULL;
        volatile u64 t1 = *(volatile u64 *)((1ULL << 56) | first_bg);
        volatile u64 t2 = *(volatile u64 *)((2ULL << 56) | first_bg);
        if (t1 != 0xdecafbadULL || t2 != 0xdecafbadULL) return 91;
    }

    for (u64 i = 0; i < iters; i++) {
        /* 1. BSD mmap + guest touches + partial mprotect + writable_pointer check + munmap */
        long addr = sys_mmap_anon(2 * page, 3);
        if (addr <= 0) return 92;
        *(volatile u64 *)addr = i;
        *(volatile u64 *)((u64)addr + page) = i ^ 0x55aaULL;
        if (sys_mprotect((u64)addr + page, page, 1) != 0) return 93;
        if (sys_getrlimit_nofile((u64)addr) != 0) return 94;
        if (sys_munmap((u64)addr, 2 * page) != 0) return 95;

        /* 2. Mach VM allocate + protect + deallocate */
        cfg[2] = 0;
        if (trap_vm_allocate(task, &cfg[2], page, 1) != 0 || !cfg[2]) return 96;
        *(volatile u64 *)cfg[2] = i + 1;
        if (trap_vm_protect(task, cfg[2], page, 0, 1) != 0) return 97;
        if (trap_vm_deallocate(task, cfg[2], page) != 0) return 98;
    }
    return 42;
}
"""


def compile_isolated_blob(work_dir: Path):
    """Compile bench_entry into flat position-independent ARM64 machine code."""
    c_file = work_dir / 'bench_isolated.c'
    o_file = work_dir / 'bench_isolated.o'
    bin_file = work_dir / 'bench_isolated.bin'
    c_file.write_text(GUEST_C_SOURCE)
    subprocess.run(
        [
            'clang-15',
            '-target',
            'arm64-linux-gnu',
            '-O2',
            '-ffreestanding',
            '-fno-stack-protector',
            '-fno-pic',
            '-c',
            str(c_file),
            '-o',
            str(o_file),
        ],
        check=True,
    )
    subprocess.run(['llvm-objcopy-15', '-O', 'binary', '-j', '.text', str(o_file), str(bin_file)], check=True)
    # Locate bench_entry offset inside .text
    nm = subprocess.run(['llvm-nm-15', '-n', str(o_file)], check=True, capture_output=True, text=True).stdout
    entry_off = 0
    for line in nm.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2] == 'bench_entry':
            entry_off = int(parts[0], 16)
            break
    return bin_file.read_bytes(), entry_off


def compile_macho_guest(work_dir: Path, bg_allocs: int, iters: int) -> Path:
    """Compile a thin ARM64 Mach-O executable for end-to-end run_image(native_runtime=True)."""
    c_file = work_dir / 'bench_macho.c'
    exe_file = work_dir / 'bench_macho'
    wrapper = f"""
int main(void) {{
    u64 cfg[4] = {{ {bg_allocs}ULL, {iters}ULL, 0ULL, 0ULL }};
    return bench_entry(cfg);
}}
"""
    c_file.write_text(GUEST_C_SOURCE + wrapper)
    subprocess.run(
        [
            'clang-15',
            '-target',
            'arm64-apple-macos11',
            '-nostdlib',
            '-fuse-ld=lld',
            '-O2',
            '-fno-stack-protector',
            '-Wl,-e,_main',
            str(c_file),
            '-o',
            str(exe_file),
        ],
        check=True,
    )
    return exe_file


def run_isolated_scale(code_bytes: bytes, entry_off: int, total_bg_regions: int, iters: int):
    """Run isolated in-emulation VM churn at a target background region count."""
    page = 16384
    code_base = 0x100000000
    stack_base = 0x7000000000
    stack_size = 256 * 1024
    cfg_base = 0x6f00000000
    sentinel = 0x7fff00000000

    machine = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    machine.ctl_set_cpu_model(UC_CPU_ARM64_MAX)

    # Count full C-level region-list rebuilds on the underlying fresh_mem_regions generator.
    raw_fresh = machine.mem_regions
    fresh_calls = [0]

    def counted_fresh():
        fresh_calls[0] += 1
        return raw_fresh()

    machine.mem_regions = counted_fresh
    arm64_mach.cache_mem_regions(machine)
    arm64_fast_memory.install(machine)

    code_span = ((len(code_bytes) + page - 1) // page) * page
    machine.mem_map(code_base, code_span, 5)
    machine.mem_write(code_base, code_bytes)
    machine.mem_map(stack_base, stack_size, 3)
    machine.mem_map(cfg_base, page, 3)
    machine.mem_map(sentinel, 4096, 5)

    # Half of background mappings are non-kernel image/cache segments (spaced by 2 pages so Unicorn cannot merge);
    # the other half are MachVM kernel allocations created inside guest bench_entry().
    static_regions = total_bg_regions // 2
    bg_allocs = total_bg_regions - static_regions
    static_host = arm64_mach.HostRegion(max(page, static_regions * page), True)
    for i in range(static_regions):
        addr = 0x200000000 + i * 2 * page
        machine.mem_map_ptr(addr, page, 1 if (i & 1) else 5, static_host.address + i * page)

    reserved_ranges = [(0x180000000 + i * 0x100000, 0x180000000 + i * 0x100000 + 0x40000) for i in range(64)]
    budget = Budget(2 * 1024 * 1024 * 1024)
    kernel = arm64_mach.MachVM(machine, budget, reserved=lambda: list(reserved_ranges))
    kernel.main_stack = (stack_base, stack_base + stack_size)

    machine.mem_write(cfg_base, struct.pack('<4Q', bg_allocs, iters, 0, 0))
    machine.reg_write(UC_ARM64_REG_SP, stack_base + stack_size - 16)
    machine.reg_write(UC_ARM64_REG_LR, sentinel)
    machine.reg_write(UC_ARM64_REG_X0, cfg_base)

    runner = Runner(machine, bridge=None)
    runner.use_count = False
    state = {'instructions': 0, 'syscalls': 0}

    def on_intr(uc, number, user):
        if number != 2:
            raise RuntimeError(f'Unexpected CPU exception {number}')
        address = uc.reg_read(UC_ARM64_REG_PC) - 4
        sysno = uc.reg_read(UC_ARM64_REG_X16)
        state['syscalls'] += 1
        if sysno & (1 << 63):
            signed_no = sysno - (1 << 64)
            runner.defer(lambda: kernel.trap(signed_no, address))
        else:
            runner.defer(lambda: kernel.bsd_trap(sysno, address))

    machine.hook_add(UC_HOOK_INTR, on_intr)

    # Warm up up to the churn loop? No: measure full guest execution, and record setup vs churn?
    # Even cleaner: run bench_entry with 0 iters once or measure total with bg_allocs already separated:
    # Let's pre-run bg_allocs setup first so the timed section isolates pure steady-state churn!
    machine.mem_write(cfg_base, struct.pack('<4Q', bg_allocs, 0, 0, 0))
    runner.run(code_base + entry_off, sentinel, state, 10**12, 60_000_000)
    assert (machine.reg_read(UC_ARM64_REG_X0) & 0xff) == 42, f"Warmup failed: x0={machine.reg_read(UC_ARM64_REG_X0)}"

    # Reset for the steady-state churn pass with all R regions + 2 TBI tags already live!
    fresh_before = fresh_calls[0]
    syscalls_before = state['syscalls']
    live_regions = len(list(machine.mem_regions()))

    machine.mem_write(cfg_base, struct.pack('<4Q', 0, iters, 0, 0))
    machine.reg_write(UC_ARM64_REG_SP, stack_base + stack_size - 16)
    machine.reg_write(UC_ARM64_REG_LR, sentinel)
    machine.reg_write(UC_ARM64_REG_X0, cfg_base)

    t0 = time.perf_counter()
    runner.run(code_base + entry_off, sentinel, state, 10**12, 120_000_000)
    elapsed = time.perf_counter() - t0

    exit_code = machine.reg_read(UC_ARM64_REG_X0) & 0xff
    if exit_code != 42:
        raise RuntimeError(f'Guest benchmark failed with exit code {exit_code}')

    # Strict invariant check: cached region list must match Unicorn's ground-truth fresh_mem_regions().
    cached_now = list(machine.mem_regions())
    truth_now = sorted(raw_fresh())
    if cached_now != truth_now:
        raise AssertionError(f'Region cache mismatch: len(cached)={len(cached_now)} vs len(truth)={len(truth_now)}')

    churn_syscalls = state['syscalls'] - syscalls_before
    rebuilds = fresh_calls[0] - fresh_before
    return {
        'targetRegions': total_bg_regions,
        'liveRegions': live_regions,
        'liveAllocations': len(kernel.allocations),
        'tbiTags': len(kernel.tags),
        'iterations': iters,
        'syscalls': churn_syscalls,
        'wallSeconds': elapsed,
        'usPerIteration': (elapsed * 1e6) / iters,
        'usPerSyscall': (elapsed * 1e6) / churn_syscalls,
        'hostMicroseconds': state['hostMicroseconds'],
        'emulatedMicroseconds': state['emulatedMicroseconds'],
        'freshRegionRebuilds': rebuilds,
    }


def run_end_to_end_experiment(exe_path: Path, iters: int):
    """Run full arm64-experiment.py run_image(native_runtime=True) with shared cache."""
    spec = importlib.util.spec_from_file_location('arm64_experiment', HERE / 'arm64-experiment.py')
    experiment = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(experiment)

    old_prof = os.environ.get('LUMENWING_VM_PROFILE')
    os.environ['LUMENWING_VM_PROFILE'] = '1'
    try:
        t0 = time.perf_counter()
        result = experiment.run_image(
            exe_path,
            library_root=exe_path.parent,
            host_bridge=True,
            shared_cache=str(CACHE_PATH),
            unsigned_pac=True,
            native_runtime=True,
            instructions=10**12,
            timeout_us=120_000_000,
            memory_mb=512,
        )
        elapsed = time.perf_counter() - t0
    finally:
        if old_prof is None:
            os.environ.pop('LUMENWING_VM_PROFILE', None)
        else:
            os.environ['LUMENWING_VM_PROFILE'] = old_prof

    if result.get('exitCode') != 42:
        raise RuntimeError(f"End-to-end run_image failed: {result.get('status')} {result.get('error')}")

    return {
        'wallSeconds': elapsed,
        'hostMicroseconds': result.get('hostMicroseconds'),
        'emulatedMicroseconds': result.get('emulatedMicroseconds'),
        'systemCalls': result.get('systemCalls'),
        'mappedCacheBytes': result.get('mappedCacheBytes'),
        'vmChurnProfile': result.get('vmChurnProfile'),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeats', type=int, default=3, help='repetitions per benchmark point (median reported)')
    parser.add_argument('--iters', type=int, default=300, help='VM churn iterations per run (7 syscalls/iter)')
    parser.add_argument('--scales', type=int, nargs='+', default=[500, 1500, 3000], help='background region counts')
    parser.add_argument('--skip-e2e', action='store_true', help='skip shared-cache run_image benchmark')
    parser.add_argument('--json', action='store_true', help='emit machine-readable JSON summary')
    args = parser.parse_args()

    report = {
        'fastMemory': arm64_fast_memory.enabled(),
        'libunicornPath': os.environ.get('LIBUNICORN_PATH', '(default)'),
        'repeats': args.repeats,
        'iterationsPerRun': args.iters,
        'isolated': [],
        'endToEnd': None,
    }

    with tempfile.TemporaryDirectory() as tmp:
        work_dir = Path(tmp)
        code_bytes, entry_off = compile_isolated_blob(work_dir)

        for scale in args.scales:
            samples = [run_isolated_scale(code_bytes, entry_off, scale, args.iters) for _ in range(args.repeats)]
            walls = [s['wallSeconds'] for s in samples]
            med_idx = sorted(range(len(walls)), key=lambda i: walls[i])[len(walls) // 2]
            best = dict(samples[med_idx])
            best['allWallSeconds'] = [round(w, 4) for w in walls]
            best['medianWallSeconds'] = round(statistics.median(walls), 4)
            report['isolated'].append(best)

        if not args.skip_e2e and CACHE_PATH.exists():
            exe = compile_macho_guest(work_dir, bg_allocs=1500, iters=args.iters)
            e2e_samples = [run_end_to_end_experiment(exe, args.iters) for _ in range(args.repeats)]
            walls = [s['wallSeconds'] for s in e2e_samples]
            med_idx = sorted(range(len(walls)), key=lambda i: walls[i])[len(walls) // 2]
            e2e = dict(e2e_samples[med_idx])
            e2e['allWallSeconds'] = [round(w, 4) for w in walls]
            e2e['medianWallSeconds'] = round(statistics.median(walls), 4)
            report['endToEnd'] = e2e

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"=== VM Churn Benchmark (fast_memory={report['fastMemory']}, LIBUNICORN_PATH={report['libunicornPath']}) ===")
        for item in report['isolated']:
            print(
                f"  [Isolated R={item['liveRegions']:4d}, A={item['liveAllocations']:4d}, tags={item['tbiTags']}] "
                f"median={item['medianWallSeconds']:.4f}s ({item['usPerIteration']:.1f} us/iter, "
                f"{item['usPerSyscall']:.1f} us/syscall) | fresh_rebuilds={item['freshRegionRebuilds']} "
                f"| runs={item['allWallSeconds']}"
            )
        if report['endToEnd']:
            e = report['endToEnd']
            print(
                f"  [End-to-End run_image native_runtime=True (1500 bg allocs, {args.iters} iters)] "
                f"median={e['medianWallSeconds']:.4f}s | hostUs={e['hostMicroseconds']} "
                f"| emuUs={e['emulatedMicroseconds']} | syscalls={e['systemCalls']} | runs={e['allWallSeconds']}"
            )
            if e.get('vmChurnProfile'):
                print(f"    vmChurnProfile={e['vmChurnProfile']}")


if __name__ == '__main__':
    main()
