/* macrun additions to Dynarmic's A64 frontend: ARMv8.1 LSE atomics (CAS*, CASP, LD<op>*, SWP*), ARMv8.3 LDAPR*, and PACGA.
 *
 * macrun runs one guest thread at a time on one host thread per process, so an atomic read-modify-write is emitted as a
 * plain load, operation and store, as Unicorn/QEMU does when it is not running vCPUs in parallel. Acquire/release
 * variants (A/R/L bits) need no extra ordering for the same reason.
 *
 * PACGA (a keyed MAC, objc4 uses it as a keyed hash) ends the block and reaches the embedder through CallSupervisor with
 * an immediate above the 16-bit SVC range: 0x10000 | Rd << 10 | Rn << 5 | Rm. The embedder computes and writes Rd.
 * SPDX-License-Identifier: 0BSD (as Dynarmic)
 */
#include "dynarmic/frontend/A64/translate/impl/impl.h"

namespace Dynarmic::A64 {
namespace {

enum class AtomicOp { Add, Clr, Eor, Set, Smax, Smin, Umax, Umin, Swp };

IR::U64 BaseAddress(TranslatorVisitor& v, Reg Rn) {
    IR::U64 address;
    if (Rn == Reg::SP) address = v.SP(64);
    else address = v.X(64, Rn);
    return address;
}

// Value of `bytes` width from a register, extended to the operation width (32 for 8/16/32-bit, 64 for 64-bit).
IR::U32U64 Narrow(TranslatorVisitor& v, IR::U32U64 value, size_t bytes, bool sign) {
    if (bytes == 8 || bytes == 4) return value;
    const IR::U32 w = IR::U32{value};
    if (bytes == 2) {
        const IR::U16 h = v.ir.LeastSignificantHalf(w);
        return sign ? v.ir.SignExtendHalfToWord(h) : v.ir.ZeroExtendHalfToWord(h);
    }
    const IR::U8 b = v.ir.LeastSignificantByte(w);
    return sign ? v.ir.SignExtendByteToWord(b) : v.ir.ZeroExtendByteToWord(b);
}

// Loads `bytes` from memory as an operation-width value.
IR::U32U64 LoadExtended(TranslatorVisitor& v, IR::U64 address, size_t bytes, bool sign) {
    const IR::UAnyU128 raw = v.Mem(address, bytes, IR::AccType::ATOMIC);
    switch (bytes) {
    case 8: return IR::U64{IR::Value{raw}};
    case 4: return IR::U32{IR::Value{raw}};
    case 2: {
        const IR::U16 h = IR::U16{IR::Value{raw}};
        return sign ? v.ir.SignExtendHalfToWord(h) : v.ir.ZeroExtendHalfToWord(h);
    }
    default: {
        const IR::U8 b = IR::U8{IR::Value{raw}};
        return sign ? v.ir.SignExtendByteToWord(b) : v.ir.ZeroExtendByteToWord(b);
    }
    }
}

void StoreNarrow(TranslatorVisitor& v, IR::U64 address, size_t bytes, IR::U32U64 value) {
    switch (bytes) {
    case 8: v.Mem(address, 8, IR::AccType::ATOMIC, IR::U64{value}); return;
    case 4: v.Mem(address, 4, IR::AccType::ATOMIC, IR::U32{value}); return;
    case 2: v.Mem(address, 2, IR::AccType::ATOMIC, v.ir.LeastSignificantHalf(IR::U32{value})); return;
    default: v.Mem(address, 1, IR::AccType::ATOMIC, v.ir.LeastSignificantByte(IR::U32{value})); return;
    }
}

// Zero-extension of the low `bytes` of an operation-width value (what Rt/Rs receive).
IR::U32U64 ZeroExtended(TranslatorVisitor& v, IR::U32U64 value, size_t bytes) {
    if (bytes == 8 || bytes == 4) return value;
    const IR::U32 w = IR::U32{value};
    return bytes == 2 ? v.ir.ZeroExtendHalfToWord(v.ir.LeastSignificantHalf(w)) : v.ir.ZeroExtendByteToWord(v.ir.LeastSignificantByte(w));
}

bool Atomic(TranslatorVisitor& v, size_t bytes, AtomicOp op, Reg Rs, Reg Rn, Reg Rt) {
    const size_t regsize = bytes == 8 ? 64 : 32;
    const bool sign = op == AtomicOp::Smax || op == AtomicOp::Smin;
    const IR::U64 address = BaseAddress(v, Rn);
    const IR::U32U64 old = LoadExtended(v, address, bytes, sign);
    const IR::U32U64 s = Narrow(v, v.X(regsize, Rs), bytes, sign);
    IR::U32U64 result;
    switch (op) {
    case AtomicOp::Add: result = v.ir.Add(old, s); break;
    case AtomicOp::Clr: result = v.ir.AndNot(old, s); break;
    case AtomicOp::Eor: result = v.ir.Eor(old, s); break;
    case AtomicOp::Set: result = v.ir.Or(old, s); break;
    case AtomicOp::Smax: result = v.ir.MaxSigned(old, s); break;
    case AtomicOp::Smin: result = v.ir.MinSigned(old, s); break;
    case AtomicOp::Umax: result = v.ir.MaxUnsigned(old, s); break;
    case AtomicOp::Umin: result = v.ir.MinUnsigned(old, s); break;
    case AtomicOp::Swp: result = s; break;
    }
    StoreNarrow(v, address, bytes, result);
    if (Rt != Reg::ZR) v.X(regsize, Rt, ZeroExtended(v, old, bytes));
    return true;
}

// All ones when a != b, zero when equal (no flags touched).
IR::U32U64 NotEqualMask(TranslatorVisitor& v, IR::U32U64 a, IR::U32U64 b, size_t regsize) {
    const IR::U32U64 diff = v.ir.Eor(a, b);
    const IR::U32U64 zero = regsize == 64 ? IR::U32U64{v.ir.Imm64(0)} : IR::U32U64{v.ir.Imm32(0)};
    const IR::U32U64 any = v.ir.Or(diff, v.ir.Sub(zero, diff));
    return v.ir.ArithmeticShiftRight(any, v.ir.Imm8(u8(regsize - 1)));
}
IR::U32U64 Select(TranslatorVisitor& v, IR::U32U64 ne_mask, IR::U32U64 if_equal, IR::U32U64 if_not_equal) {
    return v.ir.Or(v.ir.AndNot(if_equal, ne_mask), v.ir.And(if_not_equal, ne_mask));
}

bool CompareAndSwap(TranslatorVisitor& v, size_t bytes, Reg Rs, Reg Rn, Reg Rt) {
    const size_t regsize = bytes == 8 ? 64 : 32;
    const IR::U64 address = BaseAddress(v, Rn);
    const IR::U32U64 old = LoadExtended(v, address, bytes, false);
    const IR::U32U64 expected = Narrow(v, v.X(regsize, Rs), bytes, false);
    const IR::U32U64 desired = Narrow(v, v.X(regsize, Rt), bytes, false);
    const IR::U32U64 ne = NotEqualMask(v, old, expected, regsize);
    StoreNarrow(v, address, bytes, Select(v, ne, desired, old));
    if (Rs != Reg::ZR) v.X(regsize, Rs, old);
    return true;
}

Reg Next(Reg r) { return static_cast<Reg>(static_cast<size_t>(r) + 1); }

}  // namespace

#define LUMENWING_ATOMIC_FAMILY(NAME, OP)                                                                               \
    bool TranslatorVisitor::NAME##B(bool, bool, Reg Rs, Reg Rn, Reg Rt) { return Atomic(*this, 1, AtomicOp::OP, Rs, Rn, Rt); } \
    bool TranslatorVisitor::NAME##H(bool, bool, Reg Rs, Reg Rn, Reg Rt) { return Atomic(*this, 2, AtomicOp::OP, Rs, Rn, Rt); } \
    bool TranslatorVisitor::NAME(bool sz, bool, bool, Reg Rs, Reg Rn, Reg Rt) { return Atomic(*this, sz ? 8 : 4, AtomicOp::OP, Rs, Rn, Rt); }

LUMENWING_ATOMIC_FAMILY(LDADD, Add)
LUMENWING_ATOMIC_FAMILY(LDCLR, Clr)
LUMENWING_ATOMIC_FAMILY(LDEOR, Eor)
LUMENWING_ATOMIC_FAMILY(LDSET, Set)
LUMENWING_ATOMIC_FAMILY(LDSMAX, Smax)
LUMENWING_ATOMIC_FAMILY(LDSMIN, Smin)
LUMENWING_ATOMIC_FAMILY(LDUMAX, Umax)
LUMENWING_ATOMIC_FAMILY(LDUMIN, Umin)
LUMENWING_ATOMIC_FAMILY(SWP, Swp)
#undef LUMENWING_ATOMIC_FAMILY

bool TranslatorVisitor::CASB(bool, Reg Rs, bool, Reg Rn, Reg Rt) { return CompareAndSwap(*this, 1, Rs, Rn, Rt); }
bool TranslatorVisitor::CASH(bool, Reg Rs, bool, Reg Rn, Reg Rt) { return CompareAndSwap(*this, 2, Rs, Rn, Rt); }
bool TranslatorVisitor::CAS(bool sz, bool, Reg Rs, bool, Reg Rn, Reg Rt) { return CompareAndSwap(*this, sz ? 8 : 4, Rs, Rn, Rt); }

bool TranslatorVisitor::CASP(bool sz, bool, Reg Rs, bool, Reg Rn, Reg Rt) {
    if ((static_cast<size_t>(Rs) & 1) || (static_cast<size_t>(Rt) & 1)) return UnallocatedEncoding();
    const size_t bytes = sz ? 8 : 4, regsize = sz ? 64 : 32;
    const IR::U64 address = BaseAddress(*this, Rn);
    const IR::U64 second = ir.Add(address, ir.Imm64(bytes));
    const IR::U32U64 old0 = LoadExtended(*this, address, bytes, false);
    const IR::U32U64 old1 = LoadExtended(*this, second, bytes, false);
    const IR::U32U64 ne = ir.Or(NotEqualMask(*this, old0, X(regsize, Rs), regsize), NotEqualMask(*this, old1, X(regsize, Next(Rs)), regsize));
    StoreNarrow(*this, address, bytes, Select(*this, ne, X(regsize, Rt), old0));
    StoreNarrow(*this, second, bytes, Select(*this, ne, X(regsize, Next(Rt)), old1));
    if (Rs != Reg::ZR) X(regsize, Rs, old0);
    if (Next(Rs) != Reg::ZR) X(regsize, Next(Rs), old1);
    return true;
}

bool TranslatorVisitor::LDAPRB(Reg Rn, Reg Rt) {
    const IR::U32U64 value = LoadExtended(*this, BaseAddress(*this, Rn), 1, false);
    if (Rt != Reg::ZR) X(32, Rt, value);
    return true;
}
bool TranslatorVisitor::LDAPRH(Reg Rn, Reg Rt) {
    const IR::U32U64 value = LoadExtended(*this, BaseAddress(*this, Rn), 2, false);
    if (Rt != Reg::ZR) X(32, Rt, value);
    return true;
}
bool TranslatorVisitor::LDAPR(bool sz, Reg Rn, Reg Rt) {
    const IR::U32U64 value = LoadExtended(*this, BaseAddress(*this, Rn), sz ? 8 : 4, false);
    if (Rt != Reg::ZR) X(sz ? 64 : 32, Rt, value);
    return true;
}

bool TranslatorVisitor::PACGA(Reg Rm, Reg Rn, Reg Rd) {
    ir.SetPC(ir.Imm64(ir.current_location->PC() + 4));
    ir.CallSupervisor(0x10000u | (static_cast<u32>(Rd) << 10) | (static_cast<u32>(Rn) << 5) | static_cast<u32>(Rm));
    ir.SetTerm(IR::Term::CheckHalt{IR::Term::ReturnToDispatch{}});
    return false;
}

}  // namespace Dynarmic::A64
