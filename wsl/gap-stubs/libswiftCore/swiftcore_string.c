/*
 * swiftcore_string.c — Swift String (SSO + Heap _StringStorage), Substring
 * Double parsing, AnyKeyPath.debugDescription, _mangledTypeName, & __VaListBuilder
 */
#include "swiftcore_common.h"
#include <ctype.h>
#include <locale.h>
#include <stdio.h>

static const uintptr_t g_string_storage_metadata[2] = { 0x0U, 0x0U };

static bool is_all_ascii(const uint8_t *data, size_t len) {
    for (size_t i = 0; i < len; ++i) {
        if (data[i] & 0x80U) return false;
    }
    return true;
}

SC_VISIBLE SwiftString sc_string_from_utf8(const char *utf8, size_t len) {
    SwiftString s;
    memset(&s, 0, sizeof(s));
    if (!utf8 || len == 0) {
        s.bytes[15] = 0xE0U; /* Small ASCII string of length 0 */
        return s;
    }
    bool ascii = is_all_ascii((const uint8_t *)utf8, len);
    if (len <= 15) {
        memcpy(s.bytes, utf8, len);
        s.bytes[15] = (uint8_t)((ascii ? 0xE0U : 0xA0U) | (len & 0x0FU));
        return s;
    }
    /* Large heap-backed _StringStorage */
    size_t alloc_bytes = sizeof(SwiftStringStorage) + len + 1;
    SwiftStringStorage *st = (SwiftStringStorage *)sc_heap_alloc(g_string_storage_metadata, alloc_bytes);
    if (!st) {
        /* Graceful fallback: truncate to 15-byte SSO rather than crashing */
        memcpy(s.bytes, utf8, 15);
        s.bytes[15] = (uint8_t)((ascii ? 0xE0U : 0xA0U) | 15U);
        return s;
    }
    st->capacityAndFlags = (int64_t)len;
    memcpy(st->data, utf8, len);
    st->data[len] = '\0';
    s.large.countAndFlags = (uint64_t)len | (ascii ? (1ULL << 63) : 0ULL);
    s.large.object = 0x8000000000000000ULL | (uint64_t)(uintptr_t)st;
    return s;
}

SC_VISIBLE SwiftString sc_string_from_cstr(const char *cstr) {
    if (!cstr) return sc_string_from_utf8("", 0);
    return sc_string_from_utf8(cstr, strlen(cstr));
}

SC_VISIBLE size_t sc_string_length(SwiftString str) {
    uint8_t disc = str.bytes[15];
    if ((disc & 0x20U) != 0) {
        return (size_t)(disc & 0x0FU);
    }
    return (size_t)(str.large.countAndFlags & 0x0000FFFFFFFFFFFFULL);
}

SC_VISIBLE size_t sc_string_to_utf8(SwiftString str, char *out_buf, size_t out_cap) {
    uint8_t disc = str.bytes[15];
    const char *src = NULL;
    size_t len = 0;
    if ((disc & 0x20U) != 0) {
        len = (size_t)(disc & 0x0FU);
        src = (const char *)str.bytes;
    } else {
        len = (size_t)(str.large.countAndFlags & 0x0000FFFFFFFFFFFFULL);
        uintptr_t ptr = (uintptr_t)(str.large.object & 0x00007FFFFFFFFFFFULL);
        if (ptr != 0) {
            const SwiftStringStorage *st = (const SwiftStringStorage *)ptr;
            src = st->data;
        }
    }
    if (out_buf && out_cap > 0) {
        size_t copy_n = (len < out_cap - 1) ? len : (out_cap - 1);
        if (src && copy_n > 0) {
            memcpy(out_buf, src, copy_n);
        }
        out_buf[copy_n] = '\0';
    }
    return len;
}

SC_VISIBLE void sc_string_release(SwiftString str) {
    uint8_t disc = str.bytes[15];
    if ((disc & 0x20U) == 0) {
        uintptr_t ptr = (uintptr_t)(str.large.object & 0x00007FFFFFFFFFFFULL);
        if (ptr != 0) {
            sc_heap_release((SwiftHeapObject *)ptr);
        }
    }
}

/* -------------------------------------------------------------------------
 * String.init(unsafeUninitializedCapacity: Int,
 *             initializingUTF8With: (UnsafeMutableBufferPointer<UInt8>) throws -> Int) rethrows -> String
 * Symbol: _$sSS27unsafeUninitializedCapacity20initializingUTF8WithSSSi_SiSrys5UInt8VGKXEtKcfC
 * ------------------------------------------------------------------------- */
