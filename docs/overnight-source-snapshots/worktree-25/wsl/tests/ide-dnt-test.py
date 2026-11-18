from ide_shim.DNTDocumentationSupport import DNTDocumentationSupport

def test_dnt_support():
    dnt = DNTDocumentationSupport()
    assert dnt is not None

if __name__ == "__main__":
    import pytest
    pytest.main([__file__])
