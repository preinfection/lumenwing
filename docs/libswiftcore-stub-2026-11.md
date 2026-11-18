# `libswiftCore.dylib` Deep Stub Architecture & Coverage Report (`2026-11`)

- **Date:** 2026-11-18
- **Agent:** `b1` (inheriting `c3` + `c4`)
- **Branch:** `feat/b1-swift-metal-mega-2026-11`
- **Target Library:** `/usr/lib/swift/libswiftCore.dylib`
- **Build Artifact:** `wsl/gap-stubs/libswiftCore/libswiftCore_additions.so` (`594` exported ELF + Mach-O alias symbols)
- **Xcode 27.2 Missing `libswiftCore` Coverage:** **`145 / 145` (`100.0%`)** across all `MacOS`, `Frameworks`, `SharedFrameworks`, `SystemFrameworks`, `PlugIns`, and `.ideplugin` Mach-O binaries + `MacOSX27.2.sdk/usr/lib/swift/libswiftCore.tbd`

---

## 1. Symbol Extraction & True Gap Analysis (Part A1)

Rather than relying on the startup audit's 25-symbol preview (`darling-gap-audit-data.json`), we ran a full multi-pass extraction across Xcode 27.2 (`/root/macrun-apps/Xcode27_2/Xcode.app`):

