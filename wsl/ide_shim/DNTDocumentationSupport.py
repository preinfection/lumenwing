"""DNTDocumentationSupport shim."""

class DNTDocumentationSupport:
    def __init__(self):
        print("DNTDocumentationSupport: init")
    
    def loadDocumentation(self, path):
        print(f"DNTDocumentationSupport: loadDocumentation {path}")
        return True
