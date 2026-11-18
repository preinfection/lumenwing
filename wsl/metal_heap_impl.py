#!/usr/bin/env python3
"""Vulkan logical device context, VMA-style memory pool, and real `MTLHeap`.

Provides:
- `VulkanDeviceContext`: wraps `VulkanBridge` (`VkInstance` + `VkPhysicalDevice`),
  creates a logical `VkDevice`, primary graphics+compute `VkQueue`, resettable
  `VkCommandPool`, default `VkSampler`, and fenced one-shot command submission.
- `VulkanMemoryPool` / `VulkanMemoryBlock` / `VulkanAllocation`: Vulkan Memory
  Allocator (VMA)-equivalent pooled block suballocator with alignment-aware
  splitting, immediate neighbor coalescing on free, persistent host mapping per
  `VkDeviceMemory` block, `nonCoherentAtomSize`-aligned flush/invalidate, and
  automatic dedicated-allocation fallback for oversized resources.
- `VulkanHeapImpl`: `MTLHeap`-conforming pooled/placement heap backed by a real
  `VkDeviceMemory` allocation supporting both `MTLHeapTypeAutomatic` (free-list
  suballocation) and `MTLHeapTypePlacement` (explicit byte-offset aliasing).
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import struct
from typing import Any, Callable

try:
    from vulkan_bridge import (
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
        VK_MEMORY_PROPERTY_HOST_CACHED_BIT,
        VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,
        VK_SUCCESS,
        VkExtent3D,
        VkPhysicalDeviceMemoryProperties,
        VkPhysicalDeviceProperties,
        VulkanBridge,
        VulkanError,
    )
except ImportError:  # pragma: no cover
    from wsl.vulkan_bridge import (
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
        VK_MEMORY_PROPERTY_HOST_CACHED_BIT,
        VK_MEMORY_PROPERTY_HOST_COHERENT_BIT,
        VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT,
        VK_SUCCESS,
        VkExtent3D,
        VkPhysicalDeviceMemoryProperties,
        VkPhysicalDeviceProperties,
        VulkanBridge,
        VulkanError,
    )


# ---------------------------------------------------------------------------
# Vulkan 1.0 - 1.3 Structure Types & Constants for Resource/Command Operations
# ---------------------------------------------------------------------------

VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO = 2
VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO = 3
VK_STRUCTURE_TYPE_SUBMIT_INFO = 4
VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO = 5
VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE = 6
VK_STRUCTURE_TYPE_FENCE_CREATE_INFO = 8
VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO = 12
VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO = 14
VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO = 15
VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO = 16
VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO = 31
VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO = 39
VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO = 40
VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO = 42
VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER = 44
VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER = 45

VK_WHOLE_SIZE = 0xFFFFFFFFFFFFFFFF
VK_QUEUE_FAMILY_IGNORED = 0xFFFFFFFF

VK_SHARING_MODE_EXCLUSIVE = 0

VK_COMMAND_POOL_CREATE_TRANSIENT_BIT = 0x00000001
VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT = 0x00000002
VK_COMMAND_BUFFER_LEVEL_PRIMARY = 0
VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT = 0x00000001

VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT = 0x00000001
VK_PIPELINE_STAGE_VERTEX_INPUT_BIT = 0x00000004
VK_PIPELINE_STAGE_VERTEX_SHADER_BIT = 0x00000008
VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT = 0x00000080
VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT = 0x00000400
VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT = 0x00000800
VK_PIPELINE_STAGE_TRANSFER_BIT = 0x00001000
VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT = 0x00002000
VK_PIPELINE_STAGE_HOST_BIT = 0x00004000
VK_PIPELINE_STAGE_ALL_GRAPHICS_BIT = 0x00008000
VK_PIPELINE_STAGE_ALL_COMMANDS_BIT = 0x00010000

VK_ACCESS_INDEX_READ_BIT = 0x00000002
VK_ACCESS_VERTEX_ATTRIBUTE_READ_BIT = 0x00000004
VK_ACCESS_UNIFORM_READ_BIT = 0x00000008
VK_ACCESS_SHADER_READ_BIT = 0x00000020
VK_ACCESS_SHADER_WRITE_BIT = 0x00000040
VK_ACCESS_COLOR_ATTACHMENT_READ_BIT = 0x00000080
VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT = 0x00000100
VK_ACCESS_TRANSFER_READ_BIT = 0x00000800
VK_ACCESS_TRANSFER_WRITE_BIT = 0x00001000
VK_ACCESS_HOST_READ_BIT = 0x00002000
VK_ACCESS_HOST_WRITE_BIT = 0x00004000
VK_ACCESS_MEMORY_READ_BIT = 0x00008000
VK_ACCESS_MEMORY_WRITE_BIT = 0x00010000

VK_FILTER_NEAREST = 0
VK_FILTER_LINEAR = 1
VK_SAMPLER_MIPMAP_MODE_NEAREST = 0
VK_SAMPLER_MIPMAP_MODE_LINEAR = 1
VK_SAMPLER_ADDRESS_MODE_REPEAT = 0
VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE = 2


# ---------------------------------------------------------------------------
# Vulkan ctypes ABI Structures (verified byte-exact against vulkan_core.h)
# ---------------------------------------------------------------------------

class VkDeviceQueueCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('queueFamilyIndex', ctypes.c_uint32),
        ('queueCount', ctypes.c_uint32),
        ('pQueuePriorities', ctypes.POINTER(ctypes.c_float)),
    ]


class VkPhysicalDeviceFeatures(ctypes.Structure):
    # 55 VkBool32 feature flags = 220 bytes.
    _fields_ = [('flags', ctypes.c_uint32 * 55)]


class VkDeviceCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('queueCreateInfoCount', ctypes.c_uint32),
        ('pQueueCreateInfos', ctypes.POINTER(VkDeviceQueueCreateInfo)),
        ('enabledLayerCount', ctypes.c_uint32),
        ('ppEnabledLayerNames', ctypes.POINTER(ctypes.c_char_p)),
        ('enabledExtensionCount', ctypes.c_uint32),
        ('ppEnabledExtensionNames', ctypes.POINTER(ctypes.c_char_p)),
        ('pEnabledFeatures', ctypes.POINTER(VkPhysicalDeviceFeatures)),
    ]


class VkMemoryRequirements(ctypes.Structure):
    _fields_ = [
        ('size', ctypes.c_uint64),
        ('alignment', ctypes.c_uint64),
        ('memoryTypeBits', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
    ]


class VkMemoryAllocateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('allocationSize', ctypes.c_uint64),
        ('memoryTypeIndex', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
    ]


class VkMappedMemoryRange(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('memory', ctypes.c_uint64),
        ('offset', ctypes.c_uint64),
        ('size', ctypes.c_uint64),
    ]


class VkBufferCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('size', ctypes.c_uint64),
        ('usage', ctypes.c_uint32),
        ('sharingMode', ctypes.c_uint32),
        ('queueFamilyIndexCount', ctypes.c_uint32),
        ('pQueueFamilyIndices', ctypes.POINTER(ctypes.c_uint32)),
    ]


class VkImageCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('imageType', ctypes.c_uint32),
        ('format', ctypes.c_uint32),
        ('extent', VkExtent3D),
        ('mipLevels', ctypes.c_uint32),
        ('arrayLayers', ctypes.c_uint32),
        ('samples', ctypes.c_uint32),
        ('tiling', ctypes.c_uint32),
        ('usage', ctypes.c_uint32),
        ('sharingMode', ctypes.c_uint32),
        ('queueFamilyIndexCount', ctypes.c_uint32),
        ('_pad0', ctypes.c_uint32),
        ('pQueueFamilyIndices', ctypes.POINTER(ctypes.c_uint32)),
        ('initialLayout', ctypes.c_uint32),
        ('_pad1', ctypes.c_uint32),
    ]


class VkComponentMapping(ctypes.Structure):
    _fields_ = [
        ('r', ctypes.c_uint32),
        ('g', ctypes.c_uint32),
        ('b', ctypes.c_uint32),
        ('a', ctypes.c_uint32),
    ]


class VkImageSubresourceRange(ctypes.Structure):
    _fields_ = [
        ('aspectMask', ctypes.c_uint32),
        ('baseMipLevel', ctypes.c_uint32),
        ('levelCount', ctypes.c_uint32),
        ('baseArrayLayer', ctypes.c_uint32),
        ('layerCount', ctypes.c_uint32),
    ]


class VkImageViewCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('_pad0', ctypes.c_uint32),
        ('image', ctypes.c_uint64),
        ('viewType', ctypes.c_uint32),
        ('format', ctypes.c_uint32),
        ('components', VkComponentMapping),
        ('subresourceRange', VkImageSubresourceRange),
        ('_pad1', ctypes.c_uint32),
    ]


class VkCommandPoolCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('queueFamilyIndex', ctypes.c_uint32),
    ]


class VkCommandBufferAllocateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('commandPool', ctypes.c_uint64),
        ('level', ctypes.c_uint32),
        ('commandBufferCount', ctypes.c_uint32),
    ]


class VkCommandBufferBeginInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('pInheritanceInfo', ctypes.c_void_p),
    ]


class VkBufferCopy(ctypes.Structure):
    _fields_ = [
        ('srcOffset', ctypes.c_uint64),
        ('dstOffset', ctypes.c_uint64),
        ('size', ctypes.c_uint64),
    ]


class VkImageSubresourceLayers(ctypes.Structure):
    _fields_ = [
        ('aspectMask', ctypes.c_uint32),
        ('mipLevel', ctypes.c_uint32),
        ('baseArrayLayer', ctypes.c_uint32),
        ('layerCount', ctypes.c_uint32),
    ]


class VkOffset3D(ctypes.Structure):
    _fields_ = [
        ('x', ctypes.c_int32),
        ('y', ctypes.c_int32),
        ('z', ctypes.c_int32),
    ]


class VkBufferImageCopy(ctypes.Structure):
    _fields_ = [
        ('bufferOffset', ctypes.c_uint64),
        ('bufferRowLength', ctypes.c_uint32),
        ('bufferImageHeight', ctypes.c_uint32),
        ('imageSubresource', VkImageSubresourceLayers),
        ('imageOffset', VkOffset3D),
        ('imageExtent', VkExtent3D),
    ]


class VkBufferMemoryBarrier(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('srcAccessMask', ctypes.c_uint32),
        ('dstAccessMask', ctypes.c_uint32),
        ('srcQueueFamilyIndex', ctypes.c_uint32),
        ('dstQueueFamilyIndex', ctypes.c_uint32),
        ('buffer', ctypes.c_uint64),
        ('offset', ctypes.c_uint64),
        ('size', ctypes.c_uint64),
    ]


class VkImageMemoryBarrier(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('srcAccessMask', ctypes.c_uint32),
        ('dstAccessMask', ctypes.c_uint32),
        ('oldLayout', ctypes.c_uint32),
        ('newLayout', ctypes.c_uint32),
        ('srcQueueFamilyIndex', ctypes.c_uint32),
        ('dstQueueFamilyIndex', ctypes.c_uint32),
        ('image', ctypes.c_uint64),
        ('subresourceRange', VkImageSubresourceRange),
        ('_pad', ctypes.c_uint32),
    ]


class VkSubmitInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('waitSemaphoreCount', ctypes.c_uint32),
        ('_pad0', ctypes.c_uint32),
        ('pWaitSemaphores', ctypes.POINTER(ctypes.c_uint64)),
        ('pWaitDstStageMask', ctypes.POINTER(ctypes.c_uint32)),
        ('commandBufferCount', ctypes.c_uint32),
        ('_pad1', ctypes.c_uint32),
        ('pCommandBuffers', ctypes.POINTER(ctypes.c_void_p)),
        ('signalSemaphoreCount', ctypes.c_uint32),
        ('_pad2', ctypes.c_uint32),
        ('pSignalSemaphores', ctypes.POINTER(ctypes.c_uint64)),
    ]


class VkFenceCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
    ]


class VkSamplerCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('magFilter', ctypes.c_uint32),
        ('minFilter', ctypes.c_uint32),
        ('mipmapMode', ctypes.c_uint32),
        ('addressModeU', ctypes.c_uint32),
        ('addressModeV', ctypes.c_uint32),
        ('addressModeW', ctypes.c_uint32),
        ('mipLodBias', ctypes.c_float),
        ('anisotropyEnable', ctypes.c_uint32),
        ('maxAnisotropy', ctypes.c_float),
        ('compareEnable', ctypes.c_uint32),
        ('compareOp', ctypes.c_uint32),
        ('minLod', ctypes.c_float),
        ('maxLod', ctypes.c_float),
        ('borderColor', ctypes.c_uint32),
        ('unnormalizedCoordinates', ctypes.c_uint32),
    ]


def align_up(value: int, alignment: int) -> int:
    if alignment <= 1:
        return value
    mask = alignment - 1
    return (value + mask) & ~mask


def align_down(value: int, alignment: int) -> int:
    if alignment <= 1:
        return value
    return value & ~(alignment - 1)


# ---------------------------------------------------------------------------
# VulkanDeviceContext
# ---------------------------------------------------------------------------

class VulkanDeviceContext:
    """Owns a logical `VkDevice`, primary `VkQueue`, `VkCommandPool`, and VMA pool."""

    def __init__(
        self,
        bridge: VulkanBridge | None = None,
        *,
        pool_block_size: int = 16 * 1024 * 1024,
    ):
        self._owns_bridge = bridge is None
        self.bridge = bridge if bridge is not None else VulkanBridge()
        if self.bridge.selected_device is None:
            self.bridge.initialize()
        assert self.bridge.selected_device is not None
        self.physical_device = self.bridge.selected_device
        self.queue_family_index = int(self.physical_device.graphics_queue_family or 0)

        self._fn_cache: dict[str, Callable[..., Any]] = {}
        self.device: int = 0
        self.queue: int = 0
        self.command_pool: int = 0
        self.default_sampler: int = 0

        self.memory_properties = VkPhysicalDeviceMemoryProperties()
        self.non_coherent_atom_size: int = 64

        self._get_device_proc_addr: Callable[..., Any] | None = None
        self._init_device()
        self.allocator = VulkanMemoryPool(self, default_block_size=pool_block_size)

    def _init_device(self) -> None:
        # Query memory properties & nonCoherentAtomSize from physical device
        fn_mem = self.bridge._resolve(
            'vkGetPhysicalDeviceMemoryProperties',
            None,
            [ctypes.c_void_p, ctypes.POINTER(VkPhysicalDeviceMemoryProperties)],
            instance=self.bridge.instance,
        )
        fn_mem(ctypes.c_void_p(self.physical_device.handle), ctypes.byref(self.memory_properties))

        fn_props = self.bridge._resolve(
            'vkGetPhysicalDeviceProperties',
            None,
            [ctypes.c_void_p, ctypes.POINTER(VkPhysicalDeviceProperties)],
            instance=self.bridge.instance,
        )
        props = VkPhysicalDeviceProperties()
        fn_props(ctypes.c_void_p(self.physical_device.handle), ctypes.byref(props))
        limits_raw = ctypes.string_at(ctypes.addressof(props.limits), ctypes.sizeof(props.limits))
        atom = struct.unpack_from('<Q', limits_raw, 496)[0]
        self.non_coherent_atom_size = max(1, int(atom or 64))

        priority = ctypes.c_float(1.0)
        q_info = VkDeviceQueueCreateInfo(
            sType=VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
            pNext=None,
            flags=0,
            queueFamilyIndex=self.queue_family_index,
            queueCount=1,
            pQueuePriorities=ctypes.pointer(priority),
        )
        features = VkPhysicalDeviceFeatures()
        d_info = VkDeviceCreateInfo(
            sType=VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
            pNext=None,
            flags=0,
            queueCreateInfoCount=1,
            pQueueCreateInfos=ctypes.pointer(q_info),
            enabledLayerCount=0,
            ppEnabledLayerNames=None,
            enabledExtensionCount=0,
            ppEnabledExtensionNames=None,
            pEnabledFeatures=ctypes.pointer(features),
        )
        fn_create_dev = self.bridge._resolve(
            'vkCreateDevice',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkDeviceCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            instance=self.bridge.instance,
        )
        dev_handle = ctypes.c_void_p(0)
        res = int(fn_create_dev(ctypes.c_void_p(self.physical_device.handle), ctypes.byref(d_info), None, ctypes.byref(dev_handle)))
        if res < 0 or not dev_handle.value:
            raise VulkanError('vkCreateDevice', res if res < 0 else -3)
        self.device = int(dev_handle.value)

        self._get_device_proc_addr = self.bridge._resolve(
            'vkGetDeviceProcAddr',
            ctypes.c_void_p,
            [ctypes.c_void_p, ctypes.c_char_p],
            instance=self.bridge.instance,
            required=False,
        )

        # Fetch primary graphics+compute queue
        fn_get_queue = self.resolve('vkGetDeviceQueue', None, [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)])
        q_handle = ctypes.c_void_p(0)
        fn_get_queue(ctypes.c_void_p(self.device), self.queue_family_index, 0, ctypes.byref(q_handle))
        self.queue = int(q_handle.value or 0)

        # Create resettable command pool
        pool_info = VkCommandPoolCreateInfo(
            sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
            pNext=None,
            flags=VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
            queueFamilyIndex=self.queue_family_index,
        )
        fn_create_pool = self.resolve(
            'vkCreateCommandPool',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkCommandPoolCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        pool_handle = ctypes.c_uint64(0)
        res = int(fn_create_pool(ctypes.c_void_p(self.device), ctypes.byref(pool_info), None, ctypes.byref(pool_handle)))
        if res < 0:
            raise VulkanError('vkCreateCommandPool', res)
        self.command_pool = int(pool_handle.value)

        # Create default linear clamp sampler for texture sampling
        samp_info = VkSamplerCreateInfo(
            sType=VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO,
            pNext=None,
            flags=0,
            magFilter=VK_FILTER_LINEAR,
            minFilter=VK_FILTER_LINEAR,
            mipmapMode=VK_SAMPLER_MIPMAP_MODE_LINEAR,
            addressModeU=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
            addressModeV=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
            addressModeW=VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
            mipLodBias=0.0,
            anisotropyEnable=0,
            maxAnisotropy=1.0,
            compareEnable=0,
            compareOp=0,
            minLod=0.0,
            maxLod=16.0,
            borderColor=0,
            unnormalizedCoordinates=0,
        )
        fn_create_samp = self.resolve(
            'vkCreateSampler',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkSamplerCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        samp = ctypes.c_uint64(0)
        res = int(fn_create_samp(ctypes.c_void_p(self.device), ctypes.byref(samp_info), None, ctypes.byref(samp)))
        if res < 0:
            raise VulkanError('vkCreateSampler', res)
        self.default_sampler = int(samp.value)

    def resolve(self, name: str, restype: Any, argtypes: list[Any]) -> Callable[..., Any]:
        cached = self._fn_cache.get(name)
        if cached is not None:
            return cached
        if self._get_device_proc_addr is not None and self.device:
            addr = self._get_device_proc_addr(ctypes.c_void_p(self.device), name.encode('ascii'))
            if addr:
                fn = ctypes.CFUNCTYPE(restype, *argtypes)(addr)
                self._fn_cache[name] = fn
                return fn
        fn = self.bridge._resolve(name, restype, argtypes, instance=self.bridge.instance)
        assert fn is not None
        self._fn_cache[name] = fn
        return fn

    def find_memory_type(self, type_bits: int, required_flags: int, preferred_flags: int = 0) -> tuple[int, int]:
        """Return `(memory_type_index, property_flags)` matching `type_bits` and flags."""
        count = int(self.memory_properties.memoryTypeCount)
        best_idx = -1
        best_score = -1
        best_flags = 0
        for idx in range(count):
            if not (type_bits & (1 << idx)):
                continue
            flags = int(self.memory_properties.memoryTypes[idx].propertyFlags)
            if (flags & required_flags) != required_flags:
                continue
            score = bin(flags & preferred_flags).count('1')
            if score > best_score:
                best_idx = idx
                best_score = score
                best_flags = flags
        if best_idx < 0 and required_flags != 0:
            # Fallback: relax to any memory type allowed by type_bits
            for idx in range(count):
                if type_bits & (1 << idx):
                    return idx, int(self.memory_properties.memoryTypes[idx].propertyFlags)
        if best_idx < 0:
            raise RuntimeError(f'No compatible Vulkan memory type for bits={type_bits:#x} flags={required_flags:#x}')
        return best_idx, best_flags

    def allocate_command_buffer(self) -> int:
        alloc_info = VkCommandBufferAllocateInfo(
            sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
            pNext=None,
            commandPool=self.command_pool,
            level=VK_COMMAND_BUFFER_LEVEL_PRIMARY,
            commandBufferCount=1,
        )
        fn_alloc = self.resolve(
            'vkAllocateCommandBuffers',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkCommandBufferAllocateInfo), ctypes.POINTER(ctypes.c_void_p)],
        )
        cmd = ctypes.c_void_p(0)
        res = int(fn_alloc(ctypes.c_void_p(self.device), ctypes.byref(alloc_info), ctypes.byref(cmd)))
        if res < 0 or not cmd.value:
            raise VulkanError('vkAllocateCommandBuffers', res if res < 0 else -3)
        return int(cmd.value)

    def free_command_buffer(self, cmd_buf: int) -> None:
        if not cmd_buf or not self.device or not self.command_pool:
            return
        fn_free = self.resolve(
            'vkFreeCommandBuffers',
            None,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
        )
        arr = (ctypes.c_void_p * 1)(ctypes.c_void_p(cmd_buf))
        fn_free(ctypes.c_void_p(self.device), self.command_pool, 1, arr)

    def create_fence(self, *, signaled: bool = False) -> int:
        info = VkFenceCreateInfo(
            sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO,
            pNext=None,
            flags=1 if signaled else 0,
        )
        fn_create = self.resolve(
            'vkCreateFence',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkFenceCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        fence = ctypes.c_uint64(0)
        res = int(fn_create(ctypes.c_void_p(self.device), ctypes.byref(info), None, ctypes.byref(fence)))
        if res < 0:
            raise VulkanError('vkCreateFence', res)
        return int(fence.value)

    def wait_for_fence(self, fence: int, timeout_ns: int = 10_000_000_000) -> None:
        fn_wait = self.resolve(
            'vkWaitForFences',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint64), ctypes.c_uint32, ctypes.c_uint64],
        )
        arr = (ctypes.c_uint64 * 1)(fence)
        res = int(fn_wait(ctypes.c_void_p(self.device), 1, arr, 1, timeout_ns))
        if res < 0:
            raise VulkanError('vkWaitForFences', res)

    def destroy_fence(self, fence: int) -> None:
        if not fence or not self.device:
            return
        fn_destroy = self.resolve('vkDestroyFence', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
        fn_destroy(ctypes.c_void_p(self.device), fence, None)

    def submit_one_time_commands(self, recorder: Callable[[int], None]) -> None:
        """Record, submit, wait via `VkFence`, and free a primary command buffer."""
        cmd = self.allocate_command_buffer()
        fence = self.create_fence()
        try:
            begin = VkCommandBufferBeginInfo(
                sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
                pNext=None,
                flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
                pInheritanceInfo=None,
            )
            fn_begin = self.resolve('vkBeginCommandBuffer', ctypes.c_int32, [ctypes.c_void_p, ctypes.POINTER(VkCommandBufferBeginInfo)])
            fn_end = self.resolve('vkEndCommandBuffer', ctypes.c_int32, [ctypes.c_void_p])
            fn_submit = self.resolve('vkQueueSubmit', ctypes.c_int32, [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(VkSubmitInfo), ctypes.c_uint64])

            res = int(fn_begin(ctypes.c_void_p(cmd), ctypes.byref(begin)))
            if res < 0:
                raise VulkanError('vkBeginCommandBuffer', res)

            recorder(cmd)

            res = int(fn_end(ctypes.c_void_p(cmd)))
            if res < 0:
                raise VulkanError('vkEndCommandBuffer', res)

            cmd_arr = (ctypes.c_void_p * 1)(ctypes.c_void_p(cmd))
            submit = VkSubmitInfo(
                sType=VK_STRUCTURE_TYPE_SUBMIT_INFO,
                pNext=None,
                waitSemaphoreCount=0,
                pWaitSemaphores=None,
                pWaitDstStageMask=None,
                commandBufferCount=1,
                pCommandBuffers=cmd_arr,
                signalSemaphoreCount=0,
                pSignalSemaphores=None,
            )
            res = int(fn_submit(ctypes.c_void_p(self.queue), 1, ctypes.byref(submit), fence))
            if res < 0:
                raise VulkanError('vkQueueSubmit', res)
            self.wait_for_fence(fence)
        finally:
            self.destroy_fence(fence)
            self.free_command_buffer(cmd)

    def wait_idle(self) -> None:
        if not self.device:
            return
        fn = self.resolve('vkDeviceWaitIdle', ctypes.c_int32, [ctypes.c_void_p])
        res = int(fn(ctypes.c_void_p(self.device)))
        if res < 0:
            raise VulkanError('vkDeviceWaitIdle', res)

    def close(self) -> None:
        if not self.device:
            return
        self.wait_idle()
        self.allocator.close()
        if self.default_sampler:
            fn_samp = self.resolve('vkDestroySampler', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            fn_samp(ctypes.c_void_p(self.device), self.default_sampler, None)
            self.default_sampler = 0
        if self.command_pool:
            fn_pool = self.resolve('vkDestroyCommandPool', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            fn_pool(ctypes.c_void_p(self.device), self.command_pool, None)
            self.command_pool = 0
        fn_dev = self.resolve('vkDestroyDevice', None, [ctypes.c_void_p, ctypes.c_void_p])
        fn_dev(ctypes.c_void_p(self.device), None)
        self.device = 0
        self.queue = 0
        if self._owns_bridge:
            self.bridge.close()

    def __enter__(self) -> VulkanDeviceContext:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


# ---------------------------------------------------------------------------
# VMA-Style Pooled Suballocator & MTLHeap Implementation
# ---------------------------------------------------------------------------

@dataclass
class VulkanAllocation:
    ctx: VulkanDeviceContext
    device_memory: int
    offset: int
    size: int
    raw_offset: int
    raw_size: int
    memory_type_index: int
    property_flags: int
    mapped_base: int = 0
    owner_block: VulkanMemoryBlock | None = field(default=None, repr=False)
    dedicated: bool = False
    freed: bool = False

    @property
    def mapped_ptr(self) -> int:
        if not self.mapped_base:
            return 0
        return self.mapped_base + self.offset

    @property
    def is_host_coherent(self) -> bool:
        return bool(self.property_flags & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT)

    def flush(self, rel_offset: int = 0, byte_length: int | None = None) -> None:
        if not self.mapped_base or self.is_host_coherent or self.size == 0:
            return
        atom = self.ctx.non_coherent_atom_size
        total_block_size = self.owner_block.size if self.owner_block is not None else self.raw_size
        start = align_down(self.offset + max(0, rel_offset), atom)
        req_end = self.offset + (self.size if byte_length is None else min(self.size, rel_offset + byte_length))
        end = min(total_block_size, align_up(req_end, atom))
        rng = VkMappedMemoryRange(
            sType=VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE,
            pNext=None,
            memory=self.device_memory,
            offset=start,
            size=VK_WHOLE_SIZE if end >= total_block_size else max(atom, end - start),
        )
        fn_flush = self.ctx.resolve(
            'vkFlushMappedMemoryRanges',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(VkMappedMemoryRange)],
        )
        res = int(fn_flush(ctypes.c_void_p(self.ctx.device), 1, ctypes.byref(rng)))
        if res < 0:
            raise VulkanError('vkFlushMappedMemoryRanges', res)

    def invalidate(self, rel_offset: int = 0, byte_length: int | None = None) -> None:
        if not self.mapped_base or self.is_host_coherent or self.size == 0:
            return
        atom = self.ctx.non_coherent_atom_size
        total_block_size = self.owner_block.size if self.owner_block is not None else self.raw_size
        start = align_down(self.offset + max(0, rel_offset), atom)
        req_end = self.offset + (self.size if byte_length is None else min(self.size, rel_offset + byte_length))
        end = min(total_block_size, align_up(req_end, atom))
        rng = VkMappedMemoryRange(
            sType=VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE,
            pNext=None,
            memory=self.device_memory,
            offset=start,
            size=VK_WHOLE_SIZE if end >= total_block_size else max(atom, end - start),
        )
        fn_inv = self.ctx.resolve(
            'vkInvalidateMappedMemoryRanges',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(VkMappedMemoryRange)],
        )
        res = int(fn_inv(ctypes.c_void_p(self.ctx.device), 1, ctypes.byref(rng)))
        if res < 0:
            raise VulkanError('vkInvalidateMappedMemoryRanges', res)

    def free(self) -> None:
        if self.freed:
            return
        self.freed = True
        if self.owner_block is not None:
            self.owner_block.free_range(self.raw_offset, self.raw_size)
        elif self.dedicated and self.device_memory and self.ctx.device:
            if self.mapped_base:
                fn_unmap = self.ctx.resolve('vkUnmapMemory', None, [ctypes.c_void_p, ctypes.c_uint64])
                fn_unmap(ctypes.c_void_p(self.ctx.device), self.device_memory)
                self.mapped_base = 0
            fn_free = self.ctx.resolve('vkFreeMemory', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            fn_free(ctypes.c_void_p(self.ctx.device), self.device_memory, None)
            self.device_memory = 0


class VulkanMemoryBlock:
    """Single `VkDeviceMemory` slab managed with an ordered coalescing free-list."""

    def __init__(
        self,
        ctx: VulkanDeviceContext,
        size: int,
        memory_type_index: int,
        property_flags: int,
        *,
        map_host: bool,
    ):
        self.ctx = ctx
        self.size = max(4096, int(size))
        self.memory_type_index = memory_type_index
        self.property_flags = property_flags
        self.free_list: list[tuple[int, int]] = [(0, self.size)]  # sorted (offset, length)
        self.used_bytes: int = 0

        alloc_info = VkMemoryAllocateInfo(
            sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
            pNext=None,
            allocationSize=self.size,
            memoryTypeIndex=memory_type_index,
        )
        fn_alloc = ctx.resolve(
            'vkAllocateMemory',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkMemoryAllocateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        mem = ctypes.c_uint64(0)
        res = int(fn_alloc(ctypes.c_void_p(ctx.device), ctypes.byref(alloc_info), None, ctypes.byref(mem)))
        if res < 0 or not mem.value:
            raise VulkanError('vkAllocateMemory', res if res < 0 else -2)
        self.device_memory: int = int(mem.value)

        self.mapped_base: int = 0
        if map_host and (property_flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT):
            fn_map = ctx.resolve(
                'vkMapMemory',
                ctypes.c_int32,
                [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
            )
            ptr = ctypes.c_void_p(0)
            res = int(fn_map(ctypes.c_void_p(ctx.device), self.device_memory, 0, VK_WHOLE_SIZE, 0, ctypes.byref(ptr)))
            if res < 0 or not ptr.value:
                raise VulkanError('vkMapMemory', res if res < 0 else -5)
            self.mapped_base = int(ptr.value)

    def try_suballocate(self, size: int, alignment: int) -> VulkanAllocation | None:
        req_size = max(1, int(size))
        align = max(1, int(alignment))
        for idx, (start, length) in enumerate(self.free_list):
            aligned_start = align_up(start, align)
            end = aligned_start + req_size
            if end <= start + length:
                consumed = end - start
                del self.free_list[idx]
                rem = (start + length) - end
                if rem > 0:
                    self.free_list.insert(idx, (end, rem))
                self.used_bytes += consumed
                return VulkanAllocation(
                    ctx=self.ctx,
                    device_memory=self.device_memory,
                    offset=aligned_start,
                    size=req_size,
                    raw_offset=start,
                    raw_size=consumed,
                    memory_type_index=self.memory_type_index,
                    property_flags=self.property_flags,
                    mapped_base=self.mapped_base,
                    owner_block=self,
                    dedicated=False,
                )
        return None

    def max_available_size(self, alignment: int = 1) -> int:
        align = max(1, int(alignment))
        best = 0
        for start, length in self.free_list:
            aligned_start = align_up(start, align)
            avail = (start + length) - aligned_start
            if avail > best:
                best = avail
        return best

    def free_range(self, raw_offset: int, raw_size: int) -> None:
        if raw_size <= 0:
            return
        self.used_bytes = max(0, self.used_bytes - raw_size)
        self.free_list.append((raw_offset, raw_size))
        self.free_list.sort(key=lambda item: item[0])
        merged: list[tuple[int, int]] = []
        for start, length in self.free_list:
            if merged and merged[-1][0] + merged[-1][1] == start:
                prev_start, prev_len = merged[-1]
                merged[-1] = (prev_start, prev_len + length)
            else:
                merged.append((start, length))
        self.free_list = merged

    def destroy(self) -> None:
        if not self.device_memory or not self.ctx.device:
            return
        if self.mapped_base:
            fn_unmap = self.ctx.resolve('vkUnmapMemory', None, [ctypes.c_void_p, ctypes.c_uint64])
            fn_unmap(ctypes.c_void_p(self.ctx.device), self.device_memory)
            self.mapped_base = 0
        fn_free = self.ctx.resolve('vkFreeMemory', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
        fn_free(ctypes.c_void_p(self.ctx.device), self.device_memory, None)
        self.device_memory = 0
        self.free_list.clear()


class VulkanMemoryPool:
    """VMA-equivalent memory allocator managing pooled blocks per memory type."""

    def __init__(self, ctx: VulkanDeviceContext, *, default_block_size: int = 16 * 1024 * 1024):
        self.ctx = ctx
        self.default_block_size = max(65536, int(default_block_size))
        self.pools: dict[tuple[int, bool], list[VulkanMemoryBlock]] = {}
        self.dedicated_allocations: list[VulkanAllocation] = []

    def allocate(
        self,
        *,
        size: int,
        alignment: int,
        memory_type_bits: int,
        required_flags: int,
        preferred_flags: int = 0,
        map_host: bool = False,
        dedicated: bool = False,
    ) -> VulkanAllocation:
        mem_idx, prop_flags = self.ctx.find_memory_type(memory_type_bits, required_flags, preferred_flags)
        req_size = max(1, int(size))
        align = max(1, int(alignment))

        if dedicated or req_size > self.default_block_size // 2:
            return self._allocate_dedicated(req_size, mem_idx, prop_flags, map_host=map_host)

        key = (mem_idx, bool(map_host))
        blocks = self.pools.setdefault(key, [])
        for blk in blocks:
            sub = blk.try_suballocate(req_size, align)
            if sub is not None:
                return sub

        new_blk_size = max(self.default_block_size, align_up(req_size, 4096) * 2)
        new_blk = VulkanMemoryBlock(self.ctx, new_blk_size, mem_idx, prop_flags, map_host=map_host)
        blocks.append(new_blk)
        sub = new_blk.try_suballocate(req_size, align)
        assert sub is not None
        return sub

    def _allocate_dedicated(self, size: int, mem_idx: int, prop_flags: int, *, map_host: bool) -> VulkanAllocation:
        alloc_size = align_up(max(1, size), self.ctx.non_coherent_atom_size)
        alloc_info = VkMemoryAllocateInfo(
            sType=VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
            pNext=None,
            allocationSize=alloc_size,
            memoryTypeIndex=mem_idx,
        )
        fn_alloc = self.ctx.resolve(
            'vkAllocateMemory',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkMemoryAllocateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        mem = ctypes.c_uint64(0)
        res = int(fn_alloc(ctypes.c_void_p(self.ctx.device), ctypes.byref(alloc_info), None, ctypes.byref(mem)))
        if res < 0 or not mem.value:
            raise VulkanError('vkAllocateMemory', res if res < 0 else -2)

        mapped_ptr = 0
        if map_host and (prop_flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT):
            fn_map = self.ctx.resolve(
                'vkMapMemory',
                ctypes.c_int32,
                [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
            )
            ptr = ctypes.c_void_p(0)
            res = int(fn_map(ctypes.c_void_p(self.ctx.device), int(mem.value), 0, VK_WHOLE_SIZE, 0, ctypes.byref(ptr)))
            if res < 0 or not ptr.value:
                raise VulkanError('vkMapMemory', res if res < 0 else -5)
            mapped_ptr = int(ptr.value)

        ded = VulkanAllocation(
            ctx=self.ctx,
            device_memory=int(mem.value),
            offset=0,
            size=size,
            raw_offset=0,
            raw_size=alloc_size,
            memory_type_index=mem_idx,
            property_flags=prop_flags,
            mapped_base=mapped_ptr,
            owner_block=None,
            dedicated=True,
        )
        self.dedicated_allocations.append(ded)
        return ded

    @property
    def total_allocated_block_bytes(self) -> int:
        pooled = sum(b.size for blks in self.pools.values() for b in blks if b.device_memory)
        ded = sum(d.raw_size for d in self.dedicated_allocations if not d.freed)
        return pooled + ded

    def close(self) -> None:
        for ded in self.dedicated_allocations:
            ded.free()
        self.dedicated_allocations.clear()
        for blks in self.pools.values():
            for blk in blks:
                blk.destroy()
        self.pools.clear()


class VulkanHeapImpl:
    """`MTLHeap`-conforming pooled/placement heap backed by `VkDeviceMemory`."""

    HEAP_TYPE_AUTOMATIC = 0
    HEAP_TYPE_PLACEMENT = 1

    STORAGE_SHARED = 0
    STORAGE_MANAGED = 1
    STORAGE_PRIVATE = 2

    def __init__(
        self,
        ctx: VulkanDeviceContext,
        *,
        size: int,
        storage_mode: int = STORAGE_PRIVATE,
        cpu_cache_mode: int = 0,
        hazard_tracking_mode: int = 0,
        heap_type: int = HEAP_TYPE_AUTOMATIC,
        label: str = '',
    ):
        self.ctx = ctx
        self.size = max(4096, align_up(int(size), 4096))
        self.storage_mode = int(storage_mode)
        self.cpu_cache_mode = int(cpu_cache_mode)
        self.hazard_tracking_mode = int(hazard_tracking_mode)
        self.type = int(heap_type)
        self.label = label
        self.purgeable_state = 2  # MTLPurgeableStateNonVolatile

        if self.storage_mode == self.STORAGE_PRIVATE:
            req_flags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
            pref_flags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
            map_host = False
        elif self.storage_mode == self.STORAGE_MANAGED:
            req_flags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT
            pref_flags = VK_MEMORY_PROPERTY_HOST_CACHED_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
            map_host = True
        else:
            req_flags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
            pref_flags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
            map_host = True

        mem_idx, prop_flags = ctx.find_memory_type(0xFFFFFFFF, req_flags, pref_flags)
        self.block = VulkanMemoryBlock(ctx, self.size, mem_idx, prop_flags, map_host=map_host)
        self._placement_high_water = 0

    @property
    def resource_options(self) -> int:
        return (self.cpu_cache_mode & 0xF) | ((self.storage_mode & 0xF) << 4) | ((self.hazard_tracking_mode & 0xF) << 8)

    @property
    def current_allocated_size(self) -> int:
        return self.size if self.block.device_memory else 0

    @property
    def used_size(self) -> int:
        if self.type == self.HEAP_TYPE_PLACEMENT:
            return self._placement_high_water
        return self.block.used_bytes

    def max_available_size_with_alignment(self, alignment: int = 256) -> int:
        if self.type == self.HEAP_TYPE_PLACEMENT:
            aligned = align_up(0, max(1, alignment))
            return max(0, self.size - aligned)
        return self.block.max_available_size(alignment)

    def set_purgeable_state(self, state: int) -> int:
        prev = self.purgeable_state
        if state != 1:  # MTLPurgeableStateKeepCurrent == 1
            self.purgeable_state = int(state)
        return prev

    def suballocate(
        self,
        *,
        size: int,
        alignment: int,
        memory_type_bits: int = 0xFFFFFFFF,
        offset: int | None = None,
    ) -> VulkanAllocation:
        if not (memory_type_bits & (1 << self.block.memory_type_index)):
            # If the resource requires a memory type disjoint from this heap's
            # chosen type, fall back to the device pool while preserving Metal semantics.
            return self.ctx.allocator.allocate(
                size=size,
                alignment=alignment,
                memory_type_bits=memory_type_bits,
                required_flags=0,
                map_host=bool(self.block.mapped_base),
            )

        req_size = max(1, int(size))
        align = max(1, int(alignment))

        if self.type == self.HEAP_TYPE_PLACEMENT or offset is not None:
            placed_offset = int(offset or 0)
            if placed_offset % align != 0:
                raise ValueError(f'Placement offset {placed_offset} is not aligned to {align}')
            if placed_offset < 0 or placed_offset + req_size > self.size:
                raise ValueError(f'Placement range [{placed_offset}, {placed_offset + req_size}) exceeds heap size {self.size}')
            self._placement_high_water = max(self._placement_high_water, placed_offset + req_size)
            return VulkanAllocation(
                ctx=self.ctx,
                device_memory=self.block.device_memory,
                offset=placed_offset,
                size=req_size,
                raw_offset=placed_offset,
                raw_size=0,  # Placement aliases do not mutate the automatic free-list
                memory_type_index=self.block.memory_type_index,
                property_flags=self.block.property_flags,
                mapped_base=self.block.mapped_base,
                owner_block=None,
                dedicated=False,
            )

        alloc = self.block.try_suballocate(req_size, align)
        if alloc is None:
            raise MemoryError(
                f'MTLHeap out of memory (requested={req_size}, align={align}, '
                f'maxAvailable={self.block.max_available_size(align)})'
            )
        return alloc

    def new_buffer(self, length: int, options: int = 0, *, offset: int | None = None) -> Any:
        try:
            from metal_buffer_impl import VulkanBufferImpl
        except ImportError:
            from wsl.metal_buffer_impl import VulkanBufferImpl
        effective_opts = options if options else self.resource_options
        return VulkanBufferImpl.from_length(
            self.ctx,
            length=length,
            options=effective_opts,
            heap=self,
            heap_offset=offset,
        )

    def new_texture(self, descriptor: dict[str, Any], *, offset: int | None = None) -> Any:
        try:
            from metal_texture_impl import VulkanTextureImpl
        except ImportError:
            from wsl.metal_texture_impl import VulkanTextureImpl
        return VulkanTextureImpl.from_descriptor(
            self.ctx,
            descriptor=descriptor,
            heap=self,
            heap_offset=offset,
        )

    def destroy(self) -> None:
        self.block.destroy()
