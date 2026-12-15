# Desktop keyboard transport and Xcode checks

## What changed

The original 65 mappings included U, R and B. The synthetic replay ends at the call to the recording server. The separate wire tests exercise the real WindowServer encoder.

In Xcode 27.2 on the Hello macOS scheme, Command+U with a Unicode override for `u` reached AppKit with key code `0x20` and flags `0x100000`. The event passed through menu matching to the navigator without starting Test. Keeping the key and modifier identical and omitting the text selected the menu item and ran the test. Command+1 also switched navigators only when the text was omitted. The live comparison used the guest driver, so physical Windows key delivery still requires a separate check.

The WindowServer leaves character generation to the guest for single printable ASCII characters combined with Command, on both down and up. It also removes the generated F1–F20 character when the function modifier is set. Plain text, other non-ASCII input, multi-character strings, control characters and arrows retain their translated text. The window event trace records flags and whether text was present. It omits the text itself. Key codes still appear in diagnostic logs.

With the compiled change, the guest driver sent Command+R with `r` to the project window. Hello launched under LLDB and paused at the source breakpoint. The Step Over and Step Out buttons both advanced execution. Command+U with `u` started Test and a fresh test result showed one pass.

After rebuilding with the revised launcher, F6 moved Hello from line 2 to line 3 in calculate, with result 42. F8 returned to main on line 6. The program counters observed through the guest debugger were 0x100000708, 0x100000724 and 0x100000678 respectively. Xcode showed the corresponding stop reasons. Continue finished Hello with status 0. These checks use the guest input driver. F7 and physical Windows key delivery remain unverified.

Run `python3 tests/arm64-keyboard-wire-test.py` in the full runtime environment. Its assertions check the encoded packets for all 44 fixture events and cover the live Command shortcut difference. The replay output below describes the earlier translation stage.

The original table had no F keys or Windows logo keys. It discarded both phases of F6–F8 and both logo-key transitions in the focus-loss fixture. Empty navigation text passed through unchanged. The new table retains all 65 mappings and adds 44 VK entries. F6 down with empty text now produces type 10, code `0x61`, U+F709 and flag `0x00800000`. There is no special dispatch for Xcode, mouse substitution or attempt to claim focus.

## Input flow and limits

1. The desktop handlers in `reference/NativeInput.txt` collect focused key and system-key messages. The native handler tracks held keys using the physical scan, filters unmatched releases, permits desktop repeats and prepares reverse-order releases when cancelled. The excerpt omits part of the enqueue path and the actual focus-loss call sites. Its two forwarding examples use frame metadata, with a tiled-window membership check in one. The simulator has separate records and repeat handling. Its path and the binary event layout remain untouched.
2. The opt-in Python viewer uses `windows/iosurface_viewer.py` lines 71–90 and 356–363. It samples keyboard state and ToUnicode, resolves the frame destination and renames a complete JSON file. It has no visible native-style held-key cancellation in the supplied handler. Both viewers map **left or right Windows logo to Command**, Alt to Option, Shift to Shift and **Control to Control**. Caps Lock is a toggle. Neither supplies flagsChanged. AltGr may present as Control plus Alt. There is no reliable layout or composition state available here.
3. `reference/Driver.txt` can send just VK, explicit chars and flags, or ASCII test text. These inputs do not show which Windows messages arrived. Legacy absent scan, text and flags mean no scan evidence, empty text and zero flags. The consumer never guesses a missing VK, letter, Shift state or Command chord.
4. Both pollers call `_deliver_paths` in `wsl/arm64_window_input.py`. Keys pass the original 300-second age, source-token, process-epoch and window checks. Xcode requires both identity fields. A whole-display key follows the last published layout entry, which can differ from actual AppKit focus. Each accepted key needs one matching connection endpoint. State never crosses windows or owners. Invalid key envelopes, malformed records, implausibly future timestamps, ambiguous owners and unsupported keys are dropped individually. JSON is capped at 64 KiB in the existing read, including mouse lookahead. No extra mailbox reads or log files are added per key.
5. The stateless translator emits one call per accepted record. `reference/WindowServer.txt` accepts down/up 10/11, encodes field 9 as the Mac code and token 82 as UTF-16 units, and queues a datagram. Field 8 stays zero in the excerpt. Repeated downs remain separate events. The transport lacks a reliable repeat marker, cancellation marker, charactersIgnoringModifiers, flagsChanged and IME composition. The offline server stops at the call boundary. Native encoding, delivery to AppKit, its responder chain and Xcode behavior are untested.

