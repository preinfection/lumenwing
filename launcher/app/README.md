# Lumenwing launcher

Native Windows app (Rust + [gpui-kit](https://github.com/longbridge/gpui-kit) 1.0) that sets up,
starts and manages Xcode 27.2. It holds no Xcode logic of its own: everything it shows and does goes
through `launcher/backend/stdio.mjs`, as described in `launcher/backend/PROTOCOL.md`.

## Using the launcher

The window opens at a size that fits the display. At 1080 logical pixels or wider, Home shows the Xcode version and build, launch controls, and either a setup checklist or quick settings. The sidebar and tabs provide access to recent projects, session history and logs. The log docks on the right automatically in this layout. Use the panel button in the title bar to hide or restore it. A narrower window keeps the main action in the centre. Its log button opens a separate view, with **Back** to return.

**Log** shows setup checks, Xcode activity and errors with local timestamps. **Session** lists the current log and previous runs. Choose a run here or on the Sessions page to read its recorded output. Archived files only provide the session start time. Choose **Current** to resume live output. The copy button copies the selected log, including source and severity. Logs may contain local paths, so review them before sharing.

Open **Settings** at the bottom left, or from the title bar in a smaller window. **General** controls the Xcode appearance, window layout and guest services. **Performance** covers memory, session time, graphics startup and build caches. **Storage** shows disk usage, session history and paths. Changes save through the backend. Runtime options lock during setup and active Xcode sessions.

Failed checks and session errors have a **Details** action with the full backend message and a copy button. Click a failed setup row for the individual check. If the launcher loses its connection, choose **Try Again**. Check the session log before restarting a failed guest. Save your work before quitting.

## Backend process

The launcher starts `node <checkout>/launcher/backend/stdio.mjs` hidden, with piped stdio. It finds the
script next to the executable or in any parent folder (`launcher/backend/stdio.mjs` or `backend/stdio.mjs`).
Overrides: `LUMENWING_BACKEND` (path to stdio.mjs), `LUMENWING_NODE` (node.exe), and `LUMENWING_PROFILE`,
which the backend reads. Closing the window closes stdin, so Xcode keeps running and the next launch
reconnects. Only one launcher runs at a time (`%LOCALAPPDATA%\Lumenwing\launcher-ui\instance.lock`).

## Xcode icon

The icon is Apple's artwork, so it is not in this repository. On first run the launcher reads the largest
PNG inside `<settings.paths.xcode>\Xcode.app\Contents\Resources\Xcode.icns` from the user's own Xcode and
caches it in `%LOCALAPPDATA%\Lumenwing\launcher-ui\xcode-icon.png`.

## Build

No Visual Studio needed. `build.ps1` uses the Rust GNU toolchain, MinGW-w64 (GCC) and LLD, and runs
at below-normal priority:

```powershell
.\build.ps1 -Release   # → <LUMENWING_BUILD>\target\x86_64-pc-windows-gnu\release\Lumenwing.exe
```

Defaults: `LUMENWING_BUILD=E:\lumenwing-launcher-build` (cargo home, target, rustup home, `lld\ld.exe`),
`LUMENWING_MINGW=<build>\mingw\bin`. The MinGW folder path must not contain spaces. GPUI's DirectX
shaders need `fxc.exe`; `tools\fxc.cmd` stands in for it and compiles them with Windows' own
`d3dcompiler_47.dll` (set `GPUI_FXC_PATH` to use a real fxc).

Third-party: gpui-kit and GPUI (Apache-2.0), Lucide icons (ISC), both bundled through gpui-kit.
