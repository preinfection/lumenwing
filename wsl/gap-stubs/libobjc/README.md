# `libobjc.A.dylib` Gap Additions (`wsl/gap-stubs/libobjc`)

Substantive Objective-C runtime implementations for Gap #1 from `c8`'s Xcode 27.2 gap audit (`/usr/lib/libobjc.A.dylib`), covering all 3 missing Xcode-imported symbols plus 9 `objc4` compiler fast-path helpers:

- `_class_setCustomDeallocInitiation` (`__class_setCustomDeallocInitiation` in Mach-O) & `_class_hasCustomDeallocInitiation`
- `objc_claimAutoreleasedReturnValue` (`_objc_claimAutoreleasedReturnValue` in Mach-O), `objc_retainAutoreleaseReturnValue_handoff`, `objc_unsafeClaimAutoreleasedReturnValue_ext`
- `objc_enumerateClasses` (`_objc_enumerateClasses` in Mach-O, matching `objc4`'s 5-parameter `(image, namePrefix, conforming, subclassing, block)` ABI with `namePrefix`, superclass chain, protocol, and `*stop` support) & `objc_enumerateClasses_f`
- `objc_opt_self`, `objc_opt_class`, `objc_opt_isKindOfClass`, `objc_opt_respondsToSelector`, `objc_loadClassref`, `objc_duplicateClass`

## Build & Verify

```bash
make -C wsl/gap-stubs/libobjc test
```

## Integration Notes (for `c3` / `apply-darling-additions.sh`)

Compile `libobjc_additions.m` into Darling's `src/external/objc4/runtime` target (or link as an object into `libobjc.A.dylib`) and include `_class_setCustomDeallocInitiation`, `objc_claimAutoreleasedReturnValue`, and `objc_enumerateClasses` in `libobjc`'s export list.
