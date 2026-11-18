#!/usr/bin/env python3
"""Real Vulkan `MTLCommandQueue`, `MTLCommandBuffer`, and `MTLRenderCommandEncoder`.

Implements Phase 2.C command encoding and GPU submission:
- `VulkanCommandQueueImpl`: wraps `VkQueue` and creates `VulkanCommandBufferImpl`.
- `VulkanCommandBufferImpl`: records primary `VkCommandBuffer` commands, manages
  transient `VkRenderPass` / `VkFramebuffer` / `VkDescriptorPool` lifetimes,
  submits via `vkQueueSubmit` with a real `VkFence` on `commit()`, and blocks on
  `vkWaitForFences` in `wait_until_completed()`.
- `VulkanRenderCommandEncoderImpl`: stages render pass operations and emits
  pre-pass `VkImageMemoryBarrier` transitions outside `vkCmdBeginRenderPass`,
  binds `VulkanRenderPipelineStateImpl`, updates `VkDescriptorSet`s for
  `setVertexBuffer:offset:atIndex:`, `setFragmentBuffer:offset:atIndex:`, and
  `setFragmentTexture:atIndex:`, issues `vkCmdDraw` for
  `drawPrimitives:vertexStart:vertexCount:`, and closes with `vkCmdEndRenderPass`
  on `endEncoding`.
- `VulkanBlitCommandEncoderImpl`: records `copyFromBuffer:...` and
  `synchronizeResource:` into the same `VkCommandBuffer`.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from typing import Any, Callable

try:
    from metal_buffer_impl import VulkanBufferImpl
    from metal_heap_impl import (
        VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
        VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
        VK_STRUCTURE_TYPE_SUBMIT_INFO,
        VK_WHOLE_SIZE,
        VkBufferCopy,
        VkCommandBufferBeginInfo,
        VkSubmitInfo,
        VulkanDeviceContext,
        VulkanError,
    )
    from metal_pipeline_impl import (
        VK_ATTACHMENT_LOAD_OP_CLEAR,
        VK_ATTACHMENT_LOAD_OP_DONT_CARE,
        VK_ATTACHMENT_LOAD_OP_LOAD,
        VK_ATTACHMENT_STORE_OP_DONT_CARE,
        VK_ATTACHMENT_STORE_OP_STORE,
        VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
        VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
        VK_PIPELINE_BIND_POINT_GRAPHICS,
        VkExtent2D,
        VkOffset2D,
        VkRect2D,
        VkViewport,
        VulkanRenderPipelineStateImpl,
        create_single_color_render_pass,
    )
    from metal_texture_impl import (
        VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
        VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
        VK_IMAGE_LAYOUT_UNDEFINED,
        VulkanTextureImpl,
    )
except ImportError:  # pragma: no cover
    from wsl.metal_buffer_impl import VulkanBufferImpl
    from wsl.metal_heap_impl import (
        VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
        VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
        VK_STRUCTURE_TYPE_SUBMIT_INFO,
        VK_WHOLE_SIZE,
        VkBufferCopy,
        VkCommandBufferBeginInfo,
        VkSubmitInfo,
        VulkanDeviceContext,
        VulkanError,
    )
    from wsl.metal_pipeline_impl import (
        VK_ATTACHMENT_LOAD_OP_CLEAR,
        VK_ATTACHMENT_LOAD_OP_DONT_CARE,
        VK_ATTACHMENT_LOAD_OP_LOAD,
        VK_ATTACHMENT_STORE_OP_DONT_CARE,
        VK_ATTACHMENT_STORE_OP_STORE,
        VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
        VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
        VK_PIPELINE_BIND_POINT_GRAPHICS,
        VkExtent2D,
        VkOffset2D,
        VkRect2D,
        VkViewport,
        VulkanRenderPipelineStateImpl,
        create_single_color_render_pass,
    )
    from wsl.metal_texture_impl import (
        VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
        VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
        VK_IMAGE_LAYOUT_UNDEFINED,
        VulkanTextureImpl,
    )


# ---------------------------------------------------------------------------
# Vulkan Framebuffer, RenderPassBegin, & Descriptor ctypes Structures
# ---------------------------------------------------------------------------

VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO = 33
VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO = 34
VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET = 35
VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO = 37
VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO = 43

VK_SUBPASS_CONTENTS_INLINE = 0

STATUS_NOT_ENQUEUED = 0
STATUS_ENQUEUED = 1
STATUS_COMMITTED = 2
STATUS_SCHEDULED = 3
STATUS_COMPLETED = 4
STATUS_ERROR = 5


class VkFramebufferCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('_pad0', ctypes.c_uint32),
        ('renderPass', ctypes.c_uint64),
        ('attachmentCount', ctypes.c_uint32),
        ('_pad1', ctypes.c_uint32),
        ('pAttachments', ctypes.POINTER(ctypes.c_uint64)),
        ('width', ctypes.c_uint32),
        ('height', ctypes.c_uint32),
        ('layers', ctypes.c_uint32),
        ('_pad2', ctypes.c_uint32),
    ]


class VkClearValue(ctypes.Structure):
    # VkClearValue union is 16 bytes (float32[4] color).
    _fields_ = [('float32', ctypes.c_float * 4)]


class VkRenderPassBeginInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('renderPass', ctypes.c_uint64),
        ('framebuffer', ctypes.c_uint64),
        ('renderArea', VkRect2D),
        ('clearValueCount', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('pClearValues', ctypes.POINTER(VkClearValue)),
    ]


class VkDescriptorPoolSize(ctypes.Structure):
    _fields_ = [
        ('type', ctypes.c_uint32),
        ('descriptorCount', ctypes.c_uint32),
    ]


class VkDescriptorPoolCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('maxSets', ctypes.c_uint32),
        ('poolSizeCount', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('pPoolSizes', ctypes.POINTER(VkDescriptorPoolSize)),
    ]


class VkDescriptorSetAllocateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('descriptorPool', ctypes.c_uint64),
        ('descriptorSetCount', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('pSetLayouts', ctypes.POINTER(ctypes.c_uint64)),
    ]


class VkDescriptorBufferInfo(ctypes.Structure):
    _fields_ = [
        ('buffer', ctypes.c_uint64),
        ('offset', ctypes.c_uint64),
        ('range', ctypes.c_uint64),
    ]


class VkDescriptorImageInfo(ctypes.Structure):
    _fields_ = [
        ('sampler', ctypes.c_uint64),
        ('imageView', ctypes.c_uint64),
        ('imageLayout', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
    ]


class VkWriteDescriptorSet(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('dstSet', ctypes.c_uint64),
        ('dstBinding', ctypes.c_uint32),
        ('dstArrayElement', ctypes.c_uint32),
        ('descriptorCount', ctypes.c_uint32),
        ('descriptorType', ctypes.c_uint32),
        ('pImageInfo', ctypes.POINTER(VkDescriptorImageInfo)),
        ('pBufferInfo', ctypes.POINTER(VkDescriptorBufferInfo)),
        ('pTexelBufferView', ctypes.c_void_p),
    ]


def _mtl_load_action_to_vk(mtl_load: int) -> int:
    # MTLLoadAction: 0=DontCare, 1=Load, 2=Clear
    return {
        0: VK_ATTACHMENT_LOAD_OP_DONT_CARE,
        1: VK_ATTACHMENT_LOAD_OP_LOAD,
        2: VK_ATTACHMENT_LOAD_OP_CLEAR,
    }.get(int(mtl_load), VK_ATTACHMENT_LOAD_OP_DONT_CARE)


def _mtl_store_action_to_vk(mtl_store: int) -> int:
    # MTLStoreAction: 0=DontCare, 1=Store
    return VK_ATTACHMENT_STORE_OP_DONT_CARE if int(mtl_store) == 0 else VK_ATTACHMENT_STORE_OP_STORE


def parse_clear_color(raw: Any) -> tuple[float, float, float, float]:
    if raw is None or isinstance(raw, int):
        return (0.0, 0.0, 0.0, 1.0)
    if isinstance(raw, dict):
        return (
            float(raw.get('red', 0.0)),
            float(raw.get('green', 0.0)),
            float(raw.get('blue', 0.0)),
            float(raw.get('alpha', 1.0)),
        )
    if isinstance(raw, (tuple, list)) and len(raw) >= 4:
        return (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
    return (0.0, 0.0, 0.0, 1.0)


# ---------------------------------------------------------------------------
# Staged Draw Record & Encoders
# ---------------------------------------------------------------------------

@dataclass
class _StagedDrawCommand:
    pipeline: VulkanRenderPipelineStateImpl
    primitive_type: int
    vertex_start: int
    vertex_count: int
    instance_count: int
    base_instance: int
    vertex_buffers: dict[int, tuple[VulkanBufferImpl, int]]
    fragment_buffers: dict[int, tuple[VulkanBufferImpl, int]]
    vertex_textures: dict[int, VulkanTextureImpl]
    fragment_textures: dict[int, VulkanTextureImpl]


class VulkanRenderCommandEncoderImpl:
    """`MTLRenderCommandEncoder` recording into a parent `VulkanCommandBufferImpl`."""

    def __init__(
        self,
        command_buffer: VulkanCommandBufferImpl,
        *,
        color_texture: VulkanTextureImpl,
        load_action: int = 2,       # MTLLoadActionClear
        store_action: int = 1,      # MTLStoreActionStore
        clear_color: Any = (0.0, 0.0, 0.0, 1.0),
        mip_level: int = 0,
        slice_index: int = 0,
        label: str = '',
    ):
        self.command_buffer = command_buffer
        self.ctx = command_buffer.ctx
        self.color_texture = color_texture
        self.load_action = int(load_action)
        self.store_action = int(store_action)
        self.clear_color = parse_clear_color(clear_color)
        self.mip_level = int(mip_level)
        self.slice_index = int(slice_index)
        self.label = label

        mw, mh, _ = color_texture.mip_dimensions(self.mip_level)
        self.render_width = mw
        self.render_height = mh
        self.viewport: tuple[float, float, float, float, float, float] = (
            0.0, 0.0, float(mw), float(mh), 0.0, 1.0
        )
        self.scissor: tuple[int, int, int, int] = (0, 0, mw, mh)

        self.current_pipeline: VulkanRenderPipelineStateImpl | None = None
        self.vertex_buffers: dict[int, tuple[VulkanBufferImpl, int]] = {}
        self.fragment_buffers: dict[int, tuple[VulkanBufferImpl, int]] = {}
        self.vertex_textures: dict[int, VulkanTextureImpl] = {}
        self.fragment_textures: dict[int, VulkanTextureImpl] = {}
        self._draws: list[_StagedDrawCommand] = []
        self.ended = False

    @property
    def draw_count(self) -> int:
        return len(self._draws)

    def set_render_pipeline_state(self, pipeline: VulkanRenderPipelineStateImpl) -> None:
        self._require_active()
        self.current_pipeline = pipeline

    def set_viewport(self, origin_x: float, origin_y: float, width: float, height: float, znear: float = 0.0, zfar: float = 1.0) -> None:
        self._require_active()
        self.viewport = (float(origin_x), float(origin_y), float(width), float(height), float(znear), float(zfar))

    def set_scissor_rect(self, x: int, y: int, width: int, height: int) -> None:
        self._require_active()
        self.scissor = (max(0, int(x)), max(0, int(y)), max(1, int(width)), max(1, int(height)))

    def set_vertex_buffer(self, buffer: VulkanBufferImpl, offset: int = 0, index: int = 0) -> None:
        self._require_active()
        self.vertex_buffers[int(index)] = (buffer, max(0, int(offset)))

    def set_fragment_buffer(self, buffer: VulkanBufferImpl, offset: int = 0, index: int = 0) -> None:
        self._require_active()
        self.fragment_buffers[int(index)] = (buffer, max(0, int(offset)))

    def set_vertex_texture(self, texture: VulkanTextureImpl, index: int = 0) -> None:
        self._require_active()
        self.vertex_textures[int(index)] = texture

    def set_fragment_texture(self, texture: VulkanTextureImpl, index: int = 0) -> None:
        self._require_active()
        self.fragment_textures[int(index)] = texture

    def draw_primitives(
        self,
        primitive_type: int,
        vertex_start: int,
        vertex_count: int,
        instance_count: int = 1,
        base_instance: int = 0,
    ) -> None:
        self._require_active()
        if self.current_pipeline is None:
            raise RuntimeError('drawPrimitives called before setRenderPipelineState:')
        self._draws.append(
            _StagedDrawCommand(
                pipeline=self.current_pipeline,
                primitive_type=int(primitive_type),
                vertex_start=max(0, int(vertex_start)),
                vertex_count=max(0, int(vertex_count)),
                instance_count=max(1, int(instance_count)),
                base_instance=max(0, int(base_instance)),
                vertex_buffers=dict(self.vertex_buffers),
                fragment_buffers=dict(self.fragment_buffers),
                vertex_textures=dict(self.vertex_textures),
                fragment_textures=dict(self.fragment_textures),
            )
        )

    def end_encoding(self) -> None:
        if self.ended:
            return
        self.ended = True
        self.command_buffer._emit_render_pass(self)

    def _require_active(self) -> None:
        if self.ended:
            raise RuntimeError('MTLRenderCommandEncoder has already ended encoding')


class VulkanBlitCommandEncoderImpl:
    """`MTLBlitCommandEncoder` recording copies and host-sync barriers."""

    def __init__(self, command_buffer: VulkanCommandBufferImpl, *, label: str = ''):
        self.command_buffer = command_buffer
        self.ctx = command_buffer.ctx
        self.label = label
        self.ended = False
        self.blit_count = 0

    def copy_from_buffer(
        self,
        src: VulkanBufferImpl,
        src_offset: int,
        dst: VulkanBufferImpl,
        dst_offset: int,
        size: int,
    ) -> None:
        if self.ended:
            raise RuntimeError('MTLBlitCommandEncoder has already ended')
        if size <= 0:
            return
        cmd = self.command_buffer._ensure_recording()
        fn_copy = self.ctx.resolve(
            'vkCmdCopyBuffer',
            None,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(VkBufferCopy)],
        )
        reg = VkBufferCopy(srcOffset=int(src_offset), dstOffset=int(dst_offset), size=int(size))
        fn_copy(ctypes.c_void_p(cmd), src.vk_buffer, dst.vk_buffer, 1, ctypes.byref(reg))
        self.blit_count += 1

    def synchronize_resource(self, resource: Any) -> None:
        if self.ended:
            raise RuntimeError('MTLBlitCommandEncoder has already ended')
        cmd = self.command_buffer._ensure_recording()
        if isinstance(resource, VulkanBufferImpl):
            resource.record_synchronize(cmd)
            self.command_buffer._post_sync_buffers.append(resource)
        self.blit_count += 1

    def end_encoding(self) -> None:
        self.ended = True


# ---------------------------------------------------------------------------
# MTLCommandBuffer & MTLCommandQueue Implementations
# ---------------------------------------------------------------------------

class VulkanCommandBufferImpl:
    """`MTLCommandBuffer` recording primary Vulkan commands and fence sync."""

    def __init__(self, queue: VulkanCommandQueueImpl, *, label: str = ''):
        self.queue = queue
        self.ctx = queue.ctx
        self.label = label
        self.status = STATUS_NOT_ENQUEUED

        self.vk_command_buffer: int = 0
        self._recording = False
        self._fence: int = 0

        # Transient Vulkan handles kept alive until GPU execution finishes
        self._transient_render_passes: list[int] = []
        self._transient_framebuffers: list[int] = []
        self._transient_descriptor_pools: list[int] = []
        self._active_encoders: list[Any] = []
        self._post_sync_buffers: list[VulkanBufferImpl] = []

    def _ensure_recording(self) -> int:
        if not self.vk_command_buffer:
            self.vk_command_buffer = self.ctx.allocate_command_buffer()
        if not self._recording:
            begin = VkCommandBufferBeginInfo(
                sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
                pNext=None,
                flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
                pInheritanceInfo=None,
            )
            fn_begin = self.ctx.resolve(
                'vkBeginCommandBuffer',
                ctypes.c_int32,
                [ctypes.c_void_p, ctypes.POINTER(VkCommandBufferBeginInfo)],
            )
            res = int(fn_begin(ctypes.c_void_p(self.vk_command_buffer), ctypes.byref(begin)))
            if res < 0:
                raise VulkanError('vkBeginCommandBuffer', res)
            self._recording = True
        return self.vk_command_buffer

    def render_command_encoder(
        self,
        *,
        color_texture: VulkanTextureImpl,
        load_action: int = 2,
        store_action: int = 1,
        clear_color: Any = (0.0, 0.0, 0.0, 1.0),
        mip_level: int = 0,
        slice_index: int = 0,
        label: str = '',
    ) -> VulkanRenderCommandEncoderImpl:
        enc = VulkanRenderCommandEncoderImpl(
            self,
            color_texture=color_texture,
            load_action=load_action,
            store_action=store_action,
            clear_color=clear_color,
            mip_level=mip_level,
            slice_index=slice_index,
            label=label,
        )
        self._active_encoders.append(enc)
        return enc

    def blit_command_encoder(self, *, label: str = '') -> VulkanBlitCommandEncoderImpl:
        enc = VulkanBlitCommandEncoderImpl(self, label=label)
        self._active_encoders.append(enc)
        return enc

    def _emit_render_pass(self, enc: VulkanRenderCommandEncoderImpl) -> None:
        cmd = self._ensure_recording()
        tex = enc.color_texture

        # 1. Outside VkRenderPass: transition any sampled textures to SHADER_READ_ONLY_OPTIMAL
        sampled_set: dict[int, VulkanTextureImpl] = {}
        for draw in enc._draws:
            for t in draw.vertex_textures.values():
                if t.vk_image != tex.vk_image:
                    sampled_set[t.vk_image] = t
            for t in draw.fragment_textures.values():
                if t.vk_image != tex.vk_image:
                    sampled_set[t.vk_image] = t
        for samp_tex in sampled_set.values():
            samp_tex.record_transition(
                cmd,
                VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                mip_level=0,
                level_count=samp_tex.mipmap_level_count,
                base_layer=0,
                layer_count=samp_tex.total_layers,
            )

        # Flush any host-visible vertex/fragment buffers before GPU draw reads
        for draw in enc._draws:
            for buf, _off in (*draw.vertex_buffers.values(), *draw.fragment_buffers.values()):
                if buf.contents and buf.length > 0:
                    buf.allocation.flush(0, buf.length)

        # 2. Prepare color attachment layout & compatible VkRenderPass + VkFramebuffer
        vk_load = _mtl_load_action_to_vk(enc.load_action)
        vk_store = _mtl_store_action_to_vk(enc.store_action)
        cur_layout = tex.get_layout(enc.mip_level, enc.slice_index)
        if vk_load == VK_ATTACHMENT_LOAD_OP_LOAD and cur_layout != VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL:
            tex.record_transition(
                cmd,
                VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
                mip_level=enc.mip_level,
                level_count=1,
                base_layer=enc.slice_index,
                layer_count=1,
            )
            init_layout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL
        else:
            init_layout = VK_IMAGE_LAYOUT_UNDEFINED

        rp = create_single_color_render_pass(
            self.ctx,
            vk_format=tex.vk_format,
            sample_count=tex.sample_count,
            load_op=vk_load,
            store_op=vk_store,
            initial_layout=init_layout,
            final_layout=VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
        )
        self._transient_render_passes.append(rp)

        att_arr = (ctypes.c_uint64 * 1)(tex.vk_image_view)
        fb_info = VkFramebufferCreateInfo(
            sType=VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO,
            pNext=None,
            flags=0,
            renderPass=rp,
            attachmentCount=1,
            pAttachments=att_arr,
            width=enc.render_width,
            height=enc.render_height,
            layers=1,
        )
        fn_create_fb = self.ctx.resolve(
            'vkCreateFramebuffer',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkFramebufferCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        fb_out = ctypes.c_uint64(0)
        res = int(fn_create_fb(ctypes.c_void_p(self.ctx.device), ctypes.byref(fb_info), None, ctypes.byref(fb_out)))
        if res < 0 or not fb_out.value:
            raise VulkanError('vkCreateFramebuffer', res if res < 0 else -3)
        fb = int(fb_out.value)
        self._transient_framebuffers.append(fb)

        # 3. Begin RenderPass
        clear_val = VkClearValue(float32=(ctypes.c_float * 4)(*enc.clear_color))
        rp_begin = VkRenderPassBeginInfo(
            sType=VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO,
            pNext=None,
            renderPass=rp,
            framebuffer=fb,
            renderArea=VkRect2D(
                offset=VkOffset2D(0, 0),
                extent=VkExtent2D(enc.render_width, enc.render_height),
            ),
            clearValueCount=1,
            pClearValues=ctypes.pointer(clear_val),
        )
        fn_begin_rp = self.ctx.resolve(
            'vkCmdBeginRenderPass',
            None,
            [ctypes.c_void_p, ctypes.POINTER(VkRenderPassBeginInfo), ctypes.c_uint32],
        )
        fn_end_rp = self.ctx.resolve('vkCmdEndRenderPass', None, [ctypes.c_void_p])
        fn_set_vp = self.ctx.resolve('vkCmdSetViewport', None, [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(VkViewport)])
        fn_set_sc = self.ctx.resolve('vkCmdSetScissor', None, [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(VkRect2D)])
        fn_bind_pipe = self.ctx.resolve('vkCmdBindPipeline', None, [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint64])
        fn_bind_ds = self.ctx.resolve(
            'vkCmdBindDescriptorSets',
            None,
            [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint64, ctypes.c_uint32,
                ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint64),
                ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
            ],
        )
        fn_draw = self.ctx.resolve(
            'vkCmdDraw',
            None,
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32],
        )

        fn_begin_rp(ctypes.c_void_p(cmd), ctypes.byref(rp_begin), VK_SUBPASS_CONTENTS_INLINE)

        vx, vy, vw, vh, vz0, vz1 = enc.viewport
        vp_struct = VkViewport(x=vx, y=vy, width=vw, height=vh, minDepth=vz0, maxDepth=vz1)
        fn_set_vp(ctypes.c_void_p(cmd), 0, 1, ctypes.byref(vp_struct))

        sx, sy, sw, sh = enc.scissor
        sc_struct = VkRect2D(offset=VkOffset2D(sx, sy), extent=VkExtent2D(sw, sh))
        fn_set_sc(ctypes.c_void_p(cmd), 0, 1, ctypes.byref(sc_struct))

        # 4. Issue Pipeline Binds, Descriptor Set Updates, and Draws
        bound_pipe_handle = 0
        for draw in enc._draws:
            pipe = draw.pipeline
            if pipe.vk_pipeline != bound_pipe_handle:
                fn_bind_pipe(ctypes.c_void_p(cmd), VK_PIPELINE_BIND_POINT_GRAPHICS, pipe.vk_pipeline)
                bound_pipe_handle = pipe.vk_pipeline

            if pipe.descriptor_bindings:
                dsets = self._allocate_and_write_descriptors(draw)
                ds_arr = (ctypes.c_uint64 * 2)(dsets[0], dsets[1])
                fn_bind_ds(
                    ctypes.c_void_p(cmd),
                    VK_PIPELINE_BIND_POINT_GRAPHICS,
                    pipe.vk_pipeline_layout,
                    0,
                    2,
                    ds_arr,
                    0,
                    None,
                )

            if draw.vertex_count > 0:
                fn_draw(
                    ctypes.c_void_p(cmd),
                    draw.vertex_count,
                    draw.instance_count,
                    draw.vertex_start,
                    draw.base_instance,
                )

        fn_end_rp(ctypes.c_void_p(cmd))
        tex.set_layout(VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL, mip_level=enc.mip_level, level_count=1, base_layer=enc.slice_index, layer_count=1)

    def _allocate_and_write_descriptors(self, draw: _StagedDrawCommand) -> tuple[int, int]:
        pipe = draw.pipeline
        pool_sizes = (VkDescriptorPoolSize * 2)(
            VkDescriptorPoolSize(type=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, descriptorCount=16),
            VkDescriptorPoolSize(type=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, descriptorCount=16),
        )
        pool_info = VkDescriptorPoolCreateInfo(
            sType=VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,
            pNext=None,
            flags=0,
            maxSets=2,
            poolSizeCount=2,
            pPoolSizes=pool_sizes,
        )
        fn_create_pool = self.ctx.resolve(
            'vkCreateDescriptorPool',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkDescriptorPoolCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        fn_alloc_ds = self.ctx.resolve(
            'vkAllocateDescriptorSets',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkDescriptorSetAllocateInfo), ctypes.POINTER(ctypes.c_uint64)],
        )
        fn_update_ds = self.ctx.resolve(
            'vkUpdateDescriptorSets',
            None,
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(VkWriteDescriptorSet), ctypes.c_uint32, ctypes.c_void_p],
        )

        pool_out = ctypes.c_uint64(0)
        res = int(fn_create_pool(ctypes.c_void_p(self.ctx.device), ctypes.byref(pool_info), None, ctypes.byref(pool_out)))
        if res < 0 or not pool_out.value:
            raise VulkanError('vkCreateDescriptorPool', res if res < 0 else -3)
        pool = int(pool_out.value)
        self._transient_descriptor_pools.append(pool)

        layouts = (ctypes.c_uint64 * 2)(pipe.set_layouts[0], pipe.set_layouts[1])
        alloc_info = VkDescriptorSetAllocateInfo(
            sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,
            pNext=None,
            descriptorPool=pool,
            descriptorSetCount=2,
            pSetLayouts=layouts,
        )
        sets_out = (ctypes.c_uint64 * 2)()
        res = int(fn_alloc_ds(ctypes.c_void_p(self.ctx.device), ctypes.byref(alloc_info), sets_out))
        if res < 0:
            raise VulkanError('vkAllocateDescriptorSets', res)
        set0, set1 = int(sets_out[0]), int(sets_out[1])
        target_sets = (set0, set1)

        # Keep ctypes info structs alive until vkUpdateDescriptorSets returns
        buf_infos: list[VkDescriptorBufferInfo] = []
        img_infos: list[VkDescriptorImageInfo] = []
        writes: list[VkWriteDescriptorSet] = []

        for spec in pipe.descriptor_bindings:
            dst_set = target_sets[spec.descriptor_set]
            if spec.kind == 'buffer':
                table = draw.vertex_buffers if spec.stage == 'vertex' else draw.fragment_buffers
                if spec.metal_index not in table:
                    raise RuntimeError(f'Missing bound {spec.stage} MTLBuffer at index {spec.metal_index}')
                buf_impl, byte_offset = table[spec.metal_index]
                binfo = VkDescriptorBufferInfo(
                    buffer=buf_impl.vk_buffer,
                    offset=byte_offset,
                    range=VK_WHOLE_SIZE,
                )
                buf_infos.append(binfo)
                writes.append(
                    VkWriteDescriptorSet(
                        sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,
                        pNext=None,
                        dstSet=dst_set,
                        dstBinding=spec.binding,
                        dstArrayElement=0,
                        descriptorCount=1,
                        descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
                        pImageInfo=None,
                        pBufferInfo=ctypes.pointer(binfo),
                        pTexelBufferView=None,
                    )
                )
            elif spec.kind == 'texture':
                tex_table = draw.vertex_textures if spec.stage == 'vertex' else draw.fragment_textures
                if spec.metal_index not in tex_table:
                    raise RuntimeError(f'Missing bound {spec.stage} MTLTexture at index {spec.metal_index}')
                tex_impl = tex_table[spec.metal_index]
                iinfo = VkDescriptorImageInfo(
                    sampler=self.ctx.default_sampler,
                    imageView=tex_impl.vk_image_view,
                    imageLayout=VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
                )
                img_infos.append(iinfo)
                writes.append(
                    VkWriteDescriptorSet(
                        sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,
                        pNext=None,
                        dstSet=dst_set,
                        dstBinding=spec.binding,
                        dstArrayElement=0,
                        descriptorCount=1,
                        descriptorType=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                        pImageInfo=ctypes.pointer(iinfo),
                        pBufferInfo=None,
                        pTexelBufferView=None,
                    )
                )

        if writes:
            write_arr = (VkWriteDescriptorSet * len(writes))(*writes)
            fn_update_ds(ctypes.c_void_p(self.ctx.device), len(writes), write_arr, 0, None)
        return (set0, set1)

    # -- Submission & Synchronization ---------------------------------------

    def enqueue(self) -> None:
        if self.status == STATUS_NOT_ENQUEUED:
            self.status = STATUS_ENQUEUED

    def commit(self) -> None:
        if self.status >= STATUS_COMMITTED:
            return
        # Close any encoder the caller forgot to end explicitly
        for enc in self._active_encoders:
            if not enc.ended:
                enc.end_encoding()

        cmd = self._ensure_recording()
        fn_end = self.ctx.resolve('vkEndCommandBuffer', ctypes.c_int32, [ctypes.c_void_p])
        res = int(fn_end(ctypes.c_void_p(cmd)))
        if res < 0:
            self.status = STATUS_ERROR
            raise VulkanError('vkEndCommandBuffer', res)
        self._recording = False

        self._fence = self.ctx.create_fence()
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
        fn_submit = self.ctx.resolve(
            'vkQueueSubmit',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(VkSubmitInfo), ctypes.c_uint64],
        )
        res = int(fn_submit(ctypes.c_void_p(self.ctx.queue), 1, ctypes.byref(submit), self._fence))
        if res < 0:
            self.status = STATUS_ERROR
            raise VulkanError('vkQueueSubmit', res)
        self.status = STATUS_COMMITTED

    def wait_until_scheduled(self) -> None:
        if self.status == STATUS_COMMITTED:
            self.status = STATUS_SCHEDULED

    def wait_until_completed(self) -> None:
        if self.status == STATUS_COMPLETED:
            return
        if self._fence:
            self.ctx.wait_for_fence(self._fence)
            self.ctx.destroy_fence(self._fence)
            self._fence = 0
        for buf in self._post_sync_buffers:
            buf.finalize_host_visibility()
        self._post_sync_buffers.clear()
        self._cleanup_transients()
        self.status = STATUS_COMPLETED

    def _cleanup_transients(self) -> None:
        if not self.ctx.device:
            return
        if self._transient_framebuffers:
            fn_dfb = self.ctx.resolve('vkDestroyFramebuffer', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            for fb in self._transient_framebuffers:
                fn_dfb(ctypes.c_void_p(self.ctx.device), fb, None)
            self._transient_framebuffers.clear()
        if self._transient_render_passes:
            fn_drp = self.ctx.resolve('vkDestroyRenderPass', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            for rp in self._transient_render_passes:
                fn_drp(ctypes.c_void_p(self.ctx.device), rp, None)
            self._transient_render_passes.clear()
        if self._transient_descriptor_pools:
            fn_ddp = self.ctx.resolve('vkDestroyDescriptorPool', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])
            for dp in self._transient_descriptor_pools:
                fn_ddp(ctypes.c_void_p(self.ctx.device), dp, None)
            self._transient_descriptor_pools.clear()
        if self.vk_command_buffer:
            self.ctx.free_command_buffer(self.vk_command_buffer)
            self.vk_command_buffer = 0

    def destroy(self) -> None:
        if self._fence:
            try:
                self.ctx.wait_for_fence(self._fence)
            except Exception:
                pass
            self.ctx.destroy_fence(self._fence)
            self._fence = 0
        self._cleanup_transients()

    def __del__(self) -> None:
        try:
            self.destroy()
        except Exception:
            pass


class VulkanCommandQueueImpl:
    """`MTLCommandQueue` wrapping `VulkanDeviceContext.queue`."""

    def __init__(self, ctx: VulkanDeviceContext, *, max_command_buffer_count: int = 64, label: str = ''):
        self.ctx = ctx
        self.max_command_buffer_count = int(max_command_buffer_count)
        self.label = label

    def command_buffer(self, *, label: str = '') -> VulkanCommandBufferImpl:
        return VulkanCommandBufferImpl(self, label=label)
