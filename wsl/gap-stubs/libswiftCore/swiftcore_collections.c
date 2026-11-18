/*
 * swiftcore_collections.c — Swift Array, ContiguousArray, _ArrayBuffer,
 * _ContiguousArrayBuffer, EnumeratedSequence, Inline/FixedArray Metadata,
 * and Copy-on-Write Reference Uniqueness Runtime
 *
 * Implements real reference-counted contiguous buffer storage matching Apple's
 * stdlib/public/core/ArrayBody.swift & ContiguousArrayBuffer.swift ABI.
 */
#include "swiftcore_common.h"

/* -------------------------------------------------------------------------
 * Swift HeapObject Allocation & InlineRefCounts Uniqueness Engine
 * ------------------------------------------------------------------------- */
SC_VISIBLE SwiftHeapObject *sc_heap_alloc(const void *metadata, size_t total_bytes) {
    size_t sz = (total_bytes < sizeof(SwiftHeapObject)) ? sizeof(SwiftHeapObject) : total_bytes;
    sz = (sz + 15U) & ~15U;
    SwiftHeapObject *obj = (SwiftHeapObject *)calloc(1, sz);
    if (!obj) return NULL;
    obj->metadata = metadata;
    obj->refCounts = SWIFT_REFCOUNT_INIT_SINGLE; /* 1 strong ref (extra == 0) */
    return obj;
}

SC_VISIBLE SwiftHeapObject *sc_heap_retain(SwiftHeapObject *obj) {
    if (!obj) return NULL;
    /* Tagged / ObjC small pointers have high bit or low bit set */
    uintptr_t raw = (uintptr_t)obj;
    if ((raw & 0x8000000000000001ULL) != 0) return obj;
    uint64_t rc = __atomic_load_n(&obj->refCounts, __ATOMIC_RELAXED);
    if ((rc & SWIFT_REFCOUNT_IMMORTAL) == SWIFT_REFCOUNT_IMMORTAL) return obj;
    __atomic_add_fetch(&obj->refCounts, SWIFT_REFCOUNT_STRONG_ONE, __ATOMIC_RELAXED);
    return obj;
}

SC_VISIBLE void sc_heap_release(SwiftHeapObject *obj) {
    if (!obj) return;
    uintptr_t raw = (uintptr_t)obj;
    if ((raw & 0x8000000000000001ULL) != 0) return;
    uint64_t rc = __atomic_load_n(&obj->refCounts, __ATOMIC_ACQUIRE);
    if ((rc & SWIFT_REFCOUNT_IMMORTAL) == SWIFT_REFCOUNT_IMMORTAL) return;
    uint64_t extra = (rc & SWIFT_REFCOUNT_STRONG_MASK) >> SWIFT_REFCOUNT_STRONG_SHIFT;
    if (extra > 0) {
        __atomic_sub_fetch(&obj->refCounts, SWIFT_REFCOUNT_STRONG_ONE, __ATOMIC_RELEASE);
    } else {
        free(obj);
    }
}

/* _swift_isUniquelyReferenced_nonNull */
SC_VISIBLE bool sc_swift_isUniquelyReferenced_nonNull(const void *object) {
    if (!object) return false;
    uintptr_t raw = (uintptr_t)object;
    /* Tagged pointers or ObjC bridge tagged pointers are shared/immortal */
    if ((raw & 0x8000000000000007ULL) != 0) return false;
    const SwiftHeapObject *hdr = (const SwiftHeapObject *)object;
    uint64_t rc = __atomic_load_n(&hdr->refCounts, __ATOMIC_ACQUIRE);
    if ((rc & SWIFT_REFCOUNT_IMMORTAL) == SWIFT_REFCOUNT_IMMORTAL) return false;
    if ((rc & SWIFT_REFCOUNT_SLOW_BIT) != 0) return false;
    uint64_t extra = (rc & SWIFT_REFCOUNT_STRONG_MASK) >> SWIFT_REFCOUNT_STRONG_SHIFT;
    return extra == 0;
}
SC_EXPORT_FUNC(sc_swift_isUniquelyReferenced_nonNull, "_swift_isUniquelyReferenced_nonNull", "swift_isUniquelyReferenced_nonNull");

