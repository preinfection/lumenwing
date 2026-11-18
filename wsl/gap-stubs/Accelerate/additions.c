#define _POSIX_C_SOURCE 200809L
#include "accelerate_internal.h"

#include <float.h>
#include <limits.h>
#include <stdarg.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

/* ============================================================================
 * 0. Global Telemetry & Structured Logging
 * ============================================================================ */

_Atomic uint64_t g_accel_call_count = 0;
_Atomic int g_accel_log_state = -1;

void AccelerateStubSetLoggingEnabled(bool enabled) {
    atomic_store_explicit(&g_accel_log_state, enabled ? 1 : 0, memory_order_relaxed);
}

bool AccelerateStubIsLoggingEnabled(void) {
    return accel_logging_enabled();
}

uint64_t AccelerateStubGetCallCount(void) {
    return atomic_load_explicit(&g_accel_call_count, memory_order_relaxed);
}

void AccelerateStubResetCallCount(void) {
    atomic_store_explicit(&g_accel_call_count, 0ULL, memory_order_relaxed);
}

void accel_trace_log(const char *func, const char *fmt, ...) {
    char buf[512];
    int n = snprintf(buf, sizeof(buf), "[Accelerate-gap] %s: ", func ? func : "?");
    if (n < 0) return;
    size_t off = (size_t)n < sizeof(buf) ? (size_t)n : sizeof(buf) - 1;
    if (fmt && fmt[0]) {
        va_list ap;
        va_start(ap, fmt);
        int m = vsnprintf(buf + off, sizeof(buf) - off, fmt, ap);
        va_end(ap);
        if (m > 0) {
            off += (size_t)m;
            if (off >= sizeof(buf)) off = sizeof(buf) - 1;
        }
    }
    if (off + 1 < sizeof(buf)) {
        buf[off++] = '\n';
        buf[off] = '\0';
    } else {
        buf[sizeof(buf) - 2] = '\n';
        buf[sizeof(buf) - 1] = '\0';
    }
    fputs(buf, stderr);
}

#define IDX(i, stride) ((ptrdiff_t)(i) * (ptrdiff_t)(stride))

/* ============================================================================
 * 1. vDSP Vector-Vector & Vector-Scalar Arithmetic
 * ============================================================================ */

void vDSP_vadd(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu IA=%ld IB=%ld IC=%ld", N, IA, IB, IC);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] + B[IDX(i, IB)];
    }
}

void vDSP_vaddD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] + B[IDX(i, IB)];
    }
}

/* Caution per Apple vDSP.h: first parameter is B, second is A; computes C[n] = A[n] - B[n]. */
void vDSP_vsub(const float *B, vDSP_Stride IB, const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] - B[IDX(i, IB)];
    }
}

void vDSP_vsubD(const double *B, vDSP_Stride IB, const double *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] - B[IDX(i, IB)];
    }
}

void vDSP_vmul(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] * B[IDX(i, IB)];
    }
}

void vDSP_vmulD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] * B[IDX(i, IB)];
    }
}

/* Caution per Apple vDSP.h: first parameter is B (divisor), second is A (dividend); computes C[n] = A[n] / B[n]. */
void vDSP_vdiv(const float *B, vDSP_Stride IB, const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] / B[IDX(i, IB)];
    }
}

void vDSP_vdivD(const double *B, vDSP_Stride IB, const double *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] / B[IDX(i, IB)];
    }
}

void vDSP_vsadd(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    float s = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] + s;
    }
}

void vDSP_vsaddD(const double *A, vDSP_Stride IA, const double *B, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    double s = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] + s;
    }
}

void vDSP_vsaddi(const int *A, vDSP_Stride IA, const int *B, int *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    int64_t s = (int64_t)(*B);
    for (vDSP_Length i = 0; i < N; i++) {
        int64_t v = (int64_t)A[IDX(i, IA)] + s;
        if (v > INT_MAX) v = INT_MAX;
        if (v < INT_MIN) v = INT_MIN;
        C[IDX(i, IC)] = (int)v;
    }
}

void vDSP_vsmul(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    float s = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] * s;
    }
}

void vDSP_vsmulD(const double *A, vDSP_Stride IA, const double *B, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    double s = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] * s;
    }
}

void vDSP_vsdiv(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    float s = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] / s;
    }
}

void vDSP_vsdivD(const double *A, vDSP_Stride IA, const double *B, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    double s = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = A[IDX(i, IA)] / s;
    }
}

void vDSP_svdiv(const float *A, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    float s = *A;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = s / B[IDX(i, IB)];
    }
}

/* Compound fused arithmetic */
void vDSP_vasm(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, const float *C, float *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    float c = *C;
    for (vDSP_Length i = 0; i < N; i++) {
        D[IDX(i, ID)] = (A[IDX(i, IA)] + B[IDX(i, IB)]) * c;
    }
}

void vDSP_vma(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, const float *C, vDSP_Stride IC, float *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    for (vDSP_Length i = 0; i < N; i++) {
        D[IDX(i, ID)] = fmaf(A[IDX(i, IA)], B[IDX(i, IB)], C[IDX(i, IC)]);
    }
}

void vDSP_vmma(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, const float *C, vDSP_Stride IC, const float *D, vDSP_Stride ID, float *E, vDSP_Stride IE, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D || !E) return;
    for (vDSP_Length i = 0; i < N; i++) {
        E[IDX(i, IE)] = A[IDX(i, IA)] * B[IDX(i, IB)] + C[IDX(i, IC)] * D[IDX(i, ID)];
    }
}

void vDSP_vmmaD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, const double *C, vDSP_Stride IC, const double *D, vDSP_Stride ID, double *E, vDSP_Stride IE, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D || !E) return;
    for (vDSP_Length i = 0; i < N; i++) {
        E[IDX(i, IE)] = A[IDX(i, IA)] * B[IDX(i, IB)] + C[IDX(i, IC)] * D[IDX(i, ID)];
    }
}

void vDSP_vsma(const float *A, vDSP_Stride IA, const float *B, const float *C, vDSP_Stride IC, float *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    float b = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        D[IDX(i, ID)] = fmaf(A[IDX(i, IA)], b, C[IDX(i, IC)]);
    }
}

