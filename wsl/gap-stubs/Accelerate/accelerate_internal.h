#ifndef LUMENWING_ACCELERATE_INTERNAL_H
#define LUMENWING_ACCELERATE_INTERNAL_H

#include "Accelerate_additions.h"

#include <math.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern _Atomic uint64_t g_accel_call_count;
extern _Atomic int g_accel_log_state; /* -1 = uninitialized, 0 = off, 1 = on */

void accel_trace_log(const char *func, const char *fmt, ...)
    __attribute__((format(printf, 2, 3)));

static inline void accel_record_call(void) {
    atomic_fetch_add_explicit(&g_accel_call_count, 1ULL, memory_order_relaxed);
}

static inline bool accel_logging_enabled(void) {
    int st = atomic_load_explicit(&g_accel_log_state, memory_order_relaxed);
    if (__builtin_expect(st >= 0, 1)) {
        return st != 0;
    }
    const char *env = getenv("LUMENWING_ACCELERATE_LOG");
    if (!env) env = getenv("LUMENWING_GAP_TRACE");
    int enabled = (env && env[0] && env[0] != '0') ? 1 : 0;
    atomic_store_explicit(&g_accel_log_state, enabled, memory_order_relaxed);
    return enabled != 0;
}

#define ACCEL_LOG(fmt, ...)                                                    \
    do {                                                                       \
        accel_record_call();                                                   \
        if (__builtin_expect(accel_logging_enabled(), 0)) {                    \
            accel_trace_log(__func__, fmt, ##__VA_ARGS__);                     \
        }                                                                      \
    } while (0)

/* ============================================================================
 * Portable IEEE-754 binary16 (FP16) & BFloat16 <-> FP32 conversions
 * ============================================================================ */

static inline float accel_fp16_to_fp32(uint16_t h) {
    uint32_t sign = (uint32_t)(h & 0x8000u) << 16;
    uint32_t exp  = (h >> 10) & 0x1Fu;
    uint32_t mant = h & 0x03FFu;
    uint32_t bits;

    if (exp == 0) {
        if (mant == 0) {
            bits = sign;
        } else {
            exp = 1;
            while ((mant & 0x0400u) == 0) {
                mant <<= 1;
                exp--;
            }
            mant &= 0x03FFu;
            bits = sign | ((exp + (127 - 15)) << 23) | (mant << 13);
        }
    } else if (exp == 0x1Fu) {
        bits = sign | 0x7F800000u | (mant << 13);
    } else {
        bits = sign | ((exp + (127 - 15)) << 23) | (mant << 13);
    }
    float out;
    memcpy(&out, &bits, sizeof(out));
    return out;
}

static inline uint16_t accel_fp32_to_fp16(float f) {
    uint32_t bits;
    memcpy(&bits, &f, sizeof(bits));
    uint32_t sign = (bits >> 16) & 0x8000u;
    int32_t exp   = (int32_t)((bits >> 23) & 0xFFu) - 127 + 15;
    uint32_t mant = bits & 0x007FFFFFu;

    if (((bits >> 23) & 0xFFu) == 0xFFu) {
        if (mant != 0) {
            return (uint16_t)(sign | 0x7E00u | (mant >> 13));
        }
        return (uint16_t)(sign | 0x7C00u);
    }
    if (exp <= 0) {
        if (exp < -10) {
            return (uint16_t)sign;
        }
        mant |= 0x00800000u;
        uint32_t shift = (uint32_t)(14 - exp);
        uint32_t half_bit = 1u << (shift - 1);
        uint32_t rem_mask = half_bit - 1u;
        uint32_t rounded = (mant >> shift) +
            (((mant & half_bit) && ((mant & rem_mask) || ((mant >> shift) & 1u))) ? 1u : 0u);
        return (uint16_t)(sign | rounded);
    }
    if (exp >= 31) {
        return (uint16_t)(sign | 0x7C00u);
    }
    uint32_t rounded_mant = (mant >> 13) +
        (((mant & 0x1000u) && ((mant & 0x0FFFu) || ((mant >> 13) & 1u))) ? 1u : 0u);
    if (rounded_mant >= 0x0400u) {
        rounded_mant = 0;
        exp++;
        if (exp >= 31) {
            return (uint16_t)(sign | 0x7C00u);
        }
    }
    return (uint16_t)(sign | ((uint32_t)exp << 10) | rounded_mant);
}

static inline float accel_bf16_to_fp32(uint16_t bf) {
    uint32_t bits = (uint32_t)bf << 16;
    float out;
    memcpy(&out, &bits, sizeof(out));
    return out;
}

static inline uint16_t accel_fp32_to_bf16(float f) {
    uint32_t bits;
    memcpy(&bits, &f, sizeof(bits));
    if (((bits >> 23) & 0xFFu) == 0xFFu && (bits & 0x7FFFFFu) != 0) {
        return (uint16_t)((bits >> 16) | 0x0040u);
    }
    uint32_t lsb = (bits >> 16) & 1u;
    bits += 0x7FFFu + lsb;
    return (uint16_t)(bits >> 16);
}

static inline uint8_t accel_clamp_u8_int(int32_t v) {
    if (v <= 0) return 0;
    if (v >= 255) return 255;
    return (uint8_t)v;
}

static inline uint8_t accel_clamp_u8_float(float v) {
    if (!(v > 0.0f)) return 0;
    if (v >= 255.0f) return 255;
    return (uint8_t)(v + 0.5f);
}

static inline uint16_t accel_clamp_u16_float(float v) {
    if (!(v > 0.0f)) return 0;
    if (v >= 65535.0f) return 65535;
    return (uint16_t)(v + 0.5f);
}

static inline int16_t accel_clamp_s16_float(float v) {
    if (isnan(v)) return 0;
    if (v <= -32768.0f) return -32768;
    if (v >= 32767.0f) return 32767;
    return (int16_t)lrintf(v);
}

#endif /* LUMENWING_ACCELERATE_INTERNAL_H */
