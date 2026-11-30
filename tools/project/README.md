# Project flow tools

Scripts I use to drive real Xcode from first launch to a new project, from WSL, without touching the real mouse or keyboard.

| Script | What it does |
|---|---|
| `mkfirstlaunch.sh`, `pkgextract.py`, `xarinfo.py` | Unpack Xcode's four first launch packages (CoreTypes, MobileDevice, MobileDeviceDevelopment, XcodeSystemResources) into a root, as Apple's installer would, so Xcode skips "Install Required" |
| `project-run.sh`, `project-source.py` | Start Xcode on the Dynarmic backend with every window captured |
| `toproject.py` | From a running Xcode at its first screen to the save panel of a new App project, finding each window by size (about 9 minutes on the test laptop) |
| `install-ios-runtime.sh`, `ios_runtime.py` | Fetch the iOS 27.2 simulator runtime (build 24B8117) straight from Apple, check its size and SHA-1, decrypt and unpack it, and copy `iOS 27.2.simruntime` into the emulated Mac's `/Library/Developer/CoreSimulator/Profiles/Runtimes`. Each step was done by hand and checked on 29 November; the script as a whole has not had a full run yet |
| `simwatch.sh` | Start Xcode through setup with watch points inside CoreSimulator's start-up, and the simulator services on the launch list |
| `children.sh`, `child.sh`, `rchild.sh` | Inspect the launched service processes (lsd, SKAgent, SourceKitService, CoreSimulatorService, simdiskimaged) and resume one after a fix |
| `ldlog.py` | Summarise the launchd request log (`LUMENWING_LAUNCHD_LOG`) |
| `cachesym.py`, `cachestr.py`, `rawdis.sh` | Find a symbol in the dyld shared cache, read strings at cache addresses, and disassemble raw code |
| `pkgscripts.py` | Show the install scripts inside a .pkg |
| `setupclicks.sh` | Click through the five first launch screens of a running Xcode |
| `flow.sh` | Start Xcode and click through the setup screens to the welcome window (`NEWPROJECT=1` also opens the New Project menu) |
| `click.py`, `ck.sh` | Send clicks, keys, typing and scrolls to a window through the input folder |
| `watchrun.sh`, `resume.sh`, `tdump.sh`, `gw.sh` | Watch a run, resume it after a fix is loaded, dump guest threads, read the guest log |
| `follow.sh`, `follow3.sh`, `snap.py`, `snap3.sh`, `waitfollow.sh`, `render-ctx.sh` | Render any window offline with Apple's own QuartzCore and save PNGs |
| `gifprep.py` | Export rendered frames and their real timing for a GIF |

Paths at the top of each script are the ones on my machine. Change them to yours.

The save panel only works when Xcode draws it in its own process. Start the run with `LUMENWING_PROJECT_GUEST_ARGS="-NSUseRemoteSavePanel NO"`, because the out-of-process panel service does not exist here.

Services Xcode needs, as `LUMENWING_LAUNCH_SERVICES` (with `LUMENWING_SPAWN_CHILDREN=1`): `com.apple.lsd.mapdb,com.apple.lsd.modifydb` (LaunchServices), `com.apple.dt.SKAgent,com.apple.SourceKitService.6.4.2.1.9_default` (SourceKit), `com.apple.CoreSimulator.CoreSimulatorService,com.apple.CoreSimulator.simdiskimaged` (simulator). `mkfirstlaunch.sh` also writes a reconstructed launchd plist for simdiskimaged, which no available package contains.
