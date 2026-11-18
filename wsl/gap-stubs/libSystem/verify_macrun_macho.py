#!/usr/bin/env python3
"""Phase 5 End-to-End Verifier for `wsl/gap-stubs/libSystem`.

1. Verifies that the compiled `arm64-apple-macos11` `libSystem.B.dylib` exports
   100% (86 / 86) of Xcode 27.2's missing `libSystem` Mach-O symbols.
2. Maps and links `test_macho_arm64` against `libSystem.B.dylib` via `macrun`'s
   `arm64_dyld.Loader` and executes all 25 subsystem test cases inside ARM64
   Unicorn (`arm64_runner.Runner`), asserting exit code 0 and 25/25 passed.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
WSL_DIR = HERE.parents[1]
sys.path.insert(0, "/root/macrun-tools/arm64-deps")
sys.path.insert(0, str(WSL_DIR))

from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn import arm64_const as regs

import arm64_dyld
import arm64_fast_memory
from arm64_runner import Runner

EXPECTED_86_XCODE_MISSING_SYMBOLS = [
    "_CONTAINER_PERSONA_PRIMARY",
    "___chkstk_darwin",
    "___invert_f4",
    "__launch_service_stats_copy_impl",
    "__os_feature_enabled_impl",
    "_backtrace_async",
    "_bzero",
    "_container_copy_sandbox_token",
    "_container_error_copy_unlocalized_description",
    "_container_get_path",
    "_container_query_create",
    "_container_query_free",
    "_container_query_get_last_error",
    "_container_query_get_single_result",
    "_container_query_operation_set_flags",
    "_container_query_operation_set_platform",
    "_container_query_set_class",
    "_container_query_set_identifiers",
    "_container_query_set_persona_unique_string",
    "_dup3",
    "_dyld_for_each_installed_shared_cache",
    "_dyld_image_content_for_segment",
    "_dyld_image_copy_uuid",
    "_dyld_image_for_each_segment_info",
    "_dyld_image_get_file_path",
    "_dyld_image_get_installname",
    "_dyld_process_create_for_current_task",
    "_dyld_process_create_for_task",
    "_dyld_process_dispose",
    "_dyld_process_snapshot_create_for_process",
    "_dyld_process_snapshot_dispose",
    "_dyld_process_snapshot_for_each_image",
    "_dyld_process_snapshot_get_shared_cache",
    "_dyld_shared_cache_copy_uuid",
    "_dyld_shared_cache_for_each_file",
    "_dyld_shared_cache_for_each_image",
    "_dyld_shared_cache_for_file",
    "_dyld_shared_cache_get_base_address",
    "_dyld_shared_cache_get_mapped_size",
    "_dyld_shared_cache_is_mapped_private",
    "_launch_service_stats_disable",
    "_launch_service_stats_enable",
    "_macho_arch_name_for_cpu_type",
    "_macho_arch_name_for_mach_header",
    "_macho_cpu_type_for_arch_name",
    "_macho_for_each_slice",
    "_matrix_identity_double2x2",
    "_matrix_identity_double3x3",
    "_matrix_identity_double4x4",
    "_matrix_identity_float3x3",
    "_memchr",
    "_memcmp",
    "_memcpy",
    "_memmove",
    "_memset",
    "_memset_pattern16",
    "_memset_pattern4",
    "_os_eligibility_get_domain_answer",
    "_os_log_compare_enablement",
    "_os_log_copy_message_string",
    "_os_log_set_hook",
    "_pipe2",
    "_posix_spawnattr_set_use_sec_transition_shims_np",
    "_pthread_yield_np",
    "_responsibility_get_responsible_for_pid",
    "_responsibility_spawnattrs_setdisclaim",
    "_sandbox_extension_consume",
    "_sandbox_extension_issue_file",
    "_sandbox_extension_issue_file_to_process",
    "_sandbox_extension_release",
    "_strchr",
    "_strcmp",
    "_strcpy",
    "_strlcat",
    "_strlcpy",
    "_strlen",
    "_strncmp",
    "_strncpy",
    "_strnlen",
    "_strstr",
    "_swap_fileset_entry_command",
    "_xpc_connection_copy_invalidation_reason",
    "_xpc_dictionary_create_empty",
    "_xpc_service_instance_set_use_sec_transition_shims",
    "_xpc_service_kickstart_with_flags",
    "dyld_stub_binder",
]

EXPECTED_29_EXTENDED_XCODE_PLUGIN_SYMBOLS = [
    "__os_crash_msg",
    "__os_log_send_and_compose_impl",
    "__qtn_proc_alloc",
    "__qtn_proc_apply_to_self",
    "__qtn_proc_free",
    "__qtn_proc_init",
    "__qtn_proc_init_with_self",
    "__qtn_proc_set_flags",
    "__simd_cos_d2",
    "__simd_sin_d2",
    "_scandir_b",
    "___invert_d3",
    "___invert_d4",
    "_cccurve25519_make_pub",
    "_cced25519_make_key_pair",
    "_cced25519_sign",
    "_cced25519_verify",
    "_ccgcm_context_size",
    "_ccgcm_finalize",
    "_ccgcm_init",
    "_ccgcm_set_iv",
    "_ccgcm_update",
    "_environ_lock_np",
    "_environ_unlock_np",
    "_malloc_type_malloc",
    "_malloc_type_realloc",
    "_memset_pattern8",
    "_posix_spawn_file_actions_addchdir",
    "_sandbox_extension_issue_file_to_process_by_pid",
]

EXPECTED_TEST_COUNT = 35


def verify_exports(dylib_path: Path) -> int:
    nm_bin = (
        shutil.which("llvm-nm-18")
        or shutil.which("llvm-nm-15")
        or shutil.which("llvm-nm")
        or "nm"
    )
    out = subprocess.check_output([nm_bin, "-gU", str(dylib_path)], text=True)
    exported = set()
    for line in out.splitlines():
        parts = line.split()
        if parts:
            exported.add(parts[-1])

    missing_core = [s for s in EXPECTED_86_XCODE_MISSING_SYMBOLS if s not in exported]
    if missing_core:
        raise AssertionError(f"Missing {len(missing_core)} of 86 core Xcode exports: {missing_core}")
    missing_ext = [s for s in EXPECTED_29_EXTENDED_XCODE_PLUGIN_SYMBOLS if s not in exported]
    if missing_ext:
        raise AssertionError(f"Missing {len(missing_ext)} of 29 plugin/tool Xcode exports: {missing_ext}")
    print(
        f"[macrun-e2e] Export check PASSED: 86/86 core + 29/29 plugin/tool = "
        f"115/115 Xcode-wide symbols + {len(exported) - 115} bonus symbols = "
        f"{len(exported)} total Mach-O exports"
    )
    return len(exported)


def run_macho_under_macrun(root_dir: Path, main_bin: Path) -> None:
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.ctl_set_cpu_model(regs.UC_CPU_ARM64_MAX)
    arm64_fast_memory.FastMemory(uc)

    main_img = arm64_dyld.Image(main_bin, 0)
    raw = bytes(main_img.data)
    ncmds = struct.unpack_from("<I", raw, 16)[0]
    pos = 32
    entryoff = 0
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", raw, pos)
        if cmd == 0x80000028:  # LC_MAIN
            entryoff = struct.unpack_from("<Q", raw, pos + 8)[0]
        pos += cmdsize

    entry = None
    mapped = 0
    for vm, length, fileoff, filesize, prot in main_img.segments:
        if not prot or not length:
            continue
        base = vm & ~0xFFF
        span = ((vm - base + length + 0xFFF) // 0x1000) * 0x1000
        uc.mem_map(base, span, UC_PROT_ALL)
        mapped += span
        if filesize:
            uc.mem_write(vm, bytes(main_img.data[fileoff : fileoff + filesize]))
        if fileoff <= entryoff < fileoff + filesize and (prot & 4):
            entry = vm + entryoff - fileoff
    main_img.close()
    assert entry is not None, "Failed to locate LC_MAIN entry offset"

    loader = arm64_dyld.Loader(uc, main_bin, root_dir, mapped)
    loader.initialize()

    stack_base = 0x7000000000
    stack_size = 0x100000
    sentinel = 0x7FFF00000000
    uc.mem_map(stack_base, stack_size, UC_PROT_ALL)
    uc.mem_map(sentinel, 0x1000, UC_PROT_ALL)
    uc.reg_write(regs.UC_ARM64_REG_SP, stack_base + stack_size - 0x4000)
    uc.reg_write(regs.UC_ARM64_REG_LR, sentinel)

    runner = Runner(uc, None)
    runner.use_count = False
    state = {"instructions": 0}
    runner.run(entry, sentinel, state, 10**12, 200_000_000)

    exit_code = uc.reg_read(regs.UC_ARM64_REG_X0)
    passed_addr = arm64_dyld.find_export(loader.main, "_g_tests_passed")
    failed_addr = arm64_dyld.find_export(loader.main, "_g_failed_line")
    passed = struct.unpack("<Q", bytes(uc.mem_read(passed_addr, 8)))[0]
    failed_line = struct.unpack("<Q", bytes(uc.mem_read(failed_addr, 8)))[0]
    loader.close()

    if exit_code != 0 or failed_line != 0 or passed != EXPECTED_TEST_COUNT:
        raise AssertionError(
            f"ARM64 Mach-O test failed under macrun: exit_code={exit_code}, "
            f"passed={passed}/{EXPECTED_TEST_COUNT}, failed_line={failed_line}"
        )
    print(
        f"[macrun-e2e] Unicorn ARM64 Mach-O execution PASSED: "
        f"exit_code={exit_code}, tests_passed={passed}/{EXPECTED_TEST_COUNT}"
    )


def main() -> int:
    root_dir = HERE / "build" / "macho_root"
    dylib_path = root_dir / "usr" / "lib" / "libSystem.B.dylib"
    main_bin = root_dir / "test_macho_arm64"
    assert len(EXPECTED_86_XCODE_MISSING_SYMBOLS) == 86
    assert len(EXPECTED_29_EXTENDED_XCODE_PLUGIN_SYMBOLS) == 29
    verify_exports(dylib_path)
    run_macho_under_macrun(root_dir, main_bin)
    return 0


if __name__ == "__main__":
    sys.exit(main())
