"""Import-time initializer for native x86-64 runtime thunks."""
from __future__ import annotations
import arm64_swift_shim
import coredevice_shim

arm64_swift_shim.register_swift_thunks()
coredevice_shim.register_coredevice_thunks()
