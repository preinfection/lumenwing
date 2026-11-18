#!/usr/bin/env python3
"""ARM64 Metal.framework -> host Vulkan shim skeleton and logging null driver.

Architectural role:
- Intercepts Apple's public `Metal.framework` C entry points and Objective-C
  protocol/descriptor selectors at the framework boundary instead of emulating
  Apple's proprietary IOKit `IOAccelerator` / `AGXMetal*` GPU drivers.
- Provides a complete, Apple-header-aligned dispatch table covering `MTLDevice`,
  `MTLCommandQueue`, `MTLCommandBuffer`, `MTLBuffer`, `MTLTexture`,
  `MTLRenderPipelineState`, `MTLRenderCommandEncoder`, supporting compute/blit/
  sync/library protocols, `CAMetalLayer` / `CAMetalDrawable`, and Metal
  descriptor classes.
- Implements a stateful "null driver" that logs every C and Objective-C call,
  returns plausible aligned 64-bit handles, tracks retain counts and resource/
  encoder lifecycles, backs `MTLBuffer.contents` with real addressable memory,
  and optionally populates `MTLDevice` capabilities from `wsl.vulkan_bridge`.
- Integrates both standalone (inside `DummyMetalHarness` with zero Unicorn
  dependency) and attached to `wsl/arm64_bridge.py`'s `HostBridge` for real
  ARM64 Mach-O guest execution.

No AIR-to-SPIR-V shader translation or `VkCommandBuffer` GPU submission is
performed in this skeleton; see `docs/metal-shim-2026-11.md` for the stage-2
mapping plan.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import logging
import struct
import time
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Sequence

try:
    from vulkan_bridge import VulkanBridge, VulkanPhysicalDevice, VulkanUnavailableError
except ImportError:  # pragma: no cover - package-qualified import fallback
    from wsl.vulkan_bridge import VulkanBridge, VulkanPhysicalDevice, VulkanUnavailableError

LOGGER = logging.getLogger('macrun.metal')
if not LOGGER.handlers:
    LOGGER.addHandler(logging.NullHandler())

METAL_FRAMEWORK_PATHS: tuple[str, ...] = (
    '/System/Library/Frameworks/Metal.framework/Versions/A/Metal',
    '/System/Library/Frameworks/Metal.framework/Metal',
)
QUARTZCORE_FRAMEWORK_PATHS: tuple[str, ...] = (
    '/System/Library/Frameworks/QuartzCore.framework/Versions/A/QuartzCore',
    '/System/Library/Frameworks/QuartzCore.framework/QuartzCore',
)
COREGRAPHICS_FRAMEWORK_PATHS: tuple[str, ...] = (
    '/System/Library/Frameworks/CoreGraphics.framework/Versions/A/CoreGraphics',
    '/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics',
)


# ---------------------------------------------------------------------------
# Public Apple Metal constants (from Apple's public Metal/*.h headers)
# ---------------------------------------------------------------------------

class MTLPixelFormat:
    Invalid = 0
    A8Unorm = 1
    R8Unorm = 10
    R8Snorm = 12
    R8Uint = 13
    R8Sint = 14
    R16Unorm = 20
    R16Float = 25
    RG8Unorm = 30
    R32Uint = 53
    R32Sint = 54
    R32Float = 55
    RG16Float = 65
    RGBA8Unorm = 70
    RGBA8Unorm_sRGB = 71
    RGBA8Snorm = 72
    RGBA8Uint = 73
    RGBA8Sint = 74
    BGRA8Unorm = 80
    BGRA8Unorm_sRGB = 81
    RGB10A2Unorm = 90
    RG11B10Float = 92
    RG32Float = 105
    RGBA16Unorm = 110
    RGBA16Float = 115
    RGBA32Uint = 123
    RGBA32Sint = 124
    RGBA32Float = 125
    BC1_RGBA = 130
    BC7_RGBAUnorm = 152
    Depth16Unorm = 250
    Depth32Float = 252
    Stencil8 = 253
    Depth24Unorm_Stencil8 = 255
    Depth32Float_Stencil8 = 260


class MTLStorageMode:
    Shared = 0
    Managed = 1
    Private = 2
    Memoryless = 3


class MTLCPUCacheMode:
    DefaultCache = 0
    WriteCombined = 1


class MTLHazardTrackingMode:
    Default = 0
    Untracked = 1
    Tracked = 2


class MTLResourceOptions:
    CPUCacheModeDefaultCache = MTLCPUCacheMode.DefaultCache
    CPUCacheModeWriteCombined = MTLCPUCacheMode.WriteCombined
    StorageModeShared = MTLStorageMode.Shared << 4
    StorageModeManaged = MTLStorageMode.Managed << 4
    StorageModePrivate = MTLStorageMode.Private << 4
    StorageModeMemoryless = MTLStorageMode.Memoryless << 4
    HazardTrackingModeDefault = MTLHazardTrackingMode.Default << 8
    HazardTrackingModeUntracked = MTLHazardTrackingMode.Untracked << 8
    HazardTrackingModeTracked = MTLHazardTrackingMode.Tracked << 8


class MTLPurgeableState:
    KeepCurrent = 1
    NonVolatile = 2
    Volatile = 3
    Empty = 4


class MTLCommandBufferStatus:
    NotEnqueued = 0
    Enqueued = 1
    Committed = 2
    Scheduled = 3
    Completed = 4
    Error = 5


class MTLPrimitiveType:
    Point = 0
    Line = 1
    LineStrip = 2
    Triangle = 3
    TriangleStrip = 4


class MTLIndexType:
    UInt16 = 0
    UInt32 = 1


class MTLLoadAction:
    DontCare = 0
    Load = 1
    Clear = 2


class MTLStoreAction:
    DontCare = 0
    Store = 1
    MultisampleResolve = 2
    StoreAndMultisampleResolve = 3
    Unknown = 4
    CustomSampleDepthStore = 5


class MTLTextureType:
    Type1D = 0
    Type1DArray = 1
    Type2D = 2
    Type2DArray = 3
    Type2DMultisample = 4
    TypeCube = 5
    TypeCubeArray = 6
    Type3D = 7
    Type2DMultisampleArray = 8
    TypeTextureBuffer = 9


class MTLTextureUsage:
    Unknown = 0x0000
    ShaderRead = 0x0001
    ShaderWrite = 0x0002
    RenderTarget = 0x0004
    PixelFormatView = 0x0010


class MTLGPUFamily:
    Apple1 = 1001
    Apple2 = 1002
    Apple3 = 1003
    Apple4 = 1004
    Apple5 = 1005
    Apple6 = 1006
    Apple7 = 1007
    Apple8 = 1008
    Apple9 = 1009
    Mac2 = 2002
    Common1 = 3001
    Common2 = 3002
    Common3 = 3003
    Metal3 = 5001


# ---------------------------------------------------------------------------
# Declarative Dispatch Table Specifications
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CFunctionSpec:
    name: str
    symbol: str
    arity: int
    encoding: str
    return_kind: str
    vulkan_target: str
    framework: str = 'Metal'


@dataclass(frozen=True)
class SelectorSpec:
    selector: str
    encoding: str
    return_kind: str
    vulkan_target: str
    is_class_method: bool = False
    factory_kind: str | None = None
    prop_get: str | None = None
    prop_set: str | None = None

    @property
    def arity(self) -> int:
        return self.selector.count(':')


def _sel(
    selector: str,
    encoding: str,
    return_kind: str,
    vulkan_target: str,
    *,
    cls_method: bool = False,
    factory: str | None = None,
    get: str | None = None,
    set_: str | None = None,
) -> SelectorSpec:
    return SelectorSpec(
        selector=selector,
        encoding=encoding,
        return_kind=return_kind,
        vulkan_target=vulkan_target,
        is_class_method=cls_method,
        factory_kind=factory,
        prop_get=get,
        prop_set=set_,
    )


def _prop_u64(getter: str, setter: str, vk_target: str) -> tuple[SelectorSpec, SelectorSpec]:
    return (
        _sel(getter, 'Q@:', 'u64', vk_target, get=getter),
        _sel(setter, 'v@:Q', 'void', vk_target, set_=getter),
    )


def _prop_bool(getter: str, setter: str, vk_target: str, *, prop_name: str | None = None) -> tuple[SelectorSpec, SelectorSpec]:
    key = prop_name or getter
    return (
        _sel(getter, 'B@:', 'bool', vk_target, get=key),
        _sel(setter, 'v@:B', 'void', vk_target, set_=key),
    )


def _prop_handle(getter: str, setter: str, vk_target: str) -> tuple[SelectorSpec, SelectorSpec]:
    return (
        _sel(getter, '@@:', 'handle', vk_target, get=getter),
        _sel(setter, 'v@:@', 'void', vk_target, set_=getter),
    )


METAL_C_ENTRYPOINTS: dict[str, CFunctionSpec] = {
    spec.name: spec
    for spec in (
        CFunctionSpec(
            name='MTLCreateSystemDefaultDevice',
            symbol='_MTLCreateSystemDefaultDevice',
            arity=0,
            encoding='@',
            return_kind='handle',
            vulkan_target='vkCreateInstance + vkEnumeratePhysicalDevices + pick_physical_device',
        ),
        CFunctionSpec(
            name='MTLCopyAllDevices',
            symbol='_MTLCopyAllDevices',
            arity=0,
            encoding='@',
            return_kind='handle',
            vulkan_target='vkEnumeratePhysicalDevices -> NSArray<MTLDevice>',
        ),
        CFunctionSpec(
            name='MTLCopyAllDevicesWithObserver',
            symbol='_MTLCopyAllDevicesWithObserver',
            arity=2,
            encoding='@^@@?',
            return_kind='handle',
            vulkan_target='vkEnumeratePhysicalDevices + hotplug observer token',
        ),
        CFunctionSpec(
            name='MTLRemoveDeviceObserver',
            symbol='_MTLRemoveDeviceObserver',
            arity=1,
            encoding='v@',
            return_kind='void',
            vulkan_target='unregister hotplug observer token',
        ),
        CFunctionSpec(
            name='CGDirectDisplayCopyCurrentMetalDevice',
            symbol='_CGDirectDisplayCopyCurrentMetalDevice',
            arity=1,
            encoding='@I',
            return_kind='handle',
            vulkan_target='display -> selected VkPhysicalDevice / MTLDevice',
            framework='CoreGraphics',
        ),
    )
}


NSOBJECT_SELECTORS: tuple[SelectorSpec, ...] = (
    _sel('alloc', '@@:', 'handle', 'host object allocation', cls_method=True),
    _sel('new', '@@:', 'handle', 'host object alloc+init', cls_method=True),
    _sel('init', '@@:', 'handle', 'host object initialization'),
    _sel('copy', '@@:', 'handle', 'shallow descriptor/handle copy'),
    _sel('mutableCopy', '@@:', 'handle', 'shallow descriptor/handle copy'),
    _sel('retain', '@@:', 'handle', 'host reference count +1'),
    _sel('release', 'v@:', 'void', 'host reference count -1'),
    _sel('autorelease', '@@:', 'handle', 'autorelease pool passthrough'),
    _sel('retainCount', 'Q@:', 'u64', 'host reference count query'),
    _sel('class', '#@:', 'handle', 'Objective-C isa query'),
    _sel('superclass', '#@:', 'handle', 'Objective-C superclass query'),
    _sel('self', '@@:', 'handle', 'identity return'),
    _sel('respondsToSelector:', 'B@::', 'bool', 'dispatch table selector lookup'),
    _sel('conformsToProtocol:', 'B@:@', 'bool', 'protocol conformance check'),
    _sel('isKindOfClass:', 'B@:#', 'bool', 'class hierarchy check'),
    _sel('isMemberOfClass:', 'B@:#', 'bool', 'exact class check'),
    _sel('description', '@@:', 'handle', 'debug string handle'),
    _sel('debugDescription', '@@:', 'handle', 'debug string handle'),
    _sel('hash', 'Q@:', 'u64', 'object handle hash'),
    _sel('isEqual:', 'B@:@', 'bool', 'handle identity comparison'),
)

MTLRESOURCE_SELECTORS: tuple[SelectorSpec, ...] = (
    _sel('device', '@@:', 'handle', 'parent VkDevice / MTLDevice', get='device'),
    *_prop_handle('label', 'setLabel:', 'VK_EXT_debug_utils VkDebugUtilsObjectNameInfoEXT'),
    _sel('cpuCacheMode', 'Q@:', 'u64', 'VkMemoryPropertyFlags cache bits', get='cpuCacheMode'),
    _sel('storageMode', 'Q@:', 'u64', 'VkMemoryPropertyFlags (HOST_VISIBLE vs DEVICE_LOCAL)', get='storageMode'),
    _sel('hazardTrackingMode', 'Q@:', 'u64', 'automatic VkMemoryBarrier2 tracking mode', get='hazardTrackingMode'),
    _sel('resourceOptions', 'Q@:', 'u64', 'packed MTLResourceOptions', get='resourceOptions'),
    _sel('setPurgeableState:', 'Q@:Q', 'u64', 'VK_EXT_pageable_device_local_memory priority hint'),
    _sel('heap', '@@:', 'handle', 'backing MTLHeap / VkDeviceMemory pool', get='heap'),
    _sel('heapOffset', 'Q@:', 'u64', 'suballocation offset inside VkDeviceMemory', get='heapOffset'),
    _sel('allocatedSize', 'Q@:', 'u64', 'VkMemoryRequirements.size', get='allocatedSize'),
    _sel('makeAliasable', 'v@:', 'void', 'mark VkDeviceMemory range aliasable'),
    _sel('isAliasable', 'B@:', 'bool', 'aliasing state query', get='isAliasable'),
)

MTLCOMMANDENCODER_SELECTORS: tuple[SelectorSpec, ...] = (
    _sel('device', '@@:', 'handle', 'parent VkDevice / MTLDevice', get='device'),
    *_prop_handle('label', 'setLabel:', 'vkCmdBeginDebugUtilsLabelEXT'),
    _sel('endEncoding', 'v@:', 'void', 'vkCmdEndRendering / finalize encoder state'),
    _sel('insertDebugSignpost:', 'v@:@', 'void', 'vkCmdInsertDebugUtilsLabelEXT'),
    _sel('pushDebugGroup:', 'v@:@', 'void', 'vkCmdBeginDebugUtilsLabelEXT'),
    _sel('popDebugGroup', 'v@:', 'void', 'vkCmdEndDebugUtilsLabelEXT'),
    _sel('barrierAfterQueueStages:beforeStages:', 'v@:QQ', 'void', 'vkCmdPipelineBarrier2 (VkMemoryBarrier2)'),
)


def _build_protocol_table() -> dict[str, dict[str, SelectorSpec]]:
    raw: dict[str, Sequence[SelectorSpec]] = {
        'NSObject': NSOBJECT_SELECTORS,
        'MTLResource': (*NSOBJECT_SELECTORS, *MTLRESOURCE_SELECTORS),
        'MTLCommandEncoder': (*NSOBJECT_SELECTORS, *MTLCOMMANDENCODER_SELECTORS),
        'MTLDevice': (
            *NSOBJECT_SELECTORS,
            # Identity & limits
            _sel('name', '@@:', 'handle', 'VkPhysicalDeviceProperties.deviceName'),
            _sel('registryID', 'Q@:', 'u64', 'VkPhysicalDeviceProperties.pipelineCacheUUID', get='registryID'),
            _sel('architecture', '@@:', 'handle', 'MTLArchitecture from VkPhysicalDeviceProperties', factory='MTLArchitecture'),
            _sel('maxThreadsPerThreadgroup', '{MTLSize=QQQ}@:', 'mtl_size', 'VkPhysicalDeviceLimits.maxComputeWorkGroupSize'),
            _sel('isLowPower', 'B@:', 'bool', 'VkPhysicalDeviceType != DISCRETE_GPU', get='isLowPower'),
            _sel('isHeadless', 'B@:', 'bool', 'WSI surface availability', get='isHeadless'),
            _sel('isRemovable', 'B@:', 'bool', 'external GPU flag', get='isRemovable'),
            _sel('hasUnifiedMemory', 'B@:', 'bool', 'DEVICE_LOCAL & HOST_VISIBLE unified heap check', get='hasUnifiedMemory'),
            _sel('recommendedMaxWorkingSetSize', 'Q@:', 'u64', 'VkMemoryHeap DEVICE_LOCAL size', get='recommendedMaxWorkingSetSize'),
            _sel('location', 'Q@:', 'u64', 'MTLDeviceLocationBuiltIn', get='location'),
            _sel('locationNumber', 'Q@:', 'u64', 'PCI/adapter ordinal', get='locationNumber'),
            _sel('maxTransferRate', 'Q@:', 'u64', 'PCIe/UMA bandwidth hint', get='maxTransferRate'),
            _sel('isDepth24Stencil8PixelFormatSupported', 'B@:', 'bool', 'vkGetPhysicalDeviceFormatProperties(D24_UNORM_S8_UINT)', get='isDepth24Stencil8PixelFormatSupported'),
            _sel('readWriteTextureSupport', 'Q@:', 'u64', 'MTLReadWriteTextureTier2 via shaderStorageImageReadWithoutFormat', get='readWriteTextureSupport'),
            _sel('argumentBuffersSupport', 'Q@:', 'u64', 'MTLArgumentBuffersTier2 via VK_EXT_descriptor_indexing + BDA', get='argumentBuffersSupport'),
            _sel('areRasterOrderGroupsSupported', 'B@:', 'bool', 'VK_EXT_fragment_shader_interlock', get='areRasterOrderGroupsSupported'),
            _sel('supports32BitFloatFiltering', 'B@:', 'bool', 'VK_FORMAT_R32_SFLOAT linear filter check', get='supports32BitFloatFiltering'),
            _sel('supports32BitMSAA', 'B@:', 'bool', 'sampledImageColorSampleCounts check', get='supports32BitMSAA'),
            _sel('supportsQueryTextureLOD', 'B@:', 'bool', 'OpImageQueryLod support', get='supportsQueryTextureLOD'),
            _sel('supportsBCTextureCompression', 'B@:', 'bool', 'VkPhysicalDeviceFeatures.textureCompressionBC', get='supportsBCTextureCompression'),
            _sel('supportsPullModelInterpolation', 'B@:', 'bool', 'VkPhysicalDeviceFeatures.sampleRateShading', get='supportsPullModelInterpolation'),
            _sel('areBarycentricCoordsSupported', 'B@:', 'bool', 'VK_KHR_fragment_shader_barycentric', get='areBarycentricCoordsSupported'),
            _sel('supportsShaderBarycentricCoordinates', 'B@:', 'bool', 'VK_KHR_fragment_shader_barycentric', get='supportsShaderBarycentricCoordinates'),
            _sel('currentAllocatedSize', 'Q@:', 'u64', 'tracked live VkDeviceMemory bytes'),
            _sel('maxBufferLength', 'Q@:', 'u64', 'VkPhysicalDeviceMaintenance3Properties.maxMemoryAllocationSize', get='maxBufferLength'),
            _sel('maxThreadgroupMemoryLength', 'Q@:', 'u64', 'VkPhysicalDeviceLimits.maxComputeSharedMemorySize', get='maxThreadgroupMemoryLength'),
            _sel('maxArgumentBufferSamplerCount', 'Q@:', 'u64', 'maxDescriptorSetSamplers', get='maxArgumentBufferSamplerCount'),
            _sel('areProgrammableSamplePositionsSupported', 'B@:', 'bool', 'VK_EXT_sample_locations', get='areProgrammableSamplePositionsSupported'),
            _sel('supportsFamily:', 'B@:q', 'bool', 'feature-profile check against VkPhysicalDeviceFeatures2'),
            _sel('supportsFeatureSet:', 'B@:Q', 'bool', 'legacy MTLFeatureSet compatibility table'),
            _sel('supportsTextureSampleCount:', 'B@:Q', 'bool', 'VkPhysicalDeviceLimits.framebufferColorSampleCounts'),
            _sel('supportsVertexAmplificationCount:', 'B@:Q', 'bool', 'VK_KHR_multiview / viewport array check'),
            _sel('supportsDynamicLibraries', 'B@:', 'bool', 'MTLVisibleFunctionTable / shader module linking', get='supportsDynamicLibraries'),
            _sel('supportsRaytracing', 'B@:', 'bool', 'VK_KHR_acceleration_structure + VK_KHR_ray_query', get='supportsRaytracing'),
            _sel('supportsFunctionPointers', 'B@:', 'bool', 'callable shaders / function tables', get='supportsFunctionPointers'),
            _sel('minimumLinearTextureAlignmentForPixelFormat:', 'Q@:Q', 'u64', 'VkPhysicalDeviceLimits.optimalBufferCopyRowPitchAlignment'),
            _sel('minimumTextureBufferAlignmentForPixelFormat:', 'Q@:Q', 'u64', 'VkPhysicalDeviceLimits.minTexelBufferOffsetAlignment'),
            # Command queues
            _sel('newCommandQueue', '@@:', 'handle', 'vkGetDeviceQueue + VkCommandPool + timeline VkSemaphore', factory='MTLCommandQueue'),
            _sel('newCommandQueueWithMaxCommandBufferCount:', '@@:Q', 'handle', 'vkGetDeviceQueue + bounded VkCommandBuffer pool', factory='MTLCommandQueue'),
            _sel('newCommandQueueWithDescriptor:', '@@:@', 'handle', 'vkGetDeviceQueue from MTLCommandQueueDescriptor', factory='MTLCommandQueue'),
            # Buffers
            _sel('newBufferWithLength:options:', '@@:QQ', 'handle', 'vkCreateBuffer + vkAllocateMemory + vkBindBufferMemory', factory='MTLBuffer'),
            _sel('newBufferWithBytes:length:options:', '@@:^vQQ', 'handle', 'vkCreateBuffer + mapped memcpy / staging upload', factory='MTLBuffer'),
            _sel('newBufferWithBytesNoCopy:length:options:deallocator:', '@@:^vQQ@?', 'handle', 'VK_EXT_external_memory_host or shadow VkBuffer', factory='MTLBuffer'),
            # Textures, samplers, depth-stencil, heaps
            _sel('newTextureWithDescriptor:', '@@:@', 'handle', 'vkCreateImage + vkAllocateMemory + vkCreateImageView', factory='MTLTexture'),
            _sel('newTextureWithDescriptor:iosurface:plane:', '@@:@^vQ', 'handle', 'IOSurface shared backing -> VkImage + VkImageView', factory='MTLTexture'),
            _sel('newSharedTextureWithDescriptor:', '@@:@', 'handle', 'exportable VkImage', factory='MTLTexture'),
            _sel('newSharedTextureWithHandle:', '@@:@', 'handle', 'imported VkImage from shared handle', factory='MTLTexture'),
            _sel('newSamplerStateWithDescriptor:', '@@:@', 'handle', 'vkCreateSampler', factory='MTLSamplerState'),
            _sel('newDepthStencilStateWithDescriptor:', '@@:@', 'handle', 'immutable depth/stencil state object', factory='MTLDepthStencilState'),
            _sel('newHeapWithDescriptor:', '@@:@', 'handle', 'vkAllocateMemory pool for suballocation', factory='MTLHeap'),
            _sel('heapBufferSizeAndAlignWithLength:options:', '{MTLSizeAndAlign=QQ}@:QQ', 'size_align', 'vkGetBufferMemoryRequirements2'),
            _sel('heapTextureSizeAndAlignWithDescriptor:', '{MTLSizeAndAlign=QQ}@:@', 'size_align', 'vkGetImageMemoryRequirements2'),
            # Libraries & pipelines
            _sel('newDefaultLibrary', '@@:', 'handle', 'load bundle default.metallib -> AIR parser', factory='MTLLibrary'),
            _sel('newDefaultLibraryWithBundle:error:', '@@:@^@', 'handle', 'load NSBundle metallib -> AIR parser', factory='MTLLibrary'),
            _sel('newLibraryWithFile:error:', '@@:@^@', 'handle', 'read .metallib file -> metal2vulkan AIR->SPIR-V', factory='MTLLibrary'),
            _sel('newLibraryWithURL:error:', '@@:@^@', 'handle', 'read .metallib NSURL -> metal2vulkan AIR->SPIR-V', factory='MTLLibrary'),
            _sel('newLibraryWithData:error:', '@@:@^@', 'handle', 'parse dispatch_data_t metallib -> metal2vulkan AIR->SPIR-V', factory='MTLLibrary'),
            _sel('newLibraryWithSource:options:error:', '@@:@@^@', 'handle', 'MSL source compiler -> SPIR-V VkShaderModule', factory='MTLLibrary'),
            _sel('newLibraryWithSource:options:completionHandler:', 'v@:@@@?', 'void', 'async MSL compile -> callback block'),
            _sel('newRenderPipelineStateWithDescriptor:error:', '@@:@^@', 'handle', 'vkCreateGraphicsPipelines + VkPipelineLayout', factory='MTLRenderPipelineState'),
            _sel('newRenderPipelineStateWithDescriptor:options:reflection:error:', '@@:@Q^@^@', 'handle', 'vkCreateGraphicsPipelines + SPIR-V reflection', factory='MTLRenderPipelineState'),
            _sel('newRenderPipelineStateWithDescriptor:completionHandler:', 'v@:@@?', 'void', 'async vkCreateGraphicsPipelines'),
            _sel('newRenderPipelineStateWithDescriptor:options:completionHandler:', 'v@:@Q@?', 'void', 'async vkCreateGraphicsPipelines + reflection'),
            _sel('newComputePipelineStateWithFunction:error:', '@@:@^@', 'handle', 'vkCreateComputePipelines + VkPipelineLayout', factory='MTLComputePipelineState'),
            _sel('newComputePipelineStateWithFunction:options:reflection:error:', '@@:@Q^@^@', 'handle', 'vkCreateComputePipelines + reflection', factory='MTLComputePipelineState'),
            _sel('newComputePipelineStateWithDescriptor:options:reflection:error:', '@@:@Q^@^@', 'handle', 'vkCreateComputePipelines from descriptor', factory='MTLComputePipelineState'),
            _sel('newComputePipelineStateWithFunction:completionHandler:', 'v@:@@?', 'void', 'async vkCreateComputePipelines'),
            # Synchronization
            _sel('newFence', '@@:', 'handle', 'vkCreateEvent (intra-queue synchronization)', factory='MTLFence'),
            _sel('newEvent', '@@:', 'handle', 'vkCreateSemaphore (VK_SEMAPHORE_TYPE_TIMELINE)', factory='MTLEvent'),
            _sel('newSharedEvent', '@@:', 'handle', 'exportable timeline VkSemaphore + host waiter', factory='MTLSharedEvent'),
            _sel('newSharedEventWithHandle:', '@@:@', 'handle', 'imported timeline VkSemaphore', factory='MTLSharedEvent'),
        ),
        'MTLArchitecture': (
            *NSOBJECT_SELECTORS,
            _sel('name', '@@:', 'handle', 'architecture string handle'),
        ),
        'MTLCommandQueue': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            *_prop_handle('label', 'setLabel:', 'VK_EXT_debug_utils queue label'),
            _sel('commandBuffer', '@@:', 'handle', 'vkAllocateCommandBuffers(VK_COMMAND_BUFFER_LEVEL_PRIMARY)', factory='MTLCommandBuffer'),
            _sel('commandBufferWithDescriptor:', '@@:@', 'handle', 'vkAllocateCommandBuffers with descriptor options', factory='MTLCommandBuffer'),
            _sel('commandBufferWithUnretainedReferences', '@@:', 'handle', 'vkAllocateCommandBuffers (unretained fast path)', factory='MTLCommandBuffer'),
            _sel('insertDebugCaptureBoundary', 'v@:', 'void', 'RenderDoc / frame-capture boundary marker'),
        ),
        'MTLCommandBuffer': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            _sel('commandQueue', '@@:', 'handle', 'parent MTLCommandQueue', get='commandQueue'),
            _sel('retainedReferences', 'B@:', 'bool', 'whether resources are retained until completion', get='retainedReferences'),
            _sel('errorOptions', 'Q@:', 'u64', 'MTLCommandBufferErrorOption', get='errorOptions'),
            *_prop_handle('label', 'setLabel:', 'VK_EXT_debug_utils command buffer label'),
            _sel('kernelStartTime', 'd@:', 'f64', 'host submission timestamp'),
            _sel('kernelEndTime', 'd@:', 'f64', 'host submission end timestamp'),
            _sel('GPUStartTime', 'd@:', 'f64', 'VkQueryPool timestamp start'),
            _sel('GPUEndTime', 'd@:', 'f64', 'VkQueryPool timestamp end'),
            _sel('logs', '@@:', 'handle', 'MTLLogContainer shader validation logs'),
            _sel('status', 'Q@:', 'u64', 'VkFence / timeline semaphore poll -> MTLCommandBufferStatus', get='status'),
            _sel('error', '@@:', 'handle', 'NSError if VK_ERROR_DEVICE_LOST / encoder failure'),
            _sel('enqueue', 'v@:', 'void', 'reserve submission order slot in MTLCommandQueue'),
            _sel('commit', 'v@:', 'void', 'vkEndCommandBuffer + vkQueueSubmit2'),
            _sel('addScheduledHandler:', 'v@:@?', 'void', 'register post-vkQueueSubmit host/guest callback'),
            _sel('addCompletedHandler:', 'v@:@?', 'void', 'register fence-signaled host/guest callback'),
            _sel('presentDrawable:', 'v@:@', 'void', 'schedule CAMetalDrawable -> IOSurface / WindowServer present'),
            _sel('presentDrawable:atTime:', 'v@:@d', 'void', 'timed drawable presentation'),
            _sel('presentDrawable:afterMinimumDuration:', 'v@:@d', 'void', 'minimum-duration paced presentation'),
            _sel('waitUntilScheduled', 'v@:', 'void', 'flush queue submission gate'),
            _sel('waitUntilCompleted', 'v@:', 'void', 'vkWaitForFences / vkWaitSemaphores'),
            _sel('renderCommandEncoderWithDescriptor:', '@@:@', 'handle', 'vkCmdBeginRendering (Vulkan 1.3 dynamic rendering)', factory='MTLRenderCommandEncoder'),
            _sel('computeCommandEncoder', '@@:', 'handle', 'begin compute dispatch recording scope', factory='MTLComputeCommandEncoder'),
            _sel('computeCommandEncoderWithDescriptor:', '@@:@', 'handle', 'begin compute recording with descriptor', factory='MTLComputeCommandEncoder'),
            _sel('computeCommandEncoderWithDispatchType:', '@@:Q', 'handle', 'serial/concurrent compute scope', factory='MTLComputeCommandEncoder'),
            _sel('blitCommandEncoder', '@@:', 'handle', 'begin transfer/copy recording scope', factory='MTLBlitCommandEncoder'),
            _sel('blitCommandEncoderWithDescriptor:', '@@:@', 'handle', 'begin transfer scope with descriptor', factory='MTLBlitCommandEncoder'),
            _sel('parallelRenderCommandEncoderWithDescriptor:', '@@:@', 'handle', 'secondary VkCommandBuffer render pass fan-out', factory='MTLRenderCommandEncoder'),
            _sel('encodeWaitForEvent:value:', 'v@:@Q', 'void', 'VkSemaphoreSubmitInfo wait value'),
            _sel('encodeSignalEvent:value:', 'v@:@Q', 'void', 'VkSemaphoreSubmitInfo signal value'),
            _sel('pushDebugGroup:', 'v@:@', 'void', 'vkCmdBeginDebugUtilsLabelEXT'),
            _sel('popDebugGroup', 'v@:', 'void', 'vkCmdEndDebugUtilsLabelEXT'),
        ),
        'MTLBuffer': (
            *NSOBJECT_SELECTORS,
            *MTLRESOURCE_SELECTORS,
            _sel('length', 'Q@:', 'u64', 'VkBufferCreateInfo.size', get='length'),
            _sel('contents', '^v@:', 'ptr', 'vkMapMemory persistent host pointer', get='contents'),
            _sel('didModifyRange:', 'v@:{_NSRange=QQ}', 'void', 'vkFlushMappedMemoryRanges (Managed mode)'),
            _sel('newTextureWithDescriptor:offset:bytesPerRow:', '@@:@QQ', 'handle', 'vkCreateBufferView / linear VkImage alias', factory='MTLTexture'),
            _sel('addDebugMarker:range:', 'v@:@{_NSRange=QQ}', 'void', 'buffer range debug annotation'),
            _sel('removeAllDebugMarkers', 'v@:', 'void', 'clear buffer debug annotations'),
            _sel('remoteStorageBuffer', '@@:', 'handle', 'peer device buffer alias'),
            _sel('newRemoteBufferViewForDevice:', '@@:@', 'handle', 'cross-device buffer view', factory='MTLBuffer'),
            _sel('gpuAddress', 'Q@:', 'u64', 'vkGetBufferDeviceAddress (VK_KHR_buffer_device_address)', get='gpuAddress'),
        ),
        'MTLTexture': (
            *NSOBJECT_SELECTORS,
            *MTLRESOURCE_SELECTORS,
            _sel('rootResource', '@@:', 'handle', 'parent MTLBuffer / MTLTexture if view', get='rootResource'),
            _sel('parentTexture', '@@:', 'handle', 'source MTLTexture for texture views', get='parentTexture'),
            _sel('parentRelativeLevel', 'Q@:', 'u64', 'VkImageSubresourceRange.baseMipLevel', get='parentRelativeLevel'),
            _sel('parentRelativeSlice', 'Q@:', 'u64', 'VkImageSubresourceRange.baseArrayLayer', get='parentRelativeSlice'),
            _sel('buffer', '@@:', 'handle', 'backing MTLBuffer for linear texture views', get='buffer'),
            _sel('bufferOffset', 'Q@:', 'u64', 'byte offset into backing MTLBuffer', get='bufferOffset'),
            _sel('bufferBytesPerRow', 'Q@:', 'u64', 'row pitch in backing MTLBuffer', get='bufferBytesPerRow'),
            _sel('iosurface', '^v@:', 'ptr', 'bound IOSurfaceRef handle', get='iosurface'),
            _sel('iosurfacePlane', 'Q@:', 'u64', 'IOSurface plane index', get='iosurfacePlane'),
            _sel('textureType', 'Q@:', 'u64', 'VkImageType / VkImageViewType', get='textureType'),
            _sel('pixelFormat', 'Q@:', 'u64', 'MTLPixelFormat -> VkFormat table', get='pixelFormat'),
            _sel('width', 'Q@:', 'u64', 'VkExtent3D.width', get='width'),
            _sel('height', 'Q@:', 'u64', 'VkExtent3D.height', get='height'),
            _sel('depth', 'Q@:', 'u64', 'VkExtent3D.depth', get='depth'),
            _sel('mipmapLevelCount', 'Q@:', 'u64', 'VkImageCreateInfo.mipLevels', get='mipmapLevelCount'),
            _sel('sampleCount', 'Q@:', 'u64', 'VkSampleCountFlagBits', get='sampleCount'),
            _sel('arrayLength', 'Q@:', 'u64', 'VkImageCreateInfo.arrayLayers', get='arrayLength'),
            _sel('usage', 'Q@:', 'u64', 'VkImageUsageFlags', get='usage'),
            _sel('isShareable', 'B@:', 'bool', 'external memory export flag', get='isShareable'),
            _sel('isFramebufferOnly', 'B@:', 'bool', 'ATTACHMENT_OPTIMAL-only hint', get='isFramebufferOnly'),
            _sel('allowGPUOptimizedContents', 'B@:', 'bool', 'VK_IMAGE_TILING_OPTIMAL flag', get='allowGPUOptimizedContents'),
            _sel('compressionType', 'q@:', 'u64', 'MTLTextureCompressionType', get='compressionType'),
            _sel('gpuResourceID', '{MTLResourceID=Q}@:', 'u64', 'descriptor-indexing bindless texture index', get='gpuResourceID'),
            _sel('swizzle', '{MTLTextureSwizzleChannels=CCCC}@:', 'u64', 'VkComponentMapping', get='swizzle'),
            _sel('getBytes:bytesPerRow:bytesPerImage:fromRegion:mipmapLevel:slice:', 'v@:^vQQ{MTLRegion={MTLOrigin=QQQ}{MTLSize=QQQ}}QQ', 'void', 'staging vkCmdCopyImageToBuffer readback'),
            _sel('getBytes:bytesPerRow:fromRegion:mipmapLevel:', 'v@:^vQ{MTLRegion={MTLOrigin=QQQ}{MTLSize=QQQ}}Q', 'void', '2D staging vkCmdCopyImageToBuffer readback'),
            _sel('replaceRegion:mipmapLevel:slice:withBytes:bytesPerRow:bytesPerImage:', 'v@:{MTLRegion={MTLOrigin=QQQ}{MTLSize=QQQ}}QQr^vQQ', 'void', 'staging buffer + vkCmdCopyBufferToImage upload'),
            _sel('replaceRegion:mipmapLevel:withBytes:bytesPerRow:', 'v@:{MTLRegion={MTLOrigin=QQQ}{MTLSize=QQQ}}Qr^vQ', 'void', '2D staging buffer + vkCmdCopyBufferToImage upload'),
            _sel('newTextureViewWithPixelFormat:', '@@:Q', 'handle', 'vkCreateImageView with reinterpreted VkFormat', factory='MTLTexture'),
            _sel('newTextureViewWithPixelFormat:textureType:levels:slices:', '@@:QQ{_NSRange=QQ}{_NSRange=QQ}', 'handle', 'vkCreateImageView subresource range', factory='MTLTexture'),
            _sel('newTextureViewWithPixelFormat:textureType:levels:slices:swizzle:', '@@:QQ{_NSRange=QQ}{_NSRange=QQ}{MTLTextureSwizzleChannels=CCCC}', 'handle', 'vkCreateImageView + VkComponentMapping', factory='MTLTexture'),
            _sel('newSharedTextureHandle', '@@:', 'handle', 'export shared texture token', factory='MTLSharedTextureHandle'),
        ),
        'MTLRenderPipelineState': (
            *NSOBJECT_SELECTORS,
            _sel('label', '@@:', 'handle', 'pipeline debug name', get='label'),
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            _sel('maxTotalThreadsPerThreadgroup', 'Q@:', 'u64', 'tile/mesh workgroup limit', get='maxTotalThreadsPerThreadgroup'),
            _sel('threadgroupSizeMatchesTileSize', 'B@:', 'bool', 'tile shading match flag', get='threadgroupSizeMatchesTileSize'),
            _sel('imageblockSampleLength', 'Q@:', 'u64', 'tile imageblock sample bytes', get='imageblockSampleLength'),
            _sel('imageblockMemoryLengthForDimensions:', 'Q@:{MTLSize=QQQ}', 'u64', 'tile imageblock total bytes'),
            _sel('supportIndirectCommandBuffers', 'B@:', 'bool', 'VK_EXT_device_generated_commands flag', get='supportIndirectCommandBuffers'),
            _sel('gpuResourceID', '{MTLResourceID=Q}@:', 'u64', 'pipeline handle ID', get='gpuResourceID'),
            _sel('shaderValidation', 'q@:', 'u64', 'MTLShaderValidation mode', get='shaderValidation'),
            _sel('functionHandleWithFunction:stage:', '@@:@Q', 'handle', 'shader function handle lookup', factory='MTLFunction'),
        ),
        'MTLRenderCommandEncoder': (
            *NSOBJECT_SELECTORS,
            *MTLCOMMANDENCODER_SELECTORS,
            # Pipeline & fixed-function state
            _sel('setRenderPipelineState:', 'v@:@', 'void', 'vkCmdBindPipeline(VK_PIPELINE_BIND_POINT_GRAPHICS)', set_='renderPipelineState'),
            _sel('setViewport:', 'v@:{MTLViewport=dddddd}', 'void', 'vkCmdSetViewport (negative height Y-flip)'),
            _sel('setViewports:count:', 'v@:r^{MTLViewport=dddddd}Q', 'void', 'vkCmdSetViewportWithCount'),
            _sel('setScissorRect:', 'v@:{MTLScissorRect=QQQQ}', 'void', 'vkCmdSetScissor'),
            _sel('setScissorRects:count:', 'v@:r^{MTLScissorRect=QQQQ}Q', 'void', 'vkCmdSetScissorWithCount'),
            _sel('setFrontFacingWinding:', 'v@:Q', 'void', 'vkCmdSetFrontFace', set_='frontFacingWinding'),
            _sel('setCullMode:', 'v@:Q', 'void', 'vkCmdSetCullMode', set_='cullMode'),
            _sel('setDepthClipMode:', 'v@:Q', 'void', 'vkCmdSetDepthClampEnableEXT', set_='depthClipMode'),
            _sel('setDepthBias:slopeScale:clamp:', 'v@:fff', 'void', 'vkCmdSetDepthBias'),
            _sel('setTriangleFillMode:', 'v@:Q', 'void', 'vkCmdSetPolygonModeEXT'),
            _sel('setBlendColorRed:green:blue:alpha:', 'v@:ffff', 'void', 'vkCmdSetBlendConstants'),
            _sel('setDepthStencilState:', 'v@:@', 'void', 'vkCmdSetDepthTestEnable / vkCmdSetDepthCompareOp / StencilOp', set_='depthStencilState'),
            _sel('setStencilReferenceValue:', 'v@:I', 'void', 'vkCmdSetStencilReference(FRONT_AND_BACK)'),
            _sel('setStencilFrontReferenceValue:backReferenceValue:', 'v@:II', 'void', 'vkCmdSetStencilReference(FRONT, BACK)'),
            _sel('setVisibilityResultMode:offset:', 'v@:QQ', 'void', 'vkCmdBeginQuery / vkCmdEndQuery occlusion pool'),
            _sel('setColorStoreAction:atIndex:', 'v@:QQ', 'void', 'deferred dynamic-rendering attachment storeOp'),
            _sel('setDepthStoreAction:', 'v@:Q', 'void', 'deferred depth attachment storeOp'),
            _sel('setStencilStoreAction:', 'v@:Q', 'void', 'deferred stencil attachment storeOp'),
            _sel('setColorStoreActionOptions:atIndex:', 'v@:QQ', 'void', 'attachment store options'),
            _sel('setDepthStoreActionOptions:', 'v@:Q', 'void', 'depth store options'),
            _sel('setStencilStoreActionOptions:', 'v@:Q', 'void', 'stencil store options'),
            # Vertex stage bindings
            _sel('setVertexBytes:length:atIndex:', 'v@:r^vQQ', 'void', 'vkCmdPushConstants / transient UBO slice'),
            _sel('setVertexBuffer:offset:atIndex:', 'v@:@QQ', 'void', 'vkCmdBindVertexBuffers + descriptor buffer slot'),
            _sel('setVertexBuffer:offset:attributeStride:atIndex:', 'v@:@QQQ', 'void', 'vkCmdBindVertexBuffers2 dynamic stride'),
            _sel('setVertexBufferOffset:atIndex:', 'v@:QQ', 'void', 'update dynamic UBO/VBO offset'),
            _sel('setVertexBuffers:offsets:withRange:', 'v@:r^@r^Q{_NSRange=QQ}', 'void', 'batch vertex buffer bind'),
            _sel('setVertexTexture:atIndex:', 'v@:@Q', 'void', 'descriptor set sampled/storage image bind (VS)'),
            _sel('setVertexTextures:withRange:', 'v@:r^@{_NSRange=QQ}', 'void', 'batch vertex texture bind'),
            _sel('setVertexSamplerState:atIndex:', 'v@:@Q', 'void', 'descriptor set VkSampler bind (VS)'),
            _sel('setVertexSamplerState:lodMinClamp:lodMaxClamp:atIndex:', 'v@:@ffQ', 'void', 'sampler bind with dynamic LOD clamp (VS)'),
            _sel('setVertexSamplerStates:withRange:', 'v@:r^@{_NSRange=QQ}', 'void', 'batch vertex sampler bind'),
            # Fragment stage bindings
            _sel('setFragmentBytes:length:atIndex:', 'v@:r^vQQ', 'void', 'vkCmdPushConstants / transient UBO slice (FS)'),
            _sel('setFragmentBuffer:offset:atIndex:', 'v@:@QQ', 'void', 'descriptor set UBO/SSBO bind (FS)'),
            _sel('setFragmentBufferOffset:atIndex:', 'v@:QQ', 'void', 'update dynamic UBO/SSBO offset (FS)'),
            _sel('setFragmentBuffers:offsets:withRange:', 'v@:r^@r^Q{_NSRange=QQ}', 'void', 'batch fragment buffer bind'),
            _sel('setFragmentTexture:atIndex:', 'v@:@Q', 'void', 'descriptor set sampled/storage image bind (FS)'),
            _sel('setFragmentTextures:withRange:', 'v@:r^@{_NSRange=QQ}', 'void', 'batch fragment texture bind'),
            _sel('setFragmentSamplerState:atIndex:', 'v@:@Q', 'void', 'descriptor set VkSampler bind (FS)'),
            _sel('setFragmentSamplerState:lodMinClamp:lodMaxClamp:atIndex:', 'v@:@ffQ', 'void', 'sampler bind with dynamic LOD clamp (FS)'),
            _sel('setFragmentSamplerStates:withRange:', 'v@:r^@{_NSRange=QQ}', 'void', 'batch fragment sampler bind'),
            # Residency, heaps, fences, barriers
            _sel('useResource:usage:', 'v@:@Q', 'void', 'residency + hazard layout transition'),
            _sel('useResource:usage:stages:', 'v@:@QQ', 'void', 'stage-scoped hazard transition'),
            _sel('useResources:count:usage:', 'v@:r^@QQ', 'void', 'batch residency transition'),
            _sel('useResources:count:usage:stages:', 'v@:r^@QQQ', 'void', 'batch stage-scoped residency transition'),
            _sel('useHeap:', 'v@:@', 'void', 'mark heap resident for render pass'),
            _sel('useHeap:stages:', 'v@:@Q', 'void', 'stage-scoped heap residency'),
            _sel('useHeaps:count:', 'v@:r^@Q', 'void', 'batch heap residency'),
            _sel('useHeaps:count:stages:', 'v@:r^@QQ', 'void', 'batch stage-scoped heap residency'),
            _sel('updateFence:afterStages:', 'v@:@Q', 'void', 'vkCmdSetEvent2'),
            _sel('waitForFence:beforeStages:', 'v@:@Q', 'void', 'vkCmdWaitEvents2'),
            _sel('memoryBarrierWithScope:afterStages:beforeStages:', 'v@:QQQ', 'void', 'vkCmdPipelineBarrier2'),
            _sel('memoryBarrierWithResources:count:afterStages:beforeStages:', 'v@:r^@QQQ', 'void', 'per-resource vkCmdPipelineBarrier2'),
            # Draw commands
            _sel('drawPrimitives:vertexStart:vertexCount:', 'v@:QQQ', 'void', 'vkCmdDraw(vertexCount, 1, vertexStart, 0)'),
            _sel('drawPrimitives:vertexStart:vertexCount:instanceCount:', 'v@:QQQQ', 'void', 'vkCmdDraw(vertexCount, instanceCount, vertexStart, 0)'),
            _sel('drawPrimitives:vertexStart:vertexCount:instanceCount:baseInstance:', 'v@:QQQQQ', 'void', 'vkCmdDraw(vertexCount, instanceCount, vertexStart, baseInstance)'),
            _sel('drawPrimitives:indirectBuffer:indirectBufferOffset:', 'v@:Q@Q', 'void', 'vkCmdDrawIndirect'),
            _sel('drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:', 'v@:QQQ@Q', 'void', 'vkCmdBindIndexBuffer + vkCmdDrawIndexed'),
            _sel('drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:', 'v@:QQQ@QQ', 'void', 'vkCmdBindIndexBuffer + vkCmdDrawIndexed instanced'),
            _sel('drawIndexedPrimitives:indexCount:indexType:indexBuffer:indexBufferOffset:instanceCount:baseVertex:baseInstance:', 'v@:QQQ@QQqQ', 'void', 'vkCmdBindIndexBuffer + vkCmdDrawIndexed full'),
            _sel('drawIndexedPrimitives:indexType:indexBuffer:indexBufferOffset:indirectBuffer:indirectBufferOffset:', 'v@:QQ@Q@Q', 'void', 'vkCmdBindIndexBuffer + vkCmdDrawIndexedIndirect'),
        ),
        # Supporting Metal protocols & companion classes
        'MTLLibrary': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            *_prop_handle('label', 'setLabel:', 'shader module debug label'),
            _sel('newFunctionWithName:', '@@:@', 'handle', 'resolve entry point in SPIR-V module', factory='MTLFunction'),
            _sel('newFunctionWithName:constantValues:error:', '@@:@@^@', 'handle', 'specialize entry point with VkSpecializationInfo', factory='MTLFunction'),
            _sel('newFunctionWithDescriptor:error:', '@@:@^@', 'handle', 'resolve MTLFunctionDescriptor entry point', factory='MTLFunction'),
            _sel('functionNames', '@@:', 'handle', 'NSArray of exported shader entry points', factory='NSArray'),
            _sel('type', 'q@:', 'u64', 'MTLLibraryTypeExecutable', get='type'),
        ),
        'MTLFunction': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            *_prop_handle('label', 'setLabel:', 'entry point debug label'),
            _sel('name', '@@:', 'handle', 'SPIR-V OpEntryPoint name', get='name'),
            _sel('functionType', 'Q@:', 'u64', 'MTLFunctionType (Vertex=1, Fragment=2, Kernel=3)', get='functionType'),
            _sel('patchType', 'Q@:', 'u64', 'MTLPatchTypeNone', get='patchType'),
            _sel('patchControlPointCount', 'q@:', 'u64', 'tessellation control point count', get='patchControlPointCount'),
            _sel('vertexAttributes', '@@:', 'handle', 'reflected stage-in attributes', factory='NSArray'),
            _sel('stageInputAttributes', '@@:', 'handle', 'reflected stage-input attributes', factory='NSArray'),
            _sel('functionConstantsDictionary', '@@:', 'handle', 'specialization constant metadata'),
            _sel('newArgumentEncoderWithBufferIndex:', '@@:Q', 'handle', 'argument buffer layout encoder', factory='MTLArgumentEncoder'),
        ),
        'MTLArgumentEncoder': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            *_prop_handle('label', 'setLabel:', 'argument encoder label'),
            _sel('encodedLength', 'Q@:', 'u64', 'argument buffer struct byte size', get='encodedLength'),
            _sel('alignment', 'Q@:', 'u64', 'argument buffer alignment', get='alignment'),
            _sel('setArgumentBuffer:offset:', 'v@:@Q', 'void', 'bind target MTLBuffer for BDA/descriptor writes'),
            _sel('setBuffer:offset:atIndex:', 'v@:@QQ', 'void', 'write VkDeviceAddress into argument buffer'),
            _sel('setTexture:atIndex:', 'v@:@Q', 'void', 'write bindless image handle into argument buffer'),
            _sel('setSamplerState:atIndex:', 'v@:@Q', 'void', 'write bindless sampler handle into argument buffer'),
            _sel('constantDataAtIndex:', '^v@:Q', 'ptr', 'pointer to inline constant slot'),
        ),
        'MTLComputePipelineState': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            _sel('label', '@@:', 'handle', 'compute pipeline label', get='label'),
            _sel('maxTotalThreadsPerThreadgroup', 'Q@:', 'u64', 'VkPhysicalDeviceLimits.maxComputeWorkGroupInvocations', get='maxTotalThreadsPerThreadgroup'),
            _sel('threadExecutionWidth', 'Q@:', 'u64', 'subgroupSize (32/64)', get='threadExecutionWidth'),
            _sel('staticThreadgroupMemoryLength', 'Q@:', 'u64', 'workgroup shared memory bytes', get='staticThreadgroupMemoryLength'),
            _sel('supportIndirectCommandBuffers', 'B@:', 'bool', 'indirect compute flag', get='supportIndirectCommandBuffers'),
            _sel('gpuResourceID', '{MTLResourceID=Q}@:', 'u64', 'compute pipeline resource ID', get='gpuResourceID'),
        ),
        'MTLComputeCommandEncoder': (
            *NSOBJECT_SELECTORS,
            *MTLCOMMANDENCODER_SELECTORS,
            _sel('dispatchType', 'Q@:', 'u64', 'MTLDispatchTypeSerial / Concurrent', get='dispatchType'),
            _sel('setComputePipelineState:', 'v@:@', 'void', 'vkCmdBindPipeline(VK_PIPELINE_BIND_POINT_COMPUTE)', set_='computePipelineState'),
            _sel('setBytes:length:atIndex:', 'v@:r^vQQ', 'void', 'vkCmdPushConstants (CS)'),
            _sel('setBuffer:offset:atIndex:', 'v@:@QQ', 'void', 'descriptor set SSBO/UBO bind (CS)'),
            _sel('setBufferOffset:atIndex:', 'v@:QQ', 'void', 'dynamic buffer offset update (CS)'),
            _sel('setBuffers:offsets:withRange:', 'v@:r^@r^Q{_NSRange=QQ}', 'void', 'batch compute buffer bind'),
            _sel('setTexture:atIndex:', 'v@:@Q', 'void', 'descriptor set image bind (CS)'),
            _sel('setTextures:withRange:', 'v@:r^@{_NSRange=QQ}', 'void', 'batch compute texture bind'),
            _sel('setSamplerState:atIndex:', 'v@:@Q', 'void', 'descriptor set sampler bind (CS)'),
            _sel('setThreadgroupMemoryLength:atIndex:', 'v@:QQ', 'void', 'workgroup shared memory dynamic size'),
            _sel('dispatchThreadgroups:threadsPerThreadgroup:', 'v@:{MTLSize=QQQ}{MTLSize=QQQ}', 'void', 'vkCmdDispatch(gx, gy, gz)'),
            _sel('dispatchThreads:threadsPerThreadgroup:', 'v@:{MTLSize=QQQ}{MTLSize=QQQ}', 'void', 'non-uniform vkCmdDispatch'),
            _sel('dispatchThreadgroupsWithIndirectBuffer:indirectBufferOffset:threadsPerThreadgroup:', 'v@:@Q{MTLSize=QQQ}', 'void', 'vkCmdDispatchIndirect'),
            _sel('useResource:usage:', 'v@:@Q', 'void', 'compute resource hazard tracking'),
            _sel('useHeap:', 'v@:@', 'void', 'compute heap residency'),
            _sel('updateFence:', 'v@:@', 'void', 'vkCmdSetEvent2'),
            _sel('waitForFence:', 'v@:@', 'void', 'vkCmdWaitEvents2'),
            _sel('memoryBarrierWithScope:', 'v@:Q', 'void', 'vkCmdPipelineBarrier2 (CS)'),
            _sel('memoryBarrierWithResources:count:', 'v@:r^@Q', 'void', 'per-resource vkCmdPipelineBarrier2 (CS)'),
        ),
        'MTLBlitCommandEncoder': (
            *NSOBJECT_SELECTORS,
            *MTLCOMMANDENCODER_SELECTORS,
            _sel('copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:', 'v@:@Q@QQ', 'void', 'vkCmdCopyBuffer'),
            _sel('copyFromBuffer:sourceOffset:sourceBytesPerRow:sourceBytesPerImage:sourceSize:toTexture:destinationSlice:destinationLevel:destinationOrigin:', 'v@:@QQQ{MTLSize=QQQ}@QQ{MTLOrigin=QQQ}', 'void', 'vkCmdCopyBufferToImage'),
            _sel('copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toBuffer:destinationOffset:destinationBytesPerRow:destinationBytesPerImage:', 'v@:@QQ{MTLOrigin=QQQ}{MTLSize=QQQ}@QQQ', 'void', 'vkCmdCopyImageToBuffer'),
            _sel('copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:toTexture:destinationSlice:destinationLevel:destinationOrigin:', 'v@:@QQ{MTLOrigin=QQQ}{MTLSize=QQQ}@QQ{MTLOrigin=QQQ}', 'void', 'vkCmdCopyImage'),
            _sel('copyFromTexture:toTexture:', 'v@:@@', 'void', 'full-resource vkCmdCopyImage'),
            _sel('fillBuffer:range:value:', 'v@:@{_NSRange=QQ}C', 'void', 'vkCmdFillBuffer'),
            _sel('generateMipmapsForTexture:', 'v@:@', 'void', 'mip-chain vkCmdBlitImage loop'),
            _sel('synchronizeResource:', 'v@:@', 'void', 'vkCmdPipelineBarrier2(HOST_READ_BIT)'),
            _sel('synchronizeTexture:slice:level:', 'v@:@QQ', 'void', 'subresource vkCmdPipelineBarrier2(HOST_READ_BIT)'),
            _sel('optimizeContentsForGPUAccess:', 'v@:@', 'void', 'image layout transition to OPTIMAL'),
            _sel('updateFence:', 'v@:@', 'void', 'vkCmdSetEvent2'),
            _sel('waitForFence:', 'v@:@', 'void', 'vkCmdWaitEvents2'),
        ),
        'MTLSamplerState': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            _sel('label', '@@:', 'handle', 'sampler debug label', get='label'),
            _sel('gpuResourceID', '{MTLResourceID=Q}@:', 'u64', 'bindless sampler index', get='gpuResourceID'),
        ),
        'MTLDepthStencilState': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            _sel('label', '@@:', 'handle', 'depth-stencil debug label', get='label'),
        ),
        'MTLHeap': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            *_prop_handle('label', 'setLabel:', 'VkDeviceMemory debug name'),
            _sel('storageMode', 'Q@:', 'u64', 'heap storage mode', get='storageMode'),
            _sel('cpuCacheMode', 'Q@:', 'u64', 'heap CPU cache mode', get='cpuCacheMode'),
            _sel('hazardTrackingMode', 'Q@:', 'u64', 'heap hazard mode', get='hazardTrackingMode'),
            _sel('resourceOptions', 'Q@:', 'u64', 'packed resource options', get='resourceOptions'),
            _sel('size', 'Q@:', 'u64', 'VkMemoryAllocateInfo.allocationSize', get='size'),
            _sel('usedSize', 'Q@:', 'u64', 'suballocated byte total', get='usedSize'),
            _sel('currentAllocatedSize', 'Q@:', 'u64', 'committed heap bytes', get='size'),
            _sel('maxAvailableSizeWithAlignment:', 'Q@:Q', 'u64', 'largest free suballocation block'),
            _sel('newBufferWithLength:options:', '@@:QQ', 'handle', 'vkCreateBuffer + vkBindBufferMemory(heap)', factory='MTLBuffer'),
            _sel('newBufferWithLength:options:offset:', '@@:QQQ', 'handle', 'placement vkBindBufferMemory(heap, offset)', factory='MTLBuffer'),
            _sel('newTextureWithDescriptor:', '@@:@', 'handle', 'vkCreateImage + vkBindImageMemory(heap)', factory='MTLTexture'),
            _sel('newTextureWithDescriptor:offset:', '@@:@Q', 'handle', 'placement vkBindImageMemory(heap, offset)', factory='MTLTexture'),
            _sel('setPurgeableState:', 'Q@:Q', 'u64', 'heap purgeability hint'),
            _sel('type', 'q@:', 'u64', 'MTLHeapTypeAutomatic / Placement', get='type'),
        ),
        'MTLEvent': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            *_prop_handle('label', 'setLabel:', 'timeline VkSemaphore debug name'),
        ),
        'MTLSharedEvent': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            *_prop_handle('label', 'setLabel:', 'shared timeline VkSemaphore debug name'),
            *_prop_u64('signaledValue', 'setSignaledValue:', 'vkGetSemaphoreCounterValue / vkSignalSemaphore'),
            _sel('newSharedEventHandle', '@@:', 'handle', 'exportable event token', factory='MTLSharedEventHandle'),
            _sel('notifyListener:atValue:block:', 'v@:@Q@?', 'void', 'host waiter thread on vkWaitSemaphores'),
        ),
        'MTLSharedEventHandle': (
            *NSOBJECT_SELECTORS,
            _sel('label', '@@:', 'handle', 'shared event handle label', get='label'),
        ),
        'MTLSharedTextureHandle': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'originating MTLDevice', get='device'),
            _sel('label', '@@:', 'handle', 'shared texture handle label', get='label'),
        ),
        'MTLFence': (
            *NSOBJECT_SELECTORS,
            _sel('device', '@@:', 'handle', 'parent MTLDevice', get='device'),
            *_prop_handle('label', 'setLabel:', 'VkEvent debug name'),
        ),
        'MTLDrawable': (
            *NSOBJECT_SELECTORS,
            _sel('present', 'v@:', 'void', 'publish drawable texture to IOSurface / WindowServer'),
            _sel('presentAtTime:', 'v@:d', 'void', 'scheduled presentation timestamp'),
            _sel('presentAfterMinimumDuration:', 'v@:d', 'void', 'frame-paced presentation'),
            _sel('addPresentedHandler:', 'v@:@?', 'void', 'register post-present block'),
            _sel('presentedTime', 'd@:', 'f64', 'measured presentation timestamp'),
            _sel('drawableID', 'Q@:', 'u64', 'monotonic drawable sequence ID', get='drawableID'),
            _sel('texture', '@@:', 'handle', 'drawable color MTLTexture', get='texture'),
            _sel('layer', '@@:', 'handle', 'owning CAMetalLayer', get='layer'),
        ),
        'CAMetalLayer': (
            *NSOBJECT_SELECTORS,
            *_prop_handle('device', 'setDevice:', 'associated MTLDevice'),
            _sel('preferredDevice', '@@:', 'handle', 'system default MTLDevice', factory='MTLDevice'),
            *_prop_u64('pixelFormat', 'setPixelFormat:', 'drawable VkFormat (default BGRA8Unorm)'),
            *_prop_bool('framebufferOnly', 'setFramebufferOnly:', 'attachment-only VkImageUsageFlags'),
            _sel('drawableSize', '{CGSize=dd}@:', 'u64', 'swapchain/IOSurface pixel dimensions', get='drawableSize'),
            _sel('setDrawableSize:', 'v@:{CGSize=dd}', 'void', 'resize backing IOSurface pool', set_='drawableSize'),
            _sel('nextDrawable', '@@:', 'handle', 'acquire next IOSurface-backed CAMetalDrawable', factory='MTLDrawable'),
            *_prop_bool('presentsWithTransaction', 'setPresentsWithTransaction:', 'synchronize present with CATransaction'),
            *_prop_handle('colorspace', 'setColorspace:', 'CGColorSpace metadata'),
            *_prop_bool('wantsExtendedDynamicRangeContent', 'setWantsExtendedDynamicRangeContent:', 'EDR / RGBA16Float tone-map hint'),
            *_prop_bool('displaySyncEnabled', 'setDisplaySyncEnabled:', 'VSync / FIFO vs MAILBOX mode'),
            *_prop_u64('maximumDrawableCount', 'setMaximumDrawableCount:', 'ring buffer depth (2 or 3)'),
            *_prop_bool('allowsNextDrawableTimeout', 'setAllowsNextDrawableTimeout:', '1-second acquire timeout toggle'),
        ),
        # Descriptor classes (ObjC classes instantiated by guest code before calling factory methods)
        'MTLTextureDescriptor': (
            *NSOBJECT_SELECTORS,
            _sel('texture2DDescriptorWithPixelFormat:width:height:mipmapped:', '@@:QQQB', 'handle', 'construct 2D MTLTextureDescriptor', cls_method=True, factory='MTLTextureDescriptor'),
            _sel('textureCubeDescriptorWithPixelFormat:size:mipmapped:', '@@:QQB', 'handle', 'construct cube MTLTextureDescriptor', cls_method=True, factory='MTLTextureDescriptor'),
            _sel('textureBufferDescriptorWithPixelFormat:width:resourceOptions:usage:', '@@:QQQQ', 'handle', 'construct buffer texture descriptor', cls_method=True, factory='MTLTextureDescriptor'),
            *_prop_u64('textureType', 'setTextureType:', 'VkImageType'),
            *_prop_u64('pixelFormat', 'setPixelFormat:', 'VkFormat'),
            *_prop_u64('width', 'setWidth:', 'VkExtent3D.width'),
            *_prop_u64('height', 'setHeight:', 'VkExtent3D.height'),
            *_prop_u64('depth', 'setDepth:', 'VkExtent3D.depth'),
            *_prop_u64('mipmapLevelCount', 'setMipmapLevelCount:', 'VkImageCreateInfo.mipLevels'),
            *_prop_u64('sampleCount', 'setSampleCount:', 'VkSampleCountFlagBits'),
            *_prop_u64('arrayLength', 'setArrayLength:', 'VkImageCreateInfo.arrayLayers'),
            *_prop_u64('resourceOptions', 'setResourceOptions:', 'MTLResourceOptions'),
            *_prop_u64('cpuCacheMode', 'setCpuCacheMode:', 'MTLCPUCacheMode'),
            *_prop_u64('storageMode', 'setStorageMode:', 'MTLStorageMode'),
            *_prop_u64('hazardTrackingMode', 'setHazardTrackingMode:', 'MTLHazardTrackingMode'),
            *_prop_u64('usage', 'setUsage:', 'VkImageUsageFlags'),
            *_prop_bool('allowGPUOptimizedContents', 'setAllowGPUOptimizedContents:', 'VK_IMAGE_TILING_OPTIMAL'),
            *_prop_u64('swizzle', 'setSwizzle:', 'VkComponentMapping'),
        ),
        'MTLRenderPipelineDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_handle('label', 'setLabel:', 'graphics pipeline debug name'),
            *_prop_handle('vertexFunction', 'setVertexFunction:', 'vertex VkPipelineShaderStageCreateInfo'),
            *_prop_handle('fragmentFunction', 'setFragmentFunction:', 'fragment VkPipelineShaderStageCreateInfo'),
            *_prop_handle('vertexDescriptor', 'setVertexDescriptor:', 'VkPipelineVertexInputStateCreateInfo'),
            *_prop_u64('sampleCount', 'setSampleCount:', 'rasterizationSamples'),
            *_prop_u64('rasterSampleCount', 'setRasterSampleCount:', 'rasterizationSamples'),
            *_prop_bool('isAlphaToCoverageEnabled', 'setAlphaToCoverageEnabled:', 'alphaToCoverageEnable', prop_name='alphaToCoverageEnabled'),
            *_prop_bool('isAlphaToOneEnabled', 'setAlphaToOneEnabled:', 'alphaToOneEnable', prop_name='alphaToOneEnabled'),
            *_prop_bool('isRasterizationEnabled', 'setRasterizationEnabled:', ' !rasterizerDiscardEnable', prop_name='rasterizationEnabled'),
            _sel('colorAttachments', '@@:', 'handle', 'VkPipelineColorBlendAttachmentState[8]', get='colorAttachments'),
            *_prop_u64('depthAttachmentPixelFormat', 'setDepthAttachmentPixelFormat:', 'VkPipelineRenderingCreateInfo.depthAttachmentFormat'),
            *_prop_u64('stencilAttachmentPixelFormat', 'setStencilAttachmentPixelFormat:', 'VkPipelineRenderingCreateInfo.stencilAttachmentFormat'),
            *_prop_u64('inputPrimitiveTopology', 'setInputPrimitiveTopology:', 'VkPrimitiveTopology class'),
            _sel('reset', 'v@:', 'void', 'reset render pipeline descriptor defaults'),
        ),
        'MTLRenderPipelineColorAttachmentDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_u64('pixelFormat', 'setPixelFormat:', 'colorAttachmentFormats[i]'),
            *_prop_bool('isBlendingEnabled', 'setBlendingEnabled:', 'blendEnable', prop_name='blendingEnabled'),
            *_prop_u64('sourceRGBBlendFactor', 'setSourceRGBBlendFactor:', 'srcColorBlendFactor'),
            *_prop_u64('destinationRGBBlendFactor', 'setDestinationRGBBlendFactor:', 'dstColorBlendFactor'),
            *_prop_u64('rgbBlendOperation', 'setRgbBlendOperation:', 'colorBlendOp'),
            *_prop_u64('sourceAlphaBlendFactor', 'setSourceAlphaBlendFactor:', 'srcAlphaBlendFactor'),
            *_prop_u64('destinationAlphaBlendFactor', 'setDestinationAlphaBlendFactor:', 'dstAlphaBlendFactor'),
            *_prop_u64('alphaBlendOperation', 'setAlphaBlendOperation:', 'alphaBlendOp'),
            *_prop_u64('writeMask', 'setWriteMask:', 'colorWriteMask'),
        ),
        'MTLRenderPassDescriptor': (
            *NSOBJECT_SELECTORS,
            _sel('renderPassDescriptor', '@@:', 'handle', 'allocate default MTLRenderPassDescriptor', cls_method=True, factory='MTLRenderPassDescriptor'),
            _sel('colorAttachments', '@@:', 'handle', 'VkRenderingAttachmentInfo[8]', get='colorAttachments'),
            _sel('depthAttachment', '@@:', 'handle', 'depth VkRenderingAttachmentInfo', get='depthAttachment'),
            _sel('stencilAttachment', '@@:', 'handle', 'stencil VkRenderingAttachmentInfo', get='stencilAttachment'),
            *_prop_handle('visibilityResultBuffer', 'setVisibilityResultBuffer:', 'occlusion query destination buffer'),
            *_prop_u64('renderTargetWidth', 'setRenderTargetWidth:', 'VkRenderingInfo.renderArea.extent.width'),
            *_prop_u64('renderTargetHeight', 'setRenderTargetHeight:', 'VkRenderingInfo.renderArea.extent.height'),
            *_prop_u64('defaultRasterSampleCount', 'setDefaultRasterSampleCount:', 'default MSAA sample count'),
        ),
        'MTLRenderPassAttachmentDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_handle('texture', 'setTexture:', 'VkRenderingAttachmentInfo.imageView'),
            *_prop_handle('resolveTexture', 'setResolveTexture:', 'VkRenderingAttachmentInfo.resolveImageView'),
            *_prop_u64('level', 'setLevel:', 'attachment mip level'),
            *_prop_u64('slice', 'setSlice:', 'attachment array layer'),
            *_prop_u64('depthPlane', 'setDepthPlane:', '3D texture Z slice'),
            *_prop_u64('loadAction', 'setLoadAction:', 'VkAttachmentLoadOp'),
            *_prop_u64('storeAction', 'setStoreAction:', 'VkAttachmentStoreOp'),
            _sel('clearColor', '{MTLClearColor=dddd}@:', 'u64', 'VkClearColorValue', get='clearColor'),
            _sel('setClearColor:', 'v@:{MTLClearColor=dddd}', 'void', 'set VkClearColorValue', set_='clearColor'),
            _sel('clearDepth', 'd@:', 'f64', 'VkClearDepthStencilValue.depth'),
            _sel('setClearDepth:', 'v@:d', 'void', 'set VkClearDepthStencilValue.depth'),
            *_prop_u64('clearStencil', 'setClearStencil:', 'VkClearDepthStencilValue.stencil'),
        ),
        'MTLAttachmentDescriptorArray': (
            *NSOBJECT_SELECTORS,
            _sel('objectAtIndexedSubscript:', '@@:Q', 'handle', 'fetch attachment descriptor slot'),
            _sel('setObject:atIndexedSubscript:', 'v@:@Q', 'void', 'assign attachment descriptor slot'),
        ),
        'MTLVertexDescriptor': (
            *NSOBJECT_SELECTORS,
            _sel('vertexDescriptor', '@@:', 'handle', 'construct default MTLVertexDescriptor', cls_method=True, factory='MTLVertexDescriptor'),
            _sel('attributes', '@@:', 'handle', 'VkVertexInputAttributeDescription array', get='attributes'),
            _sel('layouts', '@@:', 'handle', 'VkVertexInputBindingDescription array', get='layouts'),
            _sel('reset', 'v@:', 'void', 'reset vertex descriptor state'),
        ),
        'MTLSamplerDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_handle('label', 'setLabel:', 'VkSampler debug name'),
            *_prop_u64('minFilter', 'setMinFilter:', 'VkFilter minFilter'),
            *_prop_u64('magFilter', 'setMagFilter:', 'VkFilter magFilter'),
            *_prop_u64('mipFilter', 'setMipFilter:', 'VkSamplerMipmapMode'),
            *_prop_u64('maxAnisotropy', 'setMaxAnisotropy:', 'maxAnisotropy'),
            *_prop_u64('sAddressMode', 'setSAddressMode:', 'addressModeU'),
            *_prop_u64('tAddressMode', 'setTAddressMode:', 'addressModeV'),
            *_prop_u64('rAddressMode', 'setRAddressMode:', 'addressModeW'),
            *_prop_bool('normalizedCoordinates', 'setNormalizedCoordinates:', '!unnormalizedCoordinates'),
            _sel('lodMinClamp', 'f@:', 'f64', 'minLod'),
            _sel('setLodMinClamp:', 'v@:f', 'void', 'set minLod'),
            _sel('lodMaxClamp', 'f@:', 'f64', 'maxLod'),
            _sel('setLodMaxClamp:', 'v@:f', 'void', 'set maxLod'),
            *_prop_u64('compareFunction', 'setCompareFunction:', 'VkCompareOp'),
            *_prop_bool('supportArgumentBuffers', 'setSupportArgumentBuffers:', 'bindless sampler pool eligibility'),
        ),
        'MTLDepthStencilDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_handle('label', 'setLabel:', 'depth-stencil descriptor label'),
            *_prop_u64('depthCompareFunction', 'setDepthCompareFunction:', 'depthCompareOp'),
            *_prop_bool('isDepthWriteEnabled', 'setDepthWriteEnabled:', 'depthWriteEnable', prop_name='depthWriteEnabled'),
            *_prop_handle('frontFaceStencil', 'setFrontFaceStencil:', 'VkStencilOpState front'),
            *_prop_handle('backFaceStencil', 'setBackFaceStencil:', 'VkStencilOpState back'),
        ),
        'MTLStencilDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_u64('stencilCompareFunction', 'setStencilCompareFunction:', 'VkStencilOpState.compareOp'),
            *_prop_u64('stencilFailureOperation', 'setStencilFailureOperation:', 'VkStencilOpState.failOp'),
            *_prop_u64('depthFailureOperation', 'setDepthFailureOperation:', 'VkStencilOpState.depthFailOp'),
            *_prop_u64('depthStencilPassOperation', 'setDepthStencilPassOperation:', 'VkStencilOpState.passOp'),
            *_prop_u64('readMask', 'setReadMask:', 'VkStencilOpState.compareMask'),
            *_prop_u64('writeMask', 'setWriteMask:', 'VkStencilOpState.writeMask'),
        ),
        'MTLHeapDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_u64('size', 'setSize:', 'VkMemoryAllocateInfo.allocationSize'),
            *_prop_u64('storageMode', 'setStorageMode:', 'heap storage mode'),
            *_prop_u64('cpuCacheMode', 'setCpuCacheMode:', 'heap cache mode'),
            *_prop_u64('hazardTrackingMode', 'setHazardTrackingMode:', 'heap hazard mode'),
            *_prop_u64('resourceOptions', 'setResourceOptions:', 'packed resource options'),
            *_prop_u64('type', 'setType:', 'MTLHeapType'),
        ),
        'MTLCompileOptions': (
            *NSOBJECT_SELECTORS,
            *_prop_handle('preprocessorMacros', 'setPreprocessorMacros:', 'MSL preprocessor defines'),
            *_prop_bool('fastMathEnabled', 'setFastMathEnabled:', 'SPIR-V Contraction / FastMath flags'),
            *_prop_u64('languageVersion', 'setLanguageVersion:', 'MTLLanguageVersion'),
        ),
        'MTLCommandBufferDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_bool('retainedReferences', 'setRetainedReferences:', 'command buffer resource retention'),
            *_prop_u64('errorOptions', 'setErrorOptions:', 'MTLCommandBufferErrorOption'),
        ),
        'MTLCommandQueueDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_u64('maxCommandBufferCount', 'setMaxCommandBufferCount:', 'command pool capacity'),
        ),
        'MTLComputePipelineDescriptor': (
            *NSOBJECT_SELECTORS,
            *_prop_handle('label', 'setLabel:', 'compute pipeline debug name'),
            *_prop_handle('computeFunction', 'setComputeFunction:', 'compute entry point'),
            *_prop_bool('threadGroupSizeIsMultipleOfThreadExecutionWidth', 'setThreadGroupSizeIsMultipleOfThreadExecutionWidth:', 'VK_EXT_subgroup_size_control hint'),
            *_prop_u64('maxTotalThreadsPerThreadgroup', 'setMaxTotalThreadsPerThreadgroup:', 'required workgroup size upper bound'),
            _sel('reset', 'v@:', 'void', 'reset compute pipeline descriptor'),
        ),
        'MTLFunctionConstantValues': (
            *NSOBJECT_SELECTORS,
            _sel('setConstantValue:type:atIndex:', 'v@:r^vQQ', 'void', 'populate VkSpecializationMapEntry by index'),
            _sel('setConstantValue:type:withName:', 'v@:r^vQ@', 'void', 'populate VkSpecializationMapEntry by name'),
            _sel('reset', 'v@:', 'void', 'clear specialization constants'),
        ),
        'NSArray': (
            *NSOBJECT_SELECTORS,
            _sel('count', 'Q@:', 'u64', 'array length'),
            _sel('objectAtIndex:', '@@:Q', 'handle', 'element at index'),
            _sel('objectAtIndexedSubscript:', '@@:Q', 'handle', 'element at subscript'),
            _sel('firstObject', '@@:', 'handle', 'first array element'),
            _sel('lastObject', '@@:', 'handle', 'last array element'),
        ),
        'NSString': (
            *NSOBJECT_SELECTORS,
            _sel('UTF8String', 'r*@:', 'ptr', 'null-terminated UTF-8 bytes'),
            _sel('length', 'Q@:', 'u64', 'UTF-16 code unit length'),
        ),
    }
    return {
        proto: {spec.selector: spec for spec in specs}
        for proto, specs in raw.items()
    }


METAL_DISPATCH_TABLE: dict[str, dict[str, SelectorSpec]] = _build_protocol_table()

REQUIRED_CORE_PROTOCOLS: tuple[str, ...] = (
    'MTLDevice',
    'MTLCommandQueue',
    'MTLCommandBuffer',
    'MTLBuffer',
    'MTLTexture',
    'MTLRenderPipelineState',
    'MTLRenderCommandEncoder',
)

EXPORTED_OBJC_CLASSES: tuple[str, ...] = (
    'MTLTextureDescriptor',
    'MTLRenderPipelineDescriptor',
    'MTLRenderPipelineColorAttachmentDescriptor',
    'MTLRenderPassDescriptor',
    'MTLRenderPassAttachmentDescriptor',
    'MTLVertexDescriptor',
    'MTLSamplerDescriptor',
    'MTLDepthStencilDescriptor',
    'MTLStencilDescriptor',
    'MTLHeapDescriptor',
    'MTLCompileOptions',
    'MTLCommandBufferDescriptor',
    'MTLCommandQueueDescriptor',
    'MTLComputePipelineDescriptor',
    'MTLFunctionConstantValues',
    'CAMetalLayer',
)


# ---------------------------------------------------------------------------
# Call log & Null-driver Object Representations
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MetalCallLogEntry:
    seq: int
    timestamp_ns: int
    category: str          # 'c_entry' | 'objc_class_method' | 'objc_instance_method'
    target_type: str       # 'MetalFramework' or protocol/class name
    selector: str          # C symbol or Objective-C selector
    receiver: int          # 0 for C entry points; class/instance handle for ObjC
    args: tuple[Any, ...]
    result: Any
    vulkan_target: str


@dataclass
class MetalObject:
    handle: int
    kind: str
    isa: int
    is_class: bool = False
    retain_count: int = 1
    device: int = 0
    state: dict[str, Any] = field(default_factory=dict)
    backing_buffer: ctypes.Array[ctypes.c_char] | None = field(default=None, repr=False)
    vk_impl: Any = field(default=None, repr=False)


# ---------------------------------------------------------------------------
# MetalShim Null Driver
# ---------------------------------------------------------------------------

class MetalShim:
    """Stateful logging null driver for Apple's Metal API surface."""

    CLASS_ARENA_BASE = 0x6100000000
    OBJECT_ARENA_BASE = 0x6100100000
    BUFFER_ARENA_BASE = 0x6180000000
    HANDLE_STRIDE = 0x40
    MAX_BACKING_BYTES = 16 * 1024 * 1024  # Cap null-driver host RAM allocation per buffer

    def __init__(
        self,
        *,
        vulkan_bridge: VulkanBridge | None = None,
        auto_probe_vulkan: bool = False,
        enable_vulkan_driver: bool = True,
        logger: logging.Logger | None = None,
        log_sink: Callable[[MetalCallLogEntry], None] | None = None,
        guest_allocator: Callable[[bytes], int] | None = None,
        guest_writer: Callable[[int, bytes], None] | None = None,
    ):
        self.logger = logger or LOGGER
        self.log_sink = log_sink
        self._guest_allocator = guest_allocator
        self._guest_writer = guest_writer

        self._next_class_addr = self.CLASS_ARENA_BASE
        self._next_obj_addr = self.OBJECT_ARENA_BASE
        self._next_gpu_addr = self.BUFFER_ARENA_BASE
        self._next_resource_id = 1
        self._seq = 0

        self.call_log: list[MetalCallLogEntry] = []
        self.handles: dict[int, MetalObject] = {}
        self.class_handles: dict[str, int] = {}
        self.default_device_handle: int = 0
        self.observers: dict[int, Any] = {}

        self.vulkan_bridge: VulkanBridge | None = None
        self._owns_vulkan_bridge = False
        self.vulkan_device: VulkanPhysicalDevice | None = None
        self._enable_vulkan_driver = bool(enable_vulkan_driver)
        self.vk_ctx: Any = None

        # Pre-register all protocol/descriptor class tokens so +alloc / +new /
        # class factory selectors work immediately.
        for kind in METAL_DISPATCH_TABLE:
            self._register_class_token(kind)

        if vulkan_bridge is not None:
            self.attach_vulkan(vulkan_bridge, take_ownership=False)
        elif auto_probe_vulkan:
            self.try_probe_vulkan()

    # -- Vulkan attachment --------------------------------------------------

    def _init_vk_device_context(self) -> None:
        if not self._enable_vulkan_driver or self.vulkan_bridge is None or self.vk_ctx is not None:
            return
        try:
            try:
                from metal_heap_impl import VulkanDeviceContext
            except ImportError:
                from wsl.metal_heap_impl import VulkanDeviceContext
            self.vk_ctx = VulkanDeviceContext(self.vulkan_bridge)
        except Exception as exc:
            self.logger.debug('Logical VkDevice init unavailable, falling back to null driver: %s', exc)
            self.vk_ctx = None

    def attach_vulkan(self, bridge: VulkanBridge, *, take_ownership: bool = False) -> VulkanPhysicalDevice | None:
        self.vulkan_bridge = bridge
        self._owns_vulkan_bridge = take_ownership
        if bridge.selected_device is not None:
            self.vulkan_device = bridge.selected_device
        else:
            self.vulkan_device = bridge.initialize()
        self._init_vk_device_context()
        return self.vulkan_device

    def try_probe_vulkan(self) -> VulkanPhysicalDevice | None:
        try:
            bridge = VulkanBridge()
            dev = bridge.initialize()
        except (VulkanUnavailableError, RuntimeError, OSError) as exc:
            self.logger.debug('Vulkan probe unavailable, staying on pure null backend: %s', exc)
            return None
        self.vulkan_bridge = bridge
        self._owns_vulkan_bridge = True
        self.vulkan_device = dev
        self._init_vk_device_context()
        return dev

    def close(self) -> None:
        if self.vk_ctx is not None:
            for h_obj in list(self.handles.values()):
                if h_obj.vk_impl is not None and hasattr(h_obj.vk_impl, 'destroy'):
                    try:
                        h_obj.vk_impl.destroy()
                    except Exception:
                        pass
                    h_obj.vk_impl = None
            try:
                self.vk_ctx.close()
            except Exception:
                pass
            self.vk_ctx = None
        if self._owns_vulkan_bridge and self.vulkan_bridge is not None:
            self.vulkan_bridge.close()
            self.vulkan_bridge = None
            self._owns_vulkan_bridge = False

    def _resolve_string_arg(self, raw_arg: Any) -> str:
        if isinstance(raw_arg, str):
            return raw_arg
        if isinstance(raw_arg, int) and raw_arg in self.handles:
            obj = self.handles[raw_arg]
            if 'text' in obj.state:
                return str(obj.state['text'])
        return str(raw_arg)

    # -- Handle & String Allocation -----------------------------------------

    def _register_class_token(self, kind: str, explicit_address: int | None = None) -> int:
        existing = self.class_handles.get(kind)
        if existing and explicit_address is None:
            return existing
        if explicit_address is not None:
            addr = explicit_address
            if existing and existing != addr:
                self.handles.pop(existing, None)
        else:
            addr = self._next_class_addr
            self._next_class_addr += self.HANDLE_STRIDE
        obj = MetalObject(handle=addr, kind=kind, isa=addr, is_class=True, retain_count=1)
        self.handles[addr] = obj
        self.class_handles[kind] = addr
        return addr

    def _alloc_handle(
        self,
        kind: str,
        *,
        device: int = 0,
        state: dict[str, Any] | None = None,
        backing_size: int = 0,
        initial_bytes: bytes | None = None,
    ) -> MetalObject:
        isa = self.class_handles.get(kind) or self._register_class_token(kind)
        if self._guest_allocator is not None:
            addr = self._guest_allocator(struct.pack('<QQ', isa, 0) + bytes(16))
        else:
            addr = self._next_obj_addr
            self._next_obj_addr += self.HANDLE_STRIDE

        backing: ctypes.Array[ctypes.c_char] | None = None
        contents_ptr = 0
        if backing_size > 0:
            capped = min(int(backing_size), self.MAX_BACKING_BYTES)
            if self._guest_allocator is not None:
                payload = bytearray(capped)
                if initial_bytes:
                    n = min(len(initial_bytes), capped)
                    payload[:n] = initial_bytes[:n]
                contents_ptr = self._guest_allocator(bytes(payload))
            else:
                backing = ctypes.create_string_buffer(capped)
                if initial_bytes:
                    n = min(len(initial_bytes), capped)
                    ctypes.memmove(backing, initial_bytes, n)
                contents_ptr = ctypes.addressof(backing)

        merged_state = self._default_state_for(kind, device=device)
        if state:
            merged_state.update(state)
        if contents_ptr:
            merged_state['contents'] = contents_ptr

        obj = MetalObject(
            handle=addr,
            kind=kind,
            isa=isa,
            is_class=False,
            retain_count=1,
            device=device,
            state=merged_state,
            backing_buffer=backing,
        )
        self.handles[addr] = obj
        return obj

    def _alloc_nsstring(self, text: str) -> int:
        encoded = text.encode('utf-8') + b'\0'
        obj = self._alloc_handle(
            'NSString',
            state={'text': text, 'length': len(text)},
            backing_size=len(encoded),
            initial_bytes=encoded,
        )
        return obj.handle

    def _alloc_nsarray(self, items: Sequence[int]) -> int:
        obj = self._alloc_handle('NSArray', state={'items': list(items)})
        return obj.handle

    def _next_gpu_resource_id(self) -> int:
        rid = self._next_resource_id
        self._next_resource_id += 1
        return rid

    def _default_state_for(self, kind: str, *, device: int = 0) -> dict[str, Any]:
        vk = self.vulkan_device
        if kind == 'MTLDevice':
            dev_name = f'macrun Metal Null Driver ({vk.name})' if vk else 'macrun Metal Null Driver'
            return {
                'name_str': dev_name,
                'name': 0,  # lazily materialized NSString handle
                'registryID': vk.registry_id if vk else 0x100000001,
                'isLowPower': vk.is_low_power if vk else False,
                'isHeadless': False,
                'isRemovable': False,
                'hasUnifiedMemory': vk.has_unified_memory if vk else True,
                'recommendedMaxWorkingSetSize': (vk.device_local_bytes or (4 << 30)) if vk else (4 << 30),
                'location': 0,
                'locationNumber': 0,
                'maxTransferRate': 0,
                'isDepth24Stencil8PixelFormatSupported': False,
                'readWriteTextureSupport': 2,
                'argumentBuffersSupport': 2,
                'areRasterOrderGroupsSupported': False,
                'supports32BitFloatFiltering': True,
                'supports32BitMSAA': True,
                'supportsQueryTextureLOD': True,
                'supportsBCTextureCompression': True,
                'supportsPullModelInterpolation': True,
                'areBarycentricCoordsSupported': True,
                'supportsShaderBarycentricCoordinates': True,
                'maxBufferLength': 1 << 30,
                'maxThreadgroupMemoryLength': vk.max_compute_shared_memory_size if vk else 32768,
                'maxArgumentBufferSamplerCount': 1024,
                'areProgrammableSamplePositionsSupported': False,
                'supportsDynamicLibraries': False,
                'supportsRaytracing': False,
                'supportsFunctionPointers': False,
                'maxThreadsPerThreadgroup': vk.max_compute_work_group_size if vk else (1024, 1024, 64),
            }
        if kind == 'MTLCommandBuffer':
            return {
                'device': device,
                'commandQueue': 0,
                'retainedReferences': True,
                'errorOptions': 0,
                'label': 0,
                'status': MTLCommandBufferStatus.NotEnqueued,
                'scheduledHandlers': [],
                'completedHandlers': [],
                'encoders': [],
                'presentedDrawables': [],
            }
        if kind == 'MTLBuffer':
            gpu_va = self._next_gpu_addr
            self._next_gpu_addr += 0x10000
            return {
                'device': device,
                'label': 0,
                'length': 0,
                'allocatedSize': 0,
                'contents': 0,
                'cpuCacheMode': MTLCPUCacheMode.DefaultCache,
                'storageMode': MTLStorageMode.Shared,
                'hazardTrackingMode': MTLHazardTrackingMode.Default,
                'resourceOptions': MTLResourceOptions.StorageModeShared,
                'purgeableState': MTLPurgeableState.NonVolatile,
                'heap': 0,
                'heapOffset': 0,
                'isAliasable': False,
                'gpuAddress': gpu_va,
            }
        if kind in ('MTLTexture', 'MTLTextureDescriptor'):
            base: dict[str, Any] = {
                'device': device,
                'label': 0,
                'textureType': MTLTextureType.Type2D,
                'pixelFormat': MTLPixelFormat.BGRA8Unorm,
                'width': 1,
                'height': 1,
                'depth': 1,
                'mipmapLevelCount': 1,
                'sampleCount': 1,
                'arrayLength': 1,
                'usage': MTLTextureUsage.ShaderRead | MTLTextureUsage.RenderTarget,
                'cpuCacheMode': MTLCPUCacheMode.DefaultCache,
                'storageMode': MTLStorageMode.Shared,
                'hazardTrackingMode': MTLHazardTrackingMode.Default,
                'resourceOptions': MTLResourceOptions.StorageModeShared,
                'purgeableState': MTLPurgeableState.NonVolatile,
                'allowGPUOptimizedContents': True,
                'isShareable': False,
                'isFramebufferOnly': False,
                'compressionType': 0,
                'swizzle': 0x03020100,
                'heap': 0,
                'heapOffset': 0,
                'allocatedSize': 4,
                'isAliasable': False,
                'rootResource': 0,
                'parentTexture': 0,
                'parentRelativeLevel': 0,
                'parentRelativeSlice': 0,
                'buffer': 0,
                'bufferOffset': 0,
                'bufferBytesPerRow': 0,
                'iosurface': 0,
                'iosurfacePlane': 0,
                'gpuResourceID': self._next_gpu_resource_id(),
            }
            return base
        if kind == 'MTLRenderPipelineState':
            return {
                'device': device,
                'label': 0,
                'maxTotalThreadsPerThreadgroup': 1024,
                'threadgroupSizeMatchesTileSize': False,
                'imageblockSampleLength': 0,
                'supportIndirectCommandBuffers': False,
                'gpuResourceID': self._next_gpu_resource_id(),
                'shaderValidation': 0,
            }
        if kind in ('MTLRenderCommandEncoder', 'MTLComputeCommandEncoder', 'MTLBlitCommandEncoder'):
            return {
                'device': device,
                'label': 0,
                'encodingState': 'encoding',
                'drawCalls': 0,
                'dispatchCalls': 0,
                'blitCalls': 0,
                'dispatchType': 0,
            }
        if kind == 'MTLComputePipelineState':
            return {
                'device': device,
                'label': 0,
                'maxTotalThreadsPerThreadgroup': vk.max_compute_work_group_invocations if vk else 1024,
                'threadExecutionWidth': 32,
                'staticThreadgroupMemoryLength': 0,
                'supportIndirectCommandBuffers': False,
                'gpuResourceID': self._next_gpu_resource_id(),
            }
        if kind == 'MTLHeap':
            return {
                'device': device,
                'label': 0,
                'size': 1 << 20,
                'usedSize': 0,
                'storageMode': MTLStorageMode.Private,
                'cpuCacheMode': MTLCPUCacheMode.DefaultCache,
                'hazardTrackingMode': MTLHazardTrackingMode.Default,
                'resourceOptions': MTLResourceOptions.StorageModePrivate,
                'purgeableState': MTLPurgeableState.NonVolatile,
                'type': 0,
            }
        if kind == 'MTLSharedEvent':
            return {'device': device, 'label': 0, 'signaledValue': 0}
        if kind == 'CAMetalLayer':
            return {
                'device': device,
                'pixelFormat': MTLPixelFormat.BGRA8Unorm,
                'framebufferOnly': True,
                'drawableSize': 0,
                'presentsWithTransaction': False,
                'colorspace': 0,
                'wantsExtendedDynamicRangeContent': False,
                'displaySyncEnabled': True,
                'maximumDrawableCount': 3,
                'allowsNextDrawableTimeout': True,
                'nextDrawableID': 1,
            }
        if kind == 'MTLDrawable':
            return {'device': device, 'drawableID': 1, 'texture': 0, 'layer': 0}
        if kind == 'MTLRenderPipelineDescriptor':
            return {
                'label': 0,
                'vertexFunction': 0,
                'fragmentFunction': 0,
                'vertexDescriptor': 0,
                'sampleCount': 1,
                'rasterSampleCount': 1,
                'alphaToCoverageEnabled': False,
                'alphaToOneEnabled': False,
                'rasterizationEnabled': True,
                'depthAttachmentPixelFormat': MTLPixelFormat.Invalid,
                'stencilAttachmentPixelFormat': MTLPixelFormat.Invalid,
                'inputPrimitiveTopology': 0,
            }
        if kind == 'MTLRenderPipelineColorAttachmentDescriptor':
            return {
                'pixelFormat': MTLPixelFormat.BGRA8Unorm,
                'blendingEnabled': False,
                'sourceRGBBlendFactor': 1,
                'destinationRGBBlendFactor': 0,
                'rgbBlendOperation': 0,
                'sourceAlphaBlendFactor': 1,
                'destinationAlphaBlendFactor': 0,
                'alphaBlendOperation': 0,
                'writeMask': 0xF,
            }
        if kind == 'MTLRenderPassAttachmentDescriptor':
            return {
                'texture': 0,
                'resolveTexture': 0,
                'level': 0,
                'slice': 0,
                'depthPlane': 0,
                'loadAction': MTLLoadAction.DontCare,
                'storeAction': MTLStoreAction.Store,
                'clearStencil': 0,
            }
        return {'device': device, 'label': 0, 'gpuResourceID': self._next_gpu_resource_id()}

    # -- Logging ------------------------------------------------------------

    def _record_call(
        self,
        *,
        category: str,
        target_type: str,
        selector: str,
        receiver: int,
        args: Sequence[Any],
        result: Any,
        vulkan_target: str,
    ) -> MetalCallLogEntry:
        self._seq += 1
        entry = MetalCallLogEntry(
            seq=self._seq,
            timestamp_ns=time.time_ns(),
            category=category,
            target_type=target_type,
            selector=selector,
            receiver=receiver,
            args=tuple(args),
            result=result,
            vulkan_target=vulkan_target,
        )
        self.call_log.append(entry)
        self.logger.debug(
            '[metal #%d] %s %s.%s(recv=%#x, args=%r) -> %r [%s]',
            entry.seq,
            entry.category,
            entry.target_type,
            entry.selector,
            entry.receiver,
            entry.args,
            entry.result,
            entry.vulkan_target,
        )
        if self.log_sink is not None:
            self.log_sink(entry)
        return entry

    def is_metal_handle(self, handle: int) -> bool:
        return handle in self.handles

    def get_object(self, handle: int) -> MetalObject | None:
        return self.handles.get(handle)

    # -- C Framework Entry Points -------------------------------------------

    def _ensure_default_device(self) -> MetalObject:
        if self.default_device_handle and self.default_device_handle in self.handles:
            dev = self.handles[self.default_device_handle]
            dev.retain_count += 1
            return dev
        dev = self._alloc_handle('MTLDevice')
        dev.state['name'] = self._alloc_nsstring(dev.state['name_str'])
        self.default_device_handle = dev.handle
        return dev

    def _clear_guest_error_out(self, error_ptr: int) -> None:
        if error_ptr and self._guest_writer is not None:
            try:
                self._guest_writer(error_ptr, struct.pack('<Q', 0))
            except Exception:
                pass

    def call_c_function(self, name: str, *args: Any) -> Any:
        canonical = name.lstrip('_')
        spec = METAL_C_ENTRYPOINTS.get(canonical)
        if spec is None:
            raise KeyError(f'Unknown Metal C entry point: {name!r}')
        if len(args) < spec.arity:
            args = (*args, *(0 for _ in range(spec.arity - len(args))))
        call_args = args[:spec.arity]

        if canonical == 'MTLCreateSystemDefaultDevice':
            result: Any = self._ensure_default_device().handle
        elif canonical == 'MTLCopyAllDevices':
            dev = self._ensure_default_device()
            result = self._alloc_nsarray([dev.handle])
        elif canonical == 'MTLCopyAllDevicesWithObserver':
            observer_out_ptr, handler = call_args
            dev = self._ensure_default_device()
            obs = self._alloc_handle('NSObject', state={'observerHandler': handler})
            self.observers[obs.handle] = handler
            if isinstance(observer_out_ptr, int) and observer_out_ptr and self._guest_writer is not None:
                try:
                    self._guest_writer(observer_out_ptr, struct.pack('<Q', obs.handle))
                except Exception:
                    pass
            result = self._alloc_nsarray([dev.handle])
        elif canonical == 'MTLRemoveDeviceObserver':
            (observer_handle,) = call_args
            self.observers.pop(int(observer_handle or 0), None)
            result = 0
        elif canonical == 'CGDirectDisplayCopyCurrentMetalDevice':
            result = self._ensure_default_device().handle
        else:  # pragma: no cover
            result = 0

        self._record_call(
            category='c_entry',
            target_type=spec.framework,
            selector=spec.name,
            receiver=0,
            args=call_args,
            result=result,
            vulkan_target=spec.vulkan_target,
        )
        return result

    # -- Objective-C Dispatch -----------------------------------------------

    def resolve_selector_spec(self, kind: str, selector: str, *, is_class: bool) -> SelectorSpec | None:
        table = METAL_DISPATCH_TABLE.get(kind)
        if table is None:
            return None
        spec = table.get(selector)
        if spec is not None and spec.is_class_method == is_class:
            return spec
        # NSObject instance methods (e.g. respondsToSelector:, description, self, class)
        # are also callable on Objective-C class objects via metaclass inheritance.
        if is_class:
            nsobj = METAL_DISPATCH_TABLE['NSObject'].get(selector)
            if nsobj is not None:
                return nsobj
        return None

    def objc_msg_send(self, receiver: int, selector: str, *args: Any) -> Any:
        if receiver == 0:
            self._record_call(
                category='objc_nil_receiver',
                target_type='nil',
                selector=selector,
                receiver=0,
                args=args,
                result=0,
                vulkan_target='Objective-C nil receiver no-op',
            )
            return 0

        obj = self.handles.get(receiver)
        if obj is None:
            raise KeyError(f'Unknown Metal receiver handle {receiver:#x} for selector {selector!r}')

        spec = self.resolve_selector_spec(obj.kind, selector, is_class=obj.is_class)
        if spec is None:
            raise ValueError(
                f'Unimplemented Metal Objective-C selector: '
                f'{"+" if obj.is_class else "-"}[{obj.kind} {selector}]'
            )

        if len(args) < spec.arity:
            args = (*args, *(0 for _ in range(spec.arity - len(args))))
        call_args = args[:spec.arity]

        result = self._execute_selector(obj, spec, call_args)
        self._record_call(
            category='objc_class_method' if obj.is_class else 'objc_instance_method',
            target_type=obj.kind,
            selector=selector,
            receiver=receiver,
            args=call_args,
            result=result,
            vulkan_target=spec.vulkan_target,
        )
        return result

    def _execute_selector(self, obj: MetalObject, spec: SelectorSpec, args: Sequence[Any]) -> Any:
        sel = spec.selector

        # 1. Class methods (+alloc, +new, class factories)
        if obj.is_class:
            if sel in ('alloc', 'new'):
                inst = self._alloc_handle(obj.kind)
                self._populate_nested_descriptors(inst)
                return inst.handle
            if sel == 'texture2DDescriptorWithPixelFormat:width:height:mipmapped:':
                pf, w, h, mipmapped = int(args[0]), max(1, int(args[1])), max(1, int(args[2])), bool(args[3])
                mips = max(1, max(w, h).bit_length()) if mipmapped else 1
                inst = self._alloc_handle(
                    'MTLTextureDescriptor',
                    state={
                        'textureType': MTLTextureType.Type2D,
                        'pixelFormat': pf or MTLPixelFormat.BGRA8Unorm,
                        'width': w,
                        'height': h,
                        'mipmapLevelCount': mips,
                    },
                )
                return inst.handle
            if sel == 'textureCubeDescriptorWithPixelFormat:size:mipmapped:':
                pf, sz, mipmapped = int(args[0]), max(1, int(args[1])), bool(args[2])
                mips = max(1, sz.bit_length()) if mipmapped else 1
                inst = self._alloc_handle(
                    'MTLTextureDescriptor',
                    state={
                        'textureType': MTLTextureType.TypeCube,
                        'pixelFormat': pf or MTLPixelFormat.BGRA8Unorm,
                        'width': sz,
                        'height': sz,
                        'mipmapLevelCount': mips,
                    },
                )
                return inst.handle
            if sel == 'textureBufferDescriptorWithPixelFormat:width:resourceOptions:usage:':
                pf, w, opts, usage = int(args[0]), max(1, int(args[1])), int(args[2]), int(args[3])
                inst = self._alloc_handle(
                    'MTLTextureDescriptor',
                    state={
                        'textureType': MTLTextureType.TypeTextureBuffer,
                        'pixelFormat': pf or MTLPixelFormat.RGBA8Unorm,
                        'width': w,
                        'resourceOptions': opts,
                        'usage': usage,
                    },
                )
                return inst.handle
            if spec.factory_kind is not None:
                inst = self._alloc_handle(spec.factory_kind)
                self._populate_nested_descriptors(inst)
                return inst.handle

        # 2. NSObject lifecycle & introspection
        if sel == 'init':
            self._populate_nested_descriptors(obj)
            return obj.handle
        if sel in ('copy', 'mutableCopy'):
            cloned = self._alloc_handle(obj.kind, device=obj.device, state=dict(obj.state))
            return cloned.handle
        if sel == 'retain':
            obj.retain_count += 1
            return obj.handle
        if sel == 'release':
            obj.retain_count = max(0, obj.retain_count - 1)
            if obj.retain_count == 0 and obj.vk_impl is not None and hasattr(obj.vk_impl, 'destroy'):
                obj.vk_impl.destroy()
                obj.vk_impl = None
            return 0
        if sel == 'autorelease':
            return obj.handle
        if sel == 'retainCount':
            return max(1, obj.retain_count)
        if sel == 'class':
            return obj.isa
        if sel == 'superclass':
            return 0 if obj.kind == 'NSObject' else self.class_handles['NSObject']
        if sel == 'self':
            return obj.handle
        if sel == 'respondsToSelector:':
            queried = args[0]
            if isinstance(queried, str):
                sel_name = queried
            else:
                sel_name = str(queried)
            return int(self.resolve_selector_spec(obj.kind, sel_name, is_class=obj.is_class) is not None)
        if sel == 'conformsToProtocol:':
            return 1
        if sel in ('isKindOfClass:', 'isMemberOfClass:'):
            cls_arg = int(args[0] or 0)
            if sel == 'isKindOfClass:' and cls_arg == self.class_handles['NSObject']:
                return 1
            return int(cls_arg == obj.isa)
        if sel in ('description', 'debugDescription'):
            return self._alloc_nsstring(f'<{obj.kind}: {obj.handle:#x}>')
        if sel == 'hash':
            return obj.handle
        if sel == 'isEqual:':
            return int(int(args[0] or 0) == obj.handle)

        # 3. Collection & string helpers
        if obj.kind == 'NSString':
            if sel == 'UTF8String':
                return int(obj.state.get('contents', 0))
            if sel == 'length':
                return int(obj.state.get('length', 0))
        if obj.kind == 'NSArray':
            items: list[int] = obj.state.get('items', [])
            if sel == 'count':
                return len(items)
            if sel in ('objectAtIndex:', 'objectAtIndexedSubscript:'):
                idx = int(args[0] or 0)
                return items[idx] if 0 <= idx < len(items) else 0
            if sel == 'firstObject':
                return items[0] if items else 0
            if sel == 'lastObject':
                return items[-1] if items else 0
        if obj.kind == 'MTLAttachmentDescriptorArray':
            slots: dict[int, int] = obj.state.setdefault('slots', {})
            elem_kind = obj.state.get('elementKind', 'MTLRenderPassAttachmentDescriptor')
            if sel == 'objectAtIndexedSubscript:':
                idx = int(args[0] or 0)
                if idx not in slots:
                    slots[idx] = self._alloc_handle(elem_kind, device=obj.device).handle
                return slots[idx]
            if sel == 'setObject:atIndexedSubscript:':
                val, idx = int(args[0] or 0), int(args[1] or 0)
                slots[idx] = val
                return 0

        # 4. Stateful MTLDevice methods
        if obj.kind == 'MTLDevice':
            if sel == 'name':
                if not obj.state.get('name'):
                    obj.state['name'] = self._alloc_nsstring(obj.state.get('name_str', 'macrun Metal Null Driver'))
                return obj.state['name']
            if sel == 'maxThreadsPerThreadgroup':
                return obj.state.get('maxThreadsPerThreadgroup', (1024, 1024, 64))
            if sel == 'currentAllocatedSize':
                return sum(
                    int(h.state.get('allocatedSize', 0))
                    for h in self.handles.values()
                    if not h.is_class and h.device == obj.handle and h.retain_count > 0
                )
            if sel == 'supportsFamily:':
                family = int(args[0] or 0)
                return int(
                    family in (
                        MTLGPUFamily.Apple1, MTLGPUFamily.Apple2, MTLGPUFamily.Apple3,
                        MTLGPUFamily.Apple4, MTLGPUFamily.Apple5, MTLGPUFamily.Apple6,
                        MTLGPUFamily.Apple7, MTLGPUFamily.Apple8, MTLGPUFamily.Mac2,
                        MTLGPUFamily.Common1, MTLGPUFamily.Common2, MTLGPUFamily.Common3,
                        MTLGPUFamily.Metal3,
                    )
                    or family >= 0
                )
            if sel == 'supportsFeatureSet:':
                return 1
            if sel == 'supportsTextureSampleCount:':
                sc = int(args[0] or 1)
                return int(sc in (1, 2, 4, 8))
            if sel == 'supportsVertexAmplificationCount:':
                return int(int(args[0] or 1) <= 2)
            if sel in (
                'minimumLinearTextureAlignmentForPixelFormat:',
                'minimumTextureBufferAlignmentForPixelFormat:',
            ):
                return 256
            if sel in ('heapBufferSizeAndAlignWithLength:options:', 'heapTextureSizeAndAlignWithDescriptor:'):
                raw_len = int(args[0] or 4096) if sel.startswith('heapBuffer') else 65536
                aligned = max(256, (raw_len + 255) & ~255)
                return (aligned, 256)
            if sel in (
                'newBufferWithLength:options:',
                'newBufferWithBytes:length:options:',
                'newBufferWithBytesNoCopy:length:options:deallocator:',
            ):
                if sel == 'newBufferWithLength:options:':
                    length, opts = max(0, int(args[0] or 0)), int(args[1] or 0)
                    src_ptr = None
                else:
                    src_ptr, length, opts = args[0], max(0, int(args[1] or 0)), int(args[2] or 0)
                init_bytes = src_ptr if isinstance(src_ptr, (bytes, bytearray, memoryview)) else None
                alloc_sz = max(256, (max(1, length) + 255) & ~255)
                storage = (opts >> 4) & 0xF
                vk_buf = None
                if self.vk_ctx is not None:
                    try:
                        from metal_buffer_impl import VulkanBufferImpl
                    except ImportError:
                        from wsl.metal_buffer_impl import VulkanBufferImpl
                    if src_ptr is not None and isinstance(src_ptr, (bytes, bytearray, memoryview)):
                        vk_buf = VulkanBufferImpl.from_bytes(self.vk_ctx, src_ptr, length, options=opts)
                    else:
                        vk_buf = VulkanBufferImpl.from_length(self.vk_ctx, length, options=opts)
                    alloc_sz = vk_buf.allocated_size
                buf = self._alloc_handle(
                    'MTLBuffer',
                    device=obj.handle,
                    backing_size=max(1, length) if (vk_buf is None or self._guest_allocator is not None) else 0,
                    initial_bytes=bytes(init_bytes) if init_bytes is not None else None,
                    state={
                        'length': length,
                        'allocatedSize': alloc_sz,
                        'resourceOptions': opts,
                        'storageMode': storage,
                        'cpuCacheMode': opts & 0xF,
                    },
                )
                if vk_buf is not None:
                    buf.vk_impl = vk_buf
                    if self._guest_allocator is None:
                        buf.state['contents'] = vk_buf.contents
                        buf.state['gpuAddress'] = vk_buf.gpu_address
                return buf.handle
            if sel in (
                'newTextureWithDescriptor:',
                'newTextureWithDescriptor:iosurface:plane:',
                'newSharedTextureWithDescriptor:',
            ):
                desc_obj = self.handles.get(int(args[0] or 0))
                tex_state = self._texture_state_from_descriptor(desc_obj)
                if sel == 'newTextureWithDescriptor:iosurface:plane:':
                    tex_state['iosurface'] = int(args[1] or 0)
                    tex_state['iosurfacePlane'] = int(args[2] or 0)
                if sel == 'newSharedTextureWithDescriptor:':
                    tex_state['isShareable'] = True
                tex = self._alloc_handle('MTLTexture', device=obj.handle, state=tex_state)
                if self.vk_ctx is not None and desc_obj is not None:
                    try:
                        from metal_texture_impl import VulkanTextureImpl
                    except ImportError:
                        from wsl.metal_texture_impl import VulkanTextureImpl
                    vk_tex = VulkanTextureImpl.from_descriptor(self.vk_ctx, tex_state)
                    tex.vk_impl = vk_tex
                    tex.state['allocatedSize'] = vk_tex.allocated_size
                return tex.handle
            if sel == 'newHeapWithDescriptor:':
                desc_obj = self.handles.get(int(args[0] or 0))
                heap_sz = int(desc_obj.state.get('size', 1 << 20)) if desc_obj else (1 << 20)
                storage_m = int(desc_obj.state.get('storageMode', 2)) if desc_obj else 2
                heap_t = int(desc_obj.state.get('type', 0)) if desc_obj else 0
                heap = self._alloc_handle(
                    'MTLHeap',
                    device=obj.handle,
                    state={'size': max(4096, heap_sz), 'storageMode': storage_m, 'type': heap_t},
                )
                if self.vk_ctx is not None and desc_obj is not None:
                    try:
                        from metal_heap_impl import VulkanHeapImpl
                    except ImportError:
                        from wsl.metal_heap_impl import VulkanHeapImpl
                    heap.vk_impl = VulkanHeapImpl(
                        self.vk_ctx,
                        size=max(4096, heap_sz),
                        storage_mode=storage_m,
                        heap_type=heap_t,
                    )
                return heap.handle
            if sel in ('newCommandQueue', 'newCommandQueueWithMaxCommandBufferCount:', 'newCommandQueueWithDescriptor:'):
                q_obj = self._alloc_handle('MTLCommandQueue', device=obj.handle)
                if self.vk_ctx is not None:
                    try:
                        from metal_command_impl import VulkanCommandQueueImpl
                    except ImportError:
                        from wsl.metal_command_impl import VulkanCommandQueueImpl
                    q_obj.vk_impl = VulkanCommandQueueImpl(self.vk_ctx)
                return q_obj.handle
            if sel in ('newLibraryWithFile:error:', 'newLibraryWithURL:error:', 'newLibraryWithData:error:'):
                if args and isinstance(args[-1], int):
                    self._clear_guest_error_out(args[-1])
                lib_obj = self._alloc_handle('MTLLibrary', device=obj.handle)
                src_arg = args[0]
                if self.vk_ctx is not None and (
                    isinstance(src_arg, (str, bytes, bytearray, memoryview))
                    or (isinstance(src_arg, int) and src_arg in self.handles and 'text' in self.handles[src_arg].state)
                    or hasattr(src_arg, '__fspath__')
                ):
                    resolved_src = (
                        self._resolve_string_arg(src_arg)
                        if isinstance(src_arg, (str, int))
                        else src_arg
                    )
                    try:
                        from metal_pipeline_impl import VulkanLibraryImpl
                    except ImportError:
                        from wsl.metal_pipeline_impl import VulkanLibraryImpl
                    vk_lib = VulkanLibraryImpl(self.vk_ctx, resolved_src)
                    lib_obj.vk_impl = vk_lib
                    lib_obj.state['functionNames'] = [self._alloc_nsstring(n) for n in vk_lib.function_names]
                return lib_obj.handle
            if sel in (
                'newRenderPipelineStateWithDescriptor:error:',
                'newRenderPipelineStateWithDescriptor:options:reflection:error:',
            ):
                if args and isinstance(args[-1], int):
                    self._clear_guest_error_out(args[-1])
                pso_obj = self._alloc_handle('MTLRenderPipelineState', device=obj.handle)
                rp_desc_obj = self.handles.get(int(args[0] or 0))
                if self.vk_ctx is not None and rp_desc_obj is not None:
                    vs_h = int(rp_desc_obj.state.get('vertexFunction', 0) or 0)
                    fs_h = int(rp_desc_obj.state.get('fragmentFunction', 0) or 0)
                    vs_obj = self.handles.get(vs_h)
                    fs_obj = self.handles.get(fs_h)
                    if vs_obj is not None and fs_obj is not None and vs_obj.vk_impl is not None and fs_obj.vk_impl is not None:
                        color_fmt = MTLPixelFormat.BGRA8Unorm
                        blend_on = False
                        c_arr_h = int(rp_desc_obj.state.get('colorAttachments', 0) or 0)
                        c_arr_obj = self.handles.get(c_arr_h)
                        if c_arr_obj is not None:
                            c0_h = c_arr_obj.state.get('slots', {}).get(0, 0)
                            c0_obj = self.handles.get(c0_h)
                            if c0_obj is not None:
                                color_fmt = int(c0_obj.state.get('pixelFormat', MTLPixelFormat.BGRA8Unorm))
                                blend_on = bool(c0_obj.state.get('blendingEnabled', False))
                        try:
                            from metal_pipeline_impl import VulkanRenderPipelineStateImpl
                        except ImportError:
                            from wsl.metal_pipeline_impl import VulkanRenderPipelineStateImpl
                        pso_obj.vk_impl = VulkanRenderPipelineStateImpl.from_shaders(
                            self.vk_ctx,
                            vertex_shader=vs_obj.vk_impl,
                            fragment_shader=fs_obj.vk_impl,
                            color_pixel_format=color_fmt,
                            sample_count=int(rp_desc_obj.state.get('sampleCount', 1) or 1),
                            blending_enabled=blend_on,
                        )
                return pso_obj.handle
            # Clear NSError** out-parameters for fallible factory methods
            if sel.endswith('error:') and args:
                err_arg = args[-1]
                if isinstance(err_arg, int):
                    self._clear_guest_error_out(err_arg)

        # 5. MTLCommandQueue -> MTLCommandBuffer propagation
        if obj.kind == 'MTLCommandQueue' and spec.factory_kind == 'MTLCommandBuffer':
            retained = sel != 'commandBufferWithUnretainedReferences'
            cb = self._alloc_handle(
                'MTLCommandBuffer',
                device=obj.device,
                state={'commandQueue': obj.handle, 'retainedReferences': retained},
            )
            if obj.vk_impl is not None:
                cb.vk_impl = obj.vk_impl.command_buffer()
            return cb.handle

        # 6. MTLCommandBuffer lifecycle & encoder creation
        if obj.kind == 'MTLCommandBuffer':
            if sel == 'enqueue':
                if obj.vk_impl is not None:
                    obj.vk_impl.enqueue()
                if obj.state.get('status') == MTLCommandBufferStatus.NotEnqueued:
                    obj.state['status'] = MTLCommandBufferStatus.Enqueued
                return 0
            if sel == 'commit':
                if obj.vk_impl is not None and obj.vk_impl._active_encoders:
                    obj.vk_impl.commit()
                    obj.state['status'] = MTLCommandBufferStatus.Committed
                else:
                    obj.state['status'] = MTLCommandBufferStatus.Completed
                return 0
            if sel == 'waitUntilScheduled':
                if obj.vk_impl is not None and obj.vk_impl._active_encoders:
                    obj.vk_impl.wait_until_scheduled()
                if obj.state.get('status', 0) >= MTLCommandBufferStatus.Committed:
                    obj.state['status'] = MTLCommandBufferStatus.Completed
                return 0
            if sel == 'waitUntilCompleted':
                if obj.vk_impl is not None and obj.vk_impl._active_encoders:
                    obj.vk_impl.wait_until_completed()
                obj.state['status'] = MTLCommandBufferStatus.Completed
                return 0
            if sel == 'addScheduledHandler:':
                obj.state.setdefault('scheduledHandlers', []).append(args[0])
                return 0
            if sel == 'addCompletedHandler:':
                obj.state.setdefault('completedHandlers', []).append(args[0])
                return 0
            if sel.startswith('presentDrawable:'):
                obj.state.setdefault('presentedDrawables', []).append(args[0])
                return 0
            if spec.factory_kind in ('MTLRenderCommandEncoder', 'MTLComputeCommandEncoder', 'MTLBlitCommandEncoder'):
                enc = self._alloc_handle(
                    spec.factory_kind,
                    device=obj.device,
                    state={'commandBuffer': obj.handle},
                )
                if obj.vk_impl is not None:
                    if spec.factory_kind == 'MTLRenderCommandEncoder':
                        pass_desc = self.handles.get(int(args[0] or 0))
                        if pass_desc is not None:
                            c_arr = self.handles.get(int(pass_desc.state.get('colorAttachments', 0) or 0))
                            c0 = self.handles.get(c_arr.state.get('slots', {}).get(0, 0)) if c_arr is not None else None
                            tex_obj = self.handles.get(int(c0.state.get('texture', 0) or 0)) if c0 is not None else None
                            if c0 is not None and tex_obj is not None and tex_obj.vk_impl is not None:
                                enc.vk_impl = obj.vk_impl.render_command_encoder(
                                    color_texture=tex_obj.vk_impl,
                                    load_action=int(c0.state.get('loadAction', MTLLoadAction.DontCare)),
                                    store_action=int(c0.state.get('storeAction', MTLStoreAction.Store)),
                                    clear_color=c0.state.get('clearColor', (0.0, 0.0, 0.0, 1.0)),
                                    mip_level=int(c0.state.get('level', 0)),
                                    slice_index=int(c0.state.get('slice', 0)),
                                )
                    elif spec.factory_kind == 'MTLBlitCommandEncoder':
                        enc.vk_impl = obj.vk_impl.blit_command_encoder()
                obj.state.setdefault('encoders', []).append(enc.handle)
                return enc.handle

        # 7. Encoders (endEncoding, state bindings, draw/dispatch/blit)
        if sel == 'endEncoding':
            if obj.vk_impl is not None and hasattr(obj.vk_impl, 'end_encoding'):
                obj.vk_impl.end_encoding()
            obj.state['encodingState'] = 'ended'
            return 0
        if obj.kind == 'MTLRenderCommandEncoder':
            if obj.vk_impl is not None:
                if sel == 'setRenderPipelineState:':
                    pso_obj = self.handles.get(int(args[0] or 0))
                    if pso_obj is not None and pso_obj.vk_impl is not None:
                        obj.vk_impl.set_render_pipeline_state(pso_obj.vk_impl)
                elif sel == 'setViewport:' and isinstance(args[0], (tuple, list)) and len(args[0]) >= 6:
                    obj.vk_impl.set_viewport(*args[0][:6])
                elif sel == 'setScissorRect:' and isinstance(args[0], (tuple, list)) and len(args[0]) >= 4:
                    obj.vk_impl.set_scissor_rect(*args[0][:4])
                elif sel == 'setVertexBuffer:offset:atIndex:':
                    b_obj = self.handles.get(int(args[0] or 0))
                    if b_obj is not None and b_obj.vk_impl is not None:
                        obj.vk_impl.set_vertex_buffer(b_obj.vk_impl, int(args[1] or 0), int(args[2] or 0))
                elif sel == 'setFragmentBuffer:offset:atIndex:':
                    b_obj = self.handles.get(int(args[0] or 0))
                    if b_obj is not None and b_obj.vk_impl is not None:
                        obj.vk_impl.set_fragment_buffer(b_obj.vk_impl, int(args[1] or 0), int(args[2] or 0))
                elif sel == 'setVertexTexture:atIndex:':
                    t_obj = self.handles.get(int(args[0] or 0))
                    if t_obj is not None and t_obj.vk_impl is not None:
                        obj.vk_impl.set_vertex_texture(t_obj.vk_impl, int(args[1] or 0))
                elif sel == 'setFragmentTexture:atIndex:':
                    t_obj = self.handles.get(int(args[0] or 0))
                    if t_obj is not None and t_obj.vk_impl is not None:
                        obj.vk_impl.set_fragment_texture(t_obj.vk_impl, int(args[1] or 0))
            if sel.startswith('draw'):
                if obj.vk_impl is not None and sel in (
                    'drawPrimitives:vertexStart:vertexCount:',
                    'drawPrimitives:vertexStart:vertexCount:instanceCount:',
                    'drawPrimitives:vertexStart:vertexCount:instanceCount:baseInstance:',
                ):
                    prim = int(args[0] or 0)
                    vstart = int(args[1] or 0)
                    vcount = int(args[2] or 0)
                    icount = int(args[3] or 1) if len(args) >= 4 else 1
                    binst = int(args[4] or 0) if len(args) >= 5 else 0
                    obj.vk_impl.draw_primitives(prim, vstart, vcount, icount, binst)
                obj.state['drawCalls'] = int(obj.state.get('drawCalls', 0)) + 1
                return 0
        if obj.kind == 'MTLComputeCommandEncoder' and sel.startswith('dispatch'):
            obj.state['dispatchCalls'] = int(obj.state.get('dispatchCalls', 0)) + 1
            return 0
        if obj.kind == 'MTLBlitCommandEncoder':
            if obj.vk_impl is not None:
                if sel == 'copyFromBuffer:sourceOffset:toBuffer:destinationOffset:size:':
                    sb = self.handles.get(int(args[0] or 0))
                    db = self.handles.get(int(args[2] or 0))
                    if sb is not None and db is not None and sb.vk_impl is not None and db.vk_impl is not None:
                        obj.vk_impl.copy_from_buffer(sb.vk_impl, int(args[1] or 0), db.vk_impl, int(args[3] or 0), int(args[4] or 0))
                elif sel == 'synchronizeResource:':
                    res_obj = self.handles.get(int(args[0] or 0))
                    if res_obj is not None and res_obj.vk_impl is not None:
                        obj.vk_impl.synchronize_resource(res_obj.vk_impl)
            if sel.startswith(('copyFrom', 'fillBuffer', 'generateMipmaps', 'synchronize')):
                obj.state['blitCalls'] = int(obj.state.get('blitCalls', 0)) + 1
                return 0

        # 8. Resource / Heap / Texture / CAMetalLayer specialized methods
        if obj.kind == 'MTLBuffer' and sel == 'didModifyRange:' and obj.vk_impl is not None:
            rng = args[0]
            if isinstance(rng, (tuple, list)) and len(rng) >= 2:
                obj.vk_impl.did_modify_range(int(rng[0]), int(rng[1]))
            else:
                obj.vk_impl.did_modify_range(0, obj.vk_impl.length)
            return 0
        if obj.kind == 'MTLTexture' and obj.vk_impl is not None:
            if sel == 'replaceRegion:mipmapLevel:withBytes:bytesPerRow:':
                obj.vk_impl.replace_region(args[0], int(args[1] or 0), args[2], int(args[3] or 0))
                return 0
            if sel == 'replaceRegion:mipmapLevel:slice:withBytes:bytesPerRow:bytesPerImage:':
                obj.vk_impl.replace_region(
                    args[0], int(args[1] or 0), args[3], int(args[4] or 0),
                    slice_index=int(args[2] or 0), bytes_per_image=int(args[5] or 0),
                )
                return 0
            if sel == 'getBytes:bytesPerRow:fromRegion:mipmapLevel:':
                obj.vk_impl.get_bytes(args[0], int(args[1] or 0), args[2], int(args[3] or 0))
                return 0
            if sel == 'getBytes:bytesPerRow:bytesPerImage:fromRegion:mipmapLevel:slice:':
                obj.vk_impl.get_bytes(
                    args[0], int(args[1] or 0), args[3], int(args[4] or 0),
                    slice_index=int(args[5] or 0), bytes_per_image=int(args[2] or 0),
                )
                return 0
        if sel == 'setPurgeableState:':
            prev = int(obj.state.get('purgeableState', MTLPurgeableState.NonVolatile))
            req = int(args[0] or MTLPurgeableState.KeepCurrent)
            if req != MTLPurgeableState.KeepCurrent:
                obj.state['purgeableState'] = req
            return prev
        if sel == 'makeAliasable':
            obj.state['isAliasable'] = True
            return 0
        if obj.kind == 'MTLTexture' and spec.factory_kind == 'MTLTexture':
            view_state = dict(obj.state)
            view_state['pixelFormat'] = int(args[0] or obj.state.get('pixelFormat', MTLPixelFormat.BGRA8Unorm))
            view_state['parentTexture'] = obj.handle
            view_state['rootResource'] = obj.state.get('rootResource') or obj.handle
            view_state['gpuResourceID'] = self._next_gpu_resource_id()
            return self._alloc_handle('MTLTexture', device=obj.device, state=view_state).handle
        if obj.kind == 'MTLBuffer' and sel == 'newTextureWithDescriptor:offset:bytesPerRow:':
            desc_obj = self.handles.get(int(args[0] or 0))
            tex_state = self._texture_state_from_descriptor(desc_obj)
            tex_state.update(
                buffer=obj.handle,
                rootResource=obj.handle,
                bufferOffset=int(args[1] or 0),
                bufferBytesPerRow=int(args[2] or 0),
            )
            return self._alloc_handle('MTLTexture', device=obj.device, state=tex_state).handle
        if obj.kind == 'MTLHeap':
            if sel == 'usedSize' and obj.vk_impl is not None:
                return obj.vk_impl.used_size
            if sel == 'maxAvailableSizeWithAlignment:':
                if obj.vk_impl is not None:
                    return obj.vk_impl.max_available_size_with_alignment(int(args[0] or 256))
                return max(0, int(obj.state.get('size', 0)) - int(obj.state.get('usedSize', 0)))
            if sel in ('newBufferWithLength:options:', 'newBufferWithLength:options:offset:'):
                length, opts = max(0, int(args[0] or 0)), int(args[1] or 0)
                explicit_off = int(args[2]) if sel.endswith('offset:') else None
                offset = explicit_off if explicit_off is not None else int(obj.state.get('usedSize', 0))
                obj.state['usedSize'] = int(obj.state.get('usedSize', 0)) + length
                vk_buf = obj.vk_impl.new_buffer(length, opts, offset=explicit_off) if obj.vk_impl is not None else None
                buf = self._alloc_handle(
                    'MTLBuffer',
                    device=obj.device,
                    backing_size=max(1, length) if (vk_buf is None or self._guest_allocator is not None) else 0,
                    state={
                        'length': length,
                        'allocatedSize': vk_buf.allocated_size if vk_buf is not None else max(256, length),
                        'resourceOptions': opts,
                        'heap': obj.handle,
                        'heapOffset': vk_buf.heap_offset if vk_buf is not None else offset,
                    },
                )
                if vk_buf is not None:
                    buf.vk_impl = vk_buf
                    if self._guest_allocator is None:
                        buf.state['contents'] = vk_buf.contents
                return buf.handle
            if sel in ('newTextureWithDescriptor:', 'newTextureWithDescriptor:offset:'):
                desc_obj = self.handles.get(int(args[0] or 0))
                tex_state = self._texture_state_from_descriptor(desc_obj)
                explicit_off = int(args[1]) if sel.endswith('offset:') else None
                tex_state['heap'] = obj.handle
                tex_state['heapOffset'] = explicit_off if explicit_off is not None else int(obj.state.get('usedSize', 0))
                tex = self._alloc_handle('MTLTexture', device=obj.device, state=tex_state)
                if obj.vk_impl is not None and desc_obj is not None:
                    tex.vk_impl = obj.vk_impl.new_texture(tex_state, offset=explicit_off)
                    tex.state['allocatedSize'] = tex.vk_impl.allocated_size
                return tex.handle
        if obj.kind == 'CAMetalLayer' and sel == 'nextDrawable':
            dev_handle = int(obj.state.get('device') or self._ensure_default_device().handle)
            draw_id = int(obj.state.get('nextDrawableID', 1))
            obj.state['nextDrawableID'] = draw_id + 1
            pf = int(obj.state.get('pixelFormat', MTLPixelFormat.BGRA8Unorm))
            tex_state = {'pixelFormat': pf, 'width': 1280, 'height': 720, 'usage': MTLTextureUsage.RenderTarget}
            tex = self._alloc_handle('MTLTexture', device=dev_handle, state=tex_state)
            if self.vk_ctx is not None:
                try:
                    from metal_texture_impl import VulkanTextureImpl
                except ImportError:
                    from wsl.metal_texture_impl import VulkanTextureImpl
                tex.vk_impl = VulkanTextureImpl.from_descriptor(self.vk_ctx, tex_state)
            drawable = self._alloc_handle(
                'MTLDrawable',
                device=dev_handle,
                state={'drawableID': draw_id, 'texture': tex.handle, 'layer': obj.handle},
            )
            return drawable.handle
        if obj.kind == 'MTLLibrary':
            if sel == 'functionNames':
                return self._alloc_nsarray(obj.state.get('functionNames', []))
            if spec.factory_kind == 'MTLFunction':
                if sel.endswith('error:') and args and isinstance(args[-1], int):
                    self._clear_guest_error_out(args[-1])
                fn_name_arg = args[0]
                fn_obj = self._alloc_handle(
                    'MTLFunction',
                    device=obj.device,
                    state={'name': fn_name_arg if isinstance(fn_name_arg, int) else self._alloc_nsstring(str(fn_name_arg))},
                )
                if obj.vk_impl is not None:
                    resolved_fn = self._resolve_string_arg(fn_name_arg)
                    fn_obj.vk_impl = obj.vk_impl.new_function(resolved_fn)
                return fn_obj.handle
        if obj.kind == 'MTLArgumentEncoder' and sel == 'constantDataAtIndex:':
            if 'inlineConstants' not in obj.state:
                scratch = self._alloc_handle('MTLBuffer', device=obj.device, backing_size=256)
                obj.state['inlineConstants'] = scratch.state['contents']
            return obj.state['inlineConstants']
        if sel == 'reset':
            obj.state = self._default_state_for(obj.kind, device=obj.device)
            self._populate_nested_descriptors(obj)
            return 0

        # 9. Generic property getters, setters, and factory fallbacks
        if spec.prop_get is not None:
            return obj.state.get(spec.prop_get, 0)
        if spec.prop_set is not None:
            obj.state[spec.prop_set] = args[0] if args else 0
            return 0
        if spec.factory_kind is not None:
            child = self._alloc_handle(spec.factory_kind, device=obj.device or obj.handle)
            self._populate_nested_descriptors(child)
            return child.handle

        # 10. Default return by declared return_kind
        if spec.return_kind == 'void':
            return 0
        if spec.return_kind == 'bool':
            return int(bool(obj.state.get(sel, 0)))
        if spec.return_kind == 'f64':
            return float(obj.state.get(sel, 0.0))
        if spec.return_kind == 'mtl_size':
            return (1024, 1024, 64)
        if spec.return_kind == 'size_align':
            return (4096, 256)
        return int(obj.state.get(sel, 0))

    def _populate_nested_descriptors(self, obj: MetalObject) -> None:
        if obj.kind == 'MTLRenderPipelineDescriptor' and 'colorAttachments' not in obj.state:
            arr = self._alloc_handle(
                'MTLAttachmentDescriptorArray',
                device=obj.device,
                state={'elementKind': 'MTLRenderPipelineColorAttachmentDescriptor'},
            )
            obj.state['colorAttachments'] = arr.handle
        elif obj.kind == 'MTLRenderPassDescriptor':
            if 'colorAttachments' not in obj.state:
                arr = self._alloc_handle(
                    'MTLAttachmentDescriptorArray',
                    device=obj.device,
                    state={'elementKind': 'MTLRenderPassAttachmentDescriptor'},
                )
                obj.state['colorAttachments'] = arr.handle
            for key in ('depthAttachment', 'stencilAttachment'):
                if key not in obj.state:
                    att = self._alloc_handle('MTLRenderPassAttachmentDescriptor', device=obj.device)
                    obj.state[key] = att.handle
        elif obj.kind == 'MTLVertexDescriptor':
            for key in ('attributes', 'layouts'):
                if key not in obj.state:
                    arr = self._alloc_handle('MTLAttachmentDescriptorArray', device=obj.device, state={'elementKind': 'NSObject'})
                    obj.state[key] = arr.handle
        elif obj.kind == 'MTLDepthStencilDescriptor':
            for key in ('frontFaceStencil', 'backFaceStencil'):
                if key not in obj.state:
                    st = self._alloc_handle('MTLStencilDescriptor', device=obj.device)
                    obj.state[key] = st.handle
        elif obj.kind == 'MTLArchitecture' and 'name' not in obj.state:
            arch = 'applegpu_g15s (vulkan-shim)' if self.vulkan_device else 'applegpu_null'
            obj.state['name'] = self._alloc_nsstring(arch)
        elif obj.kind == 'MTLFunction' and not obj.state.get('name'):
            obj.state['name'] = self._alloc_nsstring('main0')

    @staticmethod
    def _texture_state_from_descriptor(desc: MetalObject | None) -> dict[str, Any]:
        if desc is None:
            return {'width': 1, 'height': 1, 'depth': 1, 'pixelFormat': MTLPixelFormat.BGRA8Unorm, 'allocatedSize': 256}
        w = max(1, int(desc.state.get('width', 1)))
        h = max(1, int(desc.state.get('height', 1)))
        d = max(1, int(desc.state.get('depth', 1)))
        pf = int(desc.state.get('pixelFormat', MTLPixelFormat.BGRA8Unorm))
        alloc = max(256, ((w * h * d * 4) + 255) & ~255)
        return {
            'textureType': int(desc.state.get('textureType', MTLTextureType.Type2D)),
            'pixelFormat': pf,
            'width': w,
            'height': h,
            'depth': d,
            'mipmapLevelCount': max(1, int(desc.state.get('mipmapLevelCount', 1))),
            'sampleCount': max(1, int(desc.state.get('sampleCount', 1))),
            'arrayLength': max(1, int(desc.state.get('arrayLength', 1))),
            'usage': int(desc.state.get('usage', MTLTextureUsage.ShaderRead | MTLTextureUsage.RenderTarget)),
            'storageMode': int(desc.state.get('storageMode', MTLStorageMode.Shared)),
            'cpuCacheMode': int(desc.state.get('cpuCacheMode', MTLCPUCacheMode.DefaultCache)),
            'resourceOptions': int(desc.state.get('resourceOptions', MTLResourceOptions.StorageModeShared)),
            'allocatedSize': alloc,
        }


