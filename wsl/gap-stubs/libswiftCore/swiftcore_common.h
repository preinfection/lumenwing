#ifndef LUMENWING_SWIFTCORE_COMMON_H
#define LUMENWING_SWIFTCORE_COMMON_H

#define _GNU_SOURCE
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

/* -------------------------------------------------------------------------
 * Symbol Export Macros
 *
 * On macOS/Mach-O (__APPLE__), the C compiler prepends '_' automatically, so
 * `__asm__("_$s...")` emits the exact Mach-O symbol `_$s...`.
 * On Linux/WSL ELF, we emit BOTH the Mach-O underscore-prefixed symbol
 * (`_$s...`, `_swift_...`) AND the unprefixed ELF symbol (`$s...`, `swift_...`)
 * as dynamic aliases pointing to the real C implementation!
 * ------------------------------------------------------------------------- */
#define SC_VISIBLE __attribute__((visibility("default")))

#ifdef __APPLE__
#define SC_EXPORT_FUNC(impl_fn, macho_sym, elf_sym) \
    extern __typeof__(impl_fn) impl_fn##_macho_alias __asm__(macho_sym) SC_VISIBLE;
#define SC_EXPORT_DATA(impl_var, macho_sym, elf_sym) \
    extern __typeof__(impl_var) impl_var##_macho_alias __asm__(macho_sym) SC_VISIBLE;
