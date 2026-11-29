# Native Core Animation companion

`arm64_ca_follow.py` watches an existing Xcode producer and starts
`arm64_ca_companion.py` for its captured commits. It never starts, resumes,
signals, or sends input to Xcode. The companion is a separate ARM64 guest.
Original Apple CARenderServer, CmdStreamMsg, and CARenderOGLRender apply and
render the messages. The host transports messages and copies resulting BGRA.
The Python decoder locates portal context references; it does not render them.

Run as WSL root with the existing runtime dependencies and original cache:

```bash
PYTHONPATH=/root/macrun-tools/arm64-deps PYTHONDONTWRITEBYTECODE=1 \
python3 wsl/arm64_ca_follow.py --live-root /path/to/claude-2/live \
  --out /path/to/own-follow --wall-seconds 28800
```

Use the project's guarded queue and memory/concurrency rules. Discovery
requires an active Xcode command, matching run/progress PID, and capture
marker. Frozen checkpoint keepers are excluded. Output ownership is locked.
The lightweight follower waits for an actual captured source prefix before
allocating a native companion. Optional `OUT/peer-clients.json` lists current
peer PIDs with exact `required_args` arrays. While two listed peers are alive,
it gracefully drains only its own child and waits; it resumes automatically
when a slot is free. This is an explicit snapshot of coordinated peers, not
a global scheduler. Keep it current if other workers launch replacements.
`status.json` gives actual source and companion PIDs, pause state, and the
per-source directory. Existing old frames are not evidence of a live source.

The viewer reads `OUT/frames`, initially **without** `--send-clicks` or
`--send-keys`. Only the user may accept the Xcode agreement. Do not enable
input until native controls, source liveness, and coordinate alignment are
verified. A frame's source token is stable guest-task identity; source epoch
is the actual producer host PID. Input to Xcode requires both to match.
Neither field replaces an Apple identity or constitutes authentication.
When eventually ready, `--input-directory` names the exact source runtime's
`LUMENWING_INPUT_DIR` on Windows. It does not enable input. Frame storage and
source input can be separate; the companion never polls or consumes input.
The source owner must configure its own input mailbox; an existing source
without LUMENWING_INPUT_DIR cannot receive viewer input simply by enabling flags.

Capture manifests preserve exact descriptor order, canonical filenames,
sizes, and hashes. `capture-format.json` publishes the producer epoch and
accepted prefix length so checkpoint rollback cannot expose stale future
commits. Legacy captures remain readable; their epoch is unverified and
they do not qualify for Xcode input. Source files are never rewritten.
The companion relocates context headers and explicitly decoded portal
references only in its own guest message copy.

Native context state persists across commits. Two native render passes
attach portal sources. `--behind-grey` creates a real CALayer on a separate
native context behind the source; this configured backing is disclosed and
is not an original source commit. CARenderShow records actual root bounds
and missing portal sources. WindowServer shape and native root dimensions
remain separate; no automatic click offset is inferred from their difference.

Frames are commit-triggered. Autonomous server animations are not yet
driven. The CPU renderer has native glass/backdrop limitations. Successful
transport is not proof of complete control fidelity or interactivity.
Receipts, native tree dumps, source/driver hashes, and traces are local.
No Apple binary modifications, host-painted UI, or fabricated vblank.

Own control files:

- `OUT/stop`: stop the follower and its companion gracefully.
- `OUT/restart`: restart its companion from the latest discovered producer.
- `OUT/retry`: retry a blocked companion after a fix; no blind retry loop.
- `COMPANION_OUT/stop-request`: end only that native companion after its
  current commit. Exit 42 means companion completion, not Xcode completion.

These files are unrelated to Xcode's go/reload/checkpoint controls.
After 45 seconds the follower may terminate only its own stuck child.
Never terminate an unrelated producer or frozen checkpoint keeper.

Tests: `arm64-ca-capture-test.py`, `arm64-ca-commit-feed-test.py`,
`arm64-ca-relocation-test.py`, `arm64-ca-follow-test.py`,
`arm64-window-input-test.py`. `arm64-ca-companion-test.py` additionally
executes original Apple encoding/rendering for an own red/blue/red CALayer
fixture: no window, no Xcode, no input. It checks changed native pixels and
source identity propagation. Read the shared FIXES-LOG before guest runs.
