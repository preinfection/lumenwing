# Darwin launch actions and helper exits

## Local integration

In the full tree the tests use MachVM directly. Make the normal runtime dependencies available on PYTHONPATH. Run from the repository root.

```sh
python3 -B -m unittest discover -s tests/spawn-audit
python3 -B tests/spawn-audit/differential.py --seed 173091 --count 50000
python3 -B tools/spawn-audit/analyze.py tests/spawn-audit/observations.json
python3 -B tests/arm64-spawn-actions-test.py
python3 -B tests/arm64-pty-test.py
```

The guest SETEXEC test runs in a client of the test harness bootstrap server. The original harness parent owns this server and cannot replace its own image. The regular-file redirection test covers Darwin O_NOCTTY, which LLDB uses when starting its shell. The test results below describe the original offline package.

For a live Xcode session, pass `-SpawnAudit` to `tools/live/xcode-live.ps1`. The private WSL source run contains `spawn-audit/launches.jsonl`. Pass the directory to the analyzer. The CLI runner accepts `LUMENWING_SPAWN_AUDIT_DIR` pointing to a private directory created by the user running the tool. Both options are off by default.

## Result and evidence boundary

The original probe reproduced four wrong preflight results. All four now match the supplied expectations. No executable-specific behavior, launch suppression, retry, synthetic exit, new IPC response or change to the report format was added. The two DTServiceHub samples do not establish a connection to these bugs. The launch vectors, query name, helper expectations, framework control flow and cause of exit are unavailable.

| Probe | Original | Patched | Explanation |
|---|---|---|---|
| Valid open after relative chdir | 2 | 0 | The old check looked for f in start instead of start/child. |
| Missing open after relative chdir | 0 | 2 | It found wrong in start, a false positive that could reach the fork. |
| Two relative changes | 2 | 0 | The second change must start from the first target. |
| dup2 from captured stdout to −1 | 0 | 9 | The old membership test checked only the source and inserted a negative destination. |

## Production audit

| Location | Contract and implementation |
|---|---|
| `wsl/arm64_process.py`, `file_actions` and `bsd_call` | BSD 244 decodes the measured 8-byte header and 1040-byte records. Open uses a 16-bit mode and a 1024-byte path at +14. Chdir uses +8. Fileport names are unsigned, descriptor operands signed. Unknown kinds, short blocks and unterminated names stop explicitly. A nonempty block with no pointer returns EFAULT. Existing executable, vector, port and attribute checks precede this action interpreter. The executable itself is still looked up before actions. |
| `_spawn_request`, `check_file_actions` and `apply_file_actions` | Both passes call `wsl/arm64_spawn_actions.py`, `perform` → `Actions.run` → `step`. Each pass has its own table, fd flags, created-name map, keep set and guest cwd. Operations stop at the first error. Checking does no target open, create, truncate, seek, reference replacement or descriptor release. The lookup error scratch field is restored. Normal view lookup caches may warm. |
| `reference/mach-excerpts.txt`, `working_directory`, `host_path`, `link_at`, `writable_host` | Start lazily at the caller's effective **guest** cwd. A relative path without one fails. Empty names fail with ENOENT. Absolute paths reset the base. Resolve guest links component by component before processing dot-dot, following absolute links from guest root. Check directory components and the final guest lookup. Some admitted bundle roots lack visible ancestors. No host cwd, environment substitution, fallback search or Linux chdir. The minimal probe has no guest link API. Production uses the kernel's link view. |
| `wsl/arm64_thread_directories.py`, `current_reference`, `DirectoryReference.path` and `promote_for_exec` | Calling-thread reference wins over process reference. Existing inode lookup can recover a renamed directory under the admitted writable root. With no action change, duplicate the caller's reference. With a successful chdir, install a new reference for the **final** directory. Clear thread references including the current thread and release the old process reference. Updating only the string previously left a higher-priority reference pointing at the old cwd. Detached and unrepresentable renamed directories still stop explicitly. |
| `spawn_child`, `_fork_channels` | Validate in the parent. The real forked child sets up the report pipe, link and identity, then applies actions to its private table before the suspended gate or native-tools path. Closing inherited host handles there leaves the parent descriptors open. File descriptions can still share kernel offsets across a real fork. Existing guest entry position and host buffering semantics remain. The parent registers its child, returns its PID and keeps the original cwd. |
| `_spawn_request` SETEXEC and `commit_exec` | No fork for SETEXEC. After validation and the existing timer restriction, stage opens, install the final references and slots, then change the signal mask. A successful replacement unwinds through ExecRequest. Plain exec still promotes the caller. Commit carries the file table, next descriptor, policies, ports and signal mask and releases CLOEXEC slots by identity. The original CPU retirement and live-reload loop remain in place. |
| `report_and_exit`, `read_child`, `poll_children` and `reap` | The child writes its normal report and exits. Parent EOF yields a provisional guest status for queues, including the existing crash conversion when no code is available. Reap calls real waitpid and retains the existing signal, simulator-error, normal host-exit and exception branches. Trace fields distinguish the report-derived guest wait word from the raw host wait word. A wait observation alone is insufficient to infer the guest exit code. |

