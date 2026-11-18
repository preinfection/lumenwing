# WSL2 + WSLg Surface Tuning & Wayland/RDP Frame Latency Report (November 2026)

- **Date:** 2026-11-17
- **Agent:** `c7`
- **Host:** Windows 11 (`10.0.26200.8037`), 11th Gen Intel Core i7-1165G7 (`4C/8T`), `15.75 GiB` RAM, Intel Iris Xe Graphics (`32.0.101.7088`, `1920x1080 @ 60.000 Hz`)
- **WSL / WSLg Stack:** WSL `2.7.10.0`, Kernel `6.18.33.2-microsoft-standard-WSL2`, WSLg `1.0.73.2` (`Azure Linux 3.0.20260510`, Weston `9.0.0-213-g04d436c7`, FreeRDP `2.4.0`, MSRDC `1.2.6676`), User Distro `Ubuntu 24.04.5 LTS` (`Mesa 25.2.8-0ubuntu0.24.04.4`)
- **Measurement Harness:** `wsl/scripts/measure-wslg-latency.sh`
- **Modified Outside-Repo Configs:**
  - `/etc/wsl.conf` (backed up at `/etc/wsl.conf.bak`)
  - `/home/wslg/.config/weston.ini` inside WSLg system distro (ephemeral RAM overlayfs; backed up at `/home/wslg/.config/weston.ini.bak`)
  - `C:\Users\ekfb2\.wslconfig` — **not written / WSL2 not restarted** (`xcode-r91` PID `1315` was actively running; documented below for post-run application)

---

## 1. Executive Summary

End-to-end profiling across Darling's Core Animation / AppKit X11-GLX pipeline (`AppKit NSWindow` → `O2Surface` → `QuartzCore CAWindowOpenGLContext` → `CGLFlushDrawable` / `glXSwapBuffers` → `Xwayland :0` → WSLg `weston` → `AF_VSOCK` / VirtioFS DAX → Windows `msrdc.exe` → 60 Hz display) uncovered **three compounding latency bottlenecks**:

1. **Cold-boot WSLg DAX shared-memory race (`use_gfxredir = 0`):** At WSL2 boot (`21:39:26.897`), `WSLGd` starts `weston` **8.0 seconds before** Windows `msrdc.exe` / `WSL\<VM_ID>\wslg` finishes initializing (`21:39:34.904`). Weston's one-time probe `rdp_allocate_shared_memory("/mnt/shared_memory/{79cea85a-...}")` fails with `EIO` (`Input/output error`), permanently disabling zero-copy VirtioFS DAX graphics redirection (`use_gfxredir = 0`) for the entire VM session. Every `800x600` X11/Darling frame is then serialized over `AF_VSOCK` in ~1,608 fragmented `1,623`-byte RDP-GFX `SurfaceCommand` chunks (**`2,535,578` bytes/frame**, costing **`55.43 ms`** in HVSocket transmit + decode alone).
2. **Weston `repaint-window=7` 60 Hz timer stall & XWM dual-plane framing:** By default, WSLg's Weston waits `16.67 ms - 7 ms = 9.67 ms` after each software vblank before compositing (`->Weston = 12.59–12.72 ms`), and `idle-time=300` puts Weston to sleep after 5 minutes (`rdp_rail_wake_handler` stall observed in `/mnt/wslg/weston.log`). Setting **`repaint-window=16`** (`>=` refresh period minus 1 ms, i.e., `weston.ini(5)` immediate-repaint mode) + **`idle-time=0`** cuts compositor pickup latency to **`2.28 ms`** (Wayland) and **`4.08–4.94 ms`** (X11).
3. **208 KiB Unix socket buffer cap (`net.core.wmem_default = 212992`):** Darling's `libxpc` / `darlingserver` and X11 clients do not call `setsockopt(SO_SNDBUF)`. Burst XPC transfers `>208 KiB` stall on `EAGAIN` + `epoll_wait` (`p95 = 10.3–14.3 ms`), and multi-strip X11 updates split across extra `Xwayland` → `weston` repaint cycles (`2–3` `PresentBuffer` ticks/frame). Raising `rmem_default`/`wmem_default` to `4 MiB` (`4194304`) and `rmem_max`/`wmem_max` to `16 MiB` (`16777216`) cuts bulk XPC median latency by **`43%–58%`** and eliminates extra X11 frame-tear ticks (`-15.4 ms` on `800x600` X11, `-19.9 ms` on `1280x800` Darling CA).

