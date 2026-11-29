# Native Objective-C Runtime Thunking (`perf/objc-thunks-2026-11`)

## Summary

`objc_msgSend` and ARC retain/release entrypoints sit on the critical startup and UI hot path of every Cocoa/AppKit application (Xcode invokes them millions of times during launch). Under Unicorn ARM64 emulation, each un-thunked call pays guest instruction translation/execution, trace-hook dispatch, and method-cache traversal overhead.

This work intercepts Objective-C runtime hot-path symbols at dyld bind/lookup time—without modifying `wsl/arm64_dyld.py`—and routes them to **Darling's native x86-64 `libobjc.A.dylib`** (`/usr/local/libexec/darling/usr/lib/libobjc.A.dylib`) loaded in-process.

- **Measured speedup (100,000-call compiled ARM64 Mach-O mixed Objective-C loop, median of 3 runs)**: **`186.86×`** (`18.1542 s` / `181,542.0 ns/iter` emulated vs `0.0972 s` / `971.6 ns/iter` thunked; **`777.2 ns` per runtime symbol invocation** across `125,003` dispatched calls, with exact checksum match `0x53d96220`).
- **Raw in-process Darling x86-64 `objc_msgSend` cache hit**: **`2.59 ns/call`** (**`971.27×`** faster than unhooked Unicorn `uc_emu_start` at `2,515.97 ns/call`).
- **Correctness**: 19 distinct selectors (covering scalars, `BOOL`/signed narrow ints, `double`/`float`, `NSRange`, `CGPoint`, 32-byte `CGRect` HFAs, 4×`float` HFAs, `>16B` indirect `X8` / `objc_msgSend_stret` structs, 10-argument Darwin tightly packed stack spills, nil receivers, `objc_msgSendSuper`, ARC retain/release/autorelease/`mov x29, x29` RV handoffs, and compiled ARM64 Mach-O subclasses + categories) match emulated ARM64 execution bit-for-bit.

---

## Owned Files

| File | Role |
| --- | --- |
| `wsl/arm64_aapcs64.py` | Reusable Apple Darwin ARM64 (`AAPCS64`) argument/return register & stack pack/unpack utility plus Objective-C `@encode` signature parser (`parse_objc_method_encoding`, `unpack_aapcs64_call`, `pack_aapcs64_call`, `write_aapcs64_return`, `read_aapcs64_return`). |
| `wsl/arm64_objc_thunks.py` | In-process Mach-O loader for Darling's x86-64 `libobjc.A.dylib`, shared host/guest 16-byte-quantum arena, C hot-path thunks, guest Mach-O class/category mirroring, pre-Unicorn `emu_start` interception, and non-invasive `arm64_dyld` hook registration. |
| `wsl/arm64_thunks_init.py` | Import-time auto-registration module that installs the dyld symbol/image hooks without modifying `wsl/arm64_dyld.py`. |
| `wsl/tests/objc-thunks-test.py` | Correctness test suite (7 test cases covering AAPCS64 marshaling, all 8 intercepted runtime symbols, 19 selectors vs emulated ARM64 execution, pre-Unicorn entry interception, and guest Mach-O `@implementation` inheritance/categories). |
| `wsl/tests/objc-thunks-bench.py` | 100,000-call benchmark comparing emulated ARM64 vs native x86-64 thunked `objc_msgSend` across boundary dispatch, in-guest Mach-O loops, and C micro-kernels. |
| `docs/objc-thunks-2026-11.md` | Architecture, ABI translation details, verification, and benchmark report. |

---

## Architecture

### 1. Intercepted Symbols & Non-Invasive Dyld Registration

`wsl/arm64_dyld.py` is left completely unmodified. Importing `wsl/arm64_thunks_init.py` triggers `arm64_objc_thunks.register_dyld_hooks()`, which first checks for a public registration hook on `arm64_dyld` (`register_symbol_hook` / `add_symbol_hook`) and otherwise wraps `symbol_address`, `Loader.__init__`, `Loader.fix_new_images`, and `Loader.lookup` in-memory.