/* _swift_isUniquelyReferenced (nullable Optional<AnyObject>) */
SC_VISIBLE bool sc_swift_isUniquelyReferenced(const void *object) {
    if (!object) return false;
    return sc_swift_isUniquelyReferenced_nonNull(object);
}
SC_EXPORT_FUNC(sc_swift_isUniquelyReferenced, "_swift_isUniquelyReferenced", "swift_isUniquelyReferenced");

/* _swift_isUniquelyReferenced_nonNull_bridgeObject */
SC_VISIBLE bool sc_swift_isUniquelyReferenced_nonNull_bridgeObject(uintptr_t bits) {
    /* BridgeObject masks spare ObjC bits in top bit (0x8000...) and low tag bits (0x7) */
    if ((bits & 0x4000000000000000ULL) != 0) {
        /* Tagged ObjC / immortal empty array storage */
        return false;
    }
    uintptr_t ptr = bits & 0x00007FFFFFFFFFF8ULL;
    if (ptr == 0) return false;
    return sc_swift_isUniquelyReferenced_nonNull((const void *)ptr);
}
SC_EXPORT_FUNC(sc_swift_isUniquelyReferenced_nonNull_bridgeObject, "_swift_isUniquelyReferenced_nonNull_bridgeObject", "swift_isUniquelyReferenced_nonNull_bridgeObject");

/* -------------------------------------------------------------------------
 * Empty Immortal Static Array Singleton (__StaticArrayStorage)
 * ------------------------------------------------------------------------- */
SC_VISIBLE const uintptr_t sc_StaticArrayStorage_CN[4] = {
    0x0U, /* Class metadata */
    0x0U,
    0x0U,
    0x0U,
};
SC_EXPORT_DATA(sc_StaticArrayStorage_CN, "_$ss20__StaticArrayStorageCN", "$ss20__StaticArrayStorageCN");

static SwiftArrayStorage g_empty_array_singleton = {
    .header = { .metadata = &sc_StaticArrayStorage_CN, .refCounts = SWIFT_REFCOUNT_IMMORTAL },
    .count = 0,
    .capacityAndFlags = 0,
};

static inline intptr_t sc_growth_capacity(intptr_t old_cap, intptr_t min_cap, bool grow_for_append) {
    if (min_cap <= 0) return 0;
    if (!grow_for_append) return min_cap;
    intptr_t doubled = (old_cap > 0) ? (old_cap * 2) : 2;
    return (doubled > min_cap) ? doubled : min_cap;
}

SC_VISIBLE SwiftArrayStorage *sc_array_alloc_buffer(intptr_t capacity) {
    if (capacity <= 0) {
        return &g_empty_array_singleton;
    }
    size_t bytes = sizeof(SwiftArrayStorage) + (size_t)capacity * sizeof(void *);
    SwiftArrayStorage *buf = (SwiftArrayStorage *)sc_heap_alloc(&sc_StaticArrayStorage_CN, bytes);
    if (!buf) return &g_empty_array_singleton;
    buf->count = 0;
    buf->capacityAndFlags = ((uintptr_t)capacity << 1);
    return buf;
}

static inline intptr_t sc_array_capacity(const SwiftArrayStorage *buf) {
    if (!buf) return 0;
    return (intptr_t)(buf->capacityAndFlags >> 1);
}

