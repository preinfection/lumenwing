#ifndef LUMENWING_ACCELERATE_ADDITIONS_H
#define LUMENWING_ACCELERATE_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ============================================================================
 * 0. Telemetry & Runtime Diagnostics
 * ============================================================================ */

void AccelerateStubSetLoggingEnabled(bool enabled);
bool AccelerateStubIsLoggingEnabled(void);
uint64_t AccelerateStubGetCallCount(void);
void AccelerateStubResetCallCount(void);

/* ============================================================================
 * 1. vDSP & vForce Types and Prototypes
 * ============================================================================ */

typedef long vDSP_Stride;
typedef unsigned long vDSP_Length;
typedef int FFTDirection;
typedef int FFTRadix;
typedef int vDSP_DFT_Direction;

enum {
    kFFTDirection_Forward         = +1,
    kFFTDirection_Inverse         = -1,
    vDSP_DFT_FORWARD              = +1,
    vDSP_DFT_INVERSE              = -1,
    kFFTRadix2                    = 0,
    kFFTRadix3                    = 1,
    kFFTRadix5                    = 2,
    vDSP_HANN_DENORM              = 0,
    vDSP_HANN_NORM                = 2,
    vDSP_HALF_WINDOW              = 1
};

typedef struct DSPComplex {
    float real;
    float imag;
} DSPComplex;

typedef struct DSPDoubleComplex {
    double real;
    double imag;
} DSPDoubleComplex;

typedef struct DSPSplitComplex {
    float *realp;
    float *imagp;
} DSPSplitComplex;

typedef struct DSPDoubleSplitComplex {
    double *realp;
    double *imagp;
} DSPDoubleSplitComplex;

struct OpaqueFFTSetup;
typedef struct OpaqueFFTSetup *FFTSetup;
struct vDSP_DFT_SetupStruct;
typedef struct vDSP_DFT_SetupStruct *vDSP_DFT_Setup;
struct vDSP_biquad_SetupStruct;
typedef struct vDSP_biquad_SetupStruct *vDSP_biquad_Setup;
struct vDSP_biquad_SetupStructD;
typedef struct vDSP_biquad_SetupStructD *vDSP_biquad_SetupD;

typedef float vFloat __attribute__((ext_vector_type(4)));