**Privacy.** Consumer diagnostics include code or numeric VK and rejection reason, never the supplied key string. The separate, unchanged WindowServer excerpt records successful chars in its kernel trace. Use only synthetic text on the PC and redact that trace before sharing. Replay deliberately renders escaped synthetic text.

## Mapping policy and evidence

- [Microsoft virtual keys](https://learn.microsoft.com/en-us/windows/win32/inputdev/virtual-key-codes) and [scan codes and extended keys](https://learn.microsoft.com/en-us/windows/win32/inputdev/about-keyboard-input) give the VK ranges, separate side-specific modifiers and scan positions. [ToUnicode](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-tounicode) documents negative dead-key results, UTF-16 and bit 2. The excerpts clear nonpositive results. An empty printable key stays empty, including a possible dead key. Supplied layout text, combining sequences, non-BMP characters and Control codes such as Control+U's U+0015 survive. Reject NUL, isolated surrogates and more than 4095 UTF-16 units before encoding. The native and Python sender buffers are much smaller, so transport tests with long strings only exercise receiver limits.
- [HIToolbox Events.h, archived SDK](https://github.com/phracker/MacOSX-SDKs/blob/master/MacOSX10.6.sdk/System/Library/Frameworks/Carbon.framework/Versions/A/Frameworks/HIToolbox.framework/Versions/A/Headers/Events.h) supplies Mac positions, including F1–F20, arrows, keypad and side-specific modifiers. Letters and OEM punctuation follow the supplied US ANSI convention. Non-US physical positions require PC layout checks. Right Command `0x36` is corroborated by a [later SDK compatibility note](https://www.winehq.org/pipermail/wine-cvs/2016-August/115735.html), unverified against the target SDK. VK_CLEAR to keypad Clear is a semantic choice pending hardware testing. No unique ANSI mapping is assumed for VK_SEPARATOR, Num Lock, Insert, OEM 102 or F21–F24.
- [AppKit function-key values](https://developer.apple.com/documentation/appkit/function-key-unicode-values) and [NSEvent.h, archived SDK](https://github.com/phracker/MacOSX-SDKs/blob/master/MacOSX10.6.sdk/System/Library/Frameworks/AppKit.framework/Versions/C/Headers/NSEvent.h) define the private-use values and flags. Empty downs use U+F704–F717 for F1–F20, U+F700–F703 for arrows, U+F728 for forward Delete, U+F729/F72B for Home/End and U+F72C/F72D for Page Up/Down. Nonempty special-key text wins. [Function](https://developer.apple.com/documentation/appkit/nsevent/modifierflags-swift.struct/function) adds bit 23 for function and navigation keys. [Numeric pad](https://developer.apple.com/documentation/appkit/nsevent/modifierflags-swift.struct/numericpad) adds bit 21 for keypad and arrows. Explicit 32-bit flags are retained, including bits 16–20 for Caps Lock, Shift, Control, Option and Command. Verify how AppKit interprets these flags on received CG records.
- [AppKit control characters](https://developer.apple.com/documentation/appkit/nsentercharacter) distinguish keypad Enter U+0003, Return U+000D and backward Delete U+007F. Empty downs also get Tab U+0009 or Escape U+001B. A Windows backspace on VK_BACK becomes backward Delete. A CR on confirmed keypad Enter becomes U+0003. Ordinary printable text is never filled from a US key position. No empty release gains text. **Empty zero-flag releases remain empty with zero flags**, even on function keys, because ordinary bare releases and cancellation are indistinguishable. Compare this policy with real key-up traces.
- Both desktop senders mask scan to eight bits. Generic right Shift survives as scan `0x36`. Generic Control, Alt and Return cannot distinguish sides or keypad Enter after truncation. The existing generic positions remain the fallback. Explicit side VKs take precedence. The translator can also consume the native physical nine-bit representation when supplied, with `0x11d`, `0x138` and `0x11c` for right Control, right Alt and keypad Enter. This is synthetic coverage only.

### Optional Windows-native follow-up, outside this patch

For full side information, first verify the existing desktop scan field width end to end. If it already holds nine bits, keep the low byte for ToUnicode, then pass the original physical scan through the desktop enqueue and cancellation paths without masking it back to eight bits. Keep held-key matching and the simulator branch unchanged. Check both forwarding routes and existing receivers before enabling this. If the field cannot carry it, defer the change. Do not change the binary layout. The Python viewer would separately need the same distinction for its JSON scan. Neither change is necessary for F6.

## PC acceptance checklist — pending

Use a disposable Hello project with a known harmless test target and no unsaved work. Use the active Xcode 27.2 menus and key bindings as the authority. Apple's [archived shortcut table](https://developer.apple.com/library/archive/documentation/IDEs/Conceptual/xcode_help-command_shortcuts/MenuCommands/MenuCommands014.html) gives historical defaults only.

- [ ] Confirm the intended viewer is foreground and input is enabled. Verify target window, source token, epoch and owner with synthetic keys only. Switch between two windows. Only the intended editor should change. Check whole-display and tiled routing separately.
- [ ] Check laptop Fn/media mode. The native snapshot branch reserves F11 when snapshots are enabled. Native Alt+F4 goes to Windows. Inspect these settings without closing a window. Windows can intercept [logo-key shortcuts](https://support.microsoft.com/en-us/windows/hardware/input-devices/windows-keyboard-tips-and-tricks), particularly Win+R, Win+U, Win+B and Win+period. If a host UI appears, dismiss it safely and record a host conflict. Do not override OS shortcuts or reinterpret Control as Command.
- [ ] In an unsaved scratch buffer verify letters, shifted punctuation, dead-key composition, emoji if the sender supplies it, navigation, Shift selection, Option+arrow, both Deletes, Return, Tab, keypad and held-key repetition. Escape should dismiss a benign popup. Check Option+Return against the focused responder. Switch away with two modifiers held, release, then return. The next plain letter should have no stuck modifiers.
- [ ] With guest focus and shortcuts actually reaching the guest, verify Command+B starts Build, Command+R starts Run, Command+U starts Test and the test navigator updates. Command+period should stop only the disposable run. Toggle a temporary breakpoint with Command+backslash and restore it. Inspect the Command+Shift+K binding and its dry-run record only. **Do not run Clean.**
- [ ] At Hello breakpoint 1.1, check that Step Over is enabled. F6 should advance to the next executable line in the same frame. At a safe call site F7 should enter the callee and F8 should return to the caller. Compare line and stack changes, not just a delivery log.
- [ ] If an action fails, record the earliest missing stage from focused Windows key, desktop forwarding, mailbox acceptance, correct server owner, AppKit key equivalent and enabled menu command through to the actual debugger or test result. Keep the simulator out of this test.

## Reproduction and exact synthetic results

From the mini-repository root with Python 3.12.16 on Linux, with bytecode writes disabled during verification.

```sh
python3 tests/arm64-window-input-test.py
python3 tests/arm64-keyboard-test.py
python3 tools/live/keyboard-replay.py --dry-run
```

The baseline was a fresh extraction with just the new tool and fixture copied in for comparison. The translator suite requires the new module and was unavailable on the original. The patched run used a separate fresh extraction. Baseline replay exits 1 on differences as designed. Timings below are single-run wall times including interpreter startup. They do not measure input latency. All 65 original VK entries were separately compared for equality. The randomized tests use seeds 271206 for 5,000 translations and 271207 for 350 mailbox records.

The replay tool requires a local JSON object marked `"synthetic": true`, containing named cases with events and independent expected rows in owner, phase, code, text, window, flags order. Only two fake windows are allowed. The tool assigns its own source identity, timestamp and temporary directory. A marker is a declaration by the fixture author, so never provide captured events. The real legacy poller processes the files. The tests also exercise Linux inotify. The partial tree omits arm64_guest_watch, so fake kernels defer the unrelated periodic debug poll. WSL 9P relay, native viewer builds, real WindowServer encoding and the entire PC checklist are outstanding.

<details>
<summary>Before | tests/arm64-window-input-test.py | exit 0 | 0.238 s elapsed</summary>

```text
test_a_close_box_moves_the_pointer_then_asks_appkit_to_close_that_window (__main__.Runtime.test_a_close_box_moves_the_pointer_then_asks_appkit_to_close_that_window) ... ok
test_actual_modifier_snapshot_survives_key_file_and_runtime_delivery (__main__.Runtime.test_actual_modifier_snapshot_survives_key_file_and_runtime_delivery) ... ok
test_an_impossible_click_count_stops_rather_than_passes (__main__.Runtime.test_an_impossible_click_count_stops_rather_than_passes) ... ok
test_an_impossible_wheel_value_stops_rather_than_passes (__main__.Runtime.test_an_impossible_wheel_value_stops_rather_than_passes) ... ok
test_click_count_and_clamp_helpers (__main__.Runtime.test_click_count_and_clamp_helpers) ... ok
test_key_file_carries_same_frame_source_identity (__main__.Runtime.test_key_file_carries_same_frame_source_identity) ... ok
test_log_is_readable_while_running_and_never_read_as_input (__main__.Runtime.test_log_is_readable_while_running_and_never_read_as_input) ... ok
test_moves_collapse_and_click_counts_arrive (__main__.Runtime.test_moves_collapse_and_click_counts_arrive) ... ok
test_old_or_untagged_frame_input_cannot_target_replacement_xcode_window (__main__.Runtime.test_old_or_untagged_frame_input_cannot_target_replacement_xcode_window) ... ok
test_only_a_clicks_own_events_are_delivered_in_order_and_once (__main__.Runtime.test_only_a_clicks_own_events_are_delivered_in_order_and_once) ... ok
test_restored_same_task_refuses_input_from_old_host_epoch (__main__.Runtime.test_restored_same_task_refuses_input_from_old_host_epoch) ... ok
test_stale_and_unknown_clicks_are_dropped_and_recorded_not_delivered (__main__.Runtime.test_stale_and_unknown_clicks_are_dropped_and_recorded_not_delivered) ... ok
test_trace_waits_for_its_file_and_a_failure_does_not_end_the_run (__main__.Runtime.test_trace_waits_for_its_file_and_a_failure_does_not_end_the_run) ... ok
test_wheel_notches_become_lines_and_a_fine_wheel_accumulates (__main__.Runtime.test_wheel_notches_become_lines_and_a_fine_wheel_accumulates) ... ok
test_wheel_reaches_the_server_and_is_logged (__main__.Runtime.test_wheel_reaches_the_server_and_is_logged) ... ok
test_without_the_setting_nothing_is_read (__main__.Runtime.test_without_the_setting_nothing_is_read) ... ok
test_a_click_file_is_whole_and_in_order (__main__.Viewer.test_a_click_file_is_whole_and_in_order) ... ok
test_a_click_goes_to_the_run_the_frame_came_from_or_nowhere (__main__.Viewer.test_a_click_goes_to_the_run_the_frame_came_from_or_nowhere) ... ok
test_a_client_point_maps_through_the_same_fit_as_drawing (__main__.Viewer.test_a_client_point_maps_through_the_same_fit_as_drawing) ... ok
test_separate_companion_frames_route_to_explicit_source_mailbox (__main__.Viewer.test_separate_companion_frames_route_to_explicit_source_mailbox) ... ok

----------------------------------------------------------------------
Ran 20 tests in 0.076s

OK
```

</details>

<details>
<summary>Before | tools/live/keyboard-replay.py --dry-run | exit 1 | 0.191 s elapsed</summary>

```text
Synthetic dry run | window/owner phase Mac-code flags text
MATCH Command+B | 7/3 down 0x0b 0x00100000 "b" | 7/3 up 0x0b 0x00100000 "b"
MATCH Command+R | 7/3 down 0x0f 0x00100000 "r" | 7/3 up 0x0f 0x00100000 "r"
MATCH Command+U | 7/3 down 0x20 0x00100000 "u" | 7/3 up 0x20 0x00100000 "u"
MATCH Command+period | 7/3 down 0x2f 0x00100000 "." | 7/3 up 0x2f 0x00100000 "."
MATCH Command+Shift+K | 7/3 down 0x28 0x00120000 "K" | 7/3 up 0x28 0x00120000 "K"
MATCH Command+backslash | 7/3 down 0x2a 0x00100000 "\\" | 7/3 up 0x2a 0x00100000 "\\"
DIFF F6 | (no calls)
DIFF F7 | (no calls)
DIFF F8 | (no calls)
DIFF Modified arrows | 7/3 down 0x7b 0x00120000 "" | 7/3 up 0x7b 0x00120000 "" | 7/3 down 0x7c 0x00080000 "" | 7/3 up 0x7c 0x00080000 ""
DIFF Escape | 7/3 down 0x35 0x00000000 "" | 7/3 up 0x35 0x00000000 ""
MATCH Option+Return | 7/3 down 0x24 0x00080000 "\r" | 7/3 up 0x24 0x00080000 ""
MATCH Text with emoji | 8/4 down 0x0e 0x00000000 "\u00e9\ud83d\ude42" | 8/4 up 0x0e 0x00000000 ""
MATCH Repeated A | 7/3 down 0x00 0x00000000 "a" | 7/3 down 0x00 0x00000000 "a" | 7/3 down 0x00 0x00000000 "a" | 7/3 up 0x00 0x00000000 ""
DIFF Focus-loss releases | 7/3 down 0x38 0x00120000 "" | 7/3 down 0x20 0x00120000 "U" | 7/3 up 0x20 0x00000000 "" | 7/3 up 0x38 0x00000000 ""
MATCH Control and two windows | 7/3 down 0x3b 0x00040000 "" | 7/3 down 0x20 0x00040000 "\u0015" | 8/4 down 0x20 0x00000000 "u" | 8/4 up 0x20 0x00000000 "" | 7/3 up 0x20 0x00040000 "" | 7/3 up 0x3b 0x00000000 ""
10/16 cases matched, 36/44 key events emitted.
Transport only. Host capture, focus, AppKit dispatch and Xcode actions are unverified.
```

</details>

<details>
<summary>After | tests/arm64-window-input-test.py | exit 0 | 0.161 s elapsed</summary>

```text
test_a_close_box_moves_the_pointer_then_asks_appkit_to_close_that_window (__main__.Runtime.test_a_close_box_moves_the_pointer_then_asks_appkit_to_close_that_window) ... ok
test_actual_modifier_snapshot_survives_key_file_and_runtime_delivery (__main__.Runtime.test_actual_modifier_snapshot_survives_key_file_and_runtime_delivery) ... ok
test_an_impossible_click_count_stops_rather_than_passes (__main__.Runtime.test_an_impossible_click_count_stops_rather_than_passes) ... ok
test_an_impossible_wheel_value_stops_rather_than_passes (__main__.Runtime.test_an_impossible_wheel_value_stops_rather_than_passes) ... ok
test_click_count_and_clamp_helpers (__main__.Runtime.test_click_count_and_clamp_helpers) ... ok
test_key_file_carries_same_frame_source_identity (__main__.Runtime.test_key_file_carries_same_frame_source_identity) ... ok
test_log_is_readable_while_running_and_never_read_as_input (__main__.Runtime.test_log_is_readable_while_running_and_never_read_as_input) ... ok
test_moves_collapse_and_click_counts_arrive (__main__.Runtime.test_moves_collapse_and_click_counts_arrive) ... ok
test_old_or_untagged_frame_input_cannot_target_replacement_xcode_window (__main__.Runtime.test_old_or_untagged_frame_input_cannot_target_replacement_xcode_window) ... ok
test_only_a_clicks_own_events_are_delivered_in_order_and_once (__main__.Runtime.test_only_a_clicks_own_events_are_delivered_in_order_and_once) ... ok
test_restored_same_task_refuses_input_from_old_host_epoch (__main__.Runtime.test_restored_same_task_refuses_input_from_old_host_epoch) ... ok
test_stale_and_unknown_clicks_are_dropped_and_recorded_not_delivered (__main__.Runtime.test_stale_and_unknown_clicks_are_dropped_and_recorded_not_delivered) ... ok
test_trace_waits_for_its_file_and_a_failure_does_not_end_the_run (__main__.Runtime.test_trace_waits_for_its_file_and_a_failure_does_not_end_the_run) ... ok
test_wheel_notches_become_lines_and_a_fine_wheel_accumulates (__main__.Runtime.test_wheel_notches_become_lines_and_a_fine_wheel_accumulates) ... ok
test_wheel_reaches_the_server_and_is_logged (__main__.Runtime.test_wheel_reaches_the_server_and_is_logged) ... ok
test_without_the_setting_nothing_is_read (__main__.Runtime.test_without_the_setting_nothing_is_read) ... ok
test_a_click_file_is_whole_and_in_order (__main__.Viewer.test_a_click_file_is_whole_and_in_order) ... ok
test_a_click_goes_to_the_run_the_frame_came_from_or_nowhere (__main__.Viewer.test_a_click_goes_to_the_run_the_frame_came_from_or_nowhere) ... ok
test_a_client_point_maps_through_the_same_fit_as_drawing (__main__.Viewer.test_a_client_point_maps_through_the_same_fit_as_drawing) ... ok
test_separate_companion_frames_route_to_explicit_source_mailbox (__main__.Viewer.test_separate_companion_frames_route_to_explicit_source_mailbox) ... ok

----------------------------------------------------------------------
Ran 20 tests in 0.061s

OK
```

</details>

<details>
<summary>After | tests/arm64-keyboard-test.py | exit 0 | 1.357 s elapsed</summary>

```text
test_bad_record_never_blocks_next_or_logs_text (__main__.Mailbox.test_bad_record_never_blocks_next_or_logs_text) ... ok
test_fixture_inotify (__main__.Mailbox.test_fixture_inotify) ... ok
test_fixture_legacy (__main__.Mailbox.test_fixture_legacy) ... ok
test_missing_and_ambiguous_owners (__main__.Mailbox.test_missing_and_ambiguous_owners) ... ok
test_routing_and_changed_identity (__main__.Mailbox.test_routing_and_changed_identity) ... ok
test_seeded_mailbox_order_and_isolation (__main__.Mailbox.test_seeded_mailbox_order_and_isolation) ... ok
test_offline_only (__main__.Replay.test_offline_only) ... ok
test_dead_keys_unicode_and_utf16_boundary (__main__.Translation.test_dead_keys_unicode_and_utf16_boundary) ... ok
test_function_row (__main__.Translation.test_function_row) ... ok
test_generic_and_explicit_modifiers (__main__.Translation.test_generic_and_explicit_modifiers) ... ok
test_invalid_inputs (__main__.Translation.test_invalid_inputs) ... ok
test_keypad (__main__.Translation.test_keypad) ... ok
test_navigation_and_controls (__main__.Translation.test_navigation_and_controls) ... ok
test_original_ansi_positions_and_supplied_text (__main__.Translation.test_original_ansi_positions_and_supplied_text) ... ok
test_seeded_stream (__main__.Translation.test_seeded_stream) ... ok

----------------------------------------------------------------------
Ran 15 tests in 1.208s

OK
```

</details>

<details>
<summary>After | tools/live/keyboard-replay.py --dry-run | exit 0 | 0.129 s elapsed</summary>

```text
Synthetic dry run | window/owner phase Mac-code flags text
MATCH Command+B | 7/3 down 0x0b 0x00100000 "b" | 7/3 up 0x0b 0x00100000 "b"
MATCH Command+R | 7/3 down 0x0f 0x00100000 "r" | 7/3 up 0x0f 0x00100000 "r"
MATCH Command+U | 7/3 down 0x20 0x00100000 "u" | 7/3 up 0x20 0x00100000 "u"
MATCH Command+period | 7/3 down 0x2f 0x00100000 "." | 7/3 up 0x2f 0x00100000 "."
MATCH Command+Shift+K | 7/3 down 0x28 0x00120000 "K" | 7/3 up 0x28 0x00120000 "K"
MATCH Command+backslash | 7/3 down 0x2a 0x00100000 "\\" | 7/3 up 0x2a 0x00100000 "\\"
MATCH F6 | 7/3 down 0x61 0x00800000 "\uf709" | 7/3 up 0x61 0x00000000 ""
MATCH F7 | 7/3 down 0x62 0x00800000 "\uf70a" | 7/3 up 0x62 0x00000000 ""
MATCH F8 | 7/3 down 0x64 0x00800000 "\uf70b" | 7/3 up 0x64 0x00000000 ""
MATCH Modified arrows | 7/3 down 0x7b 0x00b20000 "\uf702" | 7/3 up 0x7b 0x00b20000 "" | 7/3 down 0x7c 0x00a80000 "\uf703" | 7/3 up 0x7c 0x00a80000 ""
MATCH Escape | 7/3 down 0x35 0x00000000 "\u001b" | 7/3 up 0x35 0x00000000 ""
MATCH Option+Return | 7/3 down 0x24 0x00080000 "\r" | 7/3 up 0x24 0x00080000 ""
MATCH Text with emoji | 8/4 down 0x0e 0x00000000 "\u00e9\ud83d\ude42" | 8/4 up 0x0e 0x00000000 ""
MATCH Repeated A | 7/3 down 0x00 0x00000000 "a" | 7/3 down 0x00 0x00000000 "a" | 7/3 down 0x00 0x00000000 "a" | 7/3 up 0x00 0x00000000 ""
MATCH Focus-loss releases | 7/3 down 0x37 0x00100000 "" | 7/3 down 0x3c 0x00120000 "" | 7/3 down 0x20 0x00120000 "U" | 7/3 up 0x20 0x00000000 "" | 7/3 up 0x3c 0x00000000 "" | 7/3 up 0x37 0x00000000 ""
MATCH Control and two windows | 7/3 down 0x3b 0x00040000 "" | 7/3 down 0x20 0x00040000 "\u0015" | 8/4 down 0x20 0x00000000 "u" | 8/4 up 0x20 0x00000000 "" | 7/3 up 0x20 0x00040000 "" | 7/3 up 0x3b 0x00000000 ""
16/16 cases matched, 44/44 key events emitted.
Transport only. Host capture, focus, AppKit dispatch and Xcode actions are unverified.
```

</details>
