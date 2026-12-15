"""The batched parent walk must give the component walk's answer for every path. No guest CPU needed."""
import os
from pathlib import Path
import random
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from host import harness
import arm64_file_metadata as metadata
import arm64_lookup_batch as batch
from arm64_file_identity import object_id

Host = harness()
DEEP = '/work/a/b/c/d/e/f/g/leaf'


def answer(k, path, nofollow, batched):
    with patch.object(metadata, 'BATCH', batched):
        try:
            guest, host, info = metadata.lookup(k, path, nofollow)
            parent = metadata.parent_id(k, guest)
        except OSError as error: return type(error).__name__, error.errno
    return guest, host, info.st_dev, info.st_ino, object_id(host, info, not nofollow), parent


@unittest.skipUnless(sys.platform.startswith('linux') and batch.probe('/') is not None, 'requires openat2')
class Batch(unittest.TestCase):
    def setUp(self):
        self.tree = Path(os.path.realpath(self.enterContext(tempfile.TemporaryDirectory())))
        self.roots = [self.tree / name for name in ('home', 'upper', 'lower')]
        for root in self.roots: (root / 'work').mkdir(parents=True)
        self.k = Host(self.roots); self.addCleanup(self.k.close)

    def put(self, root, path, target=None):
        place = self.roots[root] / path.lstrip('/'); place.parent.mkdir(parents=True, exist_ok=True)
        if target is None: place.write_text(f'{root}{path}')
        else: place.symlink_to(target)
        return place

    def same(self, path):
        for nofollow in (False, True):
            walked = answer(self.k, path, nofollow, False)
            self.assertEqual(answer(self.k, path, nofollow, True), walked, (path, nofollow))
        return walked

    def test_deep_path_uses_one_call_per_root_and_no_component_walk(self):
        leaf = self.put(2, DEEP); self.assertEqual(self.same(DEEP)[1], str(leaf))
        self.k.links = self.k.lookups = 0
        with patch.object(metadata, 'BATCH', True), patch.object(batch, 'probe', wraps=batch.probe) as probes:
            metadata.lookup(self.k, DEEP)
        self.assertEqual((probes.call_count, self.k.links, self.k.lookups), (3, 1, 1))

    def test_upper_layers_shadow_at_every_depth(self):
        self.put(2, DEEP); parts = DEEP.strip('/').split('/')
        for depth in range(2, len(parts)):
            for kind in ('folder', 'file', 'link', 'dangling', 'loop'):
                with self.subTest(depth=depth, kind=kind):
                    place = self.roots[1].joinpath(*parts[:depth]); place.parent.mkdir(parents=True, exist_ok=True)
                    if kind == 'folder': place.mkdir()
                    elif kind == 'file': place.write_text('x')
                    else: place.symlink_to({'link': '/work', 'dangling': '/nowhere', 'loop': place.name}[kind])
                    self.same(DEEP); self.same(DEEP + '/'); self.same(os.path.dirname(DEEP))
                    place.rmdir() if kind == 'folder' else place.unlink()

    def test_changes_between_lookups_are_seen(self):
        self.put(2, DEEP); self.same(DEEP)
        low = self.roots[2] / 'work/a/b'; low.rename(low.with_name('moved'))
        self.assertEqual(self.same(DEEP), ('FileNotFoundError', 2))
        self.same(DEEP.replace('/b/', '/moved/'))
        top = self.put(0, DEEP); self.assertEqual(self.same(DEEP)[1], str(top))  # the writable home wins
        top.unlink(); self.same(DEEP)

    def test_links_lead_where_the_walk_leads(self):
        self.put(2, DEEP); self.put(1, '/work/abs', '/work/a/b/c'); self.put(2, '/work/a/b/up', '../b/c/d')
        self.put(0, '/work/out', str(self.tree)); self.put(2, '/work/a/b/c/last', 'd/e/f/g/leaf')
        for path in ('/work/abs/d/e/f/g/leaf', '/work/a/b/up/e/f/g/leaf', '/work/out/lower/work/a/b/c/d', '/work/a/b/c/last',
                     '/work/a/b/c/d/../d/e/f/g/leaf', '/work/a/./b//c/d/e/.', '/work/a/b/c/d/e/f/g/leaf/', '/work/a/b/c/d/e/f/g/leaf/x/y'):
            self.same(path)

    def test_a_layer_that_is_not_admitted_is_left_to_the_walk(self):
        self.put(1, DEEP); self.put(2, DEEP); self.k.view_allowed = [str(self.roots[0]), str(self.roots[2])]
        self.assertEqual(self.same(DEEP)[1], str(self.roots[2] / DEEP.lstrip('/')))

    def test_bundle_paths_and_the_program_folder(self):
        bundle = self.tree / 'apps/Tool.app'; deep = bundle / 'Contents/Shared/X.framework/Versions/A/file'
        deep.parent.mkdir(parents=True); deep.write_text('x')
        self.k.file_roots = (self.roots, str(bundle)); self.k.view_allowed = [*map(str, self.roots), str(bundle)]
        self.assertEqual(self.same(str(deep))[1], str(deep))
        self.put(1, str(bundle / 'Contents/Shared'), '/work'); self.same(str(deep))
        self.k.main_path = str(bundle / 'Contents/Shared/X.framework/Versions/A/tool'); self.same(str(deep))

    def test_random_overlays(self):
        for seed in range(60):
            rng = random.Random(seed); names = 'abc'; made = []
            for number in range(40):
                path = '/work/' + '/'.join(rng.choice(names) for _ in range(rng.randrange(1, 7)))
                root = self.roots[rng.randrange(3)]; place = root / path.lstrip('/')
                if not (os.path.realpath(place.parent) + '/').startswith(f'{root}/work/'): continue  # never build through a link that leaves
                try:
                    place.parent.mkdir(parents=True, exist_ok=True)
                    kind = rng.random()
                    if kind < .55: place.mkdir()
                    elif kind < .75: place.write_text('x')
                    else: place.symlink_to(rng.choice(('..', 'a', '../b', '/work/a', '/work/b/c', '/gone', '.')))
                    made.append(path)
                except OSError: pass  # the name is taken, or a file or a loop is in the way
            for _ in range(60):
                path = rng.choice(made) + rng.choice(('', '/', '/a', '/a/b/c', '/../a', '/./b/a', '/c/b/a/a'))
                self.same(path)
            for root in self.roots:
                shutil.rmtree(root / 'work'); (root / 'work').mkdir()

    def test_no_openat2_and_no_descriptor_left_open(self):
        self.put(2, DEEP); before = len(os.listdir('/proc/self/fd'))
        for _ in range(20): self.same(DEEP)
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)
        with patch.object(batch, '_missing', True): self.same(DEEP)

    def test_merged_directories_follow_root_aliases_only(self):
        alias = self.tree / 'root-alias'
        alias.symlink_to(self.roots[2])
        self.k.file_roots = ([*self.roots[:2], alias, self.roots[2]], None)
        host = str(self.roots[0] / 'work/d')
        Path(host).mkdir()
        lower = self.roots[2] / 'work/d'
        lower.mkdir()
        (self.roots[1] / 'work/d').symlink_to(lower)
        def compare(path='/work/d'):
            with patch.object(metadata, 'BATCH', False):
                plain = self.k.view_directories(path, host)
            with patch.object(metadata, 'BATCH', True):
                self.assertEqual(self.k.view_directories(path, host), plain)
            return plain
        self.assertEqual(compare(), [host, str(lower)])
        for path in ('/work/./d', '/work/../work/d', '/work//d', '/', '/work/d/'):
            compare(path)
        with patch.object(batch, '_missing', True):
            compare()
        self.k.view_allowed = [str(self.roots[0])]
        self.assertEqual(compare(), [host])
        self.k.view_allowed.append(str(self.roots[2]))
        lower.rmdir()
        self.assertEqual(compare(), [host])
        lower.write_text('not a directory')
        self.assertEqual(compare(), [host])

    def test_merged_directories_probe_each_root_once(self):
        host = str(self.roots[0] / 'work')
        before = len(os.listdir('/proc/self/fd'))
        with patch.object(metadata, 'BATCH', True), patch.object(batch, 'probe', wraps=batch.probe) as calls:
            for _ in range(50):
                self.assertEqual(self.k.view_directories('/work', host), [str(r/'work') for r in self.roots])
                self.assertEqual(self.k.view_directories('/gone', host), [host])
            self.assertEqual(calls.call_count, 300)
        self.assertEqual(len(os.listdir('/proc/self/fd')), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
