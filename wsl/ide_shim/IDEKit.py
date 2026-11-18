"""IDEKit shim."""

class IDEApplicationController:
    def __init__(self):
        print("IDEApplicationController: init")
    
    @staticmethod
    def sharedInstance():
        print("IDEApplicationController: sharedInstance called")
        return IDEApplicationController()

    def run(self):
        print("IDEApplicationController: run called")
        return 0

class IDEEditorArea:
    def __init__(self):
        print("IDEEditorArea: init")
    
    def currentEditor(self):
        print("IDEEditorArea: currentEditor called")
        return "StubbedEditor"

class IDEWorkspaceWindowController:
    def __init__(self, workspace):
        self.workspace = workspace
        print(f"IDEWorkspaceWindowController: init {workspace}")
    
    def window(self):
        print("IDEWorkspaceWindowController: window called")
        return "StubbedWindow"

    def editorArea(self):
        print("IDEWorkspaceWindowController: editorArea called")
        return IDEEditorArea()
