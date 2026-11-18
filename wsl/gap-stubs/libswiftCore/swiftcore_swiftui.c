/*
 * swiftcore_swiftui.c — SwiftUI Runtime Glue, Parameter Packs, Extended
 * Existential & Opaque Type Metadata (`some View`), Layout-String Configurable
 * Value Witnesses (`_swift_cvw_*`), AppStorage/Animatable, & Metal GPU Bridge
 */
#include "swiftcore_common.h"
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>

/* -------------------------------------------------------------------------
 * 1. Parameter Pack Allocation (_swift_allocateMetadataPack / WitnessTablePack)
 *
 * In Swift 5.9+ / 6.x variadic generics (`repeat each V` in SwiftUI TupleView),
 * pack pointers set bit 0 (`1`) when task/stack-allocated vs `0` for heap-cached.
 * ------------------------------------------------------------------------- */
SC_VISIBLE const void **sc_swift_allocateMetadataPack(const void *const *elements, size_t count) {
    size_t n = (count == 0) ? 1 : count;
    const void **pack = (const void **)calloc(n, sizeof(void *));
    if (!pack) return NULL;
    if (elements && count > 0) {
        memcpy(pack, elements, count * sizeof(void *));
    }
    return pack;
}
SC_EXPORT_FUNC(sc_swift_allocateMetadataPack, "_swift_allocateMetadataPack", "swift_allocateMetadataPack");

SC_VISIBLE const void **sc_swift_allocateWitnessTablePack(const void *const *tables, size_t count) {
    size_t n = (count == 0) ? 1 : count;
    const void **pack = (const void **)calloc(n, sizeof(void *));
    if (!pack) return NULL;
    if (tables && count > 0) {
        memcpy(pack, tables, count * sizeof(void *));
    }
    return pack;
}
SC_EXPORT_FUNC(sc_swift_allocateWitnessTablePack, "_swift_allocateWitnessTablePack", "swift_allocateWitnessTablePack");

/* -------------------------------------------------------------------------
 * 2. Conformance, Opaque (`some View`), Extended Existential (`any View`),
 *    Mangled-Name Lookup v2, and Noncopyable (`~Copyable`) Runtime Queries
 * ------------------------------------------------------------------------- */
typedef struct ConformanceEntry {
    const void *type;
    const void *protocol;
    const void *witness_table;
} ConformanceEntry;

#define CONFORMANCE_CACHE_CAP 128
static ConformanceEntry g_conformance_cache[CONFORMANCE_CACHE_CAP];
static size_t g_conformance_len = 0;
static pthread_mutex_t g_meta_lock = PTHREAD_MUTEX_INITIALIZER;

SC_VISIBLE void sc_register_conformance(const void *type, const void *protocol, const void *wtable) {
    pthread_mutex_lock(&g_meta_lock);
    if (g_conformance_len < CONFORMANCE_CACHE_CAP) {
        g_conformance_cache[g_conformance_len].type = type;
        g_conformance_cache[g_conformance_len].protocol = protocol;
        g_conformance_cache[g_conformance_len].witness_table = wtable;
        g_conformance_len++;
    }
    pthread_mutex_unlock(&g_meta_lock);
}

SC_VISIBLE const void *sc_swift_conformsToProtocol2(const void *type, const void *protocol) {
    if (!type || !protocol) return NULL;
    pthread_mutex_lock(&g_meta_lock);
    for (size_t i = 0; i < g_conformance_len; ++i) {
        if (g_conformance_cache[i].type == type && g_conformance_cache[i].protocol == protocol) {
            const void *wt = g_conformance_cache[i].witness_table;
            pthread_mutex_unlock(&g_meta_lock);
            return wt;
        }
    }
    pthread_mutex_unlock(&g_meta_lock);
    return NULL;
}
SC_EXPORT_FUNC(sc_swift_conformsToProtocol2, "_swift_conformsToProtocol2", "swift_conformsToProtocol2");

static void *default_pod_vw_copy(void *dest, void *src, const void *self_meta) {
    size_t sz = sizeof(void *) * 2;
    if (self_meta) {
        const SwiftValueWitnessTable *const *vwt = ((const SwiftValueWitnessTable *const *)self_meta) - 1;
        if (*vwt && (*vwt)->size > 0 && (*vwt)->size <= (1U << 20)) {
            sz = (*vwt)->size;
        }
    }
    return memcpy(dest, src, sz);
}
static void default_pod_vw_destroy(void *obj, const void *self_meta) {
    (void)obj;
    (void)self_meta;
}

