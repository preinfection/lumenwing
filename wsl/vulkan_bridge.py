#!/usr/bin/env python3
"""Thin ctypes bridge over the host Vulkan loader for macrun's Metal shim.

Scope (skeleton phase):
- Locate and load the platform Vulkan loader (`libvulkan.so.1` in WSL/Linux,
  `vulkan-1.dll` on Windows, `libvulkan.1.dylib` on macOS, or an explicit path
  via `LUMENWING_VULKAN_LIB`).
- Query loader API version, instance layers, and instance extensions.
- Create and destroy a `VkInstance`.
- Enumerate `VkPhysicalDevice` handles with device properties, queue families,
  and memory heap summaries.
- Deterministically pick the best physical device (discrete > integrated >
  virtual > other > CPU software rasterizer such as WSLg/Mesa `llvmpipe`).

Logical `VkDevice` creation, `VkQueue` submission, memory allocation, and
SPIR-V `VkShaderModule` pipelines are intentionally deferred to the next stage.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import json
import os
import struct
import sys
from typing import Callable, Iterable, Sequence

# ---------------------------------------------------------------------------
# Vulkan core constants (Vulkan 1.0 - 1.3 ABI)
# ---------------------------------------------------------------------------

VK_SUCCESS = 0
VK_NOT_READY = 1
VK_TIMEOUT = 2
VK_EVENT_SET = 3
VK_EVENT_RESET = 4
VK_INCOMPLETE = 5
VK_ERROR_OUT_OF_HOST_MEMORY = -1
VK_ERROR_OUT_OF_DEVICE_MEMORY = -2
VK_ERROR_INITIALIZATION_FAILED = -3
VK_ERROR_DEVICE_LOST = -4
VK_ERROR_MEMORY_MAP_FAILED = -5
VK_ERROR_LAYER_NOT_PRESENT = -6
VK_ERROR_EXTENSION_NOT_PRESENT = -7
VK_ERROR_FEATURE_NOT_PRESENT = -8
VK_ERROR_INCOMPATIBLE_DRIVER = -9
VK_ERROR_TOO_MANY_OBJECTS = -10
VK_ERROR_FORMAT_NOT_SUPPORTED = -11

VK_RESULT_NAMES: dict[int, str] = {
    VK_SUCCESS: 'VK_SUCCESS',
    VK_NOT_READY: 'VK_NOT_READY',
    VK_TIMEOUT: 'VK_TIMEOUT',
    VK_EVENT_SET: 'VK_EVENT_SET',
    VK_EVENT_RESET: 'VK_EVENT_RESET',
    VK_INCOMPLETE: 'VK_INCOMPLETE',
    VK_ERROR_OUT_OF_HOST_MEMORY: 'VK_ERROR_OUT_OF_HOST_MEMORY',
    VK_ERROR_OUT_OF_DEVICE_MEMORY: 'VK_ERROR_OUT_OF_DEVICE_MEMORY',
    VK_ERROR_INITIALIZATION_FAILED: 'VK_ERROR_INITIALIZATION_FAILED',
    VK_ERROR_DEVICE_LOST: 'VK_ERROR_DEVICE_LOST',
    VK_ERROR_MEMORY_MAP_FAILED: 'VK_ERROR_MEMORY_MAP_FAILED',
    VK_ERROR_LAYER_NOT_PRESENT: 'VK_ERROR_LAYER_NOT_PRESENT',
    VK_ERROR_EXTENSION_NOT_PRESENT: 'VK_ERROR_EXTENSION_NOT_PRESENT',
    VK_ERROR_FEATURE_NOT_PRESENT: 'VK_ERROR_FEATURE_NOT_PRESENT',
    VK_ERROR_INCOMPATIBLE_DRIVER: 'VK_ERROR_INCOMPATIBLE_DRIVER',
    VK_ERROR_TOO_MANY_OBJECTS: 'VK_ERROR_TOO_MANY_OBJECTS',
    VK_ERROR_FORMAT_NOT_SUPPORTED: 'VK_ERROR_FORMAT_NOT_SUPPORTED',
}

VK_STRUCTURE_TYPE_APPLICATION_INFO = 0
VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO = 1

VK_PHYSICAL_DEVICE_TYPE_OTHER = 0
VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU = 1
VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU = 2
VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU = 3
VK_PHYSICAL_DEVICE_TYPE_CPU = 4

VK_PHYSICAL_DEVICE_TYPE_NAMES: dict[int, str] = {
    VK_PHYSICAL_DEVICE_TYPE_OTHER: 'other',
    VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU: 'integrated_gpu',
    VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU: 'discrete_gpu',
    VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU: 'virtual_gpu',
    VK_PHYSICAL_DEVICE_TYPE_CPU: 'cpu',
}

# Preference ranking when picking a physical device for Metal translation.
DEVICE_TYPE_PRIORITY: dict[int, int] = {
    VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU: 50,
    VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU: 40,
    VK_PHYSICAL_DEVICE_TYPE_VIRTUAL_GPU: 30,
    VK_PHYSICAL_DEVICE_TYPE_OTHER: 20,
    VK_PHYSICAL_DEVICE_TYPE_CPU: 10,
}

VK_QUEUE_GRAPHICS_BIT = 0x00000001
VK_QUEUE_COMPUTE_BIT = 0x00000002
VK_QUEUE_TRANSFER_BIT = 0x00000004
VK_QUEUE_SPARSE_BINDING_BIT = 0x00000008

VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 0x00000001
VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT = 0x00000002
VK_MEMORY_PROPERTY_HOST_COHERENT_BIT = 0x00000004
VK_MEMORY_PROPERTY_HOST_CACHED_BIT = 0x00000008

VK_MEMORY_HEAP_DEVICE_LOCAL_BIT = 0x00000001

VK_MAX_PHYSICAL_DEVICE_NAME_SIZE = 256
VK_UUID_SIZE = 16
VK_MAX_EXTENSION_NAME_SIZE = 256
VK_MAX_DESCRIPTION_SIZE = 256
VK_MAX_MEMORY_TYPES = 32
VK_MAX_MEMORY_HEAPS = 16


def vk_make_api_version(variant: int, major: int, minor: int, patch: int) -> int:
    return ((variant & 0x7) << 29) | ((major & 0x7F) << 22) | ((minor & 0x3FF) << 12) | (patch & 0xFFF)


def vk_decode_api_version(version: int) -> tuple[int, int, int]:
    return ((version >> 22) & 0x7F, (version >> 12) & 0x3FF, version & 0xFFF)


def vk_format_api_version(version: int) -> str:
    major, minor, patch = vk_decode_api_version(version)
    return f'{major}.{minor}.{patch}'


VK_API_VERSION_1_0 = vk_make_api_version(0, 1, 0, 0)
VK_API_VERSION_1_1 = vk_make_api_version(0, 1, 1, 0)
VK_API_VERSION_1_2 = vk_make_api_version(0, 1, 2, 0)
VK_API_VERSION_1_3 = vk_make_api_version(0, 1, 3, 0)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class VulkanUnavailableError(RuntimeError):
    """Raised when no Vulkan loader shared library can be opened."""


class VulkanError(RuntimeError):
    """Raised when a Vulkan C API call returns a negative VkResult."""

    def __init__(self, function: str, result: int):
        self.function = function
        self.result = int(result)
        name = VK_RESULT_NAMES.get(self.result, f'VK_RESULT_{self.result}')
        super().__init__(f'{function} failed with {name} ({self.result})')


# ---------------------------------------------------------------------------
# Exact Vulkan 1.0 - 1.3 ctypes ABI structures (64-bit LP64 / LLP64 verified)
# ---------------------------------------------------------------------------

class VkApplicationInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('pApplicationName', ctypes.c_char_p),
        ('applicationVersion', ctypes.c_uint32),
        ('pEngineName', ctypes.c_char_p),
        ('engineVersion', ctypes.c_uint32),
        ('apiVersion', ctypes.c_uint32),
    ]


class VkInstanceCreateInfo(ctypes.Structure):
    _fields_ = [
        ('sType', ctypes.c_uint32),
        ('pNext', ctypes.c_void_p),
        ('flags', ctypes.c_uint32),
        ('pApplicationInfo', ctypes.POINTER(VkApplicationInfo)),
        ('enabledLayerCount', ctypes.c_uint32),
        ('ppEnabledLayerNames', ctypes.POINTER(ctypes.c_char_p)),
        ('enabledExtensionCount', ctypes.c_uint32),
        ('ppEnabledExtensionNames', ctypes.POINTER(ctypes.c_char_p)),
    ]


class VkExtensionProperties(ctypes.Structure):
    _fields_ = [
        ('extensionName', ctypes.c_char * VK_MAX_EXTENSION_NAME_SIZE),
        ('specVersion', ctypes.c_uint32),
    ]


class VkLayerProperties(ctypes.Structure):
    _fields_ = [
        ('layerName', ctypes.c_char * VK_MAX_EXTENSION_NAME_SIZE),
        ('specVersion', ctypes.c_uint32),
        ('implementationVersion', ctypes.c_uint32),
        ('description', ctypes.c_char * VK_MAX_DESCRIPTION_SIZE),
    ]


class VkExtent3D(ctypes.Structure):
    _fields_ = [
        ('width', ctypes.c_uint32),
        ('height', ctypes.c_uint32),
        ('depth', ctypes.c_uint32),
    ]


class VkQueueFamilyProperties(ctypes.Structure):
    _fields_ = [
        ('queueFlags', ctypes.c_uint32),
        ('queueCount', ctypes.c_uint32),
        ('timestampValidBits', ctypes.c_uint32),
        ('minImageTransferGranularity', VkExtent3D),
    ]


class _VkPhysicalDeviceLimitsBlob(ctypes.Structure):
    # VkPhysicalDeviceLimits is 504 bytes and 8-byte aligned (63 * 8 = 504).
    _fields_ = [('qwords', ctypes.c_uint64 * 63)]


class _VkPhysicalDeviceSparsePropertiesBlob(ctypes.Structure):
    # VkPhysicalDeviceSparseProperties is 5 VkBool32 fields = 20 bytes.
    _fields_ = [('flags', ctypes.c_uint32 * 5)]


class VkPhysicalDeviceProperties(ctypes.Structure):
    _fields_ = [
        ('apiVersion', ctypes.c_uint32),
        ('driverVersion', ctypes.c_uint32),
        ('vendorID', ctypes.c_uint32),
        ('deviceID', ctypes.c_uint32),
        ('deviceType', ctypes.c_uint32),
        ('deviceName', ctypes.c_char * VK_MAX_PHYSICAL_DEVICE_NAME_SIZE),
        ('pipelineCacheUUID', ctypes.c_uint8 * VK_UUID_SIZE),
        ('limits', _VkPhysicalDeviceLimitsBlob),
        ('sparseProperties', _VkPhysicalDeviceSparsePropertiesBlob),
    ]


class VkMemoryType(ctypes.Structure):
    _fields_ = [
        ('propertyFlags', ctypes.c_uint32),
        ('heapIndex', ctypes.c_uint32),
    ]


class VkMemoryHeap(ctypes.Structure):
    _fields_ = [
        ('size', ctypes.c_uint64),
        ('flags', ctypes.c_uint32),
        ('_pad', ctypes.c_uint32),
    ]


class VkPhysicalDeviceMemoryProperties(ctypes.Structure):
    _fields_ = [
        ('memoryTypeCount', ctypes.c_uint32),
        ('memoryTypes', VkMemoryType * VK_MAX_MEMORY_TYPES),
        ('memoryHeapCount', ctypes.c_uint32),
        ('memoryHeaps', VkMemoryHeap * VK_MAX_MEMORY_HEAPS),
    ]


# ---------------------------------------------------------------------------
# High-level data records
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class VulkanQueueFamily:
    index: int
    queue_flags: int
    queue_count: int
    timestamp_valid_bits: int

    @property
    def supports_graphics(self) -> bool:
        return bool(self.queue_flags & VK_QUEUE_GRAPHICS_BIT)

    @property
    def supports_compute(self) -> bool:
        return bool(self.queue_flags & VK_QUEUE_COMPUTE_BIT)

    @property
    def supports_transfer(self) -> bool:
        return bool(self.queue_flags & VK_QUEUE_TRANSFER_BIT)


@dataclass(frozen=True)
class VulkanPhysicalDevice:
    handle: int
    index: int
    name: str
    vendor_id: int
    device_id: int
    device_type: int
    api_version: int
    driver_version: int
    pipeline_cache_uuid: bytes
    queue_families: tuple[VulkanQueueFamily, ...]
    device_local_bytes: int
    has_unified_memory: bool
    max_image_dimension_2d: int = 16384
    max_uniform_buffer_range: int = 65536
    max_storage_buffer_range: int = 1 << 27
    max_compute_shared_memory_size: int = 32768
    max_compute_work_group_invocations: int = 1024
    max_compute_work_group_size: tuple[int, int, int] = (1024, 1024, 64)

    @property
    def device_type_name(self) -> str:
        return VK_PHYSICAL_DEVICE_TYPE_NAMES.get(self.device_type, f'unknown({self.device_type})')

    @property
    def api_version_string(self) -> str:
        return vk_format_api_version(self.api_version)

    @property
    def is_cpu(self) -> bool:
        return self.device_type == VK_PHYSICAL_DEVICE_TYPE_CPU

    @property
    def is_low_power(self) -> bool:
        return self.device_type in (VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU, VK_PHYSICAL_DEVICE_TYPE_CPU)

    @property
    def graphics_queue_family(self) -> int | None:
        for qf in self.queue_families:
            if qf.supports_graphics and qf.queue_count > 0:
                return qf.index
        return None

    @property
    def compute_queue_family(self) -> int | None:
        for qf in self.queue_families:
            if qf.supports_compute and qf.queue_count > 0:
                return qf.index
        return None

    @property
    def registry_id(self) -> int:
        # Derive a stable non-zero 64-bit registryID suitable for MTLDevice.registryID.
        if len(self.pipeline_cache_uuid) >= 8:
            raw = struct.unpack_from('<Q', self.pipeline_cache_uuid, 0)[0]
            if raw:
                return raw
        return 0x100000000 | ((self.vendor_id & 0xFFFF) << 16) | ((self.index + 1) & 0xFFFF)

    def to_dict(self) -> dict[str, object]:
        return {
            'index': self.index,
            'handle': hex(self.handle),
            'name': self.name,
            'vendorId': hex(self.vendor_id),
            'deviceId': hex(self.device_id),
            'deviceType': self.device_type_name,
            'apiVersion': self.api_version_string,
            'driverVersion': hex(self.driver_version),
            'registryId': hex(self.registry_id),
            'graphicsQueueFamily': self.graphics_queue_family,
            'computeQueueFamily': self.compute_queue_family,
            'deviceLocalBytes': self.device_local_bytes,
            'hasUnifiedMemory': self.has_unified_memory,
            'maxImageDimension2D': self.max_image_dimension_2d,
            'maxStorageBufferRange': self.max_storage_buffer_range,
            'maxComputeWorkGroupInvocations': self.max_compute_work_group_invocations,
            'maxComputeWorkGroupSize': list(self.max_compute_work_group_size),
        }


# ---------------------------------------------------------------------------
# Loader discovery & physical device ranking helpers
# ---------------------------------------------------------------------------

def default_loader_candidates() -> list[str]:
    override = os.environ.get('LUMENWING_VULKAN_LIB')
    if override:
        return [override]
    if sys.platform.startswith('linux'):
        return [
            'libvulkan.so.1',
            '/usr/lib/x86_64-linux-gnu/libvulkan.so.1',
            '/usr/lib/aarch64-linux-gnu/libvulkan.so.1',
            '/lib/x86_64-linux-gnu/libvulkan.so.1',
            'libvulkan.so',
        ]
    if sys.platform == 'win32':
        return ['vulkan-1.dll']
    if sys.platform == 'darwin':
        return ['libvulkan.1.dylib', 'libMoltenVK.dylib']
    return ['libvulkan.so.1', 'vulkan-1.dll']


def load_vulkan_library(library_path: str | None = None) -> tuple[ctypes.CDLL, str]:
    candidates = [library_path] if library_path else default_loader_candidates()
    errors: list[str] = []
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return ctypes.CDLL(candidate), candidate
        except OSError as exc:
            errors.append(f'{candidate}: {exc}')
    joined = '; '.join(errors) if errors else 'no candidate paths'
    raise VulkanUnavailableError(f'Unable to load Vulkan loader ({joined})')


def rank_physical_devices(
    devices: Iterable[VulkanPhysicalDevice],
    *,
    preferred_name: str | None = None,
    require_graphics: bool = True,
    allow_cpu: bool = True,
) -> list[VulkanPhysicalDevice]:
    """Return eligible devices ordered from highest to lowest selection priority."""
    target = (preferred_name if preferred_name is not None else os.environ.get('LUMENWING_VULKAN_DEVICE', '')).strip().lower()
    eligible: list[VulkanPhysicalDevice] = []
    for dev in devices:
        if require_graphics and dev.graphics_queue_family is None:
            continue
        if not allow_cpu and dev.is_cpu:
            continue
        eligible.append(dev)

    def sort_key(dev: VulkanPhysicalDevice) -> tuple[int, int, int, int, int, int]:
        name_match = int(bool(target) and target in dev.name.lower())
        type_score = DEVICE_TYPE_PRIORITY.get(dev.device_type, 0)
        has_compute = int(dev.compute_queue_family is not None)
        has_graphics = int(dev.graphics_queue_family is not None)
        return (
            name_match,
            type_score,
            has_graphics + has_compute,
            dev.device_local_bytes,
            dev.api_version,
            -dev.index,
        )

    return sorted(eligible, key=sort_key, reverse=True)


# ---------------------------------------------------------------------------
# VulkanBridge
# ---------------------------------------------------------------------------

class VulkanBridge:
    """Thin stateful wrapper around a Vulkan loader, VkInstance, and VkPhysicalDevice."""

    def __init__(
        self,
        *,
        app_name: str = 'macrun-metal-shim',
        engine_name: str = 'macrun-vulkan-bridge',
        app_version: tuple[int, int, int] = (0, 1, 0),
        api_version: int | None = None,
        extensions: Sequence[str] = (),
        layers: Sequence[str] = (),
        library_path: str | None = None,
        loader: object | None = None,
    ):
        self.app_name = app_name
        self.engine_name = engine_name
        self.app_version = app_version
        self.requested_api_version = api_version
        self.requested_extensions = tuple(extensions)
        self.requested_layers = tuple(layers)
        if loader is not None:
            self._lib = loader
            self.library_path = library_path or '<injected-loader>'
        else:
            self._lib, self.library_path = load_vulkan_library(library_path)

        self.instance: int = 0
        self.negotiated_api_version: int = VK_API_VERSION_1_0
        self.physical_devices: list[VulkanPhysicalDevice] = []
        self.selected_device: VulkanPhysicalDevice | None = None

        self._get_proc_addr = self._bind_direct(
            'vkGetInstanceProcAddr',
            ctypes.c_void_p,
            [ctypes.c_void_p, ctypes.c_char_p],
            required=False,
        )

    def _bind_direct(
        self,
        name: str,
        restype: object,
        argtypes: list[object],
        *,
        required: bool = True,
    ) -> Callable[..., object] | None:
        fn = getattr(self._lib, name, None)
        if fn is None:
            if required:
                raise VulkanUnavailableError(f'Vulkan loader {self.library_path} is missing required symbol {name}')
            return None
        fn.restype = restype
        fn.argtypes = argtypes
        return fn

    def _resolve(
        self,
        name: str,
        restype: object,
        argtypes: list[object],
        *,
        instance: int = 0,
        required: bool = True,
    ) -> Callable[..., object] | None:
        if self._get_proc_addr is not None:
            addr = self._get_proc_addr(ctypes.c_void_p(instance or None), name.encode('ascii'))
            if addr:
                proto = ctypes.CFUNCTYPE(restype, *argtypes)
                return proto(addr)
        return self._bind_direct(name, restype, argtypes, required=required)

    def query_loader_api_version(self) -> int:
        fn = self._resolve(
            'vkEnumerateInstanceVersion',
            ctypes.c_int32,
            [ctypes.POINTER(ctypes.c_uint32)],
            instance=0,
            required=False,
        )
        if fn is None:
            return VK_API_VERSION_1_0
        out = ctypes.c_uint32(VK_API_VERSION_1_0)
        res = int(fn(ctypes.byref(out)))
        if res < 0:
            raise VulkanError('vkEnumerateInstanceVersion', res)
        return int(out.value)

    def enumerate_instance_extensions(self) -> list[str]:
        fn = self._resolve(
            'vkEnumerateInstanceExtensionProperties',
            ctypes.c_int32,
            [ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(VkExtensionProperties)],
            instance=0,
        )
        count = ctypes.c_uint32(0)
        res = int(fn(None, ctypes.byref(count), None))
        if res < 0:
            raise VulkanError('vkEnumerateInstanceExtensionProperties', res)
        if count.value == 0:
            return []
        arr = (VkExtensionProperties * count.value)()
        res = int(fn(None, ctypes.byref(count), arr))
        if res < 0:
            raise VulkanError('vkEnumerateInstanceExtensionProperties', res)
        return [
            bytes(arr[i].extensionName).split(b'\0', 1)[0].decode('utf-8', 'replace')
            for i in range(count.value)
        ]

    def enumerate_instance_layers(self) -> list[str]:
        fn = self._resolve(
            'vkEnumerateInstanceLayerProperties',
            ctypes.c_int32,
            [ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(VkLayerProperties)],
            instance=0,
            required=False,
        )
        if fn is None:
            return []
        count = ctypes.c_uint32(0)
        res = int(fn(ctypes.byref(count), None))
        if res < 0:
            raise VulkanError('vkEnumerateInstanceLayerProperties', res)
        if count.value == 0:
            return []
        arr = (VkLayerProperties * count.value)()
        res = int(fn(ctypes.byref(count), arr))
        if res < 0:
            raise VulkanError('vkEnumerateInstanceLayerProperties', res)
        return [
            bytes(arr[i].layerName).split(b'\0', 1)[0].decode('utf-8', 'replace')
            for i in range(count.value)
        ]

    def create_instance(
        self,
        *,
        extensions: Sequence[str] | None = None,
        layers: Sequence[str] | None = None,
        api_version: int | None = None,
    ) -> int:
        if self.instance:
            return self.instance

        loader_version = self.query_loader_api_version()
        chosen_api = api_version if api_version is not None else self.requested_api_version
        if chosen_api is None:
            chosen_api = min(loader_version, VK_API_VERSION_1_3)
        self.negotiated_api_version = chosen_api

        ext_list = list(self.requested_extensions if extensions is None else extensions)
        layer_list = list(self.requested_layers if layers is None else layers)

        app_bytes = self.app_name.encode('utf-8')
        eng_bytes = self.engine_name.encode('utf-8')
        app_info = VkApplicationInfo(
            sType=VK_STRUCTURE_TYPE_APPLICATION_INFO,
            pNext=None,
            pApplicationName=app_bytes,
            applicationVersion=vk_make_api_version(0, *self.app_version),
            pEngineName=eng_bytes,
            engineVersion=vk_make_api_version(0, 0, 1, 0),
            apiVersion=chosen_api,
        )

        ext_encoded = [e.encode('utf-8') for e in ext_list]
        layer_encoded = [l.encode('utf-8') for l in layer_list]
        ext_ptrs = (ctypes.c_char_p * len(ext_encoded))(*ext_encoded) if ext_encoded else None
        layer_ptrs = (ctypes.c_char_p * len(layer_encoded))(*layer_encoded) if layer_encoded else None

        create_info = VkInstanceCreateInfo(
            sType=VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
            pNext=None,
            flags=0,
            pApplicationInfo=ctypes.pointer(app_info),
            enabledLayerCount=len(layer_encoded),
            ppEnabledLayerNames=layer_ptrs,
            enabledExtensionCount=len(ext_encoded),
            ppEnabledExtensionNames=ext_ptrs,
        )

        fn_create = self._resolve(
            'vkCreateInstance',
            ctypes.c_int32,
            [ctypes.POINTER(VkInstanceCreateInfo), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
            instance=0,
        )
        handle = ctypes.c_void_p(0)
        res = int(fn_create(ctypes.byref(create_info), None, ctypes.byref(handle)))
        if res < 0:
            raise VulkanError('vkCreateInstance', res)
        if not handle.value:
            raise VulkanError('vkCreateInstance', VK_ERROR_INITIALIZATION_FAILED)

        self.instance = int(handle.value)
        return self.instance

    def _inspect_physical_device(self, handle: int, index: int) -> VulkanPhysicalDevice:
        fn_props = self._resolve(
            'vkGetPhysicalDeviceProperties',
            None,
            [ctypes.c_void_p, ctypes.POINTER(VkPhysicalDeviceProperties)],
            instance=self.instance,
        )
        fn_queues = self._resolve(
            'vkGetPhysicalDeviceQueueFamilyProperties',
            None,
            [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(VkQueueFamilyProperties)],
            instance=self.instance,
        )
        fn_mem = self._resolve(
            'vkGetPhysicalDeviceMemoryProperties',
            None,
            [ctypes.c_void_p, ctypes.POINTER(VkPhysicalDeviceMemoryProperties)],
            instance=self.instance,
        )

        props = VkPhysicalDeviceProperties()
        fn_props(ctypes.c_void_p(handle), ctypes.byref(props))
        raw_name = bytes(props.deviceName).split(b'\0', 1)[0].decode('utf-8', 'replace')
        uuid_bytes = bytes(props.pipelineCacheUUID)

        # Unpack key VkPhysicalDeviceLimits fields from the 504-byte limits block.
        limits_bytes = ctypes.string_at(ctypes.addressof(props.limits), ctypes.sizeof(props.limits))
        max_img_2d = struct.unpack_from('<I', limits_bytes, 4)[0]
        max_ubo = struct.unpack_from('<I', limits_bytes, 24)[0]
        max_ssbo = struct.unpack_from('<I', limits_bytes, 28)[0]
        max_shared_mem = struct.unpack_from('<I', limits_bytes, 216)[0]
        max_wg_invocations = struct.unpack_from('<I', limits_bytes, 232)[0]
        max_wg_size = struct.unpack_from('<III', limits_bytes, 236)

        q_count = ctypes.c_uint32(0)
        fn_queues(ctypes.c_void_p(handle), ctypes.byref(q_count), None)
        families: list[VulkanQueueFamily] = []
        if q_count.value > 0:
            q_arr = (VkQueueFamilyProperties * q_count.value)()
            fn_queues(ctypes.c_void_p(handle), ctypes.byref(q_count), q_arr)
            for q_idx in range(q_count.value):
                entry = q_arr[q_idx]
                families.append(
                    VulkanQueueFamily(
                        index=q_idx,
                        queue_flags=int(entry.queueFlags),
                        queue_count=int(entry.queueCount),
                        timestamp_valid_bits=int(entry.timestampValidBits),
                    )
                )

        mem = VkPhysicalDeviceMemoryProperties()
        fn_mem(ctypes.c_void_p(handle), ctypes.byref(mem))
        heap_count = min(int(mem.memoryHeapCount), VK_MAX_MEMORY_HEAPS)
        type_count = min(int(mem.memoryTypeCount), VK_MAX_MEMORY_TYPES)

        device_local_heaps: set[int] = set()
        device_local_bytes = 0
        for h_idx in range(heap_count):
            heap = mem.memoryHeaps[h_idx]
            if heap.flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT:
                device_local_heaps.add(h_idx)
                device_local_bytes += int(heap.size)

        host_visible_local_heaps: set[int] = set()
        for t_idx in range(type_count):
            mtype = mem.memoryTypes[t_idx]
            both = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT | VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT
            if (mtype.propertyFlags & both) == both:
                host_visible_local_heaps.add(int(mtype.heapIndex))

        has_unified = bool(device_local_heaps) and device_local_heaps.issubset(host_visible_local_heaps)

        return VulkanPhysicalDevice(
            handle=handle,
            index=index,
            name=raw_name,
            vendor_id=int(props.vendorID),
            device_id=int(props.deviceID),
            device_type=int(props.deviceType),
            api_version=int(props.apiVersion),
            driver_version=int(props.driverVersion),
            pipeline_cache_uuid=uuid_bytes,
            queue_families=tuple(families),
            device_local_bytes=device_local_bytes,
            has_unified_memory=has_unified,
            max_image_dimension_2d=int(max_img_2d) or 16384,
            max_uniform_buffer_range=int(max_ubo) or 65536,
            max_storage_buffer_range=int(max_ssbo) or (1 << 27),
            max_compute_shared_memory_size=int(max_shared_mem) or 32768,
            max_compute_work_group_invocations=int(max_wg_invocations) or 1024,
            max_compute_work_group_size=(
                int(max_wg_size[0]) or 1024,
                int(max_wg_size[1]) or 1024,
                int(max_wg_size[2]) or 64,
            ),
        )

    def enumerate_physical_devices(self) -> list[VulkanPhysicalDevice]:
        if not self.instance:
            self.create_instance()

        fn_enum = self._resolve(
            'vkEnumeratePhysicalDevices',
            ctypes.c_int32,
            [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_void_p)],
            instance=self.instance,
        )
        count = ctypes.c_uint32(0)
        res = int(fn_enum(ctypes.c_void_p(self.instance), ctypes.byref(count), None))
        if res < 0:
            raise VulkanError('vkEnumeratePhysicalDevices', res)
        if count.value == 0:
            self.physical_devices = []
            return []

        raw_handles = (ctypes.c_void_p * count.value)()
        res = int(fn_enum(ctypes.c_void_p(self.instance), ctypes.byref(count), raw_handles))
        if res < 0:
            raise VulkanError('vkEnumeratePhysicalDevices', res)

        devices: list[VulkanPhysicalDevice] = []
        for idx in range(count.value):
            dev_ptr = int(raw_handles[idx] or 0)
            if dev_ptr:
                devices.append(self._inspect_physical_device(dev_ptr, idx))
        self.physical_devices = devices
        return list(devices)

    def pick_physical_device(
        self,
        *,
        preferred_name: str | None = None,
        require_graphics: bool = True,
        allow_cpu: bool = True,
    ) -> VulkanPhysicalDevice:
        devices = self.physical_devices if self.physical_devices else self.enumerate_physical_devices()
        ranked = rank_physical_devices(
            devices,
            preferred_name=preferred_name,
            require_graphics=require_graphics,
            allow_cpu=allow_cpu,
        )
        if not ranked:
            raise RuntimeError(
                f'No suitable Vulkan physical device found '
                f'(enumerated={len(devices)}, require_graphics={require_graphics}, allow_cpu={allow_cpu})'
            )
        self.selected_device = ranked[0]
        return self.selected_device

    def initialize(
        self,
        *,
        preferred_name: str | None = None,
        require_graphics: bool = True,
        allow_cpu: bool = True,
    ) -> VulkanPhysicalDevice:
        self.create_instance()
        self.enumerate_physical_devices()
        return self.pick_physical_device(
            preferred_name=preferred_name,
            require_graphics=require_graphics,
            allow_cpu=allow_cpu,
        )

    def summary(self) -> dict[str, object]:
        return {
            'libraryPath': self.library_path,
            'instance': hex(self.instance) if self.instance else None,
            'negotiatedApiVersion': vk_format_api_version(self.negotiated_api_version),
            'physicalDeviceCount': len(self.physical_devices),
            'physicalDevices': [d.to_dict() for d in self.physical_devices],
            'selectedDevice': self.selected_device.to_dict() if self.selected_device else None,
        }

    def close(self) -> None:
        if not self.instance:
            return
        inst = self.instance
        self.instance = 0
        self.physical_devices = []
        self.selected_device = None
        fn_destroy = self._resolve(
            'vkDestroyInstance',
            None,
            [ctypes.c_void_p, ctypes.c_void_p],
            instance=inst,
            required=False,
        )
        if fn_destroy is not None:
            fn_destroy(ctypes.c_void_p(inst), None)

    destroy_instance = close

    def __enter__(self) -> VulkanBridge:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass


def main() -> int:
    with VulkanBridge() as bridge:
        bridge.initialize()
        print(json.dumps(bridge.summary(), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
