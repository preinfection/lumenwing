#define _POSIX_C_SOURCE 200809L
#include "accelerate_internal.h"

#include <ctype.h>
#include <float.h>

/* ============================================================================
 * 1. CBLAS Level 1, 2, 3 + $NEWLAPACK Aliases
 * ============================================================================ */

static inline ptrdiff_t blas_start(int n, int inc) {
    return (inc < 0) ? (ptrdiff_t)(1 - n) * (ptrdiff_t)inc : 0;
}

float cblas_sdot(int N, const float *X, int incX, const float *Y, int incY) {
    ACCEL_LOG("N=%d incX=%d incY=%d", N, incX, incY);
    if (N <= 0 || !X || !Y) return 0.0f;
    double acc = 0.0;
    ptrdiff_t ix = blas_start(N, incX);
    ptrdiff_t iy = blas_start(N, incY);
    for (int i = 0; i < N; i++) {
        acc += (double)X[ix] * (double)Y[iy];
        ix += incX;
        iy += incY;
    }
    return (float)acc;
}

float cblas_sdot$NEWLAPACK(int N, const float *X, int incX, const float *Y, int incY) {
    return cblas_sdot(N, X, incX, Y, incY);
}

double cblas_ddot(int N, const double *X, int incX, const double *Y, int incY) {
    ACCEL_LOG("N=%d incX=%d incY=%d", N, incX, incY);
    if (N <= 0 || !X || !Y) return 0.0;
    long double acc = 0.0L;
    ptrdiff_t ix = blas_start(N, incX);
    ptrdiff_t iy = blas_start(N, incY);
    for (int i = 0; i < N; i++) {
        acc += (long double)X[ix] * (long double)Y[iy];
        ix += incX;
        iy += incY;
    }
    return (double)acc;
}

double cblas_ddot$NEWLAPACK(int N, const double *X, int incX, const double *Y, int incY) {
    return cblas_ddot(N, X, incX, Y, incY);
}

float cblas_snrm2(int N, const float *X, int incX) {
    ACCEL_LOG("N=%d incX=%d", N, incX);
    if (N <= 0 || !X || incX <= 0) return 0.0f;
    double sum = 0.0;
    for (int i = 0; i < N; i++) {
        double v = (double)X[(ptrdiff_t)i * incX];
        sum += v * v;
    }
    return (float)sqrt(sum);
}

double cblas_dnrm2(int N, const double *X, int incX) {
    ACCEL_LOG("N=%d incX=%d", N, incX);
    if (N <= 0 || !X || incX <= 0) return 0.0;
    long double sum = 0.0L;
    for (int i = 0; i < N; i++) {
        long double v = (long double)X[(ptrdiff_t)i * incX];
        sum += v * v;
    }
    return (double)sqrt((double)sum);
}

void cblas_scopy(int N, const float *X, int incX, float *Y, int incY) {
    ACCEL_LOG("N=%d", N);
    if (N <= 0 || !X || !Y) return;
    ptrdiff_t ix = blas_start(N, incX);
    ptrdiff_t iy = blas_start(N, incY);
    for (int i = 0; i < N; i++) {
        Y[iy] = X[ix];
        ix += incX;
        iy += incY;
    }
}

void cblas_dcopy(int N, const double *X, int incX, double *Y, int incY) {
    ACCEL_LOG("N=%d", N);
    if (N <= 0 || !X || !Y) return;
    ptrdiff_t ix = blas_start(N, incX);
    ptrdiff_t iy = blas_start(N, incY);
    for (int i = 0; i < N; i++) {
        Y[iy] = X[ix];
        ix += incX;
        iy += incY;
    }
}

void cblas_sscal(int N, float alpha, float *X, int incX) {
    ACCEL_LOG("N=%d alpha=%g", N, (double)alpha);
    if (N <= 0 || !X || incX <= 0) return;
    for (int i = 0; i < N; i++) X[(ptrdiff_t)i * incX] *= alpha;
}

void cblas_dscal(int N, double alpha, double *X, int incX) {
    ACCEL_LOG("N=%d alpha=%g", N, alpha);
    if (N <= 0 || !X || incX <= 0) return;
    for (int i = 0; i < N; i++) X[(ptrdiff_t)i * incX] *= alpha;
}

void cblas_saxpy(int N, float alpha, const float *X, int incX, float *Y, int incY) {
    ACCEL_LOG("N=%d alpha=%g", N, (double)alpha);
    if (N <= 0 || !X || !Y || alpha == 0.0f) return;
    ptrdiff_t ix = blas_start(N, incX);
    ptrdiff_t iy = blas_start(N, incY);
    for (int i = 0; i < N; i++) {
        Y[iy] += alpha * X[ix];
        ix += incX;
        iy += incY;
    }
}

void cblas_daxpy(int N, double alpha, const double *X, int incX, double *Y, int incY) {
    ACCEL_LOG("N=%d alpha=%g", N, alpha);
    if (N <= 0 || !X || !Y || alpha == 0.0) return;
    ptrdiff_t ix = blas_start(N, incX);
    ptrdiff_t iy = blas_start(N, incY);
    for (int i = 0; i < N; i++) {
        Y[iy] += alpha * X[ix];
        ix += incX;
        iy += incY;
    }
}

void cblas_sgemv(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, int M, int N, float alpha, const float *A, int lda, const float *X, int incX, float beta, float *Y, int incY) {
    ACCEL_LOG("M=%d N=%d", M, N);
    if (M <= 0 || N <= 0 || !A || !X || !Y) return;
    bool trans = (TransA == CblasTrans || TransA == CblasConjTrans);
    int lenX = trans ? M : N;
    int lenY = trans ? N : M;
    ptrdiff_t ix0 = blas_start(lenX, incX);
    ptrdiff_t iy0 = blas_start(lenY, incY);
    for (int i = 0; i < lenY; i++) {
        double sum = 0.0;
        for (int j = 0; j < lenX; j++) {
            int r = trans ? j : i;
            int c = trans ? i : j;
            float a_rc = (Order == CblasRowMajor) ? A[(ptrdiff_t)r * lda + c] : A[(ptrdiff_t)c * lda + r];
            sum += (double)a_rc * (double)X[ix0 + (ptrdiff_t)j * incX];
        }
        ptrdiff_t yi = iy0 + (ptrdiff_t)i * incY;
        Y[yi] = (beta == 0.0f) ? (float)((double)alpha * sum)
                               : (float)((double)alpha * sum + (double)beta * (double)Y[yi]);
    }
}

void cblas_sgemv$NEWLAPACK(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, int M, int N, float alpha, const float *A, int lda, const float *X, int incX, float beta, float *Y, int incY) {
    cblas_sgemv(Order, TransA, M, N, alpha, A, lda, X, incX, beta, Y, incY);
}

void cblas_dgemv(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, int M, int N, double alpha, const double *A, int lda, const double *X, int incX, double beta, double *Y, int incY) {
    ACCEL_LOG("M=%d N=%d", M, N);
    if (M <= 0 || N <= 0 || !A || !X || !Y) return;
    bool trans = (TransA == CblasTrans || TransA == CblasConjTrans);
    int lenX = trans ? M : N;
    int lenY = trans ? N : M;
    ptrdiff_t ix0 = blas_start(lenX, incX);
    ptrdiff_t iy0 = blas_start(lenY, incY);
    for (int i = 0; i < lenY; i++) {
        double sum = 0.0;
        for (int j = 0; j < lenX; j++) {
            int r = trans ? j : i;
            int c = trans ? i : j;
            double a_rc = (Order == CblasRowMajor) ? A[(ptrdiff_t)r * lda + c] : A[(ptrdiff_t)c * lda + r];
            sum += a_rc * X[ix0 + (ptrdiff_t)j * incX];
        }
        ptrdiff_t yi = iy0 + (ptrdiff_t)i * incY;
        Y[yi] = (beta == 0.0) ? (alpha * sum) : (alpha * sum + beta * Y[yi]);
    }
}

void cblas_sger(enum CBLAS_ORDER Order, int M, int N, float alpha, const float *X, int incX, const float *Y, int incY, float *A, int lda) {
    ACCEL_LOG("M=%d N=%d", M, N);
    if (M <= 0 || N <= 0 || !X || !Y || !A || alpha == 0.0f) return;
    ptrdiff_t ix0 = blas_start(M, incX);
    ptrdiff_t iy0 = blas_start(N, incY);
    for (int i = 0; i < M; i++) {
        float xi = alpha * X[ix0 + (ptrdiff_t)i * incX];
        for (int j = 0; j < N; j++) {
            float yj = Y[iy0 + (ptrdiff_t)j * incY];
            if (Order == CblasRowMajor) A[(ptrdiff_t)i * lda + j] += xi * yj;
            else                        A[(ptrdiff_t)j * lda + i] += xi * yj;
        }
    }
}

void cblas_strsv(enum CBLAS_ORDER Order, enum CBLAS_UPLO Uplo, enum CBLAS_TRANSPOSE TransA, enum CBLAS_DIAG Diag, int N, const float *A, int lda, float *X, int incX) {
    ACCEL_LOG("N=%d Uplo=%d Trans=%d", N, Uplo, TransA);
    if (N <= 0 || !A || !X) return;
    bool trans = (TransA == CblasTrans || TransA == CblasConjTrans);
    bool eff_upper = (Uplo == CblasUpper) ? !trans : trans;
    bool unit = (Diag == CblasUnit);
    ptrdiff_t ix0 = blas_start(N, incX);

    if (eff_upper) {
        for (int i = N - 1; i >= 0; i--) {
            double sum = (double)X[ix0 + (ptrdiff_t)i * incX];
            for (int j = i + 1; j < N; j++) {
                int r = trans ? j : i;
                int c = trans ? i : j;
                float a_rc = (Order == CblasRowMajor) ? A[(ptrdiff_t)r * lda + c] : A[(ptrdiff_t)c * lda + r];
                sum -= (double)a_rc * (double)X[ix0 + (ptrdiff_t)j * incX];
            }
            if (!unit) {
                float d = A[(ptrdiff_t)i * lda + i];
                sum /= (double)d;
            }
            X[ix0 + (ptrdiff_t)i * incX] = (float)sum;
        }
    } else {
        for (int i = 0; i < N; i++) {
            double sum = (double)X[ix0 + (ptrdiff_t)i * incX];
            for (int j = 0; j < i; j++) {
                int r = trans ? j : i;
                int c = trans ? i : j;
                float a_rc = (Order == CblasRowMajor) ? A[(ptrdiff_t)r * lda + c] : A[(ptrdiff_t)c * lda + r];
                sum -= (double)a_rc * (double)X[ix0 + (ptrdiff_t)j * incX];
            }
            if (!unit) {
                float d = A[(ptrdiff_t)i * lda + i];
                sum /= (double)d;
            }
            X[ix0 + (ptrdiff_t)i * incX] = (float)sum;
        }
    }
}

void cblas_strsv$NEWLAPACK(enum CBLAS_ORDER Order, enum CBLAS_UPLO Uplo, enum CBLAS_TRANSPOSE TransA, enum CBLAS_DIAG Diag, int N, const float *A, int lda, float *X, int incX) {
    cblas_strsv(Order, Uplo, TransA, Diag, N, A, lda, X, incX);
}