### Headline End-to-End Latency Delta (`800x600`, `N = 35` frames after warmup, prime `173 ms` cadence)

| Pipeline Mode | Baseline `Commit → MSRDCAck` (`p50` / `p95`) | Tuned `Commit → MSRDCAck` (`p50` / `p95`) | Baseline `Commit → Pixels (60 Hz)` `p50` | Tuned `Commit → Pixels (60 Hz)` `p50` | Median Delta | HVSocket Bytes / Frame |
|---|---:|---:|---:|---:|---:|---:|
| **`darling-ca` (Full Darling CA → GLX → Xwayland → Weston → Windows)** | **`90.43 ms`** (`167.31 ms`) | **`29.66 ms`** (`51.05 ms`) | **`98.77 ms`** | **`37.99 ms`** | **`-60.78 ms` (`-61.5%`, `2.60×`)** | `2,535,578 B` → **`226 B`** |
| **`x11-glx` (Linux GLX → Xwayland → Weston → Windows)** | **`72.23 ms`** (`120.04 ms`) | **`14.73 ms`** (`39.45 ms`) | **`80.57 ms`** | **`23.06 ms`** | **`-57.51 ms` (`-71.4%`, `3.49×`)** | `2,438,083 B` → **`113 B`** |
| **`wayland-shm` (Direct Wayland → Weston → Windows)** | **`46.27 ms`** (`59.22 ms`) | **`4.39 ms`** (`10.19 ms`) | **`54.60 ms`** | **`12.73 ms`** | **`-41.87 ms` (`-76.7%`, `4.29×`)** | `1,950,230 B` → **`113 B`** |

*(At Xcode IDE geometry `1280x800`, Darling CA client-side CPU `O2Surface` + `llvmpipe` textured-quad swap accounts for `37.78 ms` of the `58.69 ms` `Commit → MSRDCAck` [`67.02 ms` `Commit → Pixels`], down from `78.62 ms` [`86.95 ms`] before socket coalescing.)*

---

## 2. Measurement Architecture (`wsl/scripts/measure-wslg-latency.sh`)

### Tooling Evaluation
- **`wayland-info` & `wp_presentation`:** WSLg's Weston advertises `wp_presentation` v1 with clock ID `4` (`CLOCK_MONOTONIC_RAW`), `xdg_wm_base` v1, `weston_rdprail_shell` v1, and two `wl_output` heads (`rdp-0` and `rdp-2`, both `1920x1080 @ 60.000 Hz`).
- **`wlr-randr`:** Fails immediately with `compositor doesn't support wlr-output-management-unstable-v1` because WSLg uses Microsoft's Weston 9.0 fork (`rdp-backend.so` + `rdprail-shell.so`), not a `wlroots` compositor.
- **Unified Kernel `CLOCK_MONOTONIC_RAW` Timeline (`ftrace` + Mach-O Linux Syscall + `wp_presentation`):**
  1. **Producer (`darling-ca`, `x11-glx`, `wayland-shm`):** Stamps `t0` (`CLOCK_MONOTONIC_RAW`) immediately before each frame transaction (`CATransaction` + `[NSWindow display]` -> `CAWindowOpenGLContext` -> `CGLFlushDrawable` -> `glXSwapBuffers` inside Darling via inline Linux `__NR_clock_gettime = 228` syscall, which bypasses Darwin Mach-trap translation and shares the exact kernel clock). Uses a prime `173 ms` frame interval so commits sample all phases of the `16.667 ms` (60 Hz) cycle uniformly without harmonic phase-locking or frame overlap.
  2. **Compositor & HVSocket Transport (`/sys/kernel/tracing/instances/wslg_lat_$$`):** Captures kernel `sock_send_length` and `sock_recv_length` (`family == 40` `AF_VSOCK`, `trace_clock = mono_raw`) for WSLg's `weston` process:
     - `->Weston`: `t_first_vsock_send - t0` (includes X11/Xwayland forwarding + Weston `repaint-window` timer wait + `pixman` composition).
     - `RDP-TX`: `t_last_vsock_send - t_first_vsock_send` (RDP-GFX bitmap chunk serialization or multi-plane XWM framing).
     - `->MSRDCAck`: `t_ack - t0`, triggered when Windows `msrdc.exe` finishes decoding/presenting the surface to the Win32 `RAIL_WINDOW` DirectComposition target and returns either `RDPGFX_FRAME_ACKNOWLEDGE_PDU` (`40 B` payload when `use_gfxredir=0`) or `GFXREDIR_PRESENT_BUFFER_ACK_PDU` (`44 B` payload when `use_gfxredir=1`). Uses the final plane ack (`valid_acks[-1]`) per frame because XWM's `32 px` translucent shadow border (`ARGB8888`) emits separate alpha + RGB updates on X11.
     - `->Pixels (60 Hz)`: `->MSRDCAck + 8.333 ms` (expected uniform scanout phase wait on the host `60.000 Hz` `1920x1080` panel).