#else
#define SC_EXPORT_FUNC(impl_fn, macho_sym, elf_sym) \
    extern __typeof__(impl_fn) impl_fn##_macho __asm__(macho_sym) \
        __attribute__((alias(#impl_fn), visibility("default"))); \
    extern __typeof__(impl_fn) impl_fn##_elf __asm__(elf_sym) \
        __attribute__((alias(#impl_fn), visibility("default")))

#define SC_EXPORT_FUNC_SINGLE(impl_fn, sym_name) \
    extern __typeof__(impl_fn) impl_fn##_single __asm__(sym_name) \
        __attribute__((alias(#impl_fn), visibility("default")))

#define SC_EXPORT_DATA(impl_var, macho_sym, elf_sym) \
    extern __typeof__(impl_var) impl_var##_macho __asm__(macho_sym) \
        __attribute__((alias(#impl_var), visibility("default"))); \
    extern __typeof__(impl_var) impl_var##_elf __asm__(elf_sym) \
        __attribute__((alias(#impl_var), visibility("default")))
#endif

/* -------------------------------------------------------------------------
 * Swift 64-bit Runtime Core ABI Layouts (Apple swift/include/swift/Runtime)
 * ------------------------------------------------------------------------- */

/* InlineRefCounts bit layout on 64-bit platforms:
 *   bit 0      : pureSwiftDealloc / immortal low bit
 *   bits 1..31 : unownedRefCount (bias = 1 -> 0x2)
 *   bit 32     : isDeiniting
 *   bits 33..61: strongExtraRefCount (0 == 1 strong reference!)
 *   bit 62     : useSlowRC
 *   bit 63     : sideTable / immortal high bit
 */
#define SWIFT_REFCOUNT_IMMORTAL       0x8000000000000003ULL
#define SWIFT_REFCOUNT_INIT_SINGLE    0x0000000000000002ULL
#define SWIFT_REFCOUNT_STRONG_SHIFT   33
#define SWIFT_REFCOUNT_STRONG_ONE     (1ULL << SWIFT_REFCOUNT_STRONG_SHIFT)
#define SWIFT_REFCOUNT_STRONG_MASK    (0x1FFFFFFFULL << SWIFT_REFCOUNT_STRONG_SHIFT)
#define SWIFT_REFCOUNT_SLOW_BIT       (1ULL << 62)

typedef struct SwiftHeapObject {
    const void *metadata;
    uint64_t refCounts;
} SwiftHeapObject;

/* Swift ValueWitnessTable (ABI-compatible 12-slot layout) */
typedef struct SwiftValueWitnessTable {
    void *(*initializeBufferWithCopyOfBuffer)(void *dest, void *src, const void *self);
    void (*destroy)(void *object, const void *self);
    void *(*initializeWithCopy)(void *dest, void *src, const void *self);
    void *(*assignWithCopy)(void *dest, void *src, const void *self);
    void *(*initializeWithTake)(void *dest, void *src, const void *self);
    void *(*assignWithTake)(void *dest, void *src, const void *self);
    uint32_t (*getEnumTagSinglePayload)(const void *enumAddr, uint32_t emptyCases, const void *self);
    void (*storeEnumTagSinglePayload)(void *enumAddr, uint32_t whichCase, uint32_t emptyCases, const void *self);
    size_t size;
    size_t stride;
    uint32_t flags;
    uint32_t extraInhabitantCount;
} SwiftValueWitnessTable;

/* FullMetadata<Metadata>: ValueWitnessTable pointer sits at offset -8 before Metadata address */
typedef struct SwiftFullTypeMetadata {
    const SwiftValueWitnessTable *vwtable;
    uintptr_t kind;
    const void *description;
    uint64_t extra[2];
} SwiftFullTypeMetadata;

#define SWIFT_METADATA_ADDRESS(full_meta) ((const void *)&((full_meta).kind))

/* NominalTypeDescriptor / ProtocolDescriptor / ConformanceDescriptor stubs */
typedef struct SwiftContextDescriptor {
    uint32_t flags;
    int32_t parent;
    const char *name;
    int32_t accessFunctionPtr;
    int32_t fields;
} SwiftContextDescriptor;

typedef struct SwiftProtocolConformanceDescriptor {
    int32_t protocolDescriptor;
    int32_t nominalTypeDescriptor;
    int32_t protocolWitnessTable;
    uint32_t conformanceFlags;
} SwiftProtocolConformanceDescriptor;

typedef struct SwiftMetadataResponse {
    const void *value;
    uintptr_t state;
} SwiftMetadataResponse;

/* -------------------------------------------------------------------------
 * Swift.String 16-byte ABI (_StringGuts on 64-bit little-endian)
 *   Small UTF-8 (<= 15 bytes):
 *     bytes[0..14] = UTF-8 code units
 *     bytes[15]    = (0xE0 | len) for ASCII, (0xA0 | len) for non-ASCII UTF-8
 *   Large Heap UTF-8 (> 15 bytes):
 *     _countAndFlags = len | (isASCII ? (1ULL << 63) : 0)
 *     _object        = 0x8000000000000000ULL | (uintptr_t)SwiftStringStorage*
 * ------------------------------------------------------------------------- */
typedef struct SwiftStringStorage {
    SwiftHeapObject header;
    int64_t capacityAndFlags;
    char data[]; /* null-terminated UTF-8 bytes at offset 24 */
} SwiftStringStorage;

typedef union SwiftString {
    struct {
        uint64_t countAndFlags;
        uint64_t object;
    } large;
    uint8_t bytes[16];
} SwiftString;

typedef struct SwiftOptionalString {
    SwiftString value;
    bool has_value; /* note: Swift encodes nil String via object == 0 */
} SwiftOptionalString;

/* Shared String helpers implemented in swiftcore_string.c */
SC_VISIBLE SwiftString sc_string_from_utf8(const char *utf8, size_t len);
SC_VISIBLE SwiftString sc_string_from_cstr(const char *cstr);
SC_VISIBLE size_t sc_string_to_utf8(SwiftString str, char *out_buf, size_t out_cap);
SC_VISIBLE size_t sc_string_length(SwiftString str);
SC_VISIBLE void sc_string_release(SwiftString str);

/* -------------------------------------------------------------------------
 * Swift.Duration 16-byte ABI (verified against MacOSX27.2.sdk Swift.swiftinterface):
 *   offset 0: uint64_t low
 *   offset 8: int64_t  high
 *   Represents signed 128-bit attoseconds: ((__int128)high << 64) | low
 * ------------------------------------------------------------------------- */
typedef struct SwiftDuration {
    uint64_t low;
    int64_t high;
} SwiftDuration;

typedef struct SwiftDurationComponents {
    int64_t seconds;
    int64_t attoseconds;
} SwiftDurationComponents;

/* -------------------------------------------------------------------------
 * Swift 128-bit Integers (Int128 / UInt128)
 * ------------------------------------------------------------------------- */
typedef __int128 sc_int128_t;
typedef unsigned __int128 sc_uint128_t;

typedef struct SwiftInt128 {
    uint64_t low;
    int64_t high;
} SwiftInt128;

typedef struct SwiftUInt128 {
    uint64_t low;
    uint64_t high;
} SwiftUInt128;

/* -------------------------------------------------------------------------
 * Swift ContiguousArrayStorage ABI (ArrayBody.swift)
 *   offset 0 : SwiftHeapObject header (16 bytes)
 *   offset 16: intptr_t count
 *   offset 24: uintptr_t capacityAndFlags (capacity = capacityAndFlags >> 1)
 *   offset 32: void *elements[]
 * ------------------------------------------------------------------------- */
typedef struct SwiftArrayStorage {
    SwiftHeapObject header;
    intptr_t count;
    uintptr_t capacityAndFlags;
    void *elements[];
} SwiftArrayStorage;

/* Shared Heap helpers implemented in swiftcore_collections.c */
SC_VISIBLE SwiftHeapObject *sc_heap_alloc(const void *metadata, size_t total_bytes);
SC_VISIBLE SwiftHeapObject *sc_heap_retain(SwiftHeapObject *obj);
SC_VISIBLE void sc_heap_release(SwiftHeapObject *obj);

/* -------------------------------------------------------------------------
 * SwiftUI <-> Metal GPU Bridge (implemented in swiftcore_swiftui.c)
 * ------------------------------------------------------------------------- */
typedef void *(*sc_metal_create_device_fn)(void);
typedef void *(*sc_metal_create_queue_fn)(void *device);

SC_VISIBLE void sc_swiftui_register_metal_driver(
    sc_metal_create_device_fn create_dev,
    sc_metal_create_queue_fn create_queue
);
SC_VISIBLE void *sc_swiftui_metal_acquire_device(void);
SC_VISIBLE void *sc_swiftui_metal_create_command_queue(void *device);

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_SWIFTCORE_COMMON_H */
