#!/usr/bin/env python3
"""End-to-end and failure-mode tests for the persistent ARM64 TCG translation cache."""
from __future__ import annotations

import importlib.util
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
WSL_DIR = HERE.parent
sys.path.insert(0, str(WSL_DIR))

import arm64_translation_cache as tc

tc.prepare_environment()
sys.path.insert(0, '/root/macrun-tools/arm64-deps')

from unicorn import UC_ARCH_ARM64, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_ALL, Uc
from unicorn.arm64_const import UC_ARM64_REG_SP, UC_ARM64_REG_X0, UC_CPU_ARM64_MAX

SHARED_CACHE = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')
EXPERIMENT = WSL_DIR / 'arm64-experiment.py'


def _compile_macho_pair(folder: Path, extra_define: int = 7, with_uuid: bool = True) -> tuple[Path, Path]:
    """Compile an ARM64 Mach-O dylib + main executable using clang-15 + lld (ld64.lld emits LC_UUID by default)."""
    uuid_args = [] if with_uuid else ['-Wl,-no_uuid']
    base = ['clang-15', '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld', '-O1', '-fno-stack-protector']

    dylib_c = folder / 'libcalc.c'
    dylib_out = folder / 'libcalc.dylib'
    dylib_c.write_text(
        f"""
        void stub_binder(void) __asm__("dyld_stub_binder");
        void stub_binder(void) {{}}

        __attribute__((noinline))
        unsigned long long mix_step(unsigned long long acc, unsigned long long x) {{
            unsigned long long mask = 0x00007fffffffffffULL;
            double a = (double)(x + {extra_define}ULL);
            double b = a * 1.5 + 3.0;
            return ((acc ^ ((unsigned long long)b + x * {extra_define}ULL)) & mask) + (x & 15ULL);
        }}

        unsigned long long compute_branch_a(unsigned long long n) {{
            unsigned long long acc = 0x1234ULL;
            for (unsigned long long i = 1; i <= n; i++) {{
                acc = mix_step(acc, i);
            }}
            return acc;
        }}

        unsigned long long compute_branch_b(unsigned long long n) {{
            unsigned long long acc = 0x9abcULL;
            for (unsigned long long i = 1; i <= n; i++) {{
                acc = mix_step(acc + i * 3ULL, i ^ 5ULL);
            }}
            return acc;
        }}
        """,
        encoding='utf-8',
    )
    subprocess.run(
        [*base, '-dynamiclib', '-Wl,-install_name,@rpath/libcalc.dylib', *uuid_args, str(dylib_c), '-o', str(dylib_out)],
        check=True,
        capture_output=True,
        text=True,
    )

    main_c = folder / 'probe_main.c'
    main_out = folder / 'probe_main'
    main_c.write_text(
        r"""
        extern unsigned long long compute_branch_a(unsigned long long n);
        extern unsigned long long compute_branch_b(unsigned long long n);

        static long sys_write(int fd, const void *buf, unsigned long count) {
            register long x0 __asm__("x0") = fd;
            register const void *x1 __asm__("x1") = buf;
            register unsigned long x2 __asm__("x2") = count;
            register long x16 __asm__("x16") = 4;
            __asm__ volatile("svc #0x80" : "+r"(x0) : "r"(x1), "r"(x2), "r"(x16) : "memory", "cc");
            return x0;
        }

        __attribute__((noreturn))
        static void sys_exit(int code) {
            register long x0 __asm__("x0") = code;
            register long x16 __asm__("x16") = 1;
            __asm__ volatile("svc #0x80" : : "r"(x0), "r"(x16));
            __builtin_unreachable();
        }

        int main(int argc, char **argv) {
            int mode = (argc > 1 && argv[1][0] == 'b') ? 1 : ((argc > 1 && argv[1][0] == 'x') ? 2 : 0);
            unsigned long long fn_res = 0;
            unsigned long long (* volatile fn_ptr)(unsigned long long) = compute_branch_a;
            if (mode == 0) {
                fn_res = fn_ptr(64);
            } else if (mode == 1) {
                fn_ptr = compute_branch_b;
                fn_res = fn_ptr(64);
            } else {
                fn_res = fn_ptr(64) ^ compute_branch_b(64);
            }
            char out[17];
            for (int i = 15; i >= 0; i--) {
                int nib = (int)((fn_res >> (i * 4)) & 0xf);
                out[15 - i] = (char)(nib < 10 ? ('0' + nib) : ('a' + nib - 10));
            }
            out[16] = '\n';
            sys_write(1, out, 17);
            sys_exit(0);
        }
        """,
        encoding='utf-8',
    )
    subprocess.run(
        [
            *base,
            '-Wl,-e,_main',
            '-Wl,-rpath,@executable_path',
            *uuid_args,
            str(dylib_out),
            str(main_c),
            '-o',
            str(main_out),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return main_out, dylib_out


def _run_experiment_subprocess(
    binary: Path,
    library_root: Path,
    cache_dir: Path | None,
    tc_enabled: bool = True,
    fast_memory: bool = True,
    guest_args: str = '',
    shared_cache: Path | None = None,
    native_runtime: bool = False,
) -> dict:
    env = dict(os.environ)
    env['PYTHONPATH'] = f'/root/macrun-tools/arm64-deps:{WSL_DIR}'
    if tc_enabled:
        env['LUMENWING_TC_CACHE'] = '1'
    else:
        env.pop('LUMENWING_TC_CACHE', None)
    if cache_dir is not None:
        env['LUMENWING_TC_DIR'] = str(cache_dir)
    else:
        env.pop('LUMENWING_TC_DIR', None)
    if fast_memory:
        env['LUMENWING_FAST_MEMORY'] = '1'
    else:
        env.pop('LUMENWING_FAST_MEMORY', None)
    if guest_args:
        env['LUMENWING_GUEST_ARGS'] = guest_args
    else:
        env.pop('LUMENWING_GUEST_ARGS', None)

    cmd = [
        sys.executable,
        '-W',
        'ignore',
        str(EXPERIMENT),
        str(binary),
        '--library-root',
        str(library_root),
        '--host-bridge',
    ]
    if shared_cache is not None:
        cmd.extend(['--shared-cache', str(shared_cache), '--unsigned-pac'])
    if native_runtime:
        cmd.extend(['--native-runtime', '--memory-mb', '1024', '--instructions', '1000000000', '--timeout-us', '30000000'])
    else:
        # Use native_runtime-free fast execution? Note: without --native-runtime, arm64-experiment attaches per-insn UC_HOOK_CODE!
        # Let's check: with --shared-cache --unsigned-pac --native-runtime, no per-insn UC_HOOK_CODE is attached!
        pass

    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


class TranslationCacheTests(unittest.TestCase):
    def test_default_cache_dir_exists_and_flag_gates_activation(self):
        default_dir = tc.default_cache_dir()
        self.assertTrue(str(default_dir).endswith('.macrun-tc'))
        default_dir.mkdir(parents=True, exist_ok=True)
        self.assertTrue(default_dir.is_dir())

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            main_bin, _dylib = _compile_macho_pair(folder)
            res_off = _run_experiment_subprocess(
                main_bin,
                folder,
                cache_dir=folder / 'tc',
                tc_enabled=False,
                shared_cache=SHARED_CACHE,
                native_runtime=True,
            )
            self.assertNotIn('translationCache', res_off)

    @unittest.skipUnless(SHARED_CACHE.is_file(), 'dyld_shared_cache_arm64e required')
    def test_cold_to_warm_persistence_in_default_macrun_tc_dir(self):
        """Persists .mctc files per binary UUID in C:\\Users\\ekfb2\\.macrun-tc and hits warm across ASLR processes."""
        default_dir = tc.default_cache_dir()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            main_bin, dylib_bin = _compile_macho_pair(folder, with_uuid=True)
            main_uuid, main_src = tc.extract_macho_uuid(main_bin.read_bytes())
            dylib_uuid, dylib_src = tc.extract_macho_uuid(dylib_bin.read_bytes())
            self.assertEqual(main_src, 'LC_UUID')
            self.assertEqual(dylib_src, 'LC_UUID')

            main_mctc = default_dir / f'{main_uuid.hex()}.mctc'
            dylib_mctc = default_dir / f'{dylib_uuid.hex()}.mctc'
            for p in (main_mctc, dylib_mctc):
                if p.exists():
                    p.unlink()

            try:
                cold = _run_experiment_subprocess(
                    main_bin,
                    folder,
                    cache_dir=None,  # Uses default /mnt/c/Users/ekfb2/.macrun-tc!
                    tc_enabled=True,
                    fast_memory=True,
                    shared_cache=SHARED_CACHE,
                    native_runtime=True,
                )
                self.assertTrue(main_mctc.is_file(), 'Main executable .mctc was not created in .macrun-tc')
                self.assertTrue(dylib_mctc.is_file(), 'Dylib .mctc was not created in .macrun-tc')
                self.assertGreaterEqual(cold['translationCache']['recorded'], 10)

                warm = _run_experiment_subprocess(
                    main_bin,
                    folder,
                    cache_dir=None,
                    tc_enabled=True,
                    fast_memory=True,
                    shared_cache=SHARED_CACHE,
                    native_runtime=True,
                )
                self.assertEqual(cold['exitCode'], warm['exitCode'])
                self.assertEqual(cold['stdout'], warm['stdout'])
                self.assertEqual(len(warm['stdout'].strip()), 16)
                self.assertGreater(warm['translationCache']['hits'], 500)
                # The fixture binaries are deterministic. Shared-cache startup
                # can legitimately discover blocks through randomized malloc
                # entropy, so validate the owning image rather than a global cap.
                self.assertNotIn(main_uuid.hex(), warm['translationCache']['savedFiles'])
                self.assertNotIn(dylib_uuid.hex(), warm['translationCache']['savedFiles'])
                for saved in warm['translationCache']['savedFiles'].values():
                    self.assertEqual(saved['label'], str(SHARED_CACHE))
                self.assertGreater(warm['translationCache']['relocationsApplied'], 1000)
                self.assertIn(main_uuid.hex(), warm['translationCache']['loadedFiles'])
                self.assertIn(dylib_uuid.hex(), warm['translationCache']['loadedFiles'])
            finally:
                for p in (main_mctc, dylib_mctc):
                    if p.exists():
                        p.unlink()

    @unittest.skipUnless(SHARED_CACHE.is_file(), 'dyld_shared_cache_arm64e required')
    def test_deterministic_serialization_and_branch_merging(self):
        """Two cold runs produce byte-identical .mctc files, and new execution paths merge cleanly."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            tc_a = folder / 'tc_a'
            tc_b = folder / 'tc_b'
            main_bin, dylib_bin = _compile_macho_pair(folder)
            main_uuid, _ = tc.extract_macho_uuid(main_bin.read_bytes())
            dylib_uuid, _ = tc.extract_macho_uuid(dylib_bin.read_bytes())

            r_a = _run_experiment_subprocess(
                main_bin, folder, cache_dir=tc_a, guest_args='a', shared_cache=SHARED_CACHE, native_runtime=True
            )
            r_b = _run_experiment_subprocess(
                main_bin, folder, cache_dir=tc_b, guest_args='a', shared_cache=SHARED_CACHE, native_runtime=True
            )
            self.assertEqual(r_a['stdout'], r_b['stdout'])
            bytes_a = (tc_a / f'{dylib_uuid.hex()}.mctc').read_bytes()
            bytes_b = (tc_b / f'{dylib_uuid.hex()}.mctc').read_bytes()
            self.assertEqual(bytes_a, bytes_b, 'Expected byte-for-byte deterministic .mctc across ASLR runs')

            count_after_a = r_a['translationCache']['savedFiles'][dylib_uuid.hex()]['blockCount']

            # Now execute branch 'b' against tc_a: startup blocks hit warm, branch_b blocks record & merge!
            r_merge = _run_experiment_subprocess(
                main_bin, folder, cache_dir=tc_a, guest_args='b', shared_cache=SHARED_CACHE, native_runtime=True
            )
            self.assertNotEqual(r_a['stdout'], r_merge['stdout'])
            self.assertGreater(r_merge['translationCache']['hits'], 100)
            self.assertGreater(r_merge['translationCache']['recorded'], 0)
            count_after_merge = r_merge['translationCache']['savedFiles'][dylib_uuid.hex()]['blockCount']
            self.assertGreater(count_after_merge, count_after_a)

            # Both fixture binaries must remain byte-identical and fully warm.
            # Shared-cache startup is nondeterministic and is checked separately.
            fixture_files = [tc_a / f'{u.hex()}.mctc' for u in (main_uuid, dylib_uuid)]
            merged_fixture_bytes = [p.read_bytes() for p in fixture_files]
            r_a_warm = _run_experiment_subprocess(
                main_bin, folder, cache_dir=tc_a, guest_args='a', shared_cache=SHARED_CACHE, native_runtime=True
            )
            r_b_warm = _run_experiment_subprocess(
                main_bin, folder, cache_dir=tc_a, guest_args='b', shared_cache=SHARED_CACHE, native_runtime=True
            )
            self.assertEqual(r_a['stdout'], r_a_warm['stdout'])
            self.assertEqual(r_merge['stdout'], r_b_warm['stdout'])
            for result in (r_a_warm, r_b_warm):
                stats = result['translationCache']
                self.assertGreater(stats['hits'], 100)
                for fixture_uuid in (main_uuid, dylib_uuid):
                    self.assertIn(fixture_uuid.hex(), stats['loadedFiles'])
                    self.assertNotIn(fixture_uuid.hex(), stats['savedFiles'])
                for saved in stats['savedFiles'].values():
                    self.assertEqual(saved['label'], str(SHARED_CACHE))
            self.assertEqual([p.read_bytes() for p in fixture_files], merged_fixture_bytes)

    def test_mid_tb_fault_restores_exact_pc_and_dynamic_hook_bypasses_cache(self):
        """Exercises SLEB128 encode_search PC restoration on mid-TB page fault and UC_HOOK_CODE bypass."""
        import arm64_fast_memory
        from unicorn import UC_HOOK_MEM_READ_UNMAPPED

        # TB0 at 0x100000000:
        #   0x00: mov x0, #41
        #   0x04: add x0, x0, #1      -> x0 = 42 before faulting load!
        #   0x08: ldr x2, [x1]        -> faults at PC = 0x100000008 on unmapped page 0x300000000!
        #   0x0c: add x0, x0, x2
        #   0x10: bl 0x100000018
        #   0x14: b 0x100000020 (done)
        # TB1 at 0x100000018 (callee):
        #   0x18: add x0, x0, #10
        #   0x1c: ret
        #   0x20: nop (until)
        insns = [
            0xd2800520,  # mov x0, #41
            0x91000400,  # add x0, x0, #1
            0xf9400022,  # ldr x2, [x1]
            0x8b020000,  # add x0, x0, x2
            0x94000002,  # bl 0x18
            0x14000003,  # b 0x20
            0x91002800,  # callee: add x0, x0, #10
            0xd65f03c0,  # ret
            0xd503201f,  # done: nop
        ]
        code = b''.join(struct.pack('<I', w) for w in insns)
        uuid_bytes = bytes.fromhex('fedcba98765432100123456789abcdef')

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)

            def run_once(hook_callee: bool = False):
                old_fm = os.environ.get('LUMENWING_FAST_MEMORY')
                os.environ['LUMENWING_FAST_MEMORY'] = '1'
                try:
                    u = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
                    u.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
                    fm = arm64_fast_memory.install(u)
                    c = tc.install(u, unsigned_pac=True, cache_dir=cache_dir)
                    u.mem_map(0x100000000, 0x1000, UC_PROT_ALL)
                    u.mem_write(0x100000000, code)
                    u.mem_map(0x200000000, 0x4000, UC_PROT_ALL)
                    u.reg_write(UC_ARM64_REG_SP, 0x200002000)
                    from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_X1

                    u.reg_write(UC_ARM64_REG_X1, 0x300000000)  # Unmapped initially!
                    fault_pcs = []

                    def on_fault(uc_eng, access, address, size, value, user_data):
                        fault_pcs.append(uc_eng.reg_read(UC_ARM64_REG_PC))
                        uc_eng.mem_map(0x300000000, 0x1000, UC_PROT_ALL)
                        uc_eng.mem_write(0x300000000, struct.pack('<Q', 100))
                        return True

                    u.hook_add(UC_HOOK_MEM_READ_UNMAPPED, on_fault)

                    hook_hits = []
                    if hook_callee:
                        u.hook_add(
                            UC_HOOK_CODE,
                            lambda uc_eng, addr, sz, ud: hook_hits.append(addr),
                            begin=0x100000018,
                            end=0x100000018,
                        )

                    c.register_binary(uuid_bytes, 0x100000000, [(0x100000000, 0x100001000)], label='fault-probe')

                    while True:
                        pc_now = u.reg_read(UC_ARM64_REG_PC) or 0x100000000
                        try:
                            u.emu_start(pc_now, 0x100000020)
                            break
                        except Exception as exc:
                            if not fm.handle(exc):
                                raise

                    x0 = u.reg_read(UC_ARM64_REG_X0)
                    st = c.close(flush=True)
                    return x0, fault_pcs, hook_hits, st
                finally:
                    if old_fm is None:
                        os.environ.pop('LUMENWING_FAST_MEMORY', None)
                    else:
                        os.environ['LUMENWING_FAST_MEMORY'] = old_fm

            # 1. Cold run: populates cache
            x0_cold, pcs_cold, _, st_cold = run_once(hook_callee=False)
            self.assertEqual(x0_cold, 152)  # 42 + 100 + 10 (must NOT re-run add x0, x0, #1 twice!)
            self.assertEqual(pcs_cold, [0x100000008])
            self.assertEqual(st_cold['hits'], 0)

            # 2. Warm run: faults mid-TB inside a warm-instantiated TB!
            x0_warm, pcs_warm, _, st_warm = run_once(hook_callee=False)
            self.assertEqual(x0_warm, 152)
            self.assertEqual(pcs_warm, [0x100000008], 'SLEB128 search table failed to restore exact faulting PC')
            self.assertGreaterEqual(st_warm['hits'], 2)
            self.assertEqual(st_warm['recorded'], 0)

            # 3. Warm run WITH dynamic UC_HOOK_CODE on callee (0x100000018):
            # TB0 still hits warm cache, while TB1 (callee) bypasses warm cache and fires the hook!
            x0_hook, pcs_hook, hook_hits, st_hook = run_once(hook_callee=True)
            self.assertEqual(x0_hook, 152)
            self.assertEqual(pcs_hook, [0x100000008])
            self.assertEqual(hook_hits, [0x100000018])
            self.assertGreaterEqual(st_hook['hits'], 1)

    def test_rejection_on_corruption_version_slide_and_no_uuid_recompilation(self):
        """Verifies corrupt CRC, stale Unicorn hash, slid load_base, and modified no-UUID binary are safely rejected."""
        insns = [
            0xd2800960,  # mov x0, #75
            0x14000001,  # b +4 (ends TB0 cleanly before until address!)
            0xd503201f,  # nop (until)
        ]
        code = b''.join(struct.pack('<I', w) for w in insns)
        uuid_bytes = bytes.fromhex('11223344556677889900aabbccddeeff')
        uuid_hex = uuid_bytes.hex()

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            mctc_path = cache_dir / f'{uuid_hex}.mctc'

            def run_at_base(base_addr: int):
                u = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
                u.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
                c = tc.install(u, unsigned_pac=True, cache_dir=cache_dir)
                u.mem_map(base_addr, 0x1000, UC_PROT_ALL)
                u.mem_write(base_addr, code)
                c.register_binary(uuid_bytes, base_addr, [(base_addr, base_addr + 0x1000)], label='reject-test')
                u.emu_start(base_addr, base_addr + 8)
                val = u.reg_read(UC_ARM64_REG_X0)
                st = c.close(flush=True)
                return val, st

            # Populate valid .mctc at 0x100000000
            val0, st0 = run_at_base(0x100000000)
            self.assertEqual(val0, 75)
            valid_bytes = bytearray(mctc_path.read_bytes())

            # Case 1: Flip a bit in payload -> payload-crc-mismatch, heals cleanly
            bad_payload = bytearray(valid_bytes)
            bad_payload[-1] ^= 0x55
            mctc_path.write_bytes(bad_payload)
            val1, st1 = run_at_base(0x100000000)
            self.assertEqual(val1, 75)
            self.assertEqual(st1['hits'], 0)
            self.assertEqual(st1['rejectedFiles'].get(uuid_hex), 'payload-crc-mismatch')

            # Case 2: Flip a bit in header -> header-crc-mismatch
            bad_hdr = bytearray(valid_bytes)
            bad_hdr[10] ^= 0xFF
            mctc_path.write_bytes(bad_hdr)
            val2, st2 = run_at_base(0x100000000)
            self.assertEqual(val2, 75)
            self.assertEqual(st2['hits'], 0)
            self.assertEqual(st2['rejectedFiles'].get(uuid_hex), 'header-crc-mismatch')

            # Case 3: Tamper Unicorn version hash with valid header CRC -> unicorn-version-mismatch
            stale_ver = bytearray(valid_bytes)
            stale_ver[24:56] = b'\xaa' * 32
            import zlib
            new_hdr_crc = zlib.crc32(stale_ver[:104]) & 0xFFFFFFFF
            struct.pack_into('<I', stale_ver, 104, new_hdr_crc)
            mctc_path.write_bytes(stale_ver)
            val3, st3 = run_at_base(0x100000000)
            self.assertEqual(val3, 75)
            self.assertEqual(st3['hits'], 0)
            self.assertEqual(st3['rejectedFiles'].get(uuid_hex), 'unicorn-version-mismatch')

            # Case 4: Restore valid file, but load same binary UUID at a slid base (0x1010000000) -> image-base-mismatch
            mctc_path.write_bytes(valid_bytes)
            val4, st4 = run_at_base(0x1010000000)
            self.assertEqual(val4, 75)
            self.assertEqual(st4['hits'], 0)
            self.assertEqual(st4['rejectedFiles'].get(uuid_hex), 'image-base-mismatch')

            # Case 5: Recompiled Mach-O gets distinct LC_UUID, and zeroed LC_UUID falls back to distinct SHA-256 content digest
            folder_v1 = cache_dir / 'v1'
            folder_v2 = cache_dir / 'v2'
            folder_v1.mkdir()
            folder_v2.mkdir()
            _, dylib_v1 = _compile_macho_pair(folder_v1, extra_define=7, with_uuid=True)
            _, dylib_v2 = _compile_macho_pair(folder_v2, extra_define=13, with_uuid=True)
            raw_v1 = dylib_v1.read_bytes()
            raw_v2 = dylib_v2.read_bytes()
            u1, src1 = tc.extract_macho_uuid(raw_v1)
            u2, src2 = tc.extract_macho_uuid(raw_v2)
            self.assertEqual(src1, 'LC_UUID')
            self.assertEqual(src2, 'LC_UUID')
            self.assertNotEqual(u1, u2)

            fb1, fb_src1 = tc.extract_macho_uuid(raw_v1.replace(u1, b'\x00' * 16, 1))
            fb2, fb_src2 = tc.extract_macho_uuid(raw_v2.replace(u2, b'\x00' * 16, 1))
            self.assertEqual(fb_src1, 'sha256-fallback')
            self.assertEqual(fb_src2, 'sha256-fallback')
            self.assertNotEqual(fb1, fb2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
