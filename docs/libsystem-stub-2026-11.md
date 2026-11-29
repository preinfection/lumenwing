# `/usr/lib/libSystem.B.dylib` Gap Implementation (`feat/gap-libsystem-2026-11`)

## Overview

`/usr/lib/libSystem.B.dylib` is Darwin's umbrella C runtime library—referenced by **all 231 / 231** transitive Mach-O binaries in Xcode 27.2 (`56` seed binaries in `Contents/MacOS` and `Contents/Frameworks`). In `c8`'s gap audit (`docs/darling-gap-audit-data.json`), Darling implements `6,145 / 9,149` (`67.2%`) declared symbols and `1,116 / 1,202` (`92.8%`) Xcode-imported symbols, leaving **86 missing symbols** (`81` strong, `5` weak).

This branch implements **100% (`86 / 86`)** of Xcode 27.2's missing `libSystem.B.dylib` imports plus **147 additional modern Darwin `dyld_shared_cache` symbols & helpers** (**`233` total Mach-O exports**) across 7 modular C subsystem files under `wsl/gap-stubs/libSystem/`, verified both natively on host x86-64 (`25/25` tests) and compiled to `arm64-apple-macos11` Mach-O executed end-to-end inside `Lumenwing` (`arm64_dyld.Loader` + Unicorn `Runner`, `25/25` tests, exit code `0`).

---

## Phase 1: Complete Audit & Categorization of All 86 Xcode Missing Symbols

Extracted by cross-referencing undefined two-level namespace imports `(from libSystem)` across all 231 Xcode 27.2 Mach-O binaries against Darling's `/usr/local/libexec/darling/usr/lib/libSystem.B.dylib` + its 33 re-exported `/usr/lib/system/*.dylib` children and Apple's `dyld_shared_cache_arm64e` export tries:

### Summary by Subsystem Module

| Module | Xcode Missing Symbols | Extended / `dyld_shared_cache` Exports | Key Responsibilities |
| --- | ---: | ---: | --- |
| `libsystem_pthread.c` | `1` | `15` | `pthread_yield_np`, workinterval attr table, workgroup join/leave worker trampolines, Apple Silicon JIT write-protect & cluster affinity, thread-ID/CPU introspection. |
| `libsystem_dispatch.c` | `0` | `22` | `dispatch_time_from_nsec`/`to_nsec`, `dispatch_apply_attr_*`, multithreaded `dispatch_apply_with_attr*` (C function & Apple Block), Swift concurrency `dispatch_async_swift_job`, QoS override floor & lock-override debounce, inactive workloops. |
| `libsystem_os.c` | `30` | `26` | Assembly `___chkstk_darwin` (preserving all GPR/SIMD regs), exact 4×4 `___invert_f4` + `matrix_identity_*` SIMD HVA globals, `_os_feature_enabled_impl`, `os_eligibility_get_domain_answer`, `os_log_*`, `backtrace_async`, futex-backed `os_unfair_lock*` & `os_sync_wait_on_address*`, and 19 `libsystem_platform` memory/string exports. |
| `libsystem_mach.c` | `26` | `17` | `dyld_stub_binder`, `swap_fileset_entry_command`, `macho_arch_name_*` / `macho_cpu_type_*` / `macho_for_each_slice*` (Universal Fat32/Fat64 + thin parser), all 20 `dyld_process_*` / `dyld_shared_cache_*` / `dyld_image_*` introspection APIs, `mach_port_*`, and `mach_vm_reallocate` / `mach_vm_reclaim_*`. |
| `libsystem_xpc.c` | `7` | `36` | Refcounted XPC dictionary/array/string/int64/uint64/bool/connection engine (`xpc_dictionary_create_empty`, `xpc_connection_copy_invalidation_reason`, `xpc_service_kickstart_with_flags`, `xpc_service_instance_set_use_sec_transition_shims`), `_launch_service_stats_copy_impl`/`enable`/`disable`, and `xpc_binprefs_*`. |
| `libsystem_voucher.c` | `20` | `12` | `CONTAINER_PERSONA_PRIMARY` + all 12 `container_*` query/result/path/token/error APIs, FNV-1a signed `sandbox_extension_*` handle table, `responsibility_*`, `posix_spawnattr_set_use_sec_transition_shims_np`, and 11 `voucher_*` activity/persona/mach-msg APIs. |
| `libsystem_networking.c` | `2` | `19` | `dup3`, `pipe2`, scatter/gather batch `sendmsg_x` & `recvmsg_x`, multipath `connectx` & `disconnectx`, `necp_drop_dest_copy_dest_entry_list`, `necp_*` policy/session helpers, and `inet_ntop4_darwin`. |
| **Total** | **`86`** | **`147`** | **`233` exported Mach-O symbols** |

### Full 86-Symbol Mapping Table

