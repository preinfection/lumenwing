#!/bin/bash
# Tries Mesa settings for EGL-on-X11 under WSLg and reports whether frames reach the window.
gcc -O1 -o /root/egl-repro /mnt/c/Users/ekfb2/projects/macrun/wsl/egl-repro/repro.c -lX11 -lGL -lEGL || exit 1
export DISPLAY=:0
run() { echo "== $1"; shift; env "$@" timeout 20 /root/egl-repro 2>&1 | grep -E "PIXEL|FAILED" | head -2; }
run "software (default)"           LIBGL_ALWAYS_SOFTWARE=1
run "software, no dri3"             LIBGL_ALWAYS_SOFTWARE=1 LIBGL_DRI3_DISABLE=1
run "GPU (d3d12 via WSL)"           GALLIUM_DRIVER=d3d12
run "GPU, no dri3"                  GALLIUM_DRIVER=d3d12 LIBGL_DRI3_DISABLE=1
run "software, EGL_PLATFORM=x11"    LIBGL_ALWAYS_SOFTWARE=1 EGL_PLATFORM=x11
run "zink"                          MESA_LOADER_DRIVER_OVERRIDE=zink
run "default (no overrides)"        X=1
echo "== CONTROL: GLX, software"; LIBGL_ALWAYS_SOFTWARE=1 timeout 20 /root/egl-repro glx 2>&1 | grep -E "PIXEL|FAILED"
echo "== CONTROL: GLX, default"; timeout 20 /root/egl-repro glx 2>&1 | grep -E "PIXEL|FAILED"
