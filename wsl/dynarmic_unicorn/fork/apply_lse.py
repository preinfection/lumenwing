"""Wires macrun_lse.cpp into the Dynarmic fork: decoder entries (with the size bit the upstream patterns ignore),
visitor signatures, and the CMake source list. Idempotent. Run with the fork root as cwd."""
import re, shutil, os
src = 'src/dynarmic/'
here = os.path.dirname(os.path.abspath(__file__))
shutil.copy(os.path.join(here, 'macrun_lse.cpp'), src + 'frontend/A64/translate/impl/macrun_lse.cpp')

inc = src + 'frontend/A64/decoder/a64.inc'
s = open(inc).read()
names = ['CASP', 'CASB', 'CASH', 'CAS', 'PACGA', 'LDAPRB', 'LDAPRH', 'LDAPR']
for op in ('LDADD', 'LDCLR', 'LDEOR', 'LDSET', 'LDSMAX', 'LDSMIN', 'LDUMAX', 'LDUMIN', 'SWP'):
    names += [op + 'B', op + 'H', op]
for n in names:
    m = re.search(r'^//INST\(' + n + r',(\s*)"([^"]*)",(\s*)"([^"]+)"\)(.*)$', s, re.M)
    if not m:
        assert re.search(r'^INST\(' + n + r',', s, re.M), n
        continue
    pattern = m.group(4)
    if n in ('LDADD', 'LDCLR', 'LDEOR', 'LDSET', 'LDSMAX', 'LDSMIN', 'LDUMAX', 'LDUMIN', 'SWP', 'LDAPR'):
        assert pattern.startswith('1-'), (n, pattern)
        pattern = '1z' + pattern[2:]
    s = s[:m.start()] + f'INST({n},{m.group(1)}"{m.group(2)}",{m.group(3)}"{pattern}"){m.group(5)}' + s[m.end():]
open(inc, 'w').write(s)

h = src + 'frontend/A64/translate/impl/impl.h'
t = open(h).read()
for op in ('LDADD', 'LDCLR', 'LDEOR', 'LDSET', 'LDSMAX', 'LDSMIN', 'LDUMAX', 'LDUMIN', 'SWP'):
    t = t.replace(f'    bool {op}(bool A, bool R, Reg Rs, Reg Rn, Reg Rt);', f'    bool {op}(bool sz, bool A, bool R, Reg Rs, Reg Rn, Reg Rt);')
t = t.replace('    bool LDAPR(Reg Rn, Reg Rt);', '    bool LDAPR(bool sz, Reg Rn, Reg Rt);')
open(h, 'w').write(t)

cm = src + 'CMakeLists.txt'
c = open(cm).read()
if 'macrun_lse.cpp' not in c:
    c = c.replace('        frontend/A64/translate/impl/load_store_exclusive.cpp\n',
                  '        frontend/A64/translate/impl/load_store_exclusive.cpp\n        frontend/A64/translate/impl/macrun_lse.cpp\n', 1)
    open(cm, 'w').write(c)
print('wired', len(names), 'decoder entries')
