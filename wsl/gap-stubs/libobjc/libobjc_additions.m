/*
 * libobjc_additions.m — Missing Xcode 27.2 libobjc.A.dylib symbols + objc4
 *                       fast-path extensions.
 *
 * Implements:
 *   1. `_class_setCustomDeallocInitiation` (`__class_setCustomDeallocInitiation` Mach-O)
 *   2. `objc_claimAutoreleasedReturnValue` (`_objc_claimAutoreleasedReturnValue` Mach-O)
 *   3. `objc_enumerateClasses`             (`_objc_enumerateClasses` Mach-O)
 * plus extended `objc_opt_*`, TLS RV handoff, and class duplication helpers.
 */

#include <objc/runtime.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define OBJC_ADD_EXPORT __attribute__((visibility("default")))

/* =========================================================================
 * 1. Custom Dealloc Initiation Registry (`_class_setCustomDeallocInitiation`)
 * ========================================================================= */
#define CUSTOM_DEALLOC_CAP 256
static volatile uint32_t g_dealloc_lock = 0;
static Class             g_custom_dealloc_classes[CUSTOM_DEALLOC_CAP];
static size_t            g_custom_dealloc_count = 0;

static void dealloc_spin_lock(void) {
    while (__atomic_exchange_n(&g_dealloc_lock, 1u, __ATOMIC_ACQUIRE) != 0u) {}
}

static void dealloc_spin_unlock(void) {
    __atomic_store_n(&g_dealloc_lock, 0u, __ATOMIC_RELEASE);
}

OBJC_ADD_EXPORT void _class_setCustomDeallocInitiation(Class cls) {
    if (cls == Nil) return;
    dealloc_spin_lock();
    for (size_t i = 0; i < g_custom_dealloc_count; i++) {
        if (g_custom_dealloc_classes[i] == cls) {
            dealloc_spin_unlock();
            return;
        }
    }
    if (g_custom_dealloc_count < CUSTOM_DEALLOC_CAP) {
        g_custom_dealloc_classes[g_custom_dealloc_count++] = cls;
    }
    dealloc_spin_unlock();
}

#if !defined(__APPLE__)
/* Provide exact Mach-O double-underscore spelling on ELF host builds as well */
OBJC_ADD_EXPORT void __class_setCustomDeallocInitiation(Class cls) {
    _class_setCustomDeallocInitiation(cls);
}
#endif

OBJC_ADD_EXPORT bool _class_hasCustomDeallocInitiation(Class cls) {
    if (cls == Nil) return false;
    bool found = false;
    dealloc_spin_lock();
    for (size_t i = 0; i < g_custom_dealloc_count; i++) {
        if (g_custom_dealloc_classes[i] == cls) {
            found = true;
            break;
        }
    }
    dealloc_spin_unlock();
    return found;
}

/* =========================================================================
 * 2. ARC Return-Value Handoff (`objc_claimAutoreleasedReturnValue`)
 *    Models objc4's TLS `RETURN_DISPOSITION` fast path: if the producer parked
 *    `obj` in TLS at +1, claim ownership directly in O(1); otherwise retain
 *    (when linked against Apple/Darling libobjc) or return `obj`.
 * ========================================================================= */
static __thread id       g_tls_rv_slot = nil;
static __thread uint64_t g_tls_fast_claims = 0;

#if defined(__APPLE__)
extern id objc_retain(id obj);
extern id objc_autorelease(id obj);
#endif

OBJC_ADD_EXPORT id objc_retainAutoreleaseReturnValue_handoff(id obj) {
    if (obj == nil) return nil;
    g_tls_rv_slot = obj;
    return obj;
}

OBJC_ADD_EXPORT id objc_claimAutoreleasedReturnValue(id obj) {
    if (obj == nil) return nil;
    if (g_tls_rv_slot == obj) {
        g_tls_rv_slot = nil;
        g_tls_fast_claims++;
        return obj;
    }
#if defined(__APPLE__)
    return objc_retain(obj);
#else
    return obj;
#endif
}

#if !defined(__APPLE__)
OBJC_ADD_EXPORT id _objc_claimAutoreleasedReturnValue(id obj) {
    return objc_claimAutoreleasedReturnValue(obj);
}
#endif

OBJC_ADD_EXPORT id objc_unsafeClaimAutoreleasedReturnValue_ext(id obj) {
    if (obj != nil && g_tls_rv_slot == obj) {
        g_tls_rv_slot = nil;
    }
    return obj;
}

OBJC_ADD_EXPORT uint64_t objc_get_tls_fast_claim_count(void) {
    return g_tls_fast_claims;
}

/* =========================================================================
 * 3. `objc_enumerateClasses` (objc4-818+ 5-argument API + Block invocation)
 * ========================================================================= */
