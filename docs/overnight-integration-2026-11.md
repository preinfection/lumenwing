# November 17 overnight integration

Integrated the work started on November 17, 2026 and continued into the early
hours of November 18. All 41 original local branch tips (including `master` and
four branches without commits beyond the baseline) are ancestors of the
integration. The original feature branches remain available.

## Conflict decisions

- Retained c1's later syscall, file, IOKit and dyld fixes while incorporating
  the UI latency changes and translation-cache hooks.
- Combined Objective-C, Swift and CoreDevice thunk registration in one UTF-8
  initializer. Its use remains explicit; this merge does not claim those modules
  prove that Xcode can build or run a project.
- Kept the newer substantive libobjc, OSLog, SoftLinking, MobileGestalt and
  CoreDevice implementations in place of earlier placeholders.
- Kept the newer security implementation and refined audit data.
- Retained both shader fixture inventories: `manifest.json` is the committed
  30-library coverage corpus; `manifest-diverse-27frameworks.json` preserves the
  other inventory.
- Incorporated uncommitted translation-cache and Network changes. The divergent
  uncommitted b1 shader rewrite is preserved under `wsl/air/experimental/`; the
  committed translator remains canonical. Additional distinct uncommitted variants
  are retained under `docs/overnight-source-snapshots/`.
- Preserved the IDE, preferences, IOSurface and xcodebuild prototypes as research
  code. These include placeholders, mock devices and simulated build plans; their
  presence is not evidence of working Xcode IDE integration or successful builds.
- Removed checked-in generated ELF/object files so tests rebuild from source.
- Preserved the truncated libSystem audit export as `.json.incomplete`; it is
  not a valid machine-readable audit and is not used as coverage evidence.

## Installer integration

`apply-darling-additions.sh` retains the existing Darling source additions by
default. Standalone gap additions are explicitly selected as `gap:<component>`
and staged under the additions directory. Host ELF libraries are never copied
over installed Darling Mach-O frameworks. `--no-build` also skips these Makefiles.
The regression harness checks both behaviors against disposable directories.

## Validation

Validation results and any limitations are recorded in the delivered merge report.
Useful commands:

```text
node tests/run.mjs unit
make -C wsl/gap-stubs/Network test
```

The C/Objective-C additions were built and exercised in a disposable Linux copy.
All 23 components compiled, and their harnesses passed (including the added
Network lifecycle regression). The Windows unit run passed 44 checks. The
emulator, runtime-thunk, translation-cache, shader and Metal suites passed.
Eight prototype pytest cases also passed with the dependency from
`wsl/requirements-test.txt` installed into an isolated test directory.

The translation-cache regression now asserts unchanged fixture cache bytes and
warm loads for both fixture UUIDs. It permits newly discovered system-library
startup blocks only when their saved-file owner is the Darwin shared cache;
randomized allocator startup does not invalidate the fixture-cache invariant.

These checks do not constitute an end-to-end Xcode project open/build test.
The original branches and dirty worktrees were backed up before integration.
The baseline is also retained as `backup/master-before-nov17-integration`.

## Original branch tips

