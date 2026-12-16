# Native launcher integration

Run `node launcher/backend/stdio.mjs` once per launcher as a hidden child process with piped standard input and output. Resolve the script from the checkout or installed application folder. Keep the process alive while the UI is open. No Electron dependencies. Requires Node 22 or newer, x64 Windows, and the WSL runtime. Keep one controlling client per profile.

Use UTF-8 JSON, one object per line. Request state after starting. Replies and events can interleave. Match replies by integer id. Closing stdin detaches the backend and leaves the Xcode session intact. Reconnect using the same profile.

```json
{"id":1,"method":"state"}
{"id":2,"method":"setup.run"}
{"id":3,"method":"setup.xip","args":{"path":"E:\\Xcode_27.2.xip"}}
{"id":4,"method":"license.text"}
{"id":5,"method":"license.accept"}
{"id":6,"method":"xcode.launch"}
{"id":7,"method":"xcode.show"}
{"id":8,"method":"projects.add","args":{"path":"D:\\Hello\\Hello.xcodeproj"}}
{"id":9,"method":"xcode.launch","args":{"project":"D:\\Hello\\Hello.xcodeproj"}}
{"id":10,"method":"settings.set","args":{"appearance":"dark","memoryGB":8,"minutes":60}}
{"id":11,"method":"xcode.verify"}
{"id":12,"method":"runs.log","args":{"id":"lw-..."}}
{"id":13,"method":"xcode.stop"}
```

These examples are separate actions. Never auto-accept a licence. Show the full text, wait for user consent, then send `license.accept`. Ask users to save work before stopping the process. The launcher works on a session copy of a project. To start another project, stop the existing session first.

Replies contain `id` and either `value` or `error`. Events contain `event` and `data`. The `state` event carries the same object as the state call. The Set Up action can build the two local Python helpers and install the bundled native files after the WSL tools are ready. After Xcode staging, if all macOS destinations are absent, it fetches the three pinned macOS image ranges from Apple. The system step reports byte counts during transfer and stays below 100% until staging finishes. Cancel keeps partial downloads. Licence acceptance remains manual. Read `ready`, `setup.steps[]` (id, status, progress, note, error), `xcode.status` (stopped, starting, running, stopping, crashed), `xcode.phase`, `xcode.progress` (0–1), `xcode.error`, `xcode.started` (epoch ms), `xcode.run`, `projects`, `runs`, `version`, `settings`, `host` and `storage`. Additional events are `log` (run, lines), `stats` (cpu %, memory and memoryLimit in bytes, threads, fps, latency or null), and `toast` (kind, text).

After saving, call `projects.export` with an optional run id as `id` inside args. The response includes a new ZIP path, file count and byte count. It rejects symlinks and never writes to the original project.

Other methods include `projects.remove` and `runs.remove` (id, history only), `xcode.kill` (force stop), `storage.refresh`, and `setup.cancel`. Use native file pickers in the Rust app. Unsupported cleanup actions return errors and never delete data. Surface setup errors, especially missing WSL/Apple dependencies, to the user. Setup instructions are in SETUP.md.

A cancellation request takes effect after the current setup step finishes. Wait for `setup.running` to become false. Completed steps and previously installed files are kept.

Setup uses pending for upcoming automatic work, needs for user input, blocked for insufficient disk space, running for active work, done for success and failed for real errors. Use note for short guidance. A blocked extraction can be checked again using storage.refresh without starting the installation.

During the macOS network import, setup.transfer carries id, t (epoch milliseconds), done, total (bytes), speed (network bytes per second), eta (seconds) and phase. A single id spans the three images. Update its log row in place once per second and on completion, failure or cancellation. Phases are prepare, cache, download, mount, stage, complete, failed and cancelled. Cached bytes contribute to done only. Speed and ETA are null while unavailable. The checklist stays below 100% until installation finishes.