void cblas_ssyrk(enum CBLAS_ORDER Order, enum CBLAS_UPLO Uplo, enum CBLAS_TRANSPOSE Trans, int N, int K, float alpha, const float *A, int lda, float beta, float *C, int ldc) {
    ACCEL_LOG("N=%d K=%d", N, K);
    if (N <= 0 || !C) return;
    bool trans = (Trans == CblasTrans || Trans == CblasConjTrans);
    for (int i = 0; i < N; i++) {
        int j_start = (Uplo == CblasUpper) ? i : 0;
        int j_end   = (Uplo == CblasUpper) ? N : (i + 1);
        for (int j = j_start; j < j_end; j++) {
            double sum = 0.0;
            if (A && K > 0 && alpha != 0.0f) {
                for (int p = 0; p < K; p++) {
                    int r1 = trans ? p : i, c1 = trans ? i : p;
                    int r2 = trans ? p : j, c2 = trans ? j : p;
                    float a1 = (Order == CblasRowMajor) ? A[(ptrdiff_t)r1 * lda + c1] : A[(ptrdiff_t)c1 * lda + r1];
                    float a2 = (Order == CblasRowMajor) ? A[(ptrdiff_t)r2 * lda + c2] : A[(ptrdiff_t)c2 * lda + r2];
                    sum += (double)a1 * (double)a2;
                }
            }
            ptrdiff_t ci = (Order == CblasRowMajor) ? ((ptrdiff_t)i * ldc + j) : ((ptrdiff_t)j * ldc + i);
            C[ci] = (beta == 0.0f) ? (float)((double)alpha * sum)
                                   : (float)((double)alpha * sum + (double)beta * (double)C[ci]);
        }
    }
}

void cblas_ssyrk$NEWLAPACK(enum CBLAS_ORDER Order, enum CBLAS_UPLO Uplo, enum CBLAS_TRANSPOSE Trans, int N, int K, float alpha, const float *A, int lda, float beta, float *C, int ldc) {
    cblas_ssyrk(Order, Uplo, Trans, N, K, alpha, A, lda, beta, C, ldc);
}

void cblas_sgemm(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, enum CBLAS_TRANSPOSE TransB, int M, int N, int K, float alpha, const float *A, int lda, const float *B, int ldb, float beta, float *C, int ldc) {
    ACCEL_LOG("M=%d N=%d K=%d", M, N, K);
    if (M <= 0 || N <= 0 || !C) return;
    bool ta = (TransA == CblasTrans || TransA == CblasConjTrans);
    bool tb = (TransB == CblasTrans || TransB == CblasConjTrans);
    for (int i = 0; i < M; i++) {
        for (int j = 0; j < N; j++) {
            double sum = 0.0;
            if (A && B && K > 0 && alpha != 0.0f) {
                for (int p = 0; p < K; p++) {
                    int ra = ta ? p : i, ca = ta ? i : p;
                    int rb = tb ? j : p, cb = tb ? p : j;
                    float av = (Order == CblasRowMajor) ? A[(ptrdiff_t)ra * lda + ca] : A[(ptrdiff_t)ca * lda + ra];
                    float bv = (Order == CblasRowMajor) ? B[(ptrdiff_t)rb * ldb + cb] : B[(ptrdiff_t)cb * ldb + rb];
                    sum += (double)av * (double)bv;
                }
            }
            ptrdiff_t ci = (Order == CblasRowMajor) ? ((ptrdiff_t)i * ldc + j) : ((ptrdiff_t)j * ldc + i);
            C[ci] = (beta == 0.0f) ? (float)((double)alpha * sum)
                                   : (float)((double)alpha * sum + (double)beta * (double)C[ci]);
        }
    }
}

void cblas_sgemm$NEWLAPACK(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, enum CBLAS_TRANSPOSE TransB, int M, int N, int K, float alpha, const float *A, int lda, const float *B, int ldb, float beta, float *C, int ldc) {
    cblas_sgemm(Order, TransA, TransB, M, N, K, alpha, A, lda, B, ldb, beta, C, ldc);
}

void cblas_sgemm_singlecore(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, enum CBLAS_TRANSPOSE TransB, int M, int N, int K, float alpha, const float *A, int lda, const float *B, int ldb, float beta, float *C, int ldc) {
    cblas_sgemm(Order, TransA, TransB, M, N, K, alpha, A, lda, B, ldb, beta, C, ldc);
}

void cblas_dgemm(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, enum CBLAS_TRANSPOSE TransB, int M, int N, int K, double alpha, const double *A, int lda, const double *B, int ldb, double beta, double *C, int ldc) {
    ACCEL_LOG("M=%d N=%d K=%d", M, N, K);
    if (M <= 0 || N <= 0 || !C) return;
    bool ta = (TransA == CblasTrans || TransA == CblasConjTrans);
    bool tb = (TransB == CblasTrans || TransB == CblasConjTrans);
    for (int i = 0; i < M; i++) {
        for (int j = 0; j < N; j++) {
            double sum = 0.0;
            if (A && B && K > 0 && alpha != 0.0) {
                for (int p = 0; p < K; p++) {
                    int ra = ta ? p : i, ca = ta ? i : p;
                    int rb = tb ? j : p, cb = tb ? p : j;
                    double av = (Order == CblasRowMajor) ? A[(ptrdiff_t)ra * lda + ca] : A[(ptrdiff_t)ca * lda + ra];
                    double bv = (Order == CblasRowMajor) ? B[(ptrdiff_t)rb * ldb + cb] : B[(ptrdiff_t)cb * ldb + rb];
                    sum += av * bv;
                }
            }
            ptrdiff_t ci = (Order == CblasRowMajor) ? ((ptrdiff_t)i * ldc + j) : ((ptrdiff_t)j * ldc + i);
            C[ci] = (beta == 0.0) ? (alpha * sum) : (alpha * sum + beta * C[ci]);
        }
    }
}

/* ============================================================================
 * 2. LAPACK ($NEWLAPACK) Dense Linear Solvers: Cholesky (sposv/dposv),
 *    General LU (dgesv/sgesv), and Symmetric Indefinite (dsysv)
 * ============================================================================ */

#define CM(mat, ld, r, c) ((mat)[(ptrdiff_t)(c) * (ptrdiff_t)(ld) + (ptrdiff_t)(r)])

void dposv$NEWLAPACK(const char *uplo, const __LAPACK_int *n_p, const __LAPACK_int *nrhs_p, double *a, const __LAPACK_int *lda_p, double *b, const __LAPACK_int *ldb_p, __LAPACK_int *info) {
    ACCEL_LOG("uplo=%c n=%d nrhs=%d", uplo ? *uplo : '?', n_p ? *n_p : -1, nrhs_p ? *nrhs_p : -1);
    if (!info) return;
    *info = 0;
    if (!uplo || (*uplo != 'U' && *uplo != 'u' && *uplo != 'L' && *uplo != 'l')) { *info = -1; return; }
    int n = n_p ? *n_p : -1;
    int nrhs = nrhs_p ? *nrhs_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldb = ldb_p ? *ldb_p : 0;
    if (n < 0) { *info = -2; return; }
    if (nrhs < 0) { *info = -3; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -5; return; }
    if (ldb < (n > 1 ? n : 1)) { *info = -7; return; }
    if (n == 0 || nrhs == 0) return;
    if (!a || !b) { *info = -4; return; }

    bool upper = (*uplo == 'U' || *uplo == 'u');
    if (upper) {
        /* A = U^T * U */
        for (int j = 0; j < n; j++) {
            for (int i = 0; i < j; i++) {
                double sum = CM(a, lda, i, j);
                for (int k = 0; k < i; k++) sum -= CM(a, lda, k, i) * CM(a, lda, k, j);
                CM(a, lda, i, j) = sum / CM(a, lda, i, i);
            }
            double d = CM(a, lda, j, j);
            for (int k = 0; k < j; k++) {
                double u_kj = CM(a, lda, k, j);
                d -= u_kj * u_kj;
            }
            if (!(d > 0.0)) { *info = j + 1; return; }
            CM(a, lda, j, j) = sqrt(d);
        }
        for (int rhs = 0; rhs < nrhs; rhs++) {
            for (int i = 0; i < n; i++) {
                double sum = CM(b, ldb, i, rhs);
                for (int k = 0; k < i; k++) sum -= CM(a, lda, k, i) * CM(b, ldb, k, rhs);
                CM(b, ldb, i, rhs) = sum / CM(a, lda, i, i);
            }
            for (int i = n - 1; i >= 0; i--) {
                double sum = CM(b, ldb, i, rhs);
                for (int k = i + 1; k < n; k++) sum -= CM(a, lda, i, k) * CM(b, ldb, k, rhs);
                CM(b, ldb, i, rhs) = sum / CM(a, lda, i, i);
            }
        }
    } else {
        /* A = L * L^T */
        for (int j = 0; j < n; j++) {
            double d = CM(a, lda, j, j);
            for (int k = 0; k < j; k++) {
                double l_jk = CM(a, lda, j, k);
                d -= l_jk * l_jk;
            }
            if (!(d > 0.0)) { *info = j + 1; return; }
            double l_jj = sqrt(d);
            CM(a, lda, j, j) = l_jj;
            for (int i = j + 1; i < n; i++) {
                double sum = CM(a, lda, i, j);
                for (int k = 0; k < j; k++) sum -= CM(a, lda, i, k) * CM(a, lda, j, k);
                CM(a, lda, i, j) = sum / l_jj;
            }
        }
        for (int rhs = 0; rhs < nrhs; rhs++) {
            for (int i = 0; i < n; i++) {
                double sum = CM(b, ldb, i, rhs);
                for (int k = 0; k < i; k++) sum -= CM(a, lda, i, k) * CM(b, ldb, k, rhs);
                CM(b, ldb, i, rhs) = sum / CM(a, lda, i, i);
            }
            for (int i = n - 1; i >= 0; i--) {
                double sum = CM(b, ldb, i, rhs);
                for (int k = i + 1; k < n; k++) sum -= CM(a, lda, k, i) * CM(b, ldb, k, rhs);
                CM(b, ldb, i, rhs) = sum / CM(a, lda, i, i);
            }
        }
    }
}

void sposv$NEWLAPACK(const char *uplo, const __LAPACK_int *n_p, const __LAPACK_int *nrhs_p, float *a, const __LAPACK_int *lda_p, float *b, const __LAPACK_int *ldb_p, __LAPACK_int *info) {
    ACCEL_LOG("uplo=%c n=%d nrhs=%d", uplo ? *uplo : '?', n_p ? *n_p : -1, nrhs_p ? *nrhs_p : -1);
    if (!info) return;
    *info = 0;
    if (!uplo || (*uplo != 'U' && *uplo != 'u' && *uplo != 'L' && *uplo != 'l')) { *info = -1; return; }
    int n = n_p ? *n_p : -1;
    int nrhs = nrhs_p ? *nrhs_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldb = ldb_p ? *ldb_p : 0;
    if (n < 0) { *info = -2; return; }
    if (nrhs < 0) { *info = -3; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -5; return; }
    if (ldb < (n > 1 ? n : 1)) { *info = -7; return; }
    if (n == 0 || nrhs == 0) return;
    if (!a || !b) { *info = -4; return; }

    double *da = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    double *db = (double *)malloc((size_t)n * (size_t)nrhs * sizeof(double));
    if (!da || !db) { free(da); free(db); *info = -4; return; }
    for (int c = 0; c < n; c++)
        for (int r = 0; r < n; r++)
            CM(da, n, r, c) = (double)CM(a, lda, r, c);
    for (int c = 0; c < nrhs; c++)
        for (int r = 0; r < n; r++)
            CM(db, n, r, c) = (double)CM(b, ldb, r, c);

    __LAPACK_int ld_n = n;
    dposv$NEWLAPACK(uplo, n_p, nrhs_p, da, &ld_n, db, &ld_n, info);
    for (int c = 0; c < n; c++)
        for (int r = 0; r < n; r++)
            CM(a, lda, r, c) = (float)CM(da, n, r, c);
    if (*info == 0) {
        for (int c = 0; c < nrhs; c++)
            for (int r = 0; r < n; r++)
                CM(b, ldb, r, c) = (float)CM(db, n, r, c);
    }
    free(da);
    free(db);
}