struct objc_darwin_block {
    void *isa;
    int32_t flags;
    int32_t reserved;
    void (*invoke)(void *block, Class cls, BOOL *stop);
    void *descriptor;
};

static bool is_subclass_or_equal(Class candidate, Class target_super) {
    for (Class cur = candidate; cur != Nil; cur = class_getSuperclass(cur)) {
        if (cur == target_super) return true;
    }
    return false;
}

OBJC_ADD_EXPORT void objc_enumerateClasses_f(
    const void *image,
    const char *namePrefix,
    Protocol *conforming,
    Class subclassing,
    void (*callback)(Class cls, BOOL *stop, void *ctx),
    void *ctx
) {
    (void)image;
    if (callback == NULL) return;

    int count = objc_getClassList(NULL, 0);
    if (count <= 0) return;

    Class *classes = (Class *)calloc((size_t)count + 8u, sizeof(Class));
    if (classes == NULL) return;
    int fetched = objc_getClassList(classes, count);
    size_t prefix_len = (namePrefix != NULL) ? strlen(namePrefix) : 0u;

    for (int i = 0; i < fetched; i++) {
        Class c = classes[i];
        if (c == Nil) continue;
        if (prefix_len > 0) {
            const char *cname = class_getName(c);
            if (cname == NULL || strncmp(cname, namePrefix, prefix_len) != 0) {
                continue;
            }
        }
        if (subclassing != Nil && !is_subclass_or_equal(c, subclassing)) {
            continue;
        }
        if (conforming != NULL && !class_conformsToProtocol(c, conforming)) {
            continue;
        }
        BOOL stop = NO;
        callback(c, &stop, ctx);
        if (stop) break;
    }
    free(classes);
}

static void enumerate_block_adapter(Class cls, BOOL *stop, void *raw_block) {
    struct objc_darwin_block *blk = (struct objc_darwin_block *)raw_block;
    if (blk != NULL && blk->invoke != NULL) {
        blk->invoke(raw_block, cls, stop);
    }
}

OBJC_ADD_EXPORT void objc_enumerateClasses(
    const void *image,
    const char *namePrefix,
    Protocol *conforming,
    Class subclassing,
    void *block
) {
    if (block == NULL) return;
    objc_enumerateClasses_f(image, namePrefix, conforming, subclassing, enumerate_block_adapter, block);
}

#if !defined(__APPLE__)
OBJC_ADD_EXPORT void _objc_enumerateClasses(
    const void *image,
    const char *namePrefix,
    Protocol *conforming,
    Class subclassing,
    void *block
) {
    objc_enumerateClasses(image, namePrefix, conforming, subclassing, block);
}
#endif

/* =========================================================================
 * 4. Extended `objc4` Compiler Optimization Entrypoints (`objc_opt_*` & Class Helpers)
 * ========================================================================= */
OBJC_ADD_EXPORT id objc_opt_self(id self_obj) {
    return self_obj;
}

OBJC_ADD_EXPORT Class objc_opt_class(id obj) {
    if (obj == nil) return Nil;
    Class isa = object_getClass(obj);
    if (isa != Nil && class_isMetaClass(isa)) {
        return (Class)obj;
    }
    return isa;
}

OBJC_ADD_EXPORT BOOL objc_opt_isKindOfClass(id obj, Class target_cls) {
    if (obj == nil || target_cls == Nil) return NO;
    for (Class cur = object_getClass(obj); cur != Nil; cur = class_getSuperclass(cur)) {
        if (cur == target_cls) return YES;
    }
    return NO;
}

OBJC_ADD_EXPORT BOOL objc_opt_respondsToSelector(id obj, SEL sel) {
    if (obj == nil || sel == NULL) return NO;
    return class_respondsToSelector(object_getClass(obj), sel);
}

OBJC_ADD_EXPORT Class objc_loadClassref(Class *clsref) {
    if (clsref == NULL) return Nil;
    return *clsref;
}

OBJC_ADD_EXPORT Class objc_duplicateClass(Class original, const char *name, size_t extraBytes) {
    if (original == Nil || name == NULL) return Nil;
    Class existing = objc_getClass(name);
    if (existing != Nil) return existing;
    Class super_cls = class_getSuperclass(original);
    Class dup = objc_allocateClassPair(super_cls, name, extraBytes);
    if (dup == Nil) return Nil;

    unsigned int mcount = 0;
    Method *methods = class_copyMethodList(original, &mcount);
    if (methods != NULL) {
        for (unsigned int i = 0; i < mcount; i++) {
            class_addMethod(
                dup,
                method_getName(methods[i]),
                method_getImplementation(methods[i]),
                method_getTypeEncoding(methods[i])
            );
        }
        free(methods);
    }
    objc_registerClassPair(dup);
    return dup;
}
