import json, statistics, sys
from pathlib import Path
native=Path('/root/macrun-prof')/(sys.argv[1] if len(sys.argv)>1 else 'xcode-labelled-buffered-live-1')
out=Path('/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/outputs')
rows=[json.loads(s) for s in (out/(sys.argv[2] if len(sys.argv)>2 else 'labelled-live-presentation.jsonl')).read_text().splitlines()]
receipts={r['sequence']:r for p in native.glob('frame-*-receipt.json') for r in [json.loads(p.read_text())]}
status=json.loads((native/'status.json').read_text())
source=Path(status['source']).parent
resume=json.loads((source/'second-scroll-receipt.json').read_text())
intervals=[(b['composition_barrier_return_qpc_ns']-a['composition_barrier_return_qpc_ns'])/1e6 for a,b in zip(rows,rows[1:])]
run=0;longest=0
for v in intervals:
    run=run+1 if v<=16.67 else 0;longest=max(longest,run)
evidence=dict(actual_xcode='27.2',source=str(source),source_epoch=status['source_pid'],native_frames=len(receipts),windows_frames=len(rows),distinct_windows_hashes=len({r['sha256'] for r in rows}),all_windows_hashes_match=all(r['sha256']==receipts[r['sequence']]['sha256'] for r in rows),all_source_epochs_verified=all(r['source_epoch_verified'] and receipts[r['sequence']]['source_epoch_verified'] and r['source_epoch']==status['source_pid'] for r in rows),portal_relocation_enabled=status['portal_context_relocation'],retimed_commits=status['retimed_commits'],buffered_viewer_enabled=True,median_windows_interval_ms=statistics.median(intervals),max_windows_interval_ms=max(intervals),intervals_at_most_16_67_ms=sum(v<=16.67 for v in intervals),longest_consecutive_intervals_at_most_16_67_ms=longest,scroll_after_idle=resume,windows_frames_after_resume=sum(r['source_commit']>resume['before'] for r in rows),physical_scanout_verified=False,sustained_60_fps_verified=False,limitations=['Xcode application icon remains absent','Buffered viewer exact pixels and resizing verified separately; no physical scanout or high-speed flash observation','Background build overlapped part of the run; these timings do not isolate an optimization gain'])
trace=json.loads((native/'trace.json').read_text())
evidence['renderer_tcg_pacga_calls']=trace.get('pacgaTCGCalls')
evidence['renderer_memmove']=trace.get('nativeMemmove')
source_trace=json.loads((source/'trace.json').read_text())
evidence['source_tcg_pacga_calls']=source_trace.get('pacgaTCGCalls')
evidence['source_memmove']=source_trace.get('nativeMemmove')
evidence['renderer_tcg_dyld_calls']=trace.get('tcgDyldCalls')
evidence['source_tcg_dyld_calls']=source_trace.get('tcgDyldCalls')
evidence['all_native_frames_presented']=len(rows)==len(receipts) and {r['sequence'] for r in rows}==set(receipts)
for timing_key in ('source_to_publish','stage_to_apply','marker_to_publish'):
    values=[r['timing_ns'][timing_key]/1e6 for r in receipts.values() if r.get('timing_ns',{}).get(timing_key) is not None]
    evidence['median_'+timing_key+'_ms']=statistics.median(values) if values else None
source_wait=native/'native-source-wait.json'
if source_wait.exists():evidence['source_publication_wait']=json.loads(source_wait.read_text())
render_times=[r['timing_ns']['render_to_marker']/1e6 for r in receipts.values() if r.get('timing_ns',{}).get('render_to_marker') is not None]
evidence['median_native_render_ms']=statistics.median(render_times) if render_times else None
if 'batch' in native.name:
    evidence['limitations']=[v for v in evidence['limitations'] if not v.startswith('Background build')]
