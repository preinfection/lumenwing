#!/usr/bin/env python3
"""Real `VkImage` + `VkImageView` + `VkDeviceMemory` `MTLTexture` for Phase 2.A.

Handles:
- `newTextureWithDescriptor:` (`VulkanTextureImpl.from_descriptor`)
- `replaceRegion:mipmapLevel:withBytes:bytesPerRow:` (`replace_region`)
- `replaceRegion:mipmapLevel:slice:withBytes:bytesPerRow:bytesPerImage:`
- `getBytes:bytesPerRow:fromRegion:mipmapLevel:` (`get_bytes`)
- `getBytes:bytesPerRow:bytesPerImage:fromRegion:mipmapLevel:slice:`
"""
from __future__ import annotations

import ctypes
from typing import Any

try:
    from metal_buffer_impl import VulkanBufferImpl
    from metal_heap_impl import (
        VK_ACCESS_COLOR_ATTACHMENT_READ_BIT,
        VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
        VK_ACCESS_HOST_READ_BIT,
        VK_ACCESS_MEMORY_READ_BIT,
        VK_ACCESS_MEMORY_WRITE_BIT,
        VK_ACCESS_SHADER_READ_BIT,
        VK_ACCESS_SHADER_WRITE_BIT,
        VK_ACCESS_TRANSFER_READ_BIT,
        VK_ACCESS_TRANSFER_WRITE_BIT,
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
        VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
        VK_PIPELINE_STAGE_HOST_BIT,
        VK_PIPELINE_STAGE_TRANSFER_BIT,
        VK_QUEUE_FAMILY_IGNORED,
        VK_SHARING_MODE_EXCLUSIVE,
        VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
        VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
        VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
        VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,
        VkBufferImageCopy,
        VkBufferMemoryBarrier,
        VkComponentMapping,
        VkExtent3D,
        VkImageCreateInfo,
        VkImageMemoryBarrier,
        VkImageSubresourceLayers,
        VkImageSubresourceRange,
        VkImageViewCreateInfo,
        VkMemoryRequirements,
        VkOffset3D,
        VulkanAllocation,
        VulkanDeviceContext,
        VulkanError,
        VulkanHeapImpl,
    )
except ImportError:  # pragma: no cover
    from wsl.metal_buffer_impl import VulkanBufferImpl
    from wsl.metal_heap_impl import (
        VK_ACCESS_COLOR_ATTACHMENT_READ_BIT,
        VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
        VK_ACCESS_HOST_READ_BIT,
        VK_ACCESS_MEMORY_READ_BIT,
        VK_ACCESS_MEMORY_WRITE_BIT,
        VK_ACCESS_SHADER_READ_BIT,
        VK_ACCESS_SHADER_WRITE_BIT,
        VK_ACCESS_TRANSFER_READ_BIT,
        VK_ACCESS_TRANSFER_WRITE_BIT,
        VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
        VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
        VK_PIPELINE_STAGE_HOST_BIT,
        VK_PIPELINE_STAGE_TRANSFER_BIT,
        VK_QUEUE_FAMILY_IGNORED,
        VK_SHARING_MODE_EXCLUSIVE,
        VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
        VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
        VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
        VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,
        VkBufferImageCopy,
        VkBufferMemoryBarrier,
        VkComponentMapping,
        VkExtent3D,
        VkImageCreateInfo,
        VkImageMemoryBarrier,
        VkImageSubresourceLayers,
        VkImageSubresourceRange,
        VkImageViewCreateInfo,
        VkMemoryRequirements,
        VkOffset3D,
        VulkanAllocation,
        VulkanDeviceContext,
        VulkanError,
        VulkanHeapImpl,
    )


# ---------------------------------------------------------------------------
# Vulkan Image / Format / Layout Constants
# ---------------------------------------------------------------------------

VK_IMAGE_TYPE_1D = 0
VK_IMAGE_TYPE_2D = 1
VK_IMAGE_TYPE_3D = 2

VK_IMAGE_VIEW_TYPE_1D = 0
VK_IMAGE_VIEW_TYPE_2D = 1
VK_IMAGE_VIEW_TYPE_3D = 2
VK_IMAGE_VIEW_TYPE_CUBE = 3
VK_IMAGE_VIEW_TYPE_1D_ARRAY = 4
VK_IMAGE_VIEW_TYPE_2D_ARRAY = 5
VK_IMAGE_VIEW_TYPE_CUBE_ARRAY = 6

