# `OSLog.framework` Gap Additions (`wsl/gap-stubs/OSLog`)

Substantive C implementation of `OSLog.framework` and `os_log`/`os_signpost` entrypoints for Xcode 27.2:

- `_OBJC_CLASS_$_OSLogStore` & `_OBJC_CLASS_$_OSLogEntryLog` (+ metaclass symbols)
- `_os_log_create`, `_os_log_type_enabled`, `_os_log_impl`, `_os_log_error_impl`, `_os_log_fault_impl`, `_os_log_debug_impl`, `os_log_set_enabled_mask`
- `os_signpost_id_generate`, `os_signpost_id_make_with_pointer`, `os_signpost_enabled`, `_os_signpost_emit_with_name_impl`
- Circular 256-entry `OSLogStore` / `OSLogEntryLog` inspection API (`OSLogStore_create_local`, `OSLogStore_count`, `OSLogStore_get_entry`, `OSLogEntryLog_get_composed_message`, etc.)

## Build & Verify

```bash
make -C wsl/gap-stubs/OSLog test
```

## Integration Notes

Build as `/System/Library/Frameworks/OSLog.framework/Versions/A/OSLog` (`-Wl,-install_name,/System/Library/Frameworks/OSLog.framework/Versions/A/OSLog`) in `wsl/darling-additions/OSLog`.
