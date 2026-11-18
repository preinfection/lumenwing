# Xcode / ARM64 experiments

These are development tools, not a supported Xcode runner. They are never
selected automatically by macrun. Current full-Xcode status: does not launch.

Install the isolated CPU dependency in WSL:

    python3 -m pip install --target /root/macrun-tools/arm64-deps -r wsl/arm64-experiment-requirements.txt

Extract an Xcode XIP into a fresh directory (the destination must not exist):

    python3 wsl/xip-unpack.py /mnt/e/Installers/macOS/Xcode_27.2.xip /root/macrun-apps/Xcode27_2

Inventory the actual bundle:

    python3 wsl/xcode-audit.py /root/macrun-apps/Xcode27_2/Xcode.app --output xcode-audit.json

Run the focused tests inside WSL, from the repository:

    python3 tests/xip-unpack-test.py
    python3 tests/xcode-audit-test.py
    python3 tests/arm64-experiment-test.py
    python3 tests/arm64-bridge-test.py

The ARM64 tests compile original Mach-O probes with clang-15/ld64.lld. They
exercise arithmetic, main return, limited write/exit syscalls, carry-flag error
handling, instruction limits, legacy dylib binding, rebased data pointers and
modern chained fixups (pointer formats 2/6). Unsupported syscalls fail rather
than returning invented success. The Xcode test checks rejection, not operation.

The loader still lacks a complete ARM64 macOS runtime and framework libraries,
Swift initialization, Objective-C +load/+initialize, general initializers and
terminators, multithreading, pointer authentication, dyld shared caches,
reexports, and many system services. Existing x86 Darling framework code is not
ARM64 code; the bridge only implements the selected operations described below.

Actual latest-Xcode launch observations on this Intel PC:

- Installed Darling: "No supported architecture found in fat binary."
- Experimental ARM64 loader with Darling's library root: "ARM64 library slice
  unavailable: .../AppKit.framework/Versions/C/AppKit".
- With the new opt-in import bridge: actual Xcode main executes 30 guest
  instructions and makes three host calls (33 hook steps total). It reads
  XCODE_SLEEP_FOREVER_ON_EXIT_SIGNAL, converts the actual constant string, and
  calls dlopen for @rpath/Frameworks/libIDEApplicationLoader.dylib.
- The loader maps that image and four bundled dependency images, then stops at
  /usr/lib/libAppleArchive.dylib, required by DebugSymbolsDT. Those dependency
  images are not fully linked or initialized. Their Objective-C/TLS registration
  has not completed, and IDEApplicationLoad has not executed.

The native build/simulator/debugger/signing paths have not been demonstrated.
The XIP extractor verifies its Content SHA-1, not Apple's certificate chain.

## Opt-in import bridge

From the repository in WSL:

    python3 wsl/arm64-experiment.py /root/macrun-apps/Xcode27_2/Xcode.app/Contents/MacOS/Xcode --library-root /usr/local/libexec/darling --host-bridge --trace /path/to/trace.json

This backend is not integrated into the installed Windows launcher. It does not
modify the downloaded Xcode executable. A failed experiment returns CLI exit 2,
status "blocked", a null guest exitCode, and the measured failure in the trace.

Implemented behavior includes argc/argv, an explicit guest environment, getenv,
dlopen/dlsym/dlerror for supported libraries, bounded stderr fwrite, process
exit, CFConstantString ASCII/UTF-16 conversion, ordinary Objective-C class and
category registration, inherited guest method dispatch, selector interning,
ARM64 nil returns, and raw/zero-initialized TLS for a single guest thread. The
Objective-C layouts are based on the local objc4 runtime headers; this is a
small compatibility implementation, not Apple's runtime.

Core framework class tokens identify imported classes; they do not implement
those Cocoa classes. Known unsupported function imports lead to diagnostic
traps when called. Unknown imports fail to link. Unsupported constructors,
Objective-C +load/+initialize, TLS initializers and other unsupported behavior
fail explicitly; they are not skipped to create an apparent successful launch.

Universal dylibs select their actual ARM64 slice. Unavailable direct weak
libraries are recorded as absent, with only weak symbols permitted to resolve
to NULL. Missing required descendants still fail. Legacy bind/rebase offsets
use uint64 arithmetic, including LLVM's wrapping backward address adjustments;
the resulting write still must fit inside its selected segment.

Verification: 44/44 focused checks pass (9 extraction, 10 inventory, 9 execution/
fixups, 16 bridge). The bridge fixtures compile real Mach-O code with clang-15
and execute dylib functions, inherited/category methods and a superclass in a
different dylib. They also verify TLS persistence, Unicode output, nil floating
returns, missing-library errors and failures for unimplemented behavior. The
real-Xcode integration check establishes only the measured early startup path.
