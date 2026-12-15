# Local Git under Lumenwing (Xcode 27.2 guest tools), 2026-12-12

## How to run

```
# WSL, root, from the repository root. The kernel patch is already integrated.
python3 tools/source-control/validate_git.py --keep-going          # 46 guest git steps + host checks, ~3 min, one CPU, one guest at a time
PYTHONPATH=wsl:/root/macrun-tools/arm64-deps python3 tests/arm64-source-control-test.py
LUMENWING_SCM_E2E=1 ... tests/arm64-source-control-test.py EndToEnd   # runs the validator
```

Each validation makes a new run root `/root/macrun-prof/scm-validate-<date>-<time>-*` holding the disposable guest home, the host
reference tree, one run folder per step, `results.json` and `summary.md`. The repository uses a fixture identity in its own
`.git/config`. `GIT_CONFIG_NOSYSTEM=1` is set, and `GIT_CONFIG_GLOBAL` names a file that never exists. Every remote is a local path.
Commit dates are fixed, so the guest's commit IDs must equal the host git's for the same steps.

## Command-line Git (Xcode's /Applications/Xcode.app/Contents/Developer/usr/bin/git, "Apple Git")

All 46 steps pass, and so do the host checks (host `git fsck --full --strict` and identical history for ScmSample, ScmClone and ScmClonePack).
Evidence: `/root/macrun-prof/scm-validate-20261212-161845-4sn6cu79/` (results.json, summary.md).

The steps cover:
- init, config, status (untracked, staged, modified, conflicted, clean), add, diff (worktree, cached, between branches)
- commits, branch create/list, switch/checkout, a merge (ort), log --graph, blame --porcelain
- a deliberate conflict (CONFLICT, ls-files -u, checkout --theirs, add, merge commit), show, fsck
- local clone (hard links) and `clone --no-local` (upload-pack, index-pack, maintenance children)

Earlier passes and what each one found:

| Run root (`/root/macrun-prof/…`) | Result | Found |
|---|---|---|
| scm-validate-20261212-154641-hi1c9ic0 | 21/46 | `__pthread_canceled` (333); relative mkdir; F_GETPATH kept `/var` (init wrote `core.worktree`) |
| scm-validate-20261212-155343-9pveetgn | 21/46 | every fork site: no guest fork(2), no libdyld fork hooks |
| scm-validate-20261212-160158-9vtct0gn | 39/46 | clone runs `git-upload-pack '…'` through macOS `/bin/sh` (now given via `--bin-root`) |
| scm-validate-20261212-160548-p6fv229x | 41/46 | setitimer (git's progress meter); fork while a thread is alive (sideband demux) |

## Integrated kernel changes

- `__pthread_canceled` (333), per thread.
- mkdir and symlink with a relative path.
- F_GETPATH names the file without symbolic links, as `vn_getpath` does (`guest_realpath`).
- Guest **fork(2)**: the host forks too, so the child gets a copy-on-write copy of memory.
  - The child keeps only the calling thread, gets a fresh port namespace with its bootstrap port carried over, and has no per-process kernel queues, timers or pending signals.
  - libdyld's six fork hooks are added to the bridge.
- **setitimer/getitimer** (ITIMER_REAL), and **BSD signal delivery** (new `wsl/arm64_signals.py`).
  - Delivery uses the real `sendsig` frame, through libsystem's `_sigtramp`, and sigreturn for UC_TRAD and UC_FLAVOR.
  - A signal is delivered on a return from a kernel call.
- A no-follow path check with `..` in it, which Xcode's Git service makes for its own git.

## Xcode Source Control services

**December 13 update.** A fresh Xcode session resolved the local ScmDep package at version 1.0.0, checked it out at the expected revision and built ScmApp. Both command-line providers also resolved the local dependency. The December 12 failures below record earlier runs. See the [remaining checks](testing-status.md).

Installed (DVTSourceControl):
- `com.apple.dt.Xcode.sourcecontrol.Git`
- `com.apple.dt.Xcode.sourcecontrol.SSHHelper`
- `com.apple.dt.Xcode.sourcecontrol.WorkingCopyScanner`
- `com.apple.dt.Xcode.sourcecontrol.AuthenticationAgent`

Plus the XCSourceControl hosting extensions. The full list is in each `results.json`.

Entry point exercised: `xcodebuild -project ScmApp.xcodeproj -resolvePackageDependencies -scmProvider xcode`. The fixture is
`fixture/ScmApp`, whose package dependency is `file:///var/root/dev/ScmDep` (local, no network). The trial is in
`/root/macrun-prof/scm-svc-trial-ajvM/`:

- `run-xcode`: a folder with only Package.swift was rejected ("does not contain an Xcode project, workspace or package"). Not followed up; the project form is used instead.
- `run-xcode2`: the real Git service was launched and stopped at the `..` no-follow check (fixed).
- `run-xcode3`: the service is launched, receives the request, runs git once in the project folder (exit 0), replies and exits. This happened twice.
  - No mirror is created under `SPM-xcode/repositories`.
  - xcodebuild's own `git -C repositories/ScmDep-b44b1689` then fails with ENOENT (exit 128), and xcodebuild waits idle until the budget ends.
  - **Open:** the content of the service's 92-byte reply has not been decoded yet.
- `-scmProvider system` (xcodebuild cloning with the git CLI): stopped by the host for low memory. No result.

## UI follow-up

The navigator showed a repository, its main branch and a modified Swift file. The Integrate menu, commit sheet, gutter change bars, branch changes, merges, conflicts, history, blame and clone window still need live checks.

## Known differences from a Mac

- `core.precomposeunicode` is false here (ext4), where a Mac on APFS gets true.
- Signals are delivered only on a return from a kernel call. Code that makes no kernel call runs on until it makes one, just as a thread holds the CPU until then.
- A signal whose action is the default terminate stops by name. ITIMER_VIRTUAL and ITIMER_PROF stop by name.