VK_IMAGE_TILING_OPTIMAL = 0
VK_IMAGE_TILING_LINEAR = 1

VK_IMAGE_LAYOUT_UNDEFINED = 0
VK_IMAGE_LAYOUT_GENERAL = 1
VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL = 2
VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL = 3
VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL = 5
VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL = 6
VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL = 7

VK_IMAGE_USAGE_TRANSFER_SRC_BIT = 0x00000001
VK_IMAGE_USAGE_TRANSFER_DST_BIT = 0x00000002
VK_IMAGE_USAGE_SAMPLED_BIT = 0x00000004
VK_IMAGE_USAGE_STORAGE_BIT = 0x00000008
VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT = 0x00000010
VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT = 0x00000020

VK_IMAGE_ASPECT_COLOR_BIT = 0x00000001
VK_IMAGE_ASPECT_DEPTH_BIT = 0x00000002
VK_IMAGE_ASPECT_STENCIL_BIT = 0x00000004

VK_COMPONENT_SWIZZLE_IDENTITY = 0

# MTLPixelFormat -> (VkFormat, bytes_per_pixel, aspect_mask)
MTL_TO_VK_PIXEL_FORMAT: dict[int, tuple[int, int, int]] = {
    1: (9, 1, VK_IMAGE_ASPECT_COLOR_BIT),      # A8Unorm -> VK_FORMAT_R8_UNORM
    10: (9, 1, VK_IMAGE_ASPECT_COLOR_BIT),     # R8Unorm -> VK_FORMAT_R8_UNORM
    12: (10, 1, VK_IMAGE_ASPECT_COLOR_BIT),    # R8Snorm -> VK_FORMAT_R8_SNORM
    13: (13, 1, VK_IMAGE_ASPECT_COLOR_BIT),    # R8Uint -> VK_FORMAT_R8_UINT
    14: (14, 1, VK_IMAGE_ASPECT_COLOR_BIT),    # R8Sint -> VK_FORMAT_R8_SINT
    20: (70, 2, VK_IMAGE_ASPECT_COLOR_BIT),    # R16Unorm -> VK_FORMAT_R16_UNORM
    25: (76, 2, VK_IMAGE_ASPECT_COLOR_BIT),    # R16Float -> VK_FORMAT_R16_SFLOAT
    30: (16, 2, VK_IMAGE_ASPECT_COLOR_BIT),    # RG8Unorm -> VK_FORMAT_R8G8_UNORM
    53: (98, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # R32Uint -> VK_FORMAT_R32_UINT
    54: (99, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # R32Sint -> VK_FORMAT_R32_SINT
    55: (100, 4, VK_IMAGE_ASPECT_COLOR_BIT),   # R32Float -> VK_FORMAT_R32_SFLOAT
    65: (83, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # RG16Float -> VK_FORMAT_R16G16_SFLOAT
    70: (37, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # RGBA8Unorm -> VK_FORMAT_R8G8B8A8_UNORM
    71: (43, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # RGBA8Unorm_sRGB -> VK_FORMAT_R8G8B8A8_SRGB
    72: (38, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # RGBA8Snorm -> VK_FORMAT_R8G8B8A8_SNORM
    73: (41, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # RGBA8Uint -> VK_FORMAT_R8G8B8A8_UINT
    74: (42, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # RGBA8Sint -> VK_FORMAT_R8G8B8A8_SINT
    80: (44, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # BGRA8Unorm -> VK_FORMAT_B8G8R8A8_UNORM
    81: (50, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # BGRA8Unorm_sRGB -> VK_FORMAT_B8G8R8A8_SRGB
    90: (64, 4, VK_IMAGE_ASPECT_COLOR_BIT),    # RGB10A2Unorm -> VK_FORMAT_A2B10G10R10_UNORM_PACK32
    105: (103, 8, VK_IMAGE_ASPECT_COLOR_BIT),  # RG32Float -> VK_FORMAT_R32G32_SFLOAT
    110: (91, 8, VK_IMAGE_ASPECT_COLOR_BIT),   # RGBA16Unorm -> VK_FORMAT_R16G16B16A16_UNORM
    115: (97, 8, VK_IMAGE_ASPECT_COLOR_BIT),   # RGBA16Float -> VK_FORMAT_R16G16B16A16_SFLOAT
    123: (107, 16, VK_IMAGE_ASPECT_COLOR_BIT), # RGBA32Uint -> VK_FORMAT_R32G32B32A32_UINT
    124: (108, 16, VK_IMAGE_ASPECT_COLOR_BIT), # RGBA32Sint -> VK_FORMAT_R32G32B32A32_SINT
    125: (109, 16, VK_IMAGE_ASPECT_COLOR_BIT), # RGBA32Float -> VK_FORMAT_R32G32B32A32_SFLOAT
    250: (124, 2, VK_IMAGE_ASPECT_DEPTH_BIT),  # Depth16Unorm -> VK_FORMAT_D16_UNORM
    252: (126, 4, VK_IMAGE_ASPECT_DEPTH_BIT),  # Depth32Float -> VK_FORMAT_D32_SFLOAT
}


def mtl_pixel_format_info(pixel_format: int) -> tuple[int, int, int]:
    info = MTL_TO_VK_PIXEL_FORMAT.get(int(pixel_format))
    if info is None:
        raise ValueError(f'Unsupported MTLPixelFormat {pixel_format}')
    return info


def _mtl_texture_type_to_vk(tex_type: int) -> tuple[int, int]:
    # MTLTextureType: 0=1D, 1=1DArray, 2=2D, 3=2DArray, 4=2DMS, 5=Cube, 6=CubeArray, 7=3D
    mapping = {
        0: (VK_IMAGE_TYPE_1D, VK_IMAGE_VIEW_TYPE_1D),
        1: (VK_IMAGE_TYPE_1D, VK_IMAGE_VIEW_TYPE_1D_ARRAY),
        2: (VK_IMAGE_TYPE_2D, VK_IMAGE_VIEW_TYPE_2D),
        3: (VK_IMAGE_TYPE_2D, VK_IMAGE_VIEW_TYPE_2D_ARRAY),
        4: (VK_IMAGE_TYPE_2D, VK_IMAGE_VIEW_TYPE_2D),
        5: (VK_IMAGE_TYPE_2D, VK_IMAGE_VIEW_TYPE_CUBE),
        6: (VK_IMAGE_TYPE_2D, VK_IMAGE_VIEW_TYPE_CUBE_ARRAY),
        7: (VK_IMAGE_TYPE_3D, VK_IMAGE_VIEW_TYPE_3D),
    }
    return mapping.get(int(tex_type), (VK_IMAGE_TYPE_2D, VK_IMAGE_VIEW_TYPE_2D))


def _layout_access_mask(layout: int) -> int:
    if layout == VK_IMAGE_LAYOUT_UNDEFINED:
        return 0
    if layout == VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL:
        return VK_ACCESS_TRANSFER_WRITE_BIT
    if layout == VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL:
        return VK_ACCESS_TRANSFER_READ_BIT
    if layout == VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL:
        return VK_ACCESS_COLOR_ATTACHMENT_READ_BIT | VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT
    if layout == VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL:
        return VK_ACCESS_SHADER_READ_BIT
    if layout == VK_IMAGE_LAYOUT_GENERAL:
        return VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT
    return VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT


def parse_mtl_region(region: Any, default_w: int, default_h: int, default_d: int = 1) -> tuple[int, int, int, int, int, int]:
    """Normalize `MTLRegion` input into `(x, y, z, width, height, depth)`."""
    if region is None or isinstance(region, int):
        return (0, 0, 0, default_w, default_h, default_d)
    if isinstance(region, dict):
        orig = region.get('origin', (0, 0, 0))
        sz = region.get('size', (default_w, default_h, default_d))
        return (int(orig[0]), int(orig[1]), int(orig[2]), int(sz[0]), int(sz[1]), int(sz[2]))
    if isinstance(region, (tuple, list)):
        if len(region) == 2 and isinstance(region[0], (tuple, list)) and isinstance(region[1], (tuple, list)):
            o, s = region
            o3 = (*o, 0, 0)[:3]
            s3 = (*s, 1, 1)[:3]
            return (int(o3[0]), int(o3[1]), int(o3[2]), int(s3[0]), int(s3[1]), int(s3[2]))
        if len(region) == 6:
            return tuple(int(v) for v in region)  # type: ignore[return-value]
        if len(region) == 4:
            return (int(region[0]), int(region[1]), 0, int(region[2]), int(region[3]), 1)
    raise ValueError(f'Unrecognized MTLRegion value: {region!r}')


class VulkanTextureImpl:
    """`MTLTexture`-conforming image backed by `VkImage`, `VkImageView`, and `VkDeviceMemory`."""

    def __init__(
        self,
        ctx: VulkanDeviceContext,
        *,
        vk_image: int,
        vk_image_view: int,
        allocation: VulkanAllocation,
        texture_type: int,
        pixel_format: int,
        vk_format: int,
        bytes_per_pixel: int,
        aspect_mask: int,
        width: int,
        height: int,
        depth: int,
        mipmap_level_count: int,
        sample_count: int,
        array_length: int,
        usage: int,
        storage_mode: int = 2,
        heap: VulkanHeapImpl | None = None,
        label: str = '',
    ):
        self.ctx = ctx
        self.vk_image = int(vk_image)
        self.vk_image_view = int(vk_image_view)
        self.allocation = allocation
        self.texture_type = int(texture_type)
        self.pixel_format = int(pixel_format)
        self.vk_format = int(vk_format)
        self.bytes_per_pixel = int(bytes_per_pixel)
        self.aspect_mask = int(aspect_mask)
        self.width = int(width)
        self.height = int(height)
        self.depth = int(depth)
        self.mipmap_level_count = int(mipmap_level_count)
        self.sample_count = int(sample_count)
        self.array_length = int(array_length)
        self.usage = int(usage)
        self.storage_mode = int(storage_mode)
        self.heap = heap
        self.label = label
        self.subresource_layouts: dict[tuple[int, int], int] = {
            (mip, layer): VK_IMAGE_LAYOUT_UNDEFINED
            for mip in range(self.mipmap_level_count)
            for layer in range(self.total_layers)
        }

    @property
    def total_layers(self) -> int:
        if self.texture_type == 5:  # Cube
            return max(6, self.array_length * 6)
        return max(1, self.array_length)

    @property
    def allocated_size(self) -> int:
        return int(self.allocation.size)

    def mip_dimensions(self, mip_level: int = 0) -> tuple[int, int, int]:
        if mip_level < 0 or mip_level >= self.mipmap_level_count:
            raise ValueError(f'Invalid mipmap level {mip_level} (count={self.mipmap_level_count})')
        return (
            max(1, self.width >> mip_level),
            max(1, self.height >> mip_level),
            max(1, self.depth >> mip_level),
        )

    @classmethod
    def from_descriptor(
        cls,
        ctx: VulkanDeviceContext,
        descriptor: dict[str, Any] | Any,
        *,
        heap: VulkanHeapImpl | None = None,
        heap_offset: int | None = None,
        label: str = '',
    ) -> VulkanTextureImpl:
        if isinstance(descriptor, dict):
            state = descriptor
        else:
            state = getattr(descriptor, 'state', {})

        tex_type = int(state.get('textureType', 2))
        mtl_fmt = int(state.get('pixelFormat', 80))
        vk_fmt, bpp, aspect = mtl_pixel_format_info(mtl_fmt)
        width = max(1, int(state.get('width', 1)))
        height = max(1, int(state.get('height', 1)))
        depth = max(1, int(state.get('depth', 1)))
        mip_levels = max(1, int(state.get('mipmapLevelCount', 1)))
        samples = max(1, int(state.get('sampleCount', 1)))
        array_len = max(1, int(state.get('arrayLength', 1)))
        mtl_usage = int(state.get('usage', 0x5))
        storage_mode = int(state.get('storageMode', 2))

        vk_img_type, vk_view_type = _mtl_texture_type_to_vk(tex_type)
        layers = array_len * 6 if tex_type in (5, 6) else array_len
        img_flags = 0x00000008 if tex_type in (5, 6) else 0  # VK_IMAGE_CREATE_CUBE_COMPATIBLE_BIT

        vk_usage = VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_SAMPLED_BIT
        if aspect & VK_IMAGE_ASPECT_DEPTH_BIT:
            vk_usage |= VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT
        else:
            vk_usage |= VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT

        img_info = VkImageCreateInfo(
            sType=VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
            pNext=None,
            flags=img_flags,
            imageType=vk_img_type,
            format=vk_fmt,
            extent=VkExtent3D(width=width, height=height, depth=depth),
            mipLevels=mip_levels,
            arrayLayers=layers,
            samples=samples,
            tiling=VK_IMAGE_TILING_OPTIMAL,
            usage=vk_usage,
            sharingMode=VK_SHARING_MODE_EXCLUSIVE,
            queueFamilyIndexCount=0,
            pQueueFamilyIndices=None,
            initialLayout=VK_IMAGE_LAYOUT_UNDEFINED,
        )
        fn_create_img = ctx.resolve(
            'vkCreateImage',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkImageCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        img_handle = ctypes.c_uint64(0)
        res = int(fn_create_img(ctypes.c_void_p(ctx.device), ctypes.byref(img_info), None, ctypes.byref(img_handle)))
        if res < 0 or not img_handle.value:
            raise VulkanError('vkCreateImage', res if res < 0 else -2)
        vk_img = int(img_handle.value)

        fn_reqs = ctx.resolve(
            'vkGetImageMemoryRequirements',
            None,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.POINTER(VkMemoryRequirements)],
        )
        mem_reqs = VkMemoryRequirements()
        fn_reqs(ctypes.c_void_p(ctx.device), vk_img, ctypes.byref(mem_reqs))

        allocation: VulkanAllocation | None = None
        vk_view = 0
        try:
            if heap is not None:
                allocation = heap.suballocate(
                    size=int(mem_reqs.size),
                    alignment=int(mem_reqs.alignment),
                    memory_type_bits=int(mem_reqs.memoryTypeBits),
                    offset=heap_offset,
                )
            else:
                allocation = ctx.allocator.allocate(
                    size=int(mem_reqs.size),
                    alignment=int(mem_reqs.alignment),
                    memory_type_bits=int(mem_reqs.memoryTypeBits),
                    required_flags=VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
                    preferred_flags=VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
                    map_host=False,
                )

            fn_bind = ctx.resolve(
                'vkBindImageMemory',
                ctypes.c_int32,
                [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64],
            )
            res = int(fn_bind(ctypes.c_void_p(ctx.device), vk_img, allocation.device_memory, allocation.offset))
            if res < 0:
                raise VulkanError('vkBindImageMemory', res)

            view_info = VkImageViewCreateInfo(
                sType=VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO,
                pNext=None,
                flags=0,
                image=vk_img,
                viewType=vk_view_type,
                format=vk_fmt,
                components=VkComponentMapping(
                    VK_COMPONENT_SWIZZLE_IDENTITY,
                    VK_COMPONENT_SWIZZLE_IDENTITY,
                    VK_COMPONENT_SWIZZLE_IDENTITY,
                    VK_COMPONENT_SWIZZLE_IDENTITY,
                ),
                subresourceRange=VkImageSubresourceRange(
                    aspectMask=aspect,
                    baseMipLevel=0,
                    levelCount=mip_levels,
                    baseArrayLayer=0,
                    layerCount=layers,
                ),
            )
            fn_create_view = ctx.resolve(
                'vkCreateImageView',
                ctypes.c_int32,
                [ctypes.c_void_p, ctypes.POINTER(VkImageViewCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
            )
            view_handle = ctypes.c_uint64(0)
            res = int(fn_create_view(ctypes.c_void_p(ctx.device), ctypes.byref(view_info), None, ctypes.byref(view_handle)))
            if res < 0 or not view_handle.value:
                raise VulkanError('vkCreateImageView', res if res < 0 else -2)
            vk_view = int(view_handle.value)
        except Exception:
            if vk_view:
                fn_dv = ctx.resolve('vkDestroyImageView', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
                fn_dv(ctypes.c_void_p(ctx.device), vk_view, None)
            fn_di = ctx.resolve('vkDestroyImage', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            fn_di(ctypes.c_void_p(ctx.device), vk_img, None)
            if allocation is not None:
                allocation.free()
            raise

        return cls(
            ctx,
            vk_image=vk_img,
            vk_image_view=vk_view,
            allocation=allocation,
            texture_type=tex_type,
            pixel_format=mtl_fmt,
            vk_format=vk_fmt,
            bytes_per_pixel=bpp,
            aspect_mask=aspect,
            width=width,
            height=height,
            depth=depth,
            mipmap_level_count=mip_levels,
            sample_count=samples,
            array_length=array_len,
            usage=mtl_usage,
            storage_mode=storage_mode,
            heap=heap,
            label=label,
        )

    # -- Layout Transitions -------------------------------------------------

    def get_layout(self, mip_level: int = 0, slice_index: int = 0) -> int:
        return self.subresource_layouts.get((mip_level, slice_index), VK_IMAGE_LAYOUT_UNDEFINED)

    def set_layout(self, new_layout: int, mip_level: int = 0, level_count: int = 1, base_layer: int = 0, layer_count: int = 1) -> None:
        for m in range(mip_level, mip_level + level_count):
            for l in range(base_layer, base_layer + layer_count):
                self.subresource_layouts[(m, l)] = new_layout

    def record_transition(
        self,
        cmd_buf: int,
        new_layout: int,
        *,
        mip_level: int = 0,
        level_count: int = 1,
        base_layer: int = 0,
        layer_count: int = 1,
    ) -> None:
        fn_barrier = self.ctx.resolve(
            'vkCmdPipelineBarrier',
            None,
            [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_uint32, ctypes.c_void_p,
                ctypes.c_uint32, ctypes.c_void_p,
                ctypes.c_uint32, ctypes.POINTER(VkImageMemoryBarrier),
            ],
        )
        for m in range(mip_level, mip_level + level_count):
            for l in range(base_layer, base_layer + layer_count):
                old_layout = self.subresource_layouts.get((m, l), VK_IMAGE_LAYOUT_UNDEFINED)
                if old_layout == new_layout and new_layout != VK_IMAGE_LAYOUT_GENERAL:
                    continue
                barrier = VkImageMemoryBarrier(
                    sType=VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
                    pNext=None,
                    srcAccessMask=_layout_access_mask(old_layout),
                    dstAccessMask=_layout_access_mask(new_layout),
                    oldLayout=old_layout,
                    newLayout=new_layout,
                    srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
                    dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
                    image=self.vk_image,
                    subresourceRange=VkImageSubresourceRange(
                        aspectMask=self.aspect_mask,
                        baseMipLevel=m,
                        levelCount=1,
                        baseArrayLayer=l,
                        layerCount=1,
                    ),
                )
                fn_barrier(
                    ctypes.c_void_p(cmd_buf),
                    VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                    VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                    0,
                    0, None,
                    0, None,
                    1, ctypes.byref(barrier),
                )
                self.subresource_layouts[(m, l)] = new_layout

    def ensure_shader_readable(self, cmd_buf: int | None = None) -> None:
        def _rec(c: int) -> None:
            self.record_transition(
                c,
                VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                mip_level=0,
                level_count=self.mipmap_level_count,
                base_layer=0,
                layer_count=self.total_layers,
            )

        if cmd_buf is not None:
            _rec(cmd_buf)
        else:
            self.ctx.submit_one_time_commands(_rec)

    # -- CPU <-> VkImage Transfers (`replaceRegion` & `getBytes`) -----------

    def replace_region(
        self,
        region: Any,
        mipmap_level: int,
        pixel_bytes: bytes | bytearray | memoryview | int,
        bytes_per_row: int,
        *,
        slice_index: int = 0,
        bytes_per_image: int = 0,
    ) -> None:
        mip = int(mipmap_level)
        mw, mh, md = self.mip_dimensions(mip)
        rx, ry, rz, rw, rh, rd = parse_mtl_region(region, mw, mh, md)
        if rw <= 0 or rh <= 0 or rd <= 0:
            return
        if rx < 0 or ry < 0 or rz < 0 or rx + rw > mw or ry + rh > mh or rz + rd > md:
            raise ValueError(
                f'replaceRegion ({rx},{ry},{rz})+({rw},{rh},{rd}) out of bounds for mip {mip} ({mw}x{mh}x{md})'
            )

        tight_row = rw * self.bytes_per_pixel
        src_stride = int(bytes_per_row) if bytes_per_row else tight_row
        if src_stride < tight_row:
            raise ValueError(f'bytesPerRow {src_stride} is smaller than row byte width {tight_row}')
        src_slice_stride = int(bytes_per_image) if bytes_per_image else (src_stride * rh)

        total_src_needed = src_slice_stride * (rd - 1) + src_stride * (rh - 1) + tight_row
        if isinstance(pixel_bytes, int):
            if not pixel_bytes:
                return
            src_raw = ctypes.string_at(pixel_bytes, total_src_needed)
        else:
            src_raw = bytes(memoryview(pixel_bytes))
            if len(src_raw) < total_src_needed:
                raise ValueError(f'pixelBytes length {len(src_raw)} < required {total_src_needed}')

        # Repack tightly so VkBufferImageCopy uses bufferRowLength=0 / bufferImageHeight=0 cleanly
        tight_total = tight_row * rh * rd
        packed = bytearray(tight_total)
        dst_cursor = 0
        for z in range(rd):
            z_base = z * src_slice_stride
            for y in range(rh):
                row_start = z_base + y * src_stride
                packed[dst_cursor:dst_cursor + tight_row] = src_raw[row_start:row_start + tight_row]
                dst_cursor += tight_row

        staging = VulkanBufferImpl.from_bytes(self.ctx, packed, tight_total, options=0)
        fn_copy = self.ctx.resolve(
            'vkCmdCopyBufferToImage',
            None,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(VkBufferImageCopy)],
        )
        try:
            def _record(cmd: int) -> None:
                self.record_transition(cmd, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, mip_level=mip, level_count=1, base_layer=slice_index, layer_count=1)
                copy_reg = VkBufferImageCopy(
                    bufferOffset=0,
                    bufferRowLength=0,
                    bufferImageHeight=0,
                    imageSubresource=VkImageSubresourceLayers(
                        aspectMask=self.aspect_mask,
                        mipLevel=mip,
                        baseArrayLayer=slice_index,
                        layerCount=1,
                    ),
                    imageOffset=VkOffset3D(x=rx, y=ry, z=rz),
                    imageExtent=VkExtent3D(width=rw, height=rh, depth=rd),
                )
                fn_copy(
                    ctypes.c_void_p(cmd),
                    staging.vk_buffer,
                    self.vk_image,
                    VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                    1,
                    ctypes.byref(copy_reg),
                )
                self.record_transition(cmd, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, mip_level=mip, level_count=1, base_layer=slice_index, layer_count=1)

            self.ctx.submit_one_time_commands(_record)
        finally:
            staging.destroy()

    def get_bytes(
        self,
        dst_buffer: bytearray | memoryview | ctypes.Array[Any] | int | None,
        bytes_per_row: int,
        region: Any,
        mipmap_level: int,
        *,
        slice_index: int = 0,
        bytes_per_image: int = 0,
    ) -> bytes:
        mip = int(mipmap_level)
        mw, mh, md = self.mip_dimensions(mip)
        rx, ry, rz, rw, rh, rd = parse_mtl_region(region, mw, mh, md)
        if rw <= 0 or rh <= 0 or rd <= 0:
            return b''
        if rx < 0 or ry < 0 or rz < 0 or rx + rw > mw or ry + rh > mh or rz + rd > md:
            raise ValueError(
                f'getBytes region ({rx},{ry},{rz})+({rw},{rh},{rd}) out of bounds for mip {mip} ({mw}x{mh}x{md})'
            )

        tight_row = rw * self.bytes_per_pixel
        dst_stride = int(bytes_per_row) if bytes_per_row else tight_row
        if dst_stride < tight_row:
            raise ValueError(f'bytesPerRow {dst_stride} is smaller than row byte width {tight_row}')
        dst_slice_stride = int(bytes_per_image) if bytes_per_image else (dst_stride * rh)

        tight_total = tight_row * rh * rd
        staging = VulkanBufferImpl.from_length(self.ctx, tight_total, options=0)
        fn_copy = self.ctx.resolve(
            'vkCmdCopyImageToBuffer',
            None,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint32, ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(VkBufferImageCopy)],
        )
        fn_buf_barrier = self.ctx.resolve(
            'vkCmdPipelineBarrier',
            None,
            [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_uint32, ctypes.c_void_p,
                ctypes.c_uint32, ctypes.POINTER(VkBufferMemoryBarrier),
                ctypes.c_uint32, ctypes.c_void_p,
            ],
        )

        try:
            prev_layout = self.get_layout(mip, slice_index)
            restore_layout = (
                VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL
                if prev_layout == VK_IMAGE_LAYOUT_UNDEFINED
                else prev_layout
            )

            def _record(cmd: int) -> None:
                self.record_transition(cmd, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, mip_level=mip, level_count=1, base_layer=slice_index, layer_count=1)
                copy_reg = VkBufferImageCopy(
                    bufferOffset=0,
                    bufferRowLength=0,
                    bufferImageHeight=0,
                    imageSubresource=VkImageSubresourceLayers(
                        aspectMask=self.aspect_mask,
                        mipLevel=mip,
                        baseArrayLayer=slice_index,
                        layerCount=1,
                    ),
                    imageOffset=VkOffset3D(x=rx, y=ry, z=rz),
                    imageExtent=VkExtent3D(width=rw, height=rh, depth=rd),
                )
                fn_copy(
                    ctypes.c_void_p(cmd),
                    self.vk_image,
                    VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL,
                    staging.vk_buffer,
                    1,
                    ctypes.byref(copy_reg),
                )
                b_bar = VkBufferMemoryBarrier(
                    sType=VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
                    pNext=None,
                    srcAccessMask=VK_ACCESS_TRANSFER_WRITE_BIT,
                    dstAccessMask=VK_ACCESS_HOST_READ_BIT,
                    srcQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
                    dstQueueFamilyIndex=VK_QUEUE_FAMILY_IGNORED,
                    buffer=staging.vk_buffer,
                    offset=0,
                    size=max(16, tight_total),
                )
                fn_buf_barrier(
                    ctypes.c_void_p(cmd),
                    VK_PIPELINE_STAGE_TRANSFER_BIT,
                    VK_PIPELINE_STAGE_HOST_BIT,
                    0,
                    0, None,
                    1, ctypes.byref(b_bar),
                    0, None,
                )
                self.record_transition(cmd, restore_layout, mip_level=mip, level_count=1, base_layer=slice_index, layer_count=1)

            self.ctx.submit_one_time_commands(_record)
            tight_bytes = staging.read_bytes(0, tight_total)
        finally:
            staging.destroy()

        if dst_stride == tight_row and dst_slice_stride == tight_row * rh:
            out_bytes = tight_bytes
        else:
            total_dst = dst_slice_stride * (rd - 1) + dst_stride * (rh - 1) + tight_row
            unpacked = bytearray(total_dst)
            src_cursor = 0
            for z in range(rd):
                z_base = z * dst_slice_stride
                for y in range(rh):
                    row_start = z_base + y * dst_stride
                    unpacked[row_start:row_start + tight_row] = tight_bytes[src_cursor:src_cursor + tight_row]
                    src_cursor += tight_row
            out_bytes = bytes(unpacked)

        if isinstance(dst_buffer, int) and dst_buffer:
            ctypes.memmove(dst_buffer, out_bytes, len(out_bytes))
        elif isinstance(dst_buffer, (bytearray, memoryview)):
            dst_buffer[:len(out_bytes)] = out_bytes
        elif isinstance(dst_buffer, ctypes.Array):
            ctypes.memmove(dst_buffer, out_bytes, len(out_bytes))
        return out_bytes

    def destroy(self) -> None:
        if self.vk_image_view and self.ctx.device:
            fn_dv = self.ctx.resolve('vkDestroyImageView', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            fn_dv(ctypes.c_void_p(self.ctx.device), self.vk_image_view, None)
            self.vk_image_view = 0
        if self.vk_image and self.ctx.device:
            fn_di = self.ctx.resolve('vkDestroyImage', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            fn_di(ctypes.c_void_p(self.ctx.device), self.vk_image, None)
            self.vk_image = 0
        self.allocation.free()

    def __del__(self) -> None:
        try:
            self.destroy()
        except Exception:
            pass