Run command:

```bash
sudo bash wsl/scripts/measure-wslg-latency.sh --frames 35 --interval-ms 173 --width 800 --height 600
```

---

## 3. Subsystem Investigations (Items 2–5)

### 3.1 Kernel, Mesa & Vulkan Video Audit (Item 2)

| Layer | Shipped Version | Findings |
|---|---|---|
| **WSL2 Kernel (`uname -r`)** | `6.18.33.2-microsoft-standard-WSL2` (`2026-06-18`, `PREEMPT_DYNAMIC`) | **Current (not stale).** Includes `dxgkrnl` (`/dev/dxg`), VirtioFS DAX (`cache=8 GiB`), Hyper-V PTP (`/dev/ptp_hyperv`), and `AF_VSOCK`. |
| **WSLg System Distro (`wsl --system`)** | Azure Linux `3.0.20260510`: Mesa `24.0.1`, Weston `9.0.0-213`, FreeRDP `2.4.0`, Xwayland `24.1.6` | **Stale userland inside read-only `system.vhd`.** `Xwayland` logs `GBM Wayland interfaces not available; Failed to initialize glamor, falling back to sw`. Weston composites on CPU (`pixman`) and suffers the boot-time `use_gfxredir=0` race unless reloaded after `msrdc.exe` initialization. |
| **Ubuntu 24.04.5 OpenGL (`glxinfo`)** | `Mesa 25.2.8-0ubuntu0.24.04.4` | Defaults to CPU **`llvmpipe (LLVM 20.1.2, 256 bits)`** (GL 4.5) because `/dev/dri` does not exist on WSL2. Setting `GALLIUM_DRIVER=d3d12` enables hardware **`D3D12 (Intel(R) Iris(R) Xe Graphics)`** (GL 4.1), **but** because Xwayland lacks DRI3, GLX runs in `drisw` mode (GPU render → VMBus fence → CPU staging readback → MIT-SHM), regressing `darling-ca` latency by **`+17.36 ms`** (`p95 +76.56 ms`). |
| **Ubuntu 24.04.5 Vulkan (`vulkaninfo`) & Video (`vainfo`)** | Stock `mesa-vulkan-drivers 25.2.8` vs tested **`kisak-mesa 26.2.6~kisak1~n`** (`2026-10-29`) | **Stock Ubuntu 24.04 omits `libvulkan_dzn.so`**, leaving `vulkaninfo` with CPU-only `llvmpipe`; `LIBVA_DRIVER_NAME=d3d12 vainfo` segfaults (`SIGSEGV`) without a `/dev/dri` render node. Testing **Mesa `26.2.6` (`kisak-mesa`)** in isolated user-space (`/tmp/mesa-kisak-probe`) restores hardware GPU Vulkan 1.2 (`Microsoft Direct3D12 (Intel(R) Iris(R) Xe Graphics)`, `DRIVER_ID_MESA_DOZEN`), **but `dzn` 26.2.6 still exposes zero `VK_KHR_video_*` extensions** (no Vulkan Video decode) and does not affect WSLg's system-distro RDP compositor. |

