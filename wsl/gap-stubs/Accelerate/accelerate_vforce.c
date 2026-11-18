#define _POSIX_C_SOURCE 200809L
#include "accelerate_internal.h"

/* ============================================================================
 * vfp & vForce Transcendental Vector Functions (All 29 Xcode-imported symbols)
 * ============================================================================ */

vFloat vexpf(vFloat x) {
    ACCEL_LOG("vexpf");
    vFloat r;
    r[0] = expf(x[0]);
    r[1] = expf(x[1]);
    r[2] = expf(x[2]);
    r[3] = expf(x[3]);
    return r;
}

#define DEFINE_VV_UNARY_F(name, expr)                                          \
    void name(float *y, const float *x, const int *n) {                        \
        int count = n ? *n : 0;                                                \
        ACCEL_LOG("n=%d", count);                                              \
        if (!y || !x || count <= 0) return;                                    \
        for (int i = 0; i < count; i++) {                                      \
            float xi = x[i];                                                   \
            y[i] = (expr);                                                     \
        }                                                                      \
    }

DEFINE_VV_UNARY_F(vvacosf,  acosf(xi))
DEFINE_VV_UNARY_F(vvacoshf, acoshf(xi))
DEFINE_VV_UNARY_F(vvasinf,  asinf(xi))
DEFINE_VV_UNARY_F(vvasinhf, asinhf(xi))
DEFINE_VV_UNARY_F(vvatanf,  atanf(xi))
DEFINE_VV_UNARY_F(vvatanhf, atanhf(xi))
DEFINE_VV_UNARY_F(vvceilf,  ceilf(xi))
DEFINE_VV_UNARY_F(vvcosf,   cosf(xi))
DEFINE_VV_UNARY_F(vvcoshf,  coshf(xi))
DEFINE_VV_UNARY_F(vvexp2f,  exp2f(xi))
DEFINE_VV_UNARY_F(vvexpf,   expf(xi))
DEFINE_VV_UNARY_F(vvfabsf,  fabsf(xi))
DEFINE_VV_UNARY_F(vvfloorf, floorf(xi))
DEFINE_VV_UNARY_F(vvlog1pf, log1pf(xi))
DEFINE_VV_UNARY_F(vvlogf,   logf(xi))
DEFINE_VV_UNARY_F(vvnintf,  rintf(xi))
DEFINE_VV_UNARY_F(vvrecf,   1.0f / xi)
DEFINE_VV_UNARY_F(vvrsqrtf, 1.0f / sqrtf(xi))
DEFINE_VV_UNARY_F(vvsinf,   sinf(xi))
DEFINE_VV_UNARY_F(vvsinhf,  sinhf(xi))
DEFINE_VV_UNARY_F(vvsqrtf,  sqrtf(xi))
DEFINE_VV_UNARY_F(vvtanf,   tanf(xi))
DEFINE_VV_UNARY_F(vvtanhf,  tanhf(xi))

void vvrec(double *y, const double *x, const int *n) {
    int count = n ? *n : 0;
    ACCEL_LOG("n=%d", count);
    if (!y || !x || count <= 0) return;
    for (int i = 0; i < count; i++) {
        y[i] = 1.0 / x[i];
    }
}

void vvsqrt(double *y, const double *x, const int *n) {
    int count = n ? *n : 0;
    ACCEL_LOG("n=%d", count);
    if (!y || !x || count <= 0) return;
    for (int i = 0; i < count; i++) {
        y[i] = sqrt(x[i]);
    }
}

void vvdivf(float *z, const float *y, const float *x, const int *n) {
    int count = n ? *n : 0;
    ACCEL_LOG("n=%d", count);
    if (!z || !y || !x || count <= 0) return;
    for (int i = 0; i < count; i++) {
        z[i] = y[i] / x[i];
    }
}

void vvfmodf(float *z, const float *y, const float *x, const int *n) {
    int count = n ? *n : 0;
    ACCEL_LOG("n=%d", count);
    if (!z || !y || !x || count <= 0) return;
    for (int i = 0; i < count; i++) {
        z[i] = fmodf(y[i], x[i]);
    }
}

/* Note per Apple vForce.h: y is a SCALAR exponent pointer; z[i] = powf(x[i], *y). */
void vvpowsf(float *z, const float *y, const float *x, const int *n) {
    int count = n ? *n : 0;
    ACCEL_LOG("n=%d", count);
    if (!z || !y || !x || count <= 0) return;
    float exp_val = *y;
    for (int i = 0; i < count; i++) {
        z[i] = powf(x[i], exp_val);
    }
}