1. **All Undefined Swift Mangled Symbols (`libswiftcore-xcode-undefined-symbols.txt`):**
   - Extracted via `llvm-nm-18 -u` over `Contents/MacOS/Xcode`, `Contents/Frameworks/*.framework/Versions/A/*`, and `Contents/SharedFrameworks/*.framework/Versions/A/*`, yielding **39,619** unique `_$s[A-Za-z0-9_]*` symbols (`2,179` already present in Darling's `libswiftCore.dylib`, `37,440` residing in higher-level frameworks or newer Swift stdlib APIs).
2. **Authoritative Two-Level Namespace `(from libswiftCore)` + SDK `.tbd` Intersection:**
   - Scanned all Xcode Mach-O images (including `SystemFrameworks`, `PlugIns`, and `GPUDebugger.ideplugin` sub-frameworks) with `llvm-nm-18 -m -u | grep '(from libswiftCore)'` (**2,713** unique symbols) and unioned with `undef_s ∩ MacOSX27.2.sdk/usr/lib/swift/libswiftCore.tbd` (**15,388** declared symbols).
   - Subtracted Darling's existing `/usr/local/libexec/darling/usr/lib/swift/libswiftCore.dylib` exports (**13,291** symbols, Swift 5.3/5.5 vintage).
   - **Result:** **145 true missing `libswiftCore.dylib` symbols** (exceeding the 231-image startup walk's count of `118` by capturing an additional `27` symbols imported by IDE plugins):
     - `103` mangled Swift 5.7–6.4 symbols (`_$s...`)
     - `38` Swift 6 C runtime entry points (`_swift_cvw_*`, `_swift_coroFrameAlloc`, `_swift_allocateMetadataPack`, `_swift_getOpaqueTypeMetadata2`, `_swift_getFixedArrayTypeMetadata`, etc.)
     - `4` Objective-C / runtime globals (`_OBJC_CLASS_$_SwiftNativeNSObject`, `_OBJC_METACLASS_$_SwiftNativeNSObject`, `__swiftImmortalRefCount`, `__swift_willThrowTypedImpl`)

---

## 2. Subsystem Architecture & Implementation Summary (Parts A2 & A3)

All 8 subsystems reside under `wsl/gap-stubs/libswiftCore/` and share ABI layout definitions in `swiftcore_common.h`. Every function exports **both** its exact Mach-O symbol (`_$s...`, `_swift_...`) and its unprefixed ELF alias (`$s...`, `swift_...`) via `__asm__` + `__attribute__((alias(...)))`, enabling zero-wrapper resolution in both Darling/Mach-O loaders and Linux ELF `dlsym` harnesses.

| Subsystem File | Missing `libswiftCore` Syms | Additional Framework Glue | Key Stateful Data Structures & Algorithms |
|---|---:|---:|---|
| `swiftcore_concurrency.c` | **26** | **9** (`Actor`, `Task`, `TaskGroup`, `CheckedContinuation`) | 128-bit signed attosecond `SwiftDuration` (`low: UInt64` at `+0`, `high: Int64` at `+8`, verified against `MacOSX27.2.sdk` `Swift.swiftinterface`), `InstantProtocol` dispatch thunks, 16B-aligned `_swift_coroFrameAlloc`, recursive-mutex `SwiftActorImpl`, `pthread`-backed `SwiftTaskGroup`, atomic one-shot `CheckedContinuation`. |
| `swiftcore_collections.c` | **19** | **3** (COW `HeapObject` allocator) | ABI-exact `SwiftArrayStorage` (`HeapObject` + `count` + `capacityAndFlags >> 1` + element array), `InlineRefCounts` strong-extra bitmask (`bits[33..61] == 0`) uniqueness checks (`_swift_isUniquelyReferenced*`), COW clone-on-write & geometric growth, `InlineArray` `_swift_getFixedArrayTypeMetadata` cache. |
| `swiftcore_string.c` | **5** | **5** (`SwiftString` SSO/heap codec) | 16-byte `_StringGuts` encoder/decoder supporting both `<= 15`-byte Small String Optimization (`0xE0 \| len` / `0xA0 \| len` discriminator in byte 15) and `> 15`-byte heap-allocated `_StringStorage`, closure-driven `String.init(unsafeUninitializedCapacity:initializingUTF8With:)`, whitespace-strict C-locale `Double.init?(Substring)`, `AnyKeyPath.debugDescription`, `_mangledTypeName`. |
| `swiftcore_swiftui.c` | **28** | **8** (`Animatable`, `AppStorage`, **Metal GPU Bridge**) | Parameter pack allocators (`_swift_allocateMetadataPack` / `WitnessTablePack`), `some View` opaque & extended existential metadata caches, full **15-symbol `_swift_cvw_*` Configurable Value Witness engine** (layout-string size/stride parsing, value buffer copy/box, single- & multi-payload enum tag injection/extraction), thread-safe `AppStorage` defaults store, and `_MetalRenderLayer` `MTLDevice` -> `MTLCommandQueue` GPU glue (Part C1). |
| `swiftcore_combine.c` | **0** *(in `Combine`)* | **16** (`CombineIdentifier`, `Subject`, `AnyCancellable`, `CombineLatest`) | Atomic monotonic `CombineIdentifier` generator, thread-safe `PassthroughSubject` & `CurrentValueSubject` (with initial-value replay on subscribe), idempotent `AnyCancellable` teardown, `Publishers.CombineLatest` / `CombineLatest3`. |
| `swiftcore_foundation.c` | **52** | **2** (`ScCodable128Archive`) | `_SwiftStdlibVersion.current` (`0x00060400` = Swift 6.4), macOS `27.2.0` semver `_stdlib_isOSVersionAtLeastOrVariantVersionAtLeast`, `SwiftNativeNSObject` 40-byte ObjC class/metaclass pair, `_swift_stdlib_immortalize` (`0x8000000000000003`), `_swift_stdlib_bridgeErrorToNSError`, `CodingKeyRepresentable`, and all **40 `Int128`/`UInt128` Keyed/Unkeyed/SingleValue Codable** requirements & extensions backed by a 32-slot 128-bit archive. |
| `swiftcore_testing.c` | **5** | **9** (`Testing` `#expect` & trap recovery) | Thread-local `siglongjmp` recovery hook for `_diagnoseUnavailableCodeReached`, formatted `_swift_stdlib_reportUnimplementedInitializer`, Swift 6 `_swift_willThrowTypedImpl` / `__swift_willThrowTypedImpl` error tracker, `Never` Codable witnesses, Swift `Testing` expectation/failure snapshot recorder. |
| `swiftcore_numerics.c` | **10** | **6** (`Float16` IEEE-754, `Int128` decimal, `StaticBigInt`) | Exact `Stubs.cpp`-compatible `_swift_stdlib_strtod_clocale` / `_swift_stdlib_strtof_clocale` (`newlocale(LC_NUMERIC_MASK, "C", 0)` returning `endptr`), IEEE-754 round-to-nearest-even `Float16` <-> `Float32` converter (handling subnormals, `Inf`, `NaN`), `Int128`/`UInt128` base-10 string formatting, `StaticBigInt` arbitrary-precision word & signum reader. |
| **Total** | **145 / 145 (`100%`)** | **+58** | **`594` total defined dynamic symbols in `libswiftCore_additions.so`** |

---

## 3. Build & Verification Results (Part A4)

- **C Test Suite (`wsl/gap-stubs/libswiftCore/test_additions.c`):**
  - Built cleanly with `clang -O2 -fPIC -Wall -Wextra -std=gnu11 -fdollars-in-identifiers` (`0` warnings).
  - Exercises all 8 subsystems plus `dlsym(RTLD_DEFAULT, ...)` probes; **8 / 8 subsystem suites passing**.
- **Python `ctypes` & Symbol-Completeness Suite (`wsl/tests/libswiftcore-test.py`):**
  - Verifies all **145 / 145** Xcode 27.2 missing `libswiftCore` Mach-O symbols resolve to non-null addresses and validates ABI struct layouts (`SwiftDuration`, `Float16`, `_SwiftStdlibVersion`, OS availability) across the FFI boundary.
