# /bin/sh for the dev home

The macOS file set here has no shell, and real `xcrun` runs `xcodebuild` through `/bin/sh` (`--sdk`, `--find`).
This is dash 0.5.12 (BSD licence, from https://git.kernel.org/pub/scm/utils/dash/dash.git, snapshot sha256
`0d632f6b945058d84809cac7805326775bd60cb4a316907d0bd4228ff7107154`), built by Xcode 27.2's real clang under Lumenwing.

1. Generate the OS-neutral sources on Linux in the unpacked snapshot: `./autogen.sh && ./configure`, then in `src`:
   `make builtins.c builtins.h init.c nodes.c nodes.h syntax.c syntax.h token.h token_vars.h`.
2. Copy `src/*.c src/*.h src/bltin/*` and `config.h` (this folder, written for macOS) to `/var/root/dev/dash` in the dev home.
3. `signames.c` must have Darwin's signal numbers: build `mksignames.c` with Xcode's clang under Lumenwing and run it there.
4. Build with Xcode's clang under Lumenwing:
   `clang -isysroot <SDK> -Os -w -I. -include config.h -DBSD=1 -DSHELL <dash_CFILES> builtins.c init.c nodes.c signames.c syntax.c -o dash`
5. Copy it to `<dev home>/bin/sh`.

Checked 2026-12-06: `dash -c` runs echo, arithmetic, loops, printf and test, and exits with the given status; with it,
`xcrun --sdk macosx --show-sdk-path` and `xcrun --find swiftc` answer.
