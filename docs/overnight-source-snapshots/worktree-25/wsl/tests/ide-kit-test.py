from ide_shim.IDEKit import IDEApplicationController, IDEEditorArea

def test_ide_kit():
    app = IDEApplicationController()
    assert app is not None
    area = IDEEditorArea()
    assert area is not None

if __name__ == "__main__":
    import pytest
    pytest.main([__file__])