All eight target Objective-C runtime symbols (both Mach-O `_`-prefixed and unprefixed spellings, plus Apple's Mach-O past-participle export spelling `_objc_unsafeClaimAutoreleasedReturnValue` and `_objc_msgSendSuper2`) are redirected to dedicated 16-byte stub slots at `0x7fffe0000000 + slot * 0x10`:

| Slot | Symbol |
| ---: | --- |
| `0` | `objc_msgSend` / `_objc_msgSend` |
| `1` | `objc_msgSendSuper` / `_objc_msgSendSuper` |
| `2` | `objc_msgSend_stret` / `_objc_msgSend_stret` |
| `3` | `objc_retain` / `_objc_retain` |
| `4` | `objc_release` / `_objc_release` |
| `5` | `objc_autorelease` / `_objc_autorelease` |
| `6` | `objc_retainAutoreleaseReturnValue` / `_objc_retainAutoreleaseReturnValue` |
| `7` | `objc_unsafeClaimAutoreleaseReturnValue` / `_objc_unsafeClaimAutoreleasedReturnValue` |
| `8` | `objc_msgSendSuper2` / `_objc_msgSendSuper2` |

### 2. In-Process Darling x86-64 `libobjc.A.dylib` Execution

Rather than inventing a synthetic runtime, `arm64_objc_thunks.py` compiles a native C helper shared library (`~/.cache/macrun/objc-thunks-<hash>.so`) that maps and links the `x86_64` slice (`CPU_TYPE_X86_64 = 0x01000007`) of Darling's `/usr/local/libexec/darling/usr/lib/libobjc.A.dylib` directly into the host process:

1. **System V AMD64 ABI + `%gs` Darwin TSD**: Linux x86-64 and macOS x86-64 share the System V AMD64 register convention (`rdi, rsi, rdx, rcx, r8, r9`, `xmm0..xmm7`). Because glibc uses `%fs` for Linux TLS and leaves `%gs` unused, `syscall(SYS_arch_prctl, ARCH_SET_GS, g_darwin_tsd)` points `%gs` at a per-thread 512-slot Darwin TSD array. Inline `%gs` accesses inside `libobjc.A.dylib` (`%gs:24` Mach thread ID for `os_unfair_lock`, `%gs:328..352` for `__PTK_FRAMEWORK_OBJC_KEY1..4`) execute directly on the host CPU with zero binary patching.
2. **Mach-O Rebase, Bind, and `__objc_init`**: Segment commands (`__TEXT`, `__DATA`, `__LINKEDIT`) are mapped near `0x47f0000000`, `LC_DYLD_INFO_ONLY` rebases and binds are resolved against lightweight Darwin C shims (`os_unfair_lock`, 8-byte Darwin `pthread_key_t`, `_dyld_objc_notify_register`, `getsectiondata`, malloc zone shims), and `__objc_init()` realizes `NSObject` and initializes `objc4`'s selector, class, SideTable, and autorelease-pool tables.
3. **Shared 32 MiB 16-Byte-Quantum Arena (`mem_map_ptr`)**: Both `libobjc.A.dylib` and a 32 MiB 16-byte-quantum free-list arena (`0x4800000000`) live in low canonical virtual memory (`< 0x00007ffffffffff8ULL`, satisfying `objc4`'s 47-bit `ISA_MASK`) and are mapped 1:1 into Unicorn via `machine.mem_map_ptr`. Consequently:
   - Class pointers, interned `SEL`s, and allocated object instances share **identical 64-bit addresses** in host x86-64 and guest ARM64.
   - Guest ARM64 methods can read and mutate object ivars directly in memory while native x86-64 `libobjc` manages `isa`, SideTable refcounts, and IMP caches on the exact same bytes.
   - `arena_malloc_size(malloc(32)) == 32` satisfies `objc4`'s `validateAlreadyRealizedClass` check (`malloc_size(rw) == sizeof(class_rw_t)`).

### 3. Pre-Unicorn Interception & Zero-Exit In-Guest Thunks

Calls are intercepted at two boundaries:

- **Before Entering Unicorn (`emu_start` wrapper)**: `ObjCThunkManager` wraps `machine.emu_start` on every `Uc` instance. Whenever `begin` falls inside the thunk page (`0x7fffe0000000 .. 0x7fffe0001000`), `macrun_objc_dispatch_before_unicorn` extracts `(self, SEL, args)` from guest registers, dispatches via Darling's `libobjc.A.dylib`, writes the return value and `PC = LR`, and returns immediately **without ever entering Unicorn TCG** (`0` emulated instructions).
- **Inside Running Guest Code (`br x16` + C `UC_HOOK_CODE`)**: Each thunk slot holds `br x16` (`0xd61f0200`), and a native C `UC_HOOK_CODE` callback (`macrun_objc_thunk_hook`) is registered solely over `[thunk_base, thunk_base + 0x90)`. When compiled guest ARM64 code executes `bl` / `blr` into a bound Objective-C symbol:
  1. Before TCG executes `br x16`, `macrun_objc_thunk_hook` runs in C without returning to Python or calling `uc_emu_stop`.
  2. For **native x86-64 IMPs**, it looks up the IMP via Darling's `class_getMethodImplementation`, marshals arguments from `AAPCS64` to System V AMD64, invokes the native x86-64 IMP, writes the return value to guest registers, and sets `X16 = LR` so `br x16` immediately returns to the caller.
  3. For **guest ARM64 IMPs** (from Mach-O `__objc_classlist` / `__objc_catlist` mirrored into Darling `libobjc` at dyld `fix_new_images` time), `is_guest_imp_tag(imp)` resolves the guest function address in `O(1)` and sets `X16 = guest_imp` so `br x16` tail-jumps straight into the guest method body with zero Unicorn exits.
  4. For non-Darling synthetic `HostBridge` tokens (such as `CFConstantString` handles or classes with un-run custom guest `+initialize`), the thunk seamlessly redirects `X16` to the recorded fallback target.

### 4. `AAPCS64` ↔ System V AMD64 Cross-ABI Translation

| Case | Guest ARM64 (`AAPCS64` / Darwin) | Host x86-64 (System V AMD64) | Thunk Handling |
| --- | --- | --- | --- |
| `(id, SEL)` + 0–2 integer/pointer args | `X0..X3` -> `X0` | `RDI, RSI, RDX, RCX` -> `RAX` | Dedicated C fast paths (`FAST_INT0`, `FAST_INT1`, `FAST_INT2`) with sign/zero normalization (`BOOL`, `int8..int32`, `SEL` interning, class mapping). |
| Floating-point scalars (`float`, `double`) | `S0..S7` / `D0..D7` -> `S0` / `D0` | `XMM0..XMM7` -> `XMM0` | Extracted from `Q0..Q7` low lanes and passed in `XMM0..XMM7`. |
| Homogeneous Floating-Point Aggregates (`CGPoint`, `CGRect` = 4×`double` 32B, `SIMD4f` = 4×`float` 16B) | Up to 4 elements in `S0..S3` / `D0..D3` (both args and return!) | `<=16B` in `XMM0..XMM1`; **`>16B` (`CGRect` 32B) passed on stack and returned via hidden `RDI` `sret` pointer!** | `MethodAbiPlan` flattens nested structs (`{{CGPoint=dd}{CGSize=dd}}`), copies `D0..D3` onto the System V stack frame, passes a stack `sret_buf` in `RDI` (shifting `self`/`_cmd` to `RSI`/`RDX`), and scatters `sret_buf` back into `Q0..Q3`. |
| Small non-HFA structs (`<=16B`, e.g. `NSRange`, `{id, double}`) | 1–2 GPRs (`X0..X1`) | Per-eightbyte `INTEGER` (`RAX`/`RDX`) or `SSE` (`XMM0`/`XMM1`) | Per-eightbyte SSE bitmask routes mixed `{id, double}` fields between GPRs and XMM registers in both directions. |
| Large non-HFA structs (`>16B`, e.g. 32B `Big4Q`) | Caller passes pointer to copy in GPR; return buffer in **`X8`** (or `X0` in explicit `objc_msgSend_stret` C prototype) | Passed by value on stack; hidden `sret` pointer in `RDI` | Dereferences the guest argument pointer onto the System V stack and writes `sret_buf` into guest memory at `X8` (or `X0`). |
| Darwin ARM64 stack spills | Fixed sub-8-byte scalars (`char`, `short`, `int`) pack at **natural alignment (`1, 2, 4` bytes)** on `[SP]` | 8-byte stack slots | Advances `NSAA` by natural size/alignment (`align_up(nsaa, align) + size`) when reading guest `[SP]`. |
| ARC `objc_retainAutoreleaseReturnValue` | Caller places `mov x29, x29` (`0xaa1d03fd`) at `[LR]` | TLS key `44` (`ReturnAtPlus0` / `ReturnAtPlus1`) | Inspects the 4-byte guest instruction at `LR`: if `0xaa1d03fd`, clears `g_darwin_tsd[44]` and returns `+0` without touching the autorelease pool; otherwise calls `objc_retainAutorelease`. |

---

## Verification

### Correctness Suite (`wsl/tests/objc-thunks-test.py`)

All **7** test cases pass (`3.32 s`):

1. **`AAPCS64UnitTests`** (3 tests):
   - Nested `CGRect` (`{CGRect={CGPoint=dd}{CGSize=dd}}`) HFA flattening and `@encode` qualifier/offset stripping.
   - Mixed GPR + SIMD + tightly packed Darwin ARM64 stack argument pack/unpack round-trips.
   - Return marshaling for 32-byte `CGRect` HFAs (`D0..D3`), `NSRange` (`X0..X1`), and `>16B` indirect `X8` structs.
2. **`ObjCThunksCorrectnessTests`** (4 tests):
   - Verifies `git status --porcelain wsl/arm64_dyld.py` is clean and all 8 symbols resolve to thunk addresses via `arm64_dyld.Loader`.
   - Executes **19 selectors** plus nil-receiver calls (`integer` + `CGRect` + `stret` zeroing) and all 5 ARC runtime thunks (`objc_retain`, `objc_release`, `objc_autorelease`, `objc_retainAutoreleaseReturnValue` with and without `mov x29, x29`, and `objc_unsafeClaimAutoreleaseReturnValue`), asserting bit-identical outputs between emulated ARM64 execution and native x86-64 Darling thunking.
   - Verifies `uc.emu_start(objc_msgSend_thunk, sentinel)` completes **before** Unicorn execution starts (`0` TCG instructions executed).
   - Compiles a real `arm64-apple-macos11` Mach-O dylib defining `@implementation GuestCounter : NSObject` (with ivars, class methods, `+alloc`/`-init` super-calls, and a `(Bonus)` category), loads it through `arm64_dyld.Loader`, and verifies seamless native + guest dispatch.

### Existing Test Suites

Verified unchanged and passing:
- `tests/arm64-objc-dyld-test.py` (12/12 OK)
- `tests/arm64-objc-metadata-test.py` (10/10 OK)
- `tests/arm64-dyld-rpath-test.py` (11/11 OK)
- `tests/arm64-fast-memory-test.py` (16/16 OK)
- `tests/arm64-bridge-test.py` (all tests pass unchanged; with `arm64_thunks_init` force-injected, `test_real_xcode_startup_reaches_its_loader`, `+load`, `+initialize`, nil dispatch, and dylib superclass tests all pass, and guest IMPs compute identical exit codes while bypassing `HostBridge`'s Python `hostCalls` log)

---

## Measured Performance (`100,000` Calls, Median of 3 Runs)

Command (inside WSL):

```bash
python3 wsl/tests/objc-thunks-bench.py --calls 100000 --repeats 3
```

### 1. In-Guest Compiled ARM64 Mach-O Mixed Loop (`Runner` Execution)

Compiled with `clang-15 -target arm64-apple-macos11 -O2`. Across `100,000` loop iterations, the guest binary executes **`125,003` total Objective-C runtime calls** (`50,002` `objc_msgSend` including `addInt:toInt:` and 32-byte `CGRect` HFA `insetRect:dx:dy:`, `25,000` `objc_msgSendSuper`, `25,000` `objc_retain`, and `25,001` `objc_release`):

| Mode | Runs (s) | Median Wall Time | Per Loop Iteration | Per Runtime Call (`125,003` calls) | Checksum | Speedup |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **Emulated ARM64** | `25.1228`, `18.1542`, `13.0548` | **`18.1542 s`** | `181,542.0 ns` | `145,230.1 ns` | `0x53d96220` | `1.00×` |
| **Thunked x86-64 (Darling `libobjc`)** | `0.1027`, `0.0972`, `0.0922` | **`0.0972 s`** | **`971.6 ns`** | **`777.2 ns`** | `0x53d96220` | **`186.86×`** |

### 2. Pre-Unicorn Boundary Dispatch & C Micro-Kernel Breakdown (`100,000` Calls)

| Measurement | Latency / Call | Total (`100k` calls) | Relative Speedup |
| --- | ---: | ---: | ---: |
| Standard `Lumenwing` guest-traced `uc_emu_start(_objc_msgSend, sentinel)` | `9,065.79 ns` | `0.9066 s` | `1.00×` |
| Unhooked C `uc_emu_start(_objc_msgSend, sentinel)` (toy stub, zero hooks) | `2,515.97 ns` | `0.2516 s` | `3.60×` |
| Pre-Unicorn C thunk + 7-register caller/callee `uc_reg_*` FFI (`0` TCG insns) | `2,264.39 ns` | `0.2264 s` | `4.00×` |
| **Raw in-process Darling x86-64 `objc_msgSend` (`libobjc.A.dylib` cache hit)** | **`2.59 ns`** | **`0.00026 s`** | **`3,500×` (vs traced) / `971.27×` (vs unhooked Unicorn)** |

Virtually all remaining cost (`~770 ns/call` in-guest) comes from Unicorn's `uc_reg_read`/`uc_reg_write` C API calls (~80–100 ns per register); Darling's native x86-64 `libobjc.A.dylib` lookup + method execution itself takes **`~2.6 ns`**.
