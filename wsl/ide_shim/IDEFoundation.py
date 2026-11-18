"""IDEFoundation shim."""

class IDEWorkspace:
    def __init__(self, path):
        self.path = path
        print(f"IDEWorkspace: init {path}")
    
    def index(self):
        print("IDEWorkspace: index called")
        return "StubbedIndex"

    def fileReferences(self):
        print("IDEWorkspace: fileReferences called")
        return []

class IDEWorkspaceDocument:
    def __init__(self, url):
        self.url = url
        print(f"IDEWorkspaceDocument: init {url}")

    def isDirty(self):
        print("IDEWorkspaceDocument: isDirty called")
        return False

class IDEIndex:
    def __init__(self):
        print("IDEIndex: init")

    def query(self, query):
        print(f"IDEIndex: query {query}")
        return []

class IDEFileReference:
    def __init__(self, path):
        self.path = path
        print(f"IDEFileReference: init {path}")

    def isGroup(self):
        print("IDEFileReference: isGroup called")
        return False
