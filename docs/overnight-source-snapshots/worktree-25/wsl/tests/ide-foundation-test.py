from ide_shim.IDEFoundation import IDEWorkspace, IDEFileReference

def test_ide_foundation():
    ws = IDEWorkspace()
    assert ws is not None
    fr = IDEFileReference("/path/to/file")
    assert fr.path == "/path/to/file"

if __name__ == "__main__":
    import pytest
    pytest.main([__file__])
