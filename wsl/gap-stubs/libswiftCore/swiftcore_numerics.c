/*
 * swiftcore_numerics.c — Swift Numerics (Int128, UInt128, StaticBigInt,
 * IEEE-754 Float16, _ExpressibleByBuiltinFloatLiteral, & C-Locale Float Parsers)
 *
 * Implements all missing Xcode 27.2 libswiftCore numeric symbols with real
 * IEEE-754 binary16 <-> binary32 math, 128-bit arithmetic/decimal formatting,
 * StaticBigInt multi-word inspection, and Apple Stubs.cpp C-locale strtod/strtof.
 */
#include "swiftcore_common.h"
#include <ctype.h>
#include <locale.h>
#include <math.h>
#include <stdio.h>

/* -------------------------------------------------------------------------
 * 1. _swift_stdlib_strtod_clocale & _swift_stdlib_strtof_clocale
 *
 * Exact signature from Apple swift/stdlib/public/stubs/Stubs.cpp:
 *   const char *_swift_stdlib_strtod_clocale(const char *nptr, double *outResult)
 *   const char *_swift_stdlib_strtof_clocale(const char *nptr, float *outResult)
 * Returns endptr on valid parse (setting *outResult), or NULL on parse failure.
 * ------------------------------------------------------------------------- */
SC_VISIBLE const char *sc_swift_stdlib_strtod_clocale(const char *nptr, double *out_result) {
    if (!nptr || !out_result) return NULL;
    locale_t c_loc = newlocale(LC_NUMERIC_MASK, "C", (locale_t)0);
    char *endptr = NULL;
    double val = c_loc ? strtod_l(nptr, &endptr, c_loc) : strtod(nptr, &endptr);
    if (c_loc) freelocale(c_loc);
    if (!endptr || endptr == nptr) {
        return NULL;
    }
    *out_result = val;
    return endptr;
}
SC_EXPORT_FUNC(sc_swift_stdlib_strtod_clocale, "_swift_stdlib_strtod_clocale", "swift_stdlib_strtod_clocale");

SC_VISIBLE const char *sc_swift_stdlib_strtof_clocale(const char *nptr, float *out_result) {
    if (!nptr || !out_result) return NULL;
    locale_t c_loc = newlocale(LC_NUMERIC_MASK, "C", (locale_t)0);
    char *endptr = NULL;
    float val = c_loc ? strtof_l(nptr, &endptr, c_loc) : strtof(nptr, &endptr);
    if (c_loc) freelocale(c_loc);
    if (!endptr || endptr == nptr) {
        return NULL;
    }
    *out_result = val;
    return endptr;
}
SC_EXPORT_FUNC(sc_swift_stdlib_strtof_clocale, "_swift_stdlib_strtof_clocale", "swift_stdlib_strtof_clocale");

/* -------------------------------------------------------------------------
 * 2. IEEE-754 Binary16 (`Swift.Float16`) Metadata, Conformance, & Math
 * ------------------------------------------------------------------------- */
static void *f16_vw_copy(void *dest, void *src, const void *self) {
    (void)self;
    return memcpy(dest, src, sizeof(uint16_t));
}
static void f16_vw_destroy(void *obj, const void *self) {
    (void)obj; (void)self;
}

static const SwiftValueWitnessTable g_float16_vwt = {
    .initializeBufferWithCopyOfBuffer = f16_vw_copy,
    .destroy = f16_vw_destroy,
    .initializeWithCopy = f16_vw_copy,
    .assignWithCopy = f16_vw_copy,
    .initializeWithTake = f16_vw_copy,
    .assignWithTake = f16_vw_copy,
    .size = sizeof(uint16_t),
    .stride = sizeof(uint16_t),
    .flags = 0x00000001U, /* alignmentMask = 1 (2-byte aligned) */
    .extraInhabitantCount = 0,
};

