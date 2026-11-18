"""Register native runtime compatibility thunks."""
from __future__ import annotations

import arm64_objc_thunks
import arm64_swift_shim
import security_framework_shim
import coredevice_shim

arm64_objc_thunks.register_dyld_hooks()
arm64_objc_thunks.set_enabled(True)
arm64_swift_shim.register_swift_thunks()
coredevice_shim.register_coredevice_thunks()
