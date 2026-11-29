import os
import sys
import pytest
from pathlib import Path

# Add the wsl directory to sys.path so we can import the shim
sys.path.append(str(Path(__file__).resolve().parents[1]))

from nsuserdefaults_shim import NSUserDefaultsShim

def test_standard_defaults():
    # Setup test fixture dir - use absolute path
    fixture_dir = Path(__file__).resolve().parents[1] / "fixtures" / "preferences"
    print(f"DEBUG: fixture_dir: {fixture_dir}", file=sys.stderr)
    shim = NSUserDefaultsShim(fixture_dir)
    
    assert shim.boolForKey("IDEAutoSaveEnabled") == True
    assert shim.objectForKey("AppleInterfaceStyle") == "Dark"

if __name__ == "__main__":
    # Simulate environment for tests
    os.environ["LUMENWING_PREFS_DIR"] = "wsl/fixtures/preferences"
    pytest.main([__file__])
