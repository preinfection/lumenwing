"""Import-time initializer for native x86-64 Objective-C runtime thunks.

Importing this module activates `arm64_objc_thunks` and registers its dyld
symbol-binding hooks with `arm64_dyld` without modifying `wsl/arm64_dyld.py`.
"""
from __future__ import annotations

import arm64_swift_shim
import security_framework_shim
import arm64_objc_thunks

arm64_objc_thunks.register_dyld_hooks()
arm64_objc_thunks.set_enabled(True)

__all__ = ["arm64_objc_thunks"]