static int dense_lu_solve_double(int n, int nrhs, double *a, int lda, __LAPACK_int *ipiv, double *b, int ldb) {
    for (int k = 0; k < n; k++) {
        int piv = k;
        double max_abs = fabs(CM(a, lda, k, k));
        for (int i = k + 1; i < n; i++) {
            double v = fabs(CM(a, lda, i, k));
            if (v > max_abs) { max_abs = v; piv = i; }
        }
        if (ipiv) ipiv[k] = piv + 1;
        if (max_abs == 0.0 || isnan(max_abs)) {
            return k + 1;
        }
        if (piv != k) {
            for (int c = 0; c < n; c++) {
                double tmp = CM(a, lda, k, c);
                CM(a, lda, k, c) = CM(a, lda, piv, c);
                CM(a, lda, piv, c) = tmp;
            }
            for (int rhs = 0; rhs < nrhs; rhs++) {
                double tmp = CM(b, ldb, k, rhs);
                CM(b, ldb, k, rhs) = CM(b, ldb, piv, rhs);
                CM(b, ldb, piv, rhs) = tmp;
            }
        }
        double inv_piv = 1.0 / CM(a, lda, k, k);
        for (int i = k + 1; i < n; i++) {
            double mult = CM(a, lda, i, k) * inv_piv;
            CM(a, lda, i, k) = mult;
            for (int c = k + 1; c < n; c++) {
                CM(a, lda, i, c) -= mult * CM(a, lda, k, c);
            }
            for (int rhs = 0; rhs < nrhs; rhs++) {
                CM(b, ldb, i, rhs) -= mult * CM(b, ldb, k, rhs);
            }
        }
    }
    for (int rhs = 0; rhs < nrhs; rhs++) {
        for (int i = n - 1; i >= 0; i--) {
            double sum = CM(b, ldb, i, rhs);
            for (int c = i + 1; c < n; c++) {
                sum -= CM(a, lda, i, c) * CM(b, ldb, c, rhs);
            }
            CM(b, ldb, i, rhs) = sum / CM(a, lda, i, i);
        }
    }
    return 0;
}

void dgesv$NEWLAPACK(const __LAPACK_int *n_p, const __LAPACK_int *nrhs_p, double *a, const __LAPACK_int *lda_p, __LAPACK_int *ipiv, double *b, const __LAPACK_int *ldb_p, __LAPACK_int *info) {
    ACCEL_LOG("n=%d nrhs=%d", n_p ? *n_p : -1, nrhs_p ? *nrhs_p : -1);
    if (!info) return;
    *info = 0;
    int n = n_p ? *n_p : -1;
    int nrhs = nrhs_p ? *nrhs_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldb = ldb_p ? *ldb_p : 0;
    if (n < 0) { *info = -1; return; }
    if (nrhs < 0) { *info = -2; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -4; return; }
    if (ldb < (n > 1 ? n : 1)) { *info = -7; return; }
    if (n == 0 || nrhs == 0) return;
    if (!a || !b) { *info = -3; return; }
    *info = dense_lu_solve_double(n, nrhs, a, lda, ipiv, b, ldb);
}

void sgesv$NEWLAPACK(const __LAPACK_int *n_p, const __LAPACK_int *nrhs_p, float *a, const __LAPACK_int *lda_p, __LAPACK_int *ipiv, float *b, const __LAPACK_int *ldb_p, __LAPACK_int *info) {
    ACCEL_LOG("n=%d nrhs=%d", n_p ? *n_p : -1, nrhs_p ? *nrhs_p : -1);
    if (!info) return;
    *info = 0;
    int n = n_p ? *n_p : -1;
    int nrhs = nrhs_p ? *nrhs_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldb = ldb_p ? *ldb_p : 0;
    if (n < 0) { *info = -1; return; }
    if (nrhs < 0) { *info = -2; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -4; return; }
    if (ldb < (n > 1 ? n : 1)) { *info = -7; return; }
    if (n == 0 || nrhs == 0) return;
    if (!a || !b) { *info = -3; return; }

    double *da = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    double *db = (double *)malloc((size_t)n * (size_t)nrhs * sizeof(double));
    if (!da || !db) { free(da); free(db); *info = -3; return; }
    for (int c = 0; c < n; c++)
        for (int r = 0; r < n; r++)
            CM(da, n, r, c) = (double)CM(a, lda, r, c);
    for (int c = 0; c < nrhs; c++)
        for (int r = 0; r < n; r++)
            CM(db, n, r, c) = (double)CM(b, ldb, r, c);
    *info = dense_lu_solve_double(n, nrhs, da, n, ipiv, db, n);
    for (int c = 0; c < n; c++)
        for (int r = 0; r < n; r++)
            CM(a, lda, r, c) = (float)CM(da, n, r, c);
    if (*info == 0) {
        for (int c = 0; c < nrhs; c++)
            for (int r = 0; r < n; r++)
                CM(b, ldb, r, c) = (float)CM(db, n, r, c);
    }
    free(da);
    free(db);
}

void dsysv$NEWLAPACK(const char *uplo, const __LAPACK_int *n_p, const __LAPACK_int *nrhs_p, double *a, const __LAPACK_int *lda_p, __LAPACK_int *ipiv, double *b, const __LAPACK_int *ldb_p, double *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("uplo=%c n=%d nrhs=%d lwork=%d", uplo ? *uplo : '?', n_p ? *n_p : -1, nrhs_p ? *nrhs_p : -1, lwork_p ? *lwork_p : 0);
    if (!info) return;
    *info = 0;
    if (!uplo || (*uplo != 'U' && *uplo != 'u' && *uplo != 'L' && *uplo != 'l')) { *info = -1; return; }
    int n = n_p ? *n_p : -1;
    int nrhs = nrhs_p ? *nrhs_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldb = ldb_p ? *ldb_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    if (n < 0) { *info = -2; return; }
    if (nrhs < 0) { *info = -3; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -5; return; }
    if (ldb < (n > 1 ? n : 1)) { *info = -8; return; }

    int opt_work = (n > 0) ? (n * 8) : 1;
    if (lwork == -1) {
        if (work) work[0] = (double)opt_work;
        return;
    }
    if (lwork < 1) { *info = -10; return; }
    if (work) work[0] = (double)opt_work;
    if (n == 0 || nrhs == 0) return;
    if (!a || !b) { *info = -4; return; }

    double *sym = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    if (!sym) { *info = -4; return; }
    bool upper = (*uplo == 'U' || *uplo == 'u');
    for (int j = 0; j < n; j++) {
        for (int i = 0; i < n; i++) {
            double v = upper ? ((i <= j) ? CM(a, lda, i, j) : CM(a, lda, j, i))
                             : ((i >= j) ? CM(a, lda, i, j) : CM(a, lda, j, i));
            CM(sym, n, i, j) = v;
        }
    }
    *info = dense_lu_solve_double(n, nrhs, sym, n, ipiv, b, ldb);
    free(sym);
}

/* ============================================================================
 * 3. Symmetric Eigensolvers: dsyev$NEWLAPACK, ssyev$NEWLAPACK, ssyev_
 * ============================================================================ */

static void jacobi_syev_double(bool want_vecs, bool upper, int n, double *a, int lda, double *w) {
    double *s = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    double *v = (double *)calloc((size_t)n * (size_t)n, sizeof(double));
    if (!s || !v) { free(s); free(v); return; }

    for (int j = 0; j < n; j++) {
        CM(v, n, j, j) = 1.0;
        for (int i = 0; i < n; i++) {
            CM(s, n, i, j) = upper ? ((i <= j) ? CM(a, lda, i, j) : CM(a, lda, j, i))
                                   : ((i >= j) ? CM(a, lda, i, j) : CM(a, lda, j, i));
        }
    }

    const int max_sweeps = 80;
    for (int sweep = 0; sweep < max_sweeps; sweep++) {
        double off_norm = 0.0;
        for (int q = 1; q < n; q++) {
            for (int p = 0; p < q; p++) {
                double apq = CM(s, n, p, q);
                off_norm += apq * apq;
            }
        }
        if (sqrt(off_norm) <= 1e-15 * (double)(n > 1 ? n : 1)) break;

        for (int p = 0; p < n - 1; p++) {
            for (int q = p + 1; q < n; q++) {
                double apq = CM(s, n, p, q);
                if (fabs(apq) <= 1e-30) continue;
                double app = CM(s, n, p, p);
                double aqq = CM(s, n, q, q);
                double tau = (aqq - app) / (2.0 * apq);
                double t = (tau >= 0.0) ? (1.0 / (tau + hypot(1.0, tau)))
                                        : (-1.0 / (-tau + hypot(1.0, tau)));
                double c = 1.0 / hypot(1.0, t);
                double sn = t * c;

                CM(s, n, p, p) = app - t * apq;
                CM(s, n, q, q) = aqq + t * apq;
                CM(s, n, p, q) = 0.0;
                CM(s, n, q, p) = 0.0;

                for (int k = 0; k < n; k++) {
                    if (k == p || k == q) continue;
                    double skp = CM(s, n, k, p);
                    double skq = CM(s, n, k, q);
                    CM(s, n, k, p) = c * skp - sn * skq;
                    CM(s, n, p, k) = CM(s, n, k, p);
                    CM(s, n, k, q) = sn * skp + c * skq;
                    CM(s, n, q, k) = CM(s, n, k, q);
                }
                if (want_vecs) {
                    for (int k = 0; k < n; k++) {
                        double vkp = CM(v, n, k, p);
                        double vkq = CM(v, n, k, q);
                        CM(v, n, k, p) = c * vkp - sn * vkq;
                        CM(v, n, k, q) = sn * vkp + c * vkq;
                    }
                }
            }
        }
    }

    for (int i = 0; i < n; i++) w[i] = CM(s, n, i, i);

    /* Sort eigenvalues ascending and permute eigenvectors */
    for (int i = 0; i < n - 1; i++) {
        int best = i;
        for (int j = i + 1; j < n; j++) {
            if (w[j] < w[best]) best = j;
        }
        if (best != i) {
            double tmp = w[i]; w[i] = w[best]; w[best] = tmp;
            if (want_vecs) {
                for (int r = 0; r < n; r++) {
                    double tv = CM(v, n, r, i);
                    CM(v, n, r, i) = CM(v, n, r, best);
                    CM(v, n, r, best) = tv;
                }
            }
        }
    }

    if (want_vecs) {
        for (int c = 0; c < n; c++) {
            for (int r = 0; r < n; r++) {
                CM(a, lda, r, c) = CM(v, n, r, c);
            }
        }
    }
    free(s);
    free(v);
}

void dsyev$NEWLAPACK(const char *jobz, const char *uplo, const __LAPACK_int *n_p, double *a, const __LAPACK_int *lda_p, double *w, double *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("jobz=%c uplo=%c n=%d lwork=%d", jobz ? *jobz : '?', uplo ? *uplo : '?', n_p ? *n_p : -1, lwork_p ? *lwork_p : 0);
    if (!info) return;
    *info = 0;
    if (!jobz || (*jobz != 'N' && *jobz != 'n' && *jobz != 'V' && *jobz != 'v')) { *info = -1; return; }
    if (!uplo || (*uplo != 'U' && *uplo != 'u' && *uplo != 'L' && *uplo != 'l')) { *info = -2; return; }
    int n = n_p ? *n_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    if (n < 0) { *info = -3; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -5; return; }

    int opt_work = (3 * n - 1 > 1) ? (3 * n - 1) : 1;
    if (lwork == -1) {
        if (work) work[0] = (double)opt_work;
        return;
    }
    if (lwork < opt_work && n > 0) { *info = -8; return; }
    if (work) work[0] = (double)opt_work;
    if (n == 0) return;
    if (!a || !w) { *info = -4; return; }

    jacobi_syev_double(*jobz == 'V' || *jobz == 'v', *uplo == 'U' || *uplo == 'u', n, a, lda, w);
}

