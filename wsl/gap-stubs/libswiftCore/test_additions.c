/*
 * test_additions.c — Comprehensive unit & dynamic-symbol test suite for
 * libswiftCore_additions.so across all 8 subsystems:
 *   1. Concurrency (Duration, InstantProtocol, Actors, Task/TaskGroup, CheckedContinuation, Coro)
 *   2. Collections (Array, ContiguousArray, _ArrayBuffer, COW uniqueness, FixedArray metadata)
 *   3. String (SSO & Heap String, unsafeUninitializedCapacity, Substring->Double, KeyPath, _mangledTypeName)
 *   4. SwiftUI Runtime Glue (Packs, Opaque/Existential metadata, CVW layout strings, AppStorage, Metal bridge)
 *   5. Combine (CombineIdentifier, PassthroughSubject, CurrentValueSubject, AnyCancellable, CombineLatest)
 *   6. Foundation Bridging (StdlibVersion, OS version, CodingKey, Int128/UInt128 Codable, NSError, Immortal)
 *   7. Testing & Diagnostics (Unavailable trap recovery, UnimplementedInit, TypedThrow, Swift Testing #expect)
 *   8. Numerics (Float16 IEEE-754 round-trip, Int128/UInt128 decimal formatting, StaticBigInt, C-locale strtod/f)
 */
#include "swiftcore_common.h"
#include <assert.h>
#include <dlfcn.h>
#include <math.h>
#include <setjmp.h>
#include <stdio.h>
#include <string.h>

/* Subsystem declarations for direct C testing */
extern SwiftDuration sc_duration_zero(void);
extern SwiftDuration sc_duration_init_components(int64_t seconds, int64_t attoseconds);
extern SwiftDurationComponents sc_duration_get_components(SwiftDuration d);
extern SwiftDuration sc_duration_seconds_double(double secs);
extern SwiftDuration sc_duration_milliseconds_double(double ms);
extern SwiftDuration sc_duration_add(SwiftDuration lhs, SwiftDuration rhs);
extern SwiftDuration sc_duration_sub(SwiftDuration lhs, SwiftDuration rhs);
extern double sc_duration_div_duration(SwiftDuration lhs, SwiftDuration rhs);
extern bool sc_duration_eq(SwiftDuration lhs, SwiftDuration rhs);
extern bool sc_duration_lt(SwiftDuration lhs, SwiftDuration rhs);
extern SwiftString sc_duration_description(SwiftDuration d);
extern void *sc_swift_coroFrameAlloc(size_t size, uint64_t align_flags);

typedef void *(*sc_task_work_fn)(void *ctx);
typedef struct SwiftTaskGroup SwiftTaskGroup;
extern SwiftTaskGroup *sc_taskgroup_create(void);
extern bool sc_taskgroup_add(SwiftTaskGroup *g, sc_task_work_fn fn, void *ctx);
extern bool sc_taskgroup_next(SwiftTaskGroup *g, void **out_result);
extern void sc_taskgroup_destroy(SwiftTaskGroup *g);

extern bool sc_swift_isUniquelyReferenced_nonNull(const void *object);
extern SwiftArrayStorage *sc_array_alloc_buffer(intptr_t capacity);
extern void sc_Array_makeUniqueAndReserveCapacityIfNotUnique(SwiftArrayStorage **self_slot);
extern void sc_Array_appendElementAssumeUniqueAndCapacity(intptr_t old_count, void *new_elem, SwiftArrayStorage **self_slot);
extern void *sc_ArrayBuffer_getElementSlowPath(intptr_t index, SwiftArrayStorage *self_buf);
extern SwiftMetadataResponse sc_swift_getFixedArrayTypeMetadata(uintptr_t req, intptr_t count, const void *elem);

typedef intptr_t (*sc_utf8_init_closure_fn)(uint8_t *buf_start, intptr_t buf_count, void *ctx, void **err);
extern SwiftString sc_String_init_unsafeUninitializedCapacity(intptr_t cap, sc_utf8_init_closure_fn fn, void *ctx);
typedef struct SwiftSubstring { SwiftString base; uint64_t range_start; uint64_t range_end; } SwiftSubstring;
typedef struct SwiftOptionalDouble { double value; uint8_t is_nil; } SwiftOptionalDouble;
extern SwiftOptionalDouble sc_Double_init_substring(SwiftSubstring sub);
extern SwiftString sc_mangledTypeName(const void *type_metadata);
extern void sc_VaListBuilder_deallocStorage(intptr_t word_count, intptr_t *storage, void *self_builder);