void vDSP_vsmsa(const float *A, vDSP_Stride IA, const float *B, const float *C, float *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    float b = *B;
    float c = *C;
    for (vDSP_Length i = 0; i < N; i++) {
        D[IDX(i, ID)] = fmaf(A[IDX(i, IA)], b, c);
    }
}

void vDSP_vsmsaD(const double *A, vDSP_Stride IA, const double *B, const double *C, double *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    double b = *B;
    double c = *C;
    for (vDSP_Length i = 0; i < N; i++) {
        D[IDX(i, ID)] = fma(A[IDX(i, IA)], b, c);
    }
}

void vDSP_vsmsma(const float *A, vDSP_Stride IA, const float *B, const float *C, vDSP_Stride IC, const float *D, float *E, vDSP_Stride IE, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D || !E) return;
    float b = *B;
    float d = *D;
    for (vDSP_Length i = 0; i < N; i++) {
        E[IDX(i, IE)] = A[IDX(i, IA)] * b + C[IDX(i, IC)] * d;
    }
}

void vDSP_vsmsmaD(const double *A, vDSP_Stride IA, const double *B, const double *C, vDSP_Stride IC, const double *D, double *E, vDSP_Stride IE, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D || !E) return;
    double b = *B;
    double d = *D;
    for (vDSP_Length i = 0; i < N; i++) {
        E[IDX(i, IE)] = A[IDX(i, IA)] * b + C[IDX(i, IC)] * d;
    }
}

/* ============================================================================
 * 2. Reductions, Extrema, and Normalization
 * ============================================================================ */

void vDSP_dotpr(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    double acc = 0.0;
    if (A && B) {
        for (vDSP_Length i = 0; i < N; i++) {
            acc += (double)A[IDX(i, IA)] * (double)B[IDX(i, IB)];
        }
    }
    *C = (float)acc;
}

void vDSP_dotprD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    long double acc = 0.0L;
    if (A && B) {
        for (vDSP_Length i = 0; i < N; i++) {
            acc += (long double)A[IDX(i, IA)] * (long double)B[IDX(i, IB)];
        }
    }
    *C = (double)acc;
}

void vDSP_distancesq(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    double acc = 0.0;
    if (A && B) {
        for (vDSP_Length i = 0; i < N; i++) {
            double diff = (double)A[IDX(i, IA)] - (double)B[IDX(i, IB)];
            acc += diff * diff;
        }
    }
    *C = (float)acc;
}

void vDSP_sve(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    double acc = 0.0;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) acc += (double)A[IDX(i, IA)];
    }
    *C = (float)acc;
}

void vDSP_sveD(const double *A, vDSP_Stride IA, double *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    long double acc = 0.0L;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) acc += (long double)A[IDX(i, IA)];
    }
    *C = (double)acc;
}

void vDSP_svemg(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    double acc = 0.0;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) acc += fabs((double)A[IDX(i, IA)]);
    }
    *C = (float)acc;
}

void vDSP_svesq(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    double acc = 0.0;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            double v = (double)A[IDX(i, IA)];
            acc += v * v;
        }
    }
    *C = (float)acc;
}

void vDSP_svesqD(const double *A, vDSP_Stride IA, double *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    long double acc = 0.0L;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            long double v = (long double)A[IDX(i, IA)];
            acc += v * v;
        }
    }
    *C = (double)acc;
}

void vDSP_meanv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    if (N == 0 || !A) { *C = NAN; return; }
    double acc = 0.0;
    for (vDSP_Length i = 0; i < N; i++) acc += (double)A[IDX(i, IA)];
    *C = (float)(acc / (double)N);
}

void vDSP_measqv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    if (N == 0 || !A) { *C = NAN; return; }
    double acc = 0.0;
    for (vDSP_Length i = 0; i < N; i++) {
        double v = (double)A[IDX(i, IA)];
        acc += v * v;
    }
    *C = (float)(acc / (double)N);
}

void vDSP_rmsqv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    if (N == 0 || !A) { *C = NAN; return; }
    double acc = 0.0;
    for (vDSP_Length i = 0; i < N; i++) {
        double v = (double)A[IDX(i, IA)];
        acc += v * v;
    }
    *C = (float)sqrt(acc / (double)N);
}

void vDSP_normalize(const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, float *Mean, float *StandardDeviation, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || N == 0) {
        if (Mean) *Mean = NAN;
        if (StandardDeviation) *StandardDeviation = NAN;
        return;
    }
    double sum = 0.0;
    for (vDSP_Length i = 0; i < N; i++) sum += (double)A[IDX(i, IA)];
    double mean = sum / (double)N;
    double sq_sum = 0.0;
    for (vDSP_Length i = 0; i < N; i++) {
        double d = (double)A[IDX(i, IA)] - mean;
        sq_sum += d * d;
    }
    double std_dev = sqrt(sq_sum / (double)N);
    if (Mean) *Mean = (float)mean;
    if (StandardDeviation) *StandardDeviation = (float)std_dev;
    if (C) {
        if (std_dev > 0.0) {
            double inv = 1.0 / std_dev;
            for (vDSP_Length i = 0; i < N; i++) {
                C[IDX(i, IC)] = (float)(((double)A[IDX(i, IA)] - mean) * inv);
            }
        } else {
            for (vDSP_Length i = 0; i < N; i++) {
                C[IDX(i, IC)] = 0.0f;
            }
        }
    }
}

void vDSP_maxv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    float best = -INFINITY;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            float v = A[IDX(i, IA)];
            if (v > best) best = v;
        }
    }
    *C = best;
}

void vDSP_maxvD(const double *A, vDSP_Stride IA, double *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    double best = -INFINITY;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            double v = A[IDX(i, IA)];
            if (v > best) best = v;
        }
    }
    *C = best;
}

