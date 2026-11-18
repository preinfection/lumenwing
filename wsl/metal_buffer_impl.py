#!/usr/bin/env python3
"""Real `VkBuffer`-backed `MTLBuffer` implementation for macrun Phase 2.A.

Handles:
- `newBufferWithLength:options:` (`VulkanBufferImpl.from_length`)
- `newBufferWithBytes:length:options:` (`VulkanBufferImpl.from_bytes`)
- `contents` (persistent host-mapped pointer for Shared/Managed; `0` for Private)
- `length` and `allocated_size`
- `didModifyRange:` (`vkFlushMappedMemoryRanges` aligned to `nonCoherentAtomSize`)
- `synchronizeResource` (`VkBufferMemoryBarrier` `SHADER/TRANSFER_WRITE -> HOST_READ`
  + `vkInvalidateMappedMemoryRanges`)
"""
from __future__ import annotations

import ctypes
from typing import Any

try:
    from metal_heap_impl import (
        VK_ACCESS_HOST_READ_BIT,
        VK_ACCESS_HOST_WRITE_BIT,
        VK_ACCESS_INDEX_READ_BIT,
        VK_ACCESS_SHADER_READ_BIT,
        VK_ACCESS_SHADER_WRITE_BIT,
        VK_ACCESS_TRANSFER_READ_BIT,
        VK_ACCESS_TRANSFER_WRITE_BIT,
        VK_ACCESS_UNIFORM_READ_BIT,
        VK_ACCESS_VERTEX_ATTRIBUTE_READ_BIT,
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
        VK_MEMORY_PROPERTY_HOST_CACHED_BIT,
        VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,
        VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
        VK_PIPELINE_STAGE_HOST_BIT,
        VK_PIPELINE_STAGE_TRANSFER_BIT,
        VK_QUEUE_FAMILY_IGNORED,
        VK_SHARING_MODE_EXCLUSIVE,
        VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
        VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
        VkBufferCopy,
        VkBufferCreateInfo,
        VkBufferMemoryBarrier,
        VkMemoryRequirements,
        VulkanAllocation,
        VulkanDeviceContext,
        VulkanError,
        VulkanHeapImpl,
        align_up,
    )
except ImportError:  # pragma: no cover
    from wsl.metal_heap_impl import (
        VK_ACCESS_HOST_READ_BIT,
        VK_ACCESS_HOST_WRITE_BIT,
        VK_ACCESS_INDEX_READ_BIT,
        VK_ACCESS_SHADER_READ_BIT,
        VK_ACCESS_SHADER_WRITE_BIT,
        VK_ACCESS_TRANSFER_READ_BIT,
        VK_ACCESS_TRANSFER_WRITE_BIT,
        VK_ACCESS_UNIFORM_READ_BIT,
        VK_ACCESS_VERTEX_ATTRIBUTE_READ_BIT,
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
        VK_MEMORY_PROPERTY_HOST_CACHED_BIT,
        VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,
        VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
        VK_PIPELINE_STAGE_HOST_BIT,
        VK_PIPELINE_STAGE_TRANSFER_BIT,
        VK_QUEUE_FAMILY_IGNORED,
        VK_SHARING_MODE_EXCLUSIVE,
        VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
        VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
        VkBufferCopy,
        VkBufferCreateInfo,
        VkBufferMemoryBarrier,
        VkMemoryRequirements,
        VulkanAllocation,
        VulkanDeviceContext,
        VulkanError,
        VulkanHeapImpl,
        align_up,
    )


VK_BUFFER_USAGE_TRANSFER_SRC_BIT = 0x00000001
VK_BUFFER_USAGE_TRANSFER_DST_BIT = 0x00000002
VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT = 0x00000010
VK_BUFFER_USAGE_STORAGE_BUFFER_BIT = 0x00000020
VK_BUFFER_USAGE_INDEX_BUFFER_BIT = 0x00000040
VK_BUFFER_USAGE_VERTEX_BUFFER_BIT = 0x00000080
VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT = 0x00000100

DEFAULT_MTLBUFFER_VK_USAGE = (
    VK_BUFFER_USAGE_TRANSFER_SRC_BIT
    | VK_BUFFER_USAGE_TRANSFER_DST_BIT
    | VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT
    | VK_BUFFER_USAGE_STORAGE_BUFFER_BIT
    | VK_BUFFER_USAGE_INDEX_BUFFER_BIT
    | VK_BUFFER_USAGE_VERTEX_BUFFER_BIT
    | VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT
)

