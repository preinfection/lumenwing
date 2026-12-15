# File panel metadata audit

## Laptop diagnosis

The ARM64 probe in `tools/file-panel/node_probe.py` calls the same
`NodeContextOpen` entry point used by FinderKit. With file identities
enabled, it reproduced the Xcode fault at `0x1c2c418cc`. All ten recorded
`fsgetpath` requests for volume root ID 2 returned EACCES. The lookup
treated the reserved ID as a host generation handle. With file identities
disabled the probe completed.

`arm64_file_identity.resolve` now resolves ID 2 to the admitted guest
volume root after checking its filesystem and capability. Other lookups
still use generation handles. With identities enabled, two fresh runs
completed and all 13 retained root lookups in each returned `/\0`.
Their 148-byte replies had the same six passing consistency checks as
the crashing run. The path lookup was the decisive change.

Run `python3 -B tools/file-panel/node_probe.py` in WSL with the local
27.2 runtime and clang-15. This checks framework initialization only.
It does not exercise the AppKit controls.

## Original offline investigation

Xcode 27.2 ARM64 opened a project by pathname and passed XCTest. Command+O
then entered the local panel after a remote panel warm-up failure
(`NSUseRemoteSavePanel=NO`). The recorded root call succeeded. DesktopServicesPriv
at `0x1c2c418cc` read eight bytes at unmapped `0x10` after asTNode returned
null, with FinderKit and AppKit above it. A failed optional QuickLookUI lookup
is another observation. Neither event proves why the node was null.

The capture gives `220, "/", 0x86079e0d, volume 0, directory 4, errno 0`.
Options, capacity, file mask, fork mask and reply bytes are missing. The
offline experiment used 0, 512, 0 and 0 for the first four. The cloud test
could not run Apple code, the CPU emulator or real WSL handles.

First run on the supplied archive, before edits, Python 3.12.16 on Linux

```text
root request reproduced 148 bytes 0x86079e0d name /
guest parent in merged directory MISMATCH 11 expected 9
full path of relative child MISMATCH 'leaf' expected '/work/leaf'
name of dot in guest cwd MISMATCH '.' expected 'work'
```

Patched run on the same host

```text
root request reproduced 148 bytes 0x86079e0d name /
guest parent in merged directory PASS 12450 expected 12450
full path of relative child PASS '/work/leaf' expected '/work/leaf'
name of dot in guest cwd PASS 'work' expected 'work'
```

Fixture inodes vary. Equality within each run is the assertion. The original
parent came from the physical directory containing the lower file. The original
FULLPATH normalized only the caller string, and NOFOLLOW took basename of
that string. A merged child now uses the visible parent. Name and full path
come from the resolved guest path, including cwd and a final link if requested.

## Production contract

The table describes this guest ABI. XNU ordering and constants are assumptions
from the supplied source comments and tests, without an independent macOS
capture. The parser uses separate tables and independent cursor arithmetic.
It detects inconsistencies with that model. A shared error in the assumed
contract remains possible.