void vDSP_maxvi(const float *A, vDSP_Stride IA, float *C, vDSP_Length *I, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    float best = -INFINITY;
    vDSP_Length best_idx = 0;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            float v = A[IDX(i, IA)];
            if (v > best) {
                best = v;
                best_idx = (vDSP_Length)IDX(i, IA);
            }
        }
    }
    if (C) *C = best;
    if (I) *I = best_idx;
}

void vDSP_maxviD(const double *A, vDSP_Stride IA, double *C, vDSP_Length *I, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    double best = -INFINITY;
    vDSP_Length best_idx = 0;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            double v = A[IDX(i, IA)];
            if (v > best) {
                best = v;
                best_idx = (vDSP_Length)IDX(i, IA);
            }
        }
    }
    if (C) *C = best;
    if (I) *I = best_idx;
}

void vDSP_maxmgv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    float best = -INFINITY;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            float v = fabsf(A[IDX(i, IA)]);
            if (v > best) best = v;
        }
    }
    *C = best;
}

void vDSP_maxmgvi(const float *A, vDSP_Stride IA, float *C, vDSP_Length *I, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    float best = -INFINITY;
    vDSP_Length best_idx = 0;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            float v = fabsf(A[IDX(i, IA)]);
            if (v > best) {
                best = v;
                best_idx = (vDSP_Length)IDX(i, IA);
            }
        }
    }
    if (C) *C = best;
    if (I) *I = best_idx;
}

void vDSP_minv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    float best = INFINITY;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            float v = A[IDX(i, IA)];
            if (v < best) best = v;
        }
    }
    *C = best;
}

void vDSP_minvD(const double *A, vDSP_Stride IA, double *C, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    double best = INFINITY;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            double v = A[IDX(i, IA)];
            if (v < best) best = v;
        }
    }
    *C = best;
}

void vDSP_minvi(const float *A, vDSP_Stride IA, float *C, vDSP_Length *I, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    float best = INFINITY;
    vDSP_Length best_idx = 0;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            float v = A[IDX(i, IA)];
            if (v < best) {
                best = v;
                best_idx = (vDSP_Length)IDX(i, IA);
            }
        }
    }
    if (C) *C = best;
    if (I) *I = best_idx;
}

void vDSP_minviD(const double *A, vDSP_Stride IA, double *C, vDSP_Length *I, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    double best = INFINITY;
    vDSP_Length best_idx = 0;
    if (A) {
        for (vDSP_Length i = 0; i < N; i++) {
            double v = A[IDX(i, IA)];
            if (v < best) {
                best = v;
                best_idx = (vDSP_Length)IDX(i, IA);
            }
        }
    }
    if (C) *C = best;
    if (I) *I = best_idx;
}

/* ============================================================================
 * 3. Unary, Elementwise Min/Max, Clipping, Thresholding, Fill, Ramp, Sort
 * ============================================================================ */

void vDSP_vabs(const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = fabsf(A[IDX(i, IA)]);
}

void vDSP_vneg(const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = -A[IDX(i, IA)];
}

void vDSP_vmax(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        float a = A[IDX(i, IA)], b = B[IDX(i, IB)];
        C[IDX(i, IC)] = (a >= b) ? a : b;
    }
}

void vDSP_vmaxD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        double a = A[IDX(i, IA)], b = B[IDX(i, IB)];
        C[IDX(i, IC)] = (a >= b) ? a : b;
    }
}

void vDSP_vmin(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        float a = A[IDX(i, IA)], b = B[IDX(i, IB)];
        C[IDX(i, IC)] = (a <= b) ? a : b;
    }
}

void vDSP_vminD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        double a = A[IDX(i, IA)], b = B[IDX(i, IB)];
        C[IDX(i, IC)] = (a <= b) ? a : b;
    }
}

void vDSP_vclip(const float *A, vDSP_Stride IA, const float *B, const float *C, float *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    float lo = *B, hi = *C;
    for (vDSP_Length i = 0; i < N; i++) {
        float v = A[IDX(i, IA)];
        if (v < lo) v = lo;
        else if (v > hi) v = hi;
        D[IDX(i, ID)] = v;
    }
}

void vDSP_vclipD(const double *A, vDSP_Stride IA, const double *B, const double *C, double *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    double lo = *B, hi = *C;
    for (vDSP_Length i = 0; i < N; i++) {
        double v = A[IDX(i, IA)];
        if (v < lo) v = lo;
        else if (v > hi) v = hi;
        D[IDX(i, ID)] = v;
    }
}

void vDSP_vlimD(const double *A, vDSP_Stride IA, const double *B, const double *C, double *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    double b = *B, c = *C;
    for (vDSP_Length i = 0; i < N; i++) {
        D[IDX(i, ID)] = (b <= A[IDX(i, IA)]) ? +c : -c;
    }
}

void vDSP_vthr(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    float b = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        float v = A[IDX(i, IA)];
        C[IDX(i, IC)] = (b <= v) ? v : b;
    }
}

void vDSP_vthres(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    float b = *B;
    for (vDSP_Length i = 0; i < N; i++) {
        float v = A[IDX(i, IA)];
        C[IDX(i, IC)] = (b <= v) ? v : 0.0f;
    }
}

void vDSP_vclr(float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = 0.0f;
}

void vDSP_vclrD(double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = 0.0;
}

void vDSP_vfill(const float *A, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    float v = *A;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = v;
}

void vDSP_vfilli(const int *A, int *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    int v = *A;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = v;
}

void vDSP_vramp(const float *A, const float *B, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C) return;
    double start = (double)(*A);
    double step = (double)(*B);
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = (float)(start + (double)i * step);
    }
}

void vDSP_vrampmul(const float *I, vDSP_Stride IS, float *Start, const float *Step, float *O, vDSP_Stride OS, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!I || !Start || !Step || !O) return;
    double s0 = (double)(*Start);
    double st = (double)(*Step);
    for (vDSP_Length i = 0; i < N; i++) {
        O[IDX(i, OS)] = (float)((double)I[IDX(i, IS)] * (s0 + (double)i * st));
    }
    *Start = (float)(s0 + (double)N * st);
}