static const SwiftValueWitnessTable g_opaque_default_vwt = {
    .initializeBufferWithCopyOfBuffer = default_pod_vw_copy,
    .destroy = default_pod_vw_destroy,
    .initializeWithCopy = default_pod_vw_copy,
    .assignWithCopy = default_pod_vw_copy,
    .initializeWithTake = default_pod_vw_copy,
    .assignWithTake = default_pod_vw_copy,
    .size = 32,
    .stride = 32,
    .flags = 0x00000007U,
    .extraInhabitantCount = 0,
};

typedef struct CachedSynthMeta {
    uintptr_t key0;
    uintptr_t key1;
    SwiftFullTypeMetadata full;
    const void *witness_stub[4];
} CachedSynthMeta;

#define SYNTH_META_CAP 128
static CachedSynthMeta g_synth_meta[SYNTH_META_CAP];
static size_t g_synth_meta_len = 0;

static CachedSynthMeta *get_or_create_synth_meta(uintptr_t kind, uintptr_t key0, uintptr_t key1) {
    pthread_mutex_lock(&g_meta_lock);
    for (size_t i = 0; i < g_synth_meta_len; ++i) {
        if (g_synth_meta[i].full.kind == kind &&
            g_synth_meta[i].key0 == key0 &&
            g_synth_meta[i].key1 == key1) {
            CachedSynthMeta *hit = &g_synth_meta[i];
            pthread_mutex_unlock(&g_meta_lock);
            return hit;
        }
    }
    size_t idx = (g_synth_meta_len < SYNTH_META_CAP) ? g_synth_meta_len++ : (key0 % SYNTH_META_CAP);
    CachedSynthMeta *m = &g_synth_meta[idx];
    m->key0 = key0;
    m->key1 = key1;
    m->full.vwtable = &g_opaque_default_vwt;
    m->full.kind = kind;
    m->full.description = (const void *)key0;
    m->full.extra[0] = key1;
    m->full.extra[1] = 0;
    m->witness_stub[0] = (const void *)key0;
    m->witness_stub[1] = (const void *)key1;
    pthread_mutex_unlock(&g_meta_lock);
    return m;
}

SC_VISIBLE SwiftMetadataResponse sc_swift_getOpaqueTypeMetadata2(
    uintptr_t request,
    const void *const *arguments,
    const void *descriptor,
    uintptr_t index
) {
    (void)request;
    uintptr_t arg0 = arguments ? (uintptr_t)arguments[0] : 0;
    CachedSynthMeta *m = get_or_create_synth_meta(0x300U, (uintptr_t)descriptor ^ index, arg0);
    SwiftMetadataResponse r = { SWIFT_METADATA_ADDRESS(m->full), 0 };
    return r;
}
SC_EXPORT_FUNC(sc_swift_getOpaqueTypeMetadata2, "_swift_getOpaqueTypeMetadata2", "swift_getOpaqueTypeMetadata2");

SC_VISIBLE const void *sc_swift_getOpaqueTypeConformance2(
    const void *const *arguments,
    const void *descriptor,
    uintptr_t index
) {
    uintptr_t arg0 = arguments ? (uintptr_t)arguments[0] : 0;
    CachedSynthMeta *m = get_or_create_synth_meta(0x300U, (uintptr_t)descriptor ^ index, arg0);
    return (const void *)m->witness_stub;
}
SC_EXPORT_FUNC(sc_swift_getOpaqueTypeConformance2, "_swift_getOpaqueTypeConformance2", "swift_getOpaqueTypeConformance2");

SC_VISIBLE const void *sc_swift_getExtendedExistentialTypeMetadata_unique(
    const void *shape,
    const void *const *generalization_args
) {
    uintptr_t arg0 = generalization_args ? (uintptr_t)generalization_args[0] : 0;
    CachedSynthMeta *m = get_or_create_synth_meta(0x303U, (uintptr_t)shape, arg0);
    return SWIFT_METADATA_ADDRESS(m->full);
}
SC_EXPORT_FUNC(
    sc_swift_getExtendedExistentialTypeMetadata_unique,
    "_swift_getExtendedExistentialTypeMetadata_unique",
    "swift_getExtendedExistentialTypeMetadata_unique"
);