| Call and path | Identity, names, parents | Type and times | Mount and capabilities |
|---|---|---|---|
| MachVM.file_call_rest 338/340/341/342 stat64 family and 470 fstatat64 | metadata.lookup, stat_bytes, object_id. Absolute names ignore dirfd. Relative 470 can use a verified directory reference. No returned name or parent. | stat mode, atime/mtime/ctime. Legacy stat birth slot duplicates ctime and flags are zero. lstat and final NOFOLLOW use link. | dev masked to 31 bits. No capability bits. |
| 339/343 fstat64 family | fstat on open handle or native directory fd. A directory without either has only its stored host name. Pipe special case unchanged. | Same stat layout on the open object. | Same dev. |
| IPCKernel.answer_getattrlist 220, MachVM fallback and 228 fgetattrlist | metadata.answer, attribute_payload, guest basename, absolute path, object_id and visible parent. FD paths checked against live stat and remapped on rename. | vnode type from mode, ns times, statx birth and translated flags. Finder info zero when absent. | FSID, root mount status and volume attributes below. |
| IPCKernel.bsd_trap 461 getattrlistbulk | MachVM.directory_listing, no dot entries, sorted visible children. Parent taken from the verified directory's own dot ID. No permanent parent cache. | lstat per child, including links, same packer. | Same FSID and directory bits. No volume request. |
| MachVM.file_call_rest 344 getdirentries64 | Same listing with dot and dot-dot. Earlier roots hide later duplicates. Dot-dot uses guest parent, clamped to root at root. | dirent kind and name, no dates. | No FSID or feature mask. |
| 345/346 statfs64/fstatfs64, IPCKernel 347 getfsstat64 | Path, fd or guest root respectively. One virtual mount named /, macrun and macrun-view labels. | statvfs or fstatvfs counts, no object type or dates. | FSID (dev & 0x7fffffff, 0). mount_flags gives local 0x1000 for writable backing, local + read-only 0x1001 elsewhere. |
| arm64_file_identity.object_id, capabilities, resolve, syscall 217/427 and MachVM 479 | With enabled and usable handles, an opaque little-endian u64 from eight handle bytes. Reopen and confirm dev, links, admitted guest spelling, visibility and current ID. 479 rechecks opened regular file. | Link identity preserved on reverse lookup. No timestamps returned. | Check FSID, require successful mount probe for handle features. Legacy binary registration for 479 stays separate. |

One virtual mount does not guarantee a single host st_dev across roots. The
existing FSID convention can collide or disagree across backing devices.
ATTR_CMN_DEVID uses the low 32 bits. No remapping database is introduced.
The stat birth slot is a legacy approximation, **not** evidence of birth time.
The volume creation-time query uses the existing root birth-time convention when queried.
A virtual quota/reservation and resource-fork lengths are zero by design.
The virtual UUID derives from the backing device and statvfs fsid. No APFS
or native driver features are asserted. USERACCESS follows guest writable
prefix policy, distinct from mount flags.

### Namespace decisions and limits

* Resolve each component before consuming a later dot or dot-dot. Use
  MachVM.working_directory, which honors the thread reference, then process
  cwd. A detached working directory can give ESTALE. Relative traversal
  with no known cwd fails. Absolute links restart at guest root, relative
  ones at their parent. A trailing slash requires a directory. Limit link
  traversals to 32. Never resolve a missing prefix by lexical cancellation.
* Admission still goes through the view. Hidden lower directory symlinks
  do not contribute descendants to an upper directory. Guest / is the first
  admitted root. The attribute PARENTID sentinel 1 is inherited policy,
  distinct from the directory entry for /.., which names / itself. A literal
  loader path supplied as a guest alias stays literal. Explicit bundle paths
  and executable names are part of the guest namespace. Above a bundle only
  the route toward it contributes outside the view.
* A hardlink can have several valid spellings. Keep the requested visible
  name. For reverse lookup, try root-relative candidates and explicitly
  admitted bundle or executable spellings, never an arbitrary physical
  fallback. Recheck the visible backing. A hidden lower entry gets EACCES.
  No whole-tree hardlink search. A detached open file retains its fd ID,
  while path queries can fail ENOENT. A replaced name cannot lend the new
  file's ID to a held fd. Without a live directory reference the legacy
  stored path cannot establish historical identity after replacement.
* Without usable handles, object and file IDs retain st_ino and can be
  reused. They are not generation-safe. No permanent ID in this mode.
  The existing bounded handle memoization keys on path, device, inode,
  ctime and follow policy. Successful probes retain a mount anchor per
  device and effective uid. Failed open probes release a new anchor.
  Concurrent namespace mutation is not atomic with packing. Directory
  streams retain their name snapshot until rewind or path change. Bulk
  resumes recheck visibility and ID and may require rewind after ESTALE or
  ENOENT. No per-entry error records synthesized.
* The original path reader replaces invalid UTF-8 and stops at NUL. Embedded
  NUL rejection is exercised at the test boundary, not as a guest C string.
  An overlong component can give ENOENT through the existing existence test.
  The suite does not establish native Darwin parity for every invalid name.

## Root record, offsets from the length word

The input header is little-endian `HH5I`, count 5. The reply uses 4-byte
field alignment even for these u64 values. The common mask is the OR of
the following common bits. The directory word is separate.

