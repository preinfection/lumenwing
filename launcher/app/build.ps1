# Builds the Lumenwing launcher with the Rust GNU toolchain + MinGW (no Visual Studio needed).
# Usage: .\build.ps1 [-Release]
param([switch]$Release)
$ErrorActionPreference = 'Stop'
$mingw = $env:LUMENWING_MINGW
if (-not $mingw) { $mingw = 'E:\lumenwing-launcher-build\mingw\bin' }  # MinGW-w64 (GCC) in a path without spaces
$work = $env:LUMENWING_BUILD
if (-not $work) { $work = 'E:\lumenwing-launcher-build' }
# Rust (GNU host) lives in its own RUSTUP_HOME next to the build, so nothing is added to C:.
if (-not $env:LUMENWING_RUSTUP) { $env:RUSTUP_HOME = "$work\rustup" } else { $env:RUSTUP_HOME = $env:LUMENWING_RUSTUP }
$toolchain = 'stable-x86_64-pc-windows-gnu'
$sysroot = (& rustc "+$toolchain" --print sysroot).Trim()
$lld = Join-Path $work 'lld'
if (-not (Test-Path "$lld\ld.exe")) {
    New-Item -ItemType Directory -Force $lld | Out-Null
    Copy-Item "$sysroot\lib\rustlib\x86_64-pc-windows-gnu\bin\rust-lld.exe" "$lld\ld.exe"
}
$env:PATH = "$mingw;$env:PATH"
# GPUI embeds its own application manifest (DPI awareness); an empty default-manifest.o in the
# -B folder stops MinGW from adding a second one ("duplicate resource: MANIFEST").
if (-not (Test-Path "$lld\default-manifest.o")) {
    Set-Content -Path "$lld\empty.c" -Value '' -Encoding ascii
    & "$mingw\gcc.exe" -c "$lld\empty.c" -o "$lld\default-manifest.o"
}
$env:CARGO_HOME = "$work\cargo-home"
$env:CARGO_TARGET_DIR = "$work\target"
# GPUI compiles its DirectX shaders with fxc.exe; fxc-shim does the same through Windows' d3dcompiler_47.dll.
if (-not $env:GPUI_FXC_PATH) { $env:GPUI_FXC_PATH = "$PSScriptRoot\tools\fxc.cmd" }
# GNU ld mis-builds raw-dylib import tables; link with LLD instead.
$env:RUSTFLAGS = "-C link-arg=-B$lld/ -C target-feature=+crt-static"
$cargoArgs = @("+$toolchain", 'build', '--target', 'x86_64-pc-windows-gnu', '-j', $(if ($env:LUMENWING_JOBS) { $env:LUMENWING_JOBS } else { '7' }))
if ($Release) { $cargoArgs += '--release' }
# Children inherit the priority class, so the build never competes with games.
[System.Diagnostics.Process]::GetCurrentProcess().PriorityClass = 'BelowNormal'
& cargo @cargoArgs
exit $LASTEXITCODE