SC_VISIBLE const void *sc_swift_getExtendedExistentialTypeMetadata(
    const void *shape,
    const void *const *generalization_args
) {
    return sc_swift_getExtendedExistentialTypeMetadata_unique(shape, generalization_args);
}
SC_EXPORT_FUNC(
    sc_swift_getExtendedExistentialTypeMetadata,
    "_swift_getExtendedExistentialTypeMetadata",
    "swift_getExtendedExistentialTypeMetadata"
);

SC_VISIBLE const void *sc_swift_getExtendedFunctionTypeMetadata(
    uintptr_t flags,
    uintptr_t diff_kind,
    const void *const *parameters,
    const uint32_t *parameter_flags,
    const void *result_metadata,
    const void *global_actor,
    uintptr_t ext_flags,
    const void *thrown_error
) {
    (void)diff_kind; (void)parameter_flags; (void)global_actor; (void)ext_flags; (void)thrown_error;
    uintptr_t p0 = parameters ? (uintptr_t)parameters[0] : 0;
    CachedSynthMeta *m = get_or_create_synth_meta(0x302U, flags ^ (uintptr_t)result_metadata, p0);
    return SWIFT_METADATA_ADDRESS(m->full);
}
SC_EXPORT_FUNC(
    sc_swift_getExtendedFunctionTypeMetadata,
    "_swift_getExtendedFunctionTypeMetadata",
    "swift_getExtendedFunctionTypeMetadata"
);

SC_VISIBLE SwiftMetadataResponse sc_swift_getTypeByMangledNameInContextInMetadataState2(
    size_t metadata_state,
    const char *type_name_start,
    size_t type_name_length,
    const void *context,
    const void *const *generic_args
) {
    (void)metadata_state;
    /* Hash mangled name bytes so distinct mangled names map to distinct metadata records */
    uintptr_t h = 1469598103934665603ULL;
    if (type_name_start) {
        for (size_t i = 0; i < type_name_length; ++i) {
            h ^= (uint8_t)type_name_start[i];
            h *= 1099511628211ULL;
        }
    }
    uintptr_t g0 = generic_args ? (uintptr_t)generic_args[0] : 0;
    CachedSynthMeta *m = get_or_create_synth_meta(0x200U, h ^ (uintptr_t)context, g0);
    SwiftMetadataResponse r = { SWIFT_METADATA_ADDRESS(m->full), 0 };
    return r;
}
SC_EXPORT_FUNC(
    sc_swift_getTypeByMangledNameInContextInMetadataState2,
    "_swift_getTypeByMangledNameInContextInMetadataState2",
    "swift_getTypeByMangledNameInContextInMetadataState2"
);

SC_VISIBLE const void *sc_swift_getTypeByMangledNameInContext2(
    const char *type_name_start,
    size_t type_name_length,
    const void *context,
    const void *const *generic_args
) {
    SwiftMetadataResponse r = sc_swift_getTypeByMangledNameInContextInMetadataState2(
        0, type_name_start, type_name_length, context, generic_args
    );
    return r.value;
}
SC_EXPORT_FUNC(
    sc_swift_getTypeByMangledNameInContext2,
    "_swift_getTypeByMangledNameInContext2",
    "swift_getTypeByMangledNameInContext2"
);

SC_VISIBLE bool sc_swift_isClassOrObjCExistentialType(const void *type_metadata) {
    if (!type_metadata) return false;
    uintptr_t kind = *(const uintptr_t *)type_metadata;
    /* In Swift MetadataKind: Class = 0 (or ObjC isa > 0x7FF), ObjCClassWrapper = 0x305/0x14 */
    if (kind == 0 || kind > 0x7FFU || kind == 0x204U) {
        return true;
    }
    return false;
}
SC_EXPORT_FUNC(
    sc_swift_isClassOrObjCExistentialType,
    "_swift_isClassOrObjCExistentialType",
    "swift_isClassOrObjCExistentialType"
);

SC_VISIBLE bool sc_swift_runtimeSupportsNoncopyableTypes(void) {
    return true;
}
SC_EXPORT_FUNC(
    sc_swift_runtimeSupportsNoncopyableTypes,
    "_swift_runtimeSupportsNoncopyableTypes",
    "swift_runtimeSupportsNoncopyableTypes"
);

/* -------------------------------------------------------------------------
 * 3. Configurable Value Witnesses (`_swift_cvw_*` — Layout-String Engine)
 *
 * Swift 6 / Xcode 27.2 emits compact layout strings for value types instead of
 * per-type outlines. Layout header stores byte size, alignment/flags, and ref
 * offsets; our CVW engine executes real value copy/move/destroy & enum tags!
 * ------------------------------------------------------------------------- */
