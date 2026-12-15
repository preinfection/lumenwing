"""Loaded dependency reuse preserves proxies, aliases, order and later arrivals."""
from pathlib import Path
import sys
from types import SimpleNamespace as N
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'wsl'))
from arm64_dyld import Loader


class Dependencies(unittest.TestCase):
    def setUp(self):
        self.known=N(path=Path('/canonical/known'),address=0x1000,sections=[],dependencies=[],info={'libraries':[]})
        self.proxies={};self.catalog={'/canonical/known':self.known}
        self.loader=Loader.__new__(Loader);self.loader.bridge=N(library=self.proxies.get)
        self.loader.images=[self.known];self.loader.cached_images={'/canonical/known':self.known}
        self.loader.shared_cache=N(images=self.catalog,active_images=set(),
            canonical=lambda name:'/canonical/known' if name=='/alias/known' else name,
            image=self.catalog.get)
        self.loader.resolve=lambda name,image:None
    def image(self,*paths):
        return N(path=Path('/main'),dependencies=[],info={'libraries':[dict(path=path,weak=True) for path in paths]})
    def test_loaded_images_keep_identity_and_requested_dependency_order(self):
        other=N(path=Path('/canonical/other'),address=0x2000,sections=[],dependencies=[],info={'libraries':[]})
        self.catalog['/canonical/other']=other;self.loader.cached_images['/canonical/other']=other
        image=self.image('/canonical/known','/canonical/other','/canonical/known')
        self.loader.load_each_dependency(image)
        self.assertEqual([id(dep) for dep in image.dependencies],[id(self.known),id(other),id(self.known)])
    def test_explicit_proxy_still_takes_precedence_over_a_loaded_cached_image(self):
        proxy=N(path=Path('/proxy'));self.proxies['/canonical/known']=proxy
        image=self.image('/canonical/known');self.loader.load_each_dependency(image)
        self.assertIs(image.dependencies[0],proxy)
    def test_alias_resolves_to_the_same_loaded_canonical_image(self):
        image=self.image('/alias/known','/canonical/known');self.loader.load_each_dependency(image)
        self.assertTrue(all(dep is self.known for dep in image.dependencies))
    def test_absent_weak_dependency_is_not_cached_and_can_arrive_later(self):
        self.loader.unavailable_weak_libraries=[]
        image=self.image('/new');self.loader.load_each_dependency(image)
        self.assertEqual(image.dependencies,[None])
        new=N(path=Path('/new'),address=0x3000,sections=[],dependencies=[],info={'libraries':[]})
        self.catalog['/new']=new
        later=self.image('/new');self.loader.load_each_dependency(later)
        self.assertIs(later.dependencies[0],new)


if __name__=='__main__':unittest.main()