if native.name=='xcode-dyld-batch-live-1':
    evidence['limitations']+=['Viewer launch inherited hidden-window state; explicitly shown only after native frame 135. Windows timing covers the last 11 frames only and is not a full-run comparison.','A six-second CPU sample overlapped source startup.']
if status.get('renderer')=='native-windows-metal2vulkan':
    evidence['limitations']=[v for v in evidence['limitations'] if not v.startswith('Background build')]
    evidence['limitations']+=['Short CPU profiling overlapped the run; timings do not isolate a single optimization.' if native.name=='xcode-native-windows-live-1'
                             else 'Saved-sequence development runs overlapped source startup; these runs do not isolate an end-to-end speedup.']
    evidence['native_windows_vulkan']=status.get('renderer')=='native-windows-metal2vulkan'
    transport=native/'native-windows-transport.json'
    if transport.exists():evidence['native_windows_transport']=json.loads(transport.read_text())
    evidence['source_incremental_memory_map']=source_trace.get('incrementalMemoryMap')
    evidence['renderer_incremental_memory_map']=trace.get('incrementalMemoryMap')
if native.name in ('xcode-native-source-profile-5','xcode-native-source-map-profile-6'):
    evidence['limitations']=[v for v in evidence['limitations'] if not v.startswith('Saved-sequence development')]
    evidence['limitations']+=['Six seconds of active source scrolling were Python-profiled; short native sampling also ran. These are diagnostic runs, not clean FPS comparisons.']
if native.name=='xcode-native-cpp-live-4':
    evidence['limitations']=[v for v in evidence['limitations'] if not v.startswith('Saved-sequence development')]
    evidence['limitations']+=['Separate live runs have different source scroll/commit sequences; these measurements do not isolate a before/after speedup.']
    evidence['viewer']='C++ Win32 native'
if native.name in ('xcode-native-coordinated-live-7','xcode-native-host-clock-live-8','xcode-native-clock-live-9','xcode-native-host-cache-live-10'):
    evidence['limitations']=[v for v in evidence['limitations'] if not v.startswith('Saved-sequence development')]
    evidence['limitations']+=['Separate live runs have different transactions and are not a controlled before/after comparison.']
    evidence['viewer']='C++ Win32 native'
    evidence['native_display_clock']=source_trace.get('nativeDisplayClock')
    evidence['native_monitor_timing_is_render_fps']=False