void ssyev$NEWLAPACK(const char *jobz, const char *uplo, const __LAPACK_int *n_p, float *a, const __LAPACK_int *lda_p, float *w, float *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("jobz=%c uplo=%c n=%d lwork=%d", jobz ? *jobz : '?', uplo ? *uplo : '?', n_p ? *n_p : -1, lwork_p ? *lwork_p : 0);
    if (!info) return;
    *info = 0;
    if (!jobz || (*jobz != 'N' && *jobz != 'n' && *jobz != 'V' && *jobz != 'v')) { *info = -1; return; }
    if (!uplo || (*uplo != 'U' && *uplo != 'u' && *uplo != 'L' && *uplo != 'l')) { *info = -2; return; }
    int n = n_p ? *n_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    if (n < 0) { *info = -3; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -5; return; }

    int opt_work = (3 * n - 1 > 1) ? (3 * n - 1) : 1;
    if (lwork == -1) {
        if (work) work[0] = (float)opt_work;
        return;
    }
    if (lwork < opt_work && n > 0) { *info = -8; return; }
    if (work) work[0] = (float)opt_work;
    if (n == 0) return;
    if (!a || !w) { *info = -4; return; }

    double *da = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    double *dw = (double *)malloc((size_t)n * sizeof(double));
    if (!da || !dw) { free(da); free(dw); *info = -4; return; }
    for (int c = 0; c < n; c++)
        for (int r = 0; r < n; r++)
            CM(da, n, r, c) = (double)CM(a, lda, r, c);

    bool want_vecs = (*jobz == 'V' || *jobz == 'v');
    jacobi_syev_double(want_vecs, *uplo == 'U' || *uplo == 'u', n, da, n, dw);
    for (int i = 0; i < n; i++) w[i] = (float)dw[i];
    if (want_vecs) {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < n; r++)
                CM(a, lda, r, c) = (float)CM(da, n, r, c);
    }
    free(da);
    free(dw);
}

int ssyev_(char *jobz, char *uplo, __LAPACK_int *n, float *a, __LAPACK_int *lda, float *w, float *work, __LAPACK_int *lwork, __LAPACK_int *info) {
    ssyev$NEWLAPACK(jobz, uplo, n, a, lda, w, work, lwork, info);
    return 0;
}

/* ============================================================================
 * 4. Singular Value Decomposition: dgesvd$NEWLAPACK & sgesvd$NEWLAPACK
 * ============================================================================ */

/* Complete k orthonormal columns of an (rows x rows) matrix via Modified Gram-Schmidt */
static void complete_orthonormal_basis(double *Q, int rows, int existing_cols) {
    for (int col = existing_cols; col < rows; col++) {
        /* Try standard basis vectors e_cand, picking the one least aligned with existing columns */
        int best_cand = 0;
        double best_norm = -1.0;
        for (int cand = 0; cand < rows; cand++) {
            double vec[64];
            double *w = (rows <= 64) ? vec : (double *)malloc((size_t)rows * sizeof(double));
            if (!w) return;
            for (int r = 0; r < rows; r++) w[r] = (r == cand) ? 1.0 : 0.0;
            for (int prev = 0; prev < col; prev++) {
                double dot = 0.0;
                for (int r = 0; r < rows; r++) dot += CM(Q, rows, r, prev) * w[r];
                for (int r = 0; r < rows; r++) w[r] -= dot * CM(Q, rows, r, prev);
            }
            double nrm = 0.0;
            for (int r = 0; r < rows; r++) nrm += w[r] * w[r];
            if (nrm > best_norm) {
                best_norm = nrm;
                best_cand = cand;
            }
            if (w != vec) free(w);
            if (best_norm > 0.25) break;
        }

        for (int r = 0; r < rows; r++) CM(Q, rows, r, col) = (r == best_cand) ? 1.0 : 0.0;
        for (int pass = 0; pass < 2; pass++) {
            for (int prev = 0; prev < col; prev++) {
                double dot = 0.0;
                for (int r = 0; r < rows; r++) dot += CM(Q, rows, r, prev) * CM(Q, rows, r, col);
                for (int r = 0; r < rows; r++) CM(Q, rows, r, col) -= dot * CM(Q, rows, r, prev);
            }
        }
        double nrm = 0.0;
        for (int r = 0; r < rows; r++) {
            double v = CM(Q, rows, r, col);
            nrm += v * v;
        }
        nrm = sqrt(nrm);
        if (nrm > 0.0) {
            for (int r = 0; r < rows; r++) CM(Q, rows, r, col) /= nrm;
        }
    }
}

/* Compute full M x M U, N x N V (not transposed), and min(M,N) singular values S >= 0 descending */
static void compute_full_svd_double(int m, int n, const double *a, int lda, double *S, double *U_full, double *V_full) {
    if (m < n) {
        /* Transpose A (n x m): A^T = V * S * U^T */
        double *at = (double *)malloc((size_t)n * (size_t)m * sizeof(double));
        if (!at) return;
        for (int c = 0; c < n; c++)
            for (int r = 0; r < m; r++)
                CM(at, n, c, r) = CM(a, lda, r, c);
        compute_full_svd_double(n, m, at, n, S, V_full, U_full);
        free(at);
        return;
    }

    /* Here m >= n >= 1. One-sided Hestenes-Jacobi orthogonalization on columns of W (m x n). */
    double *W = (double *)malloc((size_t)m * (size_t)n * sizeof(double));
    if (!W) return;
    for (int c = 0; c < n; c++)
        for (int r = 0; r < m; r++)
            CM(W, m, r, c) = CM(a, lda, r, c);

    memset(V_full, 0, (size_t)n * (size_t)n * sizeof(double));
    for (int i = 0; i < n; i++) CM(V_full, n, i, i) = 1.0;

    const int max_sweeps = 80;
    for (int sweep = 0; sweep < max_sweeps; sweep++) {
        double max_cos = 0.0;
        for (int p = 0; p < n - 1; p++) {
            for (int q = p + 1; q < n; q++) {
                double alpha = 0.0, beta = 0.0, gamma = 0.0;
                for (int r = 0; r < m; r++) {
                    double wp = CM(W, m, r, p);
                    double wq = CM(W, m, r, q);
                    alpha += wp * wp;
                    beta  += wq * wq;
                    gamma += wp * wq;
                }
                if (gamma == 0.0) continue;
                double denom = sqrt(alpha * beta);
                if (denom <= 0.0) continue;
                double rel = fabs(gamma) / denom;
                if (rel > max_cos) max_cos = rel;
                if (rel <= 1e-15) continue;

                double zeta = (beta - alpha) / (2.0 * gamma);
                double t = (zeta >= 0.0) ? (1.0 / (zeta + hypot(1.0, zeta)))
                                         : (-1.0 / (-zeta + hypot(1.0, zeta)));
                double c = 1.0 / hypot(1.0, t);
                double s = c * t;

                for (int r = 0; r < m; r++) {
                    double wp = CM(W, m, r, p);
                    double wq = CM(W, m, r, q);
                    CM(W, m, r, p) = c * wp - s * wq;
                    CM(W, m, r, q) = s * wp + c * wq;
                }
                for (int r = 0; r < n; r++) {
                    double vp = CM(V_full, n, r, p);
                    double vq = CM(V_full, n, r, q);
                    CM(V_full, n, r, p) = c * vp - s * vq;
                    CM(V_full, n, r, q) = s * vp + c * vq;
                }
            }
        }
        if (max_cos <= 1e-15) break;
    }

    for (int j = 0; j < n; j++) {
        double nrm = 0.0;
        for (int r = 0; r < m; r++) {
            double v = CM(W, m, r, j);
            nrm += v * v;
        }
        S[j] = sqrt(nrm);
    }

    /* Sort singular values descending */
    for (int i = 0; i < n - 1; i++) {
        int best = i;
        for (int j = i + 1; j < n; j++) {
            if (S[j] > S[best]) best = j;
        }
        if (best != i) {
            double ts = S[i]; S[i] = S[best]; S[best] = ts;
            for (int r = 0; r < m; r++) {
                double tw = CM(W, m, r, i);
                CM(W, m, r, i) = CM(W, m, r, best);
                CM(W, m, r, best) = tw;
            }
            for (int r = 0; r < n; r++) {
                double tv = CM(V_full, n, r, i);
                CM(V_full, n, r, i) = CM(V_full, n, r, best);
                CM(V_full, n, r, best) = tv;
            }
        }
    }

    memset(U_full, 0, (size_t)m * (size_t)m * sizeof(double));
    double tol = (S[0] > 0.0 ? S[0] : 1.0) * 1e-14 * (double)m;
    int valid_u = 0;
    for (int j = 0; j < n; j++) {
        if (S[j] > tol) {
            double inv_s = 1.0 / S[j];
            for (int r = 0; r < m; r++) {
                CM(U_full, m, r, j) = CM(W, m, r, j) * inv_s;
            }
            valid_u++;
        }
    }
    /* If rank-deficient or m > n, complete remaining columns of U_full to an orthonormal M x M basis */
    if (valid_u < n) {
        /* Pack any zero-singular-value columns via basis completion */
        complete_orthonormal_basis(U_full, m, valid_u);
    } else if (n < m) {
        complete_orthonormal_basis(U_full, m, n);
    }
    free(W);
}

void dgesvd$NEWLAPACK(const char *jobu, const char *jobvt, const __LAPACK_int *m_p, const __LAPACK_int *n_p, double *a, const __LAPACK_int *lda_p, double *s, double *u, const __LAPACK_int *ldu_p, double *vt, const __LAPACK_int *ldvt_p, double *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("jobu=%c jobvt=%c m=%d n=%d lwork=%d", jobu ? *jobu : '?', jobvt ? *jobvt : '?', m_p ? *m_p : -1, n_p ? *n_p : -1, lwork_p ? *lwork_p : 0);
    if (!info) return;
    *info = 0;
    char ju = jobu ? (char)toupper((unsigned char)*jobu) : '?';
    char jvt = jobvt ? (char)toupper((unsigned char)*jobvt) : '?';
    if (ju != 'A' && ju != 'S' && ju != 'O' && ju != 'N') { *info = -1; return; }
    if (jvt != 'A' && jvt != 'S' && jvt != 'O' && jvt != 'N') { *info = -2; return; }
    if (ju == 'O' && jvt == 'O') { *info = -2; return; }

    int m = m_p ? *m_p : -1;
    int n = n_p ? *n_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldu = ldu_p ? *ldu_p : 0;
    int ldvt = ldvt_p ? *ldvt_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    if (m < 0) { *info = -3; return; }
    if (n < 0) { *info = -4; return; }
    int min_mn = (m < n) ? m : n;
    int max_mn = (m > n) ? m : n;
    if (lda < (m > 1 ? m : 1)) { *info = -6; return; }
    int req_ldu = (ju == 'A' || ju == 'S') ? (m > 1 ? m : 1) : 1;
    if (ldu < req_ldu) { *info = -9; return; }
    int req_ldvt = (jvt == 'A') ? (n > 1 ? n : 1) : ((jvt == 'S') ? (min_mn > 1 ? min_mn : 1) : 1);
    if (ldvt < req_ldvt) { *info = -11; return; }

    int opt_work = (5 * min_mn + max_mn > 1) ? (5 * min_mn + max_mn) : 1;
    if (lwork == -1) {
        if (work) work[0] = (double)opt_work;
        return;
    }
    if (lwork < 1) { *info = -13; return; }
    if (work) work[0] = (double)opt_work;
    if (m == 0 || n == 0) return;
    if (!a || !s) { *info = -5; return; }

    double *U_full = (double *)malloc((size_t)m * (size_t)m * sizeof(double));
    double *V_full = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    if (!U_full || !V_full) { free(U_full); free(V_full); *info = -5; return; }

    compute_full_svd_double(m, n, a, lda, s, U_full, V_full);

    if (ju == 'A' && u) {
        for (int c = 0; c < m; c++)
            for (int r = 0; r < m; r++)
                CM(u, ldu, r, c) = CM(U_full, m, r, c);
    } else if (ju == 'S' && u) {
        for (int c = 0; c < min_mn; c++)
            for (int r = 0; r < m; r++)
                CM(u, ldu, r, c) = CM(U_full, m, r, c);
    } else if (ju == 'O') {
        for (int c = 0; c < min_mn; c++)
            for (int r = 0; r < m; r++)
                CM(a, lda, r, c) = CM(U_full, m, r, c);
    }

    if (jvt == 'A' && vt) {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < n; r++)
                CM(vt, ldvt, r, c) = CM(V_full, n, c, r);
    } else if (jvt == 'S' && vt) {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < min_mn; r++)
                CM(vt, ldvt, r, c) = CM(V_full, n, c, r);
    } else if (jvt == 'O') {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < min_mn; r++)
                CM(a, lda, r, c) = CM(V_full, n, c, r);
    }

    free(U_full);
    free(V_full);
}

