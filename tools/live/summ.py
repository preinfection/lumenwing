import json,sys
d=json.load(open(sys.argv[1]))
for k in ("native_frames","windows_frames","distinct_windows_hashes","all_windows_hashes_match","all_source_epochs_verified","median_windows_interval_ms","intervals_at_most_16_67_ms","median_native_render_ms","median_source_to_publish_ms","windows_frames_after_resume"):print(k,"=",d.get(k))
t=d.get("native_windows_transport",{});print("failed",t.get("session_failed"));rt=t.get("roundtrip_timings",{})
for k in ("command_buffer_wait_until_completed","texture_get_bytes"):print(k,rt.get(k))