void vDSP_vrampmuladd(const float *I, vDSP_Stride IS, float *Start, const float *Step, float *O, vDSP_Stride OS, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!I || !Start || !Step || !O) return;
    double s0 = (double)(*Start);
    double st = (double)(*Step);
    for (vDSP_Length i = 0; i < N; i++) {
        O[IDX(i, OS)] += (float)((double)I[IDX(i, IS)] * (s0 + (double)i * st));
    }
    *Start = (float)(s0 + (double)N * st);
}

void vDSP_vrvrs(float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!C || N < 2) return;
    for (vDSP_Length i = 0; i < N / 2; i++) {
        ptrdiff_t lo = IDX(i, IC);
        ptrdiff_t hi = IDX(N - 1 - i, IC);
        float tmp = C[lo];
        C[lo] = C[hi];
        C[hi] = tmp;
    }
}

/* Thread-safe iterative merge sort for vDSP_vsorti (preserves stability) */
void vDSP_vsorti(const float *C, vDSP_Length *I, vDSP_Length *Temporary, vDSP_Length N, int Order) {
    ACCEL_LOG("N=%lu Order=%d", N, Order);
    if (!C || !I || N < 2) return;
    bool owned = false;
    vDSP_Length *tmp = Temporary;
    if (!tmp) {
        tmp = (vDSP_Length *)malloc(N * sizeof(vDSP_Length));
        if (!tmp) return;
        owned = true;
    }
    vDSP_Length *src = I;
    vDSP_Length *dst = tmp;
    for (vDSP_Length width = 1; width < N; width *= 2) {
        for (vDSP_Length left = 0; left < N; left += 2 * width) {
            vDSP_Length mid = (left + width < N) ? (left + width) : N;
            vDSP_Length right = (left + 2 * width < N) ? (left + 2 * width) : N;
            vDSP_Length p = left, q = mid, k = left;
            while (p < mid && q < right) {
                float vp = C[src[p]];
                float vq = C[src[q]];
                bool take_left = (Order >= 0) ? (vp <= vq) : (vp >= vq);
                dst[k++] = take_left ? src[p++] : src[q++];
            }
            while (p < mid) dst[k++] = src[p++];
            while (q < right) dst[k++] = src[q++];
        }
        vDSP_Length *swap = src;
        src = dst;
        dst = swap;
    }
    if (src != I) {
        memcpy(I, src, N * sizeof(vDSP_Length));
    }
    if (owned) free(tmp);
}

void vDSP_vsort(float *C, vDSP_Length N, int Order) {
    ACCEL_LOG("N=%lu Order=%d", N, Order);
    if (!C || N < 2) return;
    vDSP_Length *idx = (vDSP_Length *)malloc(N * sizeof(vDSP_Length));
    float *copy = (float *)malloc(N * sizeof(float));
    if (!idx || !copy) {
        free(idx);
        free(copy);
        return;
    }
    for (vDSP_Length i = 0; i < N; i++) {
        idx[i] = i;
        copy[i] = C[i];
    }
    vDSP_vsorti(copy, idx, NULL, N, Order);
    for (vDSP_Length i = 0; i < N; i++) C[i] = copy[idx[i]];
    free(idx);
    free(copy);
}

/* ============================================================================
 * 4. Type Conversions & Interpolation
 * ============================================================================ */

void vDSP_vdpsp(const double *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = (float)A[IDX(i, IA)];
}

void vDSP_vspdp(const float *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = (double)A[IDX(i, IA)];
}

static inline char sat_s8_trunc(double v) {
    if (isnan(v)) return 0;
    double t = trunc(v);
    if (t >= 127.0) return 127;
    if (t <= -128.0) return -128;
    return (char)(int)t;
}

static inline char sat_s8_rint(double v) {
    if (isnan(v)) return 0;
    double r = rint(v);
    if (r >= 127.0) return 127;
    if (r <= -128.0) return -128;
    return (char)(int)r;
}

static inline unsigned char sat_u8_trunc(double v) {
    if (!(v > 0.0)) return 0;
    double t = trunc(v);
    if (t >= 255.0) return 255;
    return (unsigned char)(unsigned int)t;
}

static inline unsigned char sat_u8_rint(double v) {
    if (!(v > 0.0)) return 0;
    double r = rint(v);
    if (r >= 255.0) return 255;
    return (unsigned char)(unsigned int)r;
}

static inline short sat_s16_trunc(double v) {
    if (isnan(v)) return 0;
    double t = trunc(v);
    if (t >= 32767.0) return 32767;
    if (t <= -32768.0) return -32768;
    return (short)(int)t;
}

static inline int sat_s32_trunc(double v) {
    if (isnan(v)) return 0;
    double t = trunc(v);
    if (t >= (double)INT_MAX) return INT_MAX;
    if (t <= (double)INT_MIN) return INT_MIN;
    return (int)t;
}

static inline int sat_s32_rint(double v) {
    if (isnan(v)) return 0;
    double r = rint(v);
    if (r >= (double)INT_MAX) return INT_MAX;
    if (r <= (double)INT_MIN) return INT_MIN;
    return (int)r;
}

void vDSP_vfix8(const float *A, vDSP_Stride IA, char *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_s8_trunc((double)A[IDX(i, IA)]);
}

void vDSP_vfix8D(const double *A, vDSP_Stride IA, char *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_s8_trunc(A[IDX(i, IA)]);
}

void vDSP_vfix16(const float *A, vDSP_Stride IA, short *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_s16_trunc((double)A[IDX(i, IA)]);
}

void vDSP_vfix32(const float *A, vDSP_Stride IA, int *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_s32_trunc((double)A[IDX(i, IA)]);
}

void vDSP_vfix32D(const double *A, vDSP_Stride IA, int *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_s32_trunc(A[IDX(i, IA)]);
}

void vDSP_vfixr8(const float *A, vDSP_Stride IA, char *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_s8_rint((double)A[IDX(i, IA)]);
}

void vDSP_vfixr32(const float *A, vDSP_Stride IA, int *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_s32_rint((double)A[IDX(i, IA)]);
}

void vDSP_vfixu8(const float *A, vDSP_Stride IA, unsigned char *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_u8_trunc((double)A[IDX(i, IA)]);
}

