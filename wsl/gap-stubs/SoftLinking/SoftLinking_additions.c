#include <stdio.h>
#include <dlfcn.h>

void* __sl_dlopen(const char *path, int mode) {
    printf("SoftLinking: dlopen %s\n", path);
    return dlopen(path, mode);
}