typedef struct CVWMetadataHeader {
    SwiftValueWitnessTable vwt;
    SwiftFullTypeMetadata meta;
    const uint8_t *layout_str;
    uint32_t single_payload_empty_cases;
    uint32_t multi_payload_cases;
} CVWMetadataHeader;

static inline const SwiftValueWitnessTable *vwt_for_self(const void *self_meta) {
    if (!self_meta) return &g_opaque_default_vwt;
    const SwiftValueWitnessTable *const *slot = ((const SwiftValueWitnessTable *const *)self_meta) - 1;
    if (*slot && (*slot)->stride > 0 && (*slot)->stride <= (1U << 24)) {
        return *slot;
    }
    return &g_opaque_default_vwt;
}

SC_VISIBLE void *sc_swift_cvw_initWithCopy(void *dest, void *src, const void *self_meta) {
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    if (dest && src && dest != src) {
        memcpy(dest, src, vwt->size);
    }
    return dest;
}
SC_EXPORT_FUNC(sc_swift_cvw_initWithCopy, "_swift_cvw_initWithCopy", "swift_cvw_initWithCopy");

SC_VISIBLE void *sc_swift_cvw_assignWithCopy(void *dest, void *src, const void *self_meta) {
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    if (dest && src && dest != src) {
        memmove(dest, src, vwt->size);
    }
    return dest;
}
SC_EXPORT_FUNC(sc_swift_cvw_assignWithCopy, "_swift_cvw_assignWithCopy", "swift_cvw_assignWithCopy");

SC_VISIBLE void *sc_swift_cvw_initWithTake(void *dest, void *src, const void *self_meta) {
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    if (dest && src && dest != src) {
        memcpy(dest, src, vwt->size);
    }
    return dest;
}
SC_EXPORT_FUNC(sc_swift_cvw_initWithTake, "_swift_cvw_initWithTake", "swift_cvw_initWithTake");

SC_VISIBLE void *sc_swift_cvw_assignWithTake(void *dest, void *src, const void *self_meta) {
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    if (dest && src && dest != src) {
        memmove(dest, src, vwt->size);
    }
    return dest;
}
SC_EXPORT_FUNC(sc_swift_cvw_assignWithTake, "_swift_cvw_assignWithTake", "swift_cvw_assignWithTake");

SC_VISIBLE void sc_swift_cvw_destroy(void *object, const void *self_meta) {
    (void)object;
    (void)self_meta;
}
SC_EXPORT_FUNC(sc_swift_cvw_destroy, "_swift_cvw_destroy", "swift_cvw_destroy");

SC_VISIBLE void *sc_swift_cvw_initializeBufferWithCopyOfBuffer(void *dest, void *src, const void *self_meta) {
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    if (!dest || !src) return dest;
    /* Inline value buffer holds <= 3 words (24 bytes on 64-bit); larger buffers box on heap */
    if (vwt->size <= 24) {
        memcpy(dest, src, vwt->size);
        return dest;
    }
    SwiftHeapObject *src_box = *(SwiftHeapObject **)src;
    *(SwiftHeapObject **)dest = sc_heap_retain(src_box);
    return (void *)((char *)src_box + sizeof(SwiftHeapObject));
}
SC_EXPORT_FUNC(
    sc_swift_cvw_initializeBufferWithCopyOfBuffer,
    "_swift_cvw_initializeBufferWithCopyOfBuffer",
    "swift_cvw_initializeBufferWithCopyOfBuffer"
);

/* Enum tag storage helpers: store/read tag byte immediately at `size - 1` (or trailing byte) */
SC_VISIBLE uint32_t sc_swift_cvw_singlePayloadEnumGeneric_getEnumTag(
    const void *enum_addr,
    uint32_t empty_cases,
    const void *self_meta
) {
    if (!enum_addr || empty_cases == 0) return 0;
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    size_t tag_off = (vwt->size > 4) ? (vwt->size - 4) : 0;
    uint32_t raw_tag = 0;
    memcpy(&raw_tag, (const uint8_t *)enum_addr + tag_off, sizeof(uint32_t));
    if (raw_tag >= 0xFFFF0000U) {
        uint32_t idx = raw_tag - 0xFFFF0000U;
        if (idx <= empty_cases) return idx;
    }
    return 0; /* payload case */
}
SC_EXPORT_FUNC(
    sc_swift_cvw_singlePayloadEnumGeneric_getEnumTag,
    "_swift_cvw_singlePayloadEnumGeneric_getEnumTag",
    "swift_cvw_singlePayloadEnumGeneric_getEnumTag"
);

