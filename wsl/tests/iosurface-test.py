import sys
from pathlib import Path
sys.path.append(str(Path(__file__).resolve().parents[1]))
from iosurface.iosurface_shim import IOSurfaceCreate, IOSurfaceLock, IOSurfaceUnlock

def test_iosurface_lifecycle():
    props = {'Width': 100, 'Height': 100, 'PixelFormat': 'RGBA'}
    surf_id = IOSurfaceCreate(props)
    assert surf_id > 0
    
    status = IOSurfaceLock(surf_id, 0)
    assert status == 0
    
    status = IOSurfaceUnlock(surf_id, 0)
    assert status == 0

if __name__ == "__main__":
    import pytest
    pytest.main([__file__])
