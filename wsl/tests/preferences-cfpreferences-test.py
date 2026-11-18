import os
import sys
import pytest
from pathlib import Path

# Add the wsl directory to sys.path
sys.path.append(str(Path(__file__).resolve().parents[1]))

from cfpreferences_shim import CFPreferencesCopyValue

def test_cfpreferences_copy():
    # Setup standard_defaults via import or fixture
    val = CFPreferencesCopyValue("IDEAutoSaveEnabled", None, None, None)
    assert val == True

if __name__ == "__main__":
    pytest.main([__file__])