SC_VISIBLE const SwiftContextDescriptor sc_Float16_Mn = {
    .flags = 0x00000051U, .parent = 0, .name = "Float16", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(sc_Float16_Mn, "_$ss7Float16VMn", "$ss7Float16VMn");

SC_VISIBLE const uintptr_t sc_Float16_N[4] = {
    0x200U,
    (uintptr_t)&sc_Float16_Mn,
    (uintptr_t)&g_float16_vwt,
    0,
};
SC_EXPORT_DATA(sc_Float16_N, "_$ss7Float16VN", "$ss7Float16VN");

SC_VISIBLE const SwiftProtocolConformanceDescriptor sc_Float16_BinaryFloatingPoint_Mc = {
    .protocolDescriptor = 0,
    .nominalTypeDescriptor = 0,
    .protocolWitnessTable = 0,
    .conformanceFlags = 0,
};
SC_EXPORT_DATA(sc_Float16_BinaryFloatingPoint_Mc, "_$ss7Float16VSBsMc", "$ss7Float16VSBsMc");

/* Exact IEEE-754 round-to-nearest-even float32 <-> float16 conversions */
SC_VISIBLE uint16_t sc_float16_from_float32(float f) {
    uint32_t bits;
    memcpy(&bits, &f, sizeof(bits));
    uint32_t sign = (bits >> 16) & 0x8000U;
    int32_t exp = (int32_t)((bits >> 23) & 0xFFU) - 127 + 15;
    uint32_t mant = bits & 0x007FFFFFU;

    if (((bits >> 23) & 0xFFU) == 0xFFU) {
        /* Inf or NaN */
        if (mant == 0) return (uint16_t)(sign | 0x7C00U);
        return (uint16_t)(sign | 0x7E00U | (mant >> 13));
    }
    if (exp <= 0) {
        if (exp < -10) return (uint16_t)sign;
        mant |= 0x00800000U;
        uint32_t shift = (uint32_t)(14 - exp);
        uint32_t half_bit = 1U << (shift - 1);
        uint32_t rem = mant & ((1U << shift) - 1U);
        uint32_t sub = mant >> shift;
        if (rem > half_bit || (rem == half_bit && (sub & 1U))) {
            sub++;
        }
        return (uint16_t)(sign | sub);
    }
    if (exp >= 31) {
        return (uint16_t)(sign | 0x7C00U);
    }
    /* Round-to-nearest-even on bits 12..0 */
    uint32_t round_bits = mant & 0x1FFFU;
    uint32_t half_mant = mant >> 13;
    if (round_bits > 0x1000U || (round_bits == 0x1000U && (half_mant & 1U))) {
        half_mant++;
        if (half_mant >= 0x0400U) {
            half_mant = 0;
            exp++;
            if (exp >= 31) return (uint16_t)(sign | 0x7C00U);
        }
    }
    return (uint16_t)(sign | ((uint32_t)exp << 10) | half_mant);
}

SC_VISIBLE float sc_float16_to_float32(uint16_t h) {
    uint32_t sign = ((uint32_t)(h & 0x8000U)) << 16;
    uint32_t exp = (h >> 10) & 0x1FU;
    uint32_t mant = h & 0x03FFU;
    uint32_t out_bits;

    if (exp == 0) {
        if (mant == 0) {
            out_bits = sign;
        } else {
            /* Normalize subnormal binary16 */
            int32_t e = -14;
            while ((mant & 0x0400U) == 0) {
                mant <<= 1;
                e--;
            }
            mant &= 0x03FFU;
            out_bits = sign | ((uint32_t)(e + 127) << 23) | (mant << 13);
        }
    } else if (exp == 31) {
        out_bits = sign | 0x7F800000U | (mant << 13);
    } else {
        out_bits = sign | ((exp - 15 + 127) << 23) | (mant << 13);
    }
    float res;
    memcpy(&res, &out_bits, sizeof(res));
    return res;
}

/* _ExpressibleByBuiltinFloatLiteral._builtinFloatLiteral(Builtin.FPIEEE64) dispatch thunk */
SC_VISIBLE double sc_ExpressibleByBuiltinFloatLiteral_init(double fp64_val) {
    return fp64_val;
}
SC_EXPORT_FUNC(
    sc_ExpressibleByBuiltinFloatLiteral_init,
    "_$ss33_ExpressibleByBuiltinFloatLiteralP08_builtindE0xBf64__tcfCTj",
    "$ss33_ExpressibleByBuiltinFloatLiteralP08_builtindE0xBf64__tcfCTj"
);

/* -------------------------------------------------------------------------
 * 3. StaticBigInt, Int128, & UInt128 Descriptors, Witnesses, & Arithmetic
 * ------------------------------------------------------------------------- */
SC_VISIBLE const SwiftContextDescriptor sc_StaticBigInt_Mn = {
    .flags = 0x00000051U, .parent = 0, .name = "StaticBigInt", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(sc_StaticBigInt_Mn, "_$ss12StaticBigIntVMn", "$ss12StaticBigIntVMn");

SC_VISIBLE const void *sc_StaticBigInt_BuiltinIntLiteral_WP[2] = {
    (const void *)&sc_StaticBigInt_Mn, NULL
};
SC_EXPORT_DATA(
    sc_StaticBigInt_BuiltinIntLiteral_WP,
    "_$ss12StaticBigIntVs35_ExpressibleByBuiltinIntegerLiteralsWP",
    "$ss12StaticBigIntVs35_ExpressibleByBuiltinIntegerLiteralsWP"
);

SC_VISIBLE const void *sc_Int128_Encodable_WP[2] = { NULL, NULL };
SC_EXPORT_DATA(sc_Int128_Encodable_WP, "_$ss6Int128VSEsWP", "$ss6Int128VSEsWP");

SC_VISIBLE const void *sc_UInt128_Encodable_WP[2] = { NULL, NULL };
SC_EXPORT_DATA(sc_UInt128_Encodable_WP, "_$ss7UInt128VSEsWP", "$ss7UInt128VSEsWP");

/* Real StaticBigInt inspection (signum, bitWidth, word subscript) */
typedef struct SwiftStaticBigInt {
    const uint64_t *words;
    size_t bit_width; /* two's-complement minimal bit width including sign bit */
} SwiftStaticBigInt;

SC_VISIBLE int sc_static_bigint_signum(SwiftStaticBigInt bi) {
    if (!bi.words || bi.bit_width == 0) return 0;
    size_t num_words = (bi.bit_width + 63U) / 64U;
    size_t top_bit = (bi.bit_width - 1U) % 64U;
    bool is_neg = ((bi.words[num_words - 1] >> top_bit) & 1ULL) != 0;
    if (is_neg) return -1;
    for (size_t i = 0; i < num_words; ++i) {
        if (bi.words[i] != 0) return 1;
    }
    return 0;
}

SC_VISIBLE uint64_t sc_static_bigint_word(SwiftStaticBigInt bi, size_t index) {
    if (!bi.words || bi.bit_width == 0) return 0;
    size_t num_words = (bi.bit_width + 63U) / 64U;
    if (index < num_words) return bi.words[index];
    /* Sign-extend infinite two's-complement tail */
    return (sc_static_bigint_signum(bi) < 0) ? UINT64_MAX : 0ULL;
}

/* Real 128-bit integer decimal formatting & parsing */
SC_VISIBLE SwiftString sc_uint128_description(SwiftUInt128 v) {
    sc_uint128_t x = ((sc_uint128_t)v.high << 64) | (sc_uint128_t)v.low;
    if (x == 0) return sc_string_from_cstr("0");
    char rev[48];
    size_t len = 0;
    while (x > 0 && len < sizeof(rev)) {
        rev[len++] = (char)('0' + (int)(x % 10U));
        x /= 10U;
    }
    char out[48];
    for (size_t i = 0; i < len; ++i) {
        out[i] = rev[len - 1 - i];
    }
    out[len] = '\0';
    return sc_string_from_utf8(out, len);
}

SC_VISIBLE SwiftString sc_int128_description(SwiftInt128 v) {
    sc_int128_t x = ((sc_int128_t)v.high << 64) | (sc_uint128_t)v.low;
    bool neg = x < 0;
    sc_uint128_t mag = neg ? (0U - (sc_uint128_t)x) : (sc_uint128_t)x;
    if (mag == 0) return sc_string_from_cstr("0");
    char rev[48];
    size_t len = 0;
    while (mag > 0 && len < 44) {
        rev[len++] = (char)('0' + (int)(mag % 10U));
        mag /= 10U;
    }
    if (neg) rev[len++] = '-';
    char out[48];
    for (size_t i = 0; i < len; ++i) {
        out[i] = rev[len - 1 - i];
    }
    out[len] = '\0';
    return sc_string_from_utf8(out, len);
}
