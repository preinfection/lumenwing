/*
 * test_additions.c — 8-case verification suite for libobjc_additions.m
 */

#include <objc/runtime.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern void     _class_setCustomDeallocInitiation(Class cls);
extern bool     _class_hasCustomDeallocInitiation(Class cls);
extern id       objc_retainAutoreleaseReturnValue_handoff(id obj);
extern id       objc_claimAutoreleasedReturnValue(id obj);
extern id       objc_unsafeClaimAutoreleasedReturnValue_ext(id obj);
extern uint64_t objc_get_tls_fast_claim_count(void);
extern void     objc_enumerateClasses(const void *image, const char *prefix, Protocol *proto, Class sub, void *block);
extern void     objc_enumerateClasses_f(const void *img, const char *pfx, Protocol *pr, Class sub, void (*cb)(Class, BOOL *, void *), void *ctx);
extern id       objc_opt_self(id obj);
extern Class    objc_opt_class(id obj);
extern BOOL     objc_opt_isKindOfClass(id obj, Class cls);
extern BOOL     objc_opt_respondsToSelector(id obj, SEL sel);
extern Class    objc_loadClassref(Class *ref);
extern Class    objc_duplicateClass(Class orig, const char *name, size_t extra);

#define CHECK(cond)                                                      \
    do {                                                                 \
        if (!(cond)) {                                                   \
            fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            return 1;                                                    \
        }                                                                \
    } while (0)

struct darwin_enum_block {
    void *isa;
    int32_t flags;
    int32_t reserved;
    void (*invoke)(void *blk, Class cls, BOOL *stop);
    void *descriptor;
    int visited;
    int stop_after;
};

static void block_enum_cb(void *raw_blk, Class cls, BOOL *stop) {
    (void)cls;
    struct darwin_enum_block *b = (struct darwin_enum_block *)raw_blk;
    b->visited++;
    if (b->stop_after > 0 && b->visited >= b->stop_after) {
        *stop = YES;
    }
}

static id sample_ping_imp(id self_obj, SEL _cmd) {
    (void)_cmd;
    return self_obj;
}

int main(void) {
    printf("=== Running libobjc Additions Test Suite (8 test cases) ===\n");

    Class root_cls = objc_getClass("Object");
    if (root_cls == Nil) {
        root_cls = objc_allocateClassPair(Nil, "MacrunTestRoot", 0);
        objc_registerClassPair(root_cls);
    }
    Class base_cls = objc_allocateClassPair(root_cls, "XcodeGapBaseClass", 0);
    SEL ping_sel = sel_registerName("pingSelf");
    class_addMethod(base_cls, ping_sel, (IMP)sample_ping_imp, "@@:");
    objc_registerClassPair(base_cls);

    Class child_cls = objc_allocateClassPair(base_cls, "XcodeGapChildClass", 0);
    objc_registerClassPair(child_cls);

    /* 1. _class_setCustomDeallocInitiation */
    CHECK(!_class_hasCustomDeallocInitiation(base_cls));
    _class_setCustomDeallocInitiation(base_cls);
    CHECK(_class_hasCustomDeallocInitiation(base_cls));
    _class_setCustomDeallocInitiation(Nil); /* Safe no-op on Nil */
    printf("  [PASS 1] _class_setCustomDeallocInitiation state tracking & Nil safety\n");

    /* 2. objc_claimAutoreleasedReturnValue TLS fast-handoff & fallback */
    id inst = class_createInstance(child_cls, 0);
    CHECK(inst != nil);
    CHECK(objc_claimAutoreleasedReturnValue(nil) == nil);
    uint64_t before_claims = objc_get_tls_fast_claim_count();
    id handed = objc_retainAutoreleaseReturnValue_handoff(inst);
    id claimed = objc_claimAutoreleasedReturnValue(handed);
    CHECK(claimed == inst && objc_get_tls_fast_claim_count() == before_claims + 1u);
    CHECK(objc_claimAutoreleasedReturnValue(inst) == inst);
    printf("  [PASS 2] objc_claimAutoreleasedReturnValue TLS +1 fast handoff & fallback\n");

    /* 3. objc_enumerateClasses unfiltered Block enumeration */
    struct darwin_enum_block blk_all = { NULL, 0, 0, block_enum_cb, NULL, 0, 0 };
    objc_enumerateClasses(NULL, NULL, NULL, Nil, &blk_all);
    CHECK(blk_all.visited >= 2);
    printf("  [PASS 3] objc_enumerateClasses unfiltered Block walk (%d classes)\n", blk_all.visited);

    /* 4. objc_enumerateClasses namePrefix filtering */
    struct darwin_enum_block blk_pfx = { NULL, 0, 0, block_enum_cb, NULL, 0, 0 };
    objc_enumerateClasses(NULL, "XcodeGap", NULL, Nil, &blk_pfx);
    CHECK(blk_pfx.visited == 2);
    printf("  [PASS 4] objc_enumerateClasses namePrefix='XcodeGap' matched %d classes\n", blk_pfx.visited);

    /* 5. objc_enumerateClasses subclassing filter & early *stop = YES */
    struct darwin_enum_block blk_sub = { NULL, 0, 0, block_enum_cb, NULL, 0, 1 };
    objc_enumerateClasses(NULL, NULL, NULL, base_cls, &blk_sub);
    CHECK(blk_sub.visited == 1);
    printf("  [PASS 5] objc_enumerateClasses subclassing filter + early *stop=YES\n");

    /* 6. objc_opt_self & objc_opt_class (instance vs metaclass) */
    CHECK(objc_opt_self(inst) == inst && objc_opt_self(nil) == nil);
    CHECK(objc_opt_class(inst) == child_cls);
    CHECK(objc_opt_class((id)child_cls) == child_cls);
    printf("  [PASS 6] objc_opt_self & objc_opt_class instance/class resolution\n");

    /* 7. objc_opt_isKindOfClass & objc_opt_respondsToSelector */
    CHECK(objc_opt_isKindOfClass(inst, child_cls) == YES);
    CHECK(objc_opt_isKindOfClass(inst, base_cls) == YES);
    CHECK(objc_opt_isKindOfClass(nil, base_cls) == NO);
    CHECK(objc_opt_respondsToSelector(inst, ping_sel) == YES);
    printf("  [PASS 7] objc_opt_isKindOfClass & objc_opt_respondsToSelector\n");

    /* 8. objc_duplicateClass & objc_loadClassref */
    Class dup_cls = objc_duplicateClass(base_cls, "XcodeGapDuplicatedClass", 0);
    CHECK(dup_cls != Nil && dup_cls != base_cls);
    id dup_inst = class_createInstance(dup_cls, 0);
    CHECK(objc_opt_respondsToSelector(dup_inst, ping_sel) == YES);
    Class ref_slot = dup_cls;
    CHECK(objc_loadClassref(&ref_slot) == dup_cls);
    printf("  [PASS 8] objc_duplicateClass method-list cloning & objc_loadClassref\n");

    printf("=== ALL 8 / 8 LIBOBJC TESTS PASSED ===\n");
    return 0;
}