extern const void **sc_swift_allocateMetadataPack(const void *const *elements, size_t count);
extern bool sc_swift_runtimeSupportsNoncopyableTypes(void);
extern void *sc_swift_cvw_allocateGenericValueMetadataWithLayoutString(
    const void *desc, const void *const *args, const void *pattern, size_t extra
);
extern void *sc_swift_cvw_initWithCopy(void *dest, void *src, const void *self_meta);
extern uint32_t sc_swift_cvw_singlePayloadEnumGeneric_getEnumTag(const void *addr, uint32_t empty_cases, const void *self_meta);
extern void sc_swift_cvw_singlePayloadEnumGeneric_destructiveInjectEnumTag(void *addr, uint32_t which_case, uint32_t empty_cases, const void *self_meta);
extern intptr_t sc_SwiftUI_AppStorage_Int(intptr_t default_val, SwiftString key, void *store);

typedef struct SwiftCombineSubject SwiftCombineSubject;
typedef struct SwiftAnyCancellable SwiftAnyCancellable;
typedef void (*sc_combine_sink_fn)(const void *value, void *user_ctx);
extern uint64_t sc_CombineIdentifier_init(void);
extern SwiftCombineSubject *sc_combine_current_value_create(uint64_t initial_value);
extern SwiftAnyCancellable *sc_combine_subscribe(SwiftCombineSubject *s, sc_combine_sink_fn fn, void *ctx);
extern void sc_combine_send(SwiftCombineSubject *s, uint64_t val);
extern void sc_combine_cancel(SwiftAnyCancellable *c);

extern uint32_t sc_SwiftStdlibVersion_current(void);
extern bool sc_stdlib_isOSVersionAtLeastOrVariant(uintptr_t maj, uintptr_t min, uintptr_t pat, uintptr_t vmaj, uintptr_t vmin, uintptr_t vpat);
extern void sc_swift_stdlib_immortalize(void *obj);

typedef struct ScCodable128Archive { uint8_t opaque[1088]; } ScCodable128Archive;
extern void sc_codable128_init(ScCodable128Archive *arch);
extern void sc_KEC_encode_Int128(ScCodable128Archive *arch, SwiftInt128 val, uint64_t key);
extern SwiftInt128 sc_KDC_decode_Int128(ScCodable128Archive *arch, uint64_t key);
extern void sc_UEC_encode_UInt128(ScCodable128Archive *arch, SwiftUInt128 val);
extern SwiftUInt128 sc_UDC_decode_UInt128(ScCodable128Archive *arch);

extern void sc_testing_set_trap_recovery(void *sigjmp_ptr);
extern void sc_diagnoseUnavailableCodeReached(void);
extern uint64_t sc_testing_get_unavailable_count(void);
extern void sc_swift_willThrowTypedImpl(void *err, const void *ty, const void *wt);
extern uint64_t sc_testing_get_typed_throw_count(void);
extern void sc_testing_reset(void);
extern bool sc_testing_record_expectation(bool condition, const char *expr);
extern uint64_t sc_testing_failed_count(void);

extern const char *sc_swift_stdlib_strtod_clocale(const char *nptr, double *out_res);
extern const char *sc_swift_stdlib_strtof_clocale(const char *nptr, float *out_res);
extern uint16_t sc_float16_from_float32(float f);
extern float sc_float16_to_float32(uint16_t h);
extern SwiftString sc_uint128_description(SwiftUInt128 v);
extern SwiftString sc_int128_description(SwiftInt128 v);
typedef struct SwiftStaticBigInt { const uint64_t *words; size_t bit_width; } SwiftStaticBigInt;
extern int sc_static_bigint_signum(SwiftStaticBigInt bi);

/* --- Test Helpers --- */
static void *square_task(void *ctx) {
    intptr_t x = (intptr_t)ctx;
    return (void *)(x * x);
}

static intptr_t utf8_fill_hello(uint8_t *buf, intptr_t cap, void *ctx, void **err_out) {
    (void)err_out;
    const char *msg = (const char *)ctx;
    size_t len = strlen(msg);
    if ((intptr_t)len > cap) len = (size_t)cap;
    memcpy(buf, msg, len);
    return (intptr_t)len;
}

static void combine_accum_sink(const void *val_ptr, void *ctx) {
    uint64_t *sum = (uint64_t *)ctx;
    *sum += *(const uint64_t *)val_ptr;
}

static void *mock_metal_device(void) {
    return (void *)0xDEAD1000CAFE0001ULL;
}
static void *mock_metal_queue(void *dev) {
    assert(dev == (void *)0xDEAD1000CAFE0001ULL);
    return (void *)0xDEAD2000CAFE0002ULL;
}

