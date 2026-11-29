"""Differential test: the same seeded instruction cases on whichever libunicorn LIBUNICORN_PATH selects.
Writes {case: result} JSON; compare two runs (real Unicorn vs the Dynarmic build) with --compare a.json b.json.

Each case: one instruction (or a short sequence) at CODE, random registers, random data page; result = all GPRs, SP,
NZCV, PC and the data page digest after emu_start(CODE, CODE + 4*n). PACGA is excluded (different keys by design)."""
import hashlib, json, random, struct, sys

def cases():
    rnd = random.Random(1234)
    out = []
    def add(name, words, **extra):
        out.append(dict(name=name, words=words, **extra))
    regs = lambda: [rnd.choice([0, 1, 2, 0x7f, 0x80, 0xff, 0x7fff, 0x8000, 0xffffffff, 0x80000000, (1 << 63), (1 << 64) - 1,
                                rnd.getrandbits(64), rnd.getrandbits(32), rnd.getrandbits(8)]) for _ in range(31)]
    # LSE atomics: size (bits 31:30), A(23) R(22), Rs(20:16), opc(15:12), Rn(9:5), Rt(4:0); Rn = x20 (data pointer)
    for size in range(4):
        for opc, name in ((0, 'add'), (1, 'clr'), (2, 'eor'), (3, 'set'), (4, 'smax'), (5, 'smin'), (6, 'umax'), (7, 'umin')):
            for _ in range(12):
                rs, rt = rnd.choice([1, 2, 3, 31]), rnd.choice([4, 5, 31])
                w = (size << 30) | 0x38200000 | (rnd.getrandbits(2) << 22) | (rs << 16) | (opc << 12) | (20 << 5) | rt
                add(f'ld{name}.{size}', [w], regs=regs())
        for _ in range(12):  # SWP
            rs, rt = rnd.choice([1, 2, 31]), rnd.choice([4, 5, 31])
            add(f'swp.{size}', [(size << 30) | 0x38208000 | (rnd.getrandbits(2) << 22) | (rs << 16) | (20 << 5) | rt], regs=regs())
        for _ in range(16):  # CAS: equal half the time (Rs = memory value is arranged in run())
            rs, rt = rnd.choice([1, 2]), rnd.choice([4, 5, 31])
            add(f'cas.{size}', [(size << 30) | 0x08a07c00 | (rnd.getrandbits(1) << 22) | (rs << 16) | (rnd.getrandbits(1) << 15) | (20 << 5) | rt],
                regs=regs(), match=rnd.random() < 0.5, match_reg=rs, match_size=size)
        for _ in range(6):  # LDAPR
            add(f'ldapr.{size}', [(size << 30) | 0x38bfc000 | (20 << 5) | rnd.choice([4, 5])], regs=regs())
    for sz in range(2):  # CASP
        for _ in range(12):
            add(f'casp.{sz}', [(sz << 30) | 0x08207c00 | (rnd.getrandbits(1) << 22) | (2 << 16) | (20 << 5) | 6], regs=regs(),
                match=rnd.random() < 0.5, match_reg=2, match_size=3 if sz else 2, pair=True)
    # PAC register forms (keys off: identity), RETAA/RETAB, BRAA/BLRAA families, LDRAA/LDRAB
    for _ in range(20):
        add('pac-reg', [0xdac10000 | (rnd.getrandbits(4) << 10) | (rnd.choice([1, 2, 31]) << 5) | rnd.choice([3, 4])], regs=regs())
    for w in (0xd65f0bff, 0xd65f0fff):
        add('reta', [w], regs=regs(), lr_target=True)
    for link in (0, 1):
        for z in (0, 1):
            for m in (0, 1):
                w = (0xd61f081f if z else 0xd71f0800) | (link << 21) | (m << 10) | (7 << 5) | (0 if z else 9)
                add(f'bra.l{link}z{z}m{m}', [w], regs=regs(), x7_target=True)
    for m in (0, 1):
        for wb in (0, 1):
            for off in (0, 8, 64, 4088, -8, -256, -4096):
                imm = (off // 8) & 0x3ff
                w = 0xf8200400 | (m << 23) | (((imm >> 9) & 1) << 22) | ((imm & 0x1ff) << 12) | (wb << 11) | (21 << 5) | 4
                add(f'ldra.m{m}w{wb}.{off}', [w], regs=regs(), x21_mid=True)
    return out

CODE, DATA, TARGET = 0x100000000, 0x200000000, 0x100002000

def run(path):
    from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UcError
    from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X29, UC_ARM64_REG_X30, UC_ARM64_REG_SP, UC_ARM64_REG_PC, UC_ARM64_REG_NZCV, UC_CPU_ARM64_MAX
    X = [UC_ARM64_REG_X0 + i for i in range(29)] + [UC_ARM64_REG_X29, UC_ARM64_REG_X30]
    results = {}
    for i, c in enumerate(cases()):
        u = Uc(UC_ARCH_ARM64, UC_MODE_ARM); u.ctl_set_cpu_model(UC_CPU_ARM64_MAX)
        u.mem_map(CODE, 0x4000, 5); u.mem_map(DATA, 0x2000, 3)
        rnd = random.Random(i)
        page = bytes(rnd.getrandbits(8) for _ in range(0x2000))
        u.mem_write(DATA, page)
        r = list(c['regs'])
        r[20] = DATA + 0x800 + 8 * rnd.randrange(64)
        r[21] = DATA + 0x1000
        if c.get('match'):
            size = c['match_size']; n = 1 << size
            mem = int.from_bytes(page[r[20] - DATA:r[20] - DATA + n], 'little')
            r[c['match_reg']] = (r[c['match_reg']] & ~((1 << (8 * n)) - 1) & ((1 << 64) - 1)) | mem
            if c.get('pair'):
                mem2 = int.from_bytes(page[r[20] - DATA + n:r[20] - DATA + 2 * n], 'little')
                r[c['match_reg'] + 1] = (r[c['match_reg'] + 1] & ~((1 << (8 * n)) - 1) & ((1 << 64) - 1)) | mem2
        if c.get('lr_target'): r[30] = TARGET
        if c.get('x7_target'): r[7] = TARGET
        for k in range(31): u.reg_write(X[k], r[k])
        u.reg_write(UC_ARM64_REG_SP, DATA + 0x1800)
        words = c['words']
        u.mem_write(CODE, b''.join(struct.pack('<I', w) for w in words))
        u.mem_write(TARGET, struct.pack('<I', 0xd503201f))
        stop = TARGET if (c.get('lr_target') or c.get('x7_target')) else CODE + 4 * len(words)
        try:
            u.emu_start(CODE, stop, count=0)
            err = None
        except UcError as e:
            err = str(e.errno)
        state = [u.reg_read(X[k]) for k in range(31)] + [u.reg_read(UC_ARM64_REG_SP), u.reg_read(UC_ARM64_REG_NZCV), u.reg_read(UC_ARM64_REG_PC)]
        digest = hashlib.sha256(bytes(u.mem_read(DATA, 0x2000))).hexdigest()[:16]
        results[f'{i}:{c["name"]}'] = dict(err=err, regs=[hex(v) for v in state], mem=digest)
        u.close() if hasattr(u, 'close') else None
    json.dump(results, open(path, 'w'), indent=0)
    print('cases', len(results))


def model(c, i):
    """Architectural result (registers that change + data page digest) for atomics/CAS/CASP/LDAPR cases, else None."""
    name = c['name']
    if not name.split('.')[0] in ('ldadd', 'ldclr', 'ldeor', 'ldset', 'ldsmax', 'ldsmin', 'ldumax', 'ldumin', 'swp', 'cas', 'casp', 'ldapr'):
        return None
    rnd = random.Random(i)
    page = bytearray(rnd.getrandbits(8) for _ in range(0x2000))
    r = list(c['regs']) + [0]
    r[20] = DATA + 0x800 + 8 * rnd.randrange(64); r[21] = DATA + 0x1000
    w = c['words'][0]
    if c.get('match'):
        n = 1 << c['match_size']; M = (1 << (8 * n)) - 1; off = r[20] - DATA
        for j in ((0, 1) if c.get('pair') else (0,)):
            mem = int.from_bytes(page[off + j * n:off + (j + 1) * n], 'little')
            r[c['match_reg'] + j] = (r[c['match_reg'] + j] & ~M & ((1 << 64) - 1)) | mem
    reg = lambda k: 0 if k == 31 else r[k]
    off = r[20] - DATA
    if name.startswith('casp'):
        n = 8 if name == 'casp.1' else 4; M = (1 << (8 * n)) - 1
        m0 = int.from_bytes(page[off:off + n], 'little'); m1 = int.from_bytes(page[off + n:off + 2 * n], 'little')
        if m0 == reg(2) & M and m1 == reg(3) & M:
            page[off:off + n] = (reg(6) & M).to_bytes(n, 'little'); page[off + n:off + 2 * n] = (reg(7) & M).to_bytes(n, 'little')
        return {2: m0, 3: m1}, hashlib.sha256(bytes(page)).hexdigest()[:16]
    size = w >> 30; n = 1 << size; M = (1 << (8 * n)) - 1
    mem = int.from_bytes(page[off:off + n], 'little')
    rt = w & 31; rs = (w >> 16) & 31
    if name.startswith('ldapr'):
        return ({rt: mem} if rt != 31 else {}), hashlib.sha256(bytes(page)).hexdigest()[:16]
    if name.startswith('cas'):
        if mem == reg(rs) & M: page[off:off + n] = (reg(rt) & M).to_bytes(n, 'little')
        return ({rs: mem} if rs != 31 else {}), hashlib.sha256(bytes(page)).hexdigest()[:16]
    s = reg(rs) & M
    sx = lambda v: v - (1 << (8 * n)) if v >> (8 * n - 1) else v
    op = name.split('.')[0]
    new = {'ldadd': lambda: (mem + s), 'ldclr': lambda: mem & ~s, 'ldeor': lambda: mem ^ s, 'ldset': lambda: mem | s,
           'ldsmax': lambda: max(sx(mem), sx(s)), 'ldsmin': lambda: min(sx(mem), sx(s)),
           'ldumax': lambda: max(mem, s), 'ldumin': lambda: min(mem, s), 'swp': lambda: s}[op]() & M
    page[off:off + n] = new.to_bytes(n, 'little')
    return ({rt: mem} if rt != 31 else {}), hashlib.sha256(bytes(page)).hexdigest()[:16]

def check_model(path):
    R = json.load(open(path)); total = good = 0; wrong = []
    for i, c in enumerate(cases()):
        m = model(c, i)
        if m is None: continue
        total += 1
        got = R[f'{i}:{c["name"]}']
        regs, mem = m
        if got['err'] is None and got['mem'] == mem and all(int(got['regs'][k], 16) == v for k, v in regs.items()): good += 1
        else: wrong.append(c['name'])
    import collections
    print(f'{path}: {good}/{total} atomic/LDAPR cases match the architecture', dict(collections.Counter(wrong)) if wrong else '')
    return good == total

def compare(a, b):
    A, B = json.load(open(a)), json.load(open(b))
    bad = [k for k in A if A[k] != B.get(k)]
    for k in bad[:12]:
        diffs = [(j, A[k]['regs'][j], B[k]['regs'][j]) for j in range(len(A[k]['regs'])) if A[k]['regs'][j] != B[k]['regs'][j]]
        print('DIFF', k, 'err', A[k]['err'], B[k]['err'], 'mem', A[k]['mem'] == B[k]['mem'], diffs[:4])
    print(f'{len(A) - len(bad)}/{len(A)} cases identical')
    return not bad

if __name__ == '__main__':
    if sys.argv[1] == '--compare': sys.exit(0 if compare(sys.argv[2], sys.argv[3]) else 1)
    if sys.argv[1] == '--model': sys.exit(0 if all([check_model(p) for p in sys.argv[2:]]) else 1)
    run(sys.argv[1])
