import sys, random, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP
import arm64_pac as p
uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
native = p._native_pacga
assert native is not None
native_interrupt=p.install_native_interrupt(uc,lambda *args: (_ for _ in ()).throw(RuntimeError('Unexpected guest interrupt')))
if native_interrupt:uc.mem_map(0x1000,0x1000)
rng = random.Random(8271)
for i in range(10000):
    for reg in (*p.X, UC_ARM64_REG_SP):
        uc.reg_write(reg, rng.getrandbits(64))
    rd, rn, rm = (rng.randrange(32) for _ in range(3))
    word = 0x9ac03000 | rd | rn << 5 | rm << 16
    snapshot = uc.context_save()
    p._native_pacga = None
    p.execute_pacga(uc, 0x1000, word)
    expected = [uc.reg_read(reg) for reg in (*p.X, UC_ARM64_REG_SP, UC_ARM64_REG_PC)]
    uc.context_restore(snapshot)
    native(uc, 0x1000, word)
    assert expected == [uc.reg_read(reg) for reg in (*p.X, UC_ARM64_REG_SP, UC_ARM64_REG_PC)], (i, rd, rn, rm)
    if native_interrupt:
        uc.context_restore(snapshot)
        uc.mem_write(0x1000,word.to_bytes(4,'little'))
        uc.emu_start(0x1000,0x1004)
        assert expected == [uc.reg_read(reg) for reg in (*p.X, UC_ARM64_REG_SP, UC_ARM64_REG_PC)], ('interrupt',i,rd,rn,rm)
# Alternate keys on one host thread: an optimization may cache key setup, but
# must not reuse another emulator's keyed state. Include zero and high bytes.
original_key=p.PACGA_KEY
keys=[bytes(16),bytes([255])*16]+[rng.randbytes(16) for _ in range(30)]
for key in keys+list(reversed(keys)):
    p.PACGA_KEY=key
    for _ in range(16):
        uc.reg_write(p.X[0],rng.getrandbits(64))
        uc.reg_write(p.X[1],rng.getrandbits(64))
        snapshot=uc.context_save()
        p.execute_pacga(uc,0x1000,0x9ac13002)
        expected=uc.reg_read(p.X[2])
        uc.context_restore(snapshot)
        native(uc,0x1000,0x9ac13002)
        assert uc.reg_read(p.X[2])==expected
p.PACGA_KEY=original_key
timings = {}
for name, fn in [('python', p.execute_pacga), ('native', native)]:
    started = time.perf_counter()
    for _ in range(100000): fn(uc, 0x1000, 0x9ac13000)
    timings[name] = time.perf_counter() - started
print(json.dumps(dict(equal_cases=10000, alternating_key_cases=1024, calls=100000, seconds=timings, speedup=timings['python']/timings['native'])))
