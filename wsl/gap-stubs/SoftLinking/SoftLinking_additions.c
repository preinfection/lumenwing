/*
 * SoftLinking_additions.c — Substantive SoftLinking.framework runtime loader
 *
 * Implements `_sl_dlopen` (`__sl_dlopen` in Mach-O), `_sl_dlopen_audited`,
 * `_sl_dlsym`, `_sl_dlclose`, `_sl_dlerror`, `_sl_is_library_loaded`,
 * `_sl_register_library_override`, and `_sl_cache_hit_count`.
 *
 * Supports BOTH Apple's `SoftLinking.framework` indirect descriptor ABI
 * (`void *_sl_dlopen(const char **path_slot)` where `path_slot[0]` holds the
 * framework path C-string) AND direct `(const char *path)` C callers.
 */

#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SLK_EXPORT __attribute__((visibility("default")))

#define SLK_CACHE_CAP    64
#define SLK_OVERRIDE_CAP 32

struct slk_entry {
    bool  in_use;
    char  requested_path[256];
    char  resolved_path[256];
    void *handle;
    int   refcount;
};

struct slk_override {
    bool in_use;
    char from_path[256];
    char to_path[256];
};

static volatile uint32_t   g_slk_lock = 0;
static struct slk_entry    g_cache[SLK_CACHE_CAP];
static struct slk_override g_overrides[SLK_OVERRIDE_CAP];
static volatile uint64_t   g_cache_hits = 0;
static __thread char       g_last_error[256];

static void slk_lock(void) {
    while (__atomic_exchange_n(&g_slk_lock, 1u, __ATOMIC_ACQUIRE) != 0u) {}
}

static void slk_unlock(void) {
    __atomic_store_n(&g_slk_lock, 0u, __ATOMIC_RELEASE);
}

static bool looks_like_path_char(unsigned char c) {
    return (c == '/' || c == '@' || c == '.' ||
            (c >= 'A' && c <= 'Z') ||
            (c >= 'a' && c <= 'z') ||
            (c >= '0' && c <= '9'));
}

/*
 * Apple SoftLinking passes `const char **spec` (`spec[0] = "/System/Library/..."`),
 * while direct C tests may pass `const char *path`. Distinguish safely by checking
 * whether `*arg` is an aligned user-space pointer to a NUL-terminated path string
 * versus direct ASCII characters.
 */
static const char *extract_softlink_path(const void *arg) {
    if (arg == NULL) return NULL;
    uintptr_t addr = (uintptr_t)arg;
    if ((addr & (sizeof(void *) - 1u)) == 0u) {
        uintptr_t candidate = *(const uintptr_t *)arg;
        /* Canonical 48-bit user pointer range (cannot be 8 ASCII path bytes, which have high byte >= 0x20) */
        if (candidate >= 0x10000ULL && candidate <= 0x00007fffffffffffULL) {
            const unsigned char *p = (const unsigned char *)candidate;
            if (looks_like_path_char(p[0])) {
                return (const char *)candidate;
            }
        }
    }
    const unsigned char *direct = (const unsigned char *)arg;
    if (looks_like_path_char(direct[0])) {
        return (const char *)arg;
    }
    return NULL;
}

SLK_EXPORT int _sl_register_library_override(const char *darwin_path, const char *target_path) {
    if (darwin_path == NULL || target_path == NULL) return -1;
    slk_lock();
    int slot = -1;
    for (int i = 0; i < SLK_OVERRIDE_CAP; i++) {
        if (g_overrides[i].in_use && strcmp(g_overrides[i].from_path, darwin_path) == 0) {
            slot = i;
            break;
        }
        if (!g_overrides[i].in_use && slot < 0) slot = i;
    }
    if (slot >= 0) {
        g_overrides[slot].in_use = true;
        snprintf(g_overrides[slot].from_path, sizeof(g_overrides[slot].from_path), "%s", darwin_path);
        snprintf(g_overrides[slot].to_path, sizeof(g_overrides[slot].to_path), "%s", target_path);
    }
    slk_unlock();
    return (slot >= 0) ? 0 : -1;
}

static void resolve_target_path(const char *req, char out[256]) {
    slk_lock();
    for (int i = 0; i < SLK_OVERRIDE_CAP; i++) {
        if (g_overrides[i].in_use && strcmp(g_overrides[i].from_path, req) == 0) {
            snprintf(out, 256, "%s", g_overrides[i].to_path);
            slk_unlock();
            return;
        }
    }
    slk_unlock();

    if (strncmp(req, "/System/", 8) == 0 || strncmp(req, "/usr/lib/", 9) == 0) {
        snprintf(out, 256, "/usr/local/libexec/darling%s", req);
        return;
    }
    snprintf(out, 256, "%s", req);
}

