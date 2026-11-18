# libobjc Additions for Darling

This directory contains implementations of missing symbols required by Xcode 27.2:
- `__class_setCustomDeallocInitiation`
- `_objc_claimAutoreleasedReturnValue`
- `_objc_enumerateClasses`

## Build
Run `make` to produce `libobjc_additions.so`.

## Integration
To integrate this into the main build:
Ensure the built `libobjc_additions.so` is loaded into the process space,
or symbols are correctly redirected/preloaded via `LD_PRELOAD` or similar
mechanisms used by the Darling loader for additions.