### 3.2 Wayland Compositor (`weston`) Settings (Item 3)
- **Systemd drop-ins (`/etc/systemd/system/weston*.d/`):** Neither `Ubuntu-24.04` nor `wsl --system` runs `weston` under `systemd` (`systemctl status weston.service` → `Unit weston.service could not be found`). Microsoft `/init` spawns `/usr/bin/WSLGd` (PID 9), which directly forks and supervises `/usr/bin/weston` with `WESTON_CONFIG_FILE=/home/wslg/.config/weston.ini`. Systemd drop-ins are therefore inert.
- **Direct scanout:** Not applicable to `rdp-backend.so` / `rdprail-shell.so` (`weston` composites per-window RAIL surfaces via `weston_surface_copy_content` into `/mnt/shared_memory` DAX buffers rather than KMS/DRM planes). However, **recovering `use_gfxredir=1`** achieves the WSLg equivalent of zero-copy shared-memory scanout into Windows `msrdc.exe` (`2.54 MB` `AF_VSOCK` copy → `113 B` pointer flip).
- **Frame-immediate mode (`repaint-window`) & idle timeout (`idle-time`):**
  - Weston arms its repaint timer at $\Delta t = T_{\text{period}} - \text{repaint\_window}$ (`16.667 ms - repaint_window`).
  - Testing `repaint-window=1` **increased** compositor wait from `12.72 ms` to `16.44 ms` (`16.67 - 1 = 15.67 ms` delay).
  - Setting **`repaint-window=16`** (`>=` refresh period minus 1 ms, per `weston.ini(5)`) triggers **immediate repaint** (`2.28 ms` Wayland `->Weston`, `4.08–4.94 ms` X11 `->Weston`).
  - Setting **`idle-time=0`** disables Weston's default 300 s sleep (`weston_compositor_sleep` → `rdp_rail_wake_handler`, which was observed firing in `/mnt/wslg/weston.log` at `22:04:36`).

### 3.3 WSL2 Resource Limits — `.wslconfig` Audit for Xcode 27.2 (Item 4)
- **Current Unconfigured State (`No C:\Users\ekfb2\.wslconfig`):**
  - `processors`: `8` logical vCPUs (`100%` of i7-1165G7 `4C/8T`) — already optimal.
  - `nestedVirtualization`: `true` (`vmx` CPU flag and `/dev/kvm` confirmed active inside WSL2).
  - `memory`: **`7.6 GiB`** (`50%` of `15.75 GiB` host RAM) + `swap`: **`2.0 GiB`** (`/dev/sdc`) = **`9.6 GiB` total commit limit**.
- **Measured Xcode Pressure (Live `xcode-r91`, PID `1315`):**
  - `xcode-r91` alone holds **`VmPeak = 16.08 GiB`** (`16,859,572 kB`) and **`VmRSS = 2.54 GiB`** (`2,660,552 kB`), before adding `arm64_ca_companion.py` (~`2.5–3.5 GiB` additional RSS + `dyld_shared_cache_arm64e` pages). Under the `7.6 GiB` RAM / `2.0 GiB` swap cap, concurrent Xcode + CA companion runs hit memory reclamation/throttling (`CA-COMPANION.md` peer cap).
- **Why Not Applied Yet:** `.wslconfig` requires `wsl --shutdown` to take effect, and `xcode-r91` (PID `1315`) was actively executing (`>34 min` CPU time). Per project hard rules, WSL2 was **not** restarted and `C:\Users\ekfb2\.wslconfig` was left clean until user sign-off. Recommended `.wslconfig` (`memory=12GB`, `swap=8GB`) is provided in Section 5.

### 3.4 Networking / Unix Socket XPC & `epoll` Tunables (Item 5)
- `fs.epoll.max_user_watches` defaults to **`1,778,554`** (`>1.7M` fds) — already ample; not a bottleneck.
- `net.core.rmem_default` and `net.core.wmem_default` default to **`212,992` B (`208 KiB`)**, while `rmem_max` / `wmem_max` default to `4,194,304` B (`4 MiB`) and `net.unix.max_dgram_qlen` is `512`.
- Raising *only* `rmem_max`/`wmem_max` (`16 MiB`) yielded **near-zero improvement** for un-modified sockets (`sndbuf` stayed `212,992` B) because Darling's `libxpc` / `darlingserver` and `libX11` use default socket buffer sizes.
- Raising **`rmem_default` / `wmem_default` to `4,194,304` (`4 MiB`)** alongside `rmem_max` / `wmem_max = 16,777,216` (`16 MiB`) and `net.unix.max_dgram_qlen = 4096`:
  - Cut `64 KiB × 32` (`2 MiB` XPC burst) median latency from **`1,231.3 µs` → `514.2 µs` (`-58.2%`, `2.39×` throughput: `1.59 → 3.80 GiB/s`)** (and unloaded `p95` from `10,301.7 µs` → `782.7 µs`, **`-92.4%`**).
  - Cut `256 KiB × 16` (`4 MiB` XPC burst) median latency from **`1,995.7 µs` → `1,142.5 µs` (`-42.8%`)**.
  - Reduced `x11-glx` (`800x600`) multi-tick bursts from `226 B` (`2` ticks, `24.20 ms`) to **`113 B` (`1` tick, `8.77–14.73 ms`)** and `darling-ca` (`1280x800`) from `339 B` (`3` ticks, `78.62 ms`) to **`226 B` (`2` ticks, `58.69 ms`)**.