/* Reallocate/copy helper implementing Swift's AnyObject-specialized (`yXl_Ts5`) COW semantics */
static SwiftArrayStorage *sc_consume_and_create_new(
    SwiftArrayStorage *old_buf,
    bool buffer_is_unique,
    intptr_t minimum_capacity,
    bool grow_for_append
) {
    intptr_t old_count = old_buf ? old_buf->count : 0;
    intptr_t old_cap = sc_array_capacity(old_buf);
    intptr_t target_cap = sc_growth_capacity(old_cap, minimum_capacity, grow_for_append);
    if (target_cap < old_count) target_cap = old_count;

    SwiftArrayStorage *new_buf = sc_array_alloc_buffer(target_cap);
    if (new_buf != &g_empty_array_singleton && old_buf && old_count > 0) {
        memcpy(new_buf->elements, old_buf->elements, (size_t)old_count * sizeof(void *));
        new_buf->count = old_count;
        if (!buffer_is_unique) {
            /* Retain elements when cloning a shared buffer */
            for (intptr_t i = 0; i < old_count; ++i) {
                if (new_buf->elements[i]) {
                    sc_heap_retain((SwiftHeapObject *)new_buf->elements[i]);
                }
            }
        }
    }
    if (buffer_is_unique && old_buf && old_buf != &g_empty_array_singleton) {
        /* Elements were moved (taken) into new_buf; release only the old shell */
        sc_heap_release(&old_buf->header);
    } else if (old_buf && old_buf != &g_empty_array_singleton) {
        sc_heap_release(&old_buf->header);
    }
    return new_buf;
}

/* -------------------------------------------------------------------------
 * Exported Array / ContiguousArray / _ArrayBuffer Specialized Symbols
 * (In Swift ABI, mutating Array methods receive `SwiftArrayStorage **self_slot`
 * in `swiftself` or last/first parameter; we accept `SwiftArrayStorage **self_slot`.)
 * ------------------------------------------------------------------------- */

SC_VISIBLE SwiftArrayStorage *sc_ArrayBuffer_consumeAndCreateNew(
    bool buffer_is_unique,
    intptr_t minimum_capacity,
    bool grow_for_append,
    SwiftArrayStorage *self_buf
) {
    return sc_consume_and_create_new(self_buf, buffer_is_unique, minimum_capacity, grow_for_append);
}
SC_EXPORT_FUNC(
    sc_ArrayBuffer_consumeAndCreateNew,
    "_$ss12_ArrayBufferV20_consumeAndCreateNew14bufferIsUnique15minimumCapacity13growForAppendAByxGSb_SiSbtFyXl_Ts5",
    "$ss12_ArrayBufferV20_consumeAndCreateNew14bufferIsUnique15minimumCapacity13growForAppendAByxGSb_SiSbtFyXl_Ts5"
);

SC_VISIBLE SwiftArrayStorage *sc_ContiguousArrayBuffer_consumeAndCreateNew(
    bool buffer_is_unique,
    intptr_t minimum_capacity,
    bool grow_for_append,
    SwiftArrayStorage *self_buf
) {
    return sc_consume_and_create_new(self_buf, buffer_is_unique, minimum_capacity, grow_for_append);
}
SC_EXPORT_FUNC(
    sc_ContiguousArrayBuffer_consumeAndCreateNew,
    "_$ss22_ContiguousArrayBufferV20_consumeAndCreateNew14bufferIsUnique15minimumCapacity13growForAppendAByxGSb_SiSbtFyXl_Ts5",
    "$ss22_ContiguousArrayBufferV20_consumeAndCreateNew14bufferIsUnique15minimumCapacity13growForAppendAByxGSb_SiSbtFyXl_Ts5"
);

SC_VISIBLE void sc_Array_createNewBuffer(
    bool buffer_is_unique,
    intptr_t minimum_capacity,
    bool grow_for_append,
    SwiftArrayStorage **self_slot
) {
    if (!self_slot) return;
    *self_slot = sc_consume_and_create_new(*self_slot, buffer_is_unique, minimum_capacity, grow_for_append);
}
SC_EXPORT_FUNC(
    sc_Array_createNewBuffer,
    "_$sSa16_createNewBuffer14bufferIsUnique15minimumCapacity13growForAppendySb_SiSbtFyXl_Ts5",
    "$sSa16_createNewBuffer14bufferIsUnique15minimumCapacity13growForAppendySb_SiSbtFyXl_Ts5"
);

