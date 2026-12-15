# Debug a macOS Swift executable under Lumenwing

Use a separate copy of the Hello project. To reproduce the source-level check,
build this version of `Hello/main.swift` in the Debug configuration.

```swift
func calculate(_ number: Int) -> Int {
    let result = number + 23
    print(result)
    return result
}
print(calculate(19))
```

Keep the build's object files, Swift modules and module cache at their original
guest paths. LLDB uses these files to resolve source locations and Swift types.
Copy the Debug executable to `HelloDebug` in the guest project directory.
From the repository root in WSL, use the prepared guest home and the same
Dynarmic backend as the build.

```bash
D=/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Developer
LUMENWING_POWER_ASSERTIONS=1 LUMENWING_FILE_IDENTITIES=1 \
LUMENWING_THREAD_DIRECTORIES=1 LUMENWING_NATIVE_TRIE=1 LUMENWING_DYNARMIC_KEEP=1 \
python3 tools/cli/run_tool.py --home "${GUEST_HOME:?}" --cwd /var/root/dev/Hello \
  --backend-directory "${BACKEND:?}" --cores 1 --memory-gb 3 --seconds 900 \
  -- "$D/usr/bin/lldb" --batch \
  -o 'breakpoint set --file main.swift --line 2' -o run \
  -o 'breakpoint list' -o 'thread step-over' -o 'frame variable result' \
  -o 'thread step-out' -o continue ./HelloDebug
```

Check for one hit in `calculate` on line 2, a step to line 3, an inspection
showing `(Int) result = 42`, a step out to line 6, two lines of output containing 42, and
process exit status 0. LLDB's `run` alias calls a shell and `lldb-argdumper`.
Stage the [macOS shell tools](../../macos-tools/README.md) or use
`process launch` in a guest without a shell.

The transport supports a suspended guest launched alongside Xcode's
`debugserver`. Software breakpoints are limited to the main executable.
LLDB can report failed internal breakpoints for system libraries and the
loader. This check covers a single-threaded app and the command-line debugger.
It does not exercise Xcode's graphical controls.