/* vDSP arithmetic, reductions, conversions, interpolation, windowing, FFT/DFT, biquad */
void vDSP_vadd(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vaddD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsub(const float *B, vDSP_Stride IB, const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsubD(const double *B, vDSP_Stride IB, const double *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vmul(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vmulD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vdiv(const float *B, vDSP_Stride IB, const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vdivD(const double *B, vDSP_Stride IB, const double *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N);

void vDSP_vsadd(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsaddD(const double *A, vDSP_Stride IA, const double *B, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsaddi(const int *A, vDSP_Stride IA, const int *B, int *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsmul(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsmulD(const double *A, vDSP_Stride IA, const double *B, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsdiv(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsdivD(const double *A, vDSP_Stride IA, const double *B, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_svdiv(const float *A, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N);

void vDSP_vasm(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, const float *C, float *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vma(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, const float *C, vDSP_Stride IC, float *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vmma(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, const float *C, vDSP_Stride IC, const float *D, vDSP_Stride ID, float *E, vDSP_Stride IE, vDSP_Length N);
void vDSP_vmmaD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, const double *C, vDSP_Stride IC, const double *D, vDSP_Stride ID, double *E, vDSP_Stride IE, vDSP_Length N);
void vDSP_vsma(const float *A, vDSP_Stride IA, const float *B, const float *C, vDSP_Stride IC, float *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vsmsa(const float *A, vDSP_Stride IA, const float *B, const float *C, float *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vsmsaD(const double *A, vDSP_Stride IA, const double *B, const double *C, double *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vsmsma(const float *A, vDSP_Stride IA, const float *B, const float *C, vDSP_Stride IC, const float *D, float *E, vDSP_Stride IE, vDSP_Length N);
void vDSP_vsmsmaD(const double *A, vDSP_Stride IA, const double *B, const double *C, vDSP_Stride IC, const double *D, double *E, vDSP_Stride IE, vDSP_Length N);

void vDSP_dotpr(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Length N);
void vDSP_dotprD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Length N);
void vDSP_distancesq(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Length N);
void vDSP_sve(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_sveD(const double *A, vDSP_Stride IA, double *C, vDSP_Length N);
void vDSP_svemg(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_svesq(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_svesqD(const double *A, vDSP_Stride IA, double *C, vDSP_Length N);
void vDSP_meanv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_measqv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_rmsqv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_normalize(const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, float *Mean, float *StandardDeviation, vDSP_Length N);

void vDSP_maxv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_maxvD(const double *A, vDSP_Stride IA, double *C, vDSP_Length N);
void vDSP_maxvi(const float *A, vDSP_Stride IA, float *C, vDSP_Length *I, vDSP_Length N);
void vDSP_maxviD(const double *A, vDSP_Stride IA, double *C, vDSP_Length *I, vDSP_Length N);
void vDSP_maxmgv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_maxmgvi(const float *A, vDSP_Stride IA, float *C, vDSP_Length *I, vDSP_Length N);
void vDSP_minv(const float *A, vDSP_Stride IA, float *C, vDSP_Length N);
void vDSP_minvD(const double *A, vDSP_Stride IA, double *C, vDSP_Length N);
void vDSP_minvi(const float *A, vDSP_Stride IA, float *C, vDSP_Length *I, vDSP_Length N);
void vDSP_minviD(const double *A, vDSP_Stride IA, double *C, vDSP_Length *I, vDSP_Length N);

void vDSP_vabs(const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vneg(const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vmax(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vmaxD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vmin(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vminD(const double *A, vDSP_Stride IA, const double *B, vDSP_Stride IB, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vclip(const float *A, vDSP_Stride IA, const float *B, const float *C, float *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vclipD(const double *A, vDSP_Stride IA, const double *B, const double *C, double *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vlimD(const double *A, vDSP_Stride IA, const double *B, const double *C, double *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vthr(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vthres(const float *A, vDSP_Stride IA, const float *B, float *C, vDSP_Stride IC, vDSP_Length N);

void vDSP_vclr(float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vclrD(double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfill(const float *A, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfilli(const int *A, int *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vramp(const float *A, const float *B, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vrampmul(const float *I, vDSP_Stride IS, float *Start, const float *Step, float *O, vDSP_Stride OS, vDSP_Length N);
void vDSP_vrampmuladd(const float *I, vDSP_Stride IS, float *Start, const float *Step, float *O, vDSP_Stride OS, vDSP_Length N);
void vDSP_vrvrs(float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vsorti(const float *C, vDSP_Length *I, vDSP_Length *Temporary, vDSP_Length N, int Order);
void vDSP_vsort(float *C, vDSP_Length N, int Order);

void vDSP_vdpsp(const double *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vspdp(const float *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfix8(const float *A, vDSP_Stride IA, char *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfix8D(const double *A, vDSP_Stride IA, char *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfix16(const float *A, vDSP_Stride IA, short *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfix32(const float *A, vDSP_Stride IA, int *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfix32D(const double *A, vDSP_Stride IA, int *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfixr8(const float *A, vDSP_Stride IA, char *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfixr32(const float *A, vDSP_Stride IA, int *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfixu8(const float *A, vDSP_Stride IA, unsigned char *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfixru8(const float *A, vDSP_Stride IA, unsigned char *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vflt8(const char *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vflt8D(const char *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vfltu8(const unsigned char *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vflt16(const short *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vflt32(const int *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_vflt32D(const int *A, vDSP_Stride IA, double *C, vDSP_Stride IC, vDSP_Length N);

void vDSP_vintb(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, const float *C, float *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_vlint(const float *A, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length N, vDSP_Length M);
void vDSP_vtabi(const float *A, vDSP_Stride IA, const float *S1, const float *S2, const float *C, vDSP_Length M, float *D, vDSP_Stride ID, vDSP_Length N);

void vDSP_mmul(const float *A, vDSP_Stride IA, const float *B, vDSP_Stride IB, float *C, vDSP_Stride IC, vDSP_Length M, vDSP_Length N, vDSP_Length P);
void vDSP_mtrans(const float *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length M, vDSP_Length N);
void vDSP_conv(const float *A, vDSP_Stride IA, const float *F, vDSP_Stride IF, float *C, vDSP_Stride IC, vDSP_Length N, vDSP_Length P);
void vDSP_hann_window(float *C, vDSP_Length N, int Flag);
void vDSP_hamm_window(float *C, vDSP_Length N, int Flag);
void vDSP_blkman_window(float *C, vDSP_Length N, int Flag);

void vDSP_ctoz(const DSPComplex *C, vDSP_Stride IC, const DSPSplitComplex *Z, vDSP_Stride IZ, vDSP_Length N);
void vDSP_ztoc(const DSPSplitComplex *Z, vDSP_Stride IZ, DSPComplex *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_zvabs(const DSPSplitComplex *A, vDSP_Stride IA, float *C, vDSP_Stride IC, vDSP_Length N);
void vDSP_zvma(const DSPSplitComplex *A, vDSP_Stride IA, const DSPSplitComplex *B, vDSP_Stride IB, const DSPSplitComplex *C, vDSP_Stride IC, const DSPSplitComplex *D, vDSP_Stride ID, vDSP_Length N);
void vDSP_zvmul(const DSPSplitComplex *A, vDSP_Stride IA, const DSPSplitComplex *B, vDSP_Stride IB, const DSPSplitComplex *C, vDSP_Stride IC, vDSP_Length N, int Conjugate);

FFTSetup vDSP_create_fftsetup(vDSP_Length Log2n, FFTRadix Radix);
void vDSP_destroy_fftsetup(FFTSetup setup);
void vDSP_fft_zip(FFTSetup setup, const DSPSplitComplex *C, vDSP_Stride IC, vDSP_Length Log2N, FFTDirection Direction);

vDSP_DFT_Setup vDSP_DFT_zop_CreateSetup(vDSP_DFT_Setup Previous, vDSP_Length Length, vDSP_DFT_Direction Direction);
vDSP_DFT_Setup vDSP_DFT_zrop_CreateSetup(vDSP_DFT_Setup Previous, vDSP_Length Length, vDSP_DFT_Direction Direction);
void vDSP_DFT_Execute(const struct vDSP_DFT_SetupStruct *Setup, const float *Ir, const float *Ii, float *Or, float *Oi);
void vDSP_DFT_DestroySetup(vDSP_DFT_Setup Setup);

vDSP_biquad_Setup vDSP_biquad_CreateSetup(const double *Coefficients, vDSP_Length M);
vDSP_biquad_SetupD vDSP_biquad_CreateSetupD(const double *Coefficients, vDSP_Length M);
void vDSP_biquad_DestroySetup(vDSP_biquad_Setup setup);
void vDSP_biquad_DestroySetupD(vDSP_biquad_SetupD setup);
void vDSP_biquad(const struct vDSP_biquad_SetupStruct *Setup, float *Delay, const float *X, vDSP_Stride IX, float *Y, vDSP_Stride IY, vDSP_Length N);
void vDSP_biquadD(const struct vDSP_biquad_SetupStructD *Setup, double *Delay, const double *X, vDSP_Stride IX, double *Y, vDSP_Stride IY, vDSP_Length N);

/* vForce & vfp SIMD/vector transcendentals */
vFloat vexpf(vFloat x);
void vvacosf(float *y, const float *x, const int *n);
void vvacoshf(float *y, const float *x, const int *n);
void vvasinf(float *y, const float *x, const int *n);
void vvasinhf(float *y, const float *x, const int *n);
void vvatanf(float *y, const float *x, const int *n);
void vvatanhf(float *y, const float *x, const int *n);
void vvceilf(float *y, const float *x, const int *n);
void vvcosf(float *y, const float *x, const int *n);
void vvcoshf(float *y, const float *x, const int *n);
void vvdivf(float *z, const float *y, const float *x, const int *n);
void vvexp2f(float *y, const float *x, const int *n);
void vvexpf(float *y, const float *x, const int *n);
void vvfabsf(float *y, const float *x, const int *n);
void vvfloorf(float *y, const float *x, const int *n);
void vvfmodf(float *z, const float *y, const float *x, const int *n);
void vvlog1pf(float *y, const float *x, const int *n);
void vvlogf(float *y, const float *x, const int *n);
void vvnintf(float *y, const float *x, const int *n);
void vvpowsf(float *z, const float *y, const float *x, const int *n);
void vvrec(double *y, const double *x, const int *n);
void vvrecf(float *y, const float *x, const int *n);
void vvrsqrtf(float *y, const float *x, const int *n);
void vvsinf(float *y, const float *x, const int *n);
void vvsinhf(float *y, const float *x, const int *n);
void vvsqrt(double *y, const double *x, const int *n);
void vvsqrtf(float *y, const float *x, const int *n);
void vvtanf(float *y, const float *x, const int *n);
void vvtanhf(float *y, const float *x, const int *n);

/* ============================================================================
 * 2. CBLAS, LAPACK ($NEWLAPACK), and Sparse Solvers
 * ============================================================================ */

enum CBLAS_ORDER { CblasRowMajor = 101, CblasColMajor = 102 };
enum CBLAS_TRANSPOSE { CblasNoTrans = 111, CblasTrans = 112, CblasConjTrans = 113, AtlasConj = 114 };
enum CBLAS_UPLO { CblasUpper = 121, CblasLower = 122 };
enum CBLAS_DIAG { CblasNonUnit = 131, CblasUnit = 132 };
enum CBLAS_SIDE { CblasLeft = 141, CblasRight = 142 };

typedef int32_t __LAPACK_int;

float cblas_sdot(int N, const float *X, int incX, const float *Y, int incY);
double cblas_ddot(int N, const double *X, int incX, const double *Y, int incY);
float cblas_snrm2(int N, const float *X, int incX);
double cblas_dnrm2(int N, const double *X, int incX);
void cblas_scopy(int N, const float *X, int incX, float *Y, int incY);
void cblas_dcopy(int N, const double *X, int incX, double *Y, int incY);
void cblas_sscal(int N, float alpha, float *X, int incX);
void cblas_dscal(int N, double alpha, double *X, int incX);
void cblas_saxpy(int N, float alpha, const float *X, int incX, float *Y, int incY);
void cblas_daxpy(int N, double alpha, const double *X, int incX, double *Y, int incY);
void cblas_sgemv(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, int M, int N, float alpha, const float *A, int lda, const float *X, int incX, float beta, float *Y, int incY);
void cblas_dgemv(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, int M, int N, double alpha, const double *A, int lda, const double *X, int incX, double beta, double *Y, int incY);
void cblas_sger(enum CBLAS_ORDER Order, int M, int N, float alpha, const float *X, int incX, const float *Y, int incY, float *A, int lda);
void cblas_strsv(enum CBLAS_ORDER Order, enum CBLAS_UPLO Uplo, enum CBLAS_TRANSPOSE TransA, enum CBLAS_DIAG Diag, int N, const float *A, int lda, float *X, int incX);
void cblas_ssyrk(enum CBLAS_ORDER Order, enum CBLAS_UPLO Uplo, enum CBLAS_TRANSPOSE Trans, int N, int K, float alpha, const float *A, int lda, float beta, float *C, int ldc);
void cblas_sgemm(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, enum CBLAS_TRANSPOSE TransB, int M, int N, int K, float alpha, const float *A, int lda, const float *B, int ldb, float beta, float *C, int ldc);
void cblas_sgemm_singlecore(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, enum CBLAS_TRANSPOSE TransB, int M, int N, int K, float alpha, const float *A, int lda, const float *B, int ldb, float beta, float *C, int ldc);
void cblas_dgemm(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, enum CBLAS_TRANSPOSE TransB, int M, int N, int K, double alpha, const double *A, int lda, const double *B, int ldb, double beta, double *C, int ldc);

/* $NEWLAPACK symbols (compiled with -fdollars-in-identifiers) */
float cblas_sdot$NEWLAPACK(int N, const float *X, int incX, const float *Y, int incY);
double cblas_ddot$NEWLAPACK(int N, const double *X, int incX, const double *Y, int incY);
void cblas_sgemv$NEWLAPACK(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, int M, int N, float alpha, const float *A, int lda, const float *X, int incX, float beta, float *Y, int incY);
void cblas_ssyrk$NEWLAPACK(enum CBLAS_ORDER Order, enum CBLAS_UPLO Uplo, enum CBLAS_TRANSPOSE Trans, int N, int K, float alpha, const float *A, int lda, float beta, float *C, int ldc);
void cblas_strsv$NEWLAPACK(enum CBLAS_ORDER Order, enum CBLAS_UPLO Uplo, enum CBLAS_TRANSPOSE TransA, enum CBLAS_DIAG Diag, int N, const float *A, int lda, float *X, int incX);
void cblas_sgemm$NEWLAPACK(enum CBLAS_ORDER Order, enum CBLAS_TRANSPOSE TransA, enum CBLAS_TRANSPOSE TransB, int M, int N, int K, float alpha, const float *A, int lda, const float *B, int ldb, float beta, float *C, int ldc);

void dgesvd$NEWLAPACK(const char *jobu, const char *jobvt, const __LAPACK_int *m, const __LAPACK_int *n, double *a, const __LAPACK_int *lda, double *s, double *u, const __LAPACK_int *ldu, double *vt, const __LAPACK_int *ldvt, double *work, const __LAPACK_int *lwork, __LAPACK_int *info);
void sgesvd$NEWLAPACK(const char *jobu, const char *jobvt, const __LAPACK_int *m, const __LAPACK_int *n, float *a, const __LAPACK_int *lda, float *s, float *u, const __LAPACK_int *ldu, float *vt, const __LAPACK_int *ldvt, float *work, const __LAPACK_int *lwork, __LAPACK_int *info);
void dsysv$NEWLAPACK(const char *uplo, const __LAPACK_int *n, const __LAPACK_int *nrhs, double *a, const __LAPACK_int *lda, __LAPACK_int *ipiv, double *b, const __LAPACK_int *ldb, double *work, const __LAPACK_int *lwork, __LAPACK_int *info);
void sposv$NEWLAPACK(const char *uplo, const __LAPACK_int *n, const __LAPACK_int *nrhs, float *a, const __LAPACK_int *lda, float *b, const __LAPACK_int *ldb, __LAPACK_int *info);
void dposv$NEWLAPACK(const char *uplo, const __LAPACK_int *n, const __LAPACK_int *nrhs, double *a, const __LAPACK_int *lda, double *b, const __LAPACK_int *ldb, __LAPACK_int *info);
void dgesv$NEWLAPACK(const __LAPACK_int *n, const __LAPACK_int *nrhs, double *a, const __LAPACK_int *lda, __LAPACK_int *ipiv, double *b, const __LAPACK_int *ldb, __LAPACK_int *info);
void sgesv$NEWLAPACK(const __LAPACK_int *n, const __LAPACK_int *nrhs, float *a, const __LAPACK_int *lda, __LAPACK_int *ipiv, float *b, const __LAPACK_int *ldb, __LAPACK_int *info);
void dsyev$NEWLAPACK(const char *jobz, const char *uplo, const __LAPACK_int *n, double *a, const __LAPACK_int *lda, double *w, double *work, const __LAPACK_int *lwork, __LAPACK_int *info);
void ssyev$NEWLAPACK(const char *jobz, const char *uplo, const __LAPACK_int *n, float *a, const __LAPACK_int *lda, float *w, float *work, const __LAPACK_int *lwork, __LAPACK_int *info);
int ssyev_(char *jobz, char *uplo, __LAPACK_int *n, float *a, __LAPACK_int *lda, float *w, float *work, __LAPACK_int *lwork, __LAPACK_int *info);
void sgeqrf$NEWLAPACK(const __LAPACK_int *m, const __LAPACK_int *n, float *a, const __LAPACK_int *lda, float *tau, float *work, const __LAPACK_int *lwork, __LAPACK_int *info);
void sormqr$NEWLAPACK(const char *side, const char *trans, const __LAPACK_int *m, const __LAPACK_int *n, const __LAPACK_int *k, float *a, const __LAPACK_int *lda, const float *tau, float *c, const __LAPACK_int *ldc, float *work, const __LAPACK_int *lwork, __LAPACK_int *info);
void dgeev$NEWLAPACK(const char *jobvl, const char *jobvr, const __LAPACK_int *n, double *a, const __LAPACK_int *lda, double *wr, double *wi, double *vl, const __LAPACK_int *ldvl, double *vr, const __LAPACK_int *ldvr, double *work, const __LAPACK_int *lwork, __LAPACK_int *info);
void sgeev$NEWLAPACK(const char *jobvl, const char *jobvr, const __LAPACK_int *n, float *a, const __LAPACK_int *lda, float *wr, float *wi, float *vl, const __LAPACK_int *ldvl, float *vr, const __LAPACK_int *ldvr, float *work, const __LAPACK_int *lwork, __LAPACK_int *info);

/* Sparse Direct Solver types (matching Apple Sparse/Solve.h bit-for-bit) */
typedef uint8_t SparseTriangle_t;
typedef uint8_t SparseKind_t;
typedef uint8_t SparseFactorization_t;
typedef int32_t SparseStatus_t;
typedef uint32_t SparseControl_t;
typedef uint8_t SparseOrder_t;
typedef uint8_t SparseScaling_t;

enum {
    SparseUpperTriangle = 0,
    SparseLowerTriangle = 1,
    SparseOrdinary      = 0,
    SparseTriangular    = 1,
    SparseUnitTriangular = 2,
    SparseSymmetric     = 3,
    SparseFactorizationCholesky = 0,
    SparseFactorizationLDLT     = 1,
    SparseFactorizationLDLTUnpivoted = 2,
    SparseFactorizationLDLTSBK  = 3,
    SparseFactorizationLDLTTPP  = 4,
    SparseFactorizationQR       = 40,
    SparseStatusOK              = 0,
    SparseParameterError        = -1,
    SparseMatrixIsSingular      = -2,
    SparseInternalError         = -3
};

typedef struct {
    bool transpose : 1;
    SparseTriangle_t triangle : 1;
    SparseKind_t kind : 2;
    unsigned int _reserved : 11;
    bool _allocatedBySparse : 1;
} SparseAttributes_t;

typedef struct {
    int rowCount;
    int columnCount;
    long *columnStarts;
    int *rowIndices;
    SparseAttributes_t attributes;
    uint8_t blockSize;
} SparseMatrixStructure;

typedef struct {
    SparseMatrixStructure structure;
    double *data;
} SparseMatrix_Double;

typedef struct {
    SparseMatrixStructure structure;
    float *data;
} SparseMatrix_Float;

typedef struct {
    int rowCount;
    int columnCount;
    int columnStride;
    SparseAttributes_t attributes;
    double *data;
} DenseMatrix_Double;

typedef struct {
    int rowCount;
    int columnCount;
    int columnStride;
    SparseAttributes_t attributes;
    float *data;
} DenseMatrix_Float;

typedef struct {
    SparseControl_t control;
    SparseOrder_t orderMethod;
    int *order;
    int *ignoreRowsAndColumns;
    void *(*malloc)(size_t size);
    void (*free)(void *pointer);
    void (*reportError)(const char *message);
} SparseSymbolicFactorOptions;

typedef struct {
    SparseControl_t control;
    SparseScaling_t scalingMethod;
    void *scaling;
    double pivotTolerance;
    double zeroTolerance;
} SparseNumericFactorOptions;

typedef struct {
    SparseStatus_t status;
    int rowCount;
    int columnCount;
    SparseAttributes_t attributes;
    uint8_t blockSize;
    SparseFactorization_t type;
    void *factorization;
    size_t workspaceSize_Float;
    size_t workspaceSize_Double;
    size_t factorSize_Float;
    size_t factorSize_Double;
} SparseOpaqueSymbolicFactorization;

typedef struct {
    SparseStatus_t status;
    SparseAttributes_t attributes;
    SparseOpaqueSymbolicFactorization symbolicFactorization;
    bool userFactorStorage;
    void *numericFactorization;
    size_t solveWorkspaceRequiredStatic;
    size_t solveWorkspaceRequiredPerRHS;
} SparseOpaqueFactorization_Double;

typedef struct {
    SparseStatus_t status;
    SparseAttributes_t attributes;
    SparseOpaqueSymbolicFactorization symbolicFactorization;
    bool userFactorStorage;
    void *numericFactorization;
    size_t solveWorkspaceRequiredStatic;
    size_t solveWorkspaceRequiredPerRHS;
} SparseOpaqueFactorization_Float;

SparseOpaqueFactorization_Double _SparseFactorQR_Double(SparseFactorization_t factorType, const SparseMatrix_Double *Matrix, const SparseSymbolicFactorOptions *sfoptions, const SparseNumericFactorOptions *nfoptions);
SparseOpaqueFactorization_Float _SparseFactorQR_Float(SparseFactorization_t factorType, const SparseMatrix_Float *Matrix, const SparseSymbolicFactorOptions *sfoptions, const SparseNumericFactorOptions *nfoptions);
SparseOpaqueFactorization_Double _SparseFactorSymmetric_Double(SparseFactorization_t factorType, const SparseMatrix_Double *Matrix, const SparseSymbolicFactorOptions *sfoptions, const SparseNumericFactorOptions *nfoptions);
SparseOpaqueFactorization_Float _SparseFactorSymmetric_Float(SparseFactorization_t factorType, const SparseMatrix_Float *Matrix, const SparseSymbolicFactorOptions *sfoptions, const SparseNumericFactorOptions *nfoptions);
SparseSymbolicFactorOptions _SparseGetOptionsFromSymbolicFactor(SparseOpaqueSymbolicFactorization *factor);
void _SparseSolveOpaque_Double(const SparseOpaqueFactorization_Double *Factored, const DenseMatrix_Double *RHS, const DenseMatrix_Double *Soln, void *workspace);
void _SparseSolveOpaque_Float(const SparseOpaqueFactorization_Float *Factored, const DenseMatrix_Float *RHS, const DenseMatrix_Float *Soln, void *workspace);
void _SparseTrap(void);

/* ============================================================================
 * 3. BNNS (Basic Neural Network Subroutines) Types & Prototypes
 * ============================================================================ */

#define BNNS_MAX_TENSOR_DIMENSION 8

typedef uint32_t BNNSDataType;
typedef uint32_t BNNSDataLayout;
typedef uint32_t BNNSNDArrayFlags;
typedef uint32_t BNNSFlags;
typedef uint32_t BNNSActivationFunction;
typedef uint32_t BNNSArithmeticFunction;
typedef uint32_t BNNSPoolingFunction;
typedef uint32_t BNNSReduceFunction;
typedef uint32_t BNNSQuantizerFunction;
typedef uint32_t BNNSRandomGeneratorMethod;

enum {
    BNNSDataTypeFloatBit   = 0x10000u,
    BNNSDataTypeFloat16    = 0x10010u,
    BNNSDataTypeFloat32    = 0x10020u,
    BNNSDataTypeBFloat16   = 0x18010u,
    BNNSDataTypeIntBit     = 0x20000u,
    BNNSDataTypeInt8       = 0x20008u,
    BNNSDataTypeInt16      = 0x20010u,
    BNNSDataTypeInt32      = 0x20020u,
    BNNSDataTypeInt64      = 0x20040u,
    BNNSDataTypeUIntBit    = 0x40000u,
    BNNSDataTypeUInt8      = 0x40008u,
    BNNSDataTypeUInt16     = 0x40010u,
    BNNSDataTypeUInt32     = 0x40020u,
    BNNSDataTypeUInt64     = 0x40040u,
    BNNSDataTypeIndexedBit = 0x80000u,
    BNNSDataTypeIndexed8   = 0x80008u,
    BNNSDataTypeBoolean    = 0x100008u
};

enum {
    BNNSDataLayoutVector      = 0x10000u,
    BNNSDataLayoutRowMajorMatrix = 0x20000u,
    BNNSDataLayoutColumnMajorMatrix = 0x20001u,
    BNNSDataLayoutImageCHW    = 0x30000u,
    BNNSDataLayout3DFirstMajor = 0x38000u,
    BNNSDataLayout4DFirstMajor = 0x48000u
};

enum {
    BNNSActivationFunctionIdentity             = 0,
    BNNSActivationFunctionRectifiedLinear      = 1,
    BNNSActivationFunctionLeakyRectifiedLinear = 2,
    BNNSActivationFunctionSigmoid              = 3,
    BNNSActivationFunctionTanh                 = 4,
    BNNSActivationFunctionScaledTanh           = 5,
    BNNSActivationFunctionAbs                  = 6,
    BNNSActivationFunctionLinear               = 7,
    BNNSActivationFunctionClamp                = 8,
    BNNSActivationFunctionSoftmax              = 11,
    BNNSActivationFunctionGELUApproximation    = 12,
    BNNSActivationFunctionSiLU                 = 21
};

enum {
    BNNSArithmeticAdd      = 0,
    BNNSArithmeticSubtract = 1,
    BNNSArithmeticMultiply = 2,
    BNNSArithmeticDivide   = 3
};

enum {
    BNNSReduceFunctionMax  = 0,
    BNNSReduceFunctionMin  = 1,
    BNNSReduceFunctionArgMax = 2,
    BNNSReduceFunctionArgMin = 3,
    BNNSReduceFunctionMean = 4,
    BNNSReduceFunctionSum  = 6,
    BNNSReduceFunctionL2Norm = 8
};

enum {
    BNNSRandomGeneratorMethodAES_CTR = 0
};

typedef struct {
    BNNSNDArrayFlags flags;
    BNNSDataLayout layout;
    size_t size[BNNS_MAX_TENSOR_DIMENSION];
    size_t stride[BNNS_MAX_TENSOR_DIMENSION];
    void *data;
    BNNSDataType data_type;
    void *table_data;
    BNNSDataType table_data_type;
    float data_scale;
    float data_bias;
} BNNSNDArrayDescriptor;

typedef struct {
    BNNSFlags flags;
    size_t n_threads;
    int (*alloc_memory)(void **memptr, size_t alignment, size_t size);
    void (*free_memory)(void *ptr);
} BNNSFilterParameters;

typedef struct {
    BNNSActivationFunction function;
    float alpha;
    float beta;
    int32_t iscale;
    int32_t ioffset;
    int32_t ishift;
    const int32_t *iscale_per_channel;
    const int32_t *ioffset_per_channel;
    const int32_t *ishift_per_channel;
} BNNSActivation;

typedef struct {
    size_t size;
    BNNSDataType data_type;
    float data_scale;
    float data_bias;
} BNNSVectorDescriptor;

typedef struct {
    size_t width;
    size_t height;
    size_t channels;
    size_t row_stride;
    size_t image_stride;
    BNNSDataType data_type;
    float data_scale;
    float data_bias;
} BNNSImageStackDescriptor;

typedef struct {
    const void *data;
    BNNSDataType data_type;
    float data_scale;
    float data_bias;
    const float *data_lookup_table;
} BNNSLayerData;

typedef struct {
    size_t in_size;
    size_t out_size;
    BNNSLayerData weights;
    BNNSLayerData bias;
    BNNSActivation activation;
} BNNSFullyConnectedLayerParameters;

typedef struct {
    size_t x_stride;
    size_t y_stride;
    size_t x_padding;
    size_t y_padding;
    size_t k_width;
    size_t k_height;
    size_t in_channels;
    size_t out_channels;
    BNNSPoolingFunction pooling_function;
    BNNSLayerData bias;
    BNNSActivation activation;
} BNNSPoolingLayerParameters;

typedef struct {
    BNNSNDArrayDescriptor i_desc;
    BNNSNDArrayDescriptor o_desc;
    BNNSActivation activation;
    int32_t axis_flags;
} BNNSLayerParametersActivation;

typedef struct {
    BNNSNDArrayDescriptor i_desc;
    BNNSNDArrayDescriptor w_desc;
    BNNSNDArrayDescriptor o_desc;
    BNNSNDArrayDescriptor bias;
    BNNSActivation activation;
} BNNSLayerParametersFullyConnected;

typedef struct {
    BNNSArithmeticFunction arithmetic_function;
    void *arithmetic_function_fields;
    size_t num_inputs;
    BNNSNDArrayDescriptor *in;
    BNNSNDArrayDescriptor out;
    BNNSActivation activation;
} BNNSLayerParametersArithmetic;

typedef struct {
    float alpha;
    float beta;
    bool transA;
    bool transB;
    bool quadratic;
    bool a_is_weights;
    bool b_is_weights;
    BNNSNDArrayDescriptor iA_desc;
    BNNSNDArrayDescriptor iB_desc;
    BNNSNDArrayDescriptor o_desc;
} BNNSLayerParametersBroadcastMatMul;

typedef struct {
    BNNSNDArrayDescriptor i_desc;
    BNNSNDArrayDescriptor w_desc;
    BNNSNDArrayDescriptor o_desc;
    BNNSNDArrayDescriptor bias;
    BNNSActivation activation;
    size_t x_stride;
    size_t y_stride;
    size_t x_dilation_stride;
    size_t y_dilation_stride;
    size_t x_padding;
    size_t y_padding;
    size_t groups;
    size_t pad[4];
} BNNSLayerParametersConvolution;

typedef struct {
    BNNSNDArrayDescriptor i_desc;
    BNNSNDArrayDescriptor o_desc;
    BNNSNDArrayDescriptor w_desc;
    BNNSReduceFunction reduce_func;
    float epsilon;
} BNNSLayerParametersReduction;

typedef struct {
    uint32_t axis_mask;
    BNNSQuantizerFunction function;
    BNNSNDArrayDescriptor i_desc;
    BNNSNDArrayDescriptor o_desc;
    BNNSNDArrayDescriptor scale;
    BNNSNDArrayDescriptor bias;
} BNNSLayerParametersQuantization;

typedef void *BNNSFilter;
typedef void *BNNSRandomGenerator;

BNNSRandomGenerator BNNSCreateRandomGenerator(BNNSRandomGeneratorMethod method, const BNNSFilterParameters *filter_params);
BNNSRandomGenerator BNNSCreateRandomGeneratorWithSeed(BNNSRandomGeneratorMethod method, uint64_t seed, const BNNSFilterParameters *filter_params);
void BNNSDestroyRandomGenerator(BNNSRandomGenerator generator);
size_t BNNSRandomGeneratorStateSize(BNNSRandomGenerator generator);
int BNNSRandomGeneratorGetState(BNNSRandomGenerator generator, void *state, size_t size);
int BNNSRandomGeneratorSetState(BNNSRandomGenerator generator, const void *state, size_t size);
int BNNSRandomFillUniformFloat(BNNSRandomGenerator generator, BNNSNDArrayDescriptor *desc, float a, float b);
int BNNSRandomFillUniformInt(BNNSRandomGenerator generator, BNNSNDArrayDescriptor *desc, int64_t a, int64_t b);
int BNNSRandomFillNormalFloat(BNNSRandomGenerator generator, BNNSNDArrayDescriptor *desc, float mean, float std_dev);

int BNNSCopy(BNNSNDArrayDescriptor *dest, const BNNSNDArrayDescriptor *src, const BNNSFilterParameters *filter_params);
int BNNSDequantize(BNNSDataType src_type, const void *src, size_t count, float scale, float bias, float *dst);
int BNNSDirectApplyActivationBatch(const BNNSLayerParametersActivation *layer_params, const BNNSFilterParameters *filter_params, size_t batch_size, size_t in_stride, size_t out_stride);
int BNNSDirectApplyFullyConnectedBatch(const BNNSLayerParametersFullyConnected *layer_params, const BNNSFilterParameters *filter_params, size_t batch_size, size_t in_stride, size_t out_stride);
int BNNSDirectApplyQuantizer(const BNNSLayerParametersQuantization *layer_params, const BNNSFilterParameters *filter_params, size_t batch_size, size_t input_stride, size_t output_stride);

BNNSFilter BNNSFilterCreateLayerActivation(const BNNSLayerParametersActivation *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreateLayerArithmetic(const BNNSLayerParametersArithmetic *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreateLayerBroadcastMatMul(const BNNSLayerParametersBroadcastMatMul *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreateLayerConvolution(const BNNSLayerParametersConvolution *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreateLayerTransposedConvolution(const BNNSLayerParametersConvolution *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreateLayerFullyConnected(const BNNSLayerParametersFullyConnected *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreateLayerReduction(const BNNSLayerParametersReduction *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreateFullyConnectedLayer(const BNNSVectorDescriptor *in_desc, const BNNSVectorDescriptor *out_desc, const BNNSFullyConnectedLayerParameters *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreatePoolingLayer(const BNNSImageStackDescriptor *in_desc, const BNNSImageStackDescriptor *out_desc, const BNNSPoolingLayerParameters *layer_params, const BNNSFilterParameters *filter_params);
BNNSFilter BNNSFilterCreateVectorActivationLayer(const BNNSVectorDescriptor *in_desc, const BNNSVectorDescriptor *out_desc, const BNNSActivation *activation, const BNNSFilterParameters *filter_params);

int BNNSFilterApply(BNNSFilter filter, const void *in_ptr, void *out_ptr);
int BNNSFilterApplyBatch(BNNSFilter filter, size_t batch_size, const void *in_ptr, size_t in_stride, void *out_ptr, size_t out_stride);
int BNNSFilterApplyTwoInput(BNNSFilter filter, const void *inA, const void *inB, void *out_ptr);
int BNNSArithmeticFilterApplyBatch(BNNSFilter filter, size_t batch_size, size_t number_of_inputs, const void **in_ptrs, const size_t *in_stride, void *out_ptr, size_t out_stride);
int BNNSFilterApplyBackwardBatch(BNNSFilter filter, size_t batch_size, const void *in_ptr, size_t in_stride, BNNSNDArrayDescriptor *in_delta, size_t in_delta_stride, const void *out_ptr, size_t out_stride, const BNNSNDArrayDescriptor *out_delta, size_t out_delta_stride, BNNSNDArrayDescriptor *weights_delta, BNNSNDArrayDescriptor *bias_delta);
void BNNSFilterDestroy(BNNSFilter filter);

int BNNSInitGumbel(void *gumbel_state, uint64_t seed);
int BNNSGumbelMax(void *gumbel_state, const float *logits, size_t count, float temperature, size_t *out_index, float *out_value);
int BNNSFunctionGRUFusedGates(const float *gates_x, const float *gates_h, const float *h_prev, float *h_out, size_t hidden_size);
int BNNSNDArrayConvolutionSparsify(BNNSNDArrayDescriptor *dest, const BNNSNDArrayDescriptor *src, const void *sparse_params, void *workspace, size_t workspace_size);
int BNNSNDArrayFullyConnectedSparsify(BNNSNDArrayDescriptor *dest, const BNNSNDArrayDescriptor *src, const void *sparse_params, size_t batch_size, void *workspace, size_t workspace_size);

/* ============================================================================
 * 4. vImage Types, Constants & Prototypes
 * ============================================================================ */

typedef unsigned long vImagePixelCount;
typedef ssize_t vImage_Error;
typedef uint32_t vImage_Flags;
typedef uint8_t Pixel_8;
typedef float Pixel_F;
typedef uint16_t Pixel_16U;
typedef int16_t Pixel_16S;
typedef uint16_t Pixel_16F;
typedef int16_t Pixel_16Q12;
typedef uint8_t Pixel_8888[4];
typedef float Pixel_FFFF[4];
typedef uint16_t Pixel_ARGB_16U[4];
typedef int16_t Pixel_ARGB_16S[4];
typedef uint16_t Pixel_ARGB_16F[4];
typedef unsigned char Boolean;
typedef double CGFloat;
typedef void *CGColorSpaceRef;
typedef void *CGImageRef;
typedef void *CGColorConversionInfoRef;
typedef uint32_t CGBitmapInfo;
typedef int32_t CGColorRenderingIntent;
typedef void *ResamplingFilter;
typedef void *vImageConverterRef;
typedef int32_t vImage_WarpInterpolation;

enum {
    kvImageNoError                     = 0,
    kvImageRoiLargerThanInputBuffer    = -21766,
    kvImageInvalidKernelSize           = -21767,
    kvImageInvalidEdgeStyle            = -21768,
    kvImageInvalidOffset_X             = -21769,
    kvImageInvalidOffset_Y             = -21770,
    kvImageMemoryAllocationError       = -21771,
    kvImageNullPointerArgument         = -21772,
    kvImageInvalidParameter            = -21773,
    kvImageBufferSizeMismatch          = -21774,
    kvImageUnknownFlagsBit             = -21775,
    kvImageInternalError               = -21776,
    kvImageInvalidRowBytes             = -21777,
    kvImageInvalidImageFormat          = -21778,
    kvImageColorSyncIsAbsent           = -21779,
    kvImageOutOfPlaceOperationRequired = -21780,
    kvImageInvalidImageObject          = -21781,
    kvImageUnsupportedConversion       = -21783
};

enum {
    kvImageNoFlags                   = 0,
    kvImageLeaveAlphaUnchanged       = 1,
    kvImageCopyInPlace               = 2,
    kvImageBackgroundColorFill       = 4,
    kvImageEdgeExtend                = 8,
    kvImageDoNotTile                 = 16,
    kvImageHighQualityResampling     = 32,
    kvImageTruncateKernel            = 64,
    kvImageGetTempBufferSize         = 128,
    kvImagePrintDiagnosticsToConsole = 256,
    kvImageNoAllocate                = 512,
    kvImageHDRContent                = 1024,
    kvImageDoNotClamp                = 2048,
    kvImageUseFP16Accumulator        = 4096
};

enum {
    kvImageInterpolationNearest = 0,
    kvImageInterpolationLinear  = 1
};

typedef struct vImage_Buffer {
    void *data;
    vImagePixelCount height;
    vImagePixelCount width;
    size_t rowBytes;
} vImage_Buffer;

typedef struct vImage_CGImageFormat {
    uint32_t bitsPerComponent;
    uint32_t bitsPerPixel;
    CGColorSpaceRef colorSpace;
    CGBitmapInfo bitmapInfo;
    uint32_t version;
    const CGFloat *decode;
    CGColorRenderingIntent renderingIntent;
} vImage_CGImageFormat;

typedef struct vImage_AffineTransform {
    float a, b, c, d;
    float tx, ty;
} vImage_AffineTransform;

typedef struct vImage_PerpsectiveTransform {
    float a, b, c, d;
    float tx, ty;
    float vx, vy, v;
} vImage_PerpsectiveTransform;

typedef struct vImage_YpCbCrToARGBMatrix {
    float Yp;
    float Cr_R;
    float Cr_G;
    float Cb_G;
    float Cb_B;
} vImage_YpCbCrToARGBMatrix;

typedef struct vImage_ARGBToYpCbCrMatrix {
    float R_Yp;
    float G_Yp;
    float B_Yp;
    float R_Cb;
    float G_Cb;
    float B_Cb_R_Cr;
    float G_Cr;
    float B_Cr;
} vImage_ARGBToYpCbCrMatrix;

typedef struct vImage_YpCbCrPixelRange {
    int32_t Yp_bias;
    int32_t CbCr_bias;
    int32_t YpRangeMax;
    int32_t CbCrRangeMax;
    int32_t YpMax;
    int32_t YpMin;
    int32_t CbCrMax;
    int32_t CbCrMin;
} vImage_YpCbCrPixelRange;

typedef struct vImage_YpCbCrToARGB {
    uint8_t __attribute__((__aligned__(16))) opaque[128];
} vImage_YpCbCrToARGB;

typedef struct vImage_ARGBToYpCbCr {
    uint8_t __attribute__((__aligned__(16))) opaque[128];
} vImage_ARGBToYpCbCr;

typedef int vImageARGBType;
typedef int vImageYpCbCrType;

extern const vImage_ARGBToYpCbCrMatrix *kvImage_ARGBToYpCbCrMatrix_ITU_R_601_4;
extern const vImage_ARGBToYpCbCrMatrix *kvImage_ARGBToYpCbCrMatrix_ITU_R_709_2;
extern const vImage_YpCbCrToARGBMatrix *kvImage_YpCbCrToARGBMatrix_ITU_R_601_4;
extern const vImage_YpCbCrToARGBMatrix *kvImage_YpCbCrToARGBMatrix_ITU_R_709_2;

/* vImage Core: Buffer, Resampling/Scale, Warping, Convolution, Alpha, Histogram, Channel/Matrix ops */
vImage_Error vImageBuffer_Init(vImage_Buffer *buf, vImagePixelCount height, vImagePixelCount width, uint32_t pixelBits, vImage_Flags flags);
vImage_Error vImageBuffer_InitWithCGImage(vImage_Buffer *buf, vImage_CGImageFormat *format, const CGFloat *backgroundColor, CGImageRef image, vImage_Flags flags);
CGImageRef vImageCreateCGImageFromBuffer(const vImage_Buffer *buf, const vImage_CGImageFormat *format, void (*callback)(void *userData, void *buf_data), void *userData, vImage_Flags flags, vImage_Error *error);
Boolean vImageCGImageFormat_IsEqual(const vImage_CGImageFormat *f1, const vImage_CGImageFormat *f2);
vImage_Error vImageCopyBuffer(const vImage_Buffer *src, const vImage_Buffer *dest, size_t pixelSize, vImage_Flags flags);
vImage_Error vImageBufferFill_ARGB8888(const vImage_Buffer *dest, const Pixel_8888 color, vImage_Flags flags);
vImage_Error vImageBufferFill_ARGBFFFF(const vImage_Buffer *dest, const Pixel_FFFF color, vImage_Flags flags);
vImage_Error vImageByteSwap_Planar16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);

ResamplingFilter vImageNewResamplingFilter(float scale, vImage_Flags flags);
size_t vImageGetResamplingFilterSize(float scale, void (*kernelFunc)(const float *xArray, float *yArray, unsigned long count, void *userData), float kernelWidth, vImage_Flags flags);
vImage_Error vImageNewResamplingFilterForFunctionUsingBuffer(ResamplingFilter filter, float scale, void (*kernelFunc)(const float *xArray, float *yArray, unsigned long count, void *userData), float kernelWidth, void *userData, vImage_Flags flags);
void vImageDestroyResamplingFilter(ResamplingFilter filter);

vImage_Error vImageScale_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_Planar16U(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_Planar16S(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_Planar16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_PlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_CbCr8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_CbCr16U(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_CbCr16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_ARGB16S(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);
vImage_Error vImageScale_XRGB2101010W(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImage_Flags flags);

vImage_Error vImageAffineWarp_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_AffineTransform *transform, Pixel_8 backColor, vImage_Flags flags);
vImage_Error vImageAffineWarp_PlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_AffineTransform *transform, Pixel_F backColor, vImage_Flags flags);
vImage_Error vImageAffineWarp_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_AffineTransform *transform, const Pixel_8888 backColor, vImage_Flags flags);
vImage_Error vImageAffineWarp_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_AffineTransform *transform, const Pixel_ARGB_16F backColor, vImage_Flags flags);
vImage_Error vImagePerspectiveWarp_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_PerpsectiveTransform *transform, vImage_WarpInterpolation interpolation, Pixel_8 backColor, vImage_Flags flags);
vImage_Error vImagePerspectiveWarp_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_PerpsectiveTransform *transform, vImage_WarpInterpolation interpolation, const Pixel_8888 backColor, vImage_Flags flags);
vImage_Error vImagePerspectiveWarp_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, const vImage_PerpsectiveTransform *transform, vImage_WarpInterpolation interpolation, const Pixel_ARGB_16F backColor, vImage_Flags flags);

vImage_Error vImageRotate90_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rotationConstant, Pixel_8 backColor, vImage_Flags flags);
vImage_Error vImageRotate90_Planar16U(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rotationConstant, Pixel_16U backColor, vImage_Flags flags);
vImage_Error vImageRotate90_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rotationConstant, const Pixel_8888 backColor, vImage_Flags flags);
vImage_Error vImageRotate90_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t rotationConstant, const Pixel_ARGB_16U backColor, vImage_Flags flags);
vImage_Error vImageHorizontalReflect_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageVerticalReflect_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageVerticalReflect_Planar16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageVerticalReflect_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageHorizontalShear_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, float xTranslate, float shearSlope, ResamplingFilter filter, Pixel_8 backColor, vImage_Flags flags);
vImage_Error vImageHorizontalShear_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, float xTranslate, float shearSlope, ResamplingFilter filter, const Pixel_8888 backColor, vImage_Flags flags);
vImage_Error vImageVerticalShear_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, float yTranslate, float shearSlope, ResamplingFilter filter, const Pixel_8888 backColor, vImage_Flags flags);

vImage_Error vImageConvolve_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const int16_t *kernel, uint32_t kernel_height, uint32_t kernel_width, int32_t divisor, Pixel_8 backgroundColor, vImage_Flags flags);
vImage_Error vImageConvolve_PlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const float *kernel, uint32_t kernel_height, uint32_t kernel_width, Pixel_F backgroundColor, vImage_Flags flags);
vImage_Error vImageConvolve_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const int16_t *kernel, uint32_t kernel_height, uint32_t kernel_width, int32_t divisor, const Pixel_8888 backgroundColor, vImage_Flags flags);
vImage_Error vImageConvolveWithBias_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const int16_t *kernel, uint32_t kernel_height, uint32_t kernel_width, int32_t divisor, int32_t bias, const Pixel_8888 backgroundColor, vImage_Flags flags);
vImage_Error vImageConvolve_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const float *kernel, uint32_t kernel_height, uint32_t kernel_width, const Pixel_FFFF backgroundColor, vImage_Flags flags);
vImage_Error vImageDilate_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, const unsigned char *kernel, vImagePixelCount kernel_height, vImagePixelCount kernel_width, vImage_Flags flags);
vImage_Error vImageMin_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, void *tempBuffer, vImagePixelCount srcOffsetToROI_X, vImagePixelCount srcOffsetToROI_Y, vImagePixelCount kernel_height, vImagePixelCount kernel_width, vImage_Flags flags);

vImage_Error vImagePremultiplyData_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImagePremultiplyData_RGBA8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImagePremultiplyData_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImagePremultiplyData_RGBA16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImagePremultiplyData_RGBA16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImagePremultiplyData_RGBAFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageUnpremultiplyData_Planar8(const vImage_Buffer *src, const vImage_Buffer *alpha, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageUnpremultiplyData_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageUnpremultiplyData_RGBA8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageUnpremultiplyData_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageUnpremultiplyData_RGBA16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageUnpremultiplyData_RGBA16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageUnpremultiplyData_RGBAFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageAlphaBlend_ARGB8888(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImagePremultipliedAlphaBlend_BGRA8888(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImagePremultipliedAlphaBlendWithPermute_ARGB8888(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, const uint8_t permuteMap[4], bool makeDestAlphaOpaque, vImage_Flags flags);
vImage_Error vImagePremultipliedAlphaBlendWithPermute_RGBA8888(const vImage_Buffer *srcTop, const vImage_Buffer *srcBottom, const vImage_Buffer *dest, const uint8_t permuteMap[4], bool makeDestAlphaOpaque, vImage_Flags flags);
vImage_Error vImageClipToAlpha_RGBA8888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageFlatten_RGBA8888(const vImage_Buffer *rgbaSrc, const vImage_Buffer *rgbaDst, const Pixel_8888 rgbaBackgroundColorPtr, bool isImagePremultiplied, vImage_Flags flags);

vImage_Error vImageMatrixMultiply_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const int16_t matrix[16], int32_t divisor, const int16_t *pre_bias, const int32_t *post_bias, vImage_Flags flags);
vImage_Error vImageMatrixMultiply_ARGB8888ToPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, const int16_t matrix[4], int32_t divisor, const int16_t pre_bias[4], int32_t post_bias, vImage_Flags flags);
vImage_Error vImageMatrixMultiply_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, const float matrix[16], const float *pre_bias, const float *post_bias, vImage_Flags flags);
vImage_Error vImageHistogramCalculation_Planar8(const vImage_Buffer *src, vImagePixelCount *histogram, vImage_Flags flags);
vImage_Error vImageHistogramCalculation_ARGB8888(const vImage_Buffer *src, vImagePixelCount *histogram[4], vImage_Flags flags);
vImage_Error vImageHistogramCalculation_ARGBFFFF(const vImage_Buffer *src, vImagePixelCount *histogram[4], unsigned int histogram_entries, Pixel_F minVal, Pixel_F maxVal, vImage_Flags flags);
vImage_Error vImageTableLookUp_Planar8(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_8 table[256], vImage_Flags flags);
vImage_Error vImageTableLookUp_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_8 alphaTable[256], const Pixel_8 redTable[256], const Pixel_8 greenTable[256], const Pixel_8 blueTable[256], vImage_Flags flags);

vImage_Error vImageExtractChannel_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, long channelIndex, vImage_Flags flags);
vImage_Error vImageExtractChannel_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, long channelIndex, vImage_Flags flags);
vImage_Error vImageExtractChannel_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, long channelIndex, vImage_Flags flags);
vImage_Error vImagePermuteChannels_RGB888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[3], vImage_Flags flags);
vImage_Error vImagePermuteChannels_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImagePermuteChannels_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImagePermuteChannels_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImagePermuteChannelsWithMaskedInsert_ARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_8888 backgroundColor, vImage_Flags flags);
vImage_Error vImagePermuteChannelsWithMaskedInsert_ARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_ARGB_16U backgroundColor, vImage_Flags flags);
vImage_Error vImagePermuteChannelsWithMaskedInsert_ARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_FFFF backgroundColor, vImage_Flags flags);
vImage_Error vImageOverwriteChannels_ARGB8888(const vImage_Buffer *newSrc, const vImage_Buffer *origSrc, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags);
vImage_Error vImageOverwriteChannels_ARGB16U(const vImage_Buffer *newSrc, const vImage_Buffer *origSrc, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags);
vImage_Error vImageOverwriteChannels_ARGBFFFF(const vImage_Buffer *newSrc, const vImage_Buffer *origSrc, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags);
vImage_Error vImageOverwriteChannelsWithPixel_ARGB8888(const Pixel_8888 the_pixel, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags);
vImage_Error vImageOverwriteChannelsWithPixel_ARGB16U(const Pixel_ARGB_16U the_pixel, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags);
vImage_Error vImageOverwriteChannelsWithPixel_ARGBFFFF(const Pixel_FFFF the_pixel, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags);
vImage_Error vImageOverwriteChannelsWithScalar_Planar8(Pixel_8 scalar, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageOverwriteChannelsWithScalar_Planar16U(Pixel_16U scalar, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageOverwriteChannelsWithScalar_PlanarF(Pixel_F scalar, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageOverwriteChannelsWithScalar_ARGB8888(Pixel_8 scalar, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags);
vImage_Error vImageOverwriteChannelsWithScalar_ARGBFFFF(Pixel_F scalar, const vImage_Buffer *src, const vImage_Buffer *dest, uint8_t copyMask, vImage_Flags flags);

/* Private CoreGraphics / CoreUI / SceneKit vImage SPIs */
vImage_Error vImageCGCompositeConstMask_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, uint16_t maskAlpha16F, uint32_t blendMode, vImage_Flags flags);
vImage_Error vImageCGCompositeConstShape_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, uint16_t shapeAlpha16F, uint32_t blendMode, vImage_Flags flags);
vImage_Error vImageCGCompositeImage_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, uint32_t blendMode, vImage_Flags flags);
vImage_Error vImageCGCompositePixelMask_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *mask, const vImage_Buffer *dest, uint32_t blendMode, vImage_Flags flags);
vImage_Error vImageCGCompositePixelShape_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *shape, const vImage_Buffer *dest, uint32_t blendMode, vImage_Flags flags);
vImage_Error vImageCGCompositeMarkConstDeepMaskARGB_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_ARGB_16F markColor, vImage_Flags flags);
vImage_Error vImageCGCompositeMarkConstDeepMaskXRGB_ARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_ARGB_16F markColor, vImage_Flags flags);

void *vImageEncodeVectorOptionsCreate(void);
void vImageEncodeVectorOptionsFree(void *opts);
void vImageEncodeVectorOptionsSetQuantization(void *opts, int quantizationBits);
ssize_t vImageEncodeVectorHalf(const uint16_t *src, size_t count, void *dst, size_t dstCap, const void *opts);
ssize_t vImageDecodeVectorHalf(const void *src, size_t srcSize, uint16_t *dst, size_t count);

void *vImageDeepmapDecodeStreamCreate(const void *header, size_t headerSize);
int vImageDeepmapDecodeStreamProcess(void *stream, const void *src, size_t srcSize, void *dst, size_t dstSize);
void vImageDeepmapDecodeStreamRelease(void *stream);
int vImageDeepmapEncodeCreateBuffer(const void *src, size_t width, size_t height, void **outBuf, size_t *outSize);
void *vImageDeepmap2DecodeStreamCreate(const void *header, size_t headerSize);
int vImageDeepmap2DecodeStreamProcess(void *stream, const void *src, size_t srcSize, void *dst, size_t dstSize);
void vImageDeepmap2DecodeStreamRelease(void *stream);
int vImageDeepmap2Decode(const void *src, size_t srcSize, void *dst, size_t dstSize);
int vImageDeepmap2EncodeCreateBuffer(const void *src, size_t width, size_t height, void **outBuf, size_t *outSize);

/* vImage Conversions & vImageConverter */
vImageConverterRef vImageConverter_CreateWithCGImageFormat(const vImage_CGImageFormat *srcFormat, const vImage_CGImageFormat *destFormat, const CGFloat *backgroundColor, vImage_Flags flags, vImage_Error *error);
vImageConverterRef vImageConverter_CreateWithCGColorConversionInfo(CGColorConversionInfoRef colorConversionInfoRef, const vImage_CGImageFormat *sFormat, const vImage_CGImageFormat *dFormat, const CGFloat *bg, vImage_Flags flags, vImage_Error *error);
unsigned long vImageConverter_GetNumberOfSourceBuffers(const vImageConverterRef converter);
unsigned long vImageConverter_GetNumberOfDestinationBuffers(const vImageConverterRef converter);
vImage_Error vImageConverter_MustOperateOutOfPlace(const vImageConverterRef converter, const vImage_Buffer *srcs, const vImage_Buffer *dests, vImage_Flags flags);
void vImageConverter_Print(const vImageConverterRef converter);
void vImageConverter_Release(vImageConverterRef converter);
vImage_Error vImageConvert_AnyToAny(const vImageConverterRef converter, const vImage_Buffer *srcs, const vImage_Buffer *dests, void *tempBuffer, vImage_Flags flags);

vImage_Error vImageConvert_ARGBToYpCbCr_GenerateConversion(const vImage_ARGBToYpCbCrMatrix *matrix, const vImage_YpCbCrPixelRange *pixelRange, vImage_ARGBToYpCbCr *outInfo, vImageARGBType inARGBType, vImageYpCbCrType outYpCbCrType, vImage_Flags flags);
vImage_Error vImageConvert_YpCbCrToARGB_GenerateConversion(const vImage_YpCbCrToARGBMatrix *matrix, const vImage_YpCbCrPixelRange *pixelRange, vImage_YpCbCrToARGB *outInfo, vImageYpCbCrType inYpCbCrType, vImageARGBType outARGBType, vImage_Flags flags);

vImage_Error vImageConvert_16Fto16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_16Uto16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_16Q12to16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_16Uto16Q12(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_16UToF(const vImage_Buffer *src, const vImage_Buffer *dest, float offset, float scale, vImage_Flags flags);
vImage_Error vImageConvert_FTo16U(const vImage_Buffer *src, const vImage_Buffer *dest, float offset, float scale, vImage_Flags flags);
vImage_Error vImageConvert_16UToPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar16UtoPlanar8_dithered(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, vImage_Flags flags);
vImage_Error vImageConvert_Planar8To16U(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar8toPlanar16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar16FtoPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar16FtoPlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_PlanarFtoPlanar16F(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar8toPlanarF(const vImage_Buffer *src, const vImage_Buffer *dest, Pixel_F maxFloat, Pixel_F minFloat, vImage_Flags flags);
vImage_Error vImageConvert_PlanarFtoPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, Pixel_F maxFloat, Pixel_F minFloat, vImage_Flags flags);
vImage_Error vImageConvert_Planar1toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar2toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar4toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Indexed1toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_8 colors[2], vImage_Flags flags);
vImage_Error vImageConvert_Indexed4toPlanar8(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_8 colors[16], vImage_Flags flags);

vImage_Error vImageConvert_Planar8toARGB8888(const vImage_Buffer *srcA, const vImage_Buffer *srcR, const vImage_Buffer *srcG, const vImage_Buffer *srcB, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar8ToXRGB8888(Pixel_8 alpha, const vImage_Buffer *red, const vImage_Buffer *green, const vImage_Buffer *blue, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_Planar8ToBGRX8888(const vImage_Buffer *blue, const vImage_Buffer *green, const vImage_Buffer *red, Pixel_8 alpha, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_PlanarFToBGRX8888(const vImage_Buffer *blue, const vImage_Buffer *green, const vImage_Buffer *red, Pixel_8 alpha, const vImage_Buffer *dest, const Pixel_FFFF maxFloat, const Pixel_FFFF minFloat, vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888toPlanar8(const vImage_Buffer *srcARGB, const vImage_Buffer *destA, const vImage_Buffer *destR, const vImage_Buffer *destG, const vImage_Buffer *destB, vImage_Flags flags);
vImage_Error vImageConvert_Planar16UtoARGB16U(const vImage_Buffer *aSrc, const vImage_Buffer *rSrc, const vImage_Buffer *gSrc, const vImage_Buffer *bSrc, const vImage_Buffer *argbDest, vImage_Flags flags);

vImage_Error vImageConvert_ARGB8888toRGB888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_BGRA8888toRGB888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_RGBA8888toRGB888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_RGB888toARGB8888(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_8 alpha, const vImage_Buffer *argbDest, bool premultiply, vImage_Flags flags);
vImage_Error vImageConvert_RGB888toBGRA8888(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_8 alpha, const vImage_Buffer *bgraDest, bool premultiply, vImage_Flags flags);
vImage_Error vImageConvert_RGB888toRGBA8888(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_8 alpha, const vImage_Buffer *rgbaDest, bool premultiply, vImage_Flags flags);
vImage_Error vImageConvert_ARGB16UtoRGB16U(const vImage_Buffer *argbSrc, const vImage_Buffer *rgbDest, vImage_Flags flags);
vImage_Error vImageConvert_RGBA16UtoRGB16U(const vImage_Buffer *rgbaSrc, const vImage_Buffer *rgbDest, vImage_Flags flags);
vImage_Error vImageConvert_RGB16UtoRGBA16U(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_16U alpha, const vImage_Buffer *rgbaDest, bool premultiply, vImage_Flags flags);
vImage_Error vImageConvert_RGB16UToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_8888 backgroundColor, vImage_Flags flags);
vImage_Error vImageConvert_RGB16UtoRGB888_dithered(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, vImage_Flags flags);
vImage_Error vImageConvert_RGBAFFFFtoRGBFFF(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_RGBFFFtoRGBAFFFF(const vImage_Buffer *rgbSrc, const vImage_Buffer *aSrc, Pixel_F alpha, const vImage_Buffer *rgbaDest, bool premultiply, vImage_Flags flags);

vImage_Error vImageConvert_RGB565toARGB1555(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, vImage_Flags flags);
vImage_Error vImageConvert_RGB565toRGBA5551(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, vImage_Flags flags);
vImage_Error vImageConvert_RGBA5551toRGB565(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_RGB565toRGB888(const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_RGB565toARGB8888(Pixel_8 alpha, const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_RGB565toBGRA8888(Pixel_8 alpha, const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);
vImage_Error vImageConvert_RGB565toRGBA8888(Pixel_8 alpha, const vImage_Buffer *src, const vImage_Buffer *dest, vImage_Flags flags);

vImage_Error vImageConvert_ARGB16UToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_8888 backgroundColor, vImage_Flags flags);
vImage_Error vImageConvert_ARGB16UtoARGB8888_dithered(const vImage_Buffer *src, const vImage_Buffer *dest, int dither, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, const uint8_t permuteMap[4], uint8_t copyMask, const Pixel_ARGB_16U backgroundColor, vImage_Flags flags);
vImage_Error vImageConvert_ARGBFFFFtoARGB8888_dithered(const vImage_Buffer *src, const vImage_Buffer *dest, const Pixel_FFFF maxFloat, const Pixel_FFFF minFloat, int dither, const uint8_t permuteMap[4], vImage_Flags flags);

vImage_Error vImageConvert_ARGB2101010ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB2101010ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB2101010ToARGB16F(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB2101010ToARGBFFFF(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_XRGB2101010ToARGB8888(const vImage_Buffer *src, Pixel_8 alpha, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_XRGB2101010ToARGB16U(const vImage_Buffer *src, uint16_t alpha, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_XRGB2101010ToARGB16F(const vImage_Buffer *src, Pixel_F alpha, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_XRGB2101010_A8ToARGB8888(const vImage_Buffer *srcRGB, const vImage_Buffer *srcA, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_XRGB2101010_A8ToARGB16F(const vImage_Buffer *srcRGB, const vImage_Buffer *srcA, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_RGBA1010102ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_RGBA1010102ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888ToARGB2101010(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888ToRGBA1010102(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB16UToRGBA1010102(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGBFFFFToARGB2101010(const vImage_Buffer *src, const vImage_Buffer *dest, int32_t RGB101010RangeMin, int32_t RGB101010RangeMax, const uint8_t permuteMap[4], vImage_Flags flags);

/* YpCbCr <-> RGB conversions */
vImage_Error vImageConvert_420Yp8_Cb8_Cr8ToARGB8888(const vImage_Buffer *srcYp, const vImage_Buffer *srcCb, const vImage_Buffer *srcCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_420Yp8_CbCr8ToARGB8888(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_422CbYpCrYp8ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_422YpCbYpCr8ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_422CbYpCrYp16ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_422CbYpCrYp16ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_444AYpCbCr8ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_444AYpCbCr16ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_444AYpCbCr16ToARGB16U(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_444CrYpCb10ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_444CrYpCb10ToARGB16Q12(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], Pixel_16Q12 alpha, vImage_Flags flags);
vImage_Error vImageConvert_422CrYpCbYpCbYpCbYpCrYpCrYp10ToARGB8888(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint8_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_422CrYpCbYpCbYpCbYpCrYpCrYp10ToARGB16Q12(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], Pixel_16Q12 alpha, vImage_Flags flags);

vImage_Error vImageConvert_ARGB8888To420Yp8_Cb8_Cr8(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCb, const vImage_Buffer *destCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888To420Yp8_CbCr8(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888To422CbYpCrYp8(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888To422YpCbYpCr8(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888To422CbYpCrYp16(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888To444AYpCbCr8(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888To444AYpCbCr16(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888To444CrYpCb10(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB8888To422CrYpCbYpCbYpCbYpCrYpCrYp10(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB16UTo422CbYpCrYp16(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB16UTo444AYpCbCr16(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB16Q12To444CrYpCb10(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_ARGB16Q12To422CrYpCbYpCbYpCbYpCrYpCrYp10(const vImage_Buffer *src, const vImage_Buffer *dest, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);

/* VideoToolbox 10-bit bi-planar P010/P210/P410 <-> XRGB2101010W SPIs */
vImage_Error vImageConvert_420Yp10_CbCr10ToXRGB2101010W(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_422Yp10_CbCr10ToXRGB2101010W(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_444Yp10_CbCr10ToXRGB2101010W(const vImage_Buffer *srcYp, const vImage_Buffer *srcCbCr, const vImage_Buffer *dest, const vImage_YpCbCrToARGB *info, const uint8_t permuteMap[4], uint16_t alpha, vImage_Flags flags);
vImage_Error vImageConvert_XRGB2101010WTo420Yp10_CbCr10(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_XRGB2101010WTo422Yp10_CbCr10(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);
vImage_Error vImageConvert_XRGB2101010WTo444Yp10_CbCr10(const vImage_Buffer *src, const vImage_Buffer *destYp, const vImage_Buffer *destCbCr, const vImage_ARGBToYpCbCr *info, const uint8_t permuteMap[4], vImage_Flags flags);

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_ACCELERATE_ADDITIONS_H */