### Descriptors, unsupported cases and races

- Descriptor operands must lie in [0, descriptor_limit). Close, inherit and dup sources must be present at that point. Invalid operands return 9, invalid fileports 22 and guarded explicit operations 1. Guards are treated conservatively. This is an emulator contract assumption, without full XNU guard exception delivery. A forked spawn removes clofork, confined and kqueue entries before interpreting actions. SETEXEC keeps the same task.
- A dup or fileport aliases the exact open entry. The last slot releases its handle and held directory unless a live fileport still owns it. Fileport rights themselves follow the existing kernel's lifetime. Newly opened entries discarded by later actions or application errors are released. Replacement can use a valid target even at the guest descriptor limit. The private OpenView exposes staged entries and a target slot to the supplied MachVM writable-open and PTY implementations. Validate that interface against the compiled laptop kernel.
- Same-FD dup and inherit keep the slot and clear its close-on-exec bit. Explicit open and dup destinations are treated as named survivors. CLOEXEC_DEFAULT discards unnamed table slots. CLOEXEC is tracked per descriptor so setting it on one alias does not close a sibling. The underlying kernel still stores clofork on entries. Fully independent per-alias clofork changes outside spawn are beyond this patch.
- Absent 1 and 2 represent guest capture, never host stdout/stderr. Captured same-FD dup and inherit work. Duplicating implicit capture to another number returns Darwin ENOTSUP (45). Explicitly leaving 0, 1 or 2 closed also returns 45, since attach_world restores absent stdin and absent outputs become captured. Closing then replacing a standard fd is supported. Existing default captures and stdin initialization remain. A pipe or terminal in a real entry can be duplicated. Guest null/console and owned slave handling follow existing adapters.
- For ordinary files the model accepts access modes 0–2, append, nofollow, create, truncate, exclusive, CLOEXEC and CLOFORK. Unsupported extra flags or nonregular special files return 45 outside the device handlers. Missing entries, nondirectories, loops, exclusive conflicts, directory writes and outside-writable-view writes use 2, 20, 62, 17, 21 and 30 respectively. Loader-specific unsupported layouts still raise by name. Host syscall errors use the kernel's errno translation.
- **Create then read** was a separate preflight problem. The old check queried the unchanged namespace for both opens. Validation now stores a hypothetical regular file keyed by resolved guest path. A second read sees the same name, a subsequent chdir returns 20, and another exclusive create returns 17. Application runs the actual writable open then the actual read open. The Linux fixture writes through the first handle and reads through the second. This assumes the writable home is visible in the guest read view. Alternate mount aliases, case folding and hard-link equivalence between distinct guest spellings are not inferred.
- Validation is a snapshot. Creation permission, FD pressure, device loss, concurrent rename, link substitution and races between check and actual open can still fail. In particular, the writable helper uses a host pathname with a no-follow leaf and cannot pin the full parent walk. The guest roots must remain trusted. SETEXEC stages descriptors and cwd, but a successful create or truncate during **application** cannot be rolled back after a later OS failure. After fork, a race can appear as a child error report instead of a synchronous spawn errno. No parent/child commit handshake was added. Arbitrary failures during final publication or close are not transactional.

## Offline verification