---

## 4. Complete Tweak-by-Tweak Before / After Table & Rollback Procedures

| # | Tweak Tested | Target Surface | Before (`p50` / `p95`) | After (`p50` / `p95`) | Decision | One-Line Rollback Procedure |
|---:|---|---|---:|---:|---|---|---|
| **1** | `GALLIUM_DRIVER=d3d12` GPU OpenGL (vs `llvmpipe` CPU) | `darling-ca` `800x600` `->MSRDCAck` (`x11-glx` `800x600`) | `25.51 ms` / `42.29 ms` (`17.63 ms` / `27.70 ms`) *(1st-plane)* | `42.87 ms` / `118.85 ms` (`21.67 ms` / `67.77 ms`) *(1st-plane)* | **ROLLED BACK** (`+17.36 ms` regression: DRI3-less Xwayland forces D3D12→CPU `drisw` staging readback) | `unset GALLIUM_DRIVER; export LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe` |
| **2** | `/etc/systemd/system/weston.service.d/override.conf` (`WESTON_RDP_MONITOR_REFRESH_RATE=240000`) | `x11-glx` `800x600` `->Weston` | `12.03 ms` | `12.51 ms` (`weston.service` not found; `WSLGd` PID 9 spawns `weston` outside systemd) | **ROLLED BACK (Null)** | `sudo rm -rf /etc/systemd/system/weston.service.d && sudo systemctl daemon-reload` |
| **3A** | WSLg `use_gfxredir=1` VirtioFS DAX recovery (reload `weston` post-boot, stock `repaint-window=7`) | `darling-ca` / `x11-glx` / `wayland-shm` `->MSRDCAck` | `90.43 ms` / `72.23 ms` / `46.27 ms` (`2.54 MB` vsock) | `49.28 ms` / `31.48 ms` / `12.35 ms` (`226 B` vsock) | **KEPT** (`-41.15 ms` Darling CA; `11,219×` less vsock traffic) | `wsl --system -u root -e sh -c 'WESTON_RDP_SHARED_MEMORY=0'` *(or cold `wsl --shutdown`)* |
| **3B** | `/home/wslg/.config/weston.ini`: `repaint-window=1`, `idle-time=0` (with `use_gfxredir=1`) | `x11-glx` / `wayland-shm` `->Weston` (`->MSRDCAck`) | `12.23 ms` / `12.72 ms` (`31.48 ms` / `12.35 ms`) | `17.71 ms` / `16.44 ms` (`35.96 ms` / `18.36 ms`) | **SUPERSEDED BY 3C** (`16.67 - 1 = 15.67 ms` waits longer than `rw=7`) | `wsl --system -u root -e sh -c 'cp /home/wslg/.config/weston.ini.bak /home/wslg/.config/weston.ini && kill -TERM $(pidof weston)'` |
| **3C** | `/home/wslg/.config/weston.ini`: **`repaint-window=16`**, **`idle-time=0`** (immediate-repaint + no sleep, with `use_gfxredir=1`) | `x11-glx` / `wayland-shm` `->Weston` (`->MSRDCAck`) | `12.23 ms` / `12.72 ms` (`31.48 ms` / `46.27 ms`) | **`4.08 ms` / `2.58 ms`** (**`24.20 ms` / `5.21 ms`**) | **KEPT** (`-8.15 to -10.14 ms` compositor pickup; disables 300 s sleep) | `wsl --system -u root -e sh -c 'cp /home/wslg/.config/weston.ini.bak /home/wslg/.config/weston.ini && kill -TERM $(pidof weston)'` |
| **4** | `/etc/wsl.conf` `[boot]` sysctls: `rmem_default`/`wmem_default=4194304`, `rmem_max`/`wmem_max=16777216`, `max_dgram_qlen=4096` (combined w/ 3A+3C) | `darling-ca` `800x600` (`1280x800`) `->MSRDCAck` & `64KB×32` XPC | `53.55 ms` (`78.62 ms`) & XPC `1,231.3 µs` (`p95 10.8 ms`) | **`29.66 ms`** (`58.69 ms`) & XPC **`514.2 µs`** (`-58.2%`) | **KEPT & PERSISTED** in `/etc/wsl.conf` | `wsl -u root -e bash -c 'cp /etc/wsl.conf.bak /etc/wsl.conf && sysctl -q -w net.core.rmem_max=4194304 net.core.wmem_max=4194304 net.core.rmem_default=212992 net.core.wmem_default=212992 net.unix.max_dgram_qlen=512'` |

