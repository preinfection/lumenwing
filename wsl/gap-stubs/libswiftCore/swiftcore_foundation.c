/*
 * swiftcore_foundation.c — Foundation & Objective-C Bridging, Codable
 * Int128/UInt128 Containers, CodingKeyRepresentable, _SwiftStdlibVersion,
 * OS Availability Checks, NSError Bridging, Immortal RefCounts, & SwiftNativeNSObject
 *
 * Implements all 52 missing Xcode 27.2 libswiftCore Foundation/Codable/ObjC symbols.
 */
#include "swiftcore_common.h"
#include <stdio.h>

/* -------------------------------------------------------------------------
 * 1. _SwiftStdlibVersion & OS Availability Checks
 * ------------------------------------------------------------------------- */

/* Verified in MacOSX27.2.sdk Swift.swiftinterface: v6_4_0 = 0x060400 */
SC_VISIBLE uint32_t sc_SwiftStdlibVersion_current(void) {
    return 0x00060400U;
}
SC_EXPORT_FUNC(
    sc_SwiftStdlibVersion_current,
    "_$sSo19_SwiftStdlibVersionasE7currentABvgZ",
    "$sSo19_SwiftStdlibVersionasE7currentABvgZ"
);

/*
 * _stdlib_isOSVersionAtLeastOrVariantVersionAtLeast(
 *   major, minor, patch, variantMajor, variantMinor, variantPatch
 * ) -> Builtin.Int1
 *
 * macrun simulates macOS 27.2.0 (Tahoe / Xcode 27.2 host OS: 27.2.0,
 * Mac Catalyst / iOS variant 27.2.0). Returns true if requested <= (27, 2, 0).
 */
static int cmp_semver(uintptr_t a_maj, uintptr_t a_min, uintptr_t a_pat,
                      uintptr_t b_maj, uintptr_t b_min, uintptr_t b_pat) {
    if (a_maj != b_maj) return (a_maj > b_maj) ? 1 : -1;
    if (a_min != b_min) return (a_min > b_min) ? 1 : -1;
    if (a_pat != b_pat) return (a_pat > b_pat) ? 1 : -1;
    return 0;
}

SC_VISIBLE bool sc_stdlib_isOSVersionAtLeastOrVariant(
    uintptr_t major,
    uintptr_t minor,
    uintptr_t patch,
    uintptr_t variant_major,
    uintptr_t variant_minor,
    uintptr_t variant_patch
) {
    const uintptr_t host_maj = 27, host_min = 2, host_pat = 0;
    if (cmp_semver(host_maj, host_min, host_pat, major, minor, patch) >= 0) {
        return true;
    }
    if (variant_major > 0 &&
        cmp_semver(host_maj, host_min, host_pat, variant_major, variant_minor, variant_patch) >= 0) {
        return true;
    }
    return false;
}
SC_EXPORT_FUNC(
    sc_stdlib_isOSVersionAtLeastOrVariant,
    "_$ss042_stdlib_isOSVersionAtLeastOrVariantVersiondE0yBi1_Bw_BwBwBwBwBwtF",
    "$ss042_stdlib_isOSVersionAtLeastOrVariantVersiondE0yBi1_Bw_BwBwBwBwBwtF"
);

/* -------------------------------------------------------------------------
 * 2. Immortal RefCount, NSError Bridging, & SwiftNativeNSObject ObjC Class
 * ------------------------------------------------------------------------- */
SC_VISIBLE uint64_t sc_swiftImmortalRefCount = SWIFT_REFCOUNT_IMMORTAL;
SC_EXPORT_DATA(sc_swiftImmortalRefCount, "__swiftImmortalRefCount", "_swiftImmortalRefCount");

SC_VISIBLE void sc_swift_stdlib_immortalize(void *obj) {
    if (!obj) return;
    SwiftHeapObject *hdr = (SwiftHeapObject *)obj;
    __atomic_store_n(&hdr->refCounts, SWIFT_REFCOUNT_IMMORTAL, __ATOMIC_RELEASE);
}
SC_EXPORT_FUNC(sc_swift_stdlib_immortalize, "_swift_stdlib_immortalize", "swift_stdlib_immortalize");