| Branch | Original commit |
| --- | --- |
| `analysis/darling-gap-2026-11` | `2999f77f0f29970087dbcefbf0271843ea041af5` |
| `analysis/gap-status-tracker-2026-11` | `13e4cbf2c5ef7fa411aeaee69b96822606607f65` |
| `feat/b1-swift-metal-mega-2026-11` | `58a183ee6373344336f4b97c4f16da6ef883a010` |
| `feat/b1-swift-metal-mega-work` | `25de7e7651b46aff461523e8d9d137173ea0bb34` |
| `feat/c1-workspace-window-2026-11` | `2a572e5ddfa2cbd0498578f9caa66bc9c983dc3d` |
| `feat/codesign-xcodebuild-2026-11` | `e87f0c5cd2180b056d5340b52251b1d2a000a2ab` |
| `feat/codesign-xcodebuild-clean-2026-11` | `ec81548dcdd79981b77daed958a86ff075dca121` |
| `feat/coredevice-shim-2026-11` | `14a11724d87d714a06d9c876513a64b2e20d2766` |
| `feat/dvt-and-appkit-event-2026-11` | `fc677936d4ccb25a5c246ab9f5db0218bd48629b` |
| `feat/gap-accelerate-2026-11` | `4c09950c793a1e99072e4d6313995677d00aca59` |
| `feat/gap-applicationservices-2026-11` | `10a354128e4af59fb493fd66440d569b167f231a` |
| `feat/gap-audiotoolbox-2026-11` | `2ceeb03605efe7b9637e42523d31ebf706501438` |
| `feat/gap-corefoundation-2026-11` | `5061e60c8021a0c1fb5f05ba489cdb90184b2032` |
| `feat/gap-coregraphics-2026-11` | `4db061fa7daab479556f9b19e393dbe249bae680` |
| `feat/gap-coremedia-2026-11` | `dba305feee8668ac89702f5ad0d36f35c026ab4d` |
| `feat/gap-coretext-2026-11` | `a21c90a93b1fc055699853af6d4e5eaad9d8ba1b` |
| `feat/gap-corevideo-2026-11` | `bf620fe0aaadb3b355e613dbf2de647da3aa8f93` |
| `feat/gap-data-media-trinity-2026-11` | `da924fdb0bb61c6c524dff3d07d6f04e2e99210f` |
| `feat/gap-imageio-2026-11` | `c3aab03024c251fd9d9218867f2d5dccd97e08b1` |
| `feat/gap-libobjc-2026-11` | `78fd8a70c9ba25cda14aca8d4f71ed3196f01d2d` |
| `feat/gap-libswiftcore-2026-11` | `4d4ab41cc9b882e1a036228cfb47df7909c20e13` |
| `feat/gap-libswiftdarwin-and-audit-deepen-2026-11` | `f271e7d5c9ed3bf9283a197e4636049992695b66` |
| `feat/gap-libsystem-2026-11` | `948c4041e83e165b6cd51043f8098e990a5ffc2c` |
| `feat/gap-metal-2026-11` | `fc677936d4ccb25a5c246ab9f5db0218bd48629b` |
| `feat/gap-network-2026-11` | `d9695c17649b07d9a63aebe944806fa632889dcc` |
| `feat/gap-quartzcore-2026-11` | `8ce413d38af79268227dc5cb290088bd7cedefb7` |
| `feat/gap-security-trinity-2026-11` | `6e551ed7f7f80f1f511e68140ac7394bdf937b58` |
| `feat/gap-tier2-c5-2026-11` | `3795a70ca7a230992cb5683c156787e83964790b` |
| `feat/ide-shim-trinity-2026-11` | `0a30587722a403ad1ede2d8b710eb567e14fff3e` |
| `feat/integrate-gap-stubs-2026-11` | `a5ff2e0772d6fb426a3624ef041d87f5a242141a` |
| `feat/metal-shim-2026-11` | `2478bd2060bb2c1a3394764b4f5185dc1a255e17` |
| `feat/metal-shim-phase2-2026-11` | `88477268b4ab3b85aa0f7498c3c882dce691af07` |
| `feat/preferences-iosurface-2026-11` | `fc677936d4ccb25a5c246ab9f5db0218bd48629b` |
| `feat/sim-and-device-2026-11` | `fc677936d4ccb25a5c246ab9f5db0218bd48629b` |
| `master` | `fc677936d4ccb25a5c246ab9f5db0218bd48629b` |
| `perf/objc-thunks-2026-11` | `3b30cf419ba425ccd45ced26aacb117400b5bcb9` |
| `perf/swift-shim-2026-11` | `adc8a0bfe7b3edb6ab7b4d707175eb557eb01695` |
| `perf/translation-cache-2026-11` | `63b1d087def5fe423441fc0aa7dc6ee547413d95` |
| `perf/ui-latency-2026-11` | `e0a7485ca31a777fd13a6b227337d53993e4e0f1` |
| `perf/unicorn-vm-churn-2026-11` | `19c63b8d42df4e51456f6f742af4cc3067d1f7d5` |
| `spike/dynarmic-2026-11` | `036e7a15977835487367977581b95a3d53728195` |