typedef intptr_t (*sc_utf8_init_closure_fn)(uint8_t *buf_start, intptr_t buf_count, void *closure_ctx, void **swifterror_out);

SC_VISIBLE SwiftString sc_String_init_unsafeUninitializedCapacity(
    intptr_t capacity,
    sc_utf8_init_closure_fn init_fn,
    void *closure_ctx
) {
    intptr_t cap = (capacity < 0) ? 0 : capacity;
    if (!init_fn) {
        return sc_string_from_utf8("", 0);
    }
    uint8_t stack_buf[256];
    uint8_t *scratch = (cap <= (intptr_t)sizeof(stack_buf))
                     ? stack_buf
                     : (uint8_t *)calloc((size_t)cap + 1, 1);
    if (!scratch) {
        return sc_string_from_utf8("", 0);
    }
    if (scratch == stack_buf && cap > 0) {
        memset(stack_buf, 0, (size_t)cap);
    }
    void *thrown_err = NULL;
    intptr_t initialized = init_fn(scratch, cap, closure_ctx, &thrown_err);
    if (thrown_err != NULL || initialized < 0) {
        if (scratch != stack_buf) free(scratch);
        return sc_string_from_utf8("", 0);
    }
    if (initialized > cap) initialized = cap;
    SwiftString result = sc_string_from_utf8((const char *)scratch, (size_t)initialized);
    if (scratch != stack_buf) {
        free(scratch);
    }
    return result;
}
SC_EXPORT_FUNC(
    sc_String_init_unsafeUninitializedCapacity,
    "_$sSS27unsafeUninitializedCapacity20initializingUTF8WithSSSi_SiSrys5UInt8VGKXEtKcfC",
    "$sSS27unsafeUninitializedCapacity20initializingUTF8WithSSSi_SiSrys5UInt8VGKXEtKcfC"
);

/* -------------------------------------------------------------------------
 * Double.init?(_ text: Substring)
 * Symbol: _$sSdySdSgSscfC
 *
 * Swift Substring is a 32-byte slice (_StringGuts + startOffset + count):
 *   word 0, 1: SwiftString base
 *   word 2   : start bit/byte offset (biased: byteOffset = word2 >> 8 or raw byte offset)
 *   word 3   : end offset / count
 * For direct callers passing a Substring struct by value/pointer, we extract the slice
 * and parse strict IEEE-754 floating-point syntax (no leading/trailing whitespace, per Swift Double(Substring)).
 * ------------------------------------------------------------------------- */
typedef struct SwiftSubstring {
    SwiftString base;
    uint64_t range_start;
    uint64_t range_end;
} SwiftSubstring;

typedef struct SwiftOptionalDouble {
    double value;
    uint8_t is_nil; /* In Swift Optional<Double>, extra tag byte: 0 == .some(value), 1 == .none */
} SwiftOptionalDouble;

SC_VISIBLE SwiftOptionalDouble sc_Double_init_substring(SwiftSubstring sub) {
    SwiftOptionalDouble none_res = { 0.0, 1 };
    char full_buf[512];
    size_t base_len = sc_string_to_utf8(sub.base, full_buf, sizeof(full_buf));
    size_t start = 0;
    size_t end = base_len;

    if (sub.range_end != 0 || sub.range_start != 0) {
        /* Handle both raw byte offsets (0..base_len) and Swift Index._rawBits (offset << 16) */
        size_t s_cand = (sub.range_start > base_len) ? (size_t)(sub.range_start >> 16) : (size_t)sub.range_start;
        size_t e_cand = (sub.range_end > base_len) ? (size_t)(sub.range_end >> 16) : (size_t)sub.range_end;
        if (s_cand <= e_cand && e_cand <= base_len && e_cand > 0) {
            start = s_cand;
            end = e_cand;
        }
    }
    size_t slice_len = (end > start) ? (end - start) : 0;
    if (slice_len == 0 || slice_len >= sizeof(full_buf)) {
        return none_res;
    }
    /* Swift Double.init?(Substring) rejects leading or trailing whitespace */
    const char *slice = full_buf + start;
    if (isspace((unsigned char)slice[0]) || isspace((unsigned char)slice[slice_len - 1])) {
        return none_res;
    }
    char slice_z[512];
    memcpy(slice_z, slice, slice_len);
    slice_z[slice_len] = '\0';

    locale_t c_loc = newlocale(LC_NUMERIC_MASK, "C", (locale_t)0);
    char *endptr = NULL;
    double parsed = c_loc ? strtod_l(slice_z, &endptr, c_loc) : strtod(slice_z, &endptr);
    if (c_loc) freelocale(c_loc);

    if (!endptr || (size_t)(endptr - slice_z) != slice_len) {
        return none_res;
    }
    SwiftOptionalDouble ok_res = { parsed, 0 };
    return ok_res;
}
SC_EXPORT_FUNC(sc_Double_init_substring, "_$sSdySdSgSscfC", "$sSdySdSgSscfC");

