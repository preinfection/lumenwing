#include <stdio.h>
#include <assert.h>
#include <dlfcn.h>

void* __sl_dlopen(const char *path, int mode);

int main() {
    printf("Testing SoftLinking_additions...\n");
    // Test with a known library (libc)
    void* handle = __sl_dlopen("libc.so.6", RTLD_LAZY);
    assert(handle != NULL);
    printf("SoftLinking tests passed.\n");
    return 0;
}