| Offset | Mask or slot | Bytes and expected value |
|---|---|---|
| 0 | length | u32, 148 |
| 4 | 0x80000000 RETURNED_ATTRS | 5 u32, 0x86079e0d, 0, 4, 0, 0 |
| 24 | 0x1 NAME | signed delta 120 from 24, unsigned length 2 |
| 32 | 0x4 FSID | 2 u32 matching statfs |
| 40 | 0x8 OBJTYPE | u32, 2 for directory |
| 44 | 0x200 CRTIME | i64 seconds + i64 ns from statx birth |
| 60 | 0x400 MODTIME | same shape from mtime |
| 76 | 0x800 CHGTIME | same shape from ctime |
| 92 | 0x1000 ACCTIME | same shape from atime |
| 108 | 0x8000 OWNERID | u32 uid |
| 112 | 0x10000 GRPID | u32 gid |
| 116 | 0x20000 ACCESSMASK | u32 mode including type |
| 120 | 0x40000 FLAGS | u32 translated Linux flags |
| 124 | 0x02000000 FILEID | u64 from the selected root |
| 132 | 0x04000000 PARENTID | u64, 1 by convention |
| 140 | DIR 0x4 MOUNTSTATUS | u32, 1 |
| 144 | variable area | 2 bytes slash and NUL, then 2 zero padding bytes |

Thus 4 + 140 fixed payload bytes + 4 variable bytes. Attribute references
are relative to their own first byte. The decoder checks sizes, returned
masks, fixed end, reference sequence, termination and padding. The exact
root layout is conditional on host support and these masks.

### Masks and negative tests

* The harness reads every individual advertised volume bit and a combined
  request by both paths. Valid volume mask `0xf0fef0ff` equals all decoded
  volume fields `0x70fef0ff` plus the VOL_INFO selector. The selector adds
  no bytes and is absent from returned masks. No missing value-bearing
  volume bit was found. SPACEUSED precedes MINALLOCATION. Type name,
  subtype and owner follow the attribute sets. The advertised and native
  groups each contain five words. Native words are zero.
* In contrast, the original **file** mask accepted `0x3e2f` and advertised
  `0x3e2d`. Asking a regular file for RETURNED_ATTRS and file `0x800`
  produced success, 24 bytes and returned file `0x800`. The prefix and
  five masks consume all 24 bytes. There is no data-extents value.
  The new code gives EINVAL with no output, accepts `0x362f` and advertises
  `0x362d`. Conservative advertisement of directory 4, fork 0 and omission
  of total size remain. Requests can use directory `0x3f`, total size and
  CMNEXT_NOFIRMLINKPATH `0x20` with EXTENDED `0x20`.
* With statx birth and flags and handles off the common valid set is
  `0xae27de2f`. Add `0x40` only for supported permanent IDs. Unavailable
  birth or statx removes the corresponding advertised bits. Direct calls
  for missing measurements fail with 45. The translation of Linux flags
  covers the existing subset only. Capability and known masks are both
  `0x306` in word zero, plus `0x24001` for usable generation handles.
  Remaining words are zero. The original writable fixture gave mount flags
  `1000 1000 1001 1001` in hex for 345, 346, 347, 228. All now give `1000`.
* ERROR without RETURNED_ATTRS or with PACK_INVAL packs zero on success.
  Otherwise its bit is omitted and its four reserved bytes precede variable
  data. Unsupported protection class is omitted from the returned set,
  with a zero slot under PACK_INVAL. PACK_INVAL requires RETURNED_ATTRS.
  Directory and file fields are type-specific. The ordinary request ignores
  reserved as before, while bulk requires zero.
* Path and fd buffers smaller than four return 34. Otherwise the length is
  bytes copied, or total needed under REPORT_FULLSIZE. Exact prefix bytes
  are checked across short copies. Invalid requests return 22, unreadable
  lists and bad copyout pointers 14. Bulk requires NAME and RETURNED_ATTRS,
  never splits a record, and aligns starts to eight. A final 36-byte record
  may exactly fill a 36-byte buffer. At 35 bytes the stream stays put.
  The adapter checks 16-byte sentinels on each side and untouched tails.

## Offline reproduction

Run from a directory containing the original ZIP and this patch. Only
the two probe invocations use any supplied top-level script. The new
tests need neither the incident file nor the probe.