Linux x86-64, Python 3.12.16, standard library. Run from a folder containing the original archive and patch. The four regression assertions also run against the original by extracting only their new test file first.

```sh
set -eu
patchfile="$PWD/Lumenwing-Spawn-Audit.patch"
work=$(mktemp -d)
unzip -q Lumenwing-Cloud-Spawn-Audit.zip -d "$work"
cd "$work"
python3 -B probe.py
git apply --check "$patchfile"
git apply --include=tests/spawn-audit/test_probe.py "$patchfile"
if python3 -B tests/spawn-audit/test_probe.py; then exit 1; fi
git apply -R --include=tests/spawn-audit/test_probe.py "$patchfile"
git apply "$patchfile"
python3 -B probe.py
python3 -I -B -Werror::ResourceWarning -m unittest discover -s tests/spawn-audit -v
python3 -B tests/spawn-audit/differential.py --seed 173091 --count 50000
python3 -I -B tools/spawn-audit/analyze.py reference/observations.json
python3 -I -B tools/spawn-audit/bench.py
```

The following results came from clean extractions.

| Check | Result |
|---|---|
| Original four regression assertions | 4 failures, exactly the mismatches above |
| Patched probe | 0/0, 2/2, 0/0, 9/9 observed/expected |
| Offline unit and integration suite | 24 tests passed |
| Differential seed 173091 | 50000 sequences passed. 14941 successes, 3505 EPERM, 7783 ENOENT, 17283 EBADF, 1824 ENOTDIR, 3236 EINVAL, 1428 ENOTSUP |
| Mutation and cleanup | Wrong-cwd mutant rejected and minimized to two actions. FD delta zero across the generated run and 100 repeated application failures. |
| Real Linux child | Pipe report code 7, guest and host wait words 1792 with tracing enabled. Parent receives the same status with tracing disabled and simulated ENOSPC. |
| Data not available | Full MachVM, Apple frameworks, compiler harness, LLDB, real DTServiceHub launches and live user-visible outcomes |

The oracle is a separate fixed slot array with symbolic identities and a bounded guest tree. It checks first errno, successful cwd, named survivors, identity groups, flags and unchanged parent state. It includes full tables, repeated replacements, renames, two guest thread records, successful chains and randomized failures. A failing seed prints the index and a deletion-minimal action list. Writes, guest links, PTYs, guarded entries, descriptor flags, real pipe EOF, partial trace lines, concurrent writes, resets and report handling also have dedicated tests. The shell command runs the differential driver with assertions enabled.

The fixtures use the supplied MachVM method bodies with the missing property decorator restored, real DirectoryReference, actual Linux temporary files, pipe, PTY, Unix sockets and fork. Test doubles cover absent kernel/CPU, task links, runner, HostPipeEnd and tool adapters. The integrated fork enters the production launcher after binary decoding. The measured action decoder is tested separately. No external child program is run. Fork fixtures have alarms, bounded waits and cleanup.

### Measured preflight cost

Nearest-rank p50/p95 in microseconds for elapsed and process CPU. One warm-up and 100 timed calls per cell, seed 173091, repeated mixed inherit/dup/chdir/read-open actions. On includes one real decision serialization and local append. Trace B is total bytes for timed decisions only, excluding root, warm-up and separate allocation trials. Lost is missing or malformed timed decisions. Peak B is the maximum Python tracemalloc peak over five separate calls. It is neither RSS nor a whole-launch memory measurement.

| Actions | Trace | Wall µs | CPU µs | Peak B | Trace B | Lost |
|---|---|---|---|---|---|---|
| 0 | off | 2.53/3.85 | 2.16/3.35 | 1152 | 0 | - |
| 0 | on | 30.31/57.73 | 29.89/57.26 | 7670 | 57979 | 0 |
| 1 | off | 34.93/74.40 | 34.55/73.82 | 3010 | 0 | - |
| 1 | on | 74.84/126.05 | 74.34/125.58 | 7670 | 59091 | 0 |
| 8 | off | 105.94/183.99 | 105.43/183.30 | 3053 | 0 | - |
| 8 | on | 150.49/212.05 | 149.99/210.64 | 7670 | 59139 | 0 |
| 64 | off | 1151.77/1530.05 | 1151.10/1529.36 | 3277 | 0 | - |
| 64 | on | 1226.72/1566.22 | 1226.11/1565.59 | 7670 | 59917 | 0 |
| 512 | off | 10638.63/12138.48 | 10637.44/12137.69 | 3277 | 0 | - |
| 512 | on | 11013.19/11871.13 | 11012.66/11870.41 | 7758 | 60705 | 0 |

