"""Independent slot-array oracle vs real ProcessSupport, including apply on success."""
import argparse
import collections
import os
from pathlib import Path
import posixpath
import random
import tempfile
from unittest.mock import patch

from support import assign, cleanup, fixture, fd_count
import arm64_spawn_actions as production

LIMIT = 12


def reference(start, base, initial, flags, actions, default, fork):
    dirs = {'/', base, base+'/child', '/b', '/b/deep'}
    regular = {base+'/f', base+'/child/x', '/b/data', '/b/deep/y'}
    slots = [None]*LIMIT
    for i, label in initial.items():
        if not (fork and label == 'fork'):
            slots[i] = label
    slots[1:3] = ['capture', 'capture']
    flags = {i for i in flags if slots[i]}
    named = [False]*LIMIT
    cwd = start
    for serial, (op, *args) in enumerate(actions):
        if op != 'chdir':
            dest = args[1] if op in ('fileport_dup2', 'dup2') else args[0]
            if op == 'fileport_dup2':
                if args[0] != 21:
                    return 22
                value = 'alias'
            elif op != 'open':
                src = args[0]
                if src not in range(LIMIT) or slots[src] is None:
                    return 9
                value = slots[src]
                if value == 'guard':
                    return 1
            if dest not in range(LIMIT):
                return 9
            if op == 'dup2' and value == 'capture' and dest != src:
                return 45
            if slots[dest] == 'guard':
                return 1
        if op in ('open', 'chdir'):
            name = args[op == 'open']
            if not name:
                return 2
            where = posixpath.normpath(posixpath.join(cwd, name))
            if where not in dirs | regular:
                return 2
            if op == 'chdir':
                if where not in dirs:
                    return 20
                cwd = where
                continue
            value = (serial, where)
        if op == 'close':
            value = None
        slots[dest] = value
        named[dest] = value is not None
        flags.discard(dest)
    if None in slots[1:3] or (0 in initial and slots[0] is None):
        return 45
    result = {i: v for i, v in enumerate(slots)
              if v not in (None, 'capture') and (not default or named[i])}
    return cwd, normalize(result), flags.intersection(result)


def normalize(labels):
    # Preserve identity and open paths independently of object IDs.
    first = {}
    return {i: (first.setdefault(v, i), v[1] if isinstance(v, tuple) else v)
            for i, v in sorted(labels.items())}


def setup(p, root, index):
    k = p.kernel
    cleanup(k)
    p.cloexec.clear()
    base = '/a'
    p.working_directory = '/a'
    if (root/'alt').exists():
        (root/'alt').rename(root/'a')
    if index % 11 == 0:
        assign(k, '/b', False)
        assign(k, '/a', True)
        k.current = k.threads[2]
        assign(k, '/b/deep', True)
        k.current = k.threads[1]
    if index % 77 == 0:
        (root/'a').rename(root/'alt')
        base = '/alt'
    initial = {0: 'stdin', 3: 'alias', 4: 'alias', 5: 'guard', 6: 'fork'}
    if index % 9 == 0:
        initial.update({i: str(i) for i in range(7, LIMIT)})
    entries = {v: dict(label=v, handle=None, position=17) for v in initial.values()}
    entries['guard']['guard'] = (7, 1)
    entries['fork']['clofork'] = True
    k.files.update({i: entries[v] for i, v in initial.items()})
    k.ports = {21: dict(kind='fileport', urefs=1, entry=entries['alias'])}
    p.cloexec.update({3, 6})
    return base, initial


def compare(p, root, index, actions):
    base, initial = setup(p, root, index)
    k = p.kernel
    default, fork = bool(index & 1), bool(index & 2)
    expected = reference(base, base, initial, {3, 6}, actions, default, fork)
    before = {n: (id(e), dict(e)) for n, e in k.files.items()}
    errno = p.check_file_actions(actions, default, forked=fork)
    assert before == {n: (id(e), e) for n, e in k.files.items()}
    assert k.working_directory == base and p.cloexec == {3, 6}
    if errno:
        assert expected == errno, (expected, errno)
    else:
        assert not isinstance(expected, int), (expected, errno)
        p.apply_file_actions(actions, default, forked=fork)
        labels = {n: e['label'] if 'label' in e else (id(e), e['path']) for n, e in k.files.items()}
        actual = k.working_directory, normalize(labels), p.cloexec
        assert expected == actual, (expected, actual)
    return errno


def generate(rng):
    paths = ('', 'f', 'child', 'child/x', '../child', 'x', 'deep', 'data',
             '/b', '/b/data', '/a', '/a/child', 'missing', '.', 'y', '/b/deep')
    def fd():
        return rng.choice((0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, -1))
    if rng.randrange(4) == 0:
        # Longer successful chains exercise the execution interpreter too.
        first, second = rng.sample(range(7, 12), 2)
        return [('chdir', 'child'), ('open', first, 'x', 0, 0),
                ('dup2', first, second), ('close', first), ('dup2', second, second),
                ('chdir', '/b'), ('chdir', 'deep'), ('fileport_dup2', 21, first),
                ('inherit', rng.choice((first, second)))]
    out = []
    for _ in range(rng.randrange(1, 11)):
        kind = rng.choice(('open', 'dup2', 'chdir', 'inherit', 'close', 'fileport_dup2'))
        if kind == 'open':
            a = (kind, fd(), rng.choice(paths), 0, 0)
        elif kind == 'dup2':
            a = (kind, fd(), fd())
        elif kind == 'fileport_dup2':
            a = (kind, rng.choice((21, 21, 22)), fd())
        elif kind == 'chdir':
            a = (kind, rng.choice(paths))
        else:
            a = (kind, fd())
        out.append(a)
    return out


def shrink(case, fails):
    """Delete actions until no single deletion preserves the mismatch."""
    while True:
        for i in range(len(case)):
            smaller = case[:i]+case[i+1:]
            if fails(smaller):
                case = smaller
                break
        else:
            return case


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int, default=173091)
    parser.add_argument('--count', type=int, default=50000)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    outcomes = collections.Counter()
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        p = fixture(root)
        baseline = fd_count()
        original = production._path
        def fails(seq):
            try:
                compare(p, root, index, seq)
            except Exception:
                return True
            return False
        try:
            index = 1
            with patch.object(production, '_path', lambda k, cwd, *a: original(k, k.working_directory, *a)):
                bad = [('inherit', 3), ('chdir', 'child'), ('open', 9, 'x', 0, 0)]
                assert fails(bad) and shrink(bad, fails) == bad[1:]
            for index in range(args.count):
                actions = generate(rng)
                try:
                    outcomes[compare(p, root, index, actions)] += 1
                except Exception:
                    print('failure seed', args.seed, 'index', index, 'minimal actions', shrink(actions, fails))
                    raise
        finally:
            cleanup(p.kernel)
        assert fd_count() == baseline
    print('PASS seed', args.seed, 'sequences', args.count, 'errno counts', dict(sorted(outcomes.items())),
          'FD delta 0, wrong-cwd mutant rejected and minimized')


if __name__ == '__main__':
    main()