void vDSP_vfixru8(const float *A, vDSP_Stride IA, unsigned char *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = sat_u8_rint((double)A[IDX(i, IA)]);
}

void vDSP_vflt8(const char *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = (float)(signed char)A[IDX(i, IA)];
}

void vDSP_vflt8D(const char *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = (double)(signed char)A[IDX(i, IA)];
}

void vDSP_vfltu8(const unsigned char *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = (float)A[IDX(i, IA)];
}

void vDSP_vflt16(const short *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = (float)A[IDX(i, IA)];
}

void vDSP_vflt32(const int *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = (float)A[IDX(i, IA)];
}

void vDSP_vflt32D(const int *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !C) return;
    for (vDSP_Length i = 0; i < N; i++) C[IDX(i, IC)] = (double)A[IDX(i, IA)];
}

void vDSP_vintb(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, const float *C, float *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    float t = *C;
    for (vDSP_Length i = 0; i < N; i++) {
        float a = A[IDX(i, IA)];
        float b = B[IDX(i, IB)];
        D[IDX(i, ID)] = a + t * (b - a);
    }
}

void vDSP_vlint(const float *A, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N, vDSP_Length M) {
    ACCEL_LOG("N=%lu M=%lu", N, M);
    (void)M;
    if (!A || !B || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        float b = B[IDX(i, IB)];
        long q = (long)truncf(b);
        float r = b - (float)q;
        if (q < 0) { q = 0; r = 0.0f; }
        C[IDX(i, IC)] = A[q] + r * (A[q + 1] - A[q]);
    }
}

void vDSP_vtabi(const float *A, vDSP_Stride IA, const float *S1, const float *S2, const float *C, vDSP_Length M, float *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu M=%lu", N, M);
    if (!A || !S1 || !S2 || !C || !D || M == 0) return;
    float s1 = *S1, s2 = *S2;
    for (vDSP_Length i = 0; i < N; i++) {
        float p = s1 * A[IDX(i, IA)] + s2;
        if (p <= 0.0f || M == 1) {
            D[IDX(i, ID)] = C[0];
        } else if (p < (float)(M - 1)) {
            vDSP_Length q = (vDSP_Length)truncf(p);
            float r = p - (float)q;
            D[IDX(i, ID)] = (1.0f - r) * C[q] + r * C[q + 1];
        } else {
            D[IDX(i, ID)] = C[M - 1];
        }
    }
}

/* ============================================================================
 * 5. Matrix, Convolution, Windowing, and Split-Complex Operations
 * ============================================================================ */

void vDSP_mmul(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length M, vDSP_Length N, vDSP_Length P) {
    ACCEL_LOG("M=%lu N=%lu P=%lu", M, N, P);
    if (!A || !B || !C) return;
    for (vDSP_Length m = 0; m < M; m++) {
        for (vDSP_Length n = 0; n < N; n++) {
            double sum = 0.0;
            for (vDSP_Length p = 0; p < P; p++) {
                sum += (double)A[IDX(m * P + p, IA)] * (double)B[IDX(p * N + n, IB)];
            }
            C[IDX(m * N + n, IC)] = (float)sum;
        }
    }
}

/* Apple vDSP_mtrans: A has N rows, M columns; C receives M rows, N columns. */
void vDSP_mtrans(const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length M, vDSP_Length N) {
    ACCEL_LOG("M=%lu N=%lu", M, N);
    if (!A || !C) return;
    if (A == C) {
        float *tmp = (float *)malloc(M * N * sizeof(float));
        if (!tmp) return;
        for (vDSP_Length r = 0; r < M; r++) {
            for (vDSP_Length c = 0; c < N; c++) {
                tmp[r * N + c] = A[IDX(c * M + r, IA)];
            }
        }
        for (vDSP_Length k = 0; k < M * N; k++) C[IDX(k, IC)] = tmp[k];
        free(tmp);
        return;
    }
    for (vDSP_Length r = 0; r < M; r++) {
        for (vDSP_Length c = 0; c < N; c++) {
            C[IDX(r * N + c, IC)] = A[IDX(c * M + r, IA)];
        }
    }
}

void vDSP_conv(const float *A, vDSP_Stride IA, const float *F, vDSP_Stride IF, float *C, vDSP_Stride IC, vDSP_Length N, vDSP_Length P) {
    ACCEL_LOG("N=%lu P=%lu IF=%ld", N, P, IF);
    if (!A || !F || !C) return;
    for (vDSP_Length n = 0; n < N; n++) {
        double sum = 0.0;
        for (vDSP_Length p = 0; p < P; p++) {
            sum += (double)A[IDX(n + p, IA)] * (double)F[IDX(p, IF)];
        }
        C[IDX(n, IC)] = (float)sum;
    }
}

void vDSP_hann_window(float *C, vDSP_Length N, int Flag) {
    ACCEL_LOG("N=%lu Flag=%d", N, Flag);
    if (!C || N == 0) return;
    vDSP_Length out_len = (Flag & vDSP_HALF_WINDOW) ? ((N + 1) / 2) : N;
    double scale = (Flag & vDSP_HANN_NORM) ? 0.816496580927726 : 0.5;
    for (vDSP_Length n = 0; n < out_len; n++) {
        C[n] = (float)(scale * (1.0 - cos(2.0 * M_PI * (double)n / (double)N)));
    }
}

void vDSP_hamm_window(float *C, vDSP_Length N, int Flag) {
    ACCEL_LOG("N=%lu Flag=%d", N, Flag);
    if (!C || N == 0) return;
    vDSP_Length out_len = (Flag & vDSP_HALF_WINDOW) ? ((N + 1) / 2) : N;
    for (vDSP_Length n = 0; n < out_len; n++) {
        C[n] = (float)(0.54 - 0.46 * cos(2.0 * M_PI * (double)n / (double)N));
    }
}