void sgesvd$NEWLAPACK(const char *jobu, const char *jobvt, const __LAPACK_int *m_p, const __LAPACK_int *n_p, float *a, const __LAPACK_int *lda_p, float *s, float *u, const __LAPACK_int *ldu_p, float *vt, const __LAPACK_int *ldvt_p, float *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("jobu=%c jobvt=%c m=%d n=%d lwork=%d", jobu ? *jobu : '?', jobvt ? *jobvt : '?', m_p ? *m_p : -1, n_p ? *n_p : -1, lwork_p ? *lwork_p : 0);
    if (!info) return;
    *info = 0;
    char ju = jobu ? (char)toupper((unsigned char)*jobu) : '?';
    char jvt = jobvt ? (char)toupper((unsigned char)*jobvt) : '?';
    if (ju != 'A' && ju != 'S' && ju != 'O' && ju != 'N') { *info = -1; return; }
    if (jvt != 'A' && jvt != 'S' && jvt != 'O' && jvt != 'N') { *info = -2; return; }
    if (ju == 'O' && jvt == 'O') { *info = -2; return; }

    int m = m_p ? *m_p : -1;
    int n = n_p ? *n_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldu = ldu_p ? *ldu_p : 0;
    int ldvt = ldvt_p ? *ldvt_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    if (m < 0) { *info = -3; return; }
    if (n < 0) { *info = -4; return; }
    int min_mn = (m < n) ? m : n;
    int max_mn = (m > n) ? m : n;
    if (lda < (m > 1 ? m : 1)) { *info = -6; return; }
    int req_ldu = (ju == 'A' || ju == 'S') ? (m > 1 ? m : 1) : 1;
    if (ldu < req_ldu) { *info = -9; return; }
    int req_ldvt = (jvt == 'A') ? (n > 1 ? n : 1) : ((jvt == 'S') ? (min_mn > 1 ? min_mn : 1) : 1);
    if (ldvt < req_ldvt) { *info = -11; return; }

    int opt_work = (5 * min_mn + max_mn > 1) ? (5 * min_mn + max_mn) : 1;
    if (lwork == -1) {
        if (work) work[0] = (float)opt_work;
        return;
    }
    if (lwork < 1) { *info = -13; return; }
    if (work) work[0] = (float)opt_work;
    if (m == 0 || n == 0) return;
    if (!a || !s) { *info = -5; return; }

    double *da = (double *)malloc((size_t)m * (size_t)n * sizeof(double));
    double *ds = (double *)malloc((size_t)min_mn * sizeof(double));
    double *U_full = (double *)malloc((size_t)m * (size_t)m * sizeof(double));
    double *V_full = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    if (!da || !ds || !U_full || !V_full) {
        free(da); free(ds); free(U_full); free(V_full);
        *info = -5;
        return;
    }
    for (int c = 0; c < n; c++)
        for (int r = 0; r < m; r++)
            CM(da, m, r, c) = (double)CM(a, lda, r, c);

    compute_full_svd_double(m, n, da, m, ds, U_full, V_full);
    for (int i = 0; i < min_mn; i++) s[i] = (float)ds[i];

    if (ju == 'A' && u) {
        for (int c = 0; c < m; c++)
            for (int r = 0; r < m; r++)
                CM(u, ldu, r, c) = (float)CM(U_full, m, r, c);
    } else if (ju == 'S' && u) {
        for (int c = 0; c < min_mn; c++)
            for (int r = 0; r < m; r++)
                CM(u, ldu, r, c) = (float)CM(U_full, m, r, c);
    } else if (ju == 'O') {
        for (int c = 0; c < min_mn; c++)
            for (int r = 0; r < m; r++)
                CM(a, lda, r, c) = (float)CM(U_full, m, r, c);
    }

    if (jvt == 'A' && vt) {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < n; r++)
                CM(vt, ldvt, r, c) = (float)CM(V_full, n, c, r);
    } else if (jvt == 'S' && vt) {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < min_mn; r++)
                CM(vt, ldvt, r, c) = (float)CM(V_full, n, c, r);
    } else if (jvt == 'O') {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < min_mn; r++)
                CM(a, lda, r, c) = (float)CM(V_full, n, c, r);
    }

    free(da);
    free(ds);
    free(U_full);
    free(V_full);
}

/* ============================================================================
 * 5. Householder QR: sgeqrf$NEWLAPACK & sormqr$NEWLAPACK
 * ============================================================================ */

void sgeqrf$NEWLAPACK(const __LAPACK_int *m_p, const __LAPACK_int *n_p, float *a, const __LAPACK_int *lda_p, float *tau, float *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("m=%d n=%d lwork=%d", m_p ? *m_p : -1, n_p ? *n_p : -1, lwork_p ? *lwork_p : 0);
    if (!info) return;
    *info = 0;
    int m = m_p ? *m_p : -1;
    int n = n_p ? *n_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    if (m < 0) { *info = -1; return; }
    if (n < 0) { *info = -2; return; }
    if (lda < (m > 1 ? m : 1)) { *info = -4; return; }

    int opt_work = (n > 1) ? n : 1;
    if (lwork == -1) {
        if (work) work[0] = (float)opt_work;
        return;
    }
    if (lwork < 1) { *info = -7; return; }
    if (work) work[0] = (float)opt_work;
    int kmax = (m < n) ? m : n;
    if (kmax == 0) return;
    if (!a || !tau) { *info = -3; return; }

    for (int i = 0; i < kmax; i++) {
        double xnorm2 = 0.0;
        for (int r = i + 1; r < m; r++) {
            double v = (double)CM(a, lda, r, i);
            xnorm2 += v * v;
        }
        if (xnorm2 == 0.0) {
            tau[i] = 0.0f;
            continue;
        }
        double alpha = (double)CM(a, lda, i, i);
        double beta = (alpha >= 0.0 ? -1.0 : 1.0) * sqrt(alpha * alpha + xnorm2);
        double ti = (beta - alpha) / beta;
        double scale = 1.0 / (alpha - beta);
        CM(a, lda, i, i) = (float)beta;
        for (int r = i + 1; r < m; r++) {
            CM(a, lda, r, i) = (float)((double)CM(a, lda, r, i) * scale);
        }
        tau[i] = (float)ti;

        /* Apply H_i = I - tau_i * v_i * v_i^T to trailing columns i+1..n-1 */
        for (int c = i + 1; c < n; c++) {
            double dot = (double)CM(a, lda, i, c);
            for (int r = i + 1; r < m; r++) {
                dot += (double)CM(a, lda, r, i) * (double)CM(a, lda, r, c);
            }
            double w = ti * dot;
            CM(a, lda, i, c) = (float)((double)CM(a, lda, i, c) - w);
            for (int r = i + 1; r < m; r++) {
                CM(a, lda, r, c) = (float)((double)CM(a, lda, r, c) - w * (double)CM(a, lda, r, i));
            }
        }
    }
}

void sormqr$NEWLAPACK(const char *side, const char *trans, const __LAPACK_int *m_p, const __LAPACK_int *n_p, const __LAPACK_int *k_p, float *a, const __LAPACK_int *lda_p, const float *tau, float *c, const __LAPACK_int *ldc_p, float *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("side=%c trans=%c m=%d n=%d k=%d", side ? *side : '?', trans ? *trans : '?', m_p ? *m_p : -1, n_p ? *n_p : -1, k_p ? *k_p : -1);
    if (!info) return;
    *info = 0;
    char sd = side ? (char)toupper((unsigned char)*side) : '?';
    char tr = trans ? (char)toupper((unsigned char)*trans) : '?';
    if (sd != 'L' && sd != 'R') { *info = -1; return; }
    if (tr != 'N' && tr != 'T') { *info = -2; return; }

    int m = m_p ? *m_p : -1;
    int n = n_p ? *n_p : -1;
    int k = k_p ? *k_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldc = ldc_p ? *ldc_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    int nq = (sd == 'L') ? m : n;
    if (m < 0) { *info = -3; return; }
    if (n < 0) { *info = -4; return; }
    if (k < 0 || k > nq) { *info = -5; return; }
    if (lda < (nq > 1 ? nq : 1)) { *info = -7; return; }
    if (ldc < (m > 1 ? m : 1)) { *info = -10; return; }

    int opt_work = (sd == 'L') ? (n > 1 ? n : 1) : (m > 1 ? m : 1);
    if (lwork == -1) {
        if (work) work[0] = (float)opt_work;
        return;
    }
    if (lwork < 1) { *info = -12; return; }
    if (work) work[0] = (float)opt_work;
    if (m == 0 || n == 0 || k == 0) return;
    if (!a || !tau || !c) { *info = -6; return; }

    /* Q = H_0 * H_1 * ... * H_{k-1}
     * Left + NoTrans:  C <- H_0 ... H_{k-1} C   (apply i = k-1 down to 0)
     * Left + Trans:    C <- H_{k-1} ... H_0 C   (apply i = 0 up to k-1)
     * Right + NoTrans: C <- C H_0 ... H_{k-1}   (apply i = 0 up to k-1)
     * Right + Trans:   C <- C H_{k-1} ... H_0   (apply i = k-1 down to 0)
     */
    bool forward = ((sd == 'L' && tr == 'T') || (sd == 'R' && tr == 'N'));
    int i_start = forward ? 0 : (k - 1);
    int i_end   = forward ? k : -1;
    int i_step  = forward ? +1 : -1;

    for (int i = i_start; i != i_end; i += i_step) {
        double ti = (double)tau[i];
        if (ti == 0.0) continue;
        if (sd == 'L') {
            for (int col = 0; col < n; col++) {
                double dot = (double)CM(c, ldc, i, col);
                for (int r = i + 1; r < m; r++) {
                    dot += (double)CM(a, lda, r, i) * (double)CM(c, ldc, r, col);
                }
                double w = ti * dot;
                CM(c, ldc, i, col) = (float)((double)CM(c, ldc, i, col) - w);
                for (int r = i + 1; r < m; r++) {
                    CM(c, ldc, r, col) = (float)((double)CM(c, ldc, r, col) - w * (double)CM(a, lda, r, i));
                }
            }
        } else {
            for (int row = 0; row < m; row++) {
                double dot = (double)CM(c, ldc, row, i);
                for (int col = i + 1; col < n; col++) {
                    dot += (double)CM(c, ldc, row, col) * (double)CM(a, lda, col, i);
                }
                double w = ti * dot;
                CM(c, ldc, row, i) = (float)((double)CM(c, ldc, row, i) - w);
                for (int col = i + 1; col < n; col++) {
                    CM(c, ldc, row, col) = (float)((double)CM(c, ldc, row, col) - w * (double)CM(a, lda, col, i));
                }
            }
        }
    }
}

