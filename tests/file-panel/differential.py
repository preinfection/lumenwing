"""Seeded operations against an independent in-memory union of real fixture trees."""
import argparse
from collections import Counter
from dataclasses import dataclass
import os
from pathlib import Path
import random
import struct
import tempfile
from unittest.mock import patch

from host import harness
from wire import decode

Host = harness()
MASK = 0x8e00000d  # returned, name, fsid, type, fileid, parentid, fullpath


@dataclass(frozen=True)
class Node:
    kind: int
    dev: int
    ino: int
    target: str = ''


class World:
    """Record inodes at mutation time only. No kernel path or ID helpers."""
    def __init__(self, root, rng):
        self.roots = [root / str(i) for i in range(3)]
        self.layers = [{} for _ in self.roots]
        for i in range(3):
            for path in ('/', '/work', '/alt', '/work/group'):
                self.put(i, path, 2)
            for j in rng.sample(range(15), 6):
                self.put(i, '/work/group/n'+str(j), 1)
        self.put(2, '/work/leaf', 1)
        self.put(1, '/work/café-中', 1)
        self.put(2, '/alt/base', 1)
        self.put(0, '/work/absolute', 5, '/alt/base')
        self.put(1, '/work/relative', 5, '../alt')
        self.put(0, '/work/loop', 5, 'loop')
        self.cwd = '/work'
        self.k = Host(self.roots)

    def disk(self, i, name):
        return self.roots[i] / name.lstrip('/')

    def put(self, i, name, kind, target=''):
        host = self.disk(i, name)
        if kind == 2:
            host.mkdir()
        elif kind == 5:
            host.symlink_to(target)
        elif target:
            os.link(self.disk(i, target), host)
        else:
            host.write_bytes(b'x')
        meta = host.lstat()
        self.layers[i][name] = Node(kind, meta.st_dev, meta.st_ino, target)

    def move(self, i, old, new):
        self.disk(i, old).rename(self.disk(i, new))
        layer = self.layers[i]
        for path in list(layer):
            if path == old or path.startswith(old+'/'):
                layer[new+path[len(old):]] = layer.pop(path)

    def node(self, name):
        return next((layer[name] for layer in self.layers if name in layer), None)

    def walk(self, text, nofollow):
        if not text or '\0' in text:
            return 2
        stack = [] if text.startswith('/') else self.cwd.strip('/').split('/')
        if stack == ['']:
            stack.clear()
        pending = text.split('/')
        links = 0
        while pending:
            part = pending.pop(0)
            if part in ('', '.'):
                continue
            if part == '..':
                if stack:
                    stack.pop()
                continue
            node = self.node('/'+'/'.join(stack+[part]))
            if not node:
                return 2
            if node.kind == 5 and (pending or not nofollow):
                links += 1
                if links > 32:
                    return 62
                if node.target.startswith('/'):
                    stack.clear()
                pending = node.target.split('/')+pending
            elif pending and node.kind != 2:
                return 20
            else:
                stack.append(part)
        path = '/'+'/'.join(stack)
        parent = self.node('/'+'/'.join(stack[:-1])).ino if stack else 1
        return path, self.node(path), parent

    def change(self, rng):
        kind = rng.randrange(10)
        i = rng.randrange(3)
        if kind == 0:
            self.cwd = self.k.process_support.working_directory = rng.choice(('/', '/work', '/alt'))
            return 'cwd', '.'
        if kind == 1:
            a, b = '/work/group', '/work/moved'
            if a not in self.layers[i]:
                a, b = b, a
            self.move(i, a, b)
            return 'rename_dir', b+'/n'+str(rng.randrange(15))
        if kind >= 6:
            return 'lookup', rng.choice(('', 'leaf', '.', '..', '../work/leaf', '/work/leaf',
                '/work/absolute', 'absolute', '/work/relative/base', '/work/café-中',
                '/work/loop', '/work/absent/../leaf', 'leaf/', 'leaf/../leaf', '/work/./../',
                '/alt/base', '/work/relative/..', '/work/'+'q'*270, 'bad\0name'))
        name = '/work/'+rng.choice(('leaf', 'temp', 'alias', 'café-中', 'copy'))
        if name in self.layers[i]:
            dest = '/work/other'
            if kind == 2 and dest not in self.layers[i]:
                self.move(i, name, dest)
                return 'rename_file', dest
            self.disk(i, name).unlink()
            del self.layers[i][name]
            if kind != 3:
                return 'delete', name
        if kind == 4:
            self.put(i, name, 5, rng.choice(('leaf', 'relative/base', '/alt/base', 'missing')))
            return 'symlink', name
        if kind == 5:
            if '/work/other' in self.layers[i]:
                self.disk(i, '/work/other').unlink()
                del self.layers[i]['/work/other']
            self.put(i, name, 1, '/alt/base' if i == 2 else '')
            return ('hardlink' if i == 2 else 'overlay'), name
        self.put(i, name, 1)
        return 'create_or_reuse', name

    def check(self, name, options, cap):
        expected = self.walk(name, options & 1)
        data = self.k.ask(name, MASK, options=options, cap=cap)
        if isinstance(expected, int):
            # Overlong Linux components yield ENOENT through the view's exists check.
            assert self.k.error == expected, (self.k.error, expected)
            return expected
        path, node, parent = expected
        if cap < 4:
            assert self.k.error == 34
            return 34
        assert not self.k.error, self.k.error
        # Construct this one request independently, including truncated replies.
        leaf = (path.rsplit('/', 1)[-1] or '/').encode()+b'\0'
        full = path.encode()+b'\0'
        pad = lambda raw: raw+b'\0'*(-len(raw) % 4)
        length = 68+len(pad(leaf))+len(pad(full))
        wire = struct.pack('<I5IiI3IQQiI', length if options & 4 else min(length, cap),
                           MASK, 0, 0, 0, 0, 44, len(leaf), node.dev & 0x7fffffff, 0,
                           node.kind, node.ino, parent, 8+len(pad(leaf)), len(full))
        wire += pad(leaf)+pad(full)
        assert data == wire[:cap], (path, len(data), len(wire))
        if cap >= length:
            row = decode(data, (MASK, 0, 0, 0, 0), node.kind == 2, options)
            assert row['parent'] == parent and row['path'] == path and row['id'] == node.ino
        return 0