void vDSP_blkman_window(float *C, vDSP_Length N, int Flag) {
    ACCEL_LOG("N=%lu Flag=%d", N, Flag);
    if (!C || N == 0) return;
    vDSP_Length out_len = (Flag & vDSP_HALF_WINDOW) ? ((N + 1) / 2) : N;
    for (vDSP_Length n = 0; n < out_len; n++) {
        double a = 2.0 * M_PI * (double)n / (double)N;
        C[n] = (float)(0.42 - 0.5 * cos(a) + 0.08 * cos(2.0 * a));
    }
}

void vDSP_ctoz(const DSPComplex *C, vDSP_Stride IC, const DSPSplitComplex *Z, vDSP_Stride IZ, vDSP_Length N) {
    ACCEL_LOG("N=%lu IC=%ld IZ=%ld", N, IC, IZ);
    if (!C || !Z || !Z->realp || !Z->imagp) return;
    const float *cf = (const float *)C;
    for (vDSP_Length i = 0; i < N; i++) {
        /* Note: In Apple vDSP_ctoz, IC is stride in floats (typically 2 for contiguous DSPComplex). */
        ptrdiff_t ci = IDX(i, IC);
        Z->realp[IDX(i, IZ)] = cf[ci];
        Z->imagp[IDX(i, IZ)] = cf[ci + 1];
    }
}

void vDSP_ztoc(const DSPSplitComplex *Z, vDSP_Stride IZ, DSPComplex *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu IZ=%ld IC=%ld", N, IZ, IC);
    if (!Z || !Z->realp || !Z->imagp || !C) return;
    float *cf = (float *)C;
    for (vDSP_Length i = 0; i < N; i++) {
        ptrdiff_t ci = IDX(i, IC);
        cf[ci]     = Z->realp[IDX(i, IZ)];
        cf[ci + 1] = Z->imagp[IDX(i, IZ)];
    }
}

void vDSP_zvabs(const DSPSplitComplex *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !A->realp || !A->imagp || !C) return;
    for (vDSP_Length i = 0; i < N; i++) {
        C[IDX(i, IC)] = hypotf(A->realp[IDX(i, IA)], A->imagp[IDX(i, IA)]);
    }
}

void vDSP_zvma(const DSPSplitComplex *A, vDSP_Stride IA, const DSPSplitComplex *B, vDSP_Stride IB, const DSPSplitComplex *C, vDSP_Stride IC, const DSPSplitComplex *D, vDSP_Stride ID, vDSP_Length N) {
    ACCEL_LOG("N=%lu", N);
    if (!A || !B || !C || !D) return;
    for (vDSP_Length i = 0; i < N; i++) {
        float ar = A->realp[IDX(i, IA)], ai = A->imagp[IDX(i, IA)];
        float br = B->realp[IDX(i, IB)], bi = B->imagp[IDX(i, IB)];
        float cr = C->realp[IDX(i, IC)], ci = C->imagp[IDX(i, IC)];
        D->realp[IDX(i, ID)] = (ar * br - ai * bi) + cr;
        D->imagp[IDX(i, ID)] = (ar * bi + ai * br) + ci;
    }
}

void vDSP_zvmul(const DSPSplitComplex *A, vDSP_Stride IA, const DSPSplitComplex *B, vDSP_Stride IB, const DSPSplitComplex *C, vDSP_Stride IC, vDSP_Length N, int Conjugate) {
    ACCEL_LOG("N=%lu Conj=%d", N, Conjugate);
    if (!A || !B || !C) return;
    float sgn = (Conjugate < 0) ? -1.0f : 1.0f;
    for (vDSP_Length i = 0; i < N; i++) {
        float ar = A->realp[IDX(i, IA)];
        float ai = sgn * A->imagp[IDX(i, IA)];
        float br = B->realp[IDX(i, IB)];
        float bi = B->imagp[IDX(i, IB)];
        C->realp[IDX(i, IC)] = ar * br - ai * bi;
        C->imagp[IDX(i, IC)] = ar * bi + ai * br;
    }
}

/* ============================================================================
 * 6. FFT, General DFT (zop / zrop), and Cascaded Biquad IIR Filters
 * ============================================================================ */

struct OpaqueFFTSetup {
    vDSP_Length max_log2n;
};

static void radix2_fft_inplace(double *re, double *im, size_t n, int dir_sign) {
    for (size_t i = 1, j = 0; i < n; i++) {
        size_t bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) {
            double tr = re[i]; re[i] = re[j]; re[j] = tr;
            double ti = im[i]; im[i] = im[j]; im[j] = ti;
        }
    }
    for (size_t len = 2; len <= n; len <<= 1) {
        double ang = (double)(-dir_sign) * 2.0 * M_PI / (double)len;
        double wlen_r = cos(ang);
        double wlen_i = sin(ang);
        for (size_t i = 0; i < n; i += len) {
            double wr = 1.0, wi = 0.0;
            size_t half = len >> 1;
            for (size_t j = 0; j < half; j++) {
                double ur = re[i + j], ui = im[i + j];
                double vr = re[i + j + half] * wr - im[i + j + half] * wi;
                double vi = re[i + j + half] * wi + im[i + j + half] * wr;
                re[i + j] = ur + vr;
                im[i + j] = ui + vi;
                re[i + j + half] = ur - vr;
                im[i + j + half] = ui - vi;
                double nwr = wr * wlen_r - wi * wlen_i;
                wi = wr * wlen_i + wi * wlen_r;
                wr = nwr;
            }
        }
    }
}

FFTSetup vDSP_create_fftsetup(vDSP_Length Log2n, FFTRadix Radix) {
    ACCEL_LOG("Log2n=%lu Radix=%d", Log2n, Radix);
    (void)Radix;
    if (Log2n > 28) return NULL;
    struct OpaqueFFTSetup *s = (struct OpaqueFFTSetup *)calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->max_log2n = Log2n;
    return s;
}

void vDSP_destroy_fftsetup(FFTSetup setup) {
    ACCEL_LOG("setup=%p", (void *)setup);
    free(setup);
}