Tracing costs time and allocation even for an empty list. The benchmark excludes fork, image loading and guest execution. Filesystem state, scheduling and timer overhead affect these results. No runtime speedup or guaranteed delivery follows from the single-writer measurements.

## Bounded diagnostics for a separate PC run

Diagnostics are disabled unless `LUMENWING_SPAWN_AUDIT_DIR` names an existing absolute private directory. Create a new empty local folder outside the guest roots, owned by the runner, for each run. Keep trace collection separate from timing comparisons.

```sh
audit=$(mktemp -d)
chmod 700 "$audit"
export LUMENWING_SPAWN_AUDIT_DIR="$audit"
# Run the existing laptop launcher with its usual arguments and options.
python3 -I -B tools/spawn-audit/analyze.py "$audit"
unset LUMENWING_SPAWN_AUDIT_DIR
```

`wsl/arm64_spawn_trace.py` accepts only fixed phases, generated random IDs, writer PID and birth ticks, monotonic relative timestamps, bounded integers, counts and coarse classes. It records no path, command line, environment string, parent message, raw error text, address, guest token or content. It does not sanitize existing private runner reports. Keep those local and leave legacy raw dump options off. The trace uses a private regular file, no-follow opens, ownership and link checks, nonblocking exclusive flock, one append per record, 1536 bytes per event and an 8 MiB file cap. No background writer, network or persistent open descriptor. Only the first 512 actions are counted by kind and numerical FD class. Total count is separate. Parent correlation storage is capped at 4096 outstanding children. Contention, short writes, a missing directory, bad options, quota, cap or crash can drop records. Local filesystem calls can still add latency. Recording failures do not choose the guest outcome.

- `clock` is a fresh process-tree domain. `task` is allocated before fork, `parent` and `source` identify the launching task and its image. Independent events have unique IDs. Each completed exec changes `image` and increments generation. A SETEXEC attempt stays on the task. The parent observes through its original ticket, so its late EOF and wait records may have generation zero. Group them by clock and task. Never merge by PID or compare timestamps across domains.
- `decision` describes decoded file-action preflight or plain fork. Failures before action processing, including executable lookup, may leave no decision. `forked` is a parent observation, `start` is in the child. `applied` gives errno and the latest attempted cwd transition where applicable. `exec` means commit completed, with no assertion of image readiness. Suspended entry and continuation give `gate` and `resume`. `terminate` denotes the guest kill path reaching default termination. `exit` precedes reporting and `report` follows the pipe attempt. `eof` and `wait` come from the parent. Neither an absent report nor an absent wait implies success.
- To identify the helper locally, use a child start or exec record's **writer** PID and birth ticks. Match the PID and the start component of identity in the same boot's existing `.guest-tasks` registry, checking the boot identity locally as in `arm64_guest_processes.host_identity`. Check the registered executable locally via the existing executable registry for that same lifetime. Capture the match while live if the registry is recycled. Parent observations carry the parent's writer identity. If unsure, leave the task unclassified. Retain only the generated task/image references for comparison. Do not export registry contents or names.
- The analyzer groups by clock and task, sorts timestamps, deduplicates event IDs, excludes conflicts and counts malformed lines. It exposes parent and image links, observed decisions, starts, missing parents, error classes, status and wait words. A report can bound a missing exit, marked separately. Only complete nonnegative intervals contribute to overlap and duration. Missing starts, ends and ambiguous statuses remain unknown. Intervals are half-open. A launch decision alone does not count as a running child.

## Independent DTServiceHub evidence

The supplied samples contain no lineage identifiers. Session indices are local. The intervals below use relative registry and report **file mtimes**. They cannot measure CPU, exact lifetime or simultaneous running tasks. The observed overlap is the largest number of complete proxy windows overlapping in that session. The analyzer counts a null exit separately even if there is a report.