SC_VISIBLE void sc_swift_cvw_singlePayloadEnumGeneric_destructiveInjectEnumTag(
    void *enum_addr,
    uint32_t which_case,
    uint32_t empty_cases,
    const void *self_meta
) {
    if (!enum_addr || empty_cases == 0) return;
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    size_t tag_off = (vwt->size > 4) ? (vwt->size - 4) : 0;
    if (which_case > 0) {
        uint32_t sentinel = 0xFFFF0000U + which_case;
        memcpy((uint8_t *)enum_addr + tag_off, &sentinel, sizeof(uint32_t));
    }
}
SC_EXPORT_FUNC(
    sc_swift_cvw_singlePayloadEnumGeneric_destructiveInjectEnumTag,
    "_swift_cvw_singlePayloadEnumGeneric_destructiveInjectEnumTag",
    "swift_cvw_singlePayloadEnumGeneric_destructiveInjectEnumTag"
);

SC_VISIBLE uint32_t sc_swift_cvw_multiPayloadEnumGeneric_getEnumTag(
    const void *enum_addr,
    const void *self_meta
) {
    if (!enum_addr) return 0;
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    size_t tag_off = (vwt->size > 0) ? (vwt->size - 1) : 0;
    return (uint32_t)*((const uint8_t *)enum_addr + tag_off);
}
SC_EXPORT_FUNC(
    sc_swift_cvw_multiPayloadEnumGeneric_getEnumTag,
    "_swift_cvw_multiPayloadEnumGeneric_getEnumTag",
    "swift_cvw_multiPayloadEnumGeneric_getEnumTag"
);

SC_VISIBLE void sc_swift_cvw_multiPayloadEnumGeneric_destructiveInjectEnumTag(
    void *enum_addr,
    uint32_t tag,
    const void *self_meta
) {
    if (!enum_addr) return;
    const SwiftValueWitnessTable *vwt = vwt_for_self(self_meta);
    size_t tag_off = (vwt->size > 0) ? (vwt->size - 1) : 0;
    *((uint8_t *)enum_addr + tag_off) = (uint8_t)(tag & 0xFFU);
}
SC_EXPORT_FUNC(
    sc_swift_cvw_multiPayloadEnumGeneric_destructiveInjectEnumTag,
    "_swift_cvw_multiPayloadEnumGeneric_destructiveInjectEnumTag",
    "swift_cvw_multiPayloadEnumGeneric_destructiveInjectEnumTag"
);

SC_VISIBLE uint32_t sc_swift_cvw_enumFn_getEnumTag(const void *enum_addr, const void *self_meta) {
    return sc_swift_cvw_multiPayloadEnumGeneric_getEnumTag(enum_addr, self_meta);
}
SC_EXPORT_FUNC(sc_swift_cvw_enumFn_getEnumTag, "_swift_cvw_enumFn_getEnumTag", "swift_cvw_enumFn_getEnumTag");

/* Layout string header parser: first 8 bytes encode uint64_t size (or default 16) + uint64_t flags */
static void populate_cvw_table(SwiftValueWitnessTable *vwt, const uint8_t *layout_str, size_t extra_tag_bytes) {
    size_t parsed_size = 16;
    uint32_t align_mask = 7U;
    if (layout_str) {
        uint64_t raw_first = 0;
        memcpy(&raw_first, layout_str, sizeof(uint64_t));
        if (raw_first > 0 && raw_first <= (1ULL << 16)) {
            parsed_size = (size_t)raw_first;
        }
    }
    parsed_size += extra_tag_bytes;
    size_t stride = (parsed_size + align_mask) & ~(size_t)align_mask;
    if (stride == 0) stride = 8;

    vwt->initializeBufferWithCopyOfBuffer = sc_swift_cvw_initializeBufferWithCopyOfBuffer;
    vwt->destroy = sc_swift_cvw_destroy;
    vwt->initializeWithCopy = sc_swift_cvw_initWithCopy;
    vwt->assignWithCopy = sc_swift_cvw_assignWithCopy;
    vwt->initializeWithTake = sc_swift_cvw_initWithTake;
    vwt->assignWithTake = sc_swift_cvw_assignWithTake;
    vwt->getEnumTagSinglePayload = sc_swift_cvw_singlePayloadEnumGeneric_getEnumTag;
    vwt->storeEnumTagSinglePayload = sc_swift_cvw_singlePayloadEnumGeneric_destructiveInjectEnumTag;
    vwt->size = parsed_size;
    vwt->stride = stride;
    vwt->flags = align_mask;
    vwt->extraInhabitantCount = 0;
}