def mutant(world):
    # Model a packer writing absolute string offsets instead of self-relative deltas.
    def rejected(bits):
        mask = sum(bits)
        raw = bytearray(world.k.ask('/work/leaf', mask))
        if 1 in bits:
            base = 4 + (20 if mask & 0x80000000 else 0)
            delta = struct.unpack_from('<i', raw, base)[0]
            struct.pack_into('<i', raw, base, delta+base)
        try:
            decode(raw, (mask, 0, 0, 0, 0), False)
        except AssertionError:
            return True
        return False
    bits = [1 << i for i in range(32) if MASK & (1 << i)]
    assert rejected(bits)
    for bit in bits[:]:
        smaller = [x for x in bits if x != bit]
        if rejected(smaller):
            bits = smaller
    assert bits == [1] and rejected(bits) and not rejected([])
    print('Detected absolute-reference mutant. Minimal request NAME alone, bit 1.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int, default=761203)
    parser.add_argument('--count', type=int, default=50000)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    operations, outcomes = Counter(), Counter()
    start = len(os.listdir('/proc/self/fd'))
    with patch.dict(os.environ, {}, clear=True), tempfile.TemporaryDirectory() as tmp:
        world = World(Path(tmp), rng)
        try:
            mutant(world)
            for trial in range(args.count):
                op, query = world.change(rng)
                operations[op] += 1
                options = rng.choice((0, 1, 4, 5))
                cap = rng.choice((0, 3, 4, 31, 68, 77, 91, 128, 512, 512, 512, 512))
                try:
                    outcomes[world.check(query, options, cap)] += 1
                except Exception:
                    print('Replay first failure with --seed', args.seed, '--count', trial+1, op,
                          repr(query), options, cap)
                    raise
        finally:
            world.k.close()
    assert len(os.listdir('/proc/self/fd')) == start
    print('PASS', args.count, 'operations, seed', args.seed, 'FD delta 0')
    print(dict(operations), dict(outcomes))


if __name__ == '__main__':
    main()