# ---------------------------------------------------------------------------
# DummyMetalHarness (Standalone Harness — No Unicorn Required)
# ---------------------------------------------------------------------------

class DummyMetalHarness:
    """Lightweight pure-Python harness simulating dyld + Objective-C dispatch."""

    def __init__(self, *, use_vulkan: bool = False):
        self.shim = MetalShim(auto_probe_vulkan=use_vulkan)
        self.exports: dict[str, Any] = {}
        for spec in METAL_C_ENTRYPOINTS.values():
            fn = (lambda s=spec: lambda *a: self.shim.call_c_function(s.name, *a))()
            self.exports[spec.symbol] = fn
            self.exports[spec.name] = fn
        for cls_name in EXPORTED_OBJC_CLASSES:
            cls_handle = self.shim.class_handles[cls_name]
            self.exports[f'_OBJC_CLASS_$_{cls_name}'] = cls_handle

    def dlsym(self, symbol: str) -> Any:
        return self.exports.get(symbol) or self.exports.get('_' + symbol)

    def objc_class(self, name: str) -> int:
        if name not in self.shim.class_handles:
            raise KeyError(f'Unknown Metal Objective-C class {name!r}')
        return self.shim.class_handles[name]

    def msg_send(self, receiver: int, selector: str, *args: Any) -> Any:
        return self.shim.objc_msg_send(receiver, selector, *args)

    def close(self) -> None:
        self.shim.close()

    def __enter__(self) -> DummyMetalHarness:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Integration with macrun's `wsl/arm64_bridge.py` (`HostBridge`)
