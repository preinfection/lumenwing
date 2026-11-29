# Accelerate.framework Gap Additions (`wsl/gap-stubs/Accelerate`)

Complete, stateful C11 numerical and image-processing implementation of `Accelerate.framework` (and its umbrella `vecLib` + `vImage` subframeworks) resolving **423 / 423 (100.0%)** of the missing and hollow-stub symbols imported across all **1,372 macOS Mach-O binaries** in Xcode 27.2 (`Contents/{MacOS,Frameworks,SharedFrameworks,SystemFrameworks,PlugIns,Applications,Developer/Toolchains,Developer/Platforms/MacOSX.platform}`).

## Audit & Coverage Summary

| Metric | Count |
| --- | ---: |
| macOS Mach-O binaries scanned in Xcode 27.2 | 1,372 |
| Unique `Accelerate` / `vecLib` / `vImage` symbols imported by Xcode 27.2 | 423 |
| Previously missing in Darling (`270`) + hollow `STUB:` in Darling (`153`) | 423 |
| Exported dynamic symbols in `Accelerate_additions.so` | 460 |
| Missing Xcode 27.2 `Accelerate` symbols remaining | **0** |

## Architecture

- [`Accelerate_additions.h`](Accelerate_additions.h) / [`accelerate_internal.h`](accelerate_internal.h) — Apple MacOSX 27.2 SDK-verified struct layouts (`vImage_Buffer`, `vImage_CGImageFormat`, `vImage_AffineTransform`, `vImage_PerpsectiveTransform`, `vImage_YpCbCrPixelRange`, `BNNSNDArrayDescriptor`, `SparseMatrix_*`, `DenseMatrix_*`, `DSPSplitComplex`), portable IEEE-754 FP16 / BFloat16 codecs, and atomic call-count/trace telemetry.
- [`additions.c`](additions.c) — Runtime telemetry (`LUMENWING_ACCELERATE_LOG=1`) and **108 `vDSP` routines**: arbitrary signed-stride vector/scalar arithmetic (fixing Darling's out-of-bounds `vDSP_vsadd` bug and preserving Apple's swapped-operand `vDSP_vsub`/`vDSP_vdiv` semantics), strided-index extrema (`vDSP_maxvi`, `vDSP_minvi`), normalization, stable index merge-sort (`vDSP_vsorti`), `vDSP_vintb`/`vDSP_vlint`/`vDSP_vtabi` interpolation, `vDSP_mmul`/`vDSP_mtrans`/`vDSP_conv`, Hann/Hamming/Blackman windows, Radix-2 Cooley-Tukey `vDSP_fft_zip`, complex & real-packed `vDSP_DFT_*` (`zop`/`zrop`), and Direct-Form-I cascaded `vDSP_biquad`/`vDSP_biquadD` IIR filters.
- [`accelerate_vforce.c`](accelerate_vforce.c) — **29 `vForce` & `vfp` routines**: SIMD `vFloat vexpf(vFloat)` plus `vvexpf`, `vvexp2f`, `vvlogf`, `vvlog1pf`, `vvsinf`, `vvcosf`, `vvtanf`, `vvasinf`, `vvacosf`, `vvatanf`, hyperbolic counterparts, `vvdivf`, `vvfmodf`, scalar-exponent `vvpowsf`, `vvsqrt`/`vvsqrtf`, `vvrsqrtf`, `vvrec`/`vvrecf`, and rounding/abs helpers.
- [`accelerate_blas_lapack.c`](accelerate_blas_lapack.c) — **38 `CBLAS`, `$NEWLAPACK`, and `Sparse` routines**: Level 1/2/3 CBLAS + `$NEWLAPACK` aliases, Hestenes-Jacobi SVD (`dgesvd$NEWLAPACK`, `sgesvd$NEWLAPACK` supporting `'A'`, `'S'`, `'O'`, `'N'` and `lwork = -1` workspace queries), Cholesky (`sposv$NEWLAPACK`, `dposv$NEWLAPACK`) with SPD minor detection, symmetric indefinite & general LU (`dsysv$NEWLAPACK`, `dgesv$NEWLAPACK`, `sgesv$NEWLAPACK`), cyclic Jacobi symmetric eigensolvers (`dsyev$NEWLAPACK`, `ssyev$NEWLAPACK`, `ssyev_`), compact Householder QR (`sgeqrf$NEWLAPACK` + `sormqr$NEWLAPACK`), Hessenberg + Francis double-shift QR nonsymmetric eigensolvers (`dgeev$NEWLAPACK`, `sgeev$NEWLAPACK`), and CSC Sparse direct solvers (`_SparseFactorQR_*`, `_SparseFactorSymmetric_*`, `_SparseSolveOpaque_*`).
- [`accelerate_bnns.c`](accelerate_bnns.c) — **35 `BNNS` routines**: mutex-serialized `xoshiro256**` `BNNSCreateRandomGenerator`/`WithSeed`, state serialization (`GetState`/`SetState`), uniform float/int & Box-Muller normal tensor fillers, strided multi-dtype `BNNSCopy` & `BNNSDequantize`, stateful `BNNSFilter` execution (activations including numerically stable Softmax/GELU/SiLU, fully-connected layers + backward pass, arithmetic, broadcast matmul, 2D conv & transposed conv, pooling, reductions), `BNNSGumbelMax`, and `BNNSFunctionGRUFusedGates`.
- [`accelerate_vimage_core.c`](accelerate_vimage_core.c) & [`accelerate_vimage_convert.c`](accelerate_vimage_convert.c) — **246 `vImage` functions + 4 ITU-R BT.601/BT.709 matrix globals**: separable Lanczos-3 / antialiased tent scaling across all 14 pixel formats (`vImageScale_Planar8`, `ARGB8888`, `ARGB16F`, `PlanarF`, `CbCr*`, `XRGB2101010W`, etc.) with `kvImageGetTempBufferSize`, affine & perspective projective warps, 90-degree rotations/reflections/shears, 2D convolution & morphology, premultiply/unpremultiply/alpha-blend/flatten, matrix multiply, histograms, LUTs, channel permute/extract/overwrite, `vImageConverter` + `vImageConvert_AnyToAny`, planar/16F/RGB565/2101010 conversions, and 4:2:0 / 4:2:2 / 4:4:4 / `v210` / `v410` / 10-bit `P010` Y'CbCr <-> RGB conversions.

## Build & Verify

```bash
make clean && make test
```

Set `LUMENWING_ACCELERATE_LOG=1` (or `LUMENWING_GAP_TRACE=1`) at runtime to emit `[Accelerate-gap]` call diagnostics to `stderr`.
