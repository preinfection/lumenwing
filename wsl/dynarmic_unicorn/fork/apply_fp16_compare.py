"""Dynarmic fork: half-precision FCMP/FCMPE (FEAT_FP16) by exact widening to single precision.

Every half value (normals, subnormals, infinities, NaNs) widens exactly to single; a signalling NaN raises Invalid in the
widening and compares unordered, as FCMP on the half does; FCMPE's quiet-NaN Invalid comes from the single compare.
QuartzCore runs this compare constantly; before, each one was single-stepped on the Unicorn fallback. Idempotent."""
f = 'src/dynarmic/frontend/A64/translate/impl/floating_point_compare.cpp'
s = open(f).read()
old = """    const auto datasize = FPGetDataSize(type);
    if (!datasize || *datasize == 16) {
        return v.UnallocatedEncoding();
    }
"""
new = """    const auto datasize = FPGetDataSize(type);
    if (!datasize) {
        return v.UnallocatedEncoding();
    }
    if (*datasize == 16) {  // macrun: FEAT_FP16 compare, widened exactly to single precision
        const auto rounding = FP::RoundingMode::ToNearest_TieEven;
        const IR::U32 operand1 = v.ir.FPHalfToSingle(v.ir.LeastSignificantHalf(IR::U32{v.V_scalar(32, Vn)}), rounding);
        const IR::U32 operand2 = cmp_with_zero ? v.ir.Imm32(0)
                                               : v.ir.FPHalfToSingle(v.ir.LeastSignificantHalf(IR::U32{v.V_scalar(32, Vm)}), rounding);
        v.ir.SetNZCV(v.ir.FPCompare(operand1, operand2, exc_on_qnan));
        return true;
    }
"""
if 'macrun: FEAT_FP16 compare' not in s:
    assert s.count(old) == 1
    s = s.replace(old, new)
    open(f, 'w').write(s)
print('fp16 compare wired')