SC_VISIBLE void sc_Array_makeUniqueAndReserveCapacityIfNotUnique(SwiftArrayStorage **self_slot) {
    if (!self_slot) return;
    SwiftArrayStorage *cur = *self_slot;
    bool unique = cur && sc_swift_isUniquelyReferenced_nonNull(cur);
    intptr_t min_cap = (cur ? cur->count : 0) + 1;
    if (!unique || sc_array_capacity(cur) < min_cap) {
        *self_slot = sc_consume_and_create_new(cur, unique, min_cap, true);
    }
}
SC_EXPORT_FUNC(
    sc_Array_makeUniqueAndReserveCapacityIfNotUnique,
    "_$sSa034_makeUniqueAndReserveCapacityIfNotB0yyFyXl_Ts5",
    "$sSa034_makeUniqueAndReserveCapacityIfNotB0yyFyXl_Ts5"
);

SC_VISIBLE void sc_ContiguousArray_makeUniqueAndReserveCapacityIfNotUnique(SwiftArrayStorage **self_slot) {
    sc_Array_makeUniqueAndReserveCapacityIfNotUnique(self_slot);
}
SC_EXPORT_FUNC(
    sc_ContiguousArray_makeUniqueAndReserveCapacityIfNotUnique,
    "_$ss15ContiguousArrayV034_makeUniqueAndReserveCapacityIfNotD0yyFyXl_Ts5",
    "$ss15ContiguousArrayV034_makeUniqueAndReserveCapacityIfNotD0yyFyXl_Ts5"
);

SC_VISIBLE void sc_Array_appendElementAssumeUniqueAndCapacity(
    intptr_t old_count,
    void *new_element,
    SwiftArrayStorage **self_slot
) {
    if (!self_slot || !*self_slot) return;
    SwiftArrayStorage *buf = *self_slot;
    if (old_count >= sc_array_capacity(buf)) {
        buf = sc_consume_and_create_new(buf, true, old_count + 1, true);
        *self_slot = buf;
    }
    buf->elements[old_count] = new_element;
    buf->count = old_count + 1;
}
SC_EXPORT_FUNC(
    sc_Array_appendElementAssumeUniqueAndCapacity,
    "_$sSa37_appendElementAssumeUniqueAndCapacity_03newB0ySi_xntFyXl_Ts5",
    "$sSa37_appendElementAssumeUniqueAndCapacity_03newB0ySi_xntFyXl_Ts5"
);

SC_VISIBLE void sc_ContiguousArray_appendElementAssumeUniqueAndCapacity(
    intptr_t old_count,
    void *new_element,
    SwiftArrayStorage **self_slot
) {
    sc_Array_appendElementAssumeUniqueAndCapacity(old_count, new_element, self_slot);
}
SC_EXPORT_FUNC(
    sc_ContiguousArray_appendElementAssumeUniqueAndCapacity,
    "_$ss15ContiguousArrayV37_appendElementAssumeUniqueAndCapacity_03newD0ySi_xntFyXl_Ts5",
    "$ss15ContiguousArrayV37_appendElementAssumeUniqueAndCapacity_03newD0ySi_xntFyXl_Ts5"
);

SC_VISIBLE void sc_ContiguousArray_endMutation(SwiftArrayStorage **self_slot) {
    /* Marks end of COW inout mutation scope (compiler barrier in Swift stdlib) */
    (void)self_slot;
    __atomic_signal_fence(__ATOMIC_SEQ_CST);
}
SC_EXPORT_FUNC(
    sc_ContiguousArray_endMutation,
    "_$ss15ContiguousArrayV12_endMutationyyFyXl_Ts5",
    "$ss15ContiguousArrayV12_endMutationyyFyXl_Ts5"
);

SC_VISIBLE void sc_ContiguousArray_reserveCapacityImpl(
    intptr_t minimum_capacity,
    bool grow_for_append,
    SwiftArrayStorage **self_slot
) {
    if (!self_slot) return;
    SwiftArrayStorage *cur = *self_slot;
    bool unique = cur && sc_swift_isUniquelyReferenced_nonNull(cur);
    if (!unique || sc_array_capacity(cur) < minimum_capacity) {
        *self_slot = sc_consume_and_create_new(cur, unique, minimum_capacity, grow_for_append);
    }
}
SC_EXPORT_FUNC(
    sc_ContiguousArray_reserveCapacityImpl,
    "_$ss15ContiguousArrayV20_reserveCapacityImpl07minimumD013growForAppendySi_SbtFyXl_Ts5",
    "$ss15ContiguousArrayV20_reserveCapacityImpl07minimumD013growForAppendySi_SbtFyXl_Ts5"
);