int main(void) {
    printf("=== Testing libswiftCore_additions.so across 8 subsystems ===\n");

    /* 1. Concurrency */
    {
        SwiftDuration d1 = sc_duration_seconds_double(2.5);
        SwiftDuration d2 = sc_duration_milliseconds_double(500.0);
        SwiftDuration sum = sc_duration_add(d1, d2);
        SwiftDurationComponents comp = sc_duration_get_components(sum);
        assert(comp.seconds == 3 && comp.attoseconds == 0);
        assert(sc_duration_lt(d2, d1));
        assert(fabs(sc_duration_div_duration(sum, d2) - 6.0) < 1e-9);

        SwiftString desc = sc_duration_description(d1);
        char sbuf[64];
        sc_string_to_utf8(desc, sbuf, sizeof(sbuf));
        assert(strstr(sbuf, "2.500000000 seconds") != NULL);
        sc_string_release(desc);

        void *frame = sc_swift_coroFrameAlloc(96, 15);
        assert(frame != NULL && ((uintptr_t)frame % 16) == 0);
        free(frame);

        SwiftTaskGroup *tg = sc_taskgroup_create();
        assert(sc_taskgroup_add(tg, square_task, (void *)3));
        assert(sc_taskgroup_add(tg, square_task, (void *)4));
        void *r1 = NULL, *r2 = NULL;
        assert(sc_taskgroup_next(tg, &r1));
        assert(sc_taskgroup_next(tg, &r2));
        assert(((intptr_t)r1 + (intptr_t)r2) == 25);
        sc_taskgroup_destroy(tg);
        printf("[PASS] 1/8 Concurrency (Duration, CoroFrame, TaskGroup)\n");
    }

    /* 2. Collections */
    {
        SwiftArrayStorage *arr = sc_array_alloc_buffer(2);
        assert(sc_swift_isUniquelyReferenced_nonNull(arr));
        sc_heap_retain(&arr->header);
        assert(!sc_swift_isUniquelyReferenced_nonNull(arr));

        /* COW clone on mutation when shared */
        SwiftArrayStorage *alias = arr;
        sc_Array_makeUniqueAndReserveCapacityIfNotUnique(&alias);
        assert(alias != arr);
        assert(sc_swift_isUniquelyReferenced_nonNull(alias));

        SwiftHeapObject *elem0 = sc_heap_alloc(NULL, 32);
        SwiftHeapObject *elem1 = sc_heap_alloc(NULL, 32);
        SwiftHeapObject *elem2 = sc_heap_alloc(NULL, 32);
        sc_Array_appendElementAssumeUniqueAndCapacity(0, elem0, &alias);
        sc_Array_appendElementAssumeUniqueAndCapacity(1, elem1, &alias);
        sc_Array_appendElementAssumeUniqueAndCapacity(2, elem2, &alias);
        assert(alias->count == 3);
        void *got = sc_ArrayBuffer_getElementSlowPath(2, alias);
        assert(got == elem2);
        sc_heap_release((SwiftHeapObject *)got);

        SwiftMetadataResponse fmeta = sc_swift_getFixedArrayTypeMetadata(0, 8, NULL);
        assert(fmeta.value != NULL);

        sc_heap_release(elem0);
        sc_heap_release(elem1);
        sc_heap_release(elem2);
        sc_heap_release(&alias->header);
        sc_heap_release(&arr->header);
        printf("[PASS] 2/8 Collections (COW ArrayBuffer, RefCount uniqueness, FixedArray)\n");
    }

    /* 3. String */
    {
        /* Small string (<= 15 bytes) */
        SwiftString sso = sc_String_init_unsafeUninitializedCapacity(
            12, utf8_fill_hello, (void *)"Hello Swift!"
        );
        char out[128];
        assert(sc_string_length(sso) == 12);
        sc_string_to_utf8(sso, out, sizeof(out));
        assert(strcmp(out, "Hello Swift!") == 0);

        /* Large heap string (> 15 bytes) */
        const char *long_msg = "Swift 6.4 String with heap-allocated _StringStorage payload!";
        SwiftString large = sc_String_init_unsafeUninitializedCapacity(
            80, utf8_fill_hello, (void *)long_msg
        );
        assert(sc_string_length(large) == strlen(long_msg));
        sc_string_to_utf8(large, out, sizeof(out));
        assert(strcmp(out, long_msg) == 0);
        sc_string_release(large);

        /* Substring -> Double */
        SwiftSubstring sub = { sc_string_from_cstr("prefix:3.14159:suffix"), 7, 14 };
        SwiftOptionalDouble d_ok = sc_Double_init_substring(sub);
        assert(d_ok.is_nil == 0 && fabs(d_ok.value - 3.14159) < 1e-9);
        SwiftSubstring bad_sub = { sc_string_from_cstr(" 3.14 "), 0, 6 };
        SwiftOptionalDouble d_bad = sc_Double_init_substring(bad_sub);
        assert(d_bad.is_nil == 1);

        intptr_t *va_words = (intptr_t *)calloc(4, sizeof(intptr_t));
        sc_VaListBuilder_deallocStorage(4, va_words, NULL);
        printf("[PASS] 3/8 String (SSO, Heap _StringStorage, Substring->Double, VaList)\n");
    }

    /* 4. SwiftUI Runtime Glue & Metal Bridge */
    {
        assert(sc_swift_runtimeSupportsNoncopyableTypes() == true);
        const void *elems[2] = { (const void *)0x111, (const void *)0x222 };
        const void **pack = sc_swift_allocateMetadataPack(elems, 2);
        assert(pack != NULL && pack[0] == (const void *)0x111 && pack[1] == (const void *)0x222);
        free((void *)pack);

        uint64_t layout_header[2] = { 24ULL, 7ULL };
        void *cvw_meta = sc_swift_cvw_allocateGenericValueMetadataWithLayoutString(
            NULL, NULL, layout_header, 0
        );
        assert(cvw_meta != NULL);
        uint64_t src_val[4] = { 10, 20, 30, 0 };
        uint64_t dst_val[4] = { 0, 0, 0, 0 };
        sc_swift_cvw_initWithCopy(dst_val, src_val, cvw_meta);
        assert(dst_val[0] == 10 && dst_val[1] == 20 && dst_val[2] == 30);

        sc_swift_cvw_singlePayloadEnumGeneric_destructiveInjectEnumTag(dst_val, 2, 4, cvw_meta);
        assert(sc_swift_cvw_singlePayloadEnumGeneric_getEnumTag(dst_val, 4, cvw_meta) == 2);

        assert(sc_SwiftUI_AppStorage_Int(42, sc_string_from_cstr("sidebarWidth"), NULL) == 42);

        /* Metal bridge hookup */
        sc_swiftui_register_metal_driver(mock_metal_device, mock_metal_queue);
        void *dev = sc_swiftui_metal_acquire_device();
        void *queue = sc_swiftui_metal_create_command_queue(dev);
        assert(dev == (void *)0xDEAD1000CAFE0001ULL);
        assert(queue == (void *)0xDEAD2000CAFE0002ULL);
        printf("[PASS] 4/8 SwiftUI Runtime Glue (Packs, CVW Layout Strings, AppStorage, Metal Bridge)\n");
    }

    /* 5. Combine */
    {
        uint64_t id1 = sc_CombineIdentifier_init();
        uint64_t id2 = sc_CombineIdentifier_init();
        assert(id2 > id1);

        uint64_t accum = 0;
        SwiftCombineSubject *subj = sc_combine_current_value_create(10);
        SwiftAnyCancellable *sub = sc_combine_subscribe(subj, combine_accum_sink, &accum);
        assert(accum == 10); /* initial value replayed */
        sc_combine_send(subj, 25);
        assert(accum == 35);
        sc_combine_cancel(sub);
        sc_combine_send(subj, 100);
        assert(accum == 35); /* no delivery after cancel */
        printf("[PASS] 5/8 Combine (CombineIdentifier, CurrentValueSubject, AnyCancellable)\n");
    }

    /* 6. Foundation Bridging & Codable Int128 */
    {
        assert(sc_SwiftStdlibVersion_current() == 0x00060400U);
        assert(sc_stdlib_isOSVersionAtLeastOrVariant(26, 0, 0, 0, 0, 0) == true);
        assert(sc_stdlib_isOSVersionAtLeastOrVariant(27, 2, 0, 0, 0, 0) == true);
        assert(sc_stdlib_isOSVersionAtLeastOrVariant(28, 0, 0, 0, 0, 0) == false);

        SwiftHeapObject *imm = sc_heap_alloc(NULL, 32);
        sc_swift_stdlib_immortalize(imm);
        assert(!sc_swift_isUniquelyReferenced_nonNull(imm));
        free(imm);

        ScCodable128Archive arch;
        sc_codable128_init(&arch);
        SwiftInt128 k_in = { 0xCAFEBABE12345678ULL, -42LL };
        sc_KEC_encode_Int128(&arch, k_in, 7);
        SwiftInt128 k_out = sc_KDC_decode_Int128(&arch, 7);
        assert(k_out.low == k_in.low && k_out.high == k_in.high);

        SwiftUInt128 u_in = { 0xFFFFFFFFFFFFFFFFULL, 0x0123456789ABCDEFULL };
        sc_UEC_encode_UInt128(&arch, u_in);
        SwiftUInt128 u_out = sc_UDC_decode_UInt128(&arch);
        assert(u_out.low == u_in.low && u_out.high == u_in.high);
        printf("[PASS] 6/8 Foundation Bridging (StdlibVersion, OSVersion, Immortal, Codable Int128)\n");
    }

    /* 7. Testing & Diagnostics */
    {
        sigjmp_buf env;
        sc_testing_set_trap_recovery(&env);
        if (sigsetjmp(env, 1) == 0) {
            sc_diagnoseUnavailableCodeReached();
            assert(0 && "should have jumped");
        }
        sc_testing_set_trap_recovery(NULL);
        assert(sc_testing_get_unavailable_count() == 1);

        int dummy_err = 99;
        sc_swift_willThrowTypedImpl(&dummy_err, NULL, NULL);
        assert(sc_testing_get_typed_throw_count() == 1);

        sc_testing_reset();
        assert(sc_testing_record_expectation(true, "1 + 1 == 2"));
        assert(!sc_testing_record_expectation(false, "x == 42"));
        assert(sc_testing_failed_count() == 1);
        printf("[PASS] 7/8 Testing & Diagnostics (Unavailable trap, TypedThrow, #expect recorder)\n");
    }

    /* 8. Numerics */
    {
        double dv = 0.0;
        const char *end_d = sc_swift_stdlib_strtod_clocale("1234.5625xyz", &dv);
        assert(end_d != NULL && strcmp(end_d, "xyz") == 0 && fabs(dv - 1234.5625) < 1e-12);
        assert(sc_swift_stdlib_strtod_clocale("not_a_number", &dv) == NULL);

        float fv = 0.0f;
        const char *end_f = sc_swift_stdlib_strtof_clocale("-42.5!", &fv);
        assert(end_f != NULL && *end_f == '!' && fabsf(fv + 42.5f) < 1e-6f);

        uint16_t h_pi = sc_float16_from_float32(3.140625f);
        assert(fabsf(sc_float16_to_float32(h_pi) - 3.140625f) < 1e-4f);

        SwiftInt128 neg_big = { 0ULL, -1LL }; /* -2^64 = -18446744073709551616 */
        SwiftString s128 = sc_int128_description(neg_big);
        char dec_buf[64];
        sc_string_to_utf8(s128, dec_buf, sizeof(dec_buf));
        assert(strcmp(dec_buf, "-18446744073709551616") == 0);
        sc_string_release(s128);

        uint64_t bi_words[2] = { 1ULL, 0x8000000000000000ULL };
        SwiftStaticBigInt bi_neg = { bi_words, 128 };
        assert(sc_static_bigint_signum(bi_neg) == -1);
        printf("[PASS] 8/8 Numerics (C-locale strtod/f, IEEE-754 Float16, Int128, StaticBigInt)\n");
    }

    /* Dynamic symbol lookup sanity check (`dlsym` on mangled Mach-O symbol names) */
    {
        const char *probe_syms[] = {
            "_$ss8DurationV4zeroABvgZ",
            "_$sSa034_makeUniqueAndReserveCapacityIfNotB0yyFyXl_Ts5",
            "_$sSS27unsafeUninitializedCapacity20initializingUTF8WithSSSi_SiSrys5UInt8VGKXEtKcfC",
            "_swift_cvw_allocateGenericValueMetadataWithLayoutString",
            "_$s7Combine0A10IdentifierVACycfC",
            "_$sSo19_SwiftStdlibVersionasE7currentABvgZ",
            "_$ss31_diagnoseUnavailableCodeReacheds5NeverOyF",
            "_swift_stdlib_strtod_clocale",
        };
        for (size_t i = 0; i < sizeof(probe_syms) / sizeof(probe_syms[0]); ++i) {
            void *sym = dlsym(RTLD_DEFAULT, probe_syms[i]);
            assert(sym != NULL);
        }
        printf("[PASS] Dynamic symbol resolution (`dlsym`) verified across all 8 subsystems!\n");
    }

    printf("=== ALL libswiftCore_additions TESTS PASSED ===\n");
    return 0;
}
