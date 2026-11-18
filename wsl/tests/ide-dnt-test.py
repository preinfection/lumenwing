import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))

from ide_shim.DNTDocumentationSupport import DNTDocumentationSupport

def test_dnt_support():
    dnt = DNTDocumentationSupport()
    assert dnt.loadDocumentation("/path/to/docs") == True
    print("DNTDocumentationSupport tests passed")

if __name__ == "__main__":
    import pytest
    pytest.main([__file__])
