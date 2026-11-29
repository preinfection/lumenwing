import os, sys
from pathlib import Path
import plistlib

class NSUserDefaultsShim:
    def __init__(self, plist_dir):
        self.plist_dir = Path(plist_dir)
        self.defaults = {}
        self.domains = {}

    def _load_domain(self, domain):
        path = self.plist_dir / f"{domain}.plist"
        if path.exists():
            with path.open('rb') as f:
                return plistlib.load(f)
        return {}

    def objectForKey(self, key):
        # Simplified: Check standard domain first
        standard = self._load_domain("standard")
        return standard.get(key)

    def boolForKey(self, key):
        val = self.objectForKey(key)
        return bool(val) if val is not None else False

    def synchronize(self):
        # Stub: NSUserDefaults relies on synchronize to persist
        return True

# Singleton-like standard user defaults
standard_defaults = NSUserDefaultsShim(Path(os.environ.get("LUMENWING_PREFS_DIR", "wsl/fixtures/preferences")))
