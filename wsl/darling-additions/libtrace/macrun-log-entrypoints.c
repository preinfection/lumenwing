/* Compiler-emitted logging entry points share the normal packed-buffer ABI.
 * Keep the existing libtrace decoder and severity handling. */
void _os_log_error_impl(void *dso, os_log_t log, os_log_type_t type,
                        const char *format, uint8_t *buffer, uint32_t size) {
    _os_log_impl(dso, log, type, format, buffer, size);
}
void _os_log_fault_impl(void *dso, os_log_t log, os_log_type_t type,
                        const char *format, uint8_t *buffer, uint32_t size) {
    _os_log_impl(dso, log, type, format, buffer, size);
}
void _os_log_debug_impl(void *dso, os_log_t log, os_log_type_t type,
                        const char *format, uint8_t *buffer, uint32_t size) {
    _os_log_impl(dso, log, type, format, buffer, size);
}
