#!/usr/bin/env python3
"""Unit and ABI symbol-coverage tests for `wsl/gap-stubs/libswiftCore` (Part A)."""
from __future__ import annotations

import ctypes
from pathlib import Path
import subprocess
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
STUB_DIR = REPO_ROOT / 'wsl' / 'gap-stubs' / 'libswiftCore'
SO_PATH = STUB_DIR / 'libswiftCore_additions.so'


# Authoritative 145 missing `libswiftCore.dylib` symbols extracted from Xcode 27.2
# Mach-O binaries (`llvm-nm-18 -m -u` + `MacOSX27.2.sdk/usr/lib/swift/libswiftCore.tbd`)
# minus Darling's `/usr/local/libexec/darling/usr/lib/swift/libswiftCore.dylib` exports.
EXPECTED_XCODE_MISSING_LIBSWIFTCORE_SYMBOLS: tuple[str, ...] = (
    '_OBJC_CLASS_$_SwiftNativeNSObject',
    '_OBJC_METACLASS_$_SwiftNativeNSObject',
    '__swiftImmortalRefCount',
    '__swift_willThrowTypedImpl',
    '_$s8Durations15InstantProtocolPTl',
    '_$sSS27unsafeUninitializedCapacity20initializingUTF8WithSSSi_SiSrys5UInt8VGKXEtKcfC',
    '_$sSS9codingKeys06CodingB0_pvg',
    '_$sSYss22CodingKeyRepresentableRzSS8RawValueSYRtzrlE06codingB0s0aB0_pvg',
    '_$sSYss22CodingKeyRepresentableRzSS8RawValueSYRtzrlE06codingB0xSgqd___tcs0aB0Rd__lufC',
    '_$sSa034_makeUniqueAndReserveCapacityIfNotB0yyFyXl_Ts5',
    '_$sSa16_createNewBuffer14bufferIsUnique15minimumCapacity13growForAppendySb_SiSbtFyXl_Ts5',
    '_$sSa37_appendElementAssumeUniqueAndCapacity_03newB0ySi_xntFyXl_Ts5',
    '_$sSdySdSgSscfC',
    '_$sSo19_SwiftStdlibVersionasE7currentABvgZ',
    '_$ss042_stdlib_isOSVersionAtLeastOrVariantVersiondE0yBi1_Bw_BwBwBwBwBwtF',
    '_$ss10AnyKeyPathC16debugDescriptionSSvg',
    '_$ss12StaticBigIntVMn',
    '_$ss12StaticBigIntVs35_ExpressibleByBuiltinIntegerLiteralsWP',
    '_$ss12_ArrayBufferV13_copyContents12initializings16IndexingIteratorVyAByxGG_SitSryxG_tFyXl_Ts5',
    '_$ss12_ArrayBufferV19_getElementSlowPathyyXlSiFyXl_Ts5',
    '_$ss12_ArrayBufferV20_consumeAndCreateNew14bufferIsUnique15minimumCapacity13growForAppendAByxGSb_SiSbtFyXl_Ts5',
    '_$ss15ContiguousArrayV034_makeUniqueAndReserveCapacityIfNotD0yyFyXl_Ts5',
    '_$ss15ContiguousArrayV12_endMutationyyFyXl_Ts5',
    '_$ss15ContiguousArrayV15reserveCapacityyySiFyXl_Ts5',
    '_$ss15ContiguousArrayV20_reserveCapacityImpl07minimumD013growForAppendySi_SbtFyXl_Ts5',
    '_$ss15ContiguousArrayV36_reserveCapacityAssumingUniqueBuffer8oldCountySi_tFyXl_Ts5',
    '_$ss15ContiguousArrayV37_appendElementAssumeUniqueAndCapacity_03newD0ySi_xntFyXl_Ts5',
    '_$ss15InstantProtocolMp',
    '_$ss15InstantProtocolP8DurationAB_s0cB0Tn',
    '_$ss15InstantProtocolP8advanced2byx8DurationQz_tFTj',
    '_$ss15InstantProtocolP8advanced2byx8DurationQz_tFTq',
    '_$ss15InstantProtocolP8duration2to8DurationQzx_tFTj',
    '_$ss15InstantProtocolP8duration2to8DurationQzx_tFTq',
    '_$ss15InstantProtocolPSHTb',
    '_$ss15InstantProtocolPSLTb',
    '_$ss15__VaListBuilderC14deallocStorage9wordCount7storageySi_SpySiGtF',
    '_$ss16_mangledTypeNameySSSgypXpF',
    '_$ss18EnumeratedSequenceVyxGSksSkRzrlMc',
    '_$ss20__StaticArrayStorageCN',
    '_$ss22CodingKeyRepresentableMp',
    '_$ss22CodingKeyRepresentableP06codingB0s0aB0_pvgTq',
    '_$ss22CodingKeyRepresentableP06codingB0xSgqd___tcs0aB0Rd__lufCTq',
    '_$ss22_ContiguousArrayBufferV20_consumeAndCreateNew14bufferIsUnique15minimumCapacity13growForAppendAByxGSb_SiSbtFyXl_Ts5',
    '_$ss24UnkeyedDecodingContainerP15decodeIfPresentys6Int128VSgAEmKFTq',
    '_$ss24UnkeyedDecodingContainerP15decodeIfPresentys7UInt128VSgAEmKFTq',
    '_$ss24UnkeyedDecodingContainerP6decodeys6Int128VAEmKFTq',
    '_$ss24UnkeyedDecodingContainerP6decodeys7UInt128VAEmKFTq',
    '_$ss24UnkeyedDecodingContainerPsE15decodeIfPresentys6Int128VSgAEmKF',
    '_$ss24UnkeyedDecodingContainerPsE15decodeIfPresentys7UInt128VSgAEmKF',
    '_$ss24UnkeyedDecodingContainerPsE6decodeys6Int128VAEmKF',
    '_$ss24UnkeyedDecodingContainerPsE6decodeys7UInt128VAEmKF',
    '_$ss24UnkeyedEncodingContainerP6encode10contentsOfyqd___tKSTRd__s6Int128V7ElementRtd__lFTq',
    '_$ss24UnkeyedEncodingContainerP6encode10contentsOfyqd___tKSTRd__s7UInt128V7ElementRtd__lFTq',
    '_$ss24UnkeyedEncodingContainerP6encodeyys6Int128VKFTq',
    '_$ss24UnkeyedEncodingContainerP6encodeyys7UInt128VKFTq',
    '_$ss24UnkeyedEncodingContainerPsE6encode10contentsOfyqd___tKSTRd__s6Int128V7ElementRtd__lF',
    '_$ss24UnkeyedEncodingContainerPsE6encode10contentsOfyqd___tKSTRd__s7UInt128V7ElementRtd__lF',
    '_$ss24UnkeyedEncodingContainerPsE6encodeyys6Int128VKF',
    '_$ss24UnkeyedEncodingContainerPsE6encodeyys7UInt128VKF',
    '_$ss28SingleValueDecodingContainerP6decodeys6Int128VAEmKFTq',
    '_$ss28SingleValueDecodingContainerP6decodeys7UInt128VAEmKFTq',
    '_$ss28SingleValueDecodingContainerPsE6decodeys6Int128VAEmKF',
    '_$ss28SingleValueDecodingContainerPsE6decodeys7UInt128VAEmKF',
    '_$ss28SingleValueEncodingContainerP6encodeyys6Int128VKFTq',
    '_$ss28SingleValueEncodingContainerP6encodeyys7UInt128VKFTq',
    '_$ss28SingleValueEncodingContainerPsE6encodeyys6Int128VKF',
    '_$ss28SingleValueEncodingContainerPsE6encodeyys7UInt128VKF',
    '_$ss30KeyedDecodingContainerProtocolP15decodeIfPresent_6forKeys6Int128VSgAFm_0I0QztKFTq',
    '_$ss30KeyedDecodingContainerProtocolP15decodeIfPresent_6forKeys7UInt128VSgAFm_0I0QztKFTq',
    '_$ss30KeyedDecodingContainerProtocolP6decode_6forKeys6Int128VAFm_0G0QztKFTq',
    '_$ss30KeyedDecodingContainerProtocolP6decode_6forKeys7UInt128VAFm_0G0QztKFTq',
    '_$ss30KeyedDecodingContainerProtocolPsE15decodeIfPresent_6forKeys6Int128VSgAFm_0I0QztKF',
    '_$ss30KeyedDecodingContainerProtocolPsE15decodeIfPresent_6forKeys7UInt128VSgAFm_0I0QztKF',
    '_$ss30KeyedDecodingContainerProtocolPsE6decode_6forKeys6Int128VAFm_0G0QztKF',
    '_$ss30KeyedDecodingContainerProtocolPsE6decode_6forKeys7UInt128VAFm_0G0QztKF',
    '_$ss30KeyedEncodingContainerProtocolP15encodeIfPresent_6forKeyys6Int128VSg_0I0QztKFTq',
    '_$ss30KeyedEncodingContainerProtocolP15encodeIfPresent_6forKeyys7UInt128VSg_0I0QztKFTq',
    '_$ss30KeyedEncodingContainerProtocolP6encode_6forKeyys6Int128V_0G0QztKFTq',
    '_$ss30KeyedEncodingContainerProtocolP6encode_6forKeyys7UInt128V_0G0QztKFTq',
    '_$ss30KeyedEncodingContainerProtocolPsE15encodeIfPresent_6forKeyys6Int128VSg_0I0QztKF',
    '_$ss30KeyedEncodingContainerProtocolPsE15encodeIfPresent_6forKeyys7UInt128VSg_0I0QztKF',
    '_$ss30KeyedEncodingContainerProtocolPsE6encode_6forKeyys6Int128V_0G0QztKF',
    '_$ss30KeyedEncodingContainerProtocolPsE6encode_6forKeyys7UInt128V_0G0QztKF',
    '_$ss31_diagnoseUnavailableCodeReacheds5NeverOyF',
    '_$ss33_ExpressibleByBuiltinFloatLiteralP08_builtindE0xBf64__tcfCTj',
    '_$ss5NeverOSEsWP',
    '_$ss5NeverOSesWP',
    '_$ss6Int128VSEsWP',
    '_$ss7Float16VMn',
    '_$ss7Float16VN',
    '_$ss7Float16VSBsMc',
    '_$ss7UInt128VSEsWP',
    '_$ss8DurationV10componentss5Int64V7seconds_AE11attosecondstvg',
    '_$ss8DurationV11descriptionSSvg',
    '_$ss8DurationV12millisecondsyABSdFZ',
    '_$ss8DurationV16secondsComponent011attosecondsC0ABs5Int64V_AFtcfC',
    '_$ss8DurationV1doiyA2B_xtSzRzlFZ',
    '_$ss8DurationV1doiySdAB_ABtFZ',
    '_$ss8DurationV1loiySbAB_ABtFZ',
    '_$ss8DurationV1moiyA2B_SdtFZ',
    '_$ss8DurationV1moiyA2B_xtSzRzlFZ',
    '_$ss8DurationV1poiyA2B_ABtFZ',
    '_$ss8DurationV1soiyA2B_ABtFZ',
    '_$ss8DurationV2eeoiySbAB_ABtFZ',
    '_$ss8DurationV2seoiyyABz_ABtFZ',
    '_$ss8DurationV4hash4intoys6HasherVz_tF',
    '_$ss8DurationV4zeroABvgZ',
    '_$ss8DurationV7secondsyABSdFZ',
    '_$ss8DurationVMn',
    '_$ss8DurationVN',
    '_$ss8DurationVs0A8ProtocolsWP',
    '_swift_allocateMetadataPack',
    '_swift_allocateWitnessTablePack',
    '_swift_conformsToProtocol2',
    '_swift_coroFrameAlloc',
    '_swift_cvw_allocateGenericValueMetadataWithLayoutString',
    '_swift_cvw_assignWithCopy',
    '_swift_cvw_assignWithTake',
    '_swift_cvw_destroy',
    '_swift_cvw_enumFn_getEnumTag',
    '_swift_cvw_initEnumMetadataMultiPayloadWithLayoutString',
    '_swift_cvw_initEnumMetadataSingleCaseWithLayoutString',
    '_swift_cvw_initEnumMetadataSinglePayloadWithLayoutString',
    '_swift_cvw_initStructMetadataWithLayoutString',
    '_swift_cvw_initWithCopy',
    '_swift_cvw_initWithTake',
    '_swift_cvw_initializeBufferWithCopyOfBuffer',
    '_swift_cvw_instantiateLayoutString',
    '_swift_cvw_multiPayloadEnumGeneric_destructiveInjectEnumTag',
    '_swift_cvw_multiPayloadEnumGeneric_getEnumTag',
    '_swift_cvw_singlePayloadEnumGeneric_destructiveInjectEnumTag',
    '_swift_cvw_singlePayloadEnumGeneric_getEnumTag',
    '_swift_getExtendedExistentialTypeMetadata',
    '_swift_getExtendedExistentialTypeMetadata_unique',
    '_swift_getExtendedFunctionTypeMetadata',
    '_swift_getFixedArrayTypeMetadata',
    '_swift_getOpaqueTypeConformance2',
    '_swift_getOpaqueTypeMetadata2',
    '_swift_getTypeByMangledNameInContext2',
    '_swift_getTypeByMangledNameInContextInMetadataState2',
    '_swift_isClassOrObjCExistentialType',
    '_swift_isUniquelyReferenced',
    '_swift_isUniquelyReferenced_nonNull',
    '_swift_isUniquelyReferenced_nonNull_bridgeObject',
    '_swift_runtimeSupportsNoncopyableTypes',
    '_swift_stdlib_bridgeErrorToNSError',
    '_swift_stdlib_immortalize',
    '_swift_stdlib_reportUnimplementedInitializer',
    '_swift_stdlib_strtod_clocale',
    '_swift_stdlib_strtof_clocale',
)