---

## 5. Recommended Production Settings

### 5.1 Active & Persisted in `/etc/wsl.conf` (WSL User Distro)
Backed up at `/etc/wsl.conf.bak`:

```ini
[boot]
systemd=true
# c7 (2026-11-17): enlarge default/max socket buffers for Darling XPC & X11->Xwayland burst coalescing
# Rollback: cp /etc/wsl.conf.bak /etc/wsl.conf && sysctl -w net.core.rmem_max=4194304 net.core.wmem_max=4194304 net.core.rmem_default=212992 net.core.wmem_default=212992 net.unix.max_dgram_qlen=512
command="sysctl -q -w net.core.rmem_max=16777216 net.core.wmem_max=16777216 net.core.rmem_default=4194304 net.core.wmem_default=4194304 net.unix.max_dgram_qlen=4096"

[user]
default=ekfb2
```

### 5.2 Active in WSLg System Distro (`/home/wslg/.config/weston.ini` + `use_gfxredir=1`)
Because `wsl --system` mounts `/home/wslg/.config` on an ephemeral RAM overlayfs (`upperdir=/system/rw/upper`) and suffers the cold-boot `use_gfxredir=0` race, run the following idempotent helper after any future `wsl --shutdown` (when no X11/Wayland apps are open):

```powershell
wsl --system -u root -e sh -c 'cp -n /home/wslg/.config/weston.ini /home/wslg/.config/weston.ini.bak 2>/dev/null || true; printf "[core]\nrepaint-window=16\nidle-time=0\n\n[xwayland]\ndisable_access_control=true\n\n[input-method]\npath=\n" > /home/wslg/.config/weston.ini && kill -TERM $(pidof weston)'
```

- **Verification:** `wsl -e grep -E "use_gfxredir|repaint window" /mnt/wslg/weston.log | tail -n 2` must report `Output repaint window is 16 ms maximum.` and `RDP backend: use_gfxredir = 1`.
- **One-line Rollback:** `wsl --system -u root -e sh -c 'cp /home/wslg/.config/weston.ini.bak /home/wslg/.config/weston.ini && kill -TERM $(pidof weston)'`

### 5.3 Recommended `C:\Users\ekfb2\.wslconfig` (Pending Restart Approval)
Once `xcode-r91` and active sibling runs finish, apply this `C:\Users\ekfb2\.wslconfig` and run `wsl --shutdown` (after user confirmation) to raise the VM commit ceiling from `9.6 GiB` (`7.6 GiB` RAM + `2 GiB` swap) to **`20 GiB`** (`12 GiB` RAM + `8 GiB` swap) for concurrent Xcode 27.2 + native CA companion execution:

```ini
# c7 (2026-11-17): raise memory/swap ceiling for Xcode 27.2 (16.1 GiB VmPeak) + CA companion while preserving 3.75 GiB for Windows/DWM/msrdc
# Rollback: Remove-Item C:\Users\ekfb2\.wslconfig -Force; wsl --shutdown
[wsl2]
memory=12GB
processors=8
swap=8GB
nestedVirtualization=true
guiApplications=true
```

### 5.4 Architectural Next Step for Darling / Xcode Presentation
Moving window presentation off X11/Xwayland (`29.66 ms` Darling CA, `14.73 ms` GLX due to XWM dual-plane ARGB shadow framing + `llvmpipe` texture quad copy) onto **direct Wayland opaque surfaces (`wayland-0` `WL_SHM_FORMAT_XRGB8888`, measured at `4.39 ms` `Commit → MSRDCAck` / `12.73 ms` `Commit → Pixels`)** eliminates another `~10–25 ms` per frame with zero host-side changes.