/* ============================================================================
 * 6. Nonsymmetric Eigensolver: dgeev$NEWLAPACK & sgeev$NEWLAPACK
 *    (Householder Hessenberg + Francis Implicit Double-Shift QR + Backsolve)
 * ============================================================================ */

static void hessenberg_reduce_double(int n, double *H, double *Z) {
    for (int k = 0; k < n - 2; k++) {
        double norm2 = 0.0;
        for (int i = k + 1; i < n; i++) {
            double v = CM(H, n, i, k);
            norm2 += v * v;
        }
        if (norm2 <= 0.0) continue;
        double x0 = CM(H, n, k + 1, k);
        double alpha = (x0 >= 0.0 ? -1.0 : 1.0) * sqrt(norm2);
        double vnorm2 = norm2 - x0 * x0 + (x0 - alpha) * (x0 - alpha);
        if (vnorm2 <= 0.0) continue;
        double *v = (double *)calloc((size_t)n, sizeof(double));
        if (!v) return;
        v[k + 1] = x0 - alpha;
        for (int i = k + 2; i < n; i++) v[i] = CM(H, n, i, k);
        double inv = sqrt(2.0 / vnorm2);
        for (int i = k + 1; i < n; i++) v[i] *= inv;

        /* H <- (I - v v^T) H */
        for (int c = k; c < n; c++) {
            double dot = 0.0;
            for (int r = k + 1; r < n; r++) dot += v[r] * CM(H, n, r, c);
            for (int r = k + 1; r < n; r++) CM(H, n, r, c) -= v[r] * dot;
        }
        /* H <- H (I - v v^T) */
        for (int r = 0; r < n; r++) {
            double dot = 0.0;
            for (int c = k + 1; c < n; c++) dot += CM(H, n, r, c) * v[c];
            for (int c = k + 1; c < n; c++) CM(H, n, r, c) -= dot * v[c];
        }
        /* Z <- Z (I - v v^T) */
        if (Z) {
            for (int r = 0; r < n; r++) {
                double dot = 0.0;
                for (int c = k + 1; c < n; c++) dot += CM(Z, n, r, c) * v[c];
                for (int c = k + 1; c < n; c++) CM(Z, n, r, c) -= dot * v[c];
            }
        }
        CM(H, n, k + 1, k) = alpha;
        for (int r = k + 2; r < n; r++) CM(H, n, r, k) = 0.0;
        free(v);
    }
}

static void apply_givens(double a, double b, double *c, double *s) {
    if (b == 0.0) { *c = 1.0; *s = 0.0; return; }
    double r = hypot(a, b);
    *c = a / r;
    *s = -b / r;
}

static int francis_schur_double(int n, double *H, double *Z) {
    int hi = n - 1;
    int iter = 0;
    const int max_iter = 120 * (n > 1 ? n : 1);

    while (hi > 0 && iter < max_iter) {
        /* Deflate negligible subdiagonals */
        int l = hi;
        while (l > 0) {
            double scale = fabs(CM(H, n, l - 1, l - 1)) + fabs(CM(H, n, l, l));
            if (scale == 0.0) scale = 1.0;
            if (fabs(CM(H, n, l, l - 1)) <= 2.2e-15 * scale) {
                CM(H, n, l, l - 1) = 0.0;
                break;
            }
            l--;
        }
        if (l == hi) {
            hi--;
            iter = 0;
            continue;
        }
        if (l == hi - 1) {
            double h00 = CM(H, n, hi - 1, hi - 1);
            double h01 = CM(H, n, hi - 1, hi);
            double h10 = CM(H, n, hi, hi - 1);
            double h11 = CM(H, n, hi, hi);
            double p = 0.5 * (h00 - h11);
            double disc = p * p + h01 * h10;
            if (disc >= 0.0) {
                /* Real eigenvalues in 2x2 block: reduce to upper triangular via Givens rotation */
                double z = p + (p >= 0.0 ? sqrt(disc) : -sqrt(disc));
                double c, s;
                apply_givens(z, h10, &c, &s);
                for (int col = l; col < n; col++) {
                    double r0 = CM(H, n, hi - 1, col);
                    double r1 = CM(H, n, hi, col);
                    CM(H, n, hi - 1, col) = c * r0 - s * r1;
                    CM(H, n, hi, col)     = s * r0 + c * r1;
                }
                for (int row = 0; row <= hi; row++) {
                    double c0 = CM(H, n, row, hi - 1);
                    double c1 = CM(H, n, row, hi);
                    CM(H, n, row, hi - 1) = c * c0 - s * c1;
                    CM(H, n, row, hi)     = s * c0 + c * c1;
                }
                if (Z) {
                    for (int row = 0; row < n; row++) {
                        double z0 = CM(Z, n, row, hi - 1);
                        double z1 = CM(Z, n, row, hi);
                        CM(Z, n, row, hi - 1) = c * z0 - s * z1;
                        CM(Z, n, row, hi)     = s * z0 + c * z1;
                    }
                }
                CM(H, n, hi, hi - 1) = 0.0;
            }
            hi -= 2;
            iter = 0;
            continue;
        }

        iter++;
        double h_mm = CM(H, n, hi - 1, hi - 1);
        double h_mn = CM(H, n, hi - 1, hi);
        double h_nm = CM(H, n, hi, hi - 1);
        double h_nn = CM(H, n, hi, hi);
        double tr = h_mm + h_nn;
        double det = h_mm * h_nn - h_mn * h_nm;
        if (iter % 15 == 0) {
            double ex = fabs(CM(H, n, hi, hi - 1)) + fabs(CM(H, n, hi - 1, hi - 2));
            tr = 1.5 * ex;
            det = ex * ex;
        }

        double h00 = CM(H, n, l, l);
        double h10 = CM(H, n, l + 1, l);
        double h01 = CM(H, n, l, l + 1);
        double h11 = CM(H, n, l + 1, l + 1);
        double h21 = CM(H, n, l + 2, l + 1);

        double x = h00 * h00 + h01 * h10 - tr * h00 + det;
        double y = h10 * (h00 + h11 - tr);
        double z = h10 * h21;

        for (int k = l; k <= hi - 1; k++) {
            int nr = (k + 2 <= hi) ? 3 : 2;
            if (k > l) {
                x = CM(H, n, k, k - 1);
                y = CM(H, n, k + 1, k - 1);
                z = (nr == 3) ? CM(H, n, k + 2, k - 1) : 0.0;
            }
            double nrm = sqrt(x * x + y * y + z * z);
            if (nrm == 0.0) continue;
            double v[3] = { x / nrm, y / nrm, (nr == 3) ? (z / nrm) : 0.0 };
            double sgn = (v[0] >= 0.0) ? 1.0 : -1.0;
            v[0] += sgn;
            double vn2 = v[0] * v[0] + v[1] * v[1] + v[2] * v[2];
            if (vn2 == 0.0) continue;
            double tau = 2.0 / vn2;

            int c_start = (k > l) ? (k - 1) : l;
            for (int col = c_start; col < n; col++) {
                double dot = v[0] * CM(H, n, k, col) + v[1] * CM(H, n, k + 1, col) +
                             ((nr == 3) ? v[2] * CM(H, n, k + 2, col) : 0.0);
                double w = tau * dot;
                CM(H, n, k, col)     -= w * v[0];
                CM(H, n, k + 1, col) -= w * v[1];
                if (nr == 3) CM(H, n, k + 2, col) -= w * v[2];
            }
            int r_end = (k + 3 <= hi) ? (k + 3) : hi;
            for (int row = 0; row <= r_end; row++) {
                double dot = v[0] * CM(H, n, row, k) + v[1] * CM(H, n, row, k + 1) +
                             ((nr == 3) ? v[2] * CM(H, n, row, k + 2) : 0.0);
                double w = tau * dot;
                CM(H, n, row, k)     -= w * v[0];
                CM(H, n, row, k + 1) -= w * v[1];
                if (nr == 3) CM(H, n, row, k + 2) -= w * v[2];
            }
            if (Z) {
                for (int row = 0; row < n; row++) {
                    double dot = v[0] * CM(Z, n, row, k) + v[1] * CM(Z, n, row, k + 1) +
                                 ((nr == 3) ? v[2] * CM(Z, n, row, k + 2) : 0.0);
                    double w = tau * dot;
                    CM(Z, n, row, k)     -= w * v[0];
                    CM(Z, n, row, k + 1) -= w * v[1];
                    if (nr == 3) CM(Z, n, row, k + 2) -= w * v[2];
                }
            }
            if (k > l) {
                CM(H, n, k + 1, k - 1) = 0.0;
                if (nr == 3) CM(H, n, k + 2, k - 1) = 0.0;
            }
        }
    }
    return (hi > 0) ? (hi + 1) : 0;
}

/* Solve (A - (wr + i*wi) I) v = 0 via inverse-shifted complex Gaussian elimination */
static void compute_eigenvector_pair(int n, const double *A_orig, int lda, bool transpose_a, double wr, double wi, double *vr_re, double *vr_im) {
    /* Build 2n x 2n real system if complex, or n x n real system if wi == 0, with tiny shift perturbation */
    double norm_a = 0.0;
    for (int c = 0; c < n; c++)
        for (int r = 0; r < n; r++)
            norm_a += fabs(CM(A_orig, lda, r, c));
    double eps = (norm_a > 0.0 ? norm_a : 1.0) * 1e-12;

    if (wi == 0.0) {
        double *M = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
        double *x = (double *)malloc((size_t)n * sizeof(double));
        if (!M || !x) { free(M); free(x); return; }
        for (int iter = 0; iter < 3; iter++) {
            for (int c = 0; c < n; c++) {
                for (int r = 0; r < n; r++) {
                    double v = transpose_a ? CM(A_orig, lda, c, r) : CM(A_orig, lda, r, c);
                    if (r == c) v -= (wr + eps);
                    CM(M, n, r, c) = v;
                }
            }
            if (iter == 0) {
                for (int i = 0; i < n; i++) x[i] = 1.0 / sqrt((double)n) + 0.013 * (double)(i + 1);
            }
            int st = dense_lu_solve_double(n, 1, M, n, NULL, x, n);
            if (st != 0) eps *= 10.0;
            double nrm = 0.0;
            for (int i = 0; i < n; i++) nrm += x[i] * x[i];
            nrm = sqrt(nrm);
            if (nrm > 0.0) {
                for (int i = 0; i < n; i++) x[i] /= nrm;
            }
        }
        /* LAPACK convention: largest-magnitude element positive */
        int best = 0;
        for (int i = 1; i < n; i++) if (fabs(x[i]) > fabs(x[best])) best = i;
        double sgn = (x[best] < 0.0) ? -1.0 : 1.0;
        for (int i = 0; i < n; i++) vr_re[i] = sgn * x[i];
        free(M);
        free(x);
    } else {
        int n2 = 2 * n;
        double *M = (double *)malloc((size_t)n2 * (size_t)n2 * sizeof(double));
        double *x = (double *)malloc((size_t)n2 * sizeof(double));
        if (!M || !x) { free(M); free(x); return; }
        for (int iter = 0; iter < 3; iter++) {
            memset(M, 0, (size_t)n2 * (size_t)n2 * sizeof(double));
            for (int c = 0; c < n; c++) {
                for (int r = 0; r < n; r++) {
                    double v = transpose_a ? CM(A_orig, lda, c, r) : CM(A_orig, lda, r, c);
                    double re = v - ((r == c) ? (wr + eps) : 0.0);
                    double im = (r == c) ? -wi : 0.0;
                    /* (re + i*im)*(xr + i*xi) = (re*xr - im*xi) + i*(im*xr + re*xi) */
                    CM(M, n2, r, c)         = re;
                    CM(M, n2, r, c + n)     = -im;
                    CM(M, n2, r + n, c)     = im;
                    CM(M, n2, r + n, c + n) = re;
                }
            }
            if (iter == 0) {
                for (int i = 0; i < n; i++) {
                    x[i]     = 1.0 / sqrt((double)n) + 0.011 * (double)(i + 1);
                    x[i + n] = 0.017 * (double)(i + 1);
                }
            }
            int st = dense_lu_solve_double(n2, 1, M, n2, NULL, x, n2);
            if (st != 0) eps *= 10.0;
            double nrm = 0.0;
            for (int i = 0; i < n2; i++) nrm += x[i] * x[i];
            nrm = sqrt(nrm);
            if (nrm > 0.0) {
                for (int i = 0; i < n2; i++) x[i] /= nrm;
            }
        }
        /* Rotate complex phase so largest-magnitude component is real and >= 0 (LAPACK dgeev convention) */
        int best = 0;
        double best_mag = -1.0;
        for (int i = 0; i < n; i++) {
            double mag = hypot(x[i], x[i + n]);
            if (mag > best_mag) { best_mag = mag; best = i; }
        }
        double cr = (best_mag > 0.0) ? (x[best] / best_mag) : 1.0;
        double ci = (best_mag > 0.0) ? (-x[best + n] / best_mag) : 0.0;
        for (int i = 0; i < n; i++) {
            double xr = x[i], xi = x[i + n];
            vr_re[i] = cr * xr - ci * xi;
            vr_im[i] = cr * xi + ci * xr;
        }
        free(M);
        free(x);
    }
}

