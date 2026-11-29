# Tools

These are the scripts I used to launch, capture and measure the live Xcode runs reported in the main README. They are copied as they were used, so they still point at the folders of my machine (`/mnt/c/Users/...`, `/root/macrun-tools/...`, `/root/macrun-prof/...`). Read each one and change the paths at the top before you run it.

## live/

Windows launchers and the WSL side of a live run.

| Script | What it does |
|---|---|
| `start-labelled-native-live.ps1` | Starts one live run: the Windows Metal server and window, then Xcode and the renderer in WSL. Switches pick the CPU backend (`-SourceDynarmic`, `-RenderDynarmic`), presentation (`-DirectWindow`, `-GpuPresentation`, `-AsyncPresent`) and optional fast paths (`-NativeTLV`). Extra `LUMENWING_*` flags go in `LUMENWING_TEST_EXTRA`, comma separated. |
| `start-native-metal-server.ps1` | Starts the Windows Metal to Vulkan server for a session. |
| `launch-labelled-live.py` | WSL side: runs Xcode, the input relay, the renderer and the scripted scroll, and writes the run folder. |
| `render-native-window-live.py`, `run-render.py`, `launch-native-window-server.py`, `probe-native-endpoint.py` | Renderer runner and endpoint helpers used by the launcher. |
| `run-native-case.ps1`, `compare-native-dynarmic-replays.ps1` | Replays a saved case through the renderer and compares Unicorn against Dynarmic. |
| `capture-profiled-source.py`, `profile-source-active.py` | Source capture with profiling. |
| `analyze-labelled-live.py`, `summ.py` | Turn a run's presentation log into frame counts, distinct frames and intervals. |

## scroll/

`capture-xcode-scroll.py` drives Xcode to the agreement window and captures its commits, `resume-scroll.py` sends the scripted scroll, `render-fixed-scroll.py` renders a fixed capture.

## dyn/

Measurement helpers from the Dynarmic work.

| Script | What it does |
|---|---|
| `suite.sh` | Runs every `tests/arm64*.py` against one CPU library and records the results. |
| `ab-replay.sh`, `source-ab.sh`, `source-metrics.py` | A/B comparisons of saved replays and source-only runs. |
| `live-summary.sh` | Waits for a live run to finish and prints delivery numbers. |
| `cpf.sh`, `cpfan.py` | CPU time per window commit. |
| `srcwin.py`, `dumps.sh`, `latency.py` | Per-window profile, thread dumps and input latency. |