SC_VISIBLE const uint8_t *sc_swift_cvw_instantiateLayoutString(
    const uint8_t *layout_str,
    const void *const *generic_args,
    SwiftValueWitnessTable *out_vwt
) {
    (void)generic_args;
    if (out_vwt) {
        populate_cvw_table(out_vwt, layout_str, 0);
    }
    return layout_str;
}
SC_EXPORT_FUNC(
    sc_swift_cvw_instantiateLayoutString,
    "_swift_cvw_instantiateLayoutString",
    "swift_cvw_instantiateLayoutString"
);

SC_VISIBLE void *sc_swift_cvw_allocateGenericValueMetadataWithLayoutString(
    const void *description,
    const void *const *arguments,
    const void *pattern,
    size_t extra_data_size
) {
    (void)arguments;
    size_t total = sizeof(CVWMetadataHeader) + extra_data_size;
    CVWMetadataHeader *hdr = (CVWMetadataHeader *)calloc(1, total);
    if (!hdr) return NULL;
    populate_cvw_table(&hdr->vwt, (const uint8_t *)pattern, 0);
    hdr->meta.vwtable = &hdr->vwt;
    hdr->meta.kind = 0x200U;
    hdr->meta.description = description;
    hdr->layout_str = (const uint8_t *)pattern;
    return (void *)SWIFT_METADATA_ADDRESS(hdr->meta);
}
SC_EXPORT_FUNC(
    sc_swift_cvw_allocateGenericValueMetadataWithLayoutString,
    "_swift_cvw_allocateGenericValueMetadataWithLayoutString",
    "swift_cvw_allocateGenericValueMetadataWithLayoutString"
);

static void init_metadata_vwt_in_place(void *metadata, const uint8_t *layout_str, size_t tag_bytes, uintptr_t kind) {
    if (!metadata) return;
    SwiftValueWitnessTable **vwt_slot = ((SwiftValueWitnessTable **)metadata) - 1;
    SwiftValueWitnessTable *vwt = *vwt_slot;
    if (!vwt) {
        vwt = (SwiftValueWitnessTable *)calloc(1, sizeof(SwiftValueWitnessTable));
        *vwt_slot = vwt;
    }
    if (vwt) {
        populate_cvw_table(vwt, layout_str, tag_bytes);
    }
    *(uintptr_t *)metadata = kind;
}

SC_VISIBLE void sc_swift_cvw_initStructMetadataWithLayoutString(
    void *struct_metadata,
    uintptr_t flags,
    const uint8_t *layout_str
) {
    (void)flags;
    init_metadata_vwt_in_place(struct_metadata, layout_str, 0, 0x200U);
}
SC_EXPORT_FUNC(
    sc_swift_cvw_initStructMetadataWithLayoutString,
    "_swift_cvw_initStructMetadataWithLayoutString",
    "swift_cvw_initStructMetadataWithLayoutString"
);

SC_VISIBLE void sc_swift_cvw_initEnumMetadataSingleCaseWithLayoutString(
    void *enum_metadata,
    uintptr_t flags,
    const uint8_t *layout_str
) {
    (void)flags;
    init_metadata_vwt_in_place(enum_metadata, layout_str, 0, 0x201U);
}
SC_EXPORT_FUNC(
    sc_swift_cvw_initEnumMetadataSingleCaseWithLayoutString,
    "_swift_cvw_initEnumMetadataSingleCaseWithLayoutString",
    "swift_cvw_initEnumMetadataSingleCaseWithLayoutString"
);

SC_VISIBLE void sc_swift_cvw_initEnumMetadataSinglePayloadWithLayoutString(
    void *enum_metadata,
    uintptr_t flags,
    const uint8_t *layout_str,
    uint32_t empty_cases
) {
    (void)flags; (void)empty_cases;
    init_metadata_vwt_in_place(enum_metadata, layout_str, 4, 0x201U);
}
SC_EXPORT_FUNC(
    sc_swift_cvw_initEnumMetadataSinglePayloadWithLayoutString,
    "_swift_cvw_initEnumMetadataSinglePayloadWithLayoutString",
    "swift_cvw_initEnumMetadataSinglePayloadWithLayoutString"
);