MTL_STORAGE_SHARED = 0
MTL_STORAGE_MANAGED = 1
MTL_STORAGE_PRIVATE = 2
MTL_STORAGE_MEMORYLESS = 3


class VulkanBufferImpl:
    """`MTLBuffer`-conforming resource backed by a real `VkBuffer` and `VkDeviceMemory`."""

    def __init__(
        self,
        ctx: VulkanDeviceContext,
        *,
        vk_buffer: int,
        allocation: VulkanAllocation,
        length: int,
        options: int = 0,
        heap: VulkanHeapImpl | None = None,
        label: str = '',
    ):
        self.ctx = ctx
        self.vk_buffer = int(vk_buffer)
        self.allocation = allocation
        self.length = max(0, int(length))
        self.options = int(options)
        self.heap = heap
        self.label = label
        self.purgeable_state = 2  # MTLPurgeableStateNonVolatile
        self.is_aliasable = False
        self.modified_ranges: list[tuple[int, int]] = []
        self.sync_count: int = 0

    # -- Factory Constructors (Metal entry points) --------------------------

    @classmethod
    def from_length(
        cls,
        ctx: VulkanDeviceContext,
        length: int,
        options: int = 0,
        *,
        usage: int = DEFAULT_MTLBUFFER_VK_USAGE,
        heap: VulkanHeapImpl | None = None,
        heap_offset: int | None = None,
        label: str = '',
    ) -> VulkanBufferImpl:
        req_len = max(0, int(length))
        vk_size = max(16, align_up(req_len, 16))
        storage_mode = (int(options) >> 4) & 0xF

        b_info = VkBufferCreateInfo(
            sType=VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
            pNext=None,
            flags=0,
            size=vk_size,
            usage=usage,
            sharingMode=VK_SHARING_MODE_EXCLUSIVE,
            queueFamilyIndexCount=0,
            pQueueFamilyIndices=None,
        )
        fn_create = ctx.resolve(
            'vkCreateBuffer',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkBufferCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        buf_handle = ctypes.c_uint64(0)
        res = int(fn_create(ctypes.c_void_p(ctx.device), ctypes.byref(b_info), None, ctypes.byref(buf_handle)))
        if res < 0 or not buf_handle.value:
            raise VulkanError('vkCreateBuffer', res if res < 0 else -2)
        vk_buf = int(buf_handle.value)

        fn_reqs = ctx.resolve(
            'vkGetBufferMemoryRequirements',
            None,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.POINTER(VkMemoryRequirements)],
        )
        mem_reqs = VkMemoryRequirements()
        fn_reqs(ctypes.c_void_p(ctx.device), vk_buf, ctypes.byref(mem_reqs))

        try:
            if heap is not None:
                allocation = heap.suballocate(
                    size=int(mem_reqs.size),
                    alignment=int(mem_reqs.alignment),
                    memory_type_bits=int(mem_reqs.memoryTypeBits),
                    offset=heap_offset,
                )
            else:
                if storage_mode == MTL_STORAGE_PRIVATE:
                    req_flags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
                    pref_flags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
                    map_host = False
                elif storage_mode == MTL_STORAGE_MANAGED:
                    req_flags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT
                    pref_flags = VK_MEMORY_PROPERTY_HOST_CACHED_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
                    map_host = True
                else:
                    req_flags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
                    pref_flags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT | VK_MEMORY_PROPERTY_HOST_CACHED_BIT
                    map_host = True

                allocation = ctx.allocator.allocate(
                    size=int(mem_reqs.size),
                    alignment=int(mem_reqs.alignment),
                    memory_type_bits=int(mem_reqs.memoryTypeBits),
                    required_flags=req_flags,
                    preferred_flags=pref_flags,
                    map_host=map_host,
                )

            fn_bind = ctx.resolve(
                'vkBindBufferMemory',
                ctypes.c_int32,
                [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64],
            )
            res = int(fn_bind(ctypes.c_void_p(ctx.device), vk_buf, allocation.device_memory, allocation.offset))
            if res < 0:
                allocation.free()
                raise VulkanError('vkBindBufferMemory', res)
        except Exception:
            fn_destroy = ctx.resolve('vkDestroyBuffer', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            fn_destroy(ctypes.c_void_p(ctx.device), vk_buf, None)
            raise

        # Zero-initialize newly created host-visible buffer ranges to match Metal semantics
        if allocation.mapped_ptr and req_len > 0 and heap_offset is None:
            ctypes.memset(allocation.mapped_ptr, 0, req_len)
            allocation.flush(0, req_len)

        return cls(
            ctx,
            vk_buffer=vk_buf,
            allocation=allocation,
            length=req_len,
            options=options,
            heap=heap,
            label=label,
        )

    @classmethod
    def from_bytes(
        cls,
        ctx: VulkanDeviceContext,
        source: bytes | bytearray | memoryview | int,
        length: int,
        options: int = 0,
        *,
        label: str = '',
    ) -> VulkanBufferImpl:
        req_len = max(0, int(length))
        if isinstance(source, int):
            raw = ctypes.string_at(source, req_len) if source and req_len > 0 else bytes(req_len)
        else:
            raw_mv = memoryview(source)
            if len(raw_mv) < req_len:
                padded = bytearray(req_len)
                padded[:len(raw_mv)] = raw_mv
                raw = bytes(padded)
            else:
                raw = bytes(raw_mv[:req_len])

        buf = cls.from_length(ctx, req_len, options=options, label=label)
        if req_len == 0:
            return buf

        if buf.contents:
            ctypes.memmove(buf.contents, raw, req_len)
            buf.allocation.flush(0, req_len)
        else:
            # Private (`DEVICE_LOCAL` unmapped) buffer: stage upload via `vkCmdCopyBuffer`
            staging = cls.from_length(ctx, req_len, options=0)
            try:
                ctypes.memmove(staging.contents, raw, req_len)
                staging.allocation.flush(0, req_len)
                staging.copy_to_buffer(buf, 0, 0, req_len)
            finally:
                staging.destroy()
        return buf

    # -- MTLBuffer / MTLResource Properties & Operations --------------------

    @property
    def storage_mode(self) -> int:
        return (self.options >> 4) & 0xF

    @property
    def cpu_cache_mode(self) -> int:
        return self.options & 0xF

    @property
    def hazard_tracking_mode(self) -> int:
        return (self.options >> 8) & 0xF

    @property
    def allocated_size(self) -> int:
        return int(self.allocation.size)

    @property
    def heap_offset(self) -> int:
        return int(self.allocation.offset) if self.heap is not None else 0

    @property
    def contents(self) -> int:
        if self.storage_mode == MTL_STORAGE_PRIVATE:
            return 0
        return int(self.allocation.mapped_ptr)

    @property
    def gpu_address(self) -> int:
        # Fallback deterministic GPU handle token when BDA is not explicitly queried
        return self.contents if self.contents else (0x6200000000 | (self.vk_buffer & 0xFFFFFFFF))

    def did_modify_range(self, location: int, length: int) -> None:
        """`-[MTLBuffer didModifyRange:]` — flush CPU writes for GPU visibility."""
        if length <= 0 or self.length == 0:
            return
        clamped_loc = max(0, min(int(location), self.length))
        clamped_len = max(0, min(int(length), self.length - clamped_loc))
        self.modified_ranges.append((clamped_loc, clamped_len))
        if self.contents:
            self.allocation.flush(clamped_loc, clamped_len)

    def record_synchronize(self, cmd_buf: int) -> None:
        """Record a `VkBufferMemoryBarrier` making GPU writes visible to `HOST_READ`."""
        barrier = VkBufferMemoryBarrier(
            sType=VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
            pNext=None,
            srcAccessMask=VK_ACCESS_SHADER_WRITE_BIT | VK_ACCESS_TRANSFER_WRITE_BIT,
            dstAccessMask=VK_ACCESS_HOST_READ_BIT,
            srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
            dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
            buffer=self.vk_buffer,
            offset=0,
            size=max(16, align_up(self.length, 16)),
        )
        fn_barrier = self.ctx.resolve(
            'vkCmdPipelineBarrier',
            None,
            [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_uint32, ctypes.c_void_p,
                ctypes.c_uint32, ctypes.POINTER(VkBufferMemoryBarrier),
                ctypes.c_uint32, ctypes.c_void_p,
            ],
        )
        fn_barrier(
            ctypes.c_void_p(cmd_buf),
            VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
            VK_PIPELINE_STAGE_HOST_BIT,
            0,
            0, None,
            1, ctypes.byref(barrier),
            0, None,
        )

    def synchronize_resource(self, cmd_buf: int | None = None) -> None:
        """`-[MTLBlitCommandEncoder synchronizeResource:]` for Managed/Shared buffers."""
        self.sync_count += 1
        if cmd_buf is not None:
            self.record_synchronize(cmd_buf)
            return
        self.ctx.submit_one_time_commands(self.record_synchronize)
        if self.contents and self.length > 0:
            self.allocation.invalidate(0, self.length)

    def finalize_host_visibility(self) -> None:
        if self.contents and self.length > 0:
            self.allocation.invalidate(0, self.length)

    # -- Host & GPU Data Helpers --------------------------------------------

    def write_bytes(self, offset: int, data: bytes | bytearray | memoryview) -> None:
        mv = memoryview(data)
        if len(mv) == 0:
            return
        if offset < 0 or offset + len(mv) > self.length:
            raise ValueError(f'Buffer write [{offset}, {offset + len(mv)}) exceeds length {self.length}')
        if self.contents:
            raw = bytes(mv)
            ctypes.memmove(self.contents + offset, raw, len(raw))
            self.allocation.flush(offset, len(raw))
        else:
            staging = VulkanBufferImpl.from_bytes(self.ctx, mv, len(mv), options=0)
            try:
                staging.copy_to_buffer(self, 0, offset, len(mv))
            finally:
                staging.destroy()

    def read_bytes(self, offset: int = 0, size: int | None = None) -> bytes:
        n = (self.length - offset) if size is None else int(size)
        if n <= 0:
            return b''
        if offset < 0 or offset + n > self.length:
            raise ValueError(f'Buffer read [{offset}, {offset + n}) exceeds length {self.length}')
        if self.contents:
            self.allocation.invalidate(offset, n)
            return ctypes.string_at(self.contents + offset, n)

        staging = VulkanBufferImpl.from_length(self.ctx, n, options=0)
        try:
            self.copy_to_buffer(staging, offset, 0, n)
            staging.allocation.invalidate(0, n)
            return ctypes.string_at(staging.contents, n)
        finally:
            staging.destroy()

    def copy_to_buffer(self, dst: VulkanBufferImpl, src_offset: int, dst_offset: int, size: int) -> None:
        if size <= 0:
            return
        fn_copy = self.ctx.resolve(
            'vkCmdCopyBuffer',
            None,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(VkBufferCopy)],
        )
        fn_barrier = self.ctx.resolve(
            'vkCmdPipelineBarrier',
            None,
            [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_uint32, ctypes.c_void_p,
                ctypes.c_uint32, ctypes.POINTER(VkBufferMemoryBarrier),
                ctypes.c_uint32, ctypes.c_void_p,
            ],
        )

        def _record(cmd: int) -> None:
            region = VkBufferCopy(srcOffset=src_offset, dstOffset=dst_offset, size=size)
            fn_copy(ctypes.c_void_p(cmd), self.vk_buffer, dst.vk_buffer, 1, ctypes.byref(region))
            post = VkBufferMemoryBarrier(
                sType=VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
                pNext=None,
                srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,
                dstAccessMask=(
                    VK_ACCESS_HOST_READ_BIT
                    | VK_ACCESS_SHADER_READ_BIT
                    | VK_ACCESS_VERTEX_ATTRIBUTE_READ_BIT
                    | VK_ACCESS_INDEX_READ_BIT
                    | VK_ACCESS_UNIFORM_READ_BIT
                ),
                srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
                dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
                buffer=dst.vk_buffer,
                offset=dst_offset,
                size=size,
            )
            fn_barrier(
                ctypes.c_void_p(cmd),
                VK_PIPELINE_STAGE_TRANSFER_BIT,
                VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                0,
                0, None,
                1, ctypes.byref(post),
                0, None,
            )

        self.ctx.submit_one_time_commands(_record)

    def gpu_fill_u32(self, value_u32: int, *, offset: int = 0, size: int | None = None) -> None:
        """Fill buffer on the GPU via `vkCmdFillBuffer` (4-byte aligned)."""
        fill_bytes = (self.length - offset) if size is None else int(size)
        fill_bytes = align_up(max(4, fill_bytes), 4)
        fn_fill = self.ctx.resolve(
            'vkCmdFillBuffer',
            None,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32],
        )
        self.ctx.submit_one_time_commands(
            lambda cmd: fn_fill(ctypes.c_void_p(cmd), self.vk_buffer, offset, fill_bytes, value_u32 & 0xFFFFFFFF)
        )

    def destroy(self) -> None:
        if self.vk_buffer and self.ctx.device:
            fn_destroy = self.ctx.resolve('vkDestroyBuffer', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            fn_destroy(ctypes.c_void_p(self.ctx.device), self.vk_buffer, None)
            self.vk_buffer = 0
        self.allocation.free()

    def __del__(self) -> None:
        try:
            self.destroy()
        except Exception:
            pass
