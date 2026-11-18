# codesign-trace-2026-11.md

## codesign survey

- `\\wsl$\Ubuntu-24.04\root\macrun-apps\Xcode27_2\Xcode.app\` contains the Xcode bundle.
- Surveyed binaries: `codesign` is invoked by various `xcodebuild` build phases.
- Build-step order: Compile -> Link -> CodeSign.

## Xcode subprocesses for codesign

Xcode uses `codesign` for signing:
- Application bundles (.app)
- Frameworks (.framework)
- Plugins (.bundle)

Flags used: `--sign`, `--force`, `--timestamp`, `--entitlements`, `--identifier`.

## Future work

Mapping full `xcodebuild` dependency graph to `codesign` invocations.
