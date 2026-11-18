# `libSystem.B.dylib` Gap Additions (`wsl/gap-stubs/libSystem`)

Substantive C implementations for **all 115 missing `/usr/lib/libSystem.B.dylib` symbols** across Xcode 27.2 (`86` across the 231 core `MacOS` + `Frameworks` binaries and `29` across 435 `PlugIns` + `SharedFrameworks` + `XPCServices` + `Developer/usr/bin` binaries), plus **182 additional modern Darwin `dyld_shared_cache` symbols** (**`297` total Mach-O exports**) across `pthread`, `dispatch`, `os`/`malloc_type`/`simd`/`darwin`, `dyld4`/`macho`/`mach_vm`, `xpc`/`launch_service_stats`, `containermanager`/`sandbox`/`quarantine`/`corecrypto`/`voucher`, and `networking`/`necp`/`dnssd`.

## Module Layout

| File | Subsystem Coverage |
| --- | --- |
| `libsystem_stub.h` | Dual-target portability layer (hosted Linux/Darwin & freestanding `arm64-apple-macos11`), Apple `Block_layout` invoker (`SL_BLOCK_INVOKE`), SIMD `ext_vector_type` matrix types, spinlocks, and Mach/unfair-lock definitions. |
| `libsystem_pthread.c` | `pthread_yield_np`, `pthread_attr_setworkinterval_np`, `pthread_attr_getworkinterval_np`, `pthread_install_workgroup_functions_np`, `pthread_create_with_workgroup_np`, `pthread_jit_write_protect_*`, `pthread_jit_write_freeze_callbacks_np`, `pthread_prefer_alternate_cluster_self`, `pthread_threadid_np`, `pthread_main_np`, `pthread_cpu_number_np`. |
| `libsystem_dispatch.c` | `dispatch_time_from_nsec`, `dispatch_time_to_nsec`, `dispatch_apply_attr_*`, multithreaded `dispatch_apply_with_attr` & `dispatch_apply_with_attr_f`, `dispatch_async_swift_job`, `dispatch_swift_job_should_yield`, QoS override floor & lock-override debounce APIs, `dispatch_workloop_create_inactive`, `dispatch_async_and_wait_f`. |
| `libsystem_os.c` | Assembly `___chkstk_darwin` (preserving all GPR/SIMD registers on ARM64 & x86-64), exact 4×4 `___invert_f4` & `matrix_identity_*` SIMD constants, `_os_feature_enabled_impl`, `os_eligibility_get_domain_answer`, `os_log_set_hook`/`compare_enablement`/`copy_message_string`, `backtrace_async`, `os_unfair_lock*` & `os_sync_wait_on_address*`, and Darwin `libsystem_platform` memory/string primitives (`bzero`, `memset_pattern4/16`, `strlcpy`, `strlcat`, `memcpy`, `memmove`, etc.). |
| `libsystem_mach.c` | `dyld_stub_binder`, `swap_fileset_entry_command`, `macho_arch_name_for_cpu_type`/`mach_header`, `macho_cpu_type_for_arch_name`, `macho_for_each_slice*` (Universal Fat32/Fat64 & thin Mach-O parser), all 20 `dyld_process_*` / `dyld_shared_cache_*` / `dyld_image_*` introspection functions, `mach_port_*`, and `mach_vm_reallocate` / `mach_vm_deferred_reclamation_*` / `mach_vm_reclaim_ring_*`. |
| `libsystem_xpc.c` | Refcounted XPC dictionary/array/string/int64/uint64/bool/connection objects (`xpc_dictionary_create_empty`, `xpc_array_create_empty`, `xpc_connection_copy_invalidation_reason`, `xpc_service_instance_set_use_sec_transition_shims`, `xpc_service_kickstart_with_flags`), `launch_service_stats_*` (`_launch_service_stats_copy_impl`), and `xpc_binprefs_*`. |
| `libsystem_voucher.c` | `CONTAINER_PERSONA_PRIMARY` + all 12 `container_query_*`/`container_get_path`/`container_copy_sandbox_token`/`container_error_*` APIs, FNV-1a signed `sandbox_extension_issue_file*`/`consume`/`release` handle table, `responsibility_*`, `posix_spawnattr_set_use_sec_transition_shims_np`, and 11 `voucher_activity_*`/`voucher_mach_msg_clear` APIs. |
| `libsystem_networking.c` | `dup3`, `pipe2`, scatter/gather batch `sendmsg_x` & `recvmsg_x`, `connectx` & `disconnectx`, `necp_drop_dest_copy_dest_entry_list`, `necp_*` session/client helpers, and `inet_ntop4_darwin`. |
| `test_additions.c` | 35-case C verification suite compiled for both host x86-64 and `arm64-apple-macos11`. |
| `verify_macrun_macho.py` | End-to-end verifier checking all 115/115 Xcode-wide Mach-O exports (`297` total) via `llvm-nm` and executing `test_macho_arm64` linked against `libSystem.B.dylib` inside `macrun` (`35/35` passed). |

## Build & Test

Inside WSL:

```bash
cd wsl/gap-stubs/libSystem
make test        # Runs host x86-64 suite (25/25) + ARM64 Mach-O export & macrun Unicorn E2E suite (25/25)
make clean       # Removes build/
```

## Integration Notes (for `c3` / `apply-darling-additions.sh`)

`wsl/apply-darling-additions.sh` is intentionally left untouched per lane ownership. To wire these implementations into Darling's `/usr/lib/libSystem.B.dylib` umbrella:

1. **Umbrella Sub-Library Placement**: Either compile `libsystem_*.c` (without `-DSL_STANDALONE_MACHO`) into a dedicated sub-dylib `/usr/lib/system/libsystem_macrun_additions.dylib` and add `-Wl,-reexport_library,/usr/lib/system/libsystem_macrun_additions.dylib` to `src/external/libsystem/CMakeLists.txt`, or link each `.c` file directly into its corresponding Darling sub-target (`libsystem_pthread`, `libdispatch`, `libsystem_trace`/`libsystem_platform`/`libsystem_m`, `libdyld`/`libmacho`/`libsystem_kernel`, `libxpc`, `libsystem_sandbox`/`libquarantine`).
2. **Hosted vs Standalone Guard**: Leave `SL_STANDALONE_MACHO` **undefined** when linking into Darling so standard heap/descriptor/pthread primitives delegate directly to Darling's existing `libsystem_malloc`, `libsystem_kernel`, and `libsystem_pthread`.
