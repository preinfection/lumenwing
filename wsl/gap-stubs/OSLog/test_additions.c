#include <stdio.h>
#include <assert.h>
#include <stdbool.h>

typedef void* os_log_t;
typedef int os_log_type_t;

os_log_t _os_log_create(const char *subsystem, const char *category);
void _os_log_impl(void *dso, os_log_t log, os_log_type_t type, const char *format, ...);
bool _os_log_type_enabled(os_log_t log, os_log_type_t type);

int main() {
    printf("Testing OSLog_additions...\n");
    os_log_t log = _os_log_create("com.test", "default");
    assert(log != NULL);
    _os_log_impl(NULL, log, 0, "Test format %s", "arg");
    assert(_os_log_type_enabled(log, 0));
    printf("OSLog tests passed.\n");
    return 0;
}