SLK_EXPORT void *_sl_dlopen_audited(const void *path_or_slot, int mode) {
    const char *req = extract_softlink_path(path_or_slot);
    if (req == NULL || req[0] == '\0') {
        snprintf(g_last_error, sizeof(g_last_error), "SoftLinking: null or empty path");
        return NULL;
    }

    slk_lock();
    for (int i = 0; i < SLK_CACHE_CAP; i++) {
        if (g_cache[i].in_use && strcmp(g_cache[i].requested_path, req) == 0) {
            g_cache[i].refcount++;
            void *h = g_cache[i].handle;
            slk_unlock();
            __atomic_add_fetch(&g_cache_hits, 1ULL, __ATOMIC_RELAXED);
            return h;
        }
    }
    slk_unlock();

    char resolved[256];
    resolve_target_path(req, resolved);
    int dl_flags = (mode != 0) ? mode : (RTLD_LAZY | RTLD_LOCAL);
    void *handle = dlopen(resolved, dl_flags);
    if (handle == NULL && strcmp(resolved, req) != 0) {
        handle = dlopen(req, dl_flags);
    }
    if (handle == NULL) {
        const char *err = dlerror();
        snprintf(g_last_error, sizeof(g_last_error), "%s", err ? err : "dlopen failed");
        return NULL;
    }

    slk_lock();
    for (int i = 0; i < SLK_CACHE_CAP; i++) {
        if (!g_cache[i].in_use) {
            g_cache[i].in_use = true;
            snprintf(g_cache[i].requested_path, sizeof(g_cache[i].requested_path), "%s", req);
            snprintf(g_cache[i].resolved_path, sizeof(g_cache[i].resolved_path), "%s", resolved);
            g_cache[i].handle = handle;
            g_cache[i].refcount = 1;
            break;
        }
    }
    slk_unlock();
    g_last_error[0] = '\0';
    return handle;
}

SLK_EXPORT void *_sl_dlopen(const void *path_or_slot) {
    return _sl_dlopen_audited(path_or_slot, RTLD_LAZY | RTLD_LOCAL);
}

#if !defined(__APPLE__)
/* Export exact Mach-O double-underscore spelling `__sl_dlopen` on ELF hosts too */
SLK_EXPORT void *__sl_dlopen(const void *path_or_slot) {
    return _sl_dlopen(path_or_slot);
}
#endif

SLK_EXPORT void *_sl_dlsym(void *handle, const char *symbol_name) {
    if (handle == NULL || symbol_name == NULL) {
        snprintf(g_last_error, sizeof(g_last_error), "SoftLinking: null handle or symbol");
        return NULL;
    }
    void *sym = dlsym(handle, symbol_name);
    if (sym == NULL && symbol_name[0] == '_') {
        sym = dlsym(handle, symbol_name + 1);
    }
    if (sym == NULL) {
        const char *err = dlerror();
        snprintf(g_last_error, sizeof(g_last_error), "%s", err ? err : "symbol not found");
    }
    return sym;
}

SLK_EXPORT int _sl_dlclose(void *handle) {
    if (handle == NULL) return -1;
    slk_lock();
    for (int i = 0; i < SLK_CACHE_CAP; i++) {
        if (g_cache[i].in_use && g_cache[i].handle == handle) {
            g_cache[i].refcount--;
            if (g_cache[i].refcount <= 0) {
                g_cache[i].in_use = false;
                g_cache[i].handle = NULL;
                slk_unlock();
                return dlclose(handle);
            }
            slk_unlock();
            return 0;
        }
    }
    slk_unlock();
    return dlclose(handle);
}

SLK_EXPORT const char *_sl_dlerror(void) {
    return g_last_error[0] ? g_last_error : NULL;
}

SLK_EXPORT bool _sl_is_library_loaded(const char *path) {
    if (path == NULL) return false;
    bool loaded = false;
    slk_lock();
    for (int i = 0; i < SLK_CACHE_CAP; i++) {
        if (g_cache[i].in_use && strcmp(g_cache[i].requested_path, path) == 0) {
            loaded = true;
            break;
        }
    }
    slk_unlock();
    return loaded;
}

SLK_EXPORT uint64_t _sl_cache_hit_count(void) {
    return __atomic_load_n(&g_cache_hits, __ATOMIC_RELAXED);
}