void vDSP_fft_zip(FFTSetup setup, const DSPSplitComplex *C, vDSP_Stride IC, vDSP_Length Log2N, FFTDirection Direction) {
    ACCEL_LOG("Log2N=%lu Dir=%d", Log2N, Direction);
    if (!setup || !C || !C->realp || !C->imagp || Log2N > setup->max_log2n) return;
    size_t n = (size_t)1u << Log2N;
    double *re = (double *)malloc(n * sizeof(double));
    double *im = (double *)malloc(n * sizeof(double));
    if (!re || !im) { free(re); free(im); return; }
    for (size_t i = 0; i < n; i++) {
        re[i] = (double)C->realp[IDX(i, IC)];
        im[i] = (double)C->imagp[IDX(i, IC)];
    }
    radix2_fft_inplace(re, im, n, (Direction >= 0) ? +1 : -1);
    for (size_t i = 0; i < n; i++) {
        C->realp[IDX(i, IC)] = (float)re[i];
        C->imagp[IDX(i, IC)] = (float)im[i];
    }
    free(re);
    free(im);
}

struct vDSP_DFT_SetupStruct {
    vDSP_Length length;
    vDSP_DFT_Direction direction;
    bool is_real;
    bool is_pow2;
};

static bool is_valid_dft_len(vDSP_Length n, bool is_real) {
    if (n == 0) return false;
    if ((n & (n - 1)) == 0) return !is_real || n >= 8;
    /* Apple vDSP_DFT supports f * 2^k where f in {1, 3, 5, 15}. */
    vDSP_Length rem = n;
    while ((rem & 1u) == 0) rem >>= 1;
    return (rem == 1 || rem == 3 || rem == 5 || rem == 15);
}

vDSP_DFT_Setup vDSP_DFT_zop_CreateSetup(vDSP_DFT_Setup Previous, vDSP_Length Length, vDSP_DFT_Direction Direction) {
    ACCEL_LOG("Length=%lu Dir=%d", Length, Direction);
    (void)Previous;
    if (!is_valid_dft_len(Length, false)) return NULL;
    struct vDSP_DFT_SetupStruct *s = (struct vDSP_DFT_SetupStruct *)calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->length = Length;
    s->direction = (Direction >= 0) ? +1 : -1;
    s->is_real = false;
    s->is_pow2 = (Length & (Length - 1)) == 0;
    return s;
}

vDSP_DFT_Setup vDSP_DFT_zrop_CreateSetup(vDSP_DFT_Setup Previous, vDSP_Length Length, vDSP_DFT_Direction Direction) {
    ACCEL_LOG("Length=%lu Dir=%d", Length, Direction);
    (void)Previous;
    if ((Length & 1u) != 0 || !is_valid_dft_len(Length, true)) return NULL;
    struct vDSP_DFT_SetupStruct *s = (struct vDSP_DFT_SetupStruct *)calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->length = Length;
    s->direction = (Direction >= 0) ? +1 : -1;
    s->is_real = true;
    s->is_pow2 = (Length & (Length - 1)) == 0;
    return s;
}

void vDSP_DFT_DestroySetup(vDSP_DFT_Setup Setup) {
    ACCEL_LOG("Setup=%p", (void *)Setup);
    free(Setup);
}

void vDSP_DFT_Execute(const struct vDSP_DFT_SetupStruct *Setup, const float *Ir, const float *Ii, float *Or, float *Oi) {
    ACCEL_LOG("Setup=%p", (const void *)Setup);
    if (!Setup || !Ir || !Ii || !Or || !Oi) return;
    size_t N = Setup->length;

    if (!Setup->is_real) {
        double *re = (double *)malloc(N * sizeof(double));
        double *im = (double *)malloc(N * sizeof(double));
        if (!re || !im) { free(re); free(im); return; }
        if (Setup->is_pow2) {
            for (size_t i = 0; i < N; i++) {
                re[i] = (double)Ir[i];
                im[i] = (double)Ii[i];
            }
            radix2_fft_inplace(re, im, N, Setup->direction);
            for (size_t i = 0; i < N; i++) {
                Or[i] = (float)re[i];
                Oi[i] = (float)im[i];
            }
        } else {
            double sgn = (double)(-Setup->direction) * 2.0 * M_PI / (double)N;
            for (size_t k = 0; k < N; k++) {
                double sr = 0.0, si = 0.0;
                for (size_t n = 0; n < N; n++) {
                    double ang = sgn * (double)((k * n) % N);
                    double c = cos(ang), s = sin(ang);
                    sr += (double)Ir[n] * c - (double)Ii[n] * s;
                    si += (double)Ir[n] * s + (double)Ii[n] * c;
                }
                re[k] = sr;
                im[k] = si;
            }
            for (size_t k = 0; k < N; k++) {
                Or[k] = (float)re[k];
                Oi[k] = (float)im[k];
            }
        }
        free(re);
        free(im);
    } else {
        /* Real-to-complex / complex-to-real packed split format of length N (half = N/2) */
        size_t half = N / 2;
        if (Setup->direction > 0) {
            double *x = (double *)malloc(N * sizeof(double));
            if (!x) return;
            for (size_t k = 0; k < half; k++) {
                x[2 * k]     = (double)Ir[k];
                x[2 * k + 1] = (double)Ii[k];
            }
            /* Apple real forward DFT scales spectrum by 2 */
            double dc = 0.0, nyq = 0.0;
            for (size_t n = 0; n < N; n++) {
                dc += x[n];
                nyq += (n & 1u) ? -x[n] : x[n];
            }
            Or[0] = (float)(2.0 * dc);
            Oi[0] = (float)(2.0 * nyq);
            for (size_t k = 1; k < half; k++) {
                double sr = 0.0, si = 0.0;
                for (size_t n = 0; n < N; n++) {
                    double ang = -2.0 * M_PI * (double)((k * n) % N) / (double)N;
                    sr += x[n] * cos(ang);
                    si += x[n] * sin(ang);
                }
                Or[k] = (float)(2.0 * sr);
                Oi[k] = (float)(2.0 * si);
            }
            free(x);
        } else {
            double dc = 0.5 * (double)Ir[0];
            double nyq = 0.5 * (double)Oi[0] * 0.0 + 0.5 * (double)Ii[0];
            double *xr = (double *)malloc(half * sizeof(double));
            double *xi = (double *)malloc(half * sizeof(double));
            if (!xr || !xi) { free(xr); free(xi); return; }
            for (size_t k = 1; k < half; k++) {
                xr[k] = (double)Ir[k];
                xi[k] = (double)Ii[k];
            }
            for (size_t n = 0; n < N; n++) {
                double sum = dc + ((n & 1u) ? -nyq : nyq);
                for (size_t k = 1; k < half; k++) {
                    double ang = 2.0 * M_PI * (double)((k * n) % N) / (double)N;
                    sum += xr[k] * cos(ang) - xi[k] * sin(ang);
                }
                if ((n & 1u) == 0) Or[n / 2] = (float)sum;
                else               Oi[n / 2] = (float)sum;
            }
            free(xr);
            free(xi);
        }
    }
}