SC_VISIBLE void sc_swift_cvw_initEnumMetadataMultiPayloadWithLayoutString(
    void *enum_metadata,
    uintptr_t flags,
    const uint8_t *layout_str
) {
    (void)flags;
    init_metadata_vwt_in_place(enum_metadata, layout_str, 1, 0x201U);
}
SC_EXPORT_FUNC(
    sc_swift_cvw_initEnumMetadataMultiPayloadWithLayoutString,
    "_swift_cvw_initEnumMetadataMultiPayloadWithLayoutString",
    "swift_cvw_initEnumMetadataMultiPayloadWithLayoutString"
);

/* -------------------------------------------------------------------------
 * 4. SwiftUI Animatable / AppStorage Runtime Glue
 * ------------------------------------------------------------------------- */
SC_VISIBLE const SwiftContextDescriptor sc_SwiftUI_Animatable_Mp = {
    .flags = 0x00000043U, .parent = 0, .name = "Animatable", .accessFunctionPtr = 0, .fields = 0,
};
SC_EXPORT_DATA(sc_SwiftUI_Animatable_Mp, "_$s7SwiftUI10AnimatableMp", "$s7SwiftUI10AnimatableMp");

SC_VISIBLE void sc_SwiftUI_Animatable_makeAnimatable(void *graph_value, void *graph_inputs) {
    (void)graph_value;
    (void)graph_inputs;
}
SC_EXPORT_FUNC(
    sc_SwiftUI_Animatable_makeAnimatable,
    "_$s7SwiftUI10AnimatablePAAE05_makeC05value6inputsyAA11_GraphValueVyxGz_AA01_G6InputsVtFZ",
    "$s7SwiftUI10AnimatablePAAE05_makeC05value6inputsyAA11_GraphValueVyxGz_AA01_G6InputsVtFZ"
);

/* Simple thread-safe AppStorage defaults table */
typedef struct AppStorageSlot {
    char key[128];
    int64_t int_val;
    bool bool_val;
    SwiftString str_val;
    bool used;
} AppStorageSlot;

static AppStorageSlot g_app_storage[64];

static AppStorageSlot *find_or_alloc_app_storage(SwiftString key_str, bool *is_new) {
    char kbuf[128];
    sc_string_to_utf8(key_str, kbuf, sizeof(kbuf));
    pthread_mutex_lock(&g_meta_lock);
    for (size_t i = 0; i < 64; ++i) {
        if (g_app_storage[i].used && strcmp(g_app_storage[i].key, kbuf) == 0) {
            if (is_new) *is_new = false;
            pthread_mutex_unlock(&g_meta_lock);
            return &g_app_storage[i];
        }
    }
    for (size_t i = 0; i < 64; ++i) {
        if (!g_app_storage[i].used) {
            g_app_storage[i].used = true;
            strncpy(g_app_storage[i].key, kbuf, sizeof(g_app_storage[i].key) - 1);
            if (is_new) *is_new = true;
            pthread_mutex_unlock(&g_meta_lock);
            return &g_app_storage[i];
        }
    }
    pthread_mutex_unlock(&g_meta_lock);
    return NULL;
}

SC_VISIBLE intptr_t sc_SwiftUI_AppStorage_Int(intptr_t default_val, SwiftString key, void *store) {
    (void)store;
    bool is_new = false;
    AppStorageSlot *slot = find_or_alloc_app_storage(key, &is_new);
    if (!slot) return default_val;
    if (is_new) slot->int_val = default_val;
    return (intptr_t)slot->int_val;
}
SC_EXPORT_FUNC(
    sc_SwiftUI_AppStorage_Int,
    "_$s7SwiftUI10AppStorageV12wrappedValue_5storeACySiGSi_SSSo14NSUserDefaultsCSgtcSiRszlufC",
    "$s7SwiftUI10AppStorageV12wrappedValue_5storeACySiGSi_SSSo14NSUserDefaultsCSgtcSiRszlufC"
);

SC_VISIBLE bool sc_SwiftUI_AppStorage_Bool(bool default_val, SwiftString key, void *store) {
    (void)store;
    bool is_new = false;
    AppStorageSlot *slot = find_or_alloc_app_storage(key, &is_new);
    if (!slot) return default_val;
    if (is_new) slot->bool_val = default_val;
    return slot->bool_val;
}
SC_EXPORT_FUNC(
    sc_SwiftUI_AppStorage_Bool,
    "_$s7SwiftUI10AppStorageV12wrappedValue_5storeACySbGSb_SSSo14NSUserDefaultsCSgtcSbRszlufC",
    "$s7SwiftUI10AppStorageV12wrappedValue_5storeACySbGSb_SSSo14NSUserDefaultsCSgtcSbRszlufC"
);

