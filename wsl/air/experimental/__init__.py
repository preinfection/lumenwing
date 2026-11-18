"""AIR (`.metallib` / Apple LLVM bitcode) -> Vulkan SPIR-V translation package."""
from __future__ import annotations

from .parser import (
    AIRBasicBlock,
    AIREntryPoint,
    AIRFunction,
    AIRInputBinding,
    AIRInstruction,
    AIRModule,
    AIROutputBinding,
    CompressedAIRBitcodeError,
    MetallibArchive,
    MetallibEntry,
    assemble_air_bitcode,
    build_metallib,
    parse_air_module,
    parse_metallib,
)
from .spirv_emitter import (
    SPIRVModule,
    validate_spirv_bytes,
)
from .translate import (
    DescriptorBindingSpec,
    TranslatedShader,
    UnsupportedAIRFeatureError,
    translate_air_module,
    translate_air_to_spirv,
)

__all__ = [
    'AIRBasicBlock',
    'AIREntryPoint',
    'AIRFunction',
    'AIRInputBinding',
    'AIRInstruction',
    'AIRModule',
    'AIROutputBinding',
    'CompressedAIRBitcodeError',
    'DescriptorBindingSpec',
    'MetallibArchive',
    'MetallibEntry',
    'SPIRVModule',
    'TranslatedShader',
    'UnsupportedAIRFeatureError',
    'assemble_air_bitcode',
    'build_metallib',
    'parse_air_module',
    'parse_metallib',
    'translate_air_module',
    'translate_air_to_spirv',
    'validate_spirv_bytes',
]
