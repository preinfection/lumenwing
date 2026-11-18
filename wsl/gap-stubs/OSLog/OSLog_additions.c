#include <stdio.h>
#include <stdarg.h>
#include <stdbool.h>

typedef void* os_log_t;
typedef int os_log_type_t;

os_log_t _os_log_create(const char *subsystem, const char *category) {
    printf("os_log_create: %s / %s\n", subsystem, category);
    return (os_log_t)1; // Dummy handle
}

void _os_log_impl(void *dso, os_log_t log, os_log_type_t type, const char *format, ...) {
    printf("os_log_impl: log=%p type=%d format=%s\n", log, type, format);
}

bool _os_log_type_enabled(os_log_t log, os_log_type_t type) {
    return true; // Assume enabled
}
