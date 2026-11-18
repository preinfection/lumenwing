#!/usr/bin/env python3
"""Real `VkPipeline` + `VkPipelineLayout` `MTLRenderPipelineState` for Phase 2.C.

Consumes Phase 2.B's AIR -> SPIR-V translator output (`TranslatedShader` or raw
SPIR-V bytes) to create:
- `VulkanLibraryImpl` / `VulkanFunctionImpl` (`MTLLibrary` / `MTLFunction`)
- `VkShaderModule`s (`vkCreateShaderModule`) for vertex and fragment stages
- `VkDescriptorSetLayout`s for Set 0 (Vertex buffers/textures) and Set 1
  (Fragment buffers/textures)
- `VkPipelineLayout` (`vkCreatePipelineLayout`)
- Pipeline-compatible `VkRenderPass` (`vkCreateRenderPass`)
- `VkPipeline` (`vkCreateGraphicsPipelines`) with dynamic viewport & scissor
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

try:
    from air.parser import MetallibArchive, parse_air_module, parse_metallib
    from air.translate import (
        DescriptorBindingSpec,
        TEXTURE_BINDING_BASE,
        TranslatedShader,
        translate_air_module,
    )
    from metal_heap_impl import (
        VK_ACCESS_COLOR_ATTACHMENT_READ_BIT,
        VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
        VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
        VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,
        VulkanDeviceContext,
        VulkanError,
    )
    from metal_texture_impl import (
        VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
        VK_IMAGE_LAYOUT_UNDEFINED,
        mtl_pixel_format_info,
    )
except ImportError:  # pragma: no cover
    from wsl.air.parser import MetallibArchive, parse_air_module, parse_metallib
    from wsl.air.translate import (
        DescriptorBindingSpec,
        TEXTURE_BINDING_BASE,
        TranslatedShader,
        translate_air_module,
    )
    from wsl.metal_heap_impl import (
        VK_ACCESS_COLOR_ATTACHMENT_READ_BIT,
        VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
        VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
        VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,
        VulkanDeviceContext,
        VulkanError,
    )
    from wsl.metal_texture_impl import (
        VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
        VK_IMAGE_LAYOUT_UNDEFINED,
        mtl_pixel_format_info,
    )


# ---------------------------------------------------------------------------
# Vulkan Pipeline, Descriptor, & RenderPass Constants
# ---------------------------------------------------------------------------

VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO = 18
VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO = 19
VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO = 20
VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO = 22
VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO = 23
VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO = 24
VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO = 26
VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO = 27
VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO = 28
VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO = 30
VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO = 32
VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO = 38

VK_SHADER_STAGE_VERTEX_BIT = 0x00000001
VK_SHADER_STAGE_FRAGMENT_BIT = 0x00000010
VK_SHADER_STAGE_COMPUTE_BIT = 0x00000020

VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER = 1
VK_DESCRIPTOR_TYPE_STORAGE_BUFFER = 7

VK_PRIMITIVE_TOPOLOGY_POINT_LIST = 0
VK_PRIMITIVE_TOPOLOGY_LINE_LIST = 1
VK_PRIMITIVE_TOPOLOGY_LINE_STRIP = 2
VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST = 3
VK_PRIMITIVE_TOPOLOGY_TRIANGLE_STRIP = 4

MTL_TO_VK_PRIMITIVE_TOPOLOGY: dict[int, int] = {
    0: VK_PRIMITIVE_TOPOLOGY_POINT_LIST,
    1: VK_PRIMITIVE_TOPOLOGY_LINE_LIST,
    2: VK_PRIMITIVE_TOPOLOGY_LINE_STRIP,
    3: VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST,
    4: VK_PRIMITIVE_TOPOLOGY_TRIANGLE_STRIP,
}

VK_POLYGON_MODE_FILL = 0
VK_CULL_MODE_NONE = 0
VK_FRONT_FACE_COUNTER_CLOCKWISE = 0

VK_ATTACHMENT_LOAD_OP_LOAD = 0
VK_ATTACHMENT_LOAD_OP_CLEAR = 1
VK_ATTACHMENT_LOAD_OP_DONT_CARE = 2

VK_ATTACHMENT_STORE_OP_STORE = 0
VK_ATTACHMENT_STORE_OP_DONT_CARE = 1

VK_PIPELINE_BIND_POINT_GRAPHICS = 0
VK_SUBPASS_EXTERNAL = 0xFFFFFFFF

VK_DYNAMIC_STATE_VIEWPORT = 0
VK_DYNAMIC_STATE_SCISSOR = 1

VK_COLOR_COMPONENT_RGBA = 0xF


# ---------------------------------------------------------------------------
# Vulkan ctypes ABI Structures (verified byte-exact against vulkan_core.h)
# ---------------------------------------------------------------------------

class VkShaderModuleCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('codeSize', ctypes.c_size_t),
        ('pCode', ctypes.POINTER(ctypes.c_uint32)),
    ]


class VkDescriptorSetLayoutBinding(ctypes.Structure):
    _fields_ = [
        ('binding', ctypes.c_uint32),
        ('descriptorType', ctypes.c_uint32),
        ('descriptorCount', ctypes.c_uint32),
        ('stageFlags', ctypes.c_uint32),
        ('pImmutableSamplers', ctypes.POINTER(ctypes.c_uint64)),
    ]


class VkDescriptorSetLayoutCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('bindingCount', ctypes.c_uint32),
        ('pBindings', ctypes.POINTER(VkDescriptorSetLayoutBinding)),
    ]


class VkPipelineLayoutCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('setLayoutCount', ctypes.c_uint32),
        ('pSetLayouts', ctypes.POINTER(ctypes.c_uint64)),
        ('pushConstantRangeCount', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('pPushConstantRanges', ctypes.c_void_p),
    ]


class VkAttachmentDescription(ctypes.Structure):
    _fields_ = [
        ('flags', ctypes.c_uint32),
        ('format', ctypes.c_uint32),
        ('samples', ctypes.c_uint32),
        ('loadOp', ctypes.c_uint32),
        ('storeOp', ctypes.c_uint32),
        ('stencilLoadOp', ctypes.c_uint32),
        ('stencilStoreOp', ctypes.c_uint32),
        ('initialLayout', ctypes.c_uint32),
        ('finalLayout', ctypes.c_uint32),
    ]


class VkAttachmentReference(ctypes.Structure):
    _fields_ = [
        ('attachment', ctypes.c_uint32),
        ('layout', ctypes.c_uint32),
    ]


class VkSubpassDescription(ctypes.Structure):
    _fields_ = [
        ('flags', ctypes.c_uint32),
        ('pipelineBindPoint', ctypes.c_uint32),
        ('inputAttachmentCount', ctypes.c_uint32),
        ('_pad0', ctypes.c_uint32),
        ('pInputAttachments', ctypes.POINTER(VkAttachmentReference)),
        ('colorAttachmentCount', ctypes.c_uint32),
        ('_pad1', ctypes.c_uint32),
        ('pColorAttachments', ctypes.POINTER(VkAttachmentReference)),
        ('pResolveAttachments', ctypes.POINTER(VkAttachmentReference)),
        ('pDepthStencilAttachment', ctypes.POINTER(VkAttachmentReference)),
        ('preserveAttachmentCount', ctypes.c_uint32),
        ('_pad2', ctypes.c_uint32),
        ('pPreserveAttachments', ctypes.POINTER(ctypes.c_uint32)),
    ]


class VkSubpassDependency(ctypes.Structure):
    _fields_ = [
        ('srcSubpass', ctypes.c_uint32),
        ('dstSubpass', ctypes.c_uint32),
        ('srcStageMask', ctypes.c_uint32),
        ('dstStageMask', ctypes.c_uint32),
        ('srcAccessMask', ctypes.c_uint32),
        ('dstAccessMask', ctypes.c_uint32),
        ('dependencyFlags', ctypes.c_uint32),
    ]


class VkRenderPassCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('attachmentCount', ctypes.c_uint32),
        ('pAttachments', ctypes.POINTER(VkAttachmentDescription)),
        ('subpassCount', ctypes.c_uint32),
        ('_pad0', ctypes.c_uint32),
        ('pSubpasses', ctypes.POINTER(VkSubpassDescription)),
        ('dependencyCount', ctypes.c_uint32),
        ('_pad1', ctypes.c_uint32),
        ('pDependencies', ctypes.POINTER(VkSubpassDependency)),
    ]


class VkPipelineShaderStageCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('stage', ctypes.c_uint32),
        ('module', ctypes.c_uint64),
        ('pName', ctypes.c_char_p),
        ('pSpecializationInfo', ctypes.c_void_p),
    ]


class VkVertexInputBindingDescription(ctypes.Structure):
    _fields_ = [
        ('binding', ctypes.c_uint32),
        ('stride', ctypes.c_uint32),
        ('inputRate', ctypes.c_uint32),
    ]


class VkVertexInputAttributeDescription(ctypes.Structure):
    _fields_ = [
        ('location', ctypes.c_uint32),
        ('binding', ctypes.c_uint32),
        ('format', ctypes.c_uint32),
        ('offset', ctypes.c_uint32),
    ]


class VkPipelineVertexInputStateCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('vertexBindingDescriptionCount', ctypes.c_uint32),
        ('pVertexBindingDescriptions', ctypes.POINTER(VkVertexInputBindingDescription)),
        ('vertexAttributeDescriptionCount', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('pVertexAttributeDescriptions', ctypes.POINTER(VkVertexInputAttributeDescription)),
    ]


class VkPipelineInputAssemblyStateCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('topology', ctypes.c_uint32),
        ('primitiveRestartEnable', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
    ]


class VkViewport(ctypes.Structure):
    _fields_ = [
        ('x', ctypes.c_float),
        ('y', ctypes.c_float),
        ('width', ctypes.c_float),
        ('height', ctypes.c_float),
        ('minDepth', ctypes.c_float),
        ('maxDepth', ctypes.c_float),
    ]


class VkOffset2D(ctypes.Structure):
    _fields_ = [('x', ctypes.c_int32), ('y', ctypes.c_int32)]


class VkExtent2D(ctypes.Structure):
    _fields_ = [('width', ctypes.c_uint32), ('height', ctypes.c_uint32)]


class VkRect2D(ctypes.Structure):
    _fields_ = [('offset', VkOffset2D), ('extent', VkExtent2D)]


class VkPipelineViewportStateCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('viewportCount', ctypes.c_uint32),
        ('pViewports', ctypes.POINTER(VkViewport)),
        ('scissorCount', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
        ('pScissors', ctypes.POINTER(VkRect2D)),
    ]


class VkPipelineRasterizationStateCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('depthClampEnable', ctypes.c_uint32),
        ('rasterizerDiscardEnable', ctypes.c_uint32),
        ('polygonMode', ctypes.c_uint32),
        ('cullMode', ctypes.c_uint32),
        ('frontFace', ctypes.c_uint32),
        ('depthBiasEnable', ctypes.c_uint32),
        ('depthBiasConstantFactor', ctypes.c_float),
        ('depthBiasClamp', ctypes.c_float),
        ('depthBiasSlopeFactor', ctypes.c_float),
        ('lineWidth', ctypes.c_float),
        ('_pad', ctypes.c_uint32),
    ]


class VkPipelineMultisampleStateCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('rasterizationSamples', ctypes.c_uint32),
        ('sampleShadingEnable', ctypes.c_uint32),
        ('minSampleShading', ctypes.c_float),
        ('pSampleMask', ctypes.POINTER(ctypes.c_uint32)),
        ('alphaToCoverageEnable', ctypes.c_uint32),
        ('alphaToOneEnable', ctypes.c_uint32),
    ]


class VkPipelineColorBlendAttachmentState(ctypes.Structure):
    _fields_ = [
        ('blendEnable', ctypes.c_uint32),
        ('srcColorBlendFactor', ctypes.c_uint32),
        ('dstColorBlendFactor', ctypes.c_uint32),
        ('colorBlendOp', ctypes.c_uint32),
        ('srcAlphaBlendFactor', ctypes.c_uint32),
        ('dstAlphaBlendFactor', ctypes.c_uint32),
        ('alphaBlendOp', ctypes.c_uint32),
        ('colorWriteMask', ctypes.c_uint32),
    ]


class VkPipelineColorBlendStateCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('logicOpEnable', ctypes.c_uint32),
        ('logicOp', ctypes.c_uint32),
        ('attachmentCount', ctypes.c_uint32),
        ('pAttachments', ctypes.POINTER(VkPipelineColorBlendAttachmentState)),
        ('blendConstants', ctypes.c_float * 4),
    ]


class VkPipelineDynamicStateCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('dynamicStateCount', ctypes.c_uint32),
        ('pDynamicStates', ctypes.POINTER(ctypes.c_uint32)),
    ]


class VkGraphicsPipelineCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('stageCount', ctypes.c_uint32),
        ('pStages', ctypes.POINTER(VkPipelineShaderStageCreateInfo)),
        ('pVertexInputState', ctypes.POINTER(VkPipelineVertexInputStateCreateInfo)),
        ('pInputAssemblyState', ctypes.POINTER(VkPipelineInputAssemblyStateCreateInfo)),
        ('pTessellationState', ctypes.c_void_p),
        ('pViewportState', ctypes.POINTER(VkPipelineViewportStateCreateInfo)),
        ('pRasterizationState', ctypes.POINTER(VkPipelineRasterizationStateCreateInfo)),
        ('pMultisampleState', ctypes.POINTER(VkPipelineMultisampleStateCreateInfo)),
        ('pDepthStencilState', ctypes.c_void_p),
        ('pColorBlendState', ctypes.POINTER(VkPipelineColorBlendStateCreateInfo)),
        ('pDynamicState', ctypes.POINTER(VkPipelineDynamicStateCreateInfo)),
        ('layout', ctypes.c_uint64),
        ('renderPass', ctypes.c_uint64),
        ('subpass', ctypes.c_uint32),
        ('_pad0', ctypes.c_uint32),
        ('basePipelineHandle', ctypes.c_uint64),
        ('basePipelineIndex', ctypes.c_int32),
        ('_pad1', ctypes.c_uint32),
    ]


# ---------------------------------------------------------------------------
# RenderPass Builder Helper (shared with `metal_command_impl.py`)
# ---------------------------------------------------------------------------

def create_single_color_render_pass(
    ctx: VulkanDeviceContext,
    *,
    vk_format: int,
    sample_count: int = 1,
    load_op: int = VK_ATTACHMENT_LOAD_OP_CLEAR,
    store_op: int = VK_ATTACHMENT_STORE_OP_STORE,
    initial_layout: int = VK_IMAGE_LAYOUT_UNDEFINED,
    final_layout: int = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
) -> int:
    att = VkAttachmentDescription(
        flags=0,
        format=vk_format,
        samples=max(1, int(sample_count)),
        loadOp=load_op,
        storeOp=store_op,
        stencilLoadOp=VK_ATTACHMENT_LOAD_OP_DONT_CARE,
        stencilStoreOp=VK_ATTACHMENT_STORE_OP_DONT_CARE,
        initialLayout=initial_layout,
        finalLayout=final_layout,
    )
    color_ref = VkAttachmentReference(
        attachment=0,
        layout=VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
    )
    subpass = VkSubpassDescription(
        flags=0,
        pipelineBindPoint=VK_PIPELINE_BIND_POINT_GRAPHICS,
        inputAttachmentCount=0,
        pInputAttachments=None,
        colorAttachmentCount=1,
        pColorAttachments=ctypes.pointer(color_ref),
        pResolveAttachments=None,
        pDepthStencilAttachment=None,
        preserveAttachmentCount=0,
        pPreserveAttachments=None,
    )
    dep = VkSubpassDependency(
        srcSubpass=VK_SUBPASS_EXTERNAL,
        dstSubpass=0,
        srcStageMask=VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
        dstStageMask=VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
        srcAccessMask=0,
        dstAccessMask=VK_ACCESS_COLOR_ATTACHMENT_READ_BIT | VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
        dependencyFlags=0,
    )
    rp_info = VkRenderPassCreateInfo(
        sType=VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO,
        pNext=None,
        flags=0,
        attachmentCount=1,
        pAttachments=ctypes.pointer(att),
        subpassCount=1,
        pSubpasses=ctypes.pointer(subpass),
        dependencyCount=1,
        pDependencies=ctypes.pointer(dep),
    )
    fn_create = ctx.resolve(
        'vkCreateRenderPass',
        ctypes.c_int32,
        [ctypes.c_void_p, ctypes.POINTER(VkRenderPassCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
    )
    rp = ctypes.c_uint64(0)
    res = int(fn_create(ctypes.c_void_p(ctx.device), ctypes.byref(rp_info), None, ctypes.byref(rp)))
    if res < 0 or not rp.value:
        raise VulkanError('vkCreateRenderPass', res if res < 0 else -3)
    return int(rp.value)


# ---------------------------------------------------------------------------
# MTLLibrary & MTLFunction Implementations
# ---------------------------------------------------------------------------

@dataclass
class VulkanFunctionImpl:
    library: VulkanLibraryImpl
    name: str
    stage: str
    translated: TranslatedShader


class VulkanLibraryImpl:
    """`MTLLibrary` backed by `.metallib` / AIR bitcode / LLVM-IR."""

    def __init__(self, ctx: VulkanDeviceContext, source: bytes | str | Path, *, label: str = ''):
        self.ctx = ctx
        self.label = label
        if isinstance(source, Path) or (isinstance(source, str) and '\n' not in source and Path(source).exists()):
            self.raw_data: bytes | str = Path(source).read_bytes()
        elif isinstance(source, (bytes, bytearray, memoryview)):
            self.raw_data = bytes(source)
        else:
            self.raw_data = str(source)

        self._archive: MetallibArchive | None = None
        if isinstance(self.raw_data, bytes) and self.raw_data[:4] == b'MTLB':
            self._archive = parse_metallib(self.raw_data)

    @property
    def function_names(self) -> list[str]:
        if self._archive is not None:
            return [e.name for e in self._archive.entries]
        mod = parse_air_module(self.raw_data)
        return [ep.name for ep in mod.entry_points]

    def new_function(self, name: str, *, stage: str | None = None) -> VulkanFunctionImpl:
        if self._archive is not None:
            entry = self._archive.get_entry(name=name, stage=stage)
            inferred_stage = entry.stage
            translated = translate_air_module(self.raw_data, inferred_stage, entry_point=name)
        else:
            mod = parse_air_module(self.raw_data)
            ep = mod.find_entry_point(name=name, stage=stage)
            inferred_stage = ep.stage
            translated = translate_air_module(mod, inferred_stage, entry_point=name)
        return VulkanFunctionImpl(library=self, name=name, stage=inferred_stage, translated=translated)


# ---------------------------------------------------------------------------
# MTLRenderPipelineState Implementation
# ---------------------------------------------------------------------------

def create_vk_shader_module(ctx: VulkanDeviceContext, spirv_bytes: bytes) -> int:
    if len(spirv_bytes) == 0 or len(spirv_bytes) % 4 != 0:
        raise ValueError(f'Invalid SPIR-V byte length {len(spirv_bytes)}')
    word_count = len(spirv_bytes) // 4
    code_arr = (ctypes.c_uint32 * word_count).from_buffer_copy(spirv_bytes)
    info = VkShaderModuleCreateInfo(
        sType=VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,
        pNext=None,
        flags=0,
        codeSize=len(spirv_bytes),
        pCode=code_arr,
    )
    fn_create = ctx.resolve(
        'vkCreateShaderModule',
        ctypes.c_int32,
        [ctypes.c_void_p, ctypes.POINTER(VkShaderModuleCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
    )
    handle = ctypes.c_uint64(0)
    res = int(fn_create(ctypes.c_void_p(ctx.device), ctypes.byref(info), None, ctypes.byref(handle)))
    if res < 0 or not handle.value:
        raise VulkanError('vkCreateShaderModule', res if res < 0 else -3)
    return int(handle.value)


class VulkanRenderPipelineStateImpl:
    """`MTLRenderPipelineState` backed by `VkPipeline`, `VkPipelineLayout`, and `VkRenderPass`."""

    def __init__(
        self,
        ctx: VulkanDeviceContext,
        *,
        vk_pipeline: int,
        vk_pipeline_layout: int,
        vk_render_pass: int,
        set_layouts: tuple[int, int],
        vs_module: int,
        fs_module: int,
        color_pixel_format: int,
        vk_color_format: int,
        sample_count: int,
        descriptor_bindings: tuple[DescriptorBindingSpec, ...],
        topology: int = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST,
        label: str = '',
    ):
        self.ctx = ctx
        self.vk_pipeline = int(vk_pipeline)
        self.vk_pipeline_layout = int(vk_pipeline_layout)
        self.vk_render_pass = int(vk_render_pass)
        self.set_layouts = set_layouts
        self.vs_module = int(vs_module)
        self.fs_module = int(fs_module)
        self.color_pixel_format = int(color_pixel_format)
        self.vk_color_format = int(vk_color_format)
        self.sample_count = int(sample_count)
        self.descriptor_bindings = descriptor_bindings
        self.topology = int(topology)
        self.label = label

    @classmethod
    def from_shaders(
        cls,
        ctx: VulkanDeviceContext,
        *,
        vertex_shader: TranslatedShader | VulkanFunctionImpl | bytes,
        fragment_shader: TranslatedShader | VulkanFunctionImpl | bytes,
        color_pixel_format: int = 80,  # MTLPixelFormatBGRA8Unorm
        sample_count: int = 1,
        blending_enabled: bool = False,
        primitive_topology: int = 3,  # MTLPrimitiveTypeTriangle
        label: str = '',
    ) -> VulkanRenderPipelineStateImpl:
        vs_tr = (
            vertex_shader.translated
            if isinstance(vertex_shader, VulkanFunctionImpl)
            else (
                vertex_shader
                if isinstance(vertex_shader, TranslatedShader)
                else TranslatedShader(vertex_shader, 'vertex', 'main', 'vs', (), (), (), (1, 1, 1))
            )
        )
        fs_tr = (
            fragment_shader.translated
            if isinstance(fragment_shader, VulkanFunctionImpl)
            else (
                fragment_shader
                if isinstance(fragment_shader, TranslatedShader)
                else TranslatedShader(fragment_shader, 'fragment', 'main', 'fs', (), (), (), (1, 1, 1))
            )
        )

        vk_color_fmt, _bpp, _aspect = mtl_pixel_format_info(color_pixel_format)
        vk_topo = MTL_TO_VK_PRIMITIVE_TOPOLOGY.get(int(primitive_topology), VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST)

        vs_mod = create_vk_shader_module(ctx, vs_tr.spirv_bytes)
        fs_mod = 0
        set0_layout = 0
        set1_layout = 0
        pipe_layout = 0
        render_pass = 0
        pipeline = 0

        fn_create_dsl = ctx.resolve(
            'vkCreateDescriptorSetLayout',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkDescriptorSetLayoutCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        fn_create_pl = ctx.resolve(
            'vkCreatePipelineLayout',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(VkPipelineLayoutCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )
        fn_create_gp = ctx.resolve(
            'vkCreateGraphicsPipelines',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_uint32, ctypes.POINTER(VkGraphicsPipelineCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)],
        )

        try:
            fs_mod = create_vk_shader_module(ctx, fs_tr.spirv_bytes)

            def _make_set_layout(bindings: Sequence[DescriptorBindingSpec], stage_flag: int) -> int:
                vk_bindings: list[VkDescriptorSetLayoutBinding] = []
                for spec in bindings:
                    dtype = (
                        VK_DESCRIPTOR_TYPE_STORAGE_BUFFER
                        if spec.kind == 'buffer'
                        else VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER
                    )
                    vk_bindings.append(
                        VkDescriptorSetLayoutBinding(
                            binding=spec.binding,
                            descriptorType=dtype,
                            descriptorCount=1,
                            stageFlags=stage_flag,
                            pImmutableSamplers=None,
                        )
                    )
                arr = (VkDescriptorSetLayoutBinding * len(vk_bindings))(*vk_bindings) if vk_bindings else None
                dsl_info = VkDescriptorSetLayoutCreateInfo(
                    sType=VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,
                    pNext=None,
                    flags=0,
                    bindingCount=len(vk_bindings),
                    pBindings=arr,
                )
                out = ctypes.c_uint64(0)
                r = int(fn_create_dsl(ctypes.c_void_p(ctx.device), ctypes.byref(dsl_info), None, ctypes.byref(out)))
                if r < 0 or not out.value:
                    raise VulkanError('vkCreateDescriptorSetLayout', r if r < 0 else -3)
                return int(out.value)

            set0_specs = [b for b in vs_tr.descriptor_bindings if b.descriptor_set == 0]
            set1_specs = [b for b in fs_tr.descriptor_bindings if b.descriptor_set == 1]
            set0_layout = _make_set_layout(set0_specs, VK_SHADER_STAGE_VERTEX_BIT)
            set1_layout = _make_set_layout(set1_specs, VK_SHADER_STAGE_FRAGMENT_BIT)

            dsl_arr = (ctypes.c_uint64 * 2)(set0_layout, set1_layout)
            pl_info = VkPipelineLayoutCreateInfo(
                sType=VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,
                pNext=None,
                flags=0,
                setLayoutCount=2,
                pSetLayouts=dsl_arr,
                pushConstantRangeCount=0,
                pPushConstantRanges=None,
            )
            pl_out = ctypes.c_uint64(0)
            res = int(fn_create_pl(ctypes.c_void_p(ctx.device), ctypes.byref(pl_info), None, ctypes.byref(pl_out)))
            if res < 0 or not pl_out.value:
                raise VulkanError('vkCreatePipelineLayout', res if res < 0 else -3)
            pipe_layout = int(pl_out.value)

            render_pass = create_single_color_render_pass(
                ctx,
                vk_format=vk_color_fmt,
                sample_count=sample_count,
            )

            vs_entry = vs_tr.entry_name.encode('utf-8')
            fs_entry = fs_tr.entry_name.encode('utf-8')
            stages = (VkPipelineShaderStageCreateInfo * 2)(
                VkPipelineShaderStageCreateInfo(
                    sType=VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
                    pNext=None,
                    flags=0,
                    stage=VK_SHADER_STAGE_VERTEX_BIT,
                    module=vs_mod,
                    pName=vs_entry,
                    pSpecializationInfo=None,
                ),
                VkPipelineShaderStageCreateInfo(
                    sType=VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
                    pNext=None,
                    flags=0,
                    stage=VK_SHADER_STAGE_FRAGMENT_BIT,
                    module=fs_mod,
                    pName=fs_entry,
                    pSpecializationInfo=None,
                ),
            )

            vi_state = VkPipelineVertexInputStateCreateInfo(
                sType=VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO,
                pNext=None,
                flags=0,
                vertexBindingDescriptionCount=0,
                pVertexBindingDescriptions=None,
                vertexAttributeDescriptionCount=0,
                pVertexAttributeDescriptions=None,
            )
            ia_state = VkPipelineInputAssemblyStateCreateInfo(
                sType=VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO,
                pNext=None,
                flags=0,
                topology=vk_topo,
                primitiveRestartEnable=0,
            )
            vp_state = VkPipelineViewportStateCreateInfo(
                sType=VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO,
                pNext=None,
                flags=0,
                viewportCount=1,
                pViewports=None,
                scissorCount=1,
                pScissors=None,
            )
            rast_state = VkPipelineRasterizationStateCreateInfo(
                sType=VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO,
                pNext=None,
                flags=0,
                depthClampEnable=0,
                rasterizerDiscardEnable=0,
                polygonMode=VK_POLYGON_MODE_FILL,
                cullMode=VK_CULL_MODE_NONE,
                frontFace=VK_FRONT_FACE_COUNTER_CLOCKWISE,
                depthBiasEnable=0,
                depthBiasConstantFactor=0.0,
                depthBiasClamp=0.0,
                depthBiasSlopeFactor=0.0,
                lineWidth=1.0,
            )
            ms_state = VkPipelineMultisampleStateCreateInfo(
                sType=VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO,
                pNext=None,
                flags=0,
                rasterizationSamples=max(1, int(sample_count)),
                sampleShadingEnable=0,
                minSampleShading=1.0,
                pSampleMask=None,
                alphaToCoverageEnable=0,
                alphaToOneEnable=0,
            )
            # Standard alpha blending if requested (SRC_ALPHA=6, ONE_MINUS_SRC_ALPHA=7, ADD=0)
            cb_att = VkPipelineColorBlendAttachmentState(
                blendEnable=1 if blending_enabled else 0,
                srcColorBlendFactor=6 if blending_enabled else 1,
                dstColorBlendFactor=7 if blending_enabled else 0,
                colorBlendOp=0,
                srcAlphaBlendFactor=1,
                dstAlphaBlendFactor=7 if blending_enabled else 0,
                alphaBlendOp=0,
                colorWriteMask=VK_COLOR_COMPONENT_RGBA,
            )
            cb_state = VkPipelineColorBlendStateCreateInfo(
                sType=VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO,
                pNext=None,
                flags=0,
                logicOpEnable=0,
                logicOp=0,
                attachmentCount=1,
                pAttachments=ctypes.pointer(cb_att),
                blendConstants=(ctypes.c_float * 4)(0.0, 0.0, 0.0, 0.0),
            )
            dyn_states = (ctypes.c_uint32 * 2)(VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR)
            dyn_state = VkPipelineDynamicStateCreateInfo(
                sType=VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO,
                pNext=None,
                flags=0,
                dynamicStateCount=2,
                pDynamicStates=dyn_states,
            )

            gp_info = VkGraphicsPipelineCreateInfo(
                sType=VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO,
                pNext=None,
                flags=0,
                stageCount=2,
                pStages=stages,
                pVertexInputState=ctypes.pointer(vi_state),
                pInputAssemblyState=ctypes.pointer(ia_state),
                pTessellationState=None,
                pViewportState=ctypes.pointer(vp_state),
                pRasterizationState=ctypes.pointer(rast_state),
                pMultisampleState=ctypes.pointer(ms_state),
                pDepthStencilState=None,
                pColorBlendState=ctypes.pointer(cb_state),
                pDynamicState=ctypes.pointer(dyn_state),
                layout=pipe_layout,
                renderPass=render_pass,
                subpass=0,
                basePipelineHandle=0,
                basePipelineIndex=-1,
            )
            pipe_out = ctypes.c_uint64(0)
            res = int(fn_create_gp(ctypes.c_void_p(ctx.device), 0, 1, ctypes.byref(gp_info), None, ctypes.byref(pipe_out)))
            if res < 0 or not pipe_out.value:
                raise VulkanError('vkCreateGraphicsPipelines', res if res < 0 else -3)
            pipeline = int(pipe_out.value)
        except Exception:
            cls._cleanup_handles(ctx, pipeline, pipe_layout, render_pass, (set0_layout, set1_layout), vs_mod, fs_mod)
            raise

        all_bindings = (*vs_tr.descriptor_bindings, *fs_tr.descriptor_bindings)
        return cls(
            ctx,
            vk_pipeline=pipeline,
            vk_pipeline_layout=pipe_layout,
            vk_render_pass=render_pass,
            set_layouts=(set0_layout, set1_layout),
            vs_module=vs_mod,
            fs_module=fs_mod,
            color_pixel_format=color_pixel_format,
            vk_color_format=vk_color_fmt,
            sample_count=sample_count,
            descriptor_bindings=all_bindings,
            topology=vk_topo,
            label=label,
        )

    @staticmethod
    def _cleanup_handles(
        ctx: VulkanDeviceContext,
        pipeline: int,
        pipe_layout: int,
        render_pass: int,
        set_layouts: tuple[int, int],
        vs_mod: int,
        fs_mod: int,
    ) -> None:
        if not ctx.device:
            return
        if pipeline:
            ctx.resolve('vkDestroyPipeline', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])(ctypes.c_void_p(ctx.device), pipeline, None)
        if pipe_layout:
            ctx.resolve('vkDestroyPipelineLayout', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])(ctypes.c_void_p(ctx.device), pipe_layout, None)
        if render_pass:
            ctx.resolve('vkDestroyRenderPass', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])(ctypes.c_void_p(ctx.device), render_pass, None)
        for dsl in set_layouts:
            if dsl:
                ctx.resolve('vkDestroyDescriptorSetLayout', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])(ctypes.c_void_p(ctx.device), dsl, None)
        for sm in (vs_mod, fs_mod):
            if sm:
                ctx.resolve('vkDestroyShaderModule', None, [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p])(ctypes.c_void_p(ctx.device), sm, None)

    def destroy(self) -> None:
        self._cleanup_handles(
            self.ctx,
            self.vk_pipeline,
            self.vk_pipeline_layout,
            self.vk_render_pass,
            self.set_layouts,
            self.vs_module,
            self.fs_module,
        )
        self.vk_pipeline = 0
        self.vk_pipeline_layout = 0
        self.vk_render_pass = 0
        self.set_layouts = (0, 0)
        self.vs_module = 0
        self.fs_module = 0

    def __del__(self) -> None:
        try:
            self.destroy()
        except Exception:
            pass
