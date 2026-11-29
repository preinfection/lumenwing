# Dynarmic ARM64 -> x86-64 JIT Spike (`wsl/dynarmic_spike`)

Standalone evaluation spike comparing **Dynarmic** (0BSD C++ ARM64 -> x86-64 JIT with 64 GiB `mmap`/`SIGSEGV` fastmem) against **Stock Unicorn 2.1.4** and **`unicorn-fast`** (`/root/macrun-tools/unicorn-fast` + `LUMENWING_FAST_MEMORY=1`).

See [`../../docs/dynarmic-spike-2026-11.md`](../../docs/dynarmic-spike-2026-11.md) for the full benchmark results, architectural gap analysis, effort estimate, and swap verdict.

## Fork Selection

Checked on 2026-11-17:
- `lioncash/dynarmic` — **archived** (`archived=true`), last commit `a41c3802` (`2024-03-03`).
- `azahar-emu/dynarmic` — **active** (`archived=false`), last commit `a4660158` (`2026-09-26`). **Selected.**

## Build (WSL2 Ubuntu 24.04)

All build artifacts live in `/root/macrun-tools/dynarmic-spike/` (isolated from `/root/macrun-tools/unicorn-fast` and `/root/macrun-tools/unicorn-src`):

```bash
bash wsl/dynarmic_spike/build.sh
```

Produces `/root/macrun-tools/dynarmic-spike/libdynarmic_spike.so` linking `libdynarmic.a` (A64 frontend only, Release `-O3`, PIC) with a minimal C ABI shim backing a 64 GiB (`2^36`) `MAP_NORESERVE` fastmem arena.

## Minimal Python Wrapper (`wrapper.py`)

`wrapper.py` uses `ctypes` and exposes strictly six public functions:

- `create_jit()` — allocate an A64 JIT instance + 64 GiB `PROT_NONE` fastmem arena (cleaned up automatically on GC).
- `set_memory(jit, address, data)` — `mprotect(PROT_READ | PROT_WRITE)` touched 4 KiB pages on demand, copy bytes, and invalidate any previously translated code on those pages.
- `write_register(jit, reg, value)` — write `x0`..`x30` (`fp`, `lr`), `sp`, `pc`, `nzcv`/`pstate`, `tpidr_el0`, `tpidrro_el0`, `fpcr`, or `fpsr`.
- `read_register(jit, reg)` — read 64-bit value of `reg`.
- `run(jit)` — execute native JITted code from `pc` until `svc`, `brk`, or `stop(jit)`.
- `stop(jit)` — atomically set `HaltReason::UserDefined1` to halt execution.

Override the `.so` path via `DYNARMIC_SPIKE_LIB=/path/to/libdynarmic_spike.so` if needed.

## Benchmark (`bench.py`)

Runs two 10,000,000-iteration ARM64 loops in isolated subprocesses (verifying `/proc/self/maps` and exact post-run architectural state across all engines):

1. **Tight integer loop** (`10M` iterations of `ADD / SUB / CMP / B.NE`, 40M guest instructions).
2. **Hot memory loop** (`10M` iterations of `LDR / STR` over a 2 KiB ring buffer with loop-carried `LDR -> EOR -> ADD -> STR` dependency, 70M guest instructions / 20M 64-bit memory ops).

```bash
python3 wsl/dynarmic_spike/bench.py
```
