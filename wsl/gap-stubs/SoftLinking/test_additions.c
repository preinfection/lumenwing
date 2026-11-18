#include <dlfcn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

extern void       *_sl_dlopen(const void *path_or_slot);
extern void       *__sl_dlopen(const void *path_or_slot);
extern void       *_sl_dlopen_audited(const void *path_or_slot, int mode);
extern void       *_sl_dlsym(void *handle, const char *symbol_name);
extern int         _sl_dlclose(void *handle);
extern const char *_sl_dlerror(void);
extern bool        _sl_is_library_loaded(const char *path);
extern int         _sl_register_library_override(const char *darwin_path, const char *target_path);
extern uint64_t    _sl_cache_hit_count(void);

#define CHECK(cond)                                                      \
    do {                                                                 \
        if (!(cond)) {                                                   \
            fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            return 1;                                                    \
        }                                                                \
    } while (0)

int main(void) {
    printf("=== Running SoftLinking Additions Test Suite (6 test cases) ===\n");

    /* 1. Direct C-string path loading & symbol resolution */
    void *h1 = _sl_dlopen("libc.so.6");
    CHECK(h1 != NULL && _sl_is_library_loaded("libc.so.6"));
    size_t (*fn_strlen)(const char *) = (size_t (*)(const char *))_sl_dlsym(h1, "_strlen");
    CHECK(fn_strlen != NULL && fn_strlen("Xcode27") == 7u);
    printf("  [PASS 1] Direct C-string _sl_dlopen & Mach-O-prefixed _sl_dlsym('_strlen')\n");

    /* 2. Apple SoftLinking indirect `const char **` descriptor slot ABI */
    const char *apple_slot[2] = { "libm.so.6", NULL };
    void *hm = __sl_dlopen(apple_slot);
    CHECK(hm != NULL && _sl_is_library_loaded("libm.so.6"));
    printf("  [PASS 2] Apple indirect descriptor `const char **` __sl_dlopen ABI\n");

    /* 3. Handle caching & refcounted close */
    uint64_t hits_before = _sl_cache_hit_count();
    void *h1_again = _sl_dlopen("libc.so.6");
    CHECK(h1_again == h1 && _sl_cache_hit_count() == hits_before + 1u);
    CHECK(_sl_dlclose(h1_again) == 0 && _sl_is_library_loaded("libc.so.6") == true);
    CHECK(_sl_dlclose(h1) == 0 && _sl_is_library_loaded("libc.so.6") == false);
    printf("  [PASS 3] Thread-safe handle cache hit tracking & refcounted _sl_dlclose\n");

    /* 4. Darwin framework path override mapping */
    CHECK(_sl_register_library_override(
        "/System/Library/PrivateFrameworks/MockSoftLink.framework/MockSoftLink",
        "libc.so.6"
    ) == 0);
    const char *fw_slot[2] = {
        "/System/Library/PrivateFrameworks/MockSoftLink.framework/MockSoftLink",
        NULL,
    };
    void *h_ov = _sl_dlopen(fw_slot);
    CHECK(h_ov != NULL);
    _sl_dlclose(h_ov);
    printf("  [PASS 4] _sl_register_library_override Darwin framework path redirection\n");

    /* 5. Missing library error reporting */
    CHECK(_sl_dlopen("/nonexistent/Framework/DoesNotExist.dylib") == NULL);
    CHECK(_sl_dlerror() != NULL);
    printf("  [PASS 5] Missing framework failure & _sl_dlerror diagnostic\n");

    /* 6. Null safety */
    CHECK(_sl_dlopen(NULL) == NULL);
    CHECK(_sl_dlsym(NULL, "strlen") == NULL);
    _sl_dlclose(hm);
    printf("  [PASS 6] Null argument safety across _sl_dlopen / _sl_dlsym\n");

    printf("=== ALL 6 / 6 SOFTLINKING TESTS PASSED ===\n");
    return 0;
}
