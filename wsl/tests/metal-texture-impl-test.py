#!/usr/bin/env python3
"""Tests for Phase 2.A `wsl/metal_texture_impl.py` (`VkImage` + `VkImageView`)."""
from __future__ import annotations

import ctypes
from pathlib import Path
import struct
import sys
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from arm64_metal_shim import MTLPixelFormat, MTLTextureType, MTLTextureUsage
from metal_heap_impl import (
    VkBufferImageCopy,
    VkImageCreateInfo,
    VkImageMemoryBarrier,
    VkImageViewCreateInfo,
    VulkanDeviceContext,
    VulkanHeapImpl,
)
from metal_texture_impl import VulkanTextureImpl


class TestMetalTextureImpl(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = VulkanDeviceContext()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.ctx.close()

    def test_vulkan_image_struct_sizes(self) -> None:
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(VkImageCreateInfo), 88)
            self.assertEqual(ctypes.sizeof(VkImageViewCreateInfo), 80)
            self.assertEqual(ctypes.sizeof(VkBufferImageCopy), 56)
            self.assertEqual(ctypes.sizeof(VkImageMemoryBarrier), 72)

    def test_2d_rgba8_and_bgra8_replace_region_and_get_bytes_exact(self) -> None:
        for pf in (MTLPixelFormat.RGBA8Unorm, MTLPixelFormat.BGRA8Unorm):
            tex = VulkanTextureImpl.from_descriptor(
                self.ctx,
                {
                    'textureType': MTLTextureType.Type2D,
                    'pixelFormat': pf,
                    'width': 32,
                    'height': 24,
                    'mipmapLevelCount': 1,
                    'usage': MTLTextureUsage.ShaderRead | MTLTextureUsage.RenderTarget,
                },
            )
            try:
                self.assertGreater(tex.vk_image, 0)
                self.assertGreater(tex.vk_image_view, 0)
                self.assertGreater(tex.allocated_size, 0)

                pixels = bytes(((x * 7 + y * 13 + c * 53) & 0xFF) for y in range(24) for x in range(32) for c in range(4))
                tex.replace_region(((0, 0, 0), (32, 24, 1)), 0, pixels, 32 * 4)

                out = bytearray(32 * 24 * 4)
                returned = tex.get_bytes(out, 32 * 4, ((0, 0, 0), (32, 24, 1)), 0)
                self.assertEqual(returned, pixels)
                self.assertEqual(bytes(out), pixels)
            finally:
                tex.destroy()

    def test_subregion_patch_and_padded_row_stride(self) -> None:
        tex = VulkanTextureImpl.from_descriptor(
            self.ctx,
            {'pixelFormat': MTLPixelFormat.RGBA8Unorm, 'width': 16, 'height': 16},
        )
        try:
            # Fill entire 16x16 with solid blue (0, 0, 255, 255)
            blue = b'\x00\x00\xff\xff' * (16 * 16)
            tex.replace_region(((0, 0, 0), (16, 16, 1)), 0, blue, 16 * 4)

            # Patch a 4x3 box at (5, 6) with red (255, 0, 0, 255) using an unaligned 37-byte row stride
            src_stride = 37
            red_row = b'\xff\x00\x00\xff' * 4 + b'\xaa' * (src_stride - 16)
            red_padded = red_row * 3
            tex.replace_region(((5, 6, 0), (4, 3, 1)), 0, red_padded, src_stride)

            # Read back the patched 4x3 box with a 29-byte destination row stride
            dst_stride = 29
            dst_buf = bytearray(dst_stride * 3)
            tex.get_bytes(dst_buf, dst_stride, ((5, 6, 0), (4, 3, 1)), 0)
            for row in range(3):
                self.assertEqual(bytes(dst_buf[row * dst_stride:row * dst_stride + 16]), b'\xff\x00\x00\xff' * 4)

            # Verify untouched pixel (0, 0) is still blue while (5, 6) is red
            full = tex.get_bytes(None, 16 * 4, None, 0)
            self.assertEqual(full[0:4], b'\x00\x00\xff\xff')
            idx_5_6 = (6 * 16 + 5) * 4
            self.assertEqual(full[idx_5_6:idx_5_6 + 4], b'\xff\x00\x00\xff')
        finally:
            tex.destroy()

    def test_multi_mipmap_levels_and_heap_backed_rgba16f(self) -> None:
        heap = VulkanHeapImpl(
            self.ctx,
            size=512 * 1024,
            storage_mode=VulkanHeapImpl.STORAGE_PRIVATE,
        )
        try:
            tex = heap.new_texture(
                {
                    'pixelFormat': MTLPixelFormat.RGBA16Float,
                    'width': 16,
                    'height': 16,
                    'mipmapLevelCount': 3,
                }
            )
            try:
                # Populate mip 0 (16x16), mip 1 (8x8), mip 2 (4x4) with distinct half-float patterns
                mip0 = struct.pack('<4e', 1.0, 0.0, 0.0, 1.0) * (16 * 16)
                mip1 = struct.pack('<4e', 0.0, 1.0, 0.0, 1.0) * (8 * 8)
                mip2 = struct.pack('<4e', 0.0, 0.0, 1.0, 1.0) * (4 * 4)

                tex.replace_region(None, 0, mip0, 16 * 8)
                tex.replace_region(None, 1, mip1, 8 * 8)
                tex.replace_region(None, 2, mip2, 4 * 8)

                self.assertEqual(tex.get_bytes(None, 16 * 8, None, 0), mip0)
                self.assertEqual(tex.get_bytes(None, 8 * 8, None, 1), mip1)
                self.assertEqual(tex.get_bytes(None, 4 * 8, None, 2), mip2)
            finally:
                tex.destroy()
        finally:
            heap.destroy()


if __name__ == '__main__':
    unittest.main(verbosity=2)
