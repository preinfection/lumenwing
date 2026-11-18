# macrun

Drop a Mac app (`.dmg`, `.zip`, `.pkg`, `.app`, `.tar.gz`, `.xip`) on the window and it
runs on Windows. Converted apps get their own `.exe`, icon and optional Start Menu entry.

Install: `node scripts/build.mjs --install` → `%LOCALAPPDATA%\Programs\macrun\macrun.exe`, Desktop + Start shortcuts,
and **Run on Windows (macrun)** in the right-click menu of `.dmg` / `.pkg` / `.xip` / `.app` (uninstall: `--uninstall`).
Every converted app gets a Desktop shortcut and a Start > Mac apps entry with its own icon.

Or the CLI:

```
node src/cli.js <file> [--no-run] [--shortcut]
node src/cli.js inspect <file>
node src/cli.js list
```

## How it works

A Mac app is either built on a cross-platform engine with a Mac wrapper around it, or it's
native Cocoa code. macrun unpacks the file (7-Zip: HFS+, APFS, xar, cpio, plus its own pbzx
decoder), reads `Info.plist` and the Mach-O headers itself, and picks a route:

| Mac app is… | What macrun does | Status |
|---|---|---|
| Electron (real app: MarkText 0.23 Apple-chip DMG runs) | Swaps in Windows Electron of the **same version**, keeps the app's code, rebuilds native `.node` modules for Windows (prebuilds → N-API prebuilds → compile; what still can't load becomes a harmless stand-in), adds the win32-x64 twins of per-platform packages (ripgrep, esbuild, sharp…), loads a shim that stubs macOS-only APIs (`app.dock`, `systemPreferences`, vibrancy, traffic lights…) | Tested end to end |
| Java (classic or jpackage) | Runs the jars on Windows Java (downloads Temurin if missing), drops Mac-only JVM flags | Tested end to end |
| Python (py2app) | Runs the bundle on the matching Windows Python, Mac stdlib kept behind Windows' | Tested end to end |
| Shell script apps (Platypus etc.) | Runs the script in WSL | Tested end to end |
| LÖVE games | Fuses the `.love` onto Windows `love.exe` (LÖVE's own method) | Tested end to end (official Mac LÖVE 11.5) |
| Godot games | Runs the `.pck` on the same Godot version for Windows | Real app: Pixelorama 1.2.3 Mac DMG runs |
| NW.js | Windows NW.js + the app's `package.nw` | Tested end to end (official Mac NW.js) |
| Native Cocoa / SwiftUI | Honest outlook (CPU, frameworks), finds the official Windows version via winget, or runs it through Darling in WSL once that's set up | Analysis tested; Darling not built yet |

Apple-chip-only (arm64) builds are fine for every engine route: only native code cares about the CPU.

## Limits that won't go away

- Native Cocoa apps need Apple's frameworks reimplemented (Darling). Command-line tools work there;
  most window apps don't yet. SwiftUI and Metal aren't implemented at all.
- App Store apps are encrypted to Apple hardware.
- Native apps built only for Apple chips can't run on an x64 PC without CPU emulation.

## Tests

```
node tests/make-fixtures.mjs   # builds realistic Mac app bundles (real Mac Electron etc.)
node tests/run.mjs             # parsers + convert-and-run for every engine route
```