```sh
set -eu
archive="$PWD/Lumenwing-Cloud-File-Panel.zip"
patchfile="$PWD/Lumenwing-File-Panel.patch"
before=$(mktemp -d)
after=$(mktemp -d)
unzip -q "$archive" -d "$before"
unzip -q "$archive" -d "$after"
cd "$after"
python3 -B probe.py
git apply --check "$patchfile"
git apply "$patchfile"
python3 -B probe.py
python3 -I -B -Werror::ResourceWarning -m unittest discover -s tests/file-panel -v
python3 -B tests/file-panel/differential.py --seed 761203 --count 50000
python3 -I -B tools/file-panel/analyze.py tests/file-panel/synthetic.jsonl
python3 -I -B tools/file-panel/bench.py --original "$before"
git apply --reverse --check "$patchfile"
```

The CPU-free adapter compiles production methods and exact dispatcher
branches for 228, 347 and 461. It calls the real 220 handler and
file_call_rest. Guest registers, memory, event recording, process state
and syscall completion are boundary doubles. Use Python without `-O`
because the wire oracle and memory guards use assertions. Linux temporary
directories supply the real files and descriptor operations.

15 focused tests, 14 passed and one skipped. The real handle probe here
rejected the host handle format with errno 95. The separate generation
double supplies a u64 with its high bit set and reopens the held descriptor.
It exercised real packing and admission, rename, stale replacement, reverse
copyout and handle gates. **It did not demonstrate privileged WSL support.**
A further 1,000 denied probes with file and directory open, failed bulk
request and teardown had net FD delta 0 and no retained failed anchors.

The seed above passed 50,000 operations with FD delta 0. An independent
three-layer dictionary holds identities captured at mutation time. It walks
the virtual tree without using the kernel resolver, compares the requested
wire prefix or errno after each operation, and parses complete records.
The randomized request is fixed to NAME, FSID, OBJTYPE, FILEID, PARENTID,
FULLPATH and RETURNED_ATTRS. Flags, paths and capacities vary. The focused
suite covers other masks. Replay a first failure with its printed prefix count.

| Operation | Count | Operation | Count |
|---|---:|---|---:|
| Lookup | 20,065 | Cwd change | 5,006 |
| Create or reuse | 7,192 | Delete | 7,164 |
| Rename directory | 5,022 | Rename file | 1,342 |
| Symlink | 2,107 | Hardlink | 674 |
| Overlay | 1,428 | Total | 50,000 |

31,250 successes including permitted short copies. Expected guest errors
were 11,303 ENOENT, 6,239 ERANGE, 548 ENOTDIR and 660 ELOOP. The mutation
test writes an absolute offset into the NAME reference. Greedy removal of
request bits left NAME alone. Reference at 4, correct delta 8, mutated
delta 12 pointing four bytes too far. Removing NAME makes the test pass.

### Measurements

One paired run on Debian Linux, Python 3.12.16. Each version uses its own
production methods and identity module, identical temporary files,
disabled identity and trace options, three warmups and a warm OS cache.
400 timed single requests or 30 complete rewound directory reads per version.
Median and nearest-rank p95 use perf_counter_ns. Separate tracemalloc
peak per operation includes the guarded adapter and output copies, excludes
fixture setup and native memory. FD change is after teardown. Lookup counts
are mean calls to host_path and link_at, **not** total Linux syscalls.
All cells show original / revised.

| Case | Median µs | p95 µs | host_path | link_at | Peak bytes | FD delta |
|---|---:|---:|---:|---:|---:|---:|
| Root, probe flags | 59.46 / 53.49 | 235.25 / 195.52 | 1 / 1 | 0 / 0 | 11923 / 11631 | 0 / 0 |
| Deep, ten components | 107.63 / 527.10 | 280.08 / 948.83 | 1 / 11 | 0 / 10 | 5105 / 7691 | 0 / 0 |
| Repeated parent | 59.68 / 105.15 | 218.57 / 268.94 | 1 / 3 | 0 / 2 | 5071 / 6003 | 0 / 0 |
| Relative symlink | 61.63 / 137.54 | 198.85 / 255.15 | 1 / 4 | 0 / 3 | 5071 / 6275 | 0 / 0 |
| Two overlays above base | 84.95 / 134.90 | 201.98 / 288.63 | 1 / 3 | 0 / 2 | 5131 / 6063 | 0 / 0 |
| Bulk, 1,000 entries | 28395.77 / 15299.95 | 31742.16 / 18394.04 | 0 / 2 | 0 / 1 | 556122 / 557149 | 0 / 0 |

