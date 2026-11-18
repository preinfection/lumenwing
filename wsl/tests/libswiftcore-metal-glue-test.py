#!/usr/bin/env python3
"""Part C1 Integration Test: SwiftUI runtime glue (`libswiftCore_additions.so`)
calling `MetalShim` (`arm64_metal_shim.py` + `VulkanDeviceContext` + AIR->SPIR-V)
end-to-end, both via native FFI and via a compiled ARM64 Mach-O Swift/Metal guest!
"""
from __future__ import annotations

import ctypes
import importlib.util
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = WSL_DIR.parent
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from air.parser import build_metallib
from arm64_metal_shim import (
    DummyMetalHarness,
    MTLCommandBufferStatus,
    MTLLoadAction,
    MTLPixelFormat,
    MTLPrimitiveType,
    MTLStoreAction,
    attach_to_bridge,
)

LIBSWIFTCORE_DIR = WSL_DIR / 'gap-stubs' / 'libswiftCore'
LIBSWIFTCORE_SO = LIBSWIFTCORE_DIR / 'libswiftCore_additions.so'

_CREATE_DEV_CB = ctypes.CFUNCTYPE(ctypes.c_void_p)
_CREATE_QUEUE_CB = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)


SWIFTCORE_VS_IR = r'''
source_filename = "swiftui_quad_vs"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @swiftui_quad_vs(i32 %0) {
  %2 = and i32 %0, 1
  %3 = shl i32 %2, 2
  %4 = uitofp i32 %3 to float
  %5 = fadd fast float %4, -1.000000e+00
  %6 = and i32 %0, 2
  %7 = shl i32 %6, 1
  %8 = uitofp i32 %7 to float
  %9 = fadd fast float %8, -1.000000e+00
  %10 = insertelement <4 x float> <float poison, float poison, float 0.000000e+00, float 1.000000e+00>, float %5, i64 0
  %11 = insertelement <4 x float> %10, float %9, i64 1
  ret <4 x float> %11
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.vertex = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @swiftui_quad_vs, !3, !5}
!3 = !{!4}
!4 = !{!"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"position"}
!5 = !{!6}
!6 = !{i32 0, !"air.vertex_id", !"air.arg_type_name", !"uint", !"air.arg_name", !"vid"}
'''

SWIFTCORE_FS_IR = r'''
source_filename = "swiftui_tint_fs"
target triple = "air64_v26-apple-macosx14.0.0"

define <4 x float> @swiftui_tint_fs(<4 x float> %0) {
  ret <4 x float> <float 0.000000e+00, float 1.000000e+00, float 0.000000e+00, float 1.000000e+00>
}

!air.version = !{!0}
!air.language_version = !{!1}
!air.fragment = !{!2}
!0 = !{i32 2, i32 6, i32 0}
!1 = !{!"Metal", i32 3, i32 1, i32 0}
!2 = !{ptr @swiftui_tint_fs, !3, !5}
!3 = !{!4}
!4 = !{!"air.render_target", i32 0, i32 0, !"air.arg_type_name", !"float4"}
!5 = !{!6}
!6 = !{i32 0, !"air.position", !"air.arg_type_name", !"float4", !"air.arg_name", !"pos", !"air.arg_unused"}
'''


