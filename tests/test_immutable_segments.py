"""Regression tests for dyld segment lookup outside the shared cache."""
import random
from types import SimpleNamespace as Obj
import unittest
from arm64_cache_bridge import CacheBridge


def missing(address):
    raise ValueError(address)


def query(bridge, address, length):
    return CacheBridge.dyld_api(bridge, '__dyld_is_memory_immutable', address, length, 0, {})


def original(images, address, length):
    for image in images:
        for vm, size, _, _, prot in getattr(image, 'segments', ()):
            start = vm + getattr(image, 'slide', 0)
            if start <= address and address + length <= start + size:
                return int(not prot & 2)
    return 0


class ImmutableTests(unittest.TestCase):
    def setUp(self):
        self.images = []
        self.bridge = CacheBridge.__new__(CacheBridge)
        self.bridge.loader = Obj(images=self.images)
        self.bridge.cache = Obj(mapping=missing)

    def test_first_covering_segment_in_loader_order(self):
        self.images.extend([Obj(segments=[(2, 2, 0, 0, 3)]),
                            Obj(segments=[(0, 12, 0, 0, 1)])])
        self.assertEqual(query(self.bridge, 3, 1), 0)
        self.assertEqual(query(self.bridge, 4, 0), 0)
        self.assertEqual(query(self.bridge, 3, 2), 1)
        self.assertEqual(query(self.bridge, 9, 4), 0)

    def test_new_images_and_new_loader(self):
        self.assertEqual(query(self.bridge, 10, 1), 0)
        self.images.append(Obj(segments=[(4, 7, 0, 0, 1)], slide=5))
        self.assertEqual(query(self.bridge, 10, 1), 1)
        self.bridge.loader = Obj(images=[Obj()])
        self.assertEqual(query(self.bridge, 10, 1), 0)

    def test_shared_cache_precedes_segments(self):
        self.images.append(Obj(segments=[(0, 100, 0, 0, 1)]))
        self.bridge.cache.mapping = lambda address: Obj(address=4, size=8, protection=3)
        self.assertEqual(query(self.bridge, 5, 1), 0)
        self.assertEqual(query(self.bridge, 5, 10), 0)

    def test_randomized_against_linear_scan(self):
        rng = random.Random(15822)
        for i in range(80):
            segments = [(rng.randrange(5000), rng.randrange(200), 0, 0, rng.randrange(8))
                        for _ in range(rng.randrange(5))]
            self.images.append(Obj(slide=rng.randrange(-64, 64), segments=segments))
            for _ in range(150):
                a, length = rng.randrange(5100), rng.randrange(250)
                self.assertEqual(query(self.bridge, a, length), original(self.images, a, length))


if __name__ == '__main__':
    unittest.main()