void dgeev$NEWLAPACK(const char *jobvl, const char *jobvr, const __LAPACK_int *n_p, double *a, const __LAPACK_int *lda_p, double *wr, double *wi, double *vl, const __LAPACK_int *ldvl_p, double *vr, const __LAPACK_int *ldvr_p, double *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("jobvl=%c jobvr=%c n=%d lwork=%d", jobvl ? *jobvl : '?', jobvr ? *jobvr : '?', n_p ? *n_p : -1, lwork_p ? *lwork_p : 0);
    if (!info) return;
    *info = 0;
    char jvl = jobvl ? (char)toupper((unsigned char)*jobvl) : '?';
    char jvr = jobvr ? (char)toupper((unsigned char)*jobvr) : '?';
    if (jvl != 'N' && jvl != 'V') { *info = -1; return; }
    if (jvr != 'N' && jvr != 'V') { *info = -2; return; }

    int n = n_p ? *n_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldvl = ldvl_p ? *ldvl_p : 0;
    int ldvr = ldvr_p ? *ldvr_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    if (n < 0) { *info = -3; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -5; return; }
    if (ldvl < ((jvl == 'V') ? (n > 1 ? n : 1) : 1)) { *info = -9; return; }
    if (ldvr < ((jvr == 'V') ? (n > 1 ? n : 1) : 1)) { *info = -11; return; }

    int opt_work = ((jvl == 'V' || jvr == 'V') ? 4 : 3) * (n > 1 ? n : 1);
    if (lwork == -1) {
        if (work) work[0] = (double)opt_work;
        return;
    }
    if (lwork < 1) { *info = -13; return; }
    if (work) work[0] = (double)opt_work;
    if (n == 0) return;
    if (!a || !wr || !wi) { *info = -4; return; }

    double *A_orig = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    double *H = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    if (!A_orig || !H) { free(A_orig); free(H); *info = -4; return; }
    for (int c = 0; c < n; c++) {
        for (int r = 0; r < n; r++) {
            double v = CM(a, lda, r, c);
            CM(A_orig, n, r, c) = v;
            CM(H, n, r, c) = v;
        }
    }

    hessenberg_reduce_double(n, H, NULL);
    *info = francis_schur_double(n, H, NULL);

    int idx = 0;
    while (idx < n) {
        if (idx + 1 < n && fabs(CM(H, n, idx + 1, idx)) > 0.0) {
            double h00 = CM(H, n, idx, idx);
            double h01 = CM(H, n, idx, idx + 1);
            double h10 = CM(H, n, idx + 1, idx);
            double h11 = CM(H, n, idx + 1, idx + 1);
            double real_p = 0.5 * (h00 + h11);
            double disc = 0.25 * (h00 - h11) * (h00 - h11) + h01 * h10;
            double imag_p = (disc < 0.0) ? sqrt(-disc) : 0.0;
            wr[idx]     = real_p;
            wi[idx]     = +imag_p;
            wr[idx + 1] = real_p;
            wi[idx + 1] = -imag_p;
            if (jvr == 'V' && vr) {
                compute_eigenvector_pair(n, A_orig, n, false, real_p, imag_p,
                                         &CM(vr, ldvr, 0, idx), &CM(vr, ldvr, 0, idx + 1));
            }
            if (jvl == 'V' && vl) {
                /* Left eigenvector u^H A = lambda u^H <=> A^T u = conj(lambda) u => u = conj(w) where A^T w = lambda w */
                compute_eigenvector_pair(n, A_orig, n, true, real_p, -imag_p,
                                         &CM(vl, ldvl, 0, idx), &CM(vl, ldvl, 0, idx + 1));
            }
            idx += 2;
        } else {
            wr[idx] = CM(H, n, idx, idx);
            wi[idx] = 0.0;
            if (jvr == 'V' && vr) {
                compute_eigenvector_pair(n, A_orig, n, false, wr[idx], 0.0, &CM(vr, ldvr, 0, idx), NULL);
            }
            if (jvl == 'V' && vl) {
                compute_eigenvector_pair(n, A_orig, n, true, wr[idx], 0.0, &CM(vl, ldvl, 0, idx), NULL);
            }
            idx += 1;
        }
    }

    free(A_orig);
    free(H);
}

void sgeev$NEWLAPACK(const char *jobvl, const char *jobvr, const __LAPACK_int *n_p, float *a, const __LAPACK_int *lda_p, float *wr, float *wi, float *vl, const __LAPACK_int *ldvl_p, float *vr, const __LAPACK_int *ldvr_p, float *work, const __LAPACK_int *lwork_p, __LAPACK_int *info) {
    ACCEL_LOG("jobvl=%c jobvr=%c n=%d lwork=%d", jobvl ? *jobvl : '?', jobvr ? *jobvr : '?', n_p ? *n_p : -1, lwork_p ? *lwork_p : 0);
    if (!info) return;
    *info = 0;
    char jvl = jobvl ? (char)toupper((unsigned char)*jobvl) : '?';
    char jvr = jobvr ? (char)toupper((unsigned char)*jobvr) : '?';
    if (jvl != 'N' && jvl != 'V') { *info = -1; return; }
    if (jvr != 'N' && jvr != 'V') { *info = -2; return; }

    int n = n_p ? *n_p : -1;
    int lda = lda_p ? *lda_p : 0;
    int ldvl = ldvl_p ? *ldvl_p : 0;
    int ldvr = ldvr_p ? *ldvr_p : 0;
    int lwork = lwork_p ? *lwork_p : 0;
    if (n < 0) { *info = -3; return; }
    if (lda < (n > 1 ? n : 1)) { *info = -5; return; }
    if (ldvl < ((jvl == 'V') ? (n > 1 ? n : 1) : 1)) { *info = -9; return; }
    if (ldvr < ((jvr == 'V') ? (n > 1 ? n : 1) : 1)) { *info = -11; return; }

    int opt_work = ((jvl == 'V' || jvr == 'V') ? 4 : 3) * (n > 1 ? n : 1);
    if (lwork == -1) {
        if (work) work[0] = (float)opt_work;
        return;
    }
    if (lwork < 1) { *info = -13; return; }
    if (work) work[0] = (float)opt_work;
    if (n == 0) return;
    if (!a || !wr || !wi) { *info = -4; return; }

    double *da = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    double *dwr = (double *)malloc((size_t)n * sizeof(double));
    double *dwi = (double *)malloc((size_t)n * sizeof(double));
    double *dvl = (jvl == 'V') ? (double *)malloc((size_t)n * (size_t)n * sizeof(double)) : NULL;
    double *dvr = (jvr == 'V') ? (double *)malloc((size_t)n * (size_t)n * sizeof(double)) : NULL;
    double dwork = 0.0;
    __LAPACK_int ld_n = n, ld_1 = 1;
    __LAPACK_int dlwork = opt_work;
    if (!da || !dwr || !dwi || (jvl == 'V' && !dvl) || (jvr == 'V' && !dvr)) {
        free(da); free(dwr); free(dwi); free(dvl); free(dvr);
        *info = -4;
        return;
    }
    for (int c = 0; c < n; c++)
        for (int r = 0; r < n; r++)
            CM(da, n, r, c) = (double)CM(a, lda, r, c);

    dgeev$NEWLAPACK(jobvl, jobvr, n_p, da, &ld_n, dwr, dwi,
                    dvl, (jvl == 'V') ? &ld_n : &ld_1,
                    dvr, (jvr == 'V') ? &ld_n : &ld_1,
                    &dwork, &dlwork, info);
    for (int i = 0; i < n; i++) {
        wr[i] = (float)dwr[i];
        wi[i] = (float)dwi[i];
    }
    if (jvl == 'V' && vl) {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < n; r++)
                CM(vl, ldvl, r, c) = (float)CM(dvl, n, r, c);
    }
    if (jvr == 'V' && vr) {
        for (int c = 0; c < n; c++)
            for (int r = 0; r < n; r++)
                CM(vr, ldvr, r, c) = (float)CM(dvr, n, r, c);
    }
    free(da); free(dwr); free(dwi); free(dvl); free(dvr);
}

/* ============================================================================
 * 7. Apple Sparse Direct Solvers (CSC -> Dense SVD/QR/Symmetric Solve)
 * ============================================================================ */

typedef struct {
    int m;
    int n;
    double *dense_a; /* m x n column-major */
} SparseDensePayload;

static SparseDensePayload *unpack_csc_double(const SparseMatrixStructure *st, const double *vals_d, const float *vals_f) {
    if (!st || st->rowCount <= 0 || st->columnCount <= 0 || !st->columnStarts || !st->rowIndices) return NULL;
    int blk = (st->blockSize > 0) ? (int)st->blockSize : 1;
    int m = st->rowCount * blk;
    int n = st->columnCount * blk;
    SparseDensePayload *p = (SparseDensePayload *)calloc(1, sizeof(*p));
    if (!p) return NULL;
    p->m = m;
    p->n = n;
    p->dense_a = (double *)calloc((size_t)m * (size_t)n, sizeof(double));
    if (!p->dense_a) { free(p); return NULL; }

    bool sym = (st->attributes.kind == SparseSymmetric);
    bool tr  = st->attributes.transpose;
    size_t b2 = (size_t)blk * (size_t)blk;

    for (int bc = 0; bc < st->columnCount; bc++) {
        long p_start = st->columnStarts[bc];
        long p_end   = st->columnStarts[bc + 1];
        for (long idx = p_start; idx < p_end; idx++) {
            int br = st->rowIndices[idx];
            if (br < 0 || br >= st->rowCount) continue;
            for (int lc = 0; lc < blk; lc++) {
                for (int lr = 0; lr < blk; lr++) {
                    size_t off = (size_t)idx * b2 + (size_t)lc * (size_t)blk + (size_t)lr;
                    double v = vals_d ? vals_d[off] : (double)vals_f[off];
                    int r = br * blk + lr;
                    int c = bc * blk + lc;
                    if (tr && !sym) {
                        int tmp = r; r = c; c = tmp;
                    }
                    if (r < m && c < n) {
                        CM(p->dense_a, m, r, c) += v;
                        if (sym && r != c && r < n && c < m) {
                            CM(p->dense_a, m, c, r) += v;
                        }
                    }
                }
            }
        }
    }
    return p;
}

