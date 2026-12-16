# Lumenwing v0.0.2 for Windows x64

**Experimental.** Download the [Windows ZIP](https://github.com/preinfection/lumenwing/releases/download/v0.0.2/Lumenwing-v0.0.2-windows-x64.zip) and extract the entire folder. The native runtime is included. GitHub's automatic source archives contain source only.

The launcher manages the Windows viewer and a WSL 2 guest. The command-line interface and the native app use the same backend. Use only trusted projects. The emulator runs as root inside WSL, can read Windows files and does not enforce all macOS sandbox rules. Use a disposable environment for evaluation. Do not store your only copy of a project here.

## Opening the Windows launcher

Start with the requirements and downloads below. Use a fresh Ubuntu-24.04 distribution, finish its first-run prompts and close any running guest before setup. From the extracted directory in PowerShell run the following.

```powershell
.\Install.ps1 -Xip 'D:\Downloads\Xcode_27.2.xip'
```

Review what setup will do and type INSTALL to proceed. The script installs Ubuntu prerequisites, checks the bundled Windows and Linux files against the manifests and imports the Apple files. The iOS runtime supplies a notification service required by the launcher. Simulator deployment remains unverified. For an interrupted setup, rerun the same command. Existing installations that differ will be left in place for review.

Open Lumenwing.exe, read the Xcode licence when prompted and decide whether to accept it. Check the installation with `node launcher/backend/cli.mjs verify` from the same folder. Select a trusted project or start Xcode without a project. Keep the executable and its folders together. The [Rust build guide](../app/README.md) covers building the UI.

### First window

On this laptop, loading the first window took about ten minutes. For a desktop-only test, leave optional downloads off on the Components screen. Wait for **Continue** before clicking. Choose your own external agent permissions. The test used **Never**. The launcher reports Running when the first Xcode frame arrives. It may take several more minutes to reach a usable project. Each launch has a separate guest home, so first-run prompts can reappear.

Allow several GiB of headroom even on a preconfigured PC. On a 16 GiB laptop the Windows paging file grew by multiple GiB during the test. Keep important work outside the guest and export saved changes before the session time limit.

## Command-line controls

From the repository root in Windows PowerShell, use these commands individually.

```powershell
node launcher/backend/cli.mjs status
node launcher/backend/cli.mjs verify
node launcher/backend/cli.mjs start
node launcher/backend/cli.mjs show
node launcher/backend/cli.mjs stop
```

To open a project at launch, use `node launcher/backend/cli.mjs start "D:\Projects\Hello"`. Select a dedicated folder with exactly one .xcodeproj. The guest builds a separate copy. Save your changes in Xcode before closing it. Stop terminates the guest, including unsaved changes. Each run gets a unique folder. Keep the old folders until you have recovered any work you want to retain. Run `node launcher/backend/cli.mjs export` to write a fresh verified project ZIP into the Windows run folder. Pass a recorded run ID after export to select an earlier session. It does not replace the original. Default session duration is 60 minutes. For a long build, set a longer limit in Settings before launching and allow enough memory for the guest. The sample Run and Test used a 10 GiB limit on a 16 GiB laptop.

## Requirements and downloads

1. Use Windows x64 with a working Vulkan driver, Windows Python 3.11+, Node 22+ and WSL 2 with Ubuntu-24.04. Use `wsl --install -d Ubuntu-24.04` if needed, finish Ubuntu setup and check `wsl --list --verbose`. Use WSL NAT networking. The viewer uses a private connection for graphics. The packaged input relay uses a local pipe to WSL and a guest loopback socket. Allow space for the WSL virtual disk to grow on its physical drive. The reference extraction contains about 40 GB of logical file data. Temporary disk images, original archives, caches, builds and swap need additional space. Plan for at least 110 GiB free on the WSL host drive plus the input downloads. This is an estimate.
2. Obtain [Xcode 27.2 (27B51)](https://developer.apple.com/services-account/download?path=/Developer_Tools/Xcode_27.2/Xcode_27.2.xip) with your own Apple account. Setup reads three images directly from the [matching macOS restore archive](https://updates.cdn-apple.com/2026FallFCS/c9671975-52db-4fb5-9af2-00217169ba8d/UniversalMac_27.2_26B123_Restore.ipsw). Use only trusted originals you are permitted to use. See [sources.json](sources.json) for the recorded component names, URLs and available checksums. The iOS simulator asset address is looked up at setup time. Never store transient download keys in a release.
3. For advanced setup you can run the underlying script directly from the extracted ZIP instead of Install.ps1. The prerequisites flag installs Ubuntu packages and builds helpers. The simulator flag requests iOS 27.2 build 24B8117 from Apple for the guest notification service. Both are explicit. The script does not remove a previous installation. Already installed Xcode and macOS trees can be reused. Omit -Xip when Xcode is already installed. Add -Ipsw with the original UniversalMac_27.2_26B123_Restore.ipsw path to use a local copy. Close Xcode before changing installed components. Keep this checkout on a local Windows drive and preserve LF line endings for the Linux scripts.

```powershell
.\launcher\backend\setup.ps1 -Bundle '.\runtime' -Xip 'D:\Downloads\Xcode_27.2.xip' -InstallPrerequisites -InstallSimulatorRuntime
```

4. Inspect any reported missing files. Review the licence in an interactive terminal using `node launcher/backend/cli.mjs license` and decide whether to accept. Then run verify, status and start. A first window may take several minutes. A successful launch does not establish support for an arbitrary project, device signing or Simulator deployment.

## Selective macOS download

Set Up and setup.ps1 request the stored BaseSystem, system cryptex and OS disk images from the same Apple URL. The pinned 26B123 archive is 25,595,669,503 bytes. These three members total 14,998,831,104 bytes, saving 10,596,838,399 bytes before transport overhead and any retries. The 40 GiB temporary space check still applies for decoding and staging. Xcode, the simulator, and prerequisites are separate.

The importer requires matching HTTP 206 responses, byte boundaries, size and ETag. A proxy that removes range support causes setup to stop. It never falls back to a whole archive. Each image is checked against its ZIP CRC-32. Two also have recorded SHA digests. CRC and ETag cannot authenticate the third image independently.

Interrupted downloads resume from a private /root/.lw-restore-* directory in Ubuntu. Rerun setup to continue. The temporary encrypted inputs are removed once all three images mount. A failed download or decode can leave cached inputs there. Existing macOS destinations are preserved, including partial installations that need manual review. To check the CDN with only six 64 KiB requests, run python3 -B launcher/backend/restore.py --probe from Ubuntu in the extracted folder.

## What gets checked

- The XIP entry and four package payloads are checked against recorded Content or Payload digests. The extractor does not verify the Apple signing chain. macOS import checks the archive entries, recorded hashes where available, build, known file paths and sizes. It checks all 84 shared-cache SHA-256 hashes before and after staging. Source restore receipts did not establish a whole-image hash for every member.
- The native installer checks the allowlisted Windows and WSL binaries. Optional compiled modules are tied to their Python sources. A source mismatch falls back to Python. Existing SDK and index caches can be reused when the helper validates them. User projects and preferences are separate.
- The verify command checks key files and build IDs plus shared-cache digests. It does not hash the entire Xcode application. The inventory lists paths, logical sizes and symlink targets. Hardlinks can be counted more than once.
- The installed archives, WSL distribution, graphics driver, machine memory, and the availability of Apple catalogue downloads all affect portability. Run the [remaining live checks](../../docs/testing-status.md) before distributing.

## Test a private ZIP

Build with the Rust app in a separate terminal. In the checkout root, run the following with a local native bundle and an output name that does not exist.

```powershell
python -B launcher/backend/package_preview.py --bundle 'D:\Lumenwing\runtime' --exe 'D:\Build\Lumenwing.exe' --output 'D:\Lumenwing-private.zip'
```

Extract to a new folder. The ZIP includes a per-file checksum list and the local runtime. Keep the ZIP private. Review dependency licences and obtain redistribution rights before any public release. The full Apple extraction and runtime data stay separate. Run the WSL checks from the extracted folder with `python3 -B launcher/backend/test_provision.py` and `bash launcher/backend/check_cpu.sh`. The Windows pipe test is `python -B launcher/backend/test_input_pipe.py`. To also exercise all four installed Xcode support packages in a temporary folder in Ubuntu, run `LUMENWING_TEST_PACKAGES=1 python3 -B launcher/backend/test_provision.py` with at least 1 GiB of temporary space. These tests cover sample files and individual components. They do not launch the IDE.

For native integration, see [PROTOCOL.md](PROTOCOL.md). For local checks, run `node --test launcher/backend/backend.test.mjs`. The profile defaults to `%LOCALAPPDATA%\Lumenwing\launcher`. Set `LUMENWING_PROFILE` to an empty folder for a separate launcher history. This does not create a clean WSL installation.