# ---------------------------------------------------------------------------

def attach_to_bridge(
    bridge: Any,
    *,
    shim: MetalShim | None = None,
    use_vulkan: bool = False,
) -> MetalShim:
    """Register Metal.framework C exports, ObjC classes, and msgSend hooks on a `HostBridge`."""
    def _guest_alloc_instance(data: bytes) -> int:
        addr = bridge.alloc(data)
        isa_ptr = struct.unpack_from('<Q', data, 0)[0] if len(data) >= 8 else 0
        if isa_ptr and hasattr(getattr(bridge, 'objc', None), 'instances'):
            bridge.objc.instances[addr] = {'class': isa_ptr, 'alive': True}
        return addr

    if shim is None:
        shim = MetalShim(
            auto_probe_vulkan=use_vulkan,
            guest_allocator=_guest_alloc_instance,
            guest_writer=bridge.machine.mem_write,
        )
    else:
        shim._guest_allocator = _guest_alloc_instance
        shim._guest_writer = bridge.machine.mem_write

    metal_exports: dict[str, int] = {}
    qc_exports: dict[str, int] = {}
    cg_exports: dict[str, int] = {}

    for path in METAL_FRAMEWORK_PATHS:
        if path in bridge.proxies:
            metal_exports = bridge.proxies[path].exports
            break
    for path in METAL_FRAMEWORK_PATHS:
        bridge.proxies[path] = SimpleNamespace(path=path, exports=metal_exports)

    for path in QUARTZCORE_FRAMEWORK_PATHS:
        if path in bridge.proxies:
            qc_exports = bridge.proxies[path].exports
            break
    for path in QUARTZCORE_FRAMEWORK_PATHS:
        bridge.proxies[path] = SimpleNamespace(path=path, exports=qc_exports)

    for path in COREGRAPHICS_FRAMEWORK_PATHS:
        if path in bridge.proxies:
            cg_exports = bridge.proxies[path].exports
            break
    for path in COREGRAPHICS_FRAMEWORK_PATHS:
        bridge.proxies[path] = SimpleNamespace(path=path, exports=cg_exports)

    # Remap bridgeCODE to RWX temporarily while installing Metal entry thunks.
    bridge.machine.mem_protect(bridge.CODE, bridge.CODE_SIZE, 7)
    try:
        for spec in METAL_C_ENTRYPOINTS.values():
            thunk = bridge.CODE + len(bridge.calls) * 16
            callbacks_limit = getattr(getattr(bridge, 'callbacks', None), 'address', bridge.CODE + bridge.CODE_SIZE)
            if thunk + 4 > callbacks_limit:
                raise ValueError('Bridge thunk budget exceeded while registering Metal shim')
            bridge.machine.mem_write(thunk, b'\xc0\x03\x5f\xd6')  # ret
            bridge.calls[thunk] = spec.symbol
            if spec.framework == 'CoreGraphics':
                cg_exports[spec.symbol] = thunk
            else:
                metal_exports[spec.symbol] = thunk
    finally:
        bridge.machine.mem_protect(bridge.CODE, bridge.CODE_SIZE, 5)

    ns_object_ptr = bridge.exports.get('objc', {}).get('_OBJC_CLASS_$_NSObject', 0)
    for kind in METAL_DISPATCH_TABLE:
        if kind in ('NSObject', 'NSString', 'NSArray'):
            continue
        cls_ptr = bridge.alloc(bytes(40))
        meta_ptr = bridge.alloc(bytes(40))
        bridge.classes[cls_ptr] = kind
        bridge.objc.host_class(cls_ptr, meta_ptr, kind, superclass=ns_object_ptr)
        bridge.objc.initialized.update((cls_ptr, meta_ptr))
        shim._register_class_token(kind, explicit_address=cls_ptr)
        target_exports = qc_exports if kind == 'CAMetalLayer' else metal_exports
        target_exports[f'_OBJC_CLASS_$_{kind}'] = cls_ptr
        target_exports[f'_OBJC_METACLASS_$_{kind}'] = meta_ptr

    original_invoke = bridge.invoke
    c_symbols = {spec.symbol: spec for spec in METAL_C_ENTRYPOINTS.values()}

    def _read_guest_objc_args(arity: int) -> list[int]:
        if arity <= 0:
            return []
        from unicorn import arm64_const as rc
        gp_regs = (
            rc.UC_ARM64_REG_X2,
            rc.UC_ARM64_REG_X3,
            rc.UC_ARM64_REG_X4,
            rc.UC_ARM64_REG_X5,
            rc.UC_ARM64_REG_X6,
            rc.UC_ARM64_REG_X7,
        )
        values: list[int] = []
        for idx in range(min(arity, len(gp_regs))):
            values.append(bridge.machine.reg_read(gp_regs[idx]))
        if arity > len(gp_regs):
            sp = bridge.machine.reg_read(rc.UC_ARM64_REG_SP)
            extra = arity - len(gp_regs)
            try:
                raw = bridge.read(sp, extra * 8)
                values.extend(struct.unpack(f'<{extra}Q', raw))
            except Exception:
                values.extend([0] * extra)
        return values

    def _metal_invoke(name: str, a: int, b: int, c: int, event: dict[str, Any]) -> Any:
        if name in c_symbols:
            spec = c_symbols[name]
            c_args = (a, b, c)[:spec.arity]
            res = shim.call_c_function(spec.name, *c_args)
            event['metalShim'] = spec.name
            return int(res or 0)

        if name == '_objc_msgSend' and shim.is_metal_handle(a):
            selector = bridge.cstring(b).decode('utf-8')
            event['selector'] = selector
            obj = shim.get_object(a)
            assert obj is not None
            spec = shim.resolve_selector_spec(obj.kind, selector, is_class=obj.is_class)
            arity = spec.arity if spec is not None else selector.count(':')
            call_args = _read_guest_objc_args(arity)
            res = shim.objc_msg_send(a, selector, *call_args)
            event['metalShim'] = f'{obj.kind}.{selector}'
            if isinstance(res, tuple):
                from unicorn import arm64_const as rc
                if len(res) == 3:
                    # AAPCS64 >16-byte struct return (MTLSize = 24 bytes) writes via X8.
                    x8 = bridge.machine.reg_read(rc.UC_ARM64_REG_X8)
                    if x8:
                        bridge.machine.mem_write(x8, struct.pack('<QQQ', *res))
                    return res[0]
                if len(res) == 2:
                    bridge.machine.reg_write(rc.UC_ARM64_REG_X1, int(res[1]) & ((1 << 64) - 1))
                    return int(res[0])
            return int(res or 0)

        if name == '_objc_alloc_init' and shim.is_metal_handle(a):
            allocated = shim.objc_msg_send(a, 'alloc')
            return int(shim.objc_msg_send(allocated, 'init'))

        if name in (
            '_objc_retain',
            '_objc_retainAutorelease',
            '_objc_autoreleaseReturnValue',
            '_objc_claimAutoreleasedReturnValue',
        ) and shim.is_metal_handle(a):
            return int(shim.objc_msg_send(a, 'retain'))

        if name == '_objc_release' and shim.is_metal_handle(a):
            shim.objc_msg_send(a, 'release')
            return 0

        if name == '_objc_opt_class' and shim.is_metal_handle(a):
            return int(shim.objc_msg_send(a, 'class'))

        if name == '_objc_opt_self' and shim.is_metal_handle(a):
            return a

        return original_invoke(name, a, b, c, event)

    bridge.invoke = _metal_invoke
    bridge.metal_shim = shim
    return shim