SC_VISIBLE void sc_ContiguousArray_reserveCapacity(intptr_t minimum_capacity, SwiftArrayStorage **self_slot) {
    sc_ContiguousArray_reserveCapacityImpl(minimum_capacity, false, self_slot);
}
SC_EXPORT_FUNC(
    sc_ContiguousArray_reserveCapacity,
    "_$ss15ContiguousArrayV15reserveCapacityyySiFyXl_Ts5",
    "$ss15ContiguousArrayV15reserveCapacityyySiFyXl_Ts5"
);

SC_VISIBLE void sc_ContiguousArray_reserveCapacityAssumingUniqueBuffer(
    intptr_t old_count,
    SwiftArrayStorage **self_slot
) {
    if (!self_slot) return;
    SwiftArrayStorage *cur = *self_slot;
    intptr_t needed = old_count + 1;
    if (!cur || sc_array_capacity(cur) < needed) {
        *self_slot = sc_consume_and_create_new(cur, true, needed, true);
    }
}
SC_EXPORT_FUNC(
    sc_ContiguousArray_reserveCapacityAssumingUniqueBuffer,
    "_$ss15ContiguousArrayV36_reserveCapacityAssumingUniqueBuffer8oldCountySi_tFyXl_Ts5",
    "$ss15ContiguousArrayV36_reserveCapacityAssumingUniqueBuffer8oldCountySi_tFyXl_Ts5"
);

SC_VISIBLE void *sc_ArrayBuffer_getElementSlowPath(intptr_t index, SwiftArrayStorage *self_buf) {
    if (!self_buf || index < 0 || index >= self_buf->count) {
        return NULL;
    }
    void *elem = self_buf->elements[index];
    if (elem) {
        sc_heap_retain((SwiftHeapObject *)elem);
    }
    return elem;
}
SC_EXPORT_FUNC(
    sc_ArrayBuffer_getElementSlowPath,
    "_$ss12_ArrayBufferV19_getElementSlowPathyyXlSiFyXl_Ts5",
    "$ss12_ArrayBufferV19_getElementSlowPathyyXlSiFyXl_Ts5"
);

typedef struct SwiftArrayCopyContentsResult {
    SwiftArrayStorage *buffer;
    intptr_t next_index;
    intptr_t copied_count;
} SwiftArrayCopyContentsResult;

SC_VISIBLE SwiftArrayCopyContentsResult sc_ArrayBuffer_copyContents(
    void **dest_ptr,
    intptr_t dest_count,
    SwiftArrayStorage *self_buf
) {
    SwiftArrayCopyContentsResult res = { self_buf, 0, 0 };
    if (!self_buf || !dest_ptr || dest_count <= 0) {
        return res;
    }
    intptr_t n = (self_buf->count < dest_count) ? self_buf->count : dest_count;
    for (intptr_t i = 0; i < n; ++i) {
        dest_ptr[i] = self_buf->elements[i];
        if (dest_ptr[i]) {
            sc_heap_retain((SwiftHeapObject *)dest_ptr[i]);
        }
    }
    res.next_index = n;
    res.copied_count = n;
    return res;
}
SC_EXPORT_FUNC(
    sc_ArrayBuffer_copyContents,
    "_$ss12_ArrayBufferV13_copyContents12initializings16IndexingIteratorVyAByxGG_SitSryxG_tFyXl_Ts5",
    "$ss12_ArrayBufferV13_copyContents12initializings16IndexingIteratorVyAByxGG_SitSryxG_tFyXl_Ts5"
);

/* EnumeratedSequence<Base>: RandomAccessCollection conditional conformance descriptor */
SC_VISIBLE const SwiftProtocolConformanceDescriptor sc_EnumeratedSequence_RandomAccess_Mc = {
    .protocolDescriptor = 0,
    .nominalTypeDescriptor = 0,
    .protocolWitnessTable = 0,
    .conformanceFlags = 0x00010000U,
};
SC_EXPORT_DATA(
    sc_EnumeratedSequence_RandomAccess_Mc,
    "_$ss18EnumeratedSequenceVyxGSksSkRzrlMc",
    "$ss18EnumeratedSequenceVyxGSksSkRzrlMc"
);