if status.get('frame_transport')=='native-windows-direct':
    evidence['viewer']='C++ native window inside Windows GPU server'
    evidence['presentation_pixels_crossed_wsl']=any(r['presentation_pixels_crossed_wsl'] for r in rows)
    evidence['all_presented_frames_source_alive']=all(r['source_alive'] for r in rows)
    evidence['pixel_validation_samples_in_changed_frames']=sum(r['native_presentation']['sampled_pixels_verified'] for r in receipts.values())
    evidence['source_native_scheduling_quantum']=source_trace.get('nativeSchedulingQuantum')
    evidence['limitations']=['Actual workload is Xcode agreement window, not complete IDE; icon presence has not been visually checked for this run.',
        'Different live transactions prevent a controlled before/after performance comparison.',
        'DwmFlush verifies composition delivery, not physical scanout.']
    evidence['native_batched_clear']=status.get('native_batched_clear',False)
    if any(r.get('kind')=='windows-native-vulkan-swapchain-dwm-flush' for r in rows):
        evidence['presentation_backend']='vulkan-swapchain'
        evidence['presentation_image_uploaded_from_cpu']=any(r.get('presentation_image_uploaded_from_cpu',True) for r in rows)
        evidence['independent_presented_image_hash']=False
        evidence['diagnostic_readback_retained']=True
        evidence['all_source_texture_diagnostic_hashes_match']=evidence['all_windows_hashes_match']
        del evidence['all_windows_hashes_match']
        evidence['limitations']+=['Receipt hashes originate from the same source texture diagnostic readback, not independent swapchain-image readback. Standalone GPU clear, vertical-flip and composited-screen checks passed separately.',
            'The first GPU presentation prototype waits for its queue before returning; fully asynchronous presentation and readback removal are not claimed.']
    if native.name=='xcode-native-vulkan-presentation-live-28':
        evidence['application_icon_visually_verified']=True
        evidence['limitations'][0]='Actual workload is Xcode agreement window, not complete IDE; original icon verified in the first source-texture snapshot.'
    if native.name in ('xcode-native-vulkan-buffered-live-29','xcode-native-source-cpu-review-live-32','xcode-native-source-victim-live-33'):
        evidence['limitations']=[v for v in evidence['limitations'] if not v.startswith('The first GPU presentation prototype')]
        evidence['limitations']+=['Presentation uses one semaphore per swapchain image and waits for the GPU transfer fence; source layout, rendering and diagnostic readback remain synchronous.']
    if native.name=='xcode-native-vulkan-buffered-live-29':
        evidence['application_icon_visually_verified']=True
        evidence['limitations'][0]='Actual workload is Xcode agreement window, not complete IDE; original icon verified in first and final source-texture snapshots.'
    if native.name=='xcode-native-source-cpu-review-live-32':
        evidence['source_profiled']=True
        evidence['limitations']+=['Six seconds of source wall-time profiling and a separate six-second CPU sample overlapped active scrolling; this is diagnostic, not a clean performance comparison.']
    if native.name=='xcode-native-shared-icon-live-24':
        evidence['application_icon_visually_verified']=True
        evidence['limitations'][0]='Actual workload is Xcode agreement window, not complete IDE; original app icon verified in first and final actual snapshots.'
        evidence['limitations']+=['Original icon helper paused during one-shot event cleanup after the icon was delivered. No cleanup success is claimed. Standalone sharing checks overlapped source initialization; no CPU profiling or native build overlapped active scrolling.']
    if native.name in ('xcode-native-clean-icon-phase-live-25','xcode-native-immutable-metadata-live-26'):
        evidence['application_icon_visually_verified']=True
        evidence['limitations'][0]='Actual workload is Xcode agreement window, not complete IDE; original app icon verified in first and final actual snapshots.'
        evidence['limitations']+=['Original helper terminal reports show normal idle waits at bounded shutdown, with no unsupported stop. Lightweight render/operation timers were enabled. The next emulator build started after this run ended.']
    if native.name=='xcode-native-lsd-icon-diagnostic-19':
        evidence['limitations']+=['Original LaunchServices daemon paused at unsupported bulk access; resumed after a retry-safe kernel fix. Input relay timed out during the pause and was restarted after source readiness. Child progress observation enabled. This is diagnostic evidence.']
    if native.name=='xcode-native-event-publication-live-20':
        evidence['limitations']+=['A short standalone original-QuartzCore startup probe overlapped source warmup; no CPU profiling overlapped active scrolling.']
    if native.name=='xcode-native-quantum-gradient-live-17':
        evidence['limitations']+=['Input tracing and six seconds of CPU sampling overlapped this diagnostic run; a native build overlapped its later idle period.']
    transport=evidence['native_windows_transport']
    evidence['full_frame_bytes_without_direct_path']=transport['native_window_readbacks']*480*632*4
    evidence['pixel_validation_byte_reduction_fraction']=1-transport['native_pixel_validation_bytes']/evidence['full_frame_bytes_without_direct_path']
    input_log=source/'input/input-log.jsonl'
    if input_log.exists():
        evidence['native_click_deliveries']=[r for line in input_log.read_text().splitlines() for r in [json.loads(line)]
            if r.get('action')=='delivered' and r.get('event') in ('mouse-moved','left-down','left-up')]
(out/(sys.argv[3] if len(sys.argv)>3 else 'labelled-live-evidence.json')).write_text(json.dumps(evidence,indent=2));print(json.dumps(evidence))