/* -------------------------------------------------------------------------
 * AnyKeyPath.debugDescription: String
 * Symbol: _$ss10AnyKeyPathC16debugDescriptionSSvg
 * ------------------------------------------------------------------------- */
typedef struct SwiftAnyKeyPath {
    SwiftHeapObject header;
    const SwiftFullTypeMetadata *root_type;
    const SwiftFullTypeMetadata *value_type;
} SwiftAnyKeyPath;

static const char *extract_type_name(const void *meta_ptr, const char *fallback) {
    if (!meta_ptr) return fallback;
    uintptr_t raw = (uintptr_t)meta_ptr;
    if (raw < 0x1000U) return fallback;
    /* In Swift Nominal Metadata, word 1 is NominalTypeDescriptor* whose word 2 is const char *name */
    const uintptr_t *words = (const uintptr_t *)meta_ptr;
    uintptr_t kind = words[0];
    if (kind == 0x200U || kind == 0x201U || kind == 0x202U) {
        const SwiftContextDescriptor *desc = (const SwiftContextDescriptor *)words[1];
        if (desc && (uintptr_t)desc > 0x1000U && desc->name && (uintptr_t)desc->name > 0x1000U) {
            return desc->name;
        }
    }
    return fallback;
}

SC_VISIBLE SwiftString sc_AnyKeyPath_debugDescription(const SwiftAnyKeyPath *kp) {
    if (!kp) {
        return sc_string_from_cstr("\\Any.unknown");
    }
    const char *root_name = extract_type_name(kp->root_type, "Any");
    const char *val_name = extract_type_name(kp->value_type, "Value");
    char buf[192];
    int n = snprintf(buf, sizeof(buf), "\\%s.<computed %p (%s)>", root_name, (const void *)kp, val_name);
    return sc_string_from_utf8(buf, (size_t)(n > 0 ? n : 0));
}
SC_EXPORT_FUNC(
    sc_AnyKeyPath_debugDescription,
    "_$ss10AnyKeyPathC16debugDescriptionSSvg",
    "$ss10AnyKeyPathC16debugDescriptionSSvg"
);

/* -------------------------------------------------------------------------
 * _mangledTypeName(_ type: Any.Type) -> String?
 * Symbol: _$ss16_mangledTypeNameySSSgypXpF
 *   Note: Optional<String> in Swift uses object == 0 to represent .none!
 * ------------------------------------------------------------------------- */
SC_VISIBLE SwiftString sc_mangledTypeName(const void *type_metadata) {
    if (!type_metadata) {
        SwiftString nil_str;
        memset(&nil_str, 0, sizeof(nil_str)); /* object == 0 => Optional<String>.none */
        return nil_str;
    }
    const char *name = extract_type_name(type_metadata, NULL);
    char buf[160];
    int n;
    if (name) {
        size_t nlen = strlen(name);
        n = snprintf(buf, sizeof(buf), "s%zu%sV", nlen, name);
    } else {
        n = snprintf(buf, sizeof(buf), "s11OpaqueType_%lxV", (unsigned long)(uintptr_t)type_metadata);
    }
    return sc_string_from_utf8(buf, (size_t)(n > 0 ? n : 0));
}
SC_EXPORT_FUNC(sc_mangledTypeName, "_$ss16_mangledTypeNameySSSgypXpF", "$ss16_mangledTypeNameySSSgypXpF");

/* -------------------------------------------------------------------------
 * __VaListBuilder.deallocStorage(wordCount: Int, storage: UnsafeMutablePointer<Int>)
 * Symbol: _$ss15__VaListBuilderC14deallocStorage9wordCount7storageySi_SpySiGtF
 * ------------------------------------------------------------------------- */
SC_VISIBLE void sc_VaListBuilder_deallocStorage(
    intptr_t word_count,
    intptr_t *storage,
    void *self_builder
) {
    (void)self_builder;
    if (!storage) return;
    if (word_count > 0) {
        memset(storage, 0, (size_t)word_count * sizeof(intptr_t));
    }
    free(storage);
}
SC_EXPORT_FUNC(
    sc_VaListBuilder_deallocStorage,
    "_$ss15__VaListBuilderC14deallocStorage9wordCount7storageySi_SpySiGtF",
    "$ss15__VaListBuilderC14deallocStorage9wordCount7storageySi_SpySiGtF"
);
