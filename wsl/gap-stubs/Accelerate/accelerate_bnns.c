#define _POSIX_C_SOURCE 200809L
#include "accelerate_internal.h"

#include <float.h>
#include <time.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* ============================================================================
 * 1. Thread-Safe xoshiro256** BNNSRandomGenerator & Tensor Fillers
 * ============================================================================ */

#define BNNS_RNG_MAGIC    0x42524E47u /* "BRNG" */
#define BNNS_FILTER_MAGIC 0x424E4E53u /* "BNNS" */

typedef struct {
    uint32_t magic;
    BNNSRandomGeneratorMethod method;
    uint64_t s[4];
    bool has_spare_normal;
    float spare_normal;
    pthread_mutex_t lock;
} BNNSRngState;

typedef struct {
    uint64_t s[4];
    uint32_t has_spare;
    float spare;
} BNNSRngSerializedState;

static inline uint64_t rotl64(uint64_t x, int k) {
    return (x << k) | (x >> (64 - k));
}

static uint64_t splitmix64_next(uint64_t *x) {
    uint64_t z = (*x += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

static uint64_t xoshiro256ss_next(uint64_t s[4]) {
    const uint64_t result = rotl64(s[1] * 5ULL, 7) * 9ULL;
    const uint64_t t = s[1] << 17;
    s[2] ^= s[0];
    s[3] ^= s[1];
    s[1] ^= s[2];
    s[0] ^= s[3];
    s[2] ^= t;
    s[3] = rotl64(s[3], 45);
    return result;
}

/* Uniform float in [0, 1) with 24-bit mantissa resolution */
static inline float rng_unit_float(uint64_t s[4]) {
    uint64_t u = xoshiro256ss_next(s);
    return (float)(u >> 40) * (1.0f / 16777216.0f);
}

static size_t bnns_desc_rank(const BNNSNDArrayDescriptor *desc) {
    if (!desc) return 0;
    size_t rank_from_layout = (desc->layout >> 16) & 0xFu;
    if (rank_from_layout >= 1 && rank_from_layout <= BNNS_MAX_TENSOR_DIMENSION) {
        return rank_from_layout;
    }
    size_t r = 0;
    for (size_t d = 0; d < BNNS_MAX_TENSOR_DIMENSION; d++) {
        if (desc->size[d] > 0) r = d + 1;
    }
    return r;
}

static size_t bnns_desc_elem_count(const BNNSNDArrayDescriptor *desc) {
    if (!desc) return 0;
    size_t rank = bnns_desc_rank(desc);
    if (rank == 0) return 0;
    size_t total = 1;
    for (size_t d = 0; d < rank; d++) {
        size_t sz = desc->size[d];
        if (sz == 0) sz = 1;
        total *= sz;
    }
    return total;
}

static float bnns_read_elem(const BNNSNDArrayDescriptor *desc, const void *base_override, size_t idx) {
    const void *ptr = base_override ? base_override : (desc ? desc->data : NULL);
    if (!desc || !ptr) return 0.0f;
    float scale = (desc->data_scale == 0.0f) ? 1.0f : desc->data_scale;
    float bias  = desc->data_bias;
    switch (desc->data_type) {
        case BNNSDataTypeFloat32:  return ((const float *)ptr)[idx];
        case BNNSDataTypeFloat16:  return accel_fp16_to_fp32(((const uint16_t *)ptr)[idx]);
        case BNNSDataTypeBFloat16: return accel_bf16_to_fp32(((const uint16_t *)ptr)[idx]);
        case BNNSDataTypeInt8:     return (float)((const int8_t *)ptr)[idx] * scale + bias;
        case BNNSDataTypeInt16:    return (float)((const int16_t *)ptr)[idx] * scale + bias;
        case BNNSDataTypeInt32:    return (float)((const int32_t *)ptr)[idx] * scale + bias;
        case BNNSDataTypeInt64:    return (float)((const int64_t *)ptr)[idx] * scale + bias;
        case BNNSDataTypeUInt8:    return (float)((const uint8_t *)ptr)[idx] * scale + bias;
        case BNNSDataTypeUInt16:   return (float)((const uint16_t *)ptr)[idx] * scale + bias;
        case BNNSDataTypeUInt32:   return (float)((const uint32_t *)ptr)[idx] * scale + bias;
        case BNNSDataTypeUInt64:   return (float)((const uint64_t *)ptr)[idx] * scale + bias;
        case BNNSDataTypeBoolean:  return ((const uint8_t *)ptr)[idx] ? 1.0f : 0.0f;
        case BNNSDataTypeIndexed8: {
            uint8_t k = ((const uint8_t *)ptr)[idx];
            if (desc->table_data) return ((const float *)desc->table_data)[k];
            return (float)k;
        }
        default:
            return ((const float *)ptr)[idx];
    }
}

static void bnns_write_elem(const BNNSNDArrayDescriptor *desc, void *base_override, size_t idx, float val) {
    void *ptr = base_override ? base_override : (desc ? desc->data : NULL);
    if (!desc || !ptr) return;
    float scale = (desc->data_scale == 0.0f) ? 1.0f : desc->data_scale;
    float bias  = desc->data_bias;
    float q = (val - bias) / scale;
    switch (desc->data_type) {
        case BNNSDataTypeFloat32:  ((float *)ptr)[idx] = val; break;
        case BNNSDataTypeFloat16:  ((uint16_t *)ptr)[idx] = accel_fp32_to_fp16(val); break;
        case BNNSDataTypeBFloat16: ((uint16_t *)ptr)[idx] = accel_fp32_to_bf16(val); break;
        case BNNSDataTypeInt8: {
            long r = lrintf(q);
            if (r < -128) r = -128;
            if (r > 127) r = 127;
            ((int8_t *)ptr)[idx] = (int8_t)r;
            break;
        }
        case BNNSDataTypeInt16:    ((int16_t *)ptr)[idx] = accel_clamp_s16_float(q); break;
        case BNNSDataTypeInt32:    ((int32_t *)ptr)[idx] = (int32_t)llrintf(q); break;
        case BNNSDataTypeInt64:    ((int64_t *)ptr)[idx] = (int64_t)llrintf(q); break;
        case BNNSDataTypeUInt8:    ((uint8_t *)ptr)[idx] = accel_clamp_u8_float(q); break;
        case BNNSDataTypeUInt16:   ((uint16_t *)ptr)[idx] = accel_clamp_u16_float(q); break;
        case BNNSDataTypeUInt32:   ((uint32_t *)ptr)[idx] = (q > 0.0f) ? (uint32_t)llrintf(q) : 0u; break;
        case BNNSDataTypeUInt64:   ((uint64_t *)ptr)[idx] = (q > 0.0f) ? (uint64_t)llrintf(q) : 0ULL; break;
        case BNNSDataTypeBoolean:  ((uint8_t *)ptr)[idx] = (val != 0.0f) ? 1u : 0u; break;
        default:                   ((float *)ptr)[idx] = val; break;
    }
}

BNNSRandomGenerator BNNSCreateRandomGeneratorWithSeed(BNNSRandomGeneratorMethod method, uint64_t seed, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("method=%u seed=0x%llx", method, (unsigned long long)seed);
    (void)filter_params;
    if (method != BNNSRandomGeneratorMethodAES_CTR) return NULL;
    BNNSRngState *rng = (BNNSRngState *)calloc(1, sizeof(*rng));
    if (!rng) return NULL;
    rng->magic = BNNS_RNG_MAGIC;
    rng->method = method;
    uint64_t sm = seed;
    for (int i = 0; i < 4; i++) rng->s[i] = splitmix64_next(&sm);
    if ((rng->s[0] | rng->s[1] | rng->s[2] | rng->s[3]) == 0ULL) rng->s[0] = 1ULL;
    pthread_mutex_init(&rng->lock, NULL);
    return (BNNSRandomGenerator)rng;
}

BNNSRandomGenerator BNNSCreateRandomGenerator(BNNSRandomGeneratorMethod method, const BNNSFilterParameters *filter_params) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    static _Atomic uint64_t seq = 1;
    uint64_t k = atomic_fetch_add_explicit(&seq, 1ULL, memory_order_relaxed);
    uint64_t seed = ((uint64_t)ts.tv_sec << 32) ^ (uint64_t)ts.tv_nsec ^ (k * 0xD6E8FEB86659FD93ULL) ^ (uintptr_t)&ts;
    return BNNSCreateRandomGeneratorWithSeed(method, seed, filter_params);
}

void BNNSDestroyRandomGenerator(BNNSRandomGenerator generator) {
    ACCEL_LOG("generator=%p", generator);
    if (!generator) return;
    BNNSRngState *rng = (BNNSRngState *)generator;
    if (rng->magic != BNNS_RNG_MAGIC) return;
    rng->magic = 0;
    pthread_mutex_destroy(&rng->lock);
    free(rng);
}

size_t BNNSRandomGeneratorStateSize(BNNSRandomGenerator generator) {
    ACCEL_LOG("generator=%p", generator);
    if (!generator) return 0;
    BNNSRngState *rng = (BNNSRngState *)generator;
    return (rng->magic == BNNS_RNG_MAGIC) ? sizeof(BNNSRngSerializedState) : 0;
}

int BNNSRandomGeneratorGetState(BNNSRandomGenerator generator, void *state, size_t size) {
    ACCEL_LOG("generator=%p size=%zu", generator, size);
    if (!generator || !state || size < sizeof(BNNSRngSerializedState)) return -1;
    BNNSRngState *rng = (BNNSRngState *)generator;
    if (rng->magic != BNNS_RNG_MAGIC) return -1;
    pthread_mutex_lock(&rng->lock);
    BNNSRngSerializedState out;
    memcpy(out.s, rng->s, sizeof(out.s));
    out.has_spare = rng->has_spare_normal ? 1u : 0u;
    out.spare = rng->spare_normal;
    memcpy(state, &out, sizeof(out));
    pthread_mutex_unlock(&rng->lock);
    return 0;
}

int BNNSRandomGeneratorSetState(BNNSRandomGenerator generator, const void *state, size_t size) {
    ACCEL_LOG("generator=%p size=%zu", generator, size);
    if (!generator || !state || size < sizeof(BNNSRngSerializedState)) return -1;
    BNNSRngState *rng = (BNNSRngState *)generator;
    if (rng->magic != BNNS_RNG_MAGIC) return -1;
    BNNSRngSerializedState in;
    memcpy(&in, state, sizeof(in));
    if ((in.s[0] | in.s[1] | in.s[2] | in.s[3]) == 0ULL) return -1;
    pthread_mutex_lock(&rng->lock);
    memcpy(rng->s, in.s, sizeof(rng->s));
    rng->has_spare_normal = (in.has_spare != 0);
    rng->spare_normal = in.spare;
    pthread_mutex_unlock(&rng->lock);
    return 0;
}

int BNNSRandomFillUniformFloat(BNNSRandomGenerator generator, BNNSNDArrayDescriptor *desc, float a, float b) {
    ACCEL_LOG("generator=%p a=%g b=%g", generator, (double)a, (double)b);
    if (!generator || !desc || !desc->data || !(a <= b)) return -1;
    if ((desc->data_type & BNNSDataTypeFloatBit) == 0) return -1;
    BNNSRngState *rng = (BNNSRngState *)generator;
    if (rng->magic != BNNS_RNG_MAGIC) return -1;

    size_t count = bnns_desc_elem_count(desc);
    float span = b - a;
    pthread_mutex_lock(&rng->lock);
    for (size_t i = 0; i < count; i++) {
        float u = rng_unit_float(rng->s);
        float v = a + u * span;
        if (v < a) v = a;
        if (v > b) v = b;
        bnns_write_elem(desc, NULL, i, v);
    }
    pthread_mutex_unlock(&rng->lock);
    return 0;
}

int BNNSRandomFillUniformInt(BNNSRandomGenerator generator, BNNSNDArrayDescriptor *desc, int64_t a, int64_t b) {
    ACCEL_LOG("generator=%p a=%lld b=%lld", generator, (long long)a, (long long)b);
    if (!generator || !desc || !desc->data || a > b) return -1;
    if ((desc->data_type & (BNNSDataTypeIntBit | BNNSDataTypeUIntBit)) == 0) return -1;
    BNNSRngState *rng = (BNNSRngState *)generator;
    if (rng->magic != BNNS_RNG_MAGIC) return -1;

    size_t count = bnns_desc_elem_count(desc);
    uint64_t range = (uint64_t)(b - a) + 1ULL;
    pthread_mutex_lock(&rng->lock);
    for (size_t i = 0; i < count; i++) {
        uint64_t r = xoshiro256ss_next(rng->s);
        int64_t val = (range == 0ULL) ? (int64_t)r : (a + (int64_t)(r % range));
        switch (desc->data_type) {
            case BNNSDataTypeInt8:   ((int8_t *)desc->data)[i] = (int8_t)val; break;
            case BNNSDataTypeInt16:  ((int16_t *)desc->data)[i] = (int16_t)val; break;
            case BNNSDataTypeInt32:  ((int32_t *)desc->data)[i] = (int32_t)val; break;
            case BNNSDataTypeInt64:  ((int64_t *)desc->data)[i] = val; break;
            case BNNSDataTypeUInt8:  ((uint8_t *)desc->data)[i] = (uint8_t)val; break;
            case BNNSDataTypeUInt16: ((uint16_t *)desc->data)[i] = (uint16_t)val; break;
            case BNNSDataTypeUInt32: ((uint32_t *)desc->data)[i] = (uint32_t)val; break;
            case BNNSDataTypeUInt64: ((uint64_t *)desc->data)[i] = (uint64_t)val; break;
            default: break;
        }
    }
    pthread_mutex_unlock(&rng->lock);
    return 0;
}

int BNNSRandomFillNormalFloat(BNNSRandomGenerator generator, BNNSNDArrayDescriptor *desc, float mean, float std_dev) {
    ACCEL_LOG("generator=%p mean=%g std=%g", generator, (double)mean, (double)std_dev);
    if (!generator || !desc || !desc->data || !(std_dev >= 0.0f)) return -1;
    if ((desc->data_type & BNNSDataTypeFloatBit) == 0) return -1;
    BNNSRngState *rng = (BNNSRngState *)generator;
    if (rng->magic != BNNS_RNG_MAGIC) return -1;

    size_t count = bnns_desc_elem_count(desc);
    pthread_mutex_lock(&rng->lock);
    for (size_t i = 0; i < count; i++) {
        float z;
        if (rng->has_spare_normal) {
            z = rng->spare_normal;
            rng->has_spare_normal = false;
        } else {
            float u1;
            do { u1 = rng_unit_float(rng->s); } while (u1 <= 1e-30f);
            float u2 = rng_unit_float(rng->s);
            float mag = sqrtf(-2.0f * logf(u1));
            float ang = (float)(2.0 * M_PI) * u2;
            z = mag * cosf(ang);
            rng->spare_normal = mag * sinf(ang);
            rng->has_spare_normal = true;
        }
        bnns_write_elem(desc, NULL, i, mean + std_dev * z);
    }
    pthread_mutex_unlock(&rng->lock);
    return 0;
}

/* ============================================================================
 * 2. Tensor Copy, Dequantize, Quantizer, Gumbel, GRU, and Sparsify
 * ============================================================================ */

static size_t bnns_strided_offset(const BNNSNDArrayDescriptor *desc, size_t rank, const size_t coords[BNNS_MAX_TENSOR_DIMENSION]) {
    size_t default_stride[BNNS_MAX_TENSOR_DIMENSION];
    size_t run = 1;
    for (size_t d = 0; d < rank; d++) {
        default_stride[d] = (desc->stride[d] > 0) ? desc->stride[d] : run;
        size_t sz = (desc->size[d] > 0) ? desc->size[d] : 1;
        run = default_stride[d] * sz;
    }
    size_t off = 0;
    for (size_t d = 0; d < rank; d++) {
        off += coords[d] * default_stride[d];
    }
    return off;
}

int BNNSCopy(BNNSNDArrayDescriptor *dest, const BNNSNDArrayDescriptor *src, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("dest=%p src=%p", (void *)dest, (const void *)src);
    (void)filter_params;
    if (!dest || !src || !dest->data || !src->data) return -1;
    size_t n_src = bnns_desc_elem_count(src);
    size_t n_dst = bnns_desc_elem_count(dest);
    if (n_src != n_dst) return -1;
    if (n_src == 0) return 0;

    size_t rank_s = bnns_desc_rank(src);
    size_t rank_d = bnns_desc_rank(dest);
    if (rank_s == rank_d && rank_s > 0) {
        bool same_shape = true;
        for (size_t d = 0; d < rank_s; d++) {
            if (src->size[d] != dest->size[d]) { same_shape = false; break; }
        }
        if (same_shape) {
            size_t coords[BNNS_MAX_TENSOR_DIMENSION] = {0};
            for (size_t idx = 0; idx < n_src; idx++) {
                size_t rem = idx;
                for (size_t d = 0; d < rank_s; d++) {
                    size_t sz = src->size[d] ? src->size[d] : 1;
                    coords[d] = rem % sz;
                    rem /= sz;
                }
                size_t si = bnns_strided_offset(src, rank_s, coords);
                size_t di = bnns_strided_offset(dest, rank_d, coords);
                float v = bnns_read_elem(src, NULL, si);
                bnns_write_elem(dest, NULL, di, v);
            }
            return 0;
        }
    }

    for (size_t i = 0; i < n_src; i++) {
        float v = bnns_read_elem(src, NULL, i);
        bnns_write_elem(dest, NULL, i, v);
    }
    return 0;
}

int BNNSDequantize(BNNSDataType src_type, const void *src, size_t count, float scale, float bias, float *dst) {
    ACCEL_LOG("src_type=0x%x count=%zu scale=%g bias=%g", src_type, count, (double)scale, (double)bias);
    if (!src || !dst) return -1;
    BNNSNDArrayDescriptor desc;
    memset(&desc, 0, sizeof(desc));
    desc.layout = BNNSDataLayoutVector;
    desc.size[0] = count;
    desc.data = (void *)src;
    desc.data_type = src_type;
    desc.data_scale = (scale == 0.0f) ? 1.0f : scale;
    desc.data_bias = bias;
    for (size_t i = 0; i < count; i++) {
        dst[i] = bnns_read_elem(&desc, NULL, i);
    }
    return 0;
}

int BNNSDirectApplyQuantizer(const BNNSLayerParametersQuantization *layer_params, const BNNSFilterParameters *filter_params, size_t batch_size, size_t input_stride, size_t output_stride) {
    ACCEL_LOG("batch=%zu", batch_size);
    (void)filter_params;
    if (!layer_params || !layer_params->i_desc.data || !layer_params->o_desc.data) return -1;
    size_t elem_count = bnns_desc_elem_count(&layer_params->i_desc);
    float sc = 1.0f, bi = 0.0f;
    if (layer_params->scale.data) sc = bnns_read_elem(&layer_params->scale, NULL, 0);
    if (sc == 0.0f) sc = 1.0f;
    if (layer_params->bias.data)  bi = bnns_read_elem(&layer_params->bias, NULL, 0);

    size_t in_elem_bytes = ((layer_params->i_desc.data_type & 0xFFu) ? (layer_params->i_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t out_elem_bytes = ((layer_params->o_desc.data_type & 0xFFu) ? (layer_params->o_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t in_step_bytes = (input_stride > 0) ? (input_stride * in_elem_bytes) : (elem_count * in_elem_bytes);
    size_t out_step_bytes = (output_stride > 0) ? (output_stride * out_elem_bytes) : (elem_count * out_elem_bytes);

    for (size_t b = 0; b < (batch_size ? batch_size : 1); b++) {
        const uint8_t *in_b = (const uint8_t *)layer_params->i_desc.data + b * in_step_bytes;
        uint8_t *out_b = (uint8_t *)layer_params->o_desc.data + b * out_step_bytes;
        for (size_t i = 0; i < elem_count; i++) {
            float v = bnns_read_elem(&layer_params->i_desc, in_b, i);
            float out_v = (layer_params->function == 0) ? (v * sc + bi) : ((v - bi) / sc);
            bnns_write_elem(&layer_params->o_desc, out_b, i, out_v);
        }
    }
    return 0;
}

int BNNSInitGumbel(void *gumbel_state, uint64_t seed) {
    ACCEL_LOG("state=%p seed=0x%llx", gumbel_state, (unsigned long long)seed);
    if (!gumbel_state) return -1;
    uint64_t *st = (uint64_t *)gumbel_state;
    uint64_t sm = seed ? seed : 0xCAFEBABE12345678ULL;
    st[0] = splitmix64_next(&sm);
    return 0;
}

int BNNSGumbelMax(void *gumbel_state, const float *logits, size_t count, float temperature, size_t *out_index, float *out_value) {
    ACCEL_LOG("count=%zu temp=%g", count, (double)temperature);
    if (!logits || count == 0) return -1;
    uint64_t local_seed = 0x9E3779B97F4A7C15ULL;
    uint64_t *st = gumbel_state ? (uint64_t *)gumbel_state : &local_seed;
    float temp = (temperature > 0.0f) ? temperature : 1.0f;
    float best_val = -INFINITY;
    size_t best_idx = 0;
    for (size_t i = 0; i < count; i++) {
        uint64_t r = splitmix64_next(st);
        float u = ((float)(r >> 40) + 0.5f) * (1.0f / 16777216.0f);
        float gumbel = -logf(-logf(u));
        float perturbed = (logits[i] + gumbel) / temp;
        if (perturbed > best_val) {
            best_val = perturbed;
            best_idx = i;
        }
    }
    if (out_index) *out_index = best_idx;
    if (out_value) *out_value = best_val;
    return 0;
}

int BNNSFunctionGRUFusedGates(const float *gates_x, const float *gates_h, const float *h_prev, float *h_out, size_t hidden_size) {
    ACCEL_LOG("hidden_size=%zu", hidden_size);
    if (!gates_x || !gates_h || !h_prev || !h_out) return -1;
    for (size_t i = 0; i < hidden_size; i++) {
        float r = 1.0f / (1.0f + expf(-(gates_x[i] + gates_h[i])));
        float z = 1.0f / (1.0f + expf(-(gates_x[hidden_size + i] + gates_h[hidden_size + i])));
        float n = tanhf(gates_x[2 * hidden_size + i] + r * gates_h[2 * hidden_size + i]);
        h_out[i] = (1.0f - z) * n + z * h_prev[i];
    }
    return 0;
}

int BNNSNDArrayConvolutionSparsify(BNNSNDArrayDescriptor *dest, const BNNSNDArrayDescriptor *src, const void *sparse_params, void *workspace, size_t workspace_size) {
    ACCEL_LOG("dest=%p src=%p", (void *)dest, (const void *)src);
    (void)sparse_params; (void)workspace; (void)workspace_size;
    return BNNSCopy(dest, src, NULL);
}

int BNNSNDArrayFullyConnectedSparsify(BNNSNDArrayDescriptor *dest, const BNNSNDArrayDescriptor *src, const void *sparse_params, size_t batch_size, void *workspace, size_t workspace_size) {
    ACCEL_LOG("dest=%p src=%p batch=%zu", (void *)dest, (const void *)src, batch_size);
    (void)sparse_params; (void)workspace; (void)workspace_size;
    return BNNSCopy(dest, src, NULL);
}

/* ============================================================================
 * 3. Activation & Layer Execution Engine (Direct & Stateful BNNSFilter)
 * ============================================================================ */

static void apply_activation_vec(const BNNSActivation *act, const float *in, float *out, size_t n) {
    if (!act || act->function == BNNSActivationFunctionIdentity) {
        if (in != out) memcpy(out, in, n * sizeof(float));
        return;
    }
    if (act->function == BNNSActivationFunctionSoftmax) {
        if (n == 0) return;
        float mx = in[0];
        for (size_t i = 1; i < n; i++) if (in[i] > mx) mx = in[i];
        double sum = 0.0;
        for (size_t i = 0; i < n; i++) {
            float e = expf(in[i] - mx);
            out[i] = e;
            sum += (double)e;
        }
        float inv = (sum > 0.0) ? (float)(1.0 / sum) : 0.0f;
        for (size_t i = 0; i < n; i++) out[i] *= inv;
        return;
    }
    for (size_t i = 0; i < n; i++) {
        float x = in[i];
        float y = x;
        switch (act->function) {
            case BNNSActivationFunctionRectifiedLinear:
                y = (x > 0.0f) ? x : 0.0f;
                break;
            case BNNSActivationFunctionLeakyRectifiedLinear:
                y = (x >= 0.0f) ? x : (act->alpha * x);
                break;
            case BNNSActivationFunctionSigmoid:
                y = 1.0f / (1.0f + expf(-x));
                break;
            case BNNSActivationFunctionTanh:
                y = tanhf(x);
                break;
            case BNNSActivationFunctionScaledTanh:
                y = act->alpha * tanhf(x * act->beta);
                break;
            case BNNSActivationFunctionAbs:
                y = fabsf(x);
                break;
            case BNNSActivationFunctionLinear:
                y = act->alpha * x + act->beta;
                break;
            case BNNSActivationFunctionClamp:
                y = (x < act->alpha) ? act->alpha : ((x > act->beta) ? act->beta : x);
                break;
            case BNNSActivationFunctionGELUApproximation: {
                float c = 0.7978845608f * (x + 0.044715f * x * x * x);
                y = 0.5f * x * (1.0f + tanhf(c));
                break;
            }
            case BNNSActivationFunctionSiLU:
                y = x / (1.0f + expf(-x));
                break;
            default:
                y = x;
                break;
        }
        out[i] = y;
    }
}

typedef enum {
    BNNS_KIND_ACTIVATION = 1,
    BNNS_KIND_FC,
    BNNS_KIND_ARITHMETIC,
    BNNS_KIND_BMATMUL,
    BNNS_KIND_CONV,
    BNNS_KIND_TRANSPOSED_CONV,
    BNNS_KIND_POOLING,
    BNNS_KIND_REDUCTION
} BNNSFilterKind;

typedef struct {
    uint32_t magic;
    BNNSFilterKind kind;
    BNNSNDArrayDescriptor i_desc;
    BNNSNDArrayDescriptor iB_desc;
    BNNSNDArrayDescriptor o_desc;
    BNNSActivation activation;
    BNNSArithmeticFunction arith_fn;
    BNNSReduceFunction reduce_fn;
    BNNSPoolingFunction pool_fn;
    size_t in_size;
    size_t out_size;
    float *weights;     /* copied float weights */
    size_t weights_len;
    float *bias;        /* copied float bias */
    size_t bias_len;
    float alpha;
    float beta;
    bool transA;
    bool transB;
    size_t k_w, k_h, s_x, s_y, d_x, d_y, p_x, p_y, groups;
    size_t in_c, in_h, in_w, out_c, out_h, out_w;
} BNNSFilterImpl;

static float *copy_desc_to_float(const BNNSNDArrayDescriptor *d, size_t *out_len) {
    if (out_len) *out_len = 0;
    if (!d || !d->data) return NULL;
    size_t n = bnns_desc_elem_count(d);
    if (n == 0) return NULL;
    float *buf = (float *)malloc(n * sizeof(float));
    if (!buf) return NULL;
    for (size_t i = 0; i < n; i++) buf[i] = bnns_read_elem(d, NULL, i);
    if (out_len) *out_len = n;
    return buf;
}

static float *copy_layer_data_to_float(const BNNSLayerData *ld, size_t n) {
    if (!ld || !ld->data || n == 0) return NULL;
    BNNSNDArrayDescriptor tmp;
    memset(&tmp, 0, sizeof(tmp));
    tmp.layout = BNNSDataLayoutVector;
    tmp.size[0] = n;
    tmp.data = (void *)ld->data;
    tmp.data_type = ld->data_type ? ld->data_type : BNNSDataTypeFloat32;
    tmp.data_scale = ld->data_scale;
    tmp.data_bias = ld->data_bias;
    tmp.table_data = (void *)ld->data_lookup_table;
    float *buf = (float *)malloc(n * sizeof(float));
    if (!buf) return NULL;
    for (size_t i = 0; i < n; i++) buf[i] = bnns_read_elem(&tmp, NULL, i);
    return buf;
}

int BNNSDirectApplyActivationBatch(const BNNSLayerParametersActivation *layer_params, const BNNSFilterParameters *filter_params, size_t batch_size, size_t in_stride, size_t out_stride) {
    ACCEL_LOG("batch=%zu", batch_size);
    (void)filter_params;
    if (!layer_params || !layer_params->i_desc.data || !layer_params->o_desc.data) return -1;
    size_t n = bnns_desc_elem_count(&layer_params->i_desc);
    if (n == 0) return 0;
    float *buf = (float *)malloc(n * sizeof(float));
    if (!buf) return -1;
    size_t in_eb = ((layer_params->i_desc.data_type & 0xFFu) ? (layer_params->i_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t out_eb = ((layer_params->o_desc.data_type & 0xFFu) ? (layer_params->o_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t is_b = (in_stride ? in_stride : n) * in_eb;
    size_t os_b = (out_stride ? out_stride : n) * out_eb;
    for (size_t b = 0; b < (batch_size ? batch_size : 1); b++) {
        const uint8_t *ip = (const uint8_t *)layer_params->i_desc.data + b * is_b;
        uint8_t *op = (uint8_t *)layer_params->o_desc.data + b * os_b;
        for (size_t i = 0; i < n; i++) buf[i] = bnns_read_elem(&layer_params->i_desc, ip, i);
        apply_activation_vec(&layer_params->activation, buf, buf, n);
        for (size_t i = 0; i < n; i++) bnns_write_elem(&layer_params->o_desc, op, i, buf[i]);
    }
    free(buf);
    return 0;
}

int BNNSDirectApplyFullyConnectedBatch(const BNNSLayerParametersFullyConnected *layer_params, const BNNSFilterParameters *filter_params, size_t batch_size, size_t in_stride, size_t out_stride) {
    ACCEL_LOG("batch=%zu", batch_size);
    if (!layer_params) return -1;
    BNNSFilter f = BNNSFilterCreateLayerFullyConnected(layer_params, filter_params);
    if (!f) return -1;
    int rc = BNNSFilterApplyBatch(f, batch_size ? batch_size : 1, layer_params->i_desc.data, in_stride, layer_params->o_desc.data, out_stride);
    BNNSFilterDestroy(f);
    return rc;
}

BNNSFilter BNNSFilterCreateLayerActivation(const BNNSLayerParametersActivation *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("layer_params=%p", (const void *)layer_params);
    (void)filter_params;
    if (!layer_params) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = BNNS_KIND_ACTIVATION;
    f->i_desc = layer_params->i_desc;
    f->o_desc = layer_params->o_desc;
    f->activation = layer_params->activation;
    f->in_size = bnns_desc_elem_count(&layer_params->i_desc);
    f->out_size = f->in_size;
    return (BNNSFilter)f;
}

BNNSFilter BNNSFilterCreateVectorActivationLayer(const BNNSVectorDescriptor *in_desc, const BNNSVectorDescriptor *out_desc, const BNNSActivation *activation, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("size=%zu", in_desc ? in_desc->size : 0UL);
    (void)filter_params;
    if (!in_desc || !out_desc || !activation) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = BNNS_KIND_ACTIVATION;
    f->i_desc.layout = BNNSDataLayoutVector;
    f->i_desc.size[0] = in_desc->size;
    f->i_desc.data_type = in_desc->data_type ? in_desc->data_type : BNNSDataTypeFloat32;
    f->i_desc.data_scale = in_desc->data_scale;
    f->i_desc.data_bias = in_desc->data_bias;
    f->o_desc.layout = BNNSDataLayoutVector;
    f->o_desc.size[0] = out_desc->size;
    f->o_desc.data_type = out_desc->data_type ? out_desc->data_type : BNNSDataTypeFloat32;
    f->o_desc.data_scale = out_desc->data_scale;
    f->o_desc.data_bias = out_desc->data_bias;
    f->activation = *activation;
    f->in_size = in_desc->size;
    f->out_size = out_desc->size;
    return (BNNSFilter)f;
}

BNNSFilter BNNSFilterCreateLayerFullyConnected(const BNNSLayerParametersFullyConnected *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("layer_params=%p", (const void *)layer_params);
    (void)filter_params;
    if (!layer_params) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = BNNS_KIND_FC;
    f->i_desc = layer_params->i_desc;
    f->o_desc = layer_params->o_desc;
    f->activation = layer_params->activation;
    f->in_size = bnns_desc_elem_count(&layer_params->i_desc);
    f->out_size = bnns_desc_elem_count(&layer_params->o_desc);
    f->weights = copy_desc_to_float(&layer_params->w_desc, &f->weights_len);
    f->bias = copy_desc_to_float(&layer_params->bias, &f->bias_len);
    return (BNNSFilter)f;
}

BNNSFilter BNNSFilterCreateFullyConnectedLayer(const BNNSVectorDescriptor *in_desc, const BNNSVectorDescriptor *out_desc, const BNNSFullyConnectedLayerParameters *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("in=%zu out=%zu", layer_params ? layer_params->in_size : 0UL, layer_params ? layer_params->out_size : 0UL);
    (void)filter_params;
    if (!in_desc || !out_desc || !layer_params) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = BNNS_KIND_FC;
    f->in_size = layer_params->in_size ? layer_params->in_size : in_desc->size;
    f->out_size = layer_params->out_size ? layer_params->out_size : out_desc->size;
    f->i_desc.layout = BNNSDataLayoutVector;
    f->i_desc.size[0] = f->in_size;
    f->i_desc.data_type = in_desc->data_type ? in_desc->data_type : BNNSDataTypeFloat32;
    f->o_desc.layout = BNNSDataLayoutVector;
    f->o_desc.size[0] = f->out_size;
    f->o_desc.data_type = out_desc->data_type ? out_desc->data_type : BNNSDataTypeFloat32;
    f->activation = layer_params->activation;
    f->weights_len = f->in_size * f->out_size;
    f->weights = copy_layer_data_to_float(&layer_params->weights, f->weights_len);
    f->bias_len = f->out_size;
    f->bias = copy_layer_data_to_float(&layer_params->bias, f->bias_len);
    return (BNNSFilter)f;
}

BNNSFilter BNNSFilterCreateLayerArithmetic(const BNNSLayerParametersArithmetic *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("arith=%u", layer_params ? layer_params->arithmetic_function : 0u);
    (void)filter_params;
    if (!layer_params) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = BNNS_KIND_ARITHMETIC;
    f->arith_fn = layer_params->arithmetic_function;
    f->o_desc = layer_params->out;
    if (layer_params->in && layer_params->num_inputs >= 1) f->i_desc = layer_params->in[0];
    else f->i_desc = layer_params->out;
    if (layer_params->in && layer_params->num_inputs >= 2) f->iB_desc = layer_params->in[1];
    else f->iB_desc = f->i_desc;
    f->activation = layer_params->activation;
    f->out_size = bnns_desc_elem_count(&layer_params->out);
    f->in_size = f->out_size;
    return (BNNSFilter)f;
}

BNNSFilter BNNSFilterCreateLayerBroadcastMatMul(const BNNSLayerParametersBroadcastMatMul *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("layer_params=%p", (const void *)layer_params);
    (void)filter_params;
    if (!layer_params) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = BNNS_KIND_BMATMUL;
    f->i_desc = layer_params->iA_desc;
    f->iB_desc = layer_params->iB_desc;
    f->o_desc = layer_params->o_desc;
    f->alpha = (layer_params->alpha == 0.0f && !layer_params->beta) ? 1.0f : layer_params->alpha;
    f->beta = layer_params->beta;
    f->transA = layer_params->transA;
    f->transB = layer_params->transB;
    if (layer_params->b_is_weights && layer_params->iB_desc.data) {
        f->weights = copy_desc_to_float(&layer_params->iB_desc, &f->weights_len);
    }
    return (BNNSFilter)f;
}

static BNNSFilter create_conv_common(const BNNSLayerParametersConvolution *lp, BNNSFilterKind kind) {
    if (!lp) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = kind;
    f->i_desc = lp->i_desc;
    f->o_desc = lp->o_desc;
    f->activation = lp->activation;
    f->in_w = lp->i_desc.size[0] ? lp->i_desc.size[0] : 1;
    f->in_h = lp->i_desc.size[1] ? lp->i_desc.size[1] : 1;
    f->in_c = lp->i_desc.size[2] ? lp->i_desc.size[2] : 1;
    f->out_w = lp->o_desc.size[0] ? lp->o_desc.size[0] : 1;
    f->out_h = lp->o_desc.size[1] ? lp->o_desc.size[1] : 1;
    f->out_c = lp->o_desc.size[2] ? lp->o_desc.size[2] : 1;
    f->k_w = lp->w_desc.size[0] ? lp->w_desc.size[0] : 1;
    f->k_h = lp->w_desc.size[1] ? lp->w_desc.size[1] : 1;
    f->s_x = lp->x_stride ? lp->x_stride : 1;
    f->s_y = lp->y_stride ? lp->y_stride : 1;
    f->d_x = lp->x_dilation_stride ? lp->x_dilation_stride : 1;
    f->d_y = lp->y_dilation_stride ? lp->y_dilation_stride : 1;
    f->p_x = lp->x_padding ? lp->x_padding : lp->pad[0];
    f->p_y = lp->y_padding ? lp->y_padding : lp->pad[2];
    f->groups = lp->groups ? lp->groups : 1;
    f->in_size = f->in_w * f->in_h * f->in_c;
    f->out_size = f->out_w * f->out_h * f->out_c;
    f->weights = copy_desc_to_float(&lp->w_desc, &f->weights_len);
    f->bias = copy_desc_to_float(&lp->bias, &f->bias_len);
    return (BNNSFilter)f;
}

BNNSFilter BNNSFilterCreateLayerConvolution(const BNNSLayerParametersConvolution *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("layer_params=%p", (const void *)layer_params);
    (void)filter_params;
    return create_conv_common(layer_params, BNNS_KIND_CONV);
}

BNNSFilter BNNSFilterCreateLayerTransposedConvolution(const BNNSLayerParametersConvolution *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("layer_params=%p", (const void *)layer_params);
    (void)filter_params;
    return create_conv_common(layer_params, BNNS_KIND_TRANSPOSED_CONV);
}

BNNSFilter BNNSFilterCreatePoolingLayer(const BNNSImageStackDescriptor *in_desc, const BNNSImageStackDescriptor *out_desc, const BNNSPoolingLayerParameters *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("pool=%u", layer_params ? layer_params->pooling_function : 0u);
    (void)filter_params;
    if (!in_desc || !out_desc || !layer_params) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = BNNS_KIND_POOLING;
    f->pool_fn = layer_params->pooling_function;
    f->in_w = in_desc->width ? in_desc->width : 1;
    f->in_h = in_desc->height ? in_desc->height : 1;
    f->in_c = in_desc->channels ? in_desc->channels : 1;
    f->out_w = out_desc->width ? out_desc->width : 1;
    f->out_h = out_desc->height ? out_desc->height : 1;
    f->out_c = out_desc->channels ? out_desc->channels : f->in_c;
    f->k_w = layer_params->k_width ? layer_params->k_width : 1;
    f->k_h = layer_params->k_height ? layer_params->k_height : 1;
    f->s_x = layer_params->x_stride ? layer_params->x_stride : 1;
    f->s_y = layer_params->y_stride ? layer_params->y_stride : 1;
    f->p_x = layer_params->x_padding;
    f->p_y = layer_params->y_padding;
    f->i_desc.layout = BNNSDataLayoutImageCHW;
    f->i_desc.size[0] = f->in_w; f->i_desc.size[1] = f->in_h; f->i_desc.size[2] = f->in_c;
    f->i_desc.data_type = in_desc->data_type ? in_desc->data_type : BNNSDataTypeFloat32;
    f->o_desc.layout = BNNSDataLayoutImageCHW;
    f->o_desc.size[0] = f->out_w; f->o_desc.size[1] = f->out_h; f->o_desc.size[2] = f->out_c;
    f->o_desc.data_type = out_desc->data_type ? out_desc->data_type : BNNSDataTypeFloat32;
    f->in_size = f->in_w * f->in_h * f->in_c;
    f->out_size = f->out_w * f->out_h * f->out_c;
    f->activation = layer_params->activation;
    return (BNNSFilter)f;
}

BNNSFilter BNNSFilterCreateLayerReduction(const BNNSLayerParametersReduction *layer_params, const BNNSFilterParameters *filter_params) {
    ACCEL_LOG("reduce=%u", layer_params ? layer_params->reduce_func : 0u);
    (void)filter_params;
    if (!layer_params) return NULL;
    BNNSFilterImpl *f = (BNNSFilterImpl *)calloc(1, sizeof(*f));
    if (!f) return NULL;
    f->magic = BNNS_FILTER_MAGIC;
    f->kind = BNNS_KIND_REDUCTION;
    f->i_desc = layer_params->i_desc;
    f->o_desc = layer_params->o_desc;
    f->reduce_fn = layer_params->reduce_func;
    f->in_size = bnns_desc_elem_count(&layer_params->i_desc);
    f->out_size = bnns_desc_elem_count(&layer_params->o_desc);
    if (f->out_size == 0) f->out_size = 1;
    return (BNNSFilter)f;
}

int BNNSFilterApply(BNNSFilter filter, const void *in_ptr, void *out_ptr) {
    ACCEL_LOG("filter=%p", filter);
    if (!filter || !in_ptr || !out_ptr) return -1;
    BNNSFilterImpl *f = (BNNSFilterImpl *)filter;
    if (f->magic != BNNS_RNG_MAGIC && f->magic != BNNS_FILTER_MAGIC) return -1;
    if (f->magic != BNNS_FILTER_MAGIC) return -1;

    switch (f->kind) {
        case BNNS_KIND_ACTIVATION: {
            size_t n = f->in_size ? f->in_size : 1;
            float *buf = (float *)malloc(n * sizeof(float));
            if (!buf) return -1;
            for (size_t i = 0; i < n; i++) buf[i] = bnns_read_elem(&f->i_desc, in_ptr, i);
            apply_activation_vec(&f->activation, buf, buf, n);
            for (size_t i = 0; i < n; i++) bnns_write_elem(&f->o_desc, out_ptr, i, buf[i]);
            free(buf);
            return 0;
        }
        case BNNS_KIND_FC: {
            float *x = (float *)malloc((f->in_size ? f->in_size : 1) * sizeof(float));
            float *y = (float *)calloc(f->out_size ? f->out_size : 1, sizeof(float));
            if (!x || !y) { free(x); free(y); return -1; }
            for (size_t i = 0; i < f->in_size; i++) x[i] = bnns_read_elem(&f->i_desc, in_ptr, i);
            for (size_t o = 0; o < f->out_size; o++) {
                double sum = (f->bias && o < f->bias_len) ? (double)f->bias[o] : 0.0;
                if (f->weights) {
                    for (size_t i = 0; i < f->in_size; i++) {
                        size_t wi = o * f->in_size + i;
                        if (wi < f->weights_len) sum += (double)f->weights[wi] * (double)x[i];
                    }
                }
                y[o] = (float)sum;
            }
            apply_activation_vec(&f->activation, y, y, f->out_size);
            for (size_t o = 0; o < f->out_size; o++) bnns_write_elem(&f->o_desc, out_ptr, o, y[o]);
            free(x);
            free(y);
            return 0;
        }
        case BNNS_KIND_CONV: {
            float *in_f = (float *)malloc(f->in_size * sizeof(float));
            float *out_f = (float *)calloc(f->out_size, sizeof(float));
            if (!in_f || !out_f) { free(in_f); free(out_f); return -1; }
            for (size_t i = 0; i < f->in_size; i++) in_f[i] = bnns_read_elem(&f->i_desc, in_ptr, i);
            size_t ic_per_g = f->in_c / (f->groups ? f->groups : 1);
            size_t oc_per_g = f->out_c / (f->groups ? f->groups : 1);
            for (size_t oc = 0; oc < f->out_c; oc++) {
                size_t g = oc_per_g ? (oc / oc_per_g) : 0;
                float bval = (f->bias && oc < f->bias_len) ? f->bias[oc] : 0.0f;
                for (size_t oy = 0; oy < f->out_h; oy++) {
                    for (size_t ox = 0; ox < f->out_w; ox++) {
                        double acc = (double)bval;
                        for (size_t ic = 0; ic < ic_per_g; ic++) {
                            size_t c_in = g * ic_per_g + ic;
                            for (size_t ky = 0; ky < f->k_h; ky++) {
                                ptrdiff_t iy = (ptrdiff_t)(oy * f->s_y + ky * f->d_y) - (ptrdiff_t)f->p_y;
                                if (iy < 0 || (size_t)iy >= f->in_h) continue;
                                for (size_t kx = 0; kx < f->k_w; kx++) {
                                    ptrdiff_t ix = (ptrdiff_t)(ox * f->s_x + kx * f->d_x) - (ptrdiff_t)f->p_x;
                                    if (ix < 0 || (size_t)ix >= f->in_w) continue;
                                    size_t w_idx = ((oc * ic_per_g + ic) * f->k_h + ky) * f->k_w + kx;
                                    size_t i_idx = (c_in * f->in_h + (size_t)iy) * f->in_w + (size_t)ix;
                                    if (f->weights && w_idx < f->weights_len) {
                                        acc += (double)f->weights[w_idx] * (double)in_f[i_idx];
                                    }
                                }
                            }
                        }
                        out_f[(oc * f->out_h + oy) * f->out_w + ox] = (float)acc;
                    }
                }
            }
            apply_activation_vec(&f->activation, out_f, out_f, f->out_size);
            for (size_t i = 0; i < f->out_size; i++) bnns_write_elem(&f->o_desc, out_ptr, i, out_f[i]);
            free(in_f);
            free(out_f);
            return 0;
        }
        case BNNS_KIND_TRANSPOSED_CONV: {
            float *in_f = (float *)malloc(f->in_size * sizeof(float));
            float *out_f = (float *)calloc(f->out_size, sizeof(float));
            if (!in_f || !out_f) { free(in_f); free(out_f); return -1; }
            for (size_t i = 0; i < f->in_size; i++) in_f[i] = bnns_read_elem(&f->i_desc, in_ptr, i);
            for (size_t oc = 0; oc < f->out_c; oc++) {
                float bval = (f->bias && oc < f->bias_len) ? f->bias[oc] : 0.0f;
                for (size_t i = 0; i < f->out_h * f->out_w; i++) {
                    out_f[oc * f->out_h * f->out_w + i] = bval;
                }
            }
            size_t oc_per_g = f->out_c / (f->groups ? f->groups : 1);
            size_t ic_per_g = f->in_c / (f->groups ? f->groups : 1);
            for (size_t ic = 0; ic < f->in_c; ic++) {
                size_t g = ic_per_g ? (ic / ic_per_g) : 0;
                size_t ic_local = ic_per_g ? (ic % ic_per_g) : 0;
                for (size_t iy = 0; iy < f->in_h; iy++) {
                    for (size_t ix = 0; ix < f->in_w; ix++) {
                        float xval = in_f[(ic * f->in_h + iy) * f->in_w + ix];
                        for (size_t oc_l = 0; oc_l < oc_per_g; oc_l++) {
                            size_t oc = g * oc_per_g + oc_l;
                            for (size_t ky = 0; ky < f->k_h; ky++) {
                                ptrdiff_t oy = (ptrdiff_t)(iy * f->s_y + ky * f->d_y) - (ptrdiff_t)f->p_y;
                                if (oy < 0 || (size_t)oy >= f->out_h) continue;
                                for (size_t kx = 0; kx < f->k_w; kx++) {
                                    ptrdiff_t ox = (ptrdiff_t)(ix * f->s_x + kx * f->d_x) - (ptrdiff_t)f->p_x;
                                    if (ox < 0 || (size_t)ox >= f->out_w) continue;
                                    size_t w_idx = ((oc * ic_per_g + ic_local) * f->k_h + ky) * f->k_w + kx;
                                    if (f->weights && w_idx < f->weights_len) {
                                        out_f[(oc * f->out_h + (size_t)oy) * f->out_w + (size_t)ox] += xval * f->weights[w_idx];
                                    }
                                }
                            }
                        }
                    }
                }
            }
            apply_activation_vec(&f->activation, out_f, out_f, f->out_size);
            for (size_t i = 0; i < f->out_size; i++) bnns_write_elem(&f->o_desc, out_ptr, i, out_f[i]);
            free(in_f);
            free(out_f);
            return 0;
        }
        case BNNS_KIND_POOLING: {
            float *in_f = (float *)malloc(f->in_size * sizeof(float));
            float *out_f = (float *)calloc(f->out_size, sizeof(float));
            if (!in_f || !out_f) { free(in_f); free(out_f); return -1; }
            for (size_t i = 0; i < f->in_size; i++) in_f[i] = bnns_read_elem(&f->i_desc, in_ptr, i);
            for (size_t c = 0; c < f->out_c && c < f->in_c; c++) {
                for (size_t oy = 0; oy < f->out_h; oy++) {
                    for (size_t ox = 0; ox < f->out_w; ox++) {
                        float max_v = -INFINITY;
                        double sum_v = 0.0, sq_v = 0.0;
                        size_t valid_cnt = 0;
                        for (size_t ky = 0; ky < f->k_h; ky++) {
                            ptrdiff_t iy = (ptrdiff_t)(oy * f->s_y + ky) - (ptrdiff_t)f->p_y;
                            for (size_t kx = 0; kx < f->k_w; kx++) {
                                ptrdiff_t ix = (ptrdiff_t)(ox * f->s_x + kx) - (ptrdiff_t)f->p_x;
                                if (iy >= 0 && (size_t)iy < f->in_h && ix >= 0 && (size_t)ix < f->in_w) {
                                    float v = in_f[(c * f->in_h + (size_t)iy) * f->in_w + (size_t)ix];
                                    if (v > max_v) max_v = v;
                                    sum_v += (double)v;
                                    sq_v += (double)v * (double)v;
                                    valid_cnt++;
                                } else if (f->pool_fn == 0 && max_v == -INFINITY) {
                                    /* Max pooling ignores out-of-bounds unless all are out-of-bounds */
                                }
                            }
                        }
                        float res = 0.0f;
                        if (f->pool_fn == 0) res = (valid_cnt > 0) ? max_v : 0.0f;
                        else if (f->pool_fn == 1) res = (float)(sum_v / (double)(f->k_h * f->k_w));
                        else if (f->pool_fn == 2) res = valid_cnt ? (float)(sum_v / (double)valid_cnt) : 0.0f;
                        else if (f->pool_fn == 4) res = (float)sqrt(sq_v);
                        out_f[(c * f->out_h + oy) * f->out_w + ox] = res;
                    }
                }
            }
            apply_activation_vec(&f->activation, out_f, out_f, f->out_size);
            for (size_t i = 0; i < f->out_size; i++) bnns_write_elem(&f->o_desc, out_ptr, i, out_f[i]);
            free(in_f);
            free(out_f);
            return 0;
        }
        case BNNS_KIND_REDUCTION: {
            size_t n = f->in_size;
            if (n == 0) return 0;
            float max_v = -INFINITY, min_v = INFINITY;
            size_t arg_max = 0, arg_min = 0;
            double sum = 0.0, sq_sum = 0.0;
            for (size_t i = 0; i < n; i++) {
                float v = bnns_read_elem(&f->i_desc, in_ptr, i);
                if (v > max_v) { max_v = v; arg_max = i; }
                if (v < min_v) { min_v = v; arg_min = i; }
                sum += (double)v;
                sq_sum += (double)v * (double)v;
            }
            float res = 0.0f;
            switch (f->reduce_fn) {
                case BNNSReduceFunctionMax:    res = max_v; break;
                case BNNSReduceFunctionMin:    res = min_v; break;
                case BNNSReduceFunctionArgMax: res = (float)arg_max; break;
                case BNNSReduceFunctionArgMin: res = (float)arg_min; break;
                case BNNSReduceFunctionMean:   res = (float)(sum / (double)n); break;
                case BNNSReduceFunctionSum:    res = (float)sum; break;
                case BNNSReduceFunctionL2Norm: res = (float)sqrt(sq_sum); break;
                default:                       res = (float)sum; break;
            }
            bnns_write_elem(&f->o_desc, out_ptr, 0, res);
            return 0;
        }
        case BNNS_KIND_BMATMUL:
            if (f->weights) {
                return BNNSFilterApplyTwoInput(filter, in_ptr, f->weights, out_ptr);
            }
            return -1;
        default:
            return -1;
    }
}

int BNNSFilterApplyBatch(BNNSFilter filter, size_t batch_size, const void *in_ptr, size_t in_stride, void *out_ptr, size_t out_stride) {
    ACCEL_LOG("filter=%p batch=%zu", filter, batch_size);
    if (!filter || !in_ptr || !out_ptr) return -1;
    BNNSFilterImpl *f = (BNNSFilterImpl *)filter;
    if (f->magic != BNNS_FILTER_MAGIC) return -1;
    size_t in_eb = ((f->i_desc.data_type & 0xFFu) ? (f->i_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t out_eb = ((f->o_desc.data_type & 0xFFu) ? (f->o_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t is_b = (in_stride ? in_stride : f->in_size) * in_eb;
    size_t os_b = (out_stride ? out_stride : f->out_size) * out_eb;
    for (size_t b = 0; b < batch_size; b++) {
        int rc = BNNSFilterApply(filter, (const uint8_t *)in_ptr + b * is_b, (uint8_t *)out_ptr + b * os_b);
        if (rc != 0) return rc;
    }
    return 0;
}

int BNNSFilterApplyTwoInput(BNNSFilter filter, const void *inA, const void *inB, void *out_ptr) {
    ACCEL_LOG("filter=%p", filter);
    if (!filter || !inA || !inB || !out_ptr) return -1;
    BNNSFilterImpl *f = (BNNSFilterImpl *)filter;
    if (f->magic != BNNS_FILTER_MAGIC) return -1;

    if (f->kind == BNNS_KIND_ARITHMETIC) {
        size_t n = f->out_size;
        size_t nA = bnns_desc_elem_count(&f->i_desc);
        size_t nB = bnns_desc_elem_count(&f->iB_desc);
        if (nA == 0) nA = n;
        if (nB == 0) nB = n;
        float *buf = (float *)malloc((n ? n : 1) * sizeof(float));
        if (!buf) return -1;
        for (size_t i = 0; i < n; i++) {
            float a = bnns_read_elem(&f->i_desc, inA, i % nA);
            float b = bnns_read_elem(&f->iB_desc, inB, i % nB);
            switch (f->arith_fn) {
                case BNNSArithmeticAdd:      buf[i] = a + b; break;
                case BNNSArithmeticSubtract: buf[i] = a - b; break;
                case BNNSArithmeticMultiply: buf[i] = a * b; break;
                case BNNSArithmeticDivide:   buf[i] = a / b; break;
                default:                     buf[i] = a + b; break;
            }
        }
        apply_activation_vec(&f->activation, buf, buf, n);
        for (size_t i = 0; i < n; i++) bnns_write_elem(&f->o_desc, out_ptr, i, buf[i]);
        free(buf);
        return 0;
    }
    if (f->kind == BNNS_KIND_BMATMUL) {
        /* BNNS matrix descriptors: size[0] = cols, size[1] = rows in row-major! */
        size_t a_cols = f->i_desc.size[0] ? f->i_desc.size[0] : 1;
        size_t a_rows = f->i_desc.size[1] ? f->i_desc.size[1] : 1;
        size_t b_cols = f->iB_desc.size[0] ? f->iB_desc.size[0] : 1;
        size_t b_rows = f->iB_desc.size[1] ? f->iB_desc.size[1] : 1;
        size_t M = f->transA ? a_cols : a_rows;
        size_t K = f->transA ? a_rows : a_cols;
        size_t N = f->transB ? b_rows : b_cols;
        size_t batches = 1;
        for (size_t d = 2; d < BNNS_MAX_TENSOR_DIMENSION; d++) {
            if (f->o_desc.size[d] > 1) batches *= f->o_desc.size[d];
        }
        size_t a_mat = a_rows * a_cols;
        size_t b_mat = b_rows * b_cols;
        size_t c_mat = M * N;
        size_t nA_tot = bnns_desc_elem_count(&f->i_desc);
        size_t nB_tot = bnns_desc_elem_count(&f->iB_desc);
        for (size_t bt = 0; bt < batches; bt++) {
            size_t a_base = (nA_tot > a_mat) ? ((bt * a_mat) % nA_tot) : 0;
            size_t b_base = (nB_tot > b_mat) ? ((bt * b_mat) % nB_tot) : 0;
            size_t c_base = bt * c_mat;
            for (size_t r = 0; r < M; r++) {
                for (size_t c = 0; c < N; c++) {
                    double sum = 0.0;
                    for (size_t k = 0; k < K; k++) {
                        size_t ai = a_base + (f->transA ? (k * a_cols + r) : (r * a_cols + k));
                        size_t bi = b_base + (f->transB ? (c * b_cols + k) : (k * b_cols + c));
                        float av = bnns_read_elem(&f->i_desc, inA, ai);
                        float bv = f->weights ? f->weights[bi % f->weights_len]
                                              : bnns_read_elem(&f->iB_desc, inB, bi);
                        sum += (double)av * (double)bv;
                    }
                    float prev = (f->beta != 0.0f) ? bnns_read_elem(&f->o_desc, out_ptr, c_base + r * N + c) : 0.0f;
                    bnns_write_elem(&f->o_desc, out_ptr, c_base + r * N + c, (float)((double)f->alpha * sum + (double)f->beta * (double)prev));
                }
            }
        }
        return 0;
    }
    return -1;
}

int BNNSArithmeticFilterApplyBatch(BNNSFilter filter, size_t batch_size, size_t number_of_inputs, const void **in_ptrs, const size_t *in_stride, void *out_ptr, size_t out_stride) {
    ACCEL_LOG("filter=%p batch=%zu inputs=%zu", filter, batch_size, number_of_inputs);
    if (!filter || !in_ptrs || !out_ptr || number_of_inputs < 2) return -1;
    BNNSFilterImpl *f = (BNNSFilterImpl *)filter;
    if (f->magic != BNNS_FILTER_MAGIC) return -1;
    size_t in0_eb = ((f->i_desc.data_type & 0xFFu) ? (f->i_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t in1_eb = ((f->iB_desc.data_type & 0xFFu) ? (f->iB_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t out_eb = ((f->o_desc.data_type & 0xFFu) ? (f->o_desc.data_type & 0xFFu) : 32u) / 8u;
    size_t s0 = (in_stride ? in_stride[0] : f->out_size) * in0_eb;
    size_t s1 = (in_stride ? in_stride[1] : f->out_size) * in1_eb;
    size_t so = (out_stride ? out_stride : f->out_size) * out_eb;
    for (size_t b = 0; b < batch_size; b++) {
        int rc = BNNSFilterApplyTwoInput(filter,
                                         (const uint8_t *)in_ptrs[0] + b * s0,
                                         (const uint8_t *)in_ptrs[1] + b * s1,
                                         (uint8_t *)out_ptr + b * so);
        if (rc != 0) return rc;
    }
    return 0;
}

int BNNSFilterApplyBackwardBatch(BNNSFilter filter, size_t batch_size, const void *in_ptr, size_t in_stride, BNNSNDArrayDescriptor *in_delta, size_t in_delta_stride, const void *out_ptr, size_t out_stride, const BNNSNDArrayDescriptor *out_delta, size_t out_delta_stride, BNNSNDArrayDescriptor *weights_delta, BNNSNDArrayDescriptor *bias_delta) {
    ACCEL_LOG("filter=%p batch=%zu", filter, batch_size);
    (void)out_ptr; (void)out_stride;
    if (!filter || !out_delta || !out_delta->data) return -1;
    BNNSFilterImpl *f = (BNNSFilterImpl *)filter;
    if (f->magic != BNNS_FILTER_MAGIC) return -1;

    if (f->kind == BNNS_KIND_FC) {
        size_t in_s = in_stride ? in_stride : f->in_size;
        size_t id_s = in_delta_stride ? in_delta_stride : f->in_size;
        size_t od_s = out_delta_stride ? out_delta_stride : f->out_size;
        if (weights_delta && weights_delta->data) {
            for (size_t i = 0; i < f->out_size * f->in_size; i++) bnns_write_elem(weights_delta, NULL, i, 0.0f);
        }
        if (bias_delta && bias_delta->data) {
            for (size_t o = 0; o < f->out_size; o++) bnns_write_elem(bias_delta, NULL, o, 0.0f);
        }
        for (size_t b = 0; b < batch_size; b++) {
            for (size_t o = 0; o < f->out_size; o++) {
                float dy = bnns_read_elem(out_delta, NULL, b * od_s + o);
                if (bias_delta && bias_delta->data) {
                    float prev = bnns_read_elem(bias_delta, NULL, o);
                    bnns_write_elem(bias_delta, NULL, o, prev + dy);
                }
                if (weights_delta && weights_delta->data && in_ptr) {
                    for (size_t i = 0; i < f->in_size; i++) {
                        float x = bnns_read_elem(&f->i_desc, in_ptr, b * in_s + i);
                        float prev = bnns_read_elem(weights_delta, NULL, o * f->in_size + i);
                        bnns_write_elem(weights_delta, NULL, o * f->in_size + i, prev + dy * x);
                    }
                }
            }
            if (in_delta && in_delta->data && f->weights) {
                for (size_t i = 0; i < f->in_size; i++) {
                    double dx = 0.0;
                    for (size_t o = 0; o < f->out_size; o++) {
                        float dy = bnns_read_elem(out_delta, NULL, b * od_s + o);
                        dx += (double)f->weights[o * f->in_size + i] * (double)dy;
                    }
                    bnns_write_elem(in_delta, NULL, b * id_s + i, (float)dx);
                }
            }
        }
        return 0;
    }
    if (in_delta && in_delta->data) {
        size_t n = bnns_desc_elem_count(in_delta);
        size_t n_od = bnns_desc_elem_count(out_delta);
        for (size_t i = 0; i < n; i++) {
            float dy = (n_od > 0) ? bnns_read_elem(out_delta, NULL, i % n_od) : 0.0f;
            bnns_write_elem(in_delta, NULL, i, dy);
        }
    }
    return 0;
}

void BNNSFilterDestroy(BNNSFilter filter) {
    ACCEL_LOG("filter=%p", filter);
    if (!filter) return;
    BNNSFilterImpl *f = (BNNSFilterImpl *)filter;
    if (f->magic != BNNS_FILTER_MAGIC) return;
    f->magic = 0;
    free(f->weights);
    free(f->bias);
    free(f);
}