/* -------------------------------------------------------------------------
 * Swift 6.2 InlineArray / FixedArray Type Metadata Cache
 * (_swift_getFixedArrayTypeMetadata)
 * ------------------------------------------------------------------------- */
typedef struct FixedArrayMetaEntry {
    intptr_t count;
    const void *element_meta;
    SwiftFullTypeMetadata full;
    SwiftValueWitnessTable vwt;
} FixedArrayMetaEntry;

#define FIXED_ARRAY_CACHE_CAP 64
static FixedArrayMetaEntry g_fixed_array_cache[FIXED_ARRAY_CACHE_CAP];
static size_t g_fixed_array_cache_len = 0;

static void *fixed_arr_vw_copy(void *dest, void *src, const void *self_meta) {
    const SwiftFullTypeMetadata *fm = (const SwiftFullTypeMetadata *)((const char *)self_meta - sizeof(void *));
    return memcpy(dest, src, fm->vwtable->size);
}
static void fixed_arr_vw_destroy(void *obj, const void *self_meta) {
    (void)obj;
    (void)self_meta;
}

SC_VISIBLE SwiftMetadataResponse sc_swift_getFixedArrayTypeMetadata(
    uintptr_t request,
    intptr_t count,
    const void *element_type
) {
    (void)request;
    size_t elem_stride = sizeof(void *);
    if (element_type) {
        /* Inspect ValueWitnessTable at element_type[-1] if valid */
        const SwiftValueWitnessTable *const *vwt_ptr = ((const SwiftValueWitnessTable *const *)element_type) - 1;
        if (*vwt_ptr && (*vwt_ptr)->stride > 0 && (*vwt_ptr)->stride <= (1U << 20)) {
            elem_stride = (*vwt_ptr)->stride;
        }
    }
    intptr_t norm_count = (count < 0) ? 0 : count;
    for (size_t i = 0; i < g_fixed_array_cache_len; ++i) {
        if (g_fixed_array_cache[i].count == norm_count &&
            g_fixed_array_cache[i].element_meta == element_type) {
            SwiftMetadataResponse hit = { SWIFT_METADATA_ADDRESS(g_fixed_array_cache[i].full), 0 };
            return hit;
        }
    }
    size_t slot = g_fixed_array_cache_len < FIXED_ARRAY_CACHE_CAP
                ? g_fixed_array_cache_len++
                : (size_t)(norm_count % FIXED_ARRAY_CACHE_CAP);
    FixedArrayMetaEntry *e = &g_fixed_array_cache[slot];
    e->count = norm_count;
    e->element_meta = element_type;
    size_t total_sz = (size_t)norm_count * elem_stride;
    e->vwt.initializeBufferWithCopyOfBuffer = fixed_arr_vw_copy;
    e->vwt.destroy = fixed_arr_vw_destroy;
    e->vwt.initializeWithCopy = fixed_arr_vw_copy;
    e->vwt.assignWithCopy = fixed_arr_vw_copy;
    e->vwt.initializeWithTake = fixed_arr_vw_copy;
    e->vwt.assignWithTake = fixed_arr_vw_copy;
    e->vwt.size = total_sz;
    e->vwt.stride = (total_sz == 0) ? 1 : total_sz;
    e->vwt.flags = 0x00000007U;
    e->full.vwtable = &e->vwt;
    e->full.kind = 0x305U; /* FixedArray metadata kind */
    e->full.description = element_type;
    e->full.extra[0] = (uint64_t)norm_count;
    e->full.extra[1] = (uint64_t)elem_stride;
    SwiftMetadataResponse resp = { SWIFT_METADATA_ADDRESS(e->full), 0 };
    return resp;
}
SC_EXPORT_FUNC(sc_swift_getFixedArrayTypeMetadata, "_swift_getFixedArrayTypeMetadata", "swift_getFixedArrayTypeMetadata");