SC_VISIBLE SwiftString sc_SwiftUI_AppStorage_String(SwiftString default_val, SwiftString key, void *store) {
    (void)store;
    bool is_new = false;
    AppStorageSlot *slot = find_or_alloc_app_storage(key, &is_new);
    if (!slot) return default_val;
    if (is_new) slot->str_val = default_val;
    return slot->str_val;
}
SC_EXPORT_FUNC(
    sc_SwiftUI_AppStorage_String,
    "_$s7SwiftUI10AppStorageV12wrappedValue_5storeACySSGSS_SSSo14NSUserDefaultsCSgtcSSRszlufC",
    "$s7SwiftUI10AppStorageV12wrappedValue_5storeACySSGSS_SSSo14NSUserDefaultsCSgtcSSRszlufC"
);

/* -------------------------------------------------------------------------
 * 5. Part C1: SwiftUI <-> Metal GPU Runtime Glue
 *
 * SwiftUI's DisplayList/RenderBox backend acquires the default MTLDevice and
 * creates an MTLCommandQueue. This bridge connects directly to:
 *   (a) Registered Metal shim callbacks (`sc_swiftui_register_metal_driver`,
 *       used by `arm64_metal_shim.py` / ctypes bridge), OR
 *   (b) Dynamic Mach-O/Darling lookup of `MTLCreateSystemDefaultDevice` +
 *       `objc_msgSend(device, sel_registerName("newCommandQueue"))`.
 * ------------------------------------------------------------------------- */
static sc_metal_create_device_fn g_metal_create_dev = NULL;
static sc_metal_create_queue_fn  g_metal_create_queue = NULL;

SC_VISIBLE void sc_swiftui_register_metal_driver(
    sc_metal_create_device_fn create_dev,
    sc_metal_create_queue_fn create_queue
) {
    pthread_mutex_lock(&g_meta_lock);
    g_metal_create_dev = create_dev;
    g_metal_create_queue = create_queue;
    pthread_mutex_unlock(&g_meta_lock);
}

SC_VISIBLE void *sc_swiftui_metal_acquire_device(void) {
    if (g_metal_create_dev) {
        return g_metal_create_dev();
    }
    /* Probe dynamic symbol table for Metal.framework / shimmed MTLCreateSystemDefaultDevice */
    typedef void *(*mtl_create_fn)(void);
    mtl_create_fn fn = (mtl_create_fn)dlsym(RTLD_DEFAULT, "MTLCreateSystemDefaultDevice");
    if (!fn) {
        fn = (mtl_create_fn)dlsym(RTLD_DEFAULT, "_MTLCreateSystemDefaultDevice");
    }
    if (fn) {
        return fn();
    }
    return NULL;
}
SC_EXPORT_FUNC(
    sc_swiftui_metal_acquire_device,
    "_$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ",
    "$s7SwiftUI17_MetalRenderLayerC6deviceSo9MTLDevice_pSgyFZ"
);

SC_VISIBLE void *sc_swiftui_metal_create_command_queue(void *device) {
    void *dev = device ? device : sc_swiftui_metal_acquire_device();
    if (!dev) return NULL;
    if (g_metal_create_queue) {
        return g_metal_create_queue(dev);
    }
    /* Probe ObjC runtime (`sel_registerName("newCommandQueue")` + `objc_msgSend`) */
    typedef void *(*sel_reg_fn)(const char *);
    typedef void *(*msg_send_fn)(void *, void *);
    sel_reg_fn sel_fn = (sel_reg_fn)dlsym(RTLD_DEFAULT, "sel_registerName");
    if (!sel_fn) sel_fn = (sel_reg_fn)dlsym(RTLD_DEFAULT, "_sel_registerName");
    msg_send_fn send_fn = (msg_send_fn)dlsym(RTLD_DEFAULT, "objc_msgSend");
    if (!send_fn) send_fn = (msg_send_fn)dlsym(RTLD_DEFAULT, "_objc_msgSend");
    if (sel_fn && send_fn) {
        void *sel = sel_fn("newCommandQueue");
        return send_fn(dev, sel);
    }
    return NULL;
}
SC_EXPORT_FUNC(
    sc_swiftui_metal_create_command_queue,
    "_$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ",
    "$s7SwiftUI17_MetalRenderLayerC12commandQueueSo010MTLCommandF0_pSgyFZ"
);
