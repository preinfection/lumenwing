#!/usr/bin/env python3
"""Tests for Phase 2.A `wsl/metal_buffer_impl.py` and `wsl/metal_heap_impl.py`."""
from __future__ import annotations

import ctypes
from pathlib import Path
import struct
import sys
import unittest

WSL_DIR = Path(__file__).resolve().parents[1]
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from arm64_metal_shim import MTLResourceOptions
from metal_buffer_impl import VulkanBufferImpl
from metal_heap_impl import (
    VkBufferCopy,
    VkBufferCreateInfo,
    VkBufferMemoryBarrier,
    VkCommandBufferAllocateInfo,
    VkCommandPoolCreateInfo,
    VkDeviceCreateInfo,
    VkDeviceQueueCreateInfo,
    VkFenceCreateInfo,
    VkMappedMemoryRange,
    VkMemoryAllocateInfo,
    VkMemoryRequirements,
    VkPhysicalDeviceFeatures,
    VkSubmitInfo,
    VulkanDeviceContext,
    VulkanHeapImpl,
)


class TestMetalBufferAndHeapImpl(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ctx = VulkanDeviceContext(pool_block_size=256 * 1024)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.ctx.close()

    def test_vulkan_struct_sizes(self) -> None:
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(VkDeviceQueueCreateInfo), 40)
            self.assertEqual(ctypes.sizeof(VkPhysicalDeviceFeatures), 220)
            self.assertEqual(ctypes.sizeof(VkDeviceCreateInfo), 72)
            self.assertEqual(ctypes.sizeof(VkBufferCreateInfo), 56)
            self.assertEqual(ctypes.sizeof(VkMemoryRequirements), 24)
            self.assertEqual(ctypes.sizeof(VkMemoryAllocateInfo), 32)
            self.assertEqual(ctypes.sizeof(VkMappedMemoryRange), 40)
            self.assertEqual(ctypes.sizeof(VkCommandPoolCreateInfo), 24)
            self.assertEqual(ctypes.sizeof(VkCommandBufferAllocateInfo), 32)
            self.assertEqual(ctypes.sizeof(VkBufferCopy), 24)
            self.assertEqual(ctypes.sizeof(VkBufferMemoryBarrier), 56)
            self.assertEqual(ctypes.sizeof(VkSubmitInfo), 72)
            self.assertEqual(ctypes.sizeof(VkFenceCreateInfo), 24)

    def test_shared_buffer_length_contents_and_zero_init(self) -> None:
        buf = VulkanBufferImpl.from_length(self.ctx, 1024, options=MTLResourceOptions.StorageModeShared)
        try:
            self.assertGreater(buf.vk_buffer, 0)
            self.assertEqual(buf.length, 1024)
            self.assertGreaterEqual(buf.allocated_size, 1024)
            self.assertGreater(buf.contents, 0)
            self.assertEqual(ctypes.string_at(buf.contents, 1024), bytes(1024))

            payload = b'Hello Vulkan MTLBuffer!'
            ctypes.memmove(buf.contents, payload, len(payload))
            self.assertEqual(buf.read_bytes(0, len(payload)), payload)
        finally:
            buf.destroy()

    def test_managed_buffer_did_modify_range_and_synchronize_resource(self) -> None:
        src = VulkanBufferImpl.from_length(self.ctx, 256, options=MTLResourceOptions.StorageModeManaged)
        dst = VulkanBufferImpl.from_length(self.ctx, 256, options=MTLResourceOptions.StorageModeManaged)
        try:
            self.assertGreater(src.contents, 0)
            pattern = bytes(range(64))
            ctypes.memmove(src.contents + 32, pattern, len(pattern))
            src.did_modify_range(32, len(pattern))
            self.assertEqual(src.modified_ranges, [(32, 64)])

            # GPU copy from src -> dst, then synchronize dst for CPU read via contents
            src.copy_to_buffer(dst, 32, 64, 64)
            dst.synchronize_resource()
            self.assertEqual(dst.sync_count, 1)
            self.assertEqual(ctypes.string_at(dst.contents + 64, 64), pattern)

            # GPU fill on dst, then synchronize_resource -> verify via raw contents pointer
            dst.gpu_fill_u32(0xDEADBEEF, offset=0, size=64)
            dst.synchronize_resource()
            words = struct.unpack('<16I', ctypes.string_at(dst.contents, 64))
            self.assertEqual(words, (0xDEADBEEF,) * 16)
        finally:
            src.destroy()
            dst.destroy()

    def test_private_buffer_from_bytes_staging_roundtrip(self) -> None:
        secret = b' GPU-private staged payload ' * 16
        priv = VulkanBufferImpl.from_bytes(
            self.ctx,
            secret,
            len(secret),
            options=MTLResourceOptions.StorageModePrivate,
        )
        readback = VulkanBufferImpl.from_length(
            self.ctx,
            len(secret),
            options=MTLResourceOptions.StorageModeShared,
        )
        try:
            self.assertEqual(priv.contents, 0)
            self.assertEqual(priv.length, len(secret))
            priv.copy_to_buffer(readback, 0, 0, len(secret))
            readback.synchronize_resource()
            self.assertEqual(ctypes.string_at(readback.contents, len(secret)), secret)
        finally:
            priv.destroy()
            readback.destroy()

    def test_vma_pool_suballocation_coalescing_and_dedicated_fallback(self) -> None:
        # Three suballocations share the same underlying VkDeviceMemory slab
        b1 = VulkanBufferImpl.from_length(self.ctx, 4096, options=MTLResourceOptions.StorageModeShared)
        b2 = VulkanBufferImpl.from_length(self.ctx, 4096, options=MTLResourceOptions.StorageModeShared)
        b3 = VulkanBufferImpl.from_length(self.ctx, 4096, options=MTLResourceOptions.StorageModeShared)
        try:
            self.assertEqual(b1.allocation.device_memory, b2.allocation.device_memory)
            self.assertEqual(b2.allocation.device_memory, b3.allocation.device_memory)
            self.assertNotEqual(b1.contents, b2.contents)
            self.assertFalse(b1.allocation.dedicated)
        finally:
            b1.destroy()
            b2.destroy()
            b3.destroy()

        # Oversized allocation (> pool_block_size // 2 == 128 KiB) uses dedicated VkDeviceMemory
        big = VulkanBufferImpl.from_length(self.ctx, 192 * 1024, options=MTLResourceOptions.StorageModeShared)
        try:
            self.assertTrue(big.allocation.dedicated)
            self.assertGreater(big.contents, 0)
        finally:
            big.destroy()

    def test_mtlheap_automatic_coalescing_and_placement_aliasing(self) -> None:
        auto_heap = VulkanHeapImpl(
            self.ctx,
            size=65536,
            storage_mode=VulkanHeapImpl.STORAGE_SHARED,
            heap_type=VulkanHeapImpl.HEAP_TYPE_AUTOMATIC,
        )
        try:
            full_avail = auto_heap.max_available_size_with_alignment(256)
            self.assertEqual(full_avail, 65536)
            a = auto_heap.new_buffer(8192)
            b = auto_heap.new_buffer(8192)
            self.assertGreaterEqual(auto_heap.used_size, 16384)
            a.destroy()
            b.destroy()
            self.assertEqual(auto_heap.used_size, 0)
            self.assertEqual(auto_heap.max_available_size_with_alignment(256), 65536)
        finally:
            auto_heap.destroy()

        # Placement heap: two buffers placed at offset 0 alias the exact same GPU memory
        place_heap = VulkanHeapImpl(
            self.ctx,
            size=65536,
            storage_mode=VulkanHeapImpl.STORAGE_SHARED,
            heap_type=VulkanHeapImpl.HEAP_TYPE_PLACEMENT,
        )
        try:
            alias1 = place_heap.new_buffer(256, offset=0)
            alias2 = place_heap.new_buffer(256, offset=0)
            try:
                alias1.write_bytes(0, b'ALIASED!')
                self.assertEqual(alias2.read_bytes(0, 8), b'ALIASED!')
            finally:
                alias1.destroy()
                alias2.destroy()
        finally:
            place_heap.destroy()


if __name__ == '__main__':
    unittest.main(verbosity=2)
