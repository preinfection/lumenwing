import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))

from ide_shim.IDEKit import IDEApplicationController, IDEEditorArea, IDEWorkspaceWindowController

def test_ide_kit():
    app = IDEApplicationController.sharedInstance()
    assert app is not None
    assert app.run() == 0

    area = IDEEditorArea()
    assert area.currentEditor() == "StubbedEditor"

    controller = IDEWorkspaceWindowController("StubWorkspace")
    assert controller.window() == "StubbedWindow"
    assert controller.editorArea() is not None
    print("IDEKit tests passed")

if __name__ == "__main__":
    import pytest
    pytest.main([__file__])
