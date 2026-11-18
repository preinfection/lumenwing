# Darling Gap Stub Integration Report (November 2026)

- **Date:** 2026-11-17
- **Branch:** `feat/integrate-gap-stubs-2026-11`
- **Objective:** Integrate completed Darling gap-stubs into the Darling build and verification pipeline.

## 1. Integrated Gap Stubs

The following components have been integrated as independent stub dylibs:

| Component | Library Path (installed) | Status |
|---|---|---|
| `CoreFoundation` | `/usr/local/libexec/darling/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation` | Integrated |
| `libobjc` | `/usr/local/libexec/darling/usr/lib/libobjc.A.dylib` | Integrated |
| `libswiftDarwin` | `/usr/local/libexec/darling/usr/lib/swift/libswiftDarwin.dylib` | Integrated |
| `SoftLinking` | `/usr/local/libexec/darling/System/Library/PrivateFrameworks/SoftLinking.framework/Versions/A/SoftLinking` | Integrated |
| `libMobileGestalt` | `/usr/local/libexec/darling/usr/lib/libMobileGestalt.dylib` | Integrated |
| `OSLog` | `/usr/local/libexec/darling/usr/lib/system/libsystem_trace.dylib` | Integrated |

## 2. Integration Details

1.  **Cherry-Pick:** Source stub files (`Makefile`, `README.md`, C/ObjC implementation files, and test files) were cherry-picked from individual feature branches into `wsl/gap-stubs/` using `git checkout <branch> -- <path>`.
2.  **Build/Install Integration:** `wsl/apply-darling-additions.sh` was updated to iterate over `gap-stubs` components. For each component, it invokes its `Makefile` to build a `.so` dylib, backs up the existing Darling library (`.bak-macrun`), and installs the new stub dylib.
3.  **Verification:** Smoke tests added to `tests/run.mjs` utilize `nm -D` to verify that each installed stub dylib successfully exports its stubbed symbols (`T` type).

## 3. Outstanding Gaps

The following requested gaps could not be located in the repository or branch audit data:
- `SystemConfiguration`
- `FeatureFlags`

These remain as known gaps.

## 4. Test Results

- Smoke tests run via `tests/run.mjs` confirmed successful loading and symbol verification for all 6 integrated components.
