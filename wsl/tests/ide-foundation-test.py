import sys
from pathlib import Path
# Add wsl directory to path
sys.path.append(str(Path(__file__).resolve().parents[1]))

from ide_shim.IDEFoundation import IDEWorkspace, IDEWorkspaceDocument, IDEIndex, IDEFileReference

def test_ide_foundation():
    ws = IDEWorkspace("/path/to/ws")
    assert ws.path == "/path/to/ws"
    assert ws.index() == "StubbedIndex"

    doc = IDEWorkspaceDocument("file:///path/to/doc")
    assert doc.isDirty() == False

    idx = IDEIndex()
    assert idx.query("test") == []

    fr = IDEFileReference("/path/to/file")
    assert fr.isGroup() == False
    print("IDEFoundation tests passed")

if __name__ == "__main__":
    import pytest
    pytest.main([__file__])