| Sample | Registrations | Exit 1 | Unknown exit | Error present | Registry gap ms p50/p95 | Registry to report ms p50/p95 | Peak proxy windows |
|---|---|---|---|---|---|---|---|
| run-then-test | 54 | 53 | 1 | 1 | 3383/73171 | 2324/4330 | 1 |
| fresh-test-sample | 10 | 10 | 0 | 0 | 3826/4801 | 2684/3320 | 1 |

All records have reports. Neither sample shows captured stdout or stderr. The first session's index 53 has an error and a null exit, with a 238031 ms proxy interval. Its tail differs. Keep it separate from the 53 ordinary status-1 reports. The first session has a maximum registration gap of 708719 ms, so a uniform retry period is unsupported.

All 53 and all 10 status-1 reports respectively include a BSD 202 result of 2 in the tail. The supplied MachVM sysctl excerpt treats MIB [0,3] as name-to-OID and deliberately answers ENOENT for some absent features. The actual query name is unknown and the tail format does not identify the MIB for every call. A normal capability check and a fatal missing capability remain compatible with this evidence.

### Ranked experiments, in order of diagnostic value

1. **Post-exec early exit and caller relaunch.** Check whether each next decision comes from the same parent image after an exit or wait, or from unrelated callers. Compare launch counts, gate state, exec completion, report status and actual waits with a healthy helper under the same parent. An actual guest return of 1 is different from a lost report or an emulator stop. The original samples cannot establish a retry policy.
2. **Launch context or missing inherited state.** Compare action classes, descriptor classes, cwd result, environment and argument counts, ports and gate behavior with a healthy invocation. Check bootstrap availability locally without recording names. Reproduce a demonstrated mismatch in a minimal guest test. Only a controlled change that also changes the outcome could implicate the action defects.
3. **Normal or required capability lookup.** Check locally whether healthy controls also see the same result near exit. Observe the caller's subsequent control flow and whether it falls back, using a local debugger and a coarse category only. Do not log raw names, force a successful reply or infer a service protocol.
4. **Termination, reporting or resource delay.** For the long null-exit case compare gate, termination, guest error, report delivery, EOF, host wait and pressure timeline. A signal, host stop or missing record would require separate follow-up. No host wait, live pressure or termination data is supplied here.

## Laptop-only acceptance and rollback

The guest tests below were **not executed**. Use an isolated build of the full kernel with the Apple compiler harness and its normal simulator options.

```sh
python3 -B tests/arm64-process-test.py
python3 -B tests/arm64-spawn-test.py
python3 -B tests/arm64-spawn-actions-test.py
LUMENWING_THREAD_DIRECTORIES=1 python3 -B tests/arm64-spawn-actions-test.py
```

1. Run the existing process and spawn suites and new ordered, invalid-target, missing-name and SETEXEC guests. Check actual errno, no child on preflight error, child reads, wait words, parent cwd/FD isolation, same-FD behavior, fileport, pipe EOF, PTY redirection, suspended debug launch, kill, fork and live reload. Include directory references on and off. Verify the private writable-open adapter with the real compiled kernel.
2. Replay Hello Run and Test on original and patched builds with the same kernel options, compiler modules, initial home, project, inputs, timing, cache policy, cgroup and CPU affinity. Match debugger breakpoint line and state, step, program exit and actual XCTest counts. Repeat without tracing for timing. Check Xcode Git status and a real Git service operation, then SwiftPM package manifest evaluation and dependency loading.
3. Separately repeat with a new private trace folder per run. Count actual DTServiceHub registrations, identify matched tasks locally, distinguish rejection, commit, resume, guest exit, reporter and wait. Compare healthy launches with equivalent inputs. Record missing observations and failed trials. A reduction in launch count alone is not acceptance.
4. Unset `LUMENWING_SPAWN_AUDIT_DIR` and restart the process tree to stop collection. For code rollback use the previous isolated build, or check and reverse this patch in a clean checkout with `git apply -R --check` then `git apply -R` using the same patch file. Rebuild any compiled modules and rerun the baseline. Do not hot-swap a running backend during comparison.
