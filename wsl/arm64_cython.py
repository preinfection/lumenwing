"""Opt-in compiled kernel modules: LUMENWING_CYTHON_DIR names a folder from cython_build/build.sh. An import hook maps exactly
the manifest's modules to their compiled copies, whatever sys.path says, but only when every module's source still
matches the hash it was compiled from; otherwise nothing changes (and a note goes to stderr), so a stale build can
never stand in for edited code. Call activate() before the kernel modules are imported (arm64-experiment.py does;
cython_build/site/sitecustomize.py does it for test processes)."""
import hashlib, importlib.machinery, importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))


class _CompiledFinder:
    def __init__(self, folder, names):
        self.folder = folder; self.names = names
        self.suffix = importlib.machinery.EXTENSION_SUFFIXES[0]

    def find_spec(self, name, path=None, target=None):
        if name not in self.names: return None
        location = os.path.join(self.folder, name + self.suffix)
        loader = importlib.machinery.ExtensionFileLoader(name, location)
        return importlib.util.spec_from_file_location(name, location, loader=loader)


def source_dir():
    """The kernel's source folder (wsl/). A compiled module's __file__ is its .so in the build folder, so modules that open sibling
    files (xcode-audit.py, arm64-experiment.py, native_trie/) ask here. Measured 2026-12-06: arm64_dyld compiled looked for
    xcode-audit.py next to its .so and every run stopped at start."""
    return os.environ.get('LUMENWING_SOURCE_DIR') or HERE


def activate():
    os.environ.setdefault('LUMENWING_SOURCE_DIR', HERE) # children (forks, spawned runners) inherit it
    if os.environ.get('LUMENWING_DEBUGGER')=='1':return False # Timers must use this run's shared clock.
    folder = os.environ.get('LUMENWING_CYTHON_DIR')
    if not folder or any(isinstance(f, _CompiledFinder) for f in sys.meta_path): return False
    try: manifest = json.load(open(os.path.join(folder, 'manifest.json')))
    except (OSError, ValueError) as error:
        print(f'macrun: LUMENWING_CYTHON_DIR unusable ({error}); running plain Python', file=sys.stderr); return False
    stale = [m for m, digest in manifest.items()
             if hashlib.sha256(open(os.path.join(HERE, m + '.py'), 'rb').read()).hexdigest() != digest]
    if stale:  # only the edited modules fall back to their source; the rest stay compiled
        print(f'macrun: compiled copies are stale for {", ".join(stale)}; those run as plain Python', file=sys.stderr)
    already = [m for m in manifest if m in sys.modules]
    if already:
        print(f'macrun: {", ".join(already)} imported before activation; running plain Python', file=sys.stderr); return False
    usable = frozenset(m for m in manifest if m not in stale)
    if not usable: return False
    sys.meta_path.insert(0, _CompiledFinder(folder, usable))
    return True
