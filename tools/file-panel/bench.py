"""Warm filesystem timings. No CPU engine, no generation handles, no tracing."""
import argparse
import gc
import importlib.util
import math
import os
from pathlib import Path
import statistics
import struct
import sys
import tempfile
import time
import tracemalloc
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'tests/file-panel'))
from host import harness


def identities(root):
    key = 'arm64_file_identity'
    spec = importlib.util.spec_from_file_location(key, root/'wsl'/(key+'.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return patch.dict(sys.modules, {key: module})


def fixture(base):
    roots = [base/str(i) for i in range(3)]
    for root in roots:
        (root/'work').mkdir(parents=True)
        (root/'many').mkdir()
    deep = 'work/'+'d/'*8+'leaf'
    (roots[0]/deep).parent.mkdir(parents=True)
    (roots[0]/deep).touch()
    (roots[0]/'work/near').touch()
    (roots[0]/'work/s').symlink_to('near')
    (roots[2]/'work/lower').touch()
    for n in range(1000):
        (roots[n % 3]/'many'/str(n)).touch()
    return roots, [('root', '/'), ('deep', '/'+deep), ('parent', '/work/near'),
                   ('link', '/work/s'), ('overlays', '/work/lower'), ('bulk', '/many')]


def fds():
    return len(os.listdir('/proc/self/fd'))


def measure(cls, roots, case, path, n):
    base = fds()
    k = cls(roots)
    try:
        mask = 0x8600000d
        if case == 'bulk':
            entry = k.entry(path, hold=False)
            def operation():
                entry['position'] = 0
                for key in ('children', 'names', 'listing_path'):
                    entry.pop(key, None)
                k.ask(common=mask, number=461, cap=128000)
                assert k.value == 1000
        elif case == 'root':
            def operation():
                assert len(k.ask('/', 0x86079e0d, directory=4)) == 148
        else:
            def operation():
                assert k.ask(path, mask)
        for _ in range(3):
            operation()
        k.lookups = k.links = 0
        times = []
        for _ in range(n):
            start = time.perf_counter_ns()
            operation()
            times.append(time.perf_counter_ns()-start)
            assert k.error == 0
        lookups, links = k.lookups/n, k.links/n
        gc.collect()
        tracemalloc.start()
        operation()
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    finally:
        k.close()
    return (statistics.median(times)/1000, sorted(times)[math.ceil(.95*n)-1]/1000,
            lookups, links, peak, fds()-base)


def audit(cls, roots, label):
    k = cls(roots)
    try:
        data = k.ask('/work/near', 0x80000000, file=0x800)
        print(label, 'file 0x800 errno', k.error, 'bytes', len(data),
              'returned', hex(struct.unpack_from('<I', data, 16)[0]) if data else 'none')
        attrs = k.ask(volume=0x40000000)
        print(label, 'advertised file mask', hex(struct.unpack_from('<I', attrs, 16)[0]))
        k.entry('/')
        flags = []
        for number in (345, 346, 347, 228):
            reply = k.ask(number=number, volume=0x80024000, cap=2168)
            flags.append(hex(struct.unpack_from('<I', reply, 4 if number == 228 else 64)[0]))
        print(label, 'mount flags 345 346 347 228', *flags)
    finally:
        k.close()


def main():
    args = argparse.ArgumentParser()
    args.add_argument('--original', type=Path, required=True)
    original = args.parse_args().original.resolve()
    versions = [(label, tree, harness(tree)) for label, tree in [('old', original), ('new', ROOT)]]
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True):
        roots, cases = fixture(Path(temp))
        for label, tree, cls in versions:
            with identities(tree):
                audit(cls, roots, label)
        print('case version n median_us p95_us host_path link_at peak_B fd_delta')
        for case, path in cases:
            n = 30 if case == 'bulk' else 400
            for label, tree, cls in versions:
                with identities(tree):
                    result = measure(cls, roots, case, path, n)
                    print(case, label, n, '%.2f %.2f %g %g %d %+d' % result, flush=True)


if __name__ == '__main__':
    main()