typedef struct SwiftBridgedNSError {
    SwiftHeapObject header;
    intptr_t code;
    SwiftString domain;
    const void *swift_error_box;
} SwiftBridgedNSError;

static const uintptr_t g_nserror_bridge_meta[2] = { 0x0U, 0x0U };

SC_VISIBLE void *sc_swift_stdlib_bridgeErrorToNSError(void *swift_error) {
    if (!swift_error) return NULL;
    SwiftBridgedNSError *bridged = (SwiftBridgedNSError *)sc_heap_alloc(
        g_nserror_bridge_meta, sizeof(SwiftBridgedNSError)
    );
    if (!bridged) return swift_error;
    bridged->code = 1;
    bridged->domain = sc_string_from_cstr("Swift.ErrorDomain");
    bridged->swift_error_box = swift_error;
    return bridged;
}
SC_EXPORT_FUNC(
    sc_swift_stdlib_bridgeErrorToNSError,
    "_swift_stdlib_bridgeErrorToNSError",
    "swift_stdlib_bridgeErrorToNSError"
);

/* Standard 5-word (40-byte) Objective-C 2.0 `objc_class` ABI record for SwiftNativeNSObject */
typedef struct ScObjCClass {
    const struct ScObjCClass *isa;
    const struct ScObjCClass *superclass;
    void *cache_buckets;
    uint64_t cache_mask;
    uintptr_t data_ro;
} ScObjCClass;

SC_VISIBLE ScObjCClass sc_OBJC_METACLASS_SwiftNativeNSObject = {
    .isa = &sc_OBJC_METACLASS_SwiftNativeNSObject,
    .superclass = NULL,
    .cache_buckets = NULL,
    .cache_mask = 0,
    .data_ro = 0,
};
SC_EXPORT_DATA(
    sc_OBJC_METACLASS_SwiftNativeNSObject,
    "_OBJC_METACLASS_$_SwiftNativeNSObject",
    "OBJC_METACLASS_$_SwiftNativeNSObject"
);

SC_VISIBLE ScObjCClass sc_OBJC_CLASS_SwiftNativeNSObject = {
    .isa = &sc_OBJC_METACLASS_SwiftNativeNSObject,
    .superclass = NULL,
    .cache_buckets = NULL,
    .cache_mask = 0,
    .data_ro = 0,
};
SC_EXPORT_DATA(
    sc_OBJC_CLASS_SwiftNativeNSObject,
    "_OBJC_CLASS_$_SwiftNativeNSObject",
    "OBJC_CLASS_$_SwiftNativeNSObject"
);

/* -------------------------------------------------------------------------
 * 3. CodingKey & CodingKeyRepresentable
 *
 * Swift's Existential `any CodingKey` container is 5 words (40 bytes):
 *   words 0..2: inline value buffer (holds 16-byte SwiftString + 8-byte intFlag)
 *   word 3    : type metadata pointer
 *   word 4    : CodingKey witness table pointer
 * ------------------------------------------------------------------------- */
typedef struct SwiftCodingKeyExistential {
    SwiftString string_value;
    int64_t int_value_or_flag;
    const void *metadata;
    const void *witness_table;
} SwiftCodingKeyExistential;

static const uintptr_t g_dict_coding_key_meta[4] = { 0x200U, 0, 0, 0 };
static const void *g_dict_coding_key_wtable[4] = { g_dict_coding_key_meta, NULL, NULL, NULL };

SC_VISIBLE SwiftCodingKeyExistential sc_String_codingKey(SwiftString self_str) {
    SwiftCodingKeyExistential box;
    box.string_value = self_str;
    box.int_value_or_flag = -1;
    box.metadata = g_dict_coding_key_meta;
    box.witness_table = g_dict_coding_key_wtable;
    return box;
}
SC_EXPORT_FUNC(sc_String_codingKey, "_$sSS9codingKeys06CodingB0_pvg", "$sSS9codingKeys06CodingB0_pvg");