The deep case lost about 4.9× at the median. Successive prefix lookups can
revisit ancestors, with quadratic work in depth in the worst case before
accounting for links. Work follows path components and admitted layers,
without recursive tree walks. Bulk enumerates one immediate directory and
sorts its children. Reusing its verified dot ID avoids resolving 1,000
parents separately. No new cross-request pathname cache. The timings include
Python overhead and scheduling noise. Laptop and compiled-module costs are
unmeasured.

## Bounded laptop diagnostic

Set `LUMENWING_FILE_METADATA_TRACE=1` only for the diagnostic run. Without
that exact value the new field is absent. For 220 and 228 after a readable
request, the existing event may contain `fileMetadata`. This optional object
contains five integer masks, options, capacity, error, fd and root classification,
and when packed, needed length, bytes written, truncation and returned masks
when requested. Unresolved classification may be null. An unreadable list
or bad fd can fail before a row exists. No bulk records are traced.
Coherence checks for the exact probe masks compare the packed name reference,
FSID and FILEID against the stat layout, directory type, sentinel and mount
status. These are checks before clipping. Truncation matters even when all
checks pass. Other masks require independent analysis.

The per-kernel budget is 64 root and 64 other events. The ordinary trace
also rotates. Collect promptly. If startup consumed the budget, at an
existing local kernel stop just before Command+O, enable the environment
variable in that Python process and reset `kernel._metadata_root` and
`kernel._metadata_other` to 64 for one new window, using the actual kernel
instance. Unset the option afterward. No Apple instrumentation is required.
Diagnostic exceptions are isolated after the result is computed. The tests
inject failure on success and ENOENT and check the cap and field set.

**Keep the surrounding trace private.** It already contains paths and
arguments. Export only this projection locally from the stopped kernel.
The added field needs no raw IDs, path strings, names or payload bytes.

```python
import json
with open('panel-metadata.jsonl', 'x', encoding='utf8') as out:
    for event in kernel.events:
        if 'fileMetadata' in event:
            print(json.dumps(event['fileMetadata']), file=out)
```

Run `python3 -I -B tools/file-panel/analyze.py panel-metadata.jsonl`.
The included synthetic fixture gives the following output.

```text
1 root coherent
2 root truncated
3 root mask difference, missing or failed parent
4 error 45
```

An empty sample is inconclusive. Compare one direct launch and one panel
attempt at the same point with the same roots, helper configuration and
project. Do not paste a raw crash trace into a report.

| Competing explanation | Smallest useful live discriminator |
|---|---|
| Root fields were clipped, omitted or inconsistent | Compare actual masks and options, capacity, written and needed sizes, returned set and checks immediately before failure. Reissue that exact request independently. |
| A node could not be recovered across an overlay, rename or ID lookup | On the same admitted roots compare lower child's PARENTID to visible parent FILEID and dirent, then check fsgetpath and reopen equality before and after a rename. Record only equality and errno. |
| Panel service state or an optional dependency affects initialization | If the same complete coherent record and ID checks occur in a healthy run, compare warm-up outcome, local versus remote panel selection and whether the optional lookup fails on both. Observe ordinary logs locally. Do not force success or disable the service. |

## PC acceptance and rollback

1. Save a clean commit and baseline guest settings. Apply with `git apply
   --check` then `git apply` from the full checkout. Include the new
   `arm64_file_metadata` module in the same import path and packaging list
   as `arm64_file_identity`. Stop old workers, rebuild any compiled kernel
   modules for all changed sources, redeploy together and restart. Verify
   the imported modules come from the rebuilt checkout. The ZIP has no
   compiler, full launcher or build command.