class _SwiftDuration(ctypes.Structure):
    _fields_ = [('low', ctypes.c_uint64), ('high', ctypes.c_int64)]


class _SwiftDurationComponents(ctypes.Structure):
    _fields_ = [('seconds', ctypes.c_int64), ('attoseconds', ctypes.c_int64)]


class TestLibSwiftCoreAdditions(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        proc = subprocess.run(['make', 'test'], cwd=STUB_DIR, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f'make test failed:\n{proc.stdout}\n{proc.stderr}')
        cls.lib = ctypes.CDLL(str(SO_PATH))

    def test_all_145_xcode_missing_symbols_resolve_via_dlsym(self) -> None:
        missing: list[str] = []
        for sym in EXPECTED_XCODE_MISSING_LIBSWIFTCORE_SYMBOLS:
            try:
                addr = ctypes.cast(getattr(self.lib, sym), ctypes.c_void_p).value
                if not addr:
                    missing.append(sym)
            except AttributeError:
                missing.append(sym)
        self.assertEqual(missing, [], f'Unresolved symbols: {missing}')

    def test_duration_and_numerics_via_mangled_symbols(self) -> None:
        fn_secs = getattr(self.lib, '_$ss8DurationV7secondsyABSdFZ')
        fn_secs.argtypes = [ctypes.c_double]
        fn_secs.restype = _SwiftDuration

        fn_comp = getattr(self.lib, '_$ss8DurationV10componentss5Int64V7seconds_AE11attosecondstvg')
        fn_comp.argtypes = [_SwiftDuration]
        fn_comp.restype = _SwiftDurationComponents

        dur = fn_secs(4.25)
        comp = fn_comp(dur)
        self.assertEqual(comp.seconds, 4)
        self.assertEqual(comp.attoseconds, 250_000_000_000_000_000)

        fn_f16_from = self.lib.sc_float16_from_float32
        fn_f16_from.argtypes = [ctypes.c_float]
        fn_f16_from.restype = ctypes.c_uint16
        fn_f16_to = self.lib.sc_float16_to_float32
        fn_f16_to.argtypes = [ctypes.c_uint16]
        fn_f16_to.restype = ctypes.c_float

        bits = fn_f16_from(-1.5)
        self.assertEqual(bits, 0xBE00)
        self.assertAlmostEqual(fn_f16_to(bits), -1.5, places=6)

    def test_stdlib_version_and_os_availability(self) -> None:
        fn_ver = getattr(self.lib, '_$sSo19_SwiftStdlibVersionasE7currentABvgZ')
        fn_ver.argtypes = []
        fn_ver.restype = ctypes.c_uint32
        self.assertEqual(fn_ver(), 0x00060400)

        fn_os = getattr(self.lib, '_$ss042_stdlib_isOSVersionAtLeastOrVariantVersiondE0yBi1_Bw_BwBwBwBwBwtF')
        fn_os.argtypes = [ctypes.c_size_t] * 6
        fn_os.restype = ctypes.c_bool
        self.assertTrue(fn_os(15, 0, 0, 0, 0, 0))
        self.assertTrue(fn_os(27, 2, 0, 0, 0, 0))
        self.assertFalse(fn_os(27, 3, 0, 0, 0, 0))


if __name__ == '__main__':
    unittest.main(verbosity=2)