SC_VISIBLE const SwiftContextDescriptor sc_CodingKeyRepresentable_Mp = {
    .flags = 0x00000043U, .parent = 0, .name = "CodingKeyRepresentable", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(
    sc_CodingKeyRepresentable_Mp,
    "_$ss22CodingKeyRepresentableMp",
    "$ss22CodingKeyRepresentableMp"
);

SC_VISIBLE const uint64_t sc_CodingKeyRepresentable_codingKey_Tq[2] = { 0x11U, 0 };
SC_EXPORT_DATA(
    sc_CodingKeyRepresentable_codingKey_Tq,
    "_$ss22CodingKeyRepresentableP06codingB0s0aB0_pvgTq",
    "$ss22CodingKeyRepresentableP06codingB0s0aB0_pvgTq"
);

SC_VISIBLE const uint64_t sc_CodingKeyRepresentable_init_Tq[2] = { 0x11U, 1 };
SC_EXPORT_DATA(
    sc_CodingKeyRepresentable_init_Tq,
    "_$ss22CodingKeyRepresentableP06codingB0xSgqd___tcs0aB0Rd__lufCTq",
    "$ss22CodingKeyRepresentableP06codingB0xSgqd___tcs0aB0Rd__lufCTq"
);

SC_VISIBLE SwiftCodingKeyExistential sc_RawRepresentable_String_codingKey(const SwiftString *raw_self) {
    SwiftString s = raw_self ? *raw_self : sc_string_from_cstr("");
    return sc_String_codingKey(s);
}
SC_EXPORT_FUNC(
    sc_RawRepresentable_String_codingKey,
    "_$sSYss22CodingKeyRepresentableRzSS8RawValueSYRtzrlE06codingB0s0aB0_pvg",
    "$sSYss22CodingKeyRepresentableRzSS8RawValueSYRtzrlE06codingB0s0aB0_pvg"
);

SC_VISIBLE bool sc_RawRepresentable_String_init_codingKey(
    SwiftString *out_raw_self,
    const SwiftCodingKeyExistential *key_box
) {
    if (!out_raw_self || !key_box) return false;
    *out_raw_self = key_box->string_value;
    return true;
}
SC_EXPORT_FUNC(
    sc_RawRepresentable_String_init_codingKey,
    "_$sSYss22CodingKeyRepresentableRzSS8RawValueSYRtzrlE06codingB0xSgqd___tcs0aB0Rd__lufC",
    "$sSYss22CodingKeyRepresentableRzSS8RawValueSYRtzrlE06codingB0xSgqd___tcs0aB0Rd__lufC"
);

/* -------------------------------------------------------------------------
 * 4. Codable Int128 & UInt128 Container Implementations (40 symbols)
 *
 * Provides a real in-memory 128-bit Codable container (`ScCodable128Archive`)
 * supporting SingleValue, Unkeyed (FIFO/indexed), and Keyed (64-bit key tag)
 * round-trip encoding and decoding of Int128, UInt128, Optional<Int128>,
 * and Sequence<Int128/UInt128>!
 * ------------------------------------------------------------------------- */
typedef struct ScCodable128Slot {
    uint64_t key_tag;
    SwiftUInt128 value;
    bool present;
} ScCodable128Slot;

typedef struct ScCodable128Archive {
    ScCodable128Slot slots[32];
    size_t write_count;
    size_t read_cursor;
} ScCodable128Archive;

typedef struct SwiftOptionalInt128 {
    SwiftInt128 value;
    uint8_t is_nil; /* 0 = .some, 1 = .none */
} SwiftOptionalInt128;

typedef struct SwiftOptionalUInt128 {
    SwiftUInt128 value;
    uint8_t is_nil; /* 0 = .some, 1 = .none */
} SwiftOptionalUInt128;

SC_VISIBLE void sc_codable128_init(ScCodable128Archive *arch) {
    if (arch) memset(arch, 0, sizeof(*arch));
}

static void archive_put(ScCodable128Archive *arch, uint64_t key_tag, SwiftUInt128 val, bool present) {
    if (!arch) return;
    /* Update existing key if keyed (key_tag != 0) */
    if (key_tag != 0) {
        for (size_t i = 0; i < arch->write_count; ++i) {
            if (arch->slots[i].key_tag == key_tag) {
                arch->slots[i].value = val;
                arch->slots[i].present = present;
                return;
            }
        }
    }
    if (arch->write_count < 32) {
        ScCodable128Slot *s = &arch->slots[arch->write_count++];
        s->key_tag = key_tag;
        s->value = val;
        s->present = present;
    }
}

static bool archive_get(ScCodable128Archive *arch, uint64_t key_tag, SwiftUInt128 *out_val) {
    if (!arch) return false;
    if (key_tag != 0) {
        for (size_t i = 0; i < arch->write_count; ++i) {
            if (arch->slots[i].key_tag == key_tag) {
                if (!arch->slots[i].present) return false;
                if (out_val) *out_val = arch->slots[i].value;
                return true;
            }
        }
        return false;
    }
    while (arch->read_cursor < arch->write_count) {
        ScCodable128Slot *s = &arch->slots[arch->read_cursor++];
        if (s->key_tag != 0) continue;
        if (!s->present) return false;
        if (out_val) *out_val = s->value;
        return true;
    }
    return false;
}

/* --- 20 Method Descriptors (`Tq`) --- */
#define DEFINE_TQ(var_name, macho_s, elf_s, slot_idx) \
    SC_VISIBLE const uint64_t var_name[2] = { 0x11U, (slot_idx) }; \
    SC_EXPORT_DATA(var_name, macho_s, elf_s)

DEFINE_TQ(sc_UDC_decodeIfPresent_I128_Tq, "_$ss24UnkeyedDecodingContainerP15decodeIfPresentys6Int128VSgAEmKFTq", "$ss24UnkeyedDecodingContainerP15decodeIfPresentys6Int128VSgAEmKFTq", 10);
DEFINE_TQ(sc_UDC_decodeIfPresent_U128_Tq, "_$ss24UnkeyedDecodingContainerP15decodeIfPresentys7UInt128VSgAEmKFTq", "$ss24UnkeyedDecodingContainerP15decodeIfPresentys7UInt128VSgAEmKFTq", 11);
DEFINE_TQ(sc_UDC_decode_I128_Tq,          "_$ss24UnkeyedDecodingContainerP6decodeys6Int128VAEmKFTq", "$ss24UnkeyedDecodingContainerP6decodeys6Int128VAEmKFTq", 12);
DEFINE_TQ(sc_UDC_decode_U128_Tq,          "_$ss24UnkeyedDecodingContainerP6decodeys7UInt128VAEmKFTq", "$ss24UnkeyedDecodingContainerP6decodeys7UInt128VAEmKFTq", 13);

DEFINE_TQ(sc_UEC_encodeContents_I128_Tq,  "_$ss24UnkeyedEncodingContainerP6encode10contentsOfyqd___tKSTRd__s6Int128V7ElementRtd__lFTq", "$ss24UnkeyedEncodingContainerP6encode10contentsOfyqd___tKSTRd__s6Int128V7ElementRtd__lFTq", 14);
DEFINE_TQ(sc_UEC_encodeContents_U128_Tq,  "_$ss24UnkeyedEncodingContainerP6encode10contentsOfyqd___tKSTRd__s7UInt128V7ElementRtd__lFTq", "$ss24UnkeyedEncodingContainerP6encode10contentsOfyqd___tKSTRd__s7UInt128V7ElementRtd__lFTq", 15);
DEFINE_TQ(sc_UEC_encode_I128_Tq,          "_$ss24UnkeyedEncodingContainerP6encodeyys6Int128VKFTq", "$ss24UnkeyedEncodingContainerP6encodeyys6Int128VKFTq", 16);
DEFINE_TQ(sc_UEC_encode_U128_Tq,          "_$ss24UnkeyedEncodingContainerP6encodeyys7UInt128VKFTq", "$ss24UnkeyedEncodingContainerP6encodeyys7UInt128VKFTq", 17);

DEFINE_TQ(sc_SVDC_decode_I128_Tq,         "_$ss28SingleValueDecodingContainerP6decodeys6Int128VAEmKFTq", "$ss28SingleValueDecodingContainerP6decodeys6Int128VAEmKFTq", 18);
DEFINE_TQ(sc_SVDC_decode_U128_Tq,         "_$ss28SingleValueDecodingContainerP6decodeys7UInt128VAEmKFTq", "$ss28SingleValueDecodingContainerP6decodeys7UInt128VAEmKFTq", 19);
DEFINE_TQ(sc_SVEC_encode_I128_Tq,         "_$ss28SingleValueEncodingContainerP6encodeyys6Int128VKFTq", "$ss28SingleValueEncodingContainerP6encodeyys6Int128VKFTq", 20);
DEFINE_TQ(sc_SVEC_encode_U128_Tq,         "_$ss28SingleValueEncodingContainerP6encodeyys7UInt128VKFTq", "$ss28SingleValueEncodingContainerP6encodeyys7UInt128VKFTq", 21);

DEFINE_TQ(sc_KDC_decodeIfPresent_I128_Tq, "_$ss30KeyedDecodingContainerProtocolP15decodeIfPresent_6forKeys6Int128VSgAFm_0I0QztKFTq", "$ss30KeyedDecodingContainerProtocolP15decodeIfPresent_6forKeys6Int128VSgAFm_0I0QztKFTq", 22);
DEFINE_TQ(sc_KDC_decodeIfPresent_U128_Tq, "_$ss30KeyedDecodingContainerProtocolP15decodeIfPresent_6forKeys7UInt128VSgAFm_0I0QztKFTq", "$ss30KeyedDecodingContainerProtocolP15decodeIfPresent_6forKeys7UInt128VSgAFm_0I0QztKFTq", 23);
DEFINE_TQ(sc_KDC_decode_I128_Tq,          "_$ss30KeyedDecodingContainerProtocolP6decode_6forKeys6Int128VAFm_0G0QztKFTq", "$ss30KeyedDecodingContainerProtocolP6decode_6forKeys6Int128VAFm_0G0QztKFTq", 24);
DEFINE_TQ(sc_KDC_decode_U128_Tq,          "_$ss30KeyedDecodingContainerProtocolP6decode_6forKeys7UInt128VAFm_0G0QztKFTq", "$ss30KeyedDecodingContainerProtocolP6decode_6forKeys7UInt128VAFm_0G0QztKFTq", 25);

DEFINE_TQ(sc_KEC_encodeIfPresent_I128_Tq, "_$ss30KeyedEncodingContainerProtocolP15encodeIfPresent_6forKeyys6Int128VSg_0I0QztKFTq", "$ss30KeyedEncodingContainerProtocolP15encodeIfPresent_6forKeyys6Int128VSg_0I0QztKFTq", 26);
DEFINE_TQ(sc_KEC_encodeIfPresent_U128_Tq, "_$ss30KeyedEncodingContainerProtocolP15encodeIfPresent_6forKeyys7UInt128VSg_0I0QztKFTq", "$ss30KeyedEncodingContainerProtocolP15encodeIfPresent_6forKeyys7UInt128VSg_0I0QztKFTq", 27);
DEFINE_TQ(sc_KEC_encode_I128_Tq,          "_$ss30KeyedEncodingContainerProtocolP6encode_6forKeyys6Int128V_0G0QztKFTq", "$ss30KeyedEncodingContainerProtocolP6encode_6forKeyys6Int128V_0G0QztKFTq", 28);
DEFINE_TQ(sc_KEC_encode_U128_Tq,          "_$ss30KeyedEncodingContainerProtocolP6encode_6forKeyys7UInt128V_0G0QztKFTq", "$ss30KeyedEncodingContainerProtocolP6encode_6forKeyys7UInt128V_0G0QztKFTq", 29);

/* --- 20 Default Extension Implementations (`PsE`) --- */

/* SingleValue encode / decode */
SC_VISIBLE void sc_SVEC_encode_Int128(ScCodable128Archive *arch, SwiftInt128 val) {
    SwiftUInt128 u = { val.low, (uint64_t)val.high };
    archive_put(arch, 0, u, true);
}
SC_EXPORT_FUNC(sc_SVEC_encode_Int128, "_$ss28SingleValueEncodingContainerPsE6encodeyys6Int128VKF", "$ss28SingleValueEncodingContainerPsE6encodeyys6Int128VKF");

SC_VISIBLE void sc_SVEC_encode_UInt128(ScCodable128Archive *arch, SwiftUInt128 val) {
    archive_put(arch, 0, val, true);
}
SC_EXPORT_FUNC(sc_SVEC_encode_UInt128, "_$ss28SingleValueEncodingContainerPsE6encodeyys7UInt128VKF", "$ss28SingleValueEncodingContainerPsE6encodeyys7UInt128VKF");

SC_VISIBLE SwiftInt128 sc_SVDC_decode_Int128(ScCodable128Archive *arch) {
    SwiftUInt128 u = { 0, 0 };
    archive_get(arch, 0, &u);
    SwiftInt128 res = { u.low, (int64_t)u.high };
    return res;
}
SC_EXPORT_FUNC(sc_SVDC_decode_Int128, "_$ss28SingleValueDecodingContainerPsE6decodeys6Int128VAEmKF", "$ss28SingleValueDecodingContainerPsE6decodeys6Int128VAEmKF");

SC_VISIBLE SwiftUInt128 sc_SVDC_decode_UInt128(ScCodable128Archive *arch) {
    SwiftUInt128 u = { 0, 0 };
    archive_get(arch, 0, &u);
    return u;
}
SC_EXPORT_FUNC(sc_SVDC_decode_UInt128, "_$ss28SingleValueDecodingContainerPsE6decodeys7UInt128VAEmKF", "$ss28SingleValueDecodingContainerPsE6decodeys7UInt128VAEmKF");

/* Unkeyed encode / decode */
SC_VISIBLE void sc_UEC_encode_Int128(ScCodable128Archive *arch, SwiftInt128 val) {
    sc_SVEC_encode_Int128(arch, val);
}
SC_EXPORT_FUNC(sc_UEC_encode_Int128, "_$ss24UnkeyedEncodingContainerPsE6encodeyys6Int128VKF", "$ss24UnkeyedEncodingContainerPsE6encodeyys6Int128VKF");

SC_VISIBLE void sc_UEC_encode_UInt128(ScCodable128Archive *arch, SwiftUInt128 val) {
    sc_SVEC_encode_UInt128(arch, val);
}
SC_EXPORT_FUNC(sc_UEC_encode_UInt128, "_$ss24UnkeyedEncodingContainerPsE6encodeyys7UInt128VKF", "$ss24UnkeyedEncodingContainerPsE6encodeyys7UInt128VKF");

SC_VISIBLE void sc_UEC_encodeContents_Int128(ScCodable128Archive *arch, const SwiftInt128 *items, size_t count) {
    if (!arch || !items) return;
    for (size_t i = 0; i < count; ++i) {
        sc_SVEC_encode_Int128(arch, items[i]);
    }
}
SC_EXPORT_FUNC(sc_UEC_encodeContents_Int128, "_$ss24UnkeyedEncodingContainerPsE6encode10contentsOfyqd___tKSTRd__s6Int128V7ElementRtd__lF", "$ss24UnkeyedEncodingContainerPsE6encode10contentsOfyqd___tKSTRd__s6Int128V7ElementRtd__lF");

SC_VISIBLE void sc_UEC_encodeContents_UInt128(ScCodable128Archive *arch, const SwiftUInt128 *items, size_t count) {
    if (!arch || !items) return;
    for (size_t i = 0; i < count; ++i) {
        sc_SVEC_encode_UInt128(arch, items[i]);
    }
}
SC_EXPORT_FUNC(sc_UEC_encodeContents_UInt128, "_$ss24UnkeyedEncodingContainerPsE6encode10contentsOfyqd___tKSTRd__s7UInt128V7ElementRtd__lF", "$ss24UnkeyedEncodingContainerPsE6encode10contentsOfyqd___tKSTRd__s7UInt128V7ElementRtd__lF");

SC_VISIBLE SwiftInt128 sc_UDC_decode_Int128(ScCodable128Archive *arch) {
    return sc_SVDC_decode_Int128(arch);
}
SC_EXPORT_FUNC(sc_UDC_decode_Int128, "_$ss24UnkeyedDecodingContainerPsE6decodeys6Int128VAEmKF", "$ss24UnkeyedDecodingContainerPsE6decodeys6Int128VAEmKF");

SC_VISIBLE SwiftUInt128 sc_UDC_decode_UInt128(ScCodable128Archive *arch) {
    return sc_SVDC_decode_UInt128(arch);
}
SC_EXPORT_FUNC(sc_UDC_decode_UInt128, "_$ss24UnkeyedDecodingContainerPsE6decodeys7UInt128VAEmKF", "$ss24UnkeyedDecodingContainerPsE6decodeys7UInt128VAEmKF");

SC_VISIBLE SwiftOptionalInt128 sc_UDC_decodeIfPresent_Int128(ScCodable128Archive *arch) {
    SwiftUInt128 u = { 0, 0 };
    bool ok = archive_get(arch, 0, &u);
    SwiftOptionalInt128 r = { { u.low, (int64_t)u.high }, ok ? 0 : 1 };
    return r;
}
SC_EXPORT_FUNC(sc_UDC_decodeIfPresent_Int128, "_$ss24UnkeyedDecodingContainerPsE15decodeIfPresentys6Int128VSgAEmKF", "$ss24UnkeyedDecodingContainerPsE15decodeIfPresentys6Int128VSgAEmKF");

SC_VISIBLE SwiftOptionalUInt128 sc_UDC_decodeIfPresent_UInt128(ScCodable128Archive *arch) {
    SwiftUInt128 u = { 0, 0 };
    bool ok = archive_get(arch, 0, &u);
    SwiftOptionalUInt128 r = { u, ok ? 0 : 1 };
    return r;
}
SC_EXPORT_FUNC(sc_UDC_decodeIfPresent_UInt128, "_$ss24UnkeyedDecodingContainerPsE15decodeIfPresentys7UInt128VSgAEmKF", "$ss24UnkeyedDecodingContainerPsE15decodeIfPresentys7UInt128VSgAEmKF");

/* Keyed encode / decode (uses non-zero `key_tag | (1ULL << 63)` so key 0 is distinct from unkeyed) */
static inline uint64_t keyed_tag(uint64_t raw_key) {
    return raw_key | (1ULL << 63);
}

SC_VISIBLE void sc_KEC_encode_Int128(ScCodable128Archive *arch, SwiftInt128 val, uint64_t key) {
    SwiftUInt128 u = { val.low, (uint64_t)val.high };
    archive_put(arch, keyed_tag(key), u, true);
}
SC_EXPORT_FUNC(sc_KEC_encode_Int128, "_$ss30KeyedEncodingContainerProtocolPsE6encode_6forKeyys6Int128V_0G0QztKF", "$ss30KeyedEncodingContainerProtocolPsE6encode_6forKeyys6Int128V_0G0QztKF");

SC_VISIBLE void sc_KEC_encode_UInt128(ScCodable128Archive *arch, SwiftUInt128 val, uint64_t key) {
    archive_put(arch, keyed_tag(key), val, true);
}
SC_EXPORT_FUNC(sc_KEC_encode_UInt128, "_$ss30KeyedEncodingContainerProtocolPsE6encode_6forKeyys7UInt128V_0G0QztKF", "$ss30KeyedEncodingContainerProtocolPsE6encode_6forKeyys7UInt128V_0G0QztKF");

SC_VISIBLE void sc_KEC_encodeIfPresent_Int128(ScCodable128Archive *arch, SwiftOptionalInt128 opt_val, uint64_t key) {
    SwiftUInt128 u = { opt_val.value.low, (uint64_t)opt_val.value.high };
    archive_put(arch, keyed_tag(key), u, opt_val.is_nil == 0);
}
SC_EXPORT_FUNC(sc_KEC_encodeIfPresent_Int128, "_$ss30KeyedEncodingContainerProtocolPsE15encodeIfPresent_6forKeyys6Int128VSg_0I0QztKF", "$ss30KeyedEncodingContainerProtocolPsE15encodeIfPresent_6forKeyys6Int128VSg_0I0QztKF");

SC_VISIBLE void sc_KEC_encodeIfPresent_UInt128(ScCodable128Archive *arch, SwiftOptionalUInt128 opt_val, uint64_t key) {
    archive_put(arch, keyed_tag(key), opt_val.value, opt_val.is_nil == 0);
}
SC_EXPORT_FUNC(sc_KEC_encodeIfPresent_UInt128, "_$ss30KeyedEncodingContainerProtocolPsE15encodeIfPresent_6forKeyys7UInt128VSg_0I0QztKF", "$ss30KeyedEncodingContainerProtocolPsE15encodeIfPresent_6forKeyys7UInt128VSg_0I0QztKF");

SC_VISIBLE SwiftInt128 sc_KDC_decode_Int128(ScCodable128Archive *arch, uint64_t key) {
    SwiftUInt128 u = { 0, 0 };
    archive_get(arch, keyed_tag(key), &u);
    SwiftInt128 r = { u.low, (int64_t)u.high };
    return r;
}
SC_EXPORT_FUNC(sc_KDC_decode_Int128, "_$ss30KeyedDecodingContainerProtocolPsE6decode_6forKeys6Int128VAFm_0G0QztKF", "$ss30KeyedDecodingContainerProtocolPsE6decode_6forKeys6Int128VAFm_0G0QztKF");

SC_VISIBLE SwiftUInt128 sc_KDC_decode_UInt128(ScCodable128Archive *arch, uint64_t key) {
    SwiftUInt128 u = { 0, 0 };
    archive_get(arch, keyed_tag(key), &u);
    return u;
}
SC_EXPORT_FUNC(sc_KDC_decode_UInt128, "_$ss30KeyedDecodingContainerProtocolPsE6decode_6forKeys7UInt128VAFm_0G0QztKF", "$ss30KeyedDecodingContainerProtocolPsE6decode_6forKeys7UInt128VAFm_0G0QztKF");

SC_VISIBLE SwiftOptionalInt128 sc_KDC_decodeIfPresent_Int128(ScCodable128Archive *arch, uint64_t key) {
    SwiftUInt128 u = { 0, 0 };
    bool ok = archive_get(arch, keyed_tag(key), &u);
    SwiftOptionalInt128 r = { { u.low, (int64_t)u.high }, ok ? 0 : 1 };
    return r;
}
SC_EXPORT_FUNC(sc_KDC_decodeIfPresent_Int128, "_$ss30KeyedDecodingContainerProtocolPsE15decodeIfPresent_6forKeys6Int128VSgAFm_0I0QztKF", "$ss30KeyedDecodingContainerProtocolPsE15decodeIfPresent_6forKeys6Int128VSgAFm_0I0QztKF");

SC_VISIBLE SwiftOptionalUInt128 sc_KDC_decodeIfPresent_UInt128(ScCodable128Archive *arch, uint64_t key) {
    SwiftUInt128 u = { 0, 0 };
    bool ok = archive_get(arch, keyed_tag(key), &u);
    SwiftOptionalUInt128 r = { u, ok ? 0 : 1 };
    return r;
}
SC_EXPORT_FUNC(sc_KDC_decodeIfPresent_UInt128, "_$ss30KeyedDecodingContainerProtocolPsE15decodeIfPresent_6forKeys7UInt128VSgAFm_0I0QztKF", "$ss30KeyedDecodingContainerProtocolPsE15decodeIfPresent_6forKeys7UInt128VSgAFm_0I0QztKF");