struct vDSP_biquad_SetupStruct {
    vDSP_Length sections;
    double *coeffs; /* 5 * sections: b0, b1, b2, a1, a2 */
};

struct vDSP_biquad_SetupStructD {
    vDSP_Length sections;
    double *coeffs; /* 5 * sections: b0, b1, b2, a1, a2 */
};

vDSP_biquad_Setup vDSP_biquad_CreateSetup(const double *Coefficients, vDSP_Length M) {
    ACCEL_LOG("M=%lu", M);
    if (!Coefficients || M == 0) return NULL;
    struct vDSP_biquad_SetupStruct *s = (struct vDSP_biquad_SetupStruct *)calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->coeffs = (double *)malloc(5 * M * sizeof(double));
    if (!s->coeffs) { free(s); return NULL; }
    s->sections = M;
    memcpy(s->coeffs, Coefficients, 5 * M * sizeof(double));
    return s;
}

vDSP_biquad_SetupD vDSP_biquad_CreateSetupD(const double *Coefficients, vDSP_Length M) {
    ACCEL_LOG("M=%lu", M);
    if (!Coefficients || M == 0) return NULL;
    struct vDSP_biquad_SetupStructD *s = (struct vDSP_biquad_SetupStructD *)calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->coeffs = (double *)malloc(5 * M * sizeof(double));
    if (!s->coeffs) { free(s); return NULL; }
    s->sections = M;
    memcpy(s->coeffs, Coefficients, 5 * M * sizeof(double));
    return s;
}

void vDSP_biquad_DestroySetup(vDSP_biquad_Setup setup) {
    ACCEL_LOG("setup=%p", (void *)setup);
    if (!setup) return;
    free(setup->coeffs);
    free(setup);
}

void vDSP_biquad_DestroySetupD(vDSP_biquad_SetupD setup) {
    ACCEL_LOG("setup=%p", (void *)setup);
    if (!setup) return;
    free(setup->coeffs);
    free(setup);
}

void vDSP_biquad(const struct vDSP_biquad_SetupStruct *Setup, float *Delay, const float *X, vDSP_Stride IX, float *Y, vDSP_Stride IY, vDSP_Length N) {
    ACCEL_LOG("M=%lu N=%lu", Setup ? Setup->sections : 0UL, N);
    if (!Setup || !X || !Y || Setup->sections == 0) return;
    vDSP_Length M = Setup->sections;
    float local_delay[66];
    float *d = Delay;
    bool heap_d = false;
    if (!d) {
        if (2 * M + 2 <= 66) {
            memset(local_delay, 0, (2 * M + 2) * sizeof(float));
            d = local_delay;
        } else {
            d = (float *)calloc(2 * M + 2, sizeof(float));
            if (!d) return;
            heap_d = true;
        }
    }
    for (vDSP_Length n = 0; n < N; n++) {
        double x = (double)X[IDX(n, IX)];
        for (vDSP_Length m = 0; m < M; m++) {
            const double *c = &Setup->coeffs[5 * m];
            double x1 = (double)d[2 * m + 0];
            double x2 = (double)d[2 * m + 1];
            double y1 = (double)d[2 * (m + 1) + 0];
            double y2 = (double)d[2 * (m + 1) + 1];
            double y = c[0] * x + c[1] * x1 + c[2] * x2 - c[3] * y1 - c[4] * y2;
            d[2 * m + 1] = (float)x1;
            d[2 * m + 0] = (float)x;
            x = y;
        }
        d[2 * M + 1] = d[2 * M + 0];
        d[2 * M + 0] = (float)x;
        Y[IDX(n, IY)] = (float)x;
    }
    if (heap_d) free(d);
}

void vDSP_biquadD(const struct vDSP_biquad_SetupStructD *Setup, double *Delay, const double *X, vDSP_Stride IX, double *Y, vDSP_Stride IY, vDSP_Length N) {
    ACCEL_LOG("M=%lu N=%lu", Setup ? Setup->sections : 0UL, N);
    if (!Setup || !X || !Y || Setup->sections == 0) return;
    vDSP_Length M = Setup->sections;
    double local_delay[66];
    double *d = Delay;
    bool heap_d = false;
    if (!d) {
        if (2 * M + 2 <= 66) {
            memset(local_delay, 0, (2 * M + 2) * sizeof(double));
            d = local_delay;
        } else {
            d = (double *)calloc(2 * M + 2, sizeof(double));
            if (!d) return;
            heap_d = true;
        }
    }
    for (vDSP_Length n = 0; n < N; n++) {
        double x = X[IDX(n, IX)];
        for (vDSP_Length m = 0; m < M; m++) {
            const double *c = &Setup->coeffs[5 * m];
            double x1 = d[2 * m + 0];
            double x2 = d[2 * m + 1];
            double y1 = d[2 * (m + 1) + 0];
            double y2 = d[2 * (m + 1) + 1];
            double y = c[0] * x + c[1] * x1 + c[2] * x2 - c[3] * y1 - c[4] * y2;
            d[2 * m + 1] = x1;
            d[2 * m + 0] = x;
            x = y;
        }
        d[2 * M + 1] = d[2 * M + 0];
        d[2 * M + 0] = x;
        Y[IDX(n, IY)] = x;
    }
    if (heap_d) free(d);
}