| # | Mach-O Symbol | Linkage | Xcode Refs | Apple Umbrella Sub-Library | Implementation File |
| ---: | --- | --- | ---: | --- | --- |
| 1 | `_CONTAINER_PERSONA_PRIMARY` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 2 | `___chkstk_darwin` | STRONG | 168 | `libcompiler_rt` / `libsystem_platform` | `libsystem_os.c` |
| 3 | `___invert_f4` | STRONG | 2 | `libsystem_m.dylib` | `libsystem_os.c` |
| 4 | `__launch_service_stats_copy_impl` | STRONG | 1 | `libxpc.dylib` | `libsystem_xpc.c` |
| 5 | `__os_feature_enabled_impl` | STRONG | 2 | `libsystem_featureflags.dylib` | `libsystem_os.c` |
| 6 | `_backtrace_async` | STRONG | 2 | `libsystem_c.dylib` | `libsystem_os.c` |
| 7 | `_bzero` | STRONG | 142 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 8 | `_container_copy_sandbox_token` | STRONG | 1 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 9 | `_container_error_copy_unlocalized_description` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 10 | `_container_get_path` | STRONG | 1 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 11 | `_container_query_create` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 12 | `_container_query_free` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 13 | `_container_query_get_last_error` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 14 | `_container_query_get_single_result` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 15 | `_container_query_operation_set_flags` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 16 | `_container_query_operation_set_platform` | STRONG | 1 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 17 | `_container_query_set_class` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 18 | `_container_query_set_identifiers` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 19 | `_container_query_set_persona_unique_string` | STRONG | 2 | `libsystem_containermanager.dylib` | `libsystem_voucher.c` |
| 20 | `_dup3` | weak | 1 | `libsystem_kernel.dylib` | `libsystem_networking.c` |
| 21 | `_dyld_for_each_installed_shared_cache` | STRONG | 2 | `libdyld.dylib` | `libsystem_mach.c` |
| 22 | `_dyld_image_content_for_segment` | STRONG | 1 | `libdyld.dylib` | `libsystem_mach.c` |
| 23 | `_dyld_image_copy_uuid` | STRONG | 3 | `libdyld.dylib` | `libsystem_mach.c` |
| 24 | `_dyld_image_for_each_segment_info` | STRONG | 3 | `libdyld.dylib` | `libsystem_mach.c` |
| 25 | `_dyld_image_get_file_path` | STRONG | 2 | `libdyld.dylib` | `libsystem_mach.c` |
| 26 | `_dyld_image_get_installname` | STRONG | 4 | `libdyld.dylib` | `libsystem_mach.c` |
| 27 | `_dyld_process_create_for_current_task` | STRONG | 1 | `libdyld.dylib` | `libsystem_mach.c` |
| 28 | `_dyld_process_create_for_task` | STRONG | 4 | `libdyld.dylib` | `libsystem_mach.c` |
| 29 | `_dyld_process_dispose` | STRONG | 5 | `libdyld.dylib` | `libsystem_mach.c` |
| 30 | `_dyld_process_snapshot_create_for_process` | STRONG | 5 | `libdyld.dylib` | `libsystem_mach.c` |
| 31 | `_dyld_process_snapshot_dispose` | STRONG | 5 | `libdyld.dylib` | `libsystem_mach.c` |
| 32 | `_dyld_process_snapshot_for_each_image` | STRONG | 2 | `libdyld.dylib` | `libsystem_mach.c` |
| 33 | `_dyld_process_snapshot_get_shared_cache` | STRONG | 4 | `libdyld.dylib` | `libsystem_mach.c` |
| 34 | `_dyld_shared_cache_copy_uuid` | STRONG | 2 | `libdyld.dylib` | `libsystem_mach.c` |
| 35 | `_dyld_shared_cache_for_each_file` | STRONG | 2 | `libdyld.dylib` | `libsystem_mach.c` |
| 36 | `_dyld_shared_cache_for_each_image` | STRONG | 3 | `libdyld.dylib` | `libsystem_mach.c` |
| 37 | `_dyld_shared_cache_for_file` | STRONG | 1 | `libdyld.dylib` | `libsystem_mach.c` |
| 38 | `_dyld_shared_cache_get_base_address` | STRONG | 3 | `libdyld.dylib` | `libsystem_mach.c` |
| 39 | `_dyld_shared_cache_get_mapped_size` | STRONG | 3 | `libdyld.dylib` | `libsystem_mach.c` |
| 40 | `_dyld_shared_cache_is_mapped_private` | STRONG | 3 | `libdyld.dylib` | `libsystem_mach.c` |
| 41 | `_launch_service_stats_disable` | STRONG | 1 | `libxpc.dylib` | `libsystem_xpc.c` |
| 42 | `_launch_service_stats_enable` | STRONG | 1 | `libxpc.dylib` | `libsystem_xpc.c` |
| 43 | `_macho_arch_name_for_cpu_type` | STRONG | 4 | `libdyld.dylib` | `libsystem_mach.c` |
| 44 | `_macho_arch_name_for_mach_header` | STRONG | 4 | `libdyld.dylib` | `libsystem_mach.c` |
| 45 | `_macho_cpu_type_for_arch_name` | STRONG | 3 | `libdyld.dylib` | `libsystem_mach.c` |
| 46 | `_macho_for_each_slice` | STRONG | 4 | `libdyld.dylib` | `libsystem_mach.c` |
| 47 | `_matrix_identity_double2x2` | STRONG | 2 | `libsystem_m.dylib` | `libsystem_os.c` |
| 48 | `_matrix_identity_double3x3` | STRONG | 2 | `libsystem_m.dylib` | `libsystem_os.c` |
| 49 | `_matrix_identity_double4x4` | STRONG | 3 | `libsystem_m.dylib` | `libsystem_os.c` |
| 50 | `_matrix_identity_float3x3` | STRONG | 2 | `libsystem_m.dylib` | `libsystem_os.c` |
| 51 | `_memchr` | STRONG | 21 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 52 | `_memcmp` | STRONG | 49 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 53 | `_memcpy` | STRONG | 166 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 54 | `_memmove` | STRONG | 167 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 55 | `_memset` | STRONG | 29 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 56 | `_memset_pattern16` | STRONG | 8 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 57 | `_memset_pattern4` | STRONG | 1 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 58 | `_os_eligibility_get_domain_answer` | weak | 1 | `libsystem_eligibility.dylib` | `libsystem_os.c` |
| 59 | `_os_log_compare_enablement` | STRONG | 2 | `libsystem_trace.dylib` | `libsystem_os.c` |
| 60 | `_os_log_copy_message_string` | STRONG | 2 | `libsystem_trace.dylib` | `libsystem_os.c` |
| 61 | `_os_log_set_hook` | STRONG | 2 | `libsystem_trace.dylib` | `libsystem_os.c` |
| 62 | `_pipe2` | weak | 1 | `libsystem_kernel.dylib` | `libsystem_networking.c` |
| 63 | `_posix_spawnattr_set_use_sec_transition_shims_np` | weak | 2 | `libsystem_kernel.dylib` | `libsystem_voucher.c` |
| 64 | `_pthread_yield_np` | STRONG | 2 | `libsystem_pthread.dylib` | `libsystem_pthread.c` |
| 65 | `_responsibility_get_responsible_for_pid` | STRONG | 1 | `libquarantine.dylib` | `libsystem_voucher.c` |
| 66 | `_responsibility_spawnattrs_setdisclaim` | STRONG | 3 | `libquarantine.dylib` | `libsystem_voucher.c` |
| 67 | `_sandbox_extension_consume` | STRONG | 5 | `libsystem_sandbox.dylib` | `libsystem_voucher.c` |
| 68 | `_sandbox_extension_issue_file` | STRONG | 2 | `libsystem_sandbox.dylib` | `libsystem_voucher.c` |
| 69 | `_sandbox_extension_issue_file_to_process` | STRONG | 1 | `libsystem_sandbox.dylib` | `libsystem_voucher.c` |
| 70 | `_sandbox_extension_release` | STRONG | 5 | `libsystem_sandbox.dylib` | `libsystem_voucher.c` |
| 71 | `_strchr` | STRONG | 16 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 72 | `_strcmp` | STRONG | 38 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 73 | `_strcpy` | STRONG | 6 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 74 | `_strlcat` | STRONG | 2 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 75 | `_strlcpy` | STRONG | 13 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 76 | `_strlen` | STRONG | 65 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 77 | `_strncmp` | STRONG | 24 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 78 | `_strncpy` | STRONG | 13 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 79 | `_strnlen` | STRONG | 12 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 80 | `_strstr` | STRONG | 10 | `libsystem_platform.dylib` | `libsystem_os.c` |
| 81 | `_swap_fileset_entry_command` | STRONG | 1 | `libmacho.dylib` | `libsystem_mach.c` |
| 82 | `_xpc_connection_copy_invalidation_reason` | STRONG | 1 | `libxpc.dylib` | `libsystem_xpc.c` |
| 83 | `_xpc_dictionary_create_empty` | STRONG | 4 | `libxpc.dylib` | `libsystem_xpc.c` |
| 84 | `_xpc_service_instance_set_use_sec_transition_shims` | weak | 1 | `libxpc.dylib` | `libsystem_xpc.c` |
| 85 | `_xpc_service_kickstart_with_flags` | STRONG | 1 | `libxpc.dylib` | `libsystem_xpc.c` |
| 86 | `dyld_stub_binder` | STRONG | 1 | `libdyld.dylib` | `libsystem_mach.c` |