2. Use the existing WSL guest-test interpreter with Unicorn and the project's
   normal dependency path. Retain the same writable overlay and all admitted
   roots. Export `LUMENWING_FILE_IDENTITIES=1` and
   `LUMENWING_THREAD_DIRECTORIES=1`. Run `python3 -B tests/arm64-file-identity-test.py`.
   Treat skips as missing coverage. Run the focused root case separately
   with `python3 -I -B -m unittest discover -s tests/file-panel -p test_metadata.py -k test_root_layout -v`.
   That case remains CPU-free. Check actual handle support separately on the
   overlay and each backing mount.
3. For a live single-call check, use a disposable ARM64 macOS command-line
   target in the existing guest toolchain. Run the following main through
   the same Lumenwing launcher and mounts as the workspace. Expect exit 0
   with the offline options on a host with birth time. Record any real
   errno or mismatch. Repeat using the actual captured options and capacity
   with bounds adjusted. Do not assume those were 0 and 512.

```c
#include <sys/attr.h>
#include <sys/stat.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
int main(void) {
    struct attrlist a = {0};
    a.bitmapcount = 5;
    a.commonattr = 0x86079e0d;
    a.dirattr = 4;
    unsigned char b[512] = {0};
    if (getattrlist("/", &a, b, sizeof b, 0)) { perror("getattrlist"); return 1; }
    uint32_t h[8], type, mount;
    uint64_t id, parent;
    struct stat s;
    memcpy(h, b, sizeof h);
    memcpy(&type, b+40, 4);
    memcpy(&id, b+124, 8);
    memcpy(&parent, b+132, 8);
    memcpy(&mount, b+140, 4);
    if (stat("/", &s)) { perror("stat"); return 2; }
    return !(h[0]==148 && h[1]==a.commonattr && !h[2] && h[3]==4 &&
             !h[4] && !h[5] && h[6]==120 && h[7]==2 && type==2 &&
             id==s.st_ino && parent==1 && mount==1 && !memcmp(b+144,"/\0\0\0",4));
}
```

4. Launch the known project directly by its guest pathname. Record whether
   the workspace appears and whether a baseline Run and Test complete.
   Use the existing Xcode 27.2 configuration. Start with diagnostics off.
5. Focus the workspace, press Command+O once, observe whether the panel
   renders and responds, browse the guest root, merged folder and writable
   folder, then cancel. Check that focus returns and the workspace remains
   usable. Reopen and select an existing disposable fixture. Verify its
   content. In a temporary project use Save As to a new name, confirm the
   original remains unchanged and reopen the saved copy. Repeat Run and
   Test, including the previously passing XCTest. Record each outcome,
   crash image and offset if applicable. Repeat with the diagnostic window
   armed. Only a live run can establish whether the picker now works.
6. Roll back by stopping the workers, unsetting the diagnostic variable,
   checking `git apply --reverse --check "$patchfile"` and running
   `git apply --reverse "$patchfile"` on the unchanged patched tree.
   Restore the prior module manifest and compiled artifacts or rebuild
   the original revision. Restart and rerun the baseline. Leave user
   documents and the original project untouched.

## Patch contents

* Changed `wsl/arm64_mach.py`, `wsl/arm64_ipc.py`, `wsl/arm64_file_identity.py`.
* Added `wsl/arm64_file_metadata.py`.
* Added `tests/file-panel/host.py`, `wire.py`, `differential.py`,
  `test_metadata.py` and `synthetic.jsonl` in that test directory.
* Added `tools/file-panel/analyze.py`, `tools/file-panel/bench.py` and
  `docs/file-panel.md`. Other supplied files remain unchanged.

## Live laptop capture

The guest Foundation probe requested `[0x86079e0d, 0, 4, 1, 0]` with options
`0x25` and 910 bytes of capacity. The directory reply correctly omits the file
link count. Both request forms are recognized by the analyzer.

For a live capture, pass `-FileMetadataTrace` to `tools/live/xcode-live.ps1`.
The launcher and CLI support `LUMENWING_FILE_METADATA_TRACE=1`. Each process
writes projected rows to `file-metadata.jsonl` in its private live directory.
The last eight of the 64 root slots are reserved for the panel mask.
Use `python3 tools/file-panel/analyze.py PATH_TO_JSONL` while the guest runs.
