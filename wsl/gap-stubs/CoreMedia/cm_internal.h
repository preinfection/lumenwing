#ifndef CM_INTERNAL_H
#define CM_INTERNAL_H

#include "CoreMedia_additions.h"
#include <pthread.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

/* Dual ELF + Mach-O leading-underscore alias macro */
#define CM_EXPORT_ALIAS(RET_AND_TYPE, SYM) \
    extern __typeof__(SYM) _##SYM __attribute__((alias(#SYM), visibility("default")));

#define CM_EXPORT_ALIAS_WEAK(SYM) \
    extern __typeof__(SYM) _##SYM __attribute__((weak, alias(#SYM), visibility("default")));

/* Internal Object Kinds */
enum {
    CM_KIND_STRING          = 1,
    CM_KIND_NUMBER          = 2,
    CM_KIND_DATA            = 3,
    CM_KIND_DICT            = 4,
    CM_KIND_ARRAY           = 5,
    CM_KIND_BLOCK_BUFFER    = 10,
    CM_KIND_FORMAT_DESC     = 11,
    CM_KIND_SAMPLE_BUFFER   = 12,
    CM_KIND_SIMPLE_QUEUE    = 13,
    CM_KIND_CLOCK           = 14,
    CM_KIND_TIMEBASE        = 15,
    CM_KIND_MEMORY_POOL     = 16,
    CM_KIND_TAG_COLLECTION  = 17,
    CM_KIND_TAGGED_GROUP    = 18,
    CM_KIND_BYTE_STREAM     = 19,
    CM_KIND_BASE_OBJECT     = 20,
    CM_KIND_REGISTRY        = 21,
    CM_KIND_PRIORITY_QUEUE  = 22,
    CM_KIND_WEAK_HOLDER     = 23
};

#define CM_OBJ_MAGIC 0x434D4F424A323732ULL /* "CMOBJ272" */

typedef struct CMObjHeader {
    uint64_t magic;
    uint32_t kind;
    int32_t refcount;
    bool immortal;
    void (*destroy_fn)(void *self);
} CMObjHeader;

/* Shared internal runtime helpers implemented in additions.c */
void cm_log_call(const char *func, const char *fmt, ...);
#define CM_LOG(fmt, ...) cm_log_call(__func__, fmt, ##__VA_ARGS__)

void *cm_obj_alloc(size_t total_size, uint32_t kind, void (*destroy_fn)(void *));
bool cm_obj_is_kind(const void *ptr, uint32_t kind);
uint32_t cm_obj_get_kind(const void *ptr);
const void *cm_obj_retain(const void *ptr);
void cm_obj_release(const void *ptr);

/* Lightweight CF-compatible value / container primitives */
typedef struct CMCFStringObj {
    CMObjHeader hdr;
    size_t len;
    char *utf8;
} CMCFStringObj;

typedef struct CMCFNumberObj {
    CMObjHeader hdr;
    int64_t i64;
    double f64;
    bool is_float;
} CMCFNumberObj;

typedef struct CMCFDataObj {
    CMObjHeader hdr;
    uint8_t *bytes;
    size_t len;
    size_t cap;
} CMCFDataObj;

typedef struct CMCFDictEntry {
    const void *key;
    const void *value;
} CMCFDictEntry;

typedef struct CMCFDictObj {
    CMObjHeader hdr;
    pthread_mutex_t lock;
    CMCFDictEntry *entries;
    size_t count;
    size_t cap;
} CMCFDictObj;

typedef struct CMCFArrayObj {
    CMObjHeader hdr;
    pthread_mutex_t lock;
    const void **items;
    size_t count;
    size_t cap;
} CMCFArrayObj;

CFStringRef cm_str_const(const char *lit);
CFStringRef cm_str_create(const char *cstr);
const char *cm_str_cstr(CFTypeRef cf);
bool cm_key_equal(const void *a, const void *b);

CFNumberRef cm_num_create_i64(int64_t v);
CFNumberRef cm_num_create_f64(double v);
bool cm_num_get_i64(CFTypeRef n, int64_t *out);
bool cm_num_get_f64(CFTypeRef n, double *out);

CFMutableDataRef cm_data_create(const uint8_t *bytes, size_t len);
const uint8_t *cm_data_bytes(CFTypeRef d, size_t *len_out);

CFMutableDictionaryRef cm_dict_create(void);
CFMutableDictionaryRef cm_dict_copy(CFDictionaryRef src);
void cm_dict_set(CFMutableDictionaryRef dict, const void *key, const void *val);
const void *cm_dict_get(CFDictionaryRef dict, const void *key);
size_t cm_dict_count(CFDictionaryRef dict);
bool cm_dict_get_entry_at(CFDictionaryRef dict, size_t idx, const void **k_out, const void **v_out);

CFMutableArrayRef cm_array_create(void);
CFMutableArrayRef cm_array_copy(CFArrayRef src);
void cm_array_append(CFMutableArrayRef arr, const void *val);
size_t cm_array_count(CFArrayRef arr);
const void *cm_array_get(CFArrayRef arr, size_t idx);

uint64_t cm_monotonic_ns(void);

#endif /* CM_INTERNAL_H */