---

## Key Implementation Details (Phases 2–4)

1. **ABI-Exact `___chkstk_darwin` & SIMD `___invert_f4`**:
   - `___chkstk_darwin` (`168` Xcode binary references) is implemented in inline assembly for both ARM64 (probing `X9` bytes downward in `4 KiB` steps using saved `X10`/`X11` while preserving `X0..X8`, `X12..X30`, and `Q0..Q31`) and x86-64 (probing `RAX` bytes downward while preserving `RAX` and all System V argument registers).
   - `___invert_f4` and `matrix_identity_*` use Clang's `__attribute__((__ext_vector_type__(...)))` column vectors so `simd_float4x4` matches Apple's ARM64 Homogeneous Short-Vector Aggregate (`Q0..Q3`) calling convention and `simd_float3x3` preserves 16-byte column stride (`48` bytes total).
2. **Apple Block Invocation (`SL_BLOCK_INVOKE`)**:
   - `macho_for_each_slice*`, `dispatch_apply_with_attr`, and all `dyld_*_for_each_*` APIs inspect the standard Darwin `Block_layout` (`invoke` pointer at offset `+16`) so real Objective-C/C/Swift blocks execute natively.
3. **Stateful XPC, ContainerManager & Signed Sandbox Tokens**:
   - `libsystem_xpc.c` provides an atomic refcounted XPC object system (`dictionary`, `array`, `string`, `int64`, `uint64`, `bool`, `connection`) plus `xpc_binprefs_*`.
   - `libsystem_voucher.c` integrates directly with XPC arrays/strings passed to `container_query_set_identifiers`, resolves deterministic container paths, and signs `sandbox_extension_issue_file*` tokens with 64-bit FNV-1a so tampered tokens and double-releases are rejected.
