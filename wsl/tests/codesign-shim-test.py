import pytest
import subprocess
from pathlib import Path

def test_codesign_shim():
    shim = Path("wsl/codesign_shim/codesign")
    assert shim.exists()
    # Simple mock invocation check (won't run in Windows)
    result = subprocess.run(["bash", str(shim), "--verify", "test.app"], capture_output=True, text=True)
    assert result.returncode == 0