class TestSwiftCoreMetalGlue(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        proc = subprocess.run(['make'], cwd=LIBSWIFTCORE_DIR, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f'Failed to build libswiftCore_additions.so:\n{proc.stderr}')
        cls.swiftcore = ctypes.CDLL(str(LIBSWIFTCORE_SO))

    def test_swiftui_metal_glue_creates_mtldevice_commandqueue_and_renders_on_vulkan(self) -> None:
        """Exercises Part A's SwiftUI Metal glue -> Part B's MetalShim + AIR->SPIR-V + Vulkan."""
        with DummyMetalHarness(use_vulkan=True) as harness:
            def _cb_create_device() -> int:
                return int(harness.dlsym('_MTLCreateSystemDefaultDevice')())

            def _cb_create_queue(dev_handle: int) -> int:
                return int(harness.msg_send(int(dev_handle), 'newCommandQueue'))

            c_dev_cb = _CREATE_DEV_CB(_cb_create_device)
            c_queue_cb = _CREATE_QUEUE_CB(_cb_create_queue)

            reg_fn = self.swiftcore.sc_swiftui_register_metal_driver
            reg_fn.argtypes = [_CREATE_DEV_CB, _CREATE_QUEUE_CB]
            reg_fn.restype = None
            reg_fn(c_dev_cb, c_queue_cb)

            try:
                swiftui_dev_fn = getattr(self.swiftcore, '_$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ')
                swiftui_dev_fn.argtypes = []
                swiftui_dev_fn.restype = ctypes.c_uint64

                swiftui_queue_fn = getattr(self.swiftcore, '_$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ')
                swiftui_queue_fn.argtypes = [ctypes.c_void_p]
                swiftui_queue_fn.restype = ctypes.c_uint64

                dev = int(swiftui_dev_fn())
                self.assertGreater(dev, 0, 'SwiftUI shim failed to acquire MTLDevice')

                queue = int(swiftui_queue_fn(ctypes.c_void_p(dev)))
                self.assertGreater(queue, 0, 'SwiftUI shim failed to create MTLCommandQueue')

                with tempfile.TemporaryDirectory() as tmp:
                    mlib_path = Path(tmp) / 'swiftui_default.metallib'
                    mlib_path.write_bytes(build_metallib([
                        ('swiftui_quad_vs', 'vertex', SWIFTCORE_VS_IR),
                        ('swiftui_tint_fs', 'fragment', SWIFTCORE_FS_IR),
                    ]))
                    lib_h = harness.msg_send(dev, 'newLibraryWithFile:error:', str(mlib_path), 0)
                    self.assertGreater(lib_h, 0)
                    vs_fn = harness.msg_send(lib_h, 'newFunctionWithName:', 'swiftui_quad_vs')
                    fs_fn = harness.msg_send(lib_h, 'newFunctionWithName:', 'swiftui_tint_fs')

                    pdesc = harness.msg_send(harness.objc_class('MTLRenderPipelineDescriptor'), 'new')
                    harness.msg_send(pdesc, 'setVertexFunction:', vs_fn)
                    harness.msg_send(pdesc, 'setFragmentFunction:', fs_fn)
                    ca0 = harness.msg_send(harness.msg_send(pdesc, 'colorAttachments'), 'objectAtIndexedSubscript:', 0)
                    harness.msg_send(ca0, 'setPixelFormat:', MTLPixelFormat.RGBA8Unorm)
                    pso = harness.msg_send(dev, 'newRenderPipelineStateWithDescriptor:error:', pdesc, 0)
                    self.assertGreater(pso, 0)

                    tdesc = harness.msg_send(
                        harness.objc_class('MTLTextureDescriptor'),
                        'texture2DDescriptorWithPixelFormat:width:height:mipmapped:',
                        MTLPixelFormat.RGBA8Unorm, 16, 16, 0,
                    )
                    tex = harness.msg_send(dev, 'newTextureWithDescriptor:', tdesc)
                    rpass = harness.msg_send(harness.objc_class('MTLRenderPassDescriptor'), 'renderPassDescriptor')
                    rca0 = harness.msg_send(harness.msg_send(rpass, 'colorAttachments'), 'objectAtIndexedSubscript:', 0)
                    harness.msg_send(rca0, 'setTexture:', tex)
                    harness.msg_send(rca0, 'setLoadAction:', MTLLoadAction.Clear)
                    harness.msg_send(rca0, 'setStoreAction:', MTLStoreAction.Store)
                    harness.msg_send(rca0, 'setClearColor:', (0.0, 0.0, 0.0, 1.0))

                    cmd_buf = harness.msg_send(queue, 'commandBuffer')
                    enc = harness.msg_send(cmd_buf, 'renderCommandEncoderWithDescriptor:', rpass)
                    harness.msg_send(enc, 'setRenderPipelineState:', pso)
                    harness.msg_send(enc, 'drawPrimitives:vertexStart:vertexCount:', MTLPrimitiveType.Triangle, 0, 3)
                    harness.msg_send(enc, 'endEncoding')
                    harness.msg_send(cmd_buf, 'commit')
                    harness.msg_send(cmd_buf, 'waitUntilCompleted')
                    self.assertEqual(harness.msg_send(cmd_buf, 'status'), MTLCommandBufferStatus.Completed)

                    readback = bytearray(16 * 16 * 4)
                    harness.msg_send(
                        tex, 'getBytes:bytesPerRow:fromRegion:mipmapLevel:',
                        readback, 16 * 4, ((0, 0, 0), (16, 16, 1)), 0,
                    )
                    self.assertEqual(bytes(readback), b'\x00\xff\x00\xff' * (16 * 16))
            finally:
                reg_fn(ctypes.cast(None, _CREATE_DEV_CB), ctypes.cast(None, _CREATE_QUEUE_CB))

    def test_arm64_macho_swift_program_creates_mtldevice_and_commandqueue_e2e(self) -> None:
        """Compiles an ARM64 Mach-O guest importing BOTH `libswiftCore.dylib` Swift symbols
        and `Metal.framework` (`MTLDevice` -> `MTLCommandQueue`), running end-to-end in
        Unicorn with `libswiftCore_additions.so` + `MetalShim` + Vulkan!
        """
        clang_bin = shutil.which('clang-15')
        if not (clang_bin and os.access('/root/macrun-tools/arm64-deps', os.R_OK)):
            self.skipTest('ARM64 Unicorn guest requires /root/macrun-tools/arm64-deps and clang-15')

        if '/root/macrun-tools/arm64-deps' not in sys.path:
            sys.path.insert(0, '/root/macrun-tools/arm64-deps')

        exp_spec = importlib.util.spec_from_file_location('arm64_experiment', WSL_DIR / 'arm64-experiment.py')
        assert exp_spec is not None and exp_spec.loader is not None
        exp = importlib.util.module_from_spec(exp_spec)
        exp_spec.loader.exec_module(exp)

        from arm64_bridge import HostBridge
        from arm64_dyld import Loader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def build(src: str, ext: str, out_name: str, *, dylib: bool = False, install_name: str = '', libs: tuple[Path, ...] = ()) -> Path:
                src_path = root / f'{out_name}.{ext}'
                src_path.write_text(src)
                out_path = root / out_name
                cmd = [clang_bin, '-target', 'arm64-apple-macos11', '-nostdlib', '-fuse-ld=lld', '-O0', '-fdollars-in-identifiers']
                if dylib:
                    cmd += ['-dynamiclib', f'-Wl,-install_name,{install_name}']
                else:
                    cmd += ['-Wl,-e,_main', '-Wl,-rpath,@loader_path']
                cmd += [str(src_path), *(str(p) for p in libs), '-o', str(out_path)]
                proc = subprocess.run(cmd, capture_output=True, text=True)
                if proc.returncode != 0:
                    raise RuntimeError(f'ARM64 Mach-O build failed:\n{proc.stderr}')
                return out_path

            sys_dylib = build(
                '.text\n.globl dyld_stub_binder\ndyld_stub_binder:\n ret\n',
                'S', 'libSystem.dylib', dylib=True, install_name='/usr/lib/libSystem.B.dylib',
            )
            objc_dylib = build(
                '.text\n.globl _objc_msgSend\n_objc_msgSend:\n ret\n.globl _sel_registerName\n_sel_registerName:\n ret\n',
                'S', 'libobjc.dylib', dylib=True, install_name='/usr/lib/libobjc.A.dylib',
            )
            swiftcore_dylib = build(
                '.text\n'
                '.globl _$sSo19_SwiftStdlibVersionasE7currentABvgZ\n'
                '_$sSo19_SwiftStdlibVersionasE7currentABvgZ:\n ret\n'
                '.globl _$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ\n'
                '_$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ:\n ret\n'
                '.globl _$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ\n'
                '_$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ:\n ret\n',
                'S', 'libswiftCore.dylib', dylib=True, install_name='/usr/lib/swift/libswiftCore.dylib',
            )
            metal_dylib = build(
                '.text\n.globl _MTLCreateSystemDefaultDevice\n_MTLCreateSystemDefaultDevice:\n ret\n',
                'S', 'Metal.dylib', dylib=True, install_name='/System/Library/Frameworks/Metal.framework/Versions/A/Metal',
            )

            swift_guest_src = r'''
extern unsigned int $sSo19_SwiftStdlibVersionasE7currentABvgZ(void);
extern void *$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ(void);
extern void *$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ(void *dev);
extern void *sel_registerName(const char *name);
extern void *objc_msgSend(void);

int main(void) {
    /* 1. Verify Swift 6.4 stdlib runtime is active via shimmed libswiftCore */
    unsigned int ver = $sSo19_SwiftStdlibVersionasE7currentABvgZ();
    if (ver != 0x00060400u) return 10;

    /* 2. Acquire MTLDevice & MTLCommandQueue through SwiftUI runtime Metal glue */
    void *dev = $s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ();
    if (!dev) return 11;

    void *queue = $s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ(dev);
    if (!queue) return 12;

    /* 3. Create & commit a real Vulkan-backed MTLCommandBuffer on that queue */
    void *(*msg0)(void *, void *) = (void *(*)(void *, void *))objc_msgSend;
    void *cmd = msg0(queue, sel_registerName("commandBuffer"));
    if (!cmd) return 13;
    msg0(cmd, sel_registerName("commit"));
    unsigned long status = (unsigned long)msg0(cmd, sel_registerName("status"));
    if (status != 4ul) return 14;

    return 77;
}
'''
            exe = build(
                swift_guest_src, 'c', 'swift_metal_smoke',
                libs=(sys_dylib, objc_dylib, swiftcore_dylib, metal_dylib),
            )

            machine = exp.Uc(exp.UC_ARCH_ARM64, exp.UC_MODE_ARM)
            streams = {1: bytearray(), 2: bytearray()}
            bridge = HostBridge(machine, streams)
            shim = attach_to_bridge(bridge, use_vulkan=True)

            c_dev_cb = _CREATE_DEV_CB(lambda: int(shim.call_c_function('MTLCreateSystemDefaultDevice')))
            c_queue_cb = _CREATE_QUEUE_CB(lambda d: int(shim.objc_msg_send(int(d), 'newCommandQueue')))
            reg_fn = self.swiftcore.sc_swiftui_register_metal_driver
            reg_fn.argtypes = [_CREATE_DEV_CB, _CREATE_QUEUE_CB]
            reg_fn.restype = None
            reg_fn(c_dev_cb, c_queue_cb)

            fn_ver = getattr(self.swiftcore, '_$sSo19_SwiftStdlibVersionasE7currentABvgZ')
            fn_ver.argtypes = []
            fn_ver.restype = ctypes.c_uint32
            fn_dev = getattr(self.swiftcore, '_$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ')
            fn_dev.argtypes = []
            fn_dev.restype = ctypes.c_uint64
            fn_queue = getattr(self.swiftcore, '_$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ')
            fn_queue.argtypes = [ctypes.c_void_p]
            fn_queue.restype = ctypes.c_uint64

            from types import SimpleNamespace

            swift_exports: dict[str, int] = {}
            swift_syms = (
                '_$sSo19_SwiftStdlibVersionasE7currentABvgZ',
                '_$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ',
                '_$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ',
            )
            bridge.machine.mem_protect(bridge.CODE, bridge.CODE_SIZE, 7)
            try:
                for sym in swift_syms:
                    thunk_addr = bridge.CODE + len(bridge.calls) * 16
                    bridge.machine.mem_write(thunk_addr, b'\xc0\x03\x5f\xd6')  # ret
                    bridge.calls[thunk_addr] = sym
                    swift_exports[sym] = thunk_addr
            finally:
                bridge.machine.mem_protect(bridge.CODE, bridge.CODE_SIZE, 5)
            bridge.proxies['/usr/lib/swift/libswiftCore.dylib'] = SimpleNamespace(
                path='/usr/lib/swift/libswiftCore.dylib', exports=swift_exports
            )

            prev_invoke = bridge.invoke

            def _swiftcore_and_metal_invoke(name: str, a: int, b: int, c: int, event: dict) -> int:
                if name == '_$sSo19_SwiftStdlibVersionasE7currentABvgZ':
                    return int(fn_ver())
                if name == '_$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ':
                    return int(fn_dev())
                if name == '_$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ':
                    return int(fn_queue(ctypes.c_void_p(a)))
                return prev_invoke(name, a, b, c, event)

            bridge.invoke = _swiftcore_and_metal_invoke

            raw = exe.read_bytes()
            ncmds, _ = struct.unpack_from('<II', raw, 16)
            off = 32
            entry = None
            segments = []
            for _ in range(ncmds):
                cmd, sz = struct.unpack_from('<II', raw, off)
                if cmd == 0x19:
                    vmaddr, vmsize, fileoff, filesize, _maxprot, initprot = struct.unpack_from('<QQQQII', raw, off + 24)
                    if initprot:
                        segments.append((vmaddr, vmsize, fileoff, filesize, initprot))
                        base = vmaddr & ~0xFFF
                        map_sz = ((vmaddr - base + vmsize + 0xFFF) // 0x1000) * 0x1000
                        machine.mem_map(base, map_sz, exp.UC_PROT_ALL)
                        if filesize:
                            machine.mem_write(vmaddr, raw[fileoff:fileoff + filesize])
                        machine.mem_protect(base, map_sz, initprot & 7)
                elif cmd == 0x80000028:
                    entryoff = struct.unpack_from('<Q', raw, off + 8)[0]
                    for vmaddr, vmsize, fileoff, filesize, _prot in segments:
                        if fileoff <= entryoff < fileoff + filesize:
                            entry = vmaddr + entryoff - fileoff
                off += sz

            assert entry is not None
            total = sum(((vmaddr % 0x1000 + vmsize + 0xFFF) // 0x1000) * 0x1000 for vmaddr, vmsize, *_ in segments)
            loader = Loader(machine, exe, root, total, bridge, None)
            bridge.loader = loader
            loader.initialize()

            stack = 0x7000000000
            sentinel = 0x7FFF00000000
            machine.mem_map(stack, 0x40000)
            machine.mem_map(sentinel, 0x1000)
            machine.reg_write(exp.UC_ARM64_REG_SP, stack + 0x3F000)
            machine.reg_write(exp.UC_ARM64_REG_LR, sentinel)

            def on_code(uc, address, size, user_data):
                if address == sentinel:
                    uc.emu_stop()
                    return
                bridge.handle(address)

            try:
                machine.hook_add(exp.UC_HOOK_CODE, on_code)
                machine.emu_start(entry, sentinel, count=50000)
                exit_code = machine.reg_read(exp.UC_ARM64_REG_X0)
                logged = [e.selector for e in shim.call_log]
            finally:
                reg_fn(ctypes.cast(None, _CREATE_DEV_CB), ctypes.cast(None, _CREATE_QUEUE_CB))
                shim.close()

            self.assertEqual(exit_code, 77)
            self.assertEqual(logged, ['MTLCreateSystemDefaultDevice', 'newCommandQueue', 'commandBuffer', 'commit', 'status'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