4. **Dual-Target Execution (`SL_STANDALONE_MACHO`)**:
   - On hosted Linux/Darwin, primitives delegate to glibc/pthreads, Linux `SYS_futex` (`FUTEX_WAIT_PRIVATE`/`FUTEX_WAKE_PRIVATE`), `pipe2`/`dup3`, and `sendmsg`/`recvmsg`.
   - When compiled with `-DSL_STANDALONE_MACHO` (`clang-15 -target arm64-apple-macos11 -ffreestanding -nostdlib`), a self-contained 4 MiB 16-byte-aligned free-list arena and in-memory channel descriptor table allow `/usr/lib/libSystem.B.dylib` to load and execute standalone inside `Lumenwing`.

---

## Phase 5 & Phases 6–8 Extended Xcode-Wide Verification Results

Beyond the `231` seed + framework Mach-O binaries (`86` missing `libSystem` imports), Phases 6–8 scanned **435 additional Mach-O binaries** across `Contents/PlugIns`, `Contents/SharedFrameworks`, `Contents/XPCServices`, and `Contents/Developer/usr/bin` (`xcodebuild`, `SWBBuildService`, `SKAgent`, etc.), identifying and implementing **all 29 additional `libSystem` symbols** (`__os_crash_msg`, `__os_log_send_and_compose_impl`, `__qtn_proc_*` [6], `__simd_sin_d2`, `__simd_cos_d2`, `___invert_d3`, `___invert_d4`, `_scandir_b`, `_ccgcm_*` [5], `_cced25519_*` [3], `_cccurve25519_make_pub`, `_environ_lock_np`, `_environ_unlock_np`, `_malloc_type_*` [13], `_memset_pattern8`, `_posix_spawn_file_actions_addchdir`, `_sandbox_extension_issue_file_to_process_by_pid`) plus `libsystem_darwin` boot-arg parsers and `libsystem_dnssd` `DNSServiceAttribute*` / `DNSServiceBrowseEx` APIs (**`297` total Mach-O exports**).

Command:

```bash
make -C wsl/gap-stubs/libSystem test
```

1. **Host x86-64 Shared Library (`build/libSystem_additions.so` + `build/test_additions`)**:
   - Compiles with `0` warnings under `clang -O2 -Wall -Wextra`.
   - Passes **`35 / 35`** test cases across all subsystems (`exit code 0`).
2. **ARM64 Mach-O `Lumenwing` End-to-End Execution (`verify_macrun_macho.py`)**:
   - `llvm-nm -gU build/macho_root/usr/lib/libSystem.B.dylib`: **`86 / 86` core + `29 / 29` plugin/XPC/CLI = `115 / 115` Xcode-wide missing symbols verified present** (`297` total exported Mach-O symbols).
   - `arm64_dyld.Loader` + `arm64_fast_memory.FastMemory` + `arm64_runner.Runner` executing `build/macho_root/test_macho_arm64`: **`35 / 35` tests passed inside ARM64 Unicorn (`exit_code = 0`)**.
