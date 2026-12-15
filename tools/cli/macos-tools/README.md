# Apple's signing tools (codesign, codesign_allocate, derq) for Xcode builds under Lumenwing

xcodebuild signs with `/usr/bin/codesign` and turns entitlements into DER with `/usr/bin/derq`. They are
not in Xcode.app; they ship in macOS's system volume. Nothing of Apple's is in this repository: these
scripts fetch them from Apple's own macOS 27.2 restore image (26B123, `UniversalMac_27.2_26B123_Restore.ipsw`).

1. `python3 zip_remote.py URL list` lists the image's members over HTTP ranges (no full download).
   The system volume is `141-12228-170.dmg.aea` (10.5 GB, stored); `Firmware/...dmg.aea.mtree` lists its files
   (decode with `ipsw img4 im4p extract` then `mtree_decode.py`, which needs the `lzfse` CLI).
2. Download that member. `dl_win.ps1` (Windows curl, 16 resumable ranges, straight to E:) was ~8x faster than
   WSL networking here; `zip_member_parallel.py` does the same from Linux. Start offset/size come from step 1.
3. `after_dl.sh` (WSL root): joins the parts, decrypts the AEA with `ipsw fw aea` (key from Apple's WKMS, under a
   3 GB memory cap), mounts it read-only with apfs-fuse and copies codesign, codesign_allocate, derq, csreq and the
   shells out.
4. Put codesign, codesign_allocate, derq (and csreq) in `/root/macrun-tools/os-files-27.2/usr/bin/` (the guest's
   /usr/bin library root used by run_tool.py).

Avoid `ipsw extract --remote` for this: measured 2026-12-06, its memory grew as fast as it downloaded (1.4 GB per
1.1 GB) and the low-memory guard killed it.

## Local XCTest and LLDB shell tools

From the repository root in WSL, stage the local login agent and executables
from your mounted macOS 27.2 system volume in a new directory.

```bash
python3 tools/cli/macos-tools/stage_xcode_services.py /path/to/mount/root /root/macrun-tools/xcode-services-27.2
```

The Xcode live launcher with `-SystemServices` and the command-line runner for
`xcodebuild` can then start the local test manager. The guest reads XCTest
bundles from its own build directory. The companion shell tools are available
to LLDB. Remote devices and remote automation are outside this setup.
