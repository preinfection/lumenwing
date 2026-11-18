# `SoftLinking.framework` Gap Additions (`wsl/gap-stubs/SoftLinking`)

Substantive runtime loader implementation for `/System/Library/PrivateFrameworks/SoftLinking.framework/Versions/A/SoftLinking`:

- `_sl_dlopen` (`__sl_dlopen` in Mach-O; supports both Apple's `const char **` descriptor slot ABI and direct `const char *` paths)
- `_sl_dlopen_audited`, `_sl_dlsym` (with automatic Mach-O leading-`_` fallback), `_sl_dlclose`, `_sl_dlerror`, `_sl_is_library_loaded`, `_sl_register_library_override`, `_sl_cache_hit_count`

## Build & Verify

```bash
make -C wsl/gap-stubs/SoftLinking test
```

## Integration Notes

Build as `/System/Library/PrivateFrameworks/SoftLinking.framework/Versions/A/SoftLinking` in `wsl/darling-additions/SoftLinking`.