/* Solve min_x ||A x - b||_2 (minimum-norm least-squares via SVD) for nrhs columns */
static int solve_dense_lsq_svd(int m, int n, const double *A, const double *B, int ldb, double *X, int ldx, int nrhs) {
    int min_mn = (m < n) ? m : n;
    double *S = (double *)malloc((size_t)min_mn * sizeof(double));
    double *U = (double *)malloc((size_t)m * (size_t)m * sizeof(double));
    double *V = (double *)malloc((size_t)n * (size_t)n * sizeof(double));
    double *utb = (double *)malloc((size_t)min_mn * sizeof(double));
    if (!S || !U || !V || !utb) {
        free(S); free(U); free(V); free(utb);
        return -1;
    }
    compute_full_svd_double(m, n, A, m, S, U, V);
    double tol = (S[0] > 0.0 ? S[0] : 1.0) * 1e-12 * (double)(m > n ? m : n);

    for (int rhs = 0; rhs < nrhs; rhs++) {
        for (int k = 0; k < min_mn; k++) {
            double dot = 0.0;
            for (int r = 0; r < m; r++) dot += CM(U, m, r, k) * CM(B, ldb, r, rhs);
            utb[k] = (S[k] > tol) ? (dot / S[k]) : 0.0;
        }
        for (int i = 0; i < n; i++) {
            double sum = 0.0;
            for (int k = 0; k < min_mn; k++) sum += CM(V, n, i, k) * utb[k];
            CM(X, ldx, i, rhs) = sum;
        }
    }
    free(S); free(U); free(V); free(utb);
    return 0;
}

SparseSymbolicFactorOptions _SparseGetOptionsFromSymbolicFactor(SparseOpaqueSymbolicFactorization *factor) {
    ACCEL_LOG("factor=%p", (void *)factor);
    (void)factor;
    SparseSymbolicFactorOptions opts;
    memset(&opts, 0, sizeof(opts));
    opts.malloc = malloc;
    opts.free = free;
    return opts;
}

void _SparseTrap(void) {
    ACCEL_LOG("_SparseTrap invoked (non-fatal diagnostic)");
}

SparseOpaqueFactorization_Double _SparseFactorQR_Double(SparseFactorization_t factorType, const SparseMatrix_Double *Matrix, const SparseSymbolicFactorOptions *sfoptions, const SparseNumericFactorOptions *nfoptions) {
    ACCEL_LOG("factorType=%u Matrix=%p", (unsigned)factorType, (const void *)Matrix);
    (void)sfoptions;
    (void)nfoptions;
    SparseOpaqueFactorization_Double out;
    memset(&out, 0, sizeof(out));
    if (!Matrix || !Matrix->data) {
        out.status = SparseParameterError;
        out.symbolicFactorization.status = SparseParameterError;
        return out;
    }
    SparseDensePayload *p = unpack_csc_double(&Matrix->structure, Matrix->data, NULL);
    if (!p) {
        out.status = SparseInternalError;
        out.symbolicFactorization.status = SparseInternalError;
        return out;
    }
    out.status = SparseStatusOK;
    out.attributes = Matrix->structure.attributes;
    out.symbolicFactorization.status = SparseStatusOK;
    out.symbolicFactorization.rowCount = Matrix->structure.rowCount;
    out.symbolicFactorization.columnCount = Matrix->structure.columnCount;
    out.symbolicFactorization.attributes = Matrix->structure.attributes;
    out.symbolicFactorization.blockSize = Matrix->structure.blockSize ? Matrix->structure.blockSize : 1;
    out.symbolicFactorization.type = factorType;
    out.numericFactorization = p;
    return out;
}

SparseOpaqueFactorization_Float _SparseFactorQR_Float(SparseFactorization_t factorType, const SparseMatrix_Float *Matrix, const SparseSymbolicFactorOptions *sfoptions, const SparseNumericFactorOptions *nfoptions) {
    ACCEL_LOG("factorType=%u Matrix=%p", (unsigned)factorType, (const void *)Matrix);
    (void)sfoptions;
    (void)nfoptions;
    SparseOpaqueFactorization_Float out;
    memset(&out, 0, sizeof(out));
    if (!Matrix || !Matrix->data) {
        out.status = SparseParameterError;
        out.symbolicFactorization.status = SparseParameterError;
        return out;
    }
    SparseDensePayload *p = unpack_csc_double(&Matrix->structure, NULL, Matrix->data);
    if (!p) {
        out.status = SparseInternalError;
        out.symbolicFactorization.status = SparseInternalError;
        return out;
    }
    out.status = SparseStatusOK;
    out.attributes = Matrix->structure.attributes;
    out.symbolicFactorization.status = SparseStatusOK;
    out.symbolicFactorization.rowCount = Matrix->structure.rowCount;
    out.symbolicFactorization.columnCount = Matrix->structure.columnCount;
    out.symbolicFactorization.attributes = Matrix->structure.attributes;
    out.symbolicFactorization.blockSize = Matrix->structure.blockSize ? Matrix->structure.blockSize : 1;
    out.symbolicFactorization.type = factorType;
    out.numericFactorization = p;
    return out;
}

SparseOpaqueFactorization_Double _SparseFactorSymmetric_Double(SparseFactorization_t factorType, const SparseMatrix_Double *Matrix, const SparseSymbolicFactorOptions *sfoptions, const SparseNumericFactorOptions *nfoptions) {
    ACCEL_LOG("factorType=%u Matrix=%p", (unsigned)factorType, (const void *)Matrix);
    SparseOpaqueFactorization_Double out = _SparseFactorQR_Double(factorType, Matrix, sfoptions, nfoptions);
    if (out.status == SparseStatusOK && factorType == SparseFactorizationCholesky && out.numericFactorization) {
        SparseDensePayload *p = (SparseDensePayload *)out.numericFactorization;
        if (p->m != p->n) {
            out.status = SparseParameterError;
            return out;
        }
        /* Check positive-definiteness via Cholesky probe */
        double *copy = (double *)malloc((size_t)p->n * (size_t)p->n * sizeof(double));
        double dummy_b = 0.0;
        if (copy) {
            memcpy(copy, p->dense_a, (size_t)p->n * (size_t)p->n * sizeof(double));
            __LAPACK_int n = p->n, nrhs = 0, info = 0;
            /* Run Cholesky diagonal check */
            for (int j = 0; j < n; j++) {
                double d = CM(copy, n, j, j);
                for (int k = 0; k < j; k++) { double l = CM(copy, n, j, k); d -= l * l; }
                if (!(d > 0.0)) { info = j + 1; break; }
                double ljj = sqrt(d);
                CM(copy, n, j, j) = ljj;
                for (int i = j + 1; i < n; i++) {
                    double s = CM(copy, n, i, j);
                    for (int k = 0; k < j; k++) s -= CM(copy, n, i, k) * CM(copy, n, j, k);
                    CM(copy, n, i, j) = s / ljj;
                }
            }
            (void)nrhs;
            (void)dummy_b;
            free(copy);
            if (info != 0) out.status = SparseMatrixIsSingular;
        }
    }
    return out;
}

SparseOpaqueFactorization_Float _SparseFactorSymmetric_Float(SparseFactorization_t factorType, const SparseMatrix_Float *Matrix, const SparseSymbolicFactorOptions *sfoptions, const SparseNumericFactorOptions *nfoptions) {
    ACCEL_LOG("factorType=%u Matrix=%p", (unsigned)factorType, (const void *)Matrix);
    SparseOpaqueFactorization_Float out = _SparseFactorQR_Float(factorType, Matrix, sfoptions, nfoptions);
    if (out.status == SparseStatusOK && factorType == SparseFactorizationCholesky && out.numericFactorization) {
        SparseDensePayload *p = (SparseDensePayload *)out.numericFactorization;
        if (p->m == p->n) {
            double *copy = (double *)malloc((size_t)p->n * (size_t)p->n * sizeof(double));
            if (copy) {
                memcpy(copy, p->dense_a, (size_t)p->n * (size_t)p->n * sizeof(double));
                int n = p->n, info = 0;
                for (int j = 0; j < n; j++) {
                    double d = CM(copy, n, j, j);
                    for (int k = 0; k < j; k++) { double l = CM(copy, n, j, k); d -= l * l; }
                    if (!(d > 0.0)) { info = j + 1; break; }
                    double ljj = sqrt(d);
                    CM(copy, n, j, j) = ljj;
                    for (int i = j + 1; i < n; i++) {
                        double s = CM(copy, n, i, j);
                        for (int k = 0; k < j; k++) s -= CM(copy, n, i, k) * CM(copy, n, j, k);
                        CM(copy, n, i, j) = s / ljj;
                    }
                }
                free(copy);
                if (info != 0) out.status = SparseMatrixIsSingular;
            }
        }
    }
    return out;
}

void _SparseSolveOpaque_Double(const SparseOpaqueFactorization_Double *Factored, const DenseMatrix_Double *RHS, const DenseMatrix_Double *Soln, void *workspace) {
    ACCEL_LOG("Factored=%p RHS=%p Soln=%p", (const void *)Factored, (const void *)RHS, (const void *)Soln);
    (void)workspace;
    if (!Factored || Factored->status < 0 || !Factored->numericFactorization || !Soln || !Soln->data) return;
    const SparseDensePayload *p = (const SparseDensePayload *)Factored->numericFactorization;
    const DenseMatrix_Double *srcB = RHS ? RHS : Soln;
    if (!srcB->data) return;
    int nrhs = Soln->columnCount;
    if (nrhs <= 0) return;

    int ldb = (srcB->columnStride >= p->m) ? srcB->columnStride : p->m;
    int ldx = (Soln->columnStride >= p->n) ? Soln->columnStride : p->n;
    double *B_copy = (double *)malloc((size_t)p->m * (size_t)nrhs * sizeof(double));
    if (!B_copy) return;
    for (int c = 0; c < nrhs; c++)
        for (int r = 0; r < p->m; r++)
            CM(B_copy, p->m, r, c) = CM(srcB->data, ldb, r, c);

    solve_dense_lsq_svd(p->m, p->n, p->dense_a, B_copy, p->m, Soln->data, ldx, nrhs);
    free(B_copy);
}

void _SparseSolveOpaque_Float(const SparseOpaqueFactorization_Float *Factored, const DenseMatrix_Float *RHS, const DenseMatrix_Float *Soln, void *workspace) {
    ACCEL_LOG("Factored=%p RHS=%p Soln=%p", (const void *)Factored, (const void *)RHS, (const void *)Soln);
    (void)workspace;
    if (!Factored || Factored->status < 0 || !Factored->numericFactorization || !Soln || !Soln->data) return;
    const SparseDensePayload *p = (const SparseDensePayload *)Factored->numericFactorization;
    const DenseMatrix_Float *srcB = RHS ? RHS : Soln;
    if (!srcB->data) return;
    int nrhs = Soln->columnCount;
    if (nrhs <= 0) return;

    int ldb = (srcB->columnStride >= p->m) ? srcB->columnStride : p->m;
    int ldx = (Soln->columnStride >= p->n) ? Soln->columnStride : p->n;
    double *B_copy = (double *)malloc((size_t)p->m * (size_t)nrhs * sizeof(double));
    double *X_copy = (double *)malloc((size_t)p->n * (size_t)nrhs * sizeof(double));
    if (!B_copy || !X_copy) { free(B_copy); free(X_copy); return; }
    for (int c = 0; c < nrhs; c++)
        for (int r = 0; r < p->m; r++)
            CM(B_copy, p->m, r, c) = (double)CM(srcB->data, ldb, r, c);

    if (solve_dense_lsq_svd(p->m, p->n, p->dense_a, B_copy, p->m, X_copy, p->n, nrhs) == 0) {
        for (int c = 0; c < nrhs; c++)
            for (int r = 0; r < p->n; r++)
                CM(Soln->data, ldx, r, c) = (float)CM(X_copy, p->n, r, c);
    }
    free(B_copy);
    free(X_copy);
}
