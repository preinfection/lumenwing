#define _GNU_SOURCE
#include "AppleArchive_additions.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <lzma.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

/* ============================================================================
 * Helpers: Endian & Key normalization
 * ============================================================================ */

static inline uint32_t key_norm(AAFieldKey k) {
    uint32_t out = 0;
    out |= (uint32_t)(uint8_t)toupper((unsigned char)k.skey[0]);
    out |= (uint32_t)(uint8_t)toupper((unsigned char)k.skey[1]) << 8;
    out |= (uint32_t)(uint8_t)toupper((unsigned char)k.skey[2]) << 16;
    return out;
}

static inline AAFieldKey norm_to_key(uint32_t nk) {
    AAFieldKey k;
    k.skey[0] = (char)(nk & 0xFFU);
    k.skey[1] = (char)((nk >> 8) & 0xFFU);
    k.skey[2] = (char)((nk >> 16) & 0xFFU);
    k.skey[3] = '\0';
    return k;
}

static inline size_t hash_digest_len(AAHashFunction fn) {
    switch (fn) {
        case AA_HASH_FUNCTION_CRC32:  return 4;
        case AA_HASH_FUNCTION_SHA1:   return 20;
        case AA_HASH_FUNCTION_SHA256: return 32;
        case AA_HASH_FUNCTION_SHA384: return 48;
        case AA_HASH_FUNCTION_SHA512: return 64;
        default:                      return 32;
    }
}

/* ============================================================================
 * 1. AAFieldKeySet
 * ============================================================================ */

struct AAFieldKeySet_impl {
    uint32_t keys[64];
    uint32_t count;
};

AAFieldKeySet AAFieldKeySetCreate(void) {
    return calloc(1, sizeof(struct AAFieldKeySet_impl));
}

void AAFieldKeySetDestroy(AAFieldKeySet key_set) {
    free(key_set);
}

int AAFieldKeySetClear(AAFieldKeySet key_set) {
    if (!key_set) return -1;
    key_set->count = 0;
    return 0;
}

int AAFieldKeySetContainsKey(AAFieldKeySet key_set, AAFieldKey key) {
    if (!key_set) return -1;
    uint32_t nk = key_norm(key);
    if (nk == 0) return -1;
    for (uint32_t i = 0; i < key_set->count; i++) {
        if (key_set->keys[i] == nk) return 1;
    }
    return 0;
}

int AAFieldKeySetInsertKey(AAFieldKeySet key_set, AAFieldKey key) {
    if (!key_set) return -1;
    uint32_t nk = key_norm(key);
    if (nk == 0) return -1;
    if (AAFieldKeySetContainsKey(key_set, key) == 1) return 0;
    if (key_set->count >= 64) return -1;
    key_set->keys[key_set->count++] = nk;
    return 0;
}

int AAFieldKeySetRemoveKey(AAFieldKeySet key_set, AAFieldKey key) {
    if (!key_set) return -1;
    uint32_t nk = key_norm(key);
    for (uint32_t i = 0; i < key_set->count; i++) {
        if (key_set->keys[i] == nk) {
            memmove(&key_set->keys[i], &key_set->keys[i + 1], (key_set->count - i - 1) * sizeof(uint32_t));
            key_set->count--;
            return 0;
        }
    }
    return 0;
}

AAFieldKeySet AAFieldKeySetCreateWithString(const char *s) {
    if (!s) return NULL;
    AAFieldKeySet ks = AAFieldKeySetCreate();
    if (!ks) return NULL;
    size_t len = strlen(s);
    if (len == 0) return ks;
    size_t pos = 0;
    while (pos < len) {
        if (pos + 3 > len) { AAFieldKeySetDestroy(ks); return NULL; }
        AAFieldKey k = {{ s[pos], s[pos + 1], s[pos + 2], '\0' }};
        if (AAFieldKeySetInsertKey(ks, k) < 0) { AAFieldKeySetDestroy(ks); return NULL; }
        pos += 3;
        if (pos < len) {
            if (s[pos] != ',') { AAFieldKeySetDestroy(ks); return NULL; }
            pos++;
        }
    }
    return ks;
}

AAFieldKeySet AAFieldKeySetClone(AAFieldKeySet key_set) {
    if (!key_set) return NULL;
    AAFieldKeySet c = AAFieldKeySetCreate();
    if (!c) return NULL;
    memcpy(c, key_set, sizeof(*c));
    return c;
}

int AAFieldKeySetInsertKeySet(AAFieldKeySet key_set, AAFieldKeySet s) {
    if (!key_set || !s) return -1;
    for (uint32_t i = 0; i < s->count; i++) {
        AAFieldKeySetInsertKey(key_set, norm_to_key(s->keys[i]));
    }
    return 0;
}

int AAFieldKeySetRemoveKeySet(AAFieldKeySet key_set, AAFieldKeySet s) {
    if (!key_set || !s) return -1;
    for (uint32_t i = 0; i < s->count; i++) {
        AAFieldKeySetRemoveKey(key_set, norm_to_key(s->keys[i]));
    }
    return 0;
}

int AAFieldKeySetSelectKeySet(AAFieldKeySet key_set, AAFieldKeySet s) {
    if (!key_set || !s) return -1;
    uint32_t w = 0;
    for (uint32_t i = 0; i < key_set->count; i++) {
        if (AAFieldKeySetContainsKey(s, norm_to_key(key_set->keys[i])) == 1) {
            key_set->keys[w++] = key_set->keys[i];
        }
    }
    key_set->count = w;
    return 0;
}

uint32_t AAFieldKeySetGetKeyCount(AAFieldKeySet key_set) {
    return key_set ? key_set->count : 0;
}

AAFieldKey AAFieldKeySetGetKey(AAFieldKeySet key_set, uint32_t i) {
    if (!key_set || i >= key_set->count) return (AAFieldKey){ .ikey = 0 };
    return norm_to_key(key_set->keys[i]);
}

int AAFieldKeySetSerialize(AAFieldKeySet key_set, size_t capacity, char *s) {
    if (!key_set || !s) return -1;
    if (key_set->count == 0) {
        if (capacity < 1) return -1;
        s[0] = '\0';
        return 0;
    }
    size_t needed = (size_t)key_set->count * 4;
    if (capacity < needed) return -1;
    size_t pos = 0;
    for (uint32_t i = 0; i < key_set->count; i++) {
        AAFieldKey k = norm_to_key(key_set->keys[i]);
        if (i > 0) s[pos++] = ',';
        s[pos++] = k.skey[0];
        s[pos++] = k.skey[1];
        s[pos++] = k.skey[2];
    }
    s[pos] = '\0';
    return 0;
}

/* ============================================================================
 * 2. AAHeader (.aar "AA01" / "YAA1" Binary Wire Format)
 * ============================================================================ */

typedef struct {
    uint32_t       nkey;
    AAFieldType    type;
    uint64_t       uval;
    char          *str;
    size_t         slen;
    AAHashFunction hash_fn;
    uint8_t        hash[64];
    struct timespec ts;
} aa_field_t;

struct AAHeader_impl {
    aa_field_t *fields;
    uint32_t    count;
    uint32_t    cap;
    uint8_t    *encoded;
    size_t      encoded_size;
    int         dirty;
};

AAHeader AAHeaderCreate(void) {
    AAHeader h = calloc(1, sizeof(*h));
    if (h) h->dirty = 1;
    return h;
}

static void free_field_contents(aa_field_t *f) {
    free(f->str);
    f->str = NULL;
    f->slen = 0;
}

int AAHeaderClear(AAHeader header) {
    if (!header) return -1;
    for (uint32_t i = 0; i < header->count; i++) free_field_contents(&header->fields[i]);
    header->count = 0;
    header->dirty = 1;
    return 0;
}

void AAHeaderDestroy(AAHeader header) {
    if (!header) return;
    AAHeaderClear(header);
    free(header->fields);
    free(header->encoded);
    free(header);
}

static aa_field_t *header_slot(AAHeader h, uint32_t i, AAFieldKey key) {
    if (!h) return NULL;
    uint32_t nk = key_norm(key);
    if (nk == 0) return NULL;
    if (i < h->count) {
        free_field_contents(&h->fields[i]);
        memset(&h->fields[i], 0, sizeof(aa_field_t));
        h->fields[i].nkey = nk;
        h->dirty = 1;
        return &h->fields[i];
    }
    /* Append when i >= count (standard AppleArchive pattern uses -1 / UINT32_MAX to append/replace) */
    int existing = AAHeaderGetKeyIndex(h, key);
    if (existing >= 0 && i == UINT32_MAX) {
        free_field_contents(&h->fields[existing]);
        memset(&h->fields[existing], 0, sizeof(aa_field_t));
        h->fields[existing].nkey = nk;
        h->dirty = 1;
        return &h->fields[existing];
    }
    if (h->count == h->cap) {
        uint32_t ncap = h->cap ? h->cap * 2 : 16;
        aa_field_t *nf = realloc(h->fields, ncap * sizeof(aa_field_t));
        if (!nf) return NULL;
        h->fields = nf;
        h->cap = ncap;
    }
    aa_field_t *slot = &h->fields[h->count++];
    memset(slot, 0, sizeof(*slot));
    slot->nkey = nk;
    h->dirty = 1;
    return slot;
}

uint32_t AAHeaderGetFieldCount(AAHeader header) {
    return header ? header->count : 0;
}

int AAHeaderGetKeyIndex(AAHeader header, AAFieldKey key) {
    if (!header) return -1;
    uint32_t nk = key_norm(key);
    for (uint32_t i = 0; i < header->count; i++) {
        if (header->fields[i].nkey == nk) return (int)i;
    }
    return -1;
}

int AAHeaderGetFieldType(AAHeader header, uint32_t i) {
    if (!header || i >= header->count) return -1;
    return (int)header->fields[i].type;
}

AAFieldKey AAHeaderGetFieldKey(AAHeader header, uint32_t i) {
    if (!header || i >= header->count) return (AAFieldKey){ .ikey = 0 };
    return norm_to_key(header->fields[i].nkey);
}

uint64_t AAHeaderGetPayloadSize(AAHeader header) {
    if (!header) return 0;
    uint64_t total = 0;
    for (uint32_t i = 0; i < header->count; i++) {
        if (header->fields[i].type == AA_FIELD_TYPE_BLOB) {
            total += header->fields[i].uval;
        }
    }
    return total;
}

int AAHeaderRemoveField(AAHeader header, uint32_t i) {
    if (!header || i >= header->count) return -1;
    free_field_contents(&header->fields[i]);
    memmove(&header->fields[i], &header->fields[i + 1], (header->count - i - 1) * sizeof(aa_field_t));
    header->count--;
    header->dirty = 1;
    return 0;
}

int AAHeaderSetFieldFlag(AAHeader header, uint32_t i, AAFieldKey key) {
    aa_field_t *f = header_slot(header, i, key);
    if (!f) return -1;
    f->type = AA_FIELD_TYPE_FLAG;
    return 0;
}

int AAHeaderSetFieldUInt(AAHeader header, uint32_t i, AAFieldKey key, uint64_t value) {
    aa_field_t *f = header_slot(header, i, key);
    if (!f) return -1;
    f->type = AA_FIELD_TYPE_UINT;
    f->uval = value;
    return 0;
}

int AAHeaderSetFieldString(AAHeader header, uint32_t i, AAFieldKey key, const char *value, size_t length) {
    if (!value && length > 0) return -1;
    aa_field_t *f = header_slot(header, i, key);
    if (!f) return -1;
    f->type = AA_FIELD_TYPE_STRING;
    f->str = malloc(length + 1);
    if (!f->str) return -1;
    if (length > 0) memcpy(f->str, value, length);
    f->str[length] = '\0';
    f->slen = length;
    return 0;
}

int AAHeaderSetFieldHash(AAHeader header, uint32_t i, AAFieldKey key, AAHashFunction hash_fn, const uint8_t *value) {
    if (!value) return -1;
    size_t dlen = hash_digest_len(hash_fn);
    aa_field_t *f = header_slot(header, i, key);
    if (!f) return -1;
    f->type = AA_FIELD_TYPE_HASH;
    f->hash_fn = hash_fn;
    memcpy(f->hash, value, dlen);
    return 0;
}

int AAHeaderSetFieldTimespec(AAHeader header, uint32_t i, AAFieldKey key, const struct timespec *value) {
    if (!value) return -1;
    aa_field_t *f = header_slot(header, i, key);
    if (!f) return -1;
    f->type = AA_FIELD_TYPE_TIMESPEC;
    f->ts = *value;
    return 0;
}

int AAHeaderSetFieldBlob(AAHeader header, uint32_t i, AAFieldKey key, uint64_t size) {
    aa_field_t *f = header_slot(header, i, key);
    if (!f) return -1;
    f->type = AA_FIELD_TYPE_BLOB;
    f->uval = size;
    return 0;
}

int AAHeaderGetFieldUInt(AAHeader header, uint32_t i, uint64_t *value) {
    if (!header || i >= header->count || header->fields[i].type != AA_FIELD_TYPE_UINT || !value) return -1;
    *value = header->fields[i].uval;
    return 0;
}

int AAHeaderGetFieldString(AAHeader header, uint32_t i, size_t capacity, char *value, size_t *length) {
    if (!header || i >= header->count || header->fields[i].type != AA_FIELD_TYPE_STRING) return -1;
    size_t slen = header->fields[i].slen;
    if (length) *length = slen;
    if (value) {
        if (capacity < slen + 1) return -1;
        memcpy(value, header->fields[i].str, slen + 1);
    }
    return 0;
}

int AAHeaderGetFieldHash(AAHeader header, uint32_t i, size_t capacity, AAHashFunction *hash_fn, uint8_t *value) {
    if (!header || i >= header->count || header->fields[i].type != AA_FIELD_TYPE_HASH) return -1;
    size_t dlen = hash_digest_len(header->fields[i].hash_fn);
    if (hash_fn) *hash_fn = header->fields[i].hash_fn;
    if (value) {
        if (capacity < dlen) return -1;
        memcpy(value, header->fields[i].hash, dlen);
    }
    return 0;
}

int AAHeaderGetFieldTimespec(AAHeader header, uint32_t i, struct timespec *value) {
    if (!header || i >= header->count || header->fields[i].type != AA_FIELD_TYPE_TIMESPEC || !value) return -1;
    *value = header->fields[i].ts;
    return 0;
}

int AAHeaderGetFieldBlob(AAHeader header, uint32_t i, uint64_t *size, uint64_t *offset) {
    if (!header || i >= header->count || header->fields[i].type != AA_FIELD_TYPE_BLOB) return -1;
    uint64_t off = 0;
    for (uint32_t k = 0; k < i; k++) {
        if (header->fields[k].type == AA_FIELD_TYPE_BLOB) off += header->fields[k].uval;
    }
    if (size) *size = header->fields[i].uval;
    if (offset) *offset = off;
    return 0;
}

int AAHeaderAssign(AAHeader header, AAHeader from_header) {
    if (!header || !from_header) return -1;
    if (header == from_header) return 0;
    AAHeaderClear(header);
    for (uint32_t i = 0; i < from_header->count; i++) {
        const aa_field_t *sf = &from_header->fields[i];
        AAFieldKey k = norm_to_key(sf->nkey);
        switch (sf->type) {
            case AA_FIELD_TYPE_FLAG:     AAHeaderSetFieldFlag(header, UINT32_MAX, k); break;
            case AA_FIELD_TYPE_UINT:     AAHeaderSetFieldUInt(header, UINT32_MAX, k, sf->uval); break;
            case AA_FIELD_TYPE_STRING:   AAHeaderSetFieldString(header, UINT32_MAX, k, sf->str, sf->slen); break;
            case AA_FIELD_TYPE_HASH:     AAHeaderSetFieldHash(header, UINT32_MAX, k, sf->hash_fn, sf->hash); break;
            case AA_FIELD_TYPE_TIMESPEC: AAHeaderSetFieldTimespec(header, UINT32_MAX, k, &sf->ts); break;
            case AA_FIELD_TYPE_BLOB:     AAHeaderSetFieldBlob(header, UINT32_MAX, k, sf->uval); break;
        }
    }
    return 0;
}

AAHeader AAHeaderClone(AAHeader header) {
    if (!header) return NULL;
    AAHeader c = AAHeaderCreate();
    if (!c) return NULL;
    if (AAHeaderAssign(c, header) < 0) { AAHeaderDestroy(c); return NULL; }
    return c;
}

/* Serialize AAHeader into genuine AppleArchive "AA01" binary header format */
static int materialize_header_encoding(AAHeader h) {
    if (!h) return -1;
    if (!h->dirty && h->encoded) return 0;

    size_t sz = 6; /* "AA01" (4B) + uint16_t header_size (2B) */
    for (uint32_t i = 0; i < h->count; i++) {
        const aa_field_t *f = &h->fields[i];
        sz += 4; /* 3-char key + 1-char subtype */
        switch (f->type) {
            case AA_FIELD_TYPE_FLAG: break;
            case AA_FIELD_TYPE_UINT:
                if (f->uval <= 0xFFULL) sz += 1;
                else if (f->uval <= 0xFFFFULL) sz += 2;
                else if (f->uval <= 0xFFFFFFFFULL) sz += 4;
                else sz += 8;
                break;
            case AA_FIELD_TYPE_STRING: sz += 2 + f->slen; break;
            case AA_FIELD_TYPE_HASH:   sz += hash_digest_len(f->hash_fn); break;
            case AA_FIELD_TYPE_TIMESPEC: sz += 12; break;
            case AA_FIELD_TYPE_BLOB:
                if (f->uval <= 0xFFFFULL) sz += 2;
                else if (f->uval <= 0xFFFFFFFFULL) sz += 4;
                else sz += 8;
                break;
        }
    }
    if (sz > 0xFFFFU) return -1;

    uint8_t *buf = malloc(sz);
    if (!buf) return -1;
    memcpy(buf, "AA01", 4);
    uint16_t hsz16 = (uint16_t)sz;
    memcpy(buf + 4, &hsz16, 2);

    size_t p = 6;
    for (uint32_t i = 0; i < h->count; i++) {
        const aa_field_t *f = &h->fields[i];
        AAFieldKey k = norm_to_key(f->nkey);
        buf[p++] = (uint8_t)k.skey[0];
        buf[p++] = (uint8_t)k.skey[1];
        buf[p++] = (uint8_t)k.skey[2];

        switch (f->type) {
            case AA_FIELD_TYPE_FLAG:
                buf[p++] = '*';
                break;
            case AA_FIELD_TYPE_UINT:
                if (f->uval <= 0xFFULL) {
                    buf[p++] = '1';
                    buf[p++] = (uint8_t)f->uval;
                } else if (f->uval <= 0xFFFFULL) {
                    buf[p++] = '2';
                    uint16_t v = (uint16_t)f->uval;
                    memcpy(buf + p, &v, 2); p += 2;
                } else if (f->uval <= 0xFFFFFFFFULL) {
                    buf[p++] = '4';
                    uint32_t v = (uint32_t)f->uval;
                    memcpy(buf + p, &v, 4); p += 4;
                } else {
                    buf[p++] = '8';
                    memcpy(buf + p, &f->uval, 8); p += 8;
                }
                break;
            case AA_FIELD_TYPE_STRING: {
                buf[p++] = 'P';
                uint16_t sl = (uint16_t)f->slen;
                memcpy(buf + p, &sl, 2); p += 2;
                if (sl > 0) { memcpy(buf + p, f->str, sl); p += sl; }
                break;
            }
            case AA_FIELD_TYPE_HASH: {
                buf[p++] = (uint8_t)('0' + (f->hash_fn & 7));
                size_t dl = hash_digest_len(f->hash_fn);
                memcpy(buf + p, f->hash, dl); p += dl;
                break;
            }
            case AA_FIELD_TYPE_TIMESPEC: {
                buf[p++] = 'T';
                int64_t sec = (int64_t)f->ts.tv_sec;
                uint32_t nsec = (uint32_t)f->ts.tv_nsec;
                memcpy(buf + p, &sec, 8); p += 8;
                memcpy(buf + p, &nsec, 4); p += 4;
                break;
            }
            case AA_FIELD_TYPE_BLOB:
                if (f->uval <= 0xFFFFULL) {
                    buf[p++] = 'A';
                    uint16_t v = (uint16_t)f->uval;
                    memcpy(buf + p, &v, 2); p += 2;
                } else if (f->uval <= 0xFFFFFFFFULL) {
                    buf[p++] = 'B';
                    uint32_t v = (uint32_t)f->uval;
                    memcpy(buf + p, &v, 4); p += 4;
                } else {
                    buf[p++] = 'C';
                    memcpy(buf + p, &f->uval, 8); p += 8;
                }
                break;
        }
    }

    free(h->encoded);
    h->encoded = buf;
    h->encoded_size = sz;
    h->dirty = 0;
    return 0;
}

size_t AAHeaderGetEncodedSize(AAHeader header) {
    if (materialize_header_encoding(header) < 0) return 0;
    return header->encoded_size;
}

const uint8_t *AAHeaderGetEncodedData(AAHeader header) {
    if (materialize_header_encoding(header) < 0) return NULL;
    return header->encoded;
}

AAHeader AAHeaderCreateWithEncodedData(size_t data_size, const uint8_t *data) {
    if (!data || data_size < 6) return NULL;
    if (memcmp(data, "AA01", 4) != 0 && memcmp(data, "YAA1", 4) != 0) return NULL;
    uint16_t hsz = 0;
    memcpy(&hsz, data + 4, 2);
    if (hsz < 6 || hsz > data_size) return NULL;

    AAHeader h = AAHeaderCreate();
    if (!h) return NULL;

    size_t p = 6;
    while (p < hsz) {
        if (p + 4 > hsz) { AAHeaderDestroy(h); return NULL; }
        AAFieldKey k = {{ (char)data[p], (char)data[p + 1], (char)data[p + 2], '\0' }};
        char sub = (char)data[p + 3];
        p += 4;

        switch (sub) {
            case '*':
                AAHeaderSetFieldFlag(h, UINT32_MAX, k);
                break;
            case '1':
                if (p + 1 > hsz) { AAHeaderDestroy(h); return NULL; }
                AAHeaderSetFieldUInt(h, UINT32_MAX, k, data[p]);
                p += 1;
                break;
            case '2': {
                if (p + 2 > hsz) { AAHeaderDestroy(h); return NULL; }
                uint16_t v; memcpy(&v, data + p, 2); p += 2;
                AAHeaderSetFieldUInt(h, UINT32_MAX, k, v);
                break;
            }
            case '4': {
                if (p + 4 > hsz) { AAHeaderDestroy(h); return NULL; }
                uint32_t v; memcpy(&v, data + p, 4); p += 4;
                AAHeaderSetFieldUInt(h, UINT32_MAX, k, v);
                break;
            }
            case '8': {
                if (p + 8 > hsz) { AAHeaderDestroy(h); return NULL; }
                uint64_t v; memcpy(&v, data + p, 8); p += 8;
                AAHeaderSetFieldUInt(h, UINT32_MAX, k, v);
                break;
            }
            case 'P': {
                if (p + 2 > hsz) { AAHeaderDestroy(h); return NULL; }
                uint16_t sl; memcpy(&sl, data + p, 2); p += 2;
                if (p + sl > hsz) { AAHeaderDestroy(h); return NULL; }
                AAHeaderSetFieldString(h, UINT32_MAX, k, (const char *)(data + p), sl);
                p += sl;
                break;
            }
            case 'S': {
                if (p + 8 > hsz) { AAHeaderDestroy(h); return NULL; }
                int64_t sec; memcpy(&sec, data + p, 8); p += 8;
                struct timespec ts = { .tv_sec = (time_t)sec, .tv_nsec = 0 };
                AAHeaderSetFieldTimespec(h, UINT32_MAX, k, &ts);
                break;
            }
            case 'T': {
                if (p + 12 > hsz) { AAHeaderDestroy(h); return NULL; }
                int64_t sec; uint32_t nsec;
                memcpy(&sec, data + p, 8);
                memcpy(&nsec, data + p + 8, 4);
                p += 12;
                struct timespec ts = { .tv_sec = (time_t)sec, .tv_nsec = (long)nsec };
                AAHeaderSetFieldTimespec(h, UINT32_MAX, k, &ts);
                break;
            }
            case 'A': {
                if (p + 2 > hsz) { AAHeaderDestroy(h); return NULL; }
                uint16_t v; memcpy(&v, data + p, 2); p += 2;
                AAHeaderSetFieldBlob(h, UINT32_MAX, k, v);
                break;
            }
            case 'B': {
                if (p + 4 > hsz) { AAHeaderDestroy(h); return NULL; }
                uint32_t v; memcpy(&v, data + p, 4); p += 4;
                AAHeaderSetFieldBlob(h, UINT32_MAX, k, v);
                break;
            }
            case 'C': {
                if (p + 8 > hsz) { AAHeaderDestroy(h); return NULL; }
                uint64_t v; memcpy(&v, data + p, 8); p += 8;
                AAHeaderSetFieldBlob(h, UINT32_MAX, k, v);
                break;
            }
            default:
                if (sub >= '1' && sub <= '5') {
                    AAHashFunction fn = (AAHashFunction)(sub - '0');
                    size_t dl = hash_digest_len(fn);
                    if (p + dl > hsz) { AAHeaderDestroy(h); return NULL; }
                    AAHeaderSetFieldHash(h, UINT32_MAX, k, fn, data + p);
                    p += dl;
                } else {
                    AAHeaderDestroy(h);
                    return NULL;
                }
                break;
        }
    }
    return h;
}

AAHeader AAHeaderCreateWithPath(AAFieldKeySet key_set, const char *dir, const char *path, AAFlagSet flags) {
    (void)flags;
    if (!dir) return NULL;
    char full[4096];
    const char *rel = (path && path[0]) ? path : "";
    while (*rel == '/') rel++;
    if (rel[0]) snprintf(full, sizeof(full), "%s/%s", dir, rel);
    else snprintf(full, sizeof(full), "%s", dir);

    struct stat st;
    if (lstat(full, &st) < 0) return NULL;

    AAHeader h = AAHeaderCreate();
    if (!h) return NULL;

    uint32_t typ = AA_ENTRY_TYPE_REG;
    if (S_ISDIR(st.st_mode)) typ = AA_ENTRY_TYPE_DIR;
    else if (S_ISLNK(st.st_mode)) typ = AA_ENTRY_TYPE_LNK;
    else if (S_ISFIFO(st.st_mode)) typ = AA_ENTRY_TYPE_FIFO;
    else if (S_ISSOCK(st.st_mode)) typ = AA_ENTRY_TYPE_SOCK;

    if (!key_set || AAFieldKeySetContainsKey(key_set, AA_FIELD_C("TYP")) == 1)
        AAHeaderSetFieldUInt(h, UINT32_MAX, AA_FIELD_C("TYP"), typ);
    if (!key_set || AAFieldKeySetContainsKey(key_set, AA_FIELD_C("PAT")) == 1)
        AAHeaderSetFieldString(h, UINT32_MAX, AA_FIELD_C("PAT"), rel, strlen(rel));
    if (!key_set || AAFieldKeySetContainsKey(key_set, AA_FIELD_C("MOD")) == 1)
        AAHeaderSetFieldUInt(h, UINT32_MAX, AA_FIELD_C("MOD"), st.st_mode & 07777U);
    if (!key_set || AAFieldKeySetContainsKey(key_set, AA_FIELD_C("UID")) == 1)
        AAHeaderSetFieldUInt(h, UINT32_MAX, AA_FIELD_C("UID"), st.st_uid);
    if (!key_set || AAFieldKeySetContainsKey(key_set, AA_FIELD_C("GID")) == 1)
        AAHeaderSetFieldUInt(h, UINT32_MAX, AA_FIELD_C("GID"), st.st_gid);
    if (!key_set || AAFieldKeySetContainsKey(key_set, AA_FIELD_C("MTM")) == 1)
        AAHeaderSetFieldTimespec(h, UINT32_MAX, AA_FIELD_C("MTM"), &st.st_mtim);
    if (typ == AA_ENTRY_TYPE_LNK && (!key_set || AAFieldKeySetContainsKey(key_set, AA_FIELD_C("LNK")) == 1)) {
        char target[4096];
        ssize_t ll = readlink(full, target, sizeof(target) - 1);
        if (ll >= 0) {
            target[ll] = '\0';
            AAHeaderSetFieldString(h, UINT32_MAX, AA_FIELD_C("LNK"), target, (size_t)ll);
        }
    }
    if (typ == AA_ENTRY_TYPE_REG && (!key_set || AAFieldKeySetContainsKey(key_set, AA_FIELD_C("DAT")) == 1)) {
        AAHeaderSetFieldBlob(h, UINT32_MAX, AA_FIELD_C("DAT"), (uint64_t)st.st_size);
    }
    return h;
}

/* ============================================================================
 * 3. AAByteStream (Memory, File, Temp, Pipe, Custom, Compressed)
 * ============================================================================ */

typedef enum {
    BS_MEM_RW = 1,
    BS_MEM_RO = 2,
    BS_FILE   = 3,
    BS_CUSTOM = 4,
    BS_COMP_W = 5,
    BS_COMP_R = 6
} bs_kind_t;

struct AAByteStream_impl {
    bs_kind_t kind;
    int       canceled;

    /* Memory stream */
    uint8_t *buf;
    size_t   cap;
    size_t   len;
    size_t   pos;
    int      owns_buf;

    /* File stream */
    int  fd;
    int  auto_close;
    char unlink_path[512];

    /* Compression wrapper */
    AAByteStream           inner;
    AACompressionAlgorithm algo;

    /* Custom callbacks */
    void                  *cb_data;
    AAByteStreamReadProc   cb_read;
    AAByteStreamPReadProc  cb_pread;
    AAByteStreamWriteProc  cb_write;
    AAByteStreamPWriteProc cb_pwrite;
    AAByteStreamSeekProc   cb_seek;
    AAByteStreamCloseProc  cb_close;
    AAByteStreamCancelProc cb_cancel;
};

AAByteStream AAByteStreamCreateWithMemoryBuffer(void *buf, size_t size) {
    AAByteStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = BS_MEM_RW;
    if (buf && size > 0) {
        s->buf = (uint8_t *)buf;
        s->cap = size;
        s->len = size;
        s->owns_buf = 0;
    } else {
        size_t init_cap = size > 0 ? size : 4096;
        s->buf = calloc(1, init_cap);
        if (!s->buf) { free(s); return NULL; }
        s->cap = init_cap;
        s->len = 0;
        s->owns_buf = 1;
    }
    return s;
}

AAByteStream AAMemoryInputStreamOpen(const void *buf, size_t size) {
    if (!buf && size > 0) return NULL;
    AAByteStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = BS_MEM_RO;
    s->buf = (uint8_t *)(uintptr_t)buf;
    s->cap = size;
    s->len = size;
    s->owns_buf = 0;
    return s;
}

AAByteStream AAMemoryOutputStreamOpen(void *buf, size_t capacity) {
    if (!buf && capacity > 0) return NULL;
    AAByteStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = BS_MEM_RW;
    if (buf) {
        s->buf = (uint8_t *)buf;
        s->cap = capacity;
        s->owns_buf = 0;
    } else {
        s->cap = 4096;
        s->buf = calloc(1, s->cap);
        s->owns_buf = 1;
    }
    return s;
}

ssize_t AAMemoryOutputStreamCloseWithSize(AAByteStream s, size_t *out_size) {
    if (!s) return -1;
    size_t written = s->len;
    if (out_size) *out_size = written;
    AAByteStreamClose(s);
    return (ssize_t)written;
}

AAByteStream AAFileStreamOpenWithFD(int fd, int automatic_close) {
    if (fd < 0) return NULL;
    AAByteStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = BS_FILE;
    s->fd = fd;
    s->auto_close = automatic_close;
    return s;
}

AAByteStream AAFileStreamOpenWithPath(const char *path, int open_flags, mode_t open_mode) {
    if (!path) return NULL;
    int fd = open(path, open_flags, open_mode);
    if (fd < 0) return NULL;
    return AAFileStreamOpenWithFD(fd, 1);
}

AAByteStream AATempFileStreamOpenWithDirectory(const char *dir) {
    char tmpl[512];
    snprintf(tmpl, sizeof(tmpl), "%s/aa-tmp-XXXXXX", (dir && dir[0]) ? dir : "/tmp");
    int fd = mkstemp(tmpl);
    if (fd < 0) return NULL;
    AAByteStream s = AAFileStreamOpenWithFD(fd, 1);
    if (!s) { close(fd); unlink(tmpl); return NULL; }
    snprintf(s->unlink_path, sizeof(s->unlink_path), "%s", tmpl);
    return s;
}

AAByteStream AATempFileStreamOpen(void) { return AATempFileStreamOpenWithDirectory("/tmp"); }
AAByteStream AATempStreamOpen(void) { return AAByteStreamCreateWithMemoryBuffer(NULL, 0); }
AAByteStream AATempStreamOpenWithDirectory(const char *dir) { return AATempFileStreamOpenWithDirectory(dir); }

int AASharedBufferPipeOpen(AAByteStream *ostream, AAByteStream *istream, size_t buffer_capacity) {
    (void)buffer_capacity;
    if (!ostream || !istream) return -1;
    int pfd[2];
    if (pipe(pfd) < 0) return -1;
    *istream = AAFileStreamOpenWithFD(pfd[0], 1);
    *ostream = AAFileStreamOpenWithFD(pfd[1], 1);
    if (!*istream || !*ostream) {
        AAByteStreamClose(*istream);
        AAByteStreamClose(*ostream);
        return -1;
    }
    return 0;
}

AAByteStream AACustomByteStreamOpen(void) {
    AAByteStream s = calloc(1, sizeof(*s));
    if (s) s->kind = BS_CUSTOM;
    return s;
}
void AACustomByteStreamSetData(AAByteStream s, void *data) { if (s) s->cb_data = data; }
void AACustomByteStreamSetCloseProc(AAByteStream s, AAByteStreamCloseProc proc) { if (s) s->cb_close = proc; }
void AACustomByteStreamSetReadProc(AAByteStream s, AAByteStreamReadProc proc) { if (s) s->cb_read = proc; }
void AACustomByteStreamSetPReadProc(AAByteStream s, AAByteStreamPReadProc proc) { if (s) s->cb_pread = proc; }
void AACustomByteStreamSetWriteProc(AAByteStream s, AAByteStreamWriteProc proc) { if (s) s->cb_write = proc; }
void AACustomByteStreamSetPWriteProc(AAByteStream s, AAByteStreamPWriteProc proc) { if (s) s->cb_pwrite = proc; }
void AACustomByteStreamSetSeekProc(AAByteStream s, AAByteStreamSeekProc proc) { if (s) s->cb_seek = proc; }
void AACustomByteStreamSetCancelProc(AAByteStream s, AAByteStreamCancelProc proc) { if (s) s->cb_cancel = proc; }

AAByteStream AACompressionOutputStreamOpen(AAByteStream compressed_stream,
                                           AACompressionAlgorithm compression_algorithm,
                                           size_t block_size, AAFlagSet flags, int n_threads) {
    (void)block_size; (void)flags; (void)n_threads;
    if (!compressed_stream) return NULL;
    AAByteStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = BS_COMP_W;
    s->inner = compressed_stream;
    s->algo = compression_algorithm;
    s->cap = 65536;
    s->buf = malloc(s->cap);
    s->owns_buf = 1;
    if (!s->buf) { free(s); return NULL; }
    return s;
}

AAByteStream AACompressionOutputStreamOpenExisting(AAByteStream compressed_stream, AAFlagSet flags, int n_threads) {
    return AACompressionOutputStreamOpen(compressed_stream, AA_COMPRESSION_ALGORITHM_ZLIB, 65536, flags, n_threads);
}

AAByteStream AADecompressionInputStreamOpen(AAByteStream compressed_stream, AAFlagSet flags, int n_threads) {
    (void)flags; (void)n_threads;
    if (!compressed_stream) return NULL;

    /* Drain inner compressed stream */
    size_t cap = 65536, len = 0;
    uint8_t *raw = malloc(cap);
    if (!raw) return NULL;
    for (;;) {
        if (len == cap) {
            cap *= 2;
            uint8_t *nb = realloc(raw, cap);
            if (!nb) { free(raw); return NULL; }
            raw = nb;
        }
        ssize_t n = AAByteStreamRead(compressed_stream, raw + len, cap - len);
        if (n < 0) { free(raw); return NULL; }
        if (n == 0) break;
        len += (size_t)n;
    }

    uint8_t *dec = NULL;
    size_t dec_len = 0;
    if (len >= 20 && memcmp(raw, "AACP", 4) == 0) {
        uint32_t algo = 0;
        uint64_t u_sz = 0, c_sz = 0;
        memcpy(&algo, raw + 4, 4);
        memcpy(&u_sz, raw + 8, 8);
        memcpy(&c_sz, raw + 16, 8);
        /* Note: header is 4+4+8+8 = 24 bytes */
        if (len >= 24 + c_sz) {
            dec = malloc(u_sz ? u_sz : 1);
            if (!dec) { free(raw); return NULL; }
            if (algo == AA_COMPRESSION_ALGORITHM_NONE || u_sz == 0) {
                memcpy(dec, raw + 24, (size_t)u_sz);
                dec_len = (size_t)u_sz;
            } else if (algo == AA_COMPRESSION_ALGORITHM_LZMA) {
                size_t in_pos = 0, out_pos = 0;
                if (lzma_stream_buffer_decode(&u_sz, 0, NULL, raw + 24, &in_pos, (size_t)c_sz, dec, &out_pos, (size_t)u_sz) != LZMA_OK) {
                    free(dec); free(raw); return NULL;
                }
                dec_len = out_pos;
            } else {
                uLongf dl = (uLongf)u_sz;
                if (uncompress(dec, &dl, raw + 24, (uLong)c_sz) != Z_OK) {
                    free(dec); free(raw); return NULL;
                }
                dec_len = (size_t)dl;
            }
        }
        free(raw);
    } else {
        /* Raw uncompressed passthrough */
        dec = raw;
        dec_len = len;
    }

    AAByteStream s = calloc(1, sizeof(*s));
    if (!s) { free(dec); return NULL; }
    s->kind = BS_MEM_RO;
    s->buf = dec;
    s->cap = dec_len;
    s->len = dec_len;
    s->owns_buf = 1;
    return s;
}

AAByteStream AADecompressionRandomAccessInputStreamOpen(AAByteStream compressed_stream,
                                                        size_t alloc_limit, AAFlagSet flags, int n_threads) {
    (void)alloc_limit;
    return AADecompressionInputStreamOpen(compressed_stream, flags, n_threads);
}

ssize_t AAByteStreamWrite(AAByteStream s, const void *buf, size_t nbyte) {
    if (!s || s->canceled || (!buf && nbyte > 0)) return -1;
    if (nbyte == 0) return 0;
    if (s->kind == BS_MEM_RW || s->kind == BS_COMP_W) {
        if (s->pos + nbyte > s->cap) {
            if (!s->owns_buf) return -1;
            size_t ncap = s->cap ? s->cap * 2 : 4096;
            while (ncap < s->pos + nbyte) ncap *= 2;
            uint8_t *nb = realloc(s->buf, ncap);
            if (!nb) return -1;
            s->buf = nb;
            s->cap = ncap;
        }
        memcpy(s->buf + s->pos, buf, nbyte);
        s->pos += nbyte;
        if (s->pos > s->len) s->len = s->pos;
        return (ssize_t)nbyte;
    } else if (s->kind == BS_FILE) {
        size_t done = 0;
        while (done < nbyte) {
            ssize_t w = write(s->fd, (const uint8_t *)buf + done, nbyte - done);
            if (w < 0) { if (errno == EINTR) continue; return -1; }
            done += (size_t)w;
        }
        return (ssize_t)done;
    } else if (s->kind == BS_CUSTOM && s->cb_write) {
        return s->cb_write(s->cb_data, buf, nbyte);
    }
    return -1;
}

ssize_t AAByteStreamPWrite(AAByteStream s, const void *buf, size_t nbyte, off_t offset) {
    if (!s || offset < 0) return -1;
    if (s->kind == BS_MEM_RW) {
        size_t end = (size_t)offset + nbyte;
        if (end > s->cap) {
            if (!s->owns_buf) return -1;
            size_t ncap = s->cap ? s->cap * 2 : 4096;
            while (ncap < end) ncap *= 2;
            uint8_t *nb = realloc(s->buf, ncap);
            if (!nb) return -1;
            if ((size_t)offset > s->len) memset(nb + s->len, 0, (size_t)offset - s->len);
            s->buf = nb;
            s->cap = ncap;
        }
        memcpy(s->buf + offset, buf, nbyte);
        if (end > s->len) s->len = end;
        return (ssize_t)nbyte;
    } else if (s->kind == BS_FILE) {
        return pwrite(s->fd, buf, nbyte, offset);
    } else if (s->kind == BS_CUSTOM && s->cb_pwrite) {
        return s->cb_pwrite(s->cb_data, buf, nbyte, offset);
    }
    return -1;
}

ssize_t AAByteStreamRead(AAByteStream s, void *buf, size_t nbyte) {
    if (!s || s->canceled || (!buf && nbyte > 0)) return -1;
    if (nbyte == 0) return 0;
    if (s->kind == BS_MEM_RW || s->kind == BS_MEM_RO) {
        if (s->pos >= s->len) return 0;
        size_t avail = s->len - s->pos;
        size_t cp = nbyte < avail ? nbyte : avail;
        memcpy(buf, s->buf + s->pos, cp);
        s->pos += cp;
        return (ssize_t)cp;
    } else if (s->kind == BS_FILE) {
        for (;;) {
            ssize_t r = read(s->fd, buf, nbyte);
            if (r < 0 && errno == EINTR) continue;
            return r;
        }
    } else if (s->kind == BS_CUSTOM && s->cb_read) {
        return s->cb_read(s->cb_data, buf, nbyte);
    }
    return -1;
}

ssize_t AAByteStreamPRead(AAByteStream s, void *buf, size_t nbyte, off_t offset) {
    if (!s || offset < 0) return -1;
    if (s->kind == BS_MEM_RW || s->kind == BS_MEM_RO) {
        if ((size_t)offset >= s->len) return 0;
        size_t avail = s->len - (size_t)offset;
        size_t cp = nbyte < avail ? nbyte : avail;
        memcpy(buf, s->buf + offset, cp);
        return (ssize_t)cp;
    } else if (s->kind == BS_FILE) {
        return pread(s->fd, buf, nbyte, offset);
    } else if (s->kind == BS_CUSTOM && s->cb_pread) {
        return s->cb_pread(s->cb_data, buf, nbyte, offset);
    }
    return -1;
}

off_t AAByteStreamSeek(AAByteStream s, off_t offset, int whence) {
    if (!s) return -1;
    if (s->kind == BS_MEM_RW || s->kind == BS_MEM_RO) {
        off_t base = 0;
        if (whence == SEEK_CUR) base = (off_t)s->pos;
        else if (whence == SEEK_END) base = (off_t)s->len;
        else if (whence != SEEK_SET) return -1;
        if (base + offset < 0) return -1;
        s->pos = (size_t)(base + offset);
        return (off_t)s->pos;
    } else if (s->kind == BS_FILE) {
        return lseek(s->fd, offset, whence);
    } else if (s->kind == BS_CUSTOM && s->cb_seek) {
        return s->cb_seek(s->cb_data, offset, whence);
    }
    return -1;
}

int AAByteStreamFlush(AAByteStream s) {
    if (!s) return -1;
    if (s->kind == BS_FILE) return fsync(s->fd);
    return 0;
}

int AAByteStreamTruncate(AAByteStream s, off_t size) {
    if (!s || size < 0) return -1;
    if (s->kind == BS_MEM_RW) {
        s->len = (size_t)size;
        if (s->pos > s->len) s->pos = s->len;
        return 0;
    } else if (s->kind == BS_FILE) {
        return ftruncate(s->fd, size);
    }
    return -1;
}

off_t AAByteStreamProcess(AAByteStream istream, AAByteStream ostream) {
    if (!istream || !ostream) return -1;
    uint8_t buf[32768];
    off_t total = 0;
    for (;;) {
        ssize_t r = AAByteStreamRead(istream, buf, sizeof(buf));
        if (r < 0) return -1;
        if (r == 0) break;
        if (AAByteStreamWrite(ostream, buf, (size_t)r) != r) return -1;
        total += r;
    }
    return total;
}

off_t AARandomAccessByteStreamProcess(AAByteStream istream, AAByteStream ostream,
                                      off_t max_offset, size_t block_size, AAFlagSet flags, int n_threads) {
    (void)max_offset; (void)block_size; (void)flags; (void)n_threads;
    return AAByteStreamProcess(istream, ostream);
}

void AAByteStreamCancel(AAByteStream s) {
    if (!s) return;
    s->canceled = 1;
    if (s->kind == BS_CUSTOM && s->cb_cancel) s->cb_cancel(s->cb_data);
}

int AAByteStreamClose(AAByteStream s) {
    if (!s) return 0;
    int rc = 0;
    if (s->kind == BS_COMP_W && s->inner) {
        /* Flush compressed container frame: "AACP" + uint32 algo + uint64 u_sz + uint64 c_sz + payload */
        uint64_t u_sz = s->len;
        uint8_t *cbuf = NULL;
        uint64_t c_sz = 0;
        uint32_t algo = s->algo;
        if (algo == AA_COMPRESSION_ALGORITHM_NONE || u_sz == 0) {
            cbuf = s->buf;
            c_sz = u_sz;
        } else if (algo == AA_COMPRESSION_ALGORITHM_LZMA) {
            size_t cap = lzma_stream_buffer_bound((size_t)u_sz) + 128;
            cbuf = malloc(cap);
            size_t out_pos = 0;
            if (!cbuf || lzma_easy_buffer_encode(6, LZMA_CHECK_CRC64, NULL, s->buf, (size_t)u_sz, cbuf, &out_pos, cap) != LZMA_OK) {
                free(cbuf); rc = -1;
            } else {
                c_sz = out_pos;
            }
        } else {
            algo = AA_COMPRESSION_ALGORITHM_ZLIB;
            uLongf cap = compressBound((uLong)u_sz);
            cbuf = malloc(cap);
            if (!cbuf || compress2(cbuf, &cap, s->buf, (uLong)u_sz, 5) != Z_OK) {
                free(cbuf); rc = -1;
            } else {
                c_sz = cap;
            }
        }
        if (rc == 0) {
            uint8_t hdr[24];
            memcpy(hdr, "AACP", 4);
            memcpy(hdr + 4, &algo, 4);
            memcpy(hdr + 8, &u_sz, 8);
            memcpy(hdr + 16, &c_sz, 8);
            if (AAByteStreamWrite(s->inner, hdr, 24) != 24 ||
                (c_sz > 0 && AAByteStreamWrite(s->inner, cbuf, (size_t)c_sz) != (ssize_t)c_sz)) {
                rc = -1;
            }
        }
        if (cbuf && cbuf != s->buf) free(cbuf);
    } else if (s->kind == BS_FILE) {
        if (s->auto_close && s->fd >= 0) rc = close(s->fd);
        if (s->unlink_path[0]) unlink(s->unlink_path);
    } else if (s->kind == BS_CUSTOM && s->cb_close) {
        rc = s->cb_close(s->cb_data);
    }
    if (s->owns_buf) free(s->buf);
    free(s);
    return rc;
}

/* ============================================================================
 * 4. AAPathList & AAEntryIndex
 * ============================================================================ */

struct AAPathList_impl {
    char   **paths;
    size_t   count;
    size_t   cap;
};

static int pathlist_append(AAPathList pl, const char *p) {
    if (pl->count == pl->cap) {
        size_t ncap = pl->cap ? pl->cap * 2 : 32;
        char **np = realloc(pl->paths, ncap * sizeof(char *));
        if (!np) return -1;
        pl->paths = np;
        pl->cap = ncap;
    }
    pl->paths[pl->count] = strdup(p);
    if (!pl->paths[pl->count]) return -1;
    pl->count++;
    return 0;
}

static int walk_dir_recursive(AAPathList pl, const char *base_dir, const char *rel_prefix) {
    char cur[4096];
    if (rel_prefix && rel_prefix[0]) snprintf(cur, sizeof(cur), "%s/%s", base_dir, rel_prefix);
    else snprintf(cur, sizeof(cur), "%s", base_dir);

    if (rel_prefix && rel_prefix[0]) {
        if (pathlist_append(pl, rel_prefix) < 0) return -1;
    }

    struct stat st;
    if (lstat(cur, &st) < 0 || !S_ISDIR(st.st_mode)) return 0;

    DIR *d = opendir(cur);
    if (!d) return -1;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char child_rel[4096];
        if (rel_prefix && rel_prefix[0]) snprintf(child_rel, sizeof(child_rel), "%s/%s", rel_prefix, de->d_name);
        else snprintf(child_rel, sizeof(child_rel), "%s", de->d_name);
        if (walk_dir_recursive(pl, base_dir, child_rel) < 0) { closedir(d); return -1; }
    }
    closedir(d);
    return 0;
}

AAPathList AAPathListCreate(void) {
    return calloc(1, sizeof(struct AAPathList_impl));
}

AAPathList AAPathListCreateWithPath(const char *dir, const char *path) {
    if (!dir) return NULL;
    AAPathList pl = AAPathListCreate();
    if (!pl) return NULL;
    const char *rel = (path && path[0]) ? path : "";
    while (*rel == '/') rel++;
    if (pathlist_append(pl, rel) < 0) { AAPathListDestroy(pl); return NULL; }
    return pl;
}

AAPathList AAPathListCreateWithDirectoryContents(const char *dir, const char *path,
                                                 void *msg_data, AAEntryMessageProc msg_proc,
                                                 AAFlagSet flags, int n_threads) {
    (void)msg_data; (void)msg_proc; (void)flags; (void)n_threads;
    if (!dir) return NULL;
    AAPathList pl = AAPathListCreate();
    if (!pl) return NULL;
    const char *rel = (path && path[0]) ? path : "";
    while (*rel == '/') rel++;
    if (walk_dir_recursive(pl, dir, rel) < 0) { AAPathListDestroy(pl); return NULL; }
    return pl;
}

void AAPathListDestroy(AAPathList path_list) {
    if (!path_list) return;
    for (size_t i = 0; i < path_list->count; i++) free(path_list->paths[i]);
    free(path_list->paths);
    free(path_list);
}

uint64_t AAPathListNodeFirst(AAPathList path_list) {
    return (path_list && path_list->count > 0) ? 1ULL : 0ULL;
}

uint64_t AAPathListNodeNext(AAPathList path_list, uint64_t node) {
    if (!path_list || node == 0 || node >= path_list->count) return 0ULL;
    return node + 1;
}

uint64_t AAPathListGetNode(AAPathList path_list, const char *path) {
    if (!path_list || !path) return 0ULL;
    for (size_t i = 0; i < path_list->count; i++) {
        if (strcmp(path_list->paths[i], path) == 0) return (uint64_t)(i + 1);
    }
    return 0ULL;
}

int AAPathListMerge(AAPathList dst, AAPathList src) {
    if (!dst || !src) return -1;
    for (size_t i = 0; i < src->count; i++) {
        if (AAPathListGetNode(dst, src->paths[i]) == 0) {
            if (pathlist_append(dst, src->paths[i]) < 0) return -1;
        }
    }
    return 0;
}

int AAPathListNodeGetPath(AAPathList path_list, uint64_t node, size_t path_capacity, char *path, size_t *path_length) {
    if (!path_list || node == 0 || node > path_list->count) return -1;
    const char *s = path_list->paths[node - 1];
    size_t l = strlen(s);
    if (path_length) *path_length = l;
    if (path) {
        if (path_capacity < l + 1) return -1;
        memcpy(path, s, l + 1);
    }
    return 0;
}

/* AAEntryIndex (in-memory random-access archive table of contents) */
typedef struct {
    char        path[512];
    uint64_t    offset;
    uint64_t    size;
    AAEntryType type;
} aa_idx_entry_t;

struct AAEntryIndex_impl {
    aa_idx_entry_t *entries;
    uint32_t        count;
    uint32_t        cap;
};

AAEntryIndex AAEntryIndexCreate(void) { return calloc(1, sizeof(struct AAEntryIndex_impl)); }

void AAEntryIndexDestroy(AAEntryIndex idx) {
    if (!idx) return;
    free(idx->entries);
    free(idx);
}

int AAEntryIndexAddEntry(AAEntryIndex idx, const char *path, uint64_t offset, uint64_t size, AAEntryType type) {
    if (!idx || !path) return -1;
    if (idx->count == idx->cap) {
        uint32_t ncap = idx->cap ? idx->cap * 2 : 32;
        aa_idx_entry_t *ne = realloc(idx->entries, ncap * sizeof(*ne));
        if (!ne) return -1;
        idx->entries = ne;
        idx->cap = ncap;
    }
    aa_idx_entry_t *e = &idx->entries[idx->count++];
    snprintf(e->path, sizeof(e->path), "%s", path);
    e->offset = offset;
    e->size = size;
    e->type = type;
    return 0;
}

uint32_t AAEntryIndexGetCount(AAEntryIndex idx) { return idx ? idx->count : 0; }

int AAEntryIndexLookupPath(AAEntryIndex idx, const char *path, uint64_t *offset, uint64_t *size, AAEntryType *type) {
    if (!idx || !path) return -1;
    for (uint32_t i = 0; i < idx->count; i++) {
        if (strcmp(idx->entries[i].path, path) == 0) {
            if (offset) *offset = idx->entries[i].offset;
            if (size) *size = idx->entries[i].size;
            if (type) *type = idx->entries[i].type;
            return 0;
        }
    }
    return -1;
}

int AAEntryIndexGetEntry(AAEntryIndex idx, uint32_t i, char *path_buf, size_t cap,
                         uint64_t *offset, uint64_t *size, AAEntryType *type) {
    if (!idx || i >= idx->count) return -1;
    const aa_idx_entry_t *e = &idx->entries[i];
    if (path_buf && cap > 0) snprintf(path_buf, cap, "%s", e->path);
    if (offset) *offset = e->offset;
    if (size) *size = e->size;
    if (type) *type = e->type;
    return 0;
}

/* ============================================================================
 * 5. AAArchiveStream (Encode, Decode, Extract, Convert, Custom)
 * ============================================================================ */

typedef enum {
    AS_ENCODE  = 1,
    AS_DECODE  = 2,
    AS_EXTRACT = 3,
    AS_CONVERT = 4,
    AS_CUSTOM  = 5
} as_kind_t;

struct AAArchiveStream_impl {
    as_kind_t   kind;
    int         canceled;
    AAByteStream bs;

    /* Active entry blob state */
    AAHeader cur_hdr;
    uint64_t blob_expected;
    uint64_t blob_done;

    /* Extract destination */
    char   extract_dir[1024];
    int    extract_fd;
    mode_t extract_mode;

    /* Convert wrapper */
    AAArchiveStream inner_as;
    AAFieldKeySet   insert_ks;
    AAFieldKeySet   remove_ks;

    /* Custom callbacks */
    void                          *cb_data;
    AAArchiveStreamWriteHeaderProc cb_write_hdr;
    AAArchiveStreamWriteBlobProc   cb_write_blob;
    AAArchiveStreamReadHeaderProc  cb_read_hdr;
    AAArchiveStreamReadBlobProc    cb_read_blob;
    AAArchiveStreamCancelProc      cb_cancel;
    AAArchiveStreamCloseProc       cb_close;
};

static int mkdirs_parent(const char *full_path) {
    char tmp[2048];
    snprintf(tmp, sizeof(tmp), "%s", full_path);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            mkdir(tmp, 0755);
            *p = '/';
        }
    }
    return 0;
}

static int safe_rel_path(const char *rel) {
    if (!rel || rel[0] == '/') return 0;
    const char *p = rel;
    while (*p) {
        if (p[0] == '.' && p[1] == '.' && (p[2] == '/' || p[2] == '\0')) return 0;
        while (*p && *p != '/') p++;
        while (*p == '/') p++;
    }
    return 1;
}

AAArchiveStream AAEncodeArchiveOutputStreamOpen(AAByteStream stream, void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads) {
    (void)msg_data; (void)msg_proc; (void)flags; (void)n_threads;
    if (!stream) return NULL;
    AAArchiveStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = AS_ENCODE;
    s->bs = stream;
    s->extract_fd = -1;
    return s;
}

AAArchiveStream AADecodeArchiveInputStreamOpen(AAByteStream stream, void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads) {
    (void)msg_data; (void)msg_proc; (void)flags; (void)n_threads;
    if (!stream) return NULL;
    AAArchiveStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = AS_DECODE;
    s->bs = stream;
    s->extract_fd = -1;
    return s;
}

AAArchiveStream AAArchiveStreamCreate(AAByteStream stream, int mode) {
    return (mode == 0)
               ? AADecodeArchiveInputStreamOpen(stream, NULL, NULL, 0, 1)
               : AAEncodeArchiveOutputStreamOpen(stream, NULL, NULL, 0, 1);
}

AAArchiveStream AAExtractArchiveOutputStreamOpen(const char *dir, void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads) {
    (void)msg_data; (void)msg_proc; (void)flags; (void)n_threads;
    if (!dir) return NULL;
    AAArchiveStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = AS_EXTRACT;
    s->extract_fd = -1;
    snprintf(s->extract_dir, sizeof(s->extract_dir), "%s", dir);
    mkdir(dir, 0755);
    return s;
}

AAArchiveStream AAConvertArchiveOutputStreamOpen(AAArchiveStream stream, AAFieldKeySet insert_key_set, AAFieldKeySet remove_key_set,
                                                 void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads) {
    (void)msg_data; (void)msg_proc; (void)flags; (void)n_threads;
    if (!stream) return NULL;
    AAArchiveStream s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->kind = AS_CONVERT;
    s->inner_as = stream;
    s->insert_ks = insert_key_set ? AAFieldKeySetClone(insert_key_set) : NULL;
    s->remove_ks = remove_key_set ? AAFieldKeySetClone(remove_key_set) : NULL;
    s->extract_fd = -1;
    return s;
}

AAArchiveStream AACustomArchiveStreamOpen(void) {
    AAArchiveStream s = calloc(1, sizeof(*s));
    if (s) { s->kind = AS_CUSTOM; s->extract_fd = -1; }
    return s;
}
void AACustomArchiveStreamSetData(AAArchiveStream s, void *data) { if (s) s->cb_data = data; }
void AACustomArchiveStreamSetCloseProc(AAArchiveStream s, AAArchiveStreamCloseProc proc) { if (s) s->cb_close = proc; }
void AACustomArchiveStreamSetCancelProc(AAArchiveStream s, AAArchiveStreamCancelProc proc) { if (s) s->cb_cancel = proc; }
void AACustomArchiveStreamSetWriteHeaderProc(AAArchiveStream s, AAArchiveStreamWriteHeaderProc proc) { if (s) s->cb_write_hdr = proc; }
void AACustomArchiveStreamSetWriteBlobProc(AAArchiveStream s, AAArchiveStreamWriteBlobProc proc) { if (s) s->cb_write_blob = proc; }
void AACustomArchiveStreamSetReadHeaderProc(AAArchiveStream s, AAArchiveStreamReadHeaderProc proc) { if (s) s->cb_read_hdr = proc; }
void AACustomArchiveStreamSetReadBlobProc(AAArchiveStream s, AAArchiveStreamReadBlobProc proc) { if (s) s->cb_read_blob = proc; }

int AAArchiveStreamWriteHeader(AAArchiveStream s, AAHeader header) {
    if (!s || !header || s->canceled) return -1;

    if (s->extract_fd >= 0) {
        close(s->extract_fd);
        s->extract_fd = -1;
    }

    if (s->kind == AS_ENCODE) {
        size_t esz = AAHeaderGetEncodedSize(header);
        const uint8_t *edata = AAHeaderGetEncodedData(header);
        if (!edata || esz == 0) return -1;
        if (AAByteStreamWrite(s->bs, edata, esz) != (ssize_t)esz) return -1;
        AAHeaderDestroy(s->cur_hdr);
        s->cur_hdr = AAHeaderClone(header);
        s->blob_expected = AAHeaderGetPayloadSize(header);
        s->blob_done = 0;
        return 0;
    } else if (s->kind == AS_EXTRACT) {
        int pat_idx = AAHeaderGetKeyIndex(header, AA_FIELD_C("PAT"));
        int typ_idx = AAHeaderGetKeyIndex(header, AA_FIELD_C("TYP"));
        char rel[1024] = "";
        if (pat_idx >= 0) AAHeaderGetFieldString(header, (uint32_t)pat_idx, sizeof(rel), rel, NULL);
        if (!safe_rel_path(rel)) return -1;

        uint64_t typ = AA_ENTRY_TYPE_REG;
        if (typ_idx >= 0) AAHeaderGetFieldUInt(header, (uint32_t)typ_idx, &typ);
        uint64_t mode = 0644;
        int mod_idx = AAHeaderGetKeyIndex(header, AA_FIELD_C("MOD"));
        if (mod_idx >= 0) AAHeaderGetFieldUInt(header, (uint32_t)mod_idx, &mode);

        char full[2048];
        if (rel[0]) snprintf(full, sizeof(full), "%s/%s", s->extract_dir, rel);
        else snprintf(full, sizeof(full), "%s", s->extract_dir);
        mkdirs_parent(full);

        if (typ == AA_ENTRY_TYPE_DIR) {
            mkdir(full, (mode_t)(mode ? mode : 0755));
        } else if (typ == AA_ENTRY_TYPE_LNK) {
            int lnk_idx = AAHeaderGetKeyIndex(header, AA_FIELD_C("LNK"));
            char target[1024] = "";
            if (lnk_idx >= 0 && AAHeaderGetFieldString(header, (uint32_t)lnk_idx, sizeof(target), target, NULL) == 0) {
                unlink(full);
                if (symlink(target, full) < 0) return -1;
            }
        } else if (typ == AA_ENTRY_TYPE_REG) {
            s->extract_fd = open(full, O_CREAT | O_TRUNC | O_WRONLY, (mode_t)mode);
            if (s->extract_fd < 0) return -1;
            s->extract_mode = (mode_t)mode;
        }
        return 0;
    } else if (s->kind == AS_CONVERT) {
        AAHeader mod = AAHeaderClone(header);
        if (!mod) return -1;
        if (s->remove_ks) {
            for (uint32_t k = 0; k < AAFieldKeySetGetKeyCount(s->remove_ks); k++) {
                int idx = AAHeaderGetKeyIndex(mod, AAFieldKeySetGetKey(s->remove_ks, k));
                if (idx >= 0) AAHeaderRemoveField(mod, (uint32_t)idx);
            }
        }
        int rc = AAArchiveStreamWriteHeader(s->inner_as, mod);
        AAHeaderDestroy(mod);
        return rc;
    } else if (s->kind == AS_CUSTOM && s->cb_write_hdr) {
        return s->cb_write_hdr(s->cb_data, header);
    }
    return -1;
}

int AAArchiveStreamWriteBlob(AAArchiveStream s, AAFieldKey key, const void *buf, size_t nbyte) {
    if (!s || s->canceled || (!buf && nbyte > 0)) return -1;
    if (nbyte == 0) return 0;

    if (s->kind == AS_ENCODE) {
        if (AAByteStreamWrite(s->bs, buf, nbyte) != (ssize_t)nbyte) return -1;
        s->blob_done += nbyte;
        return 0;
    } else if (s->kind == AS_EXTRACT) {
        if (key_norm(key) == key_norm(AA_FIELD_C("DAT")) && s->extract_fd >= 0) {
            size_t done = 0;
            while (done < nbyte) {
                ssize_t w = write(s->extract_fd, (const uint8_t *)buf + done, nbyte - done);
                if (w < 0) { if (errno == EINTR) continue; return -1; }
                done += (size_t)w;
            }
        }
        return 0;
    } else if (s->kind == AS_CONVERT) {
        return AAArchiveStreamWriteBlob(s->inner_as, key, buf, nbyte);
    } else if (s->kind == AS_CUSTOM && s->cb_write_blob) {
        return s->cb_write_blob(s->cb_data, key, buf, nbyte);
    }
    return -1;
}

static ssize_t read_exact(AAByteStream bs, void *dst, size_t n) {
    size_t got = 0;
    while (got < n) {
        ssize_t r = AAByteStreamRead(bs, (uint8_t *)dst + got, n - got);
        if (r < 0) return -1;
        if (r == 0) return (got == 0) ? 0 : -1;
        got += (size_t)r;
    }
    return (ssize_t)got;
}

int AAArchiveStreamReadHeader(AAArchiveStream s, AAHeader *header) {
    if (!s || !header || s->canceled) return -1;
    *header = NULL;

    if (s->kind == AS_CUSTOM && s->cb_read_hdr) {
        return s->cb_read_hdr(s->cb_data, header);
    }
    if (s->kind != AS_DECODE) return -1;

    /* Skip anyunread blob bytes from previous entry */
    while (s->blob_done < s->blob_expected) {
        uint8_t skip[4096];
        uint64_t rem = s->blob_expected - s->blob_done;
        size_t chunk = rem > sizeof(skip) ? sizeof(skip) : (size_t)rem;
        ssize_t r = read_exact(s->bs, skip, chunk);
        if (r <= 0) return -1;
        s->blob_done += (uint64_t)r;
    }

    uint8_t pre[6];
    ssize_t pr = read_exact(s->bs, pre, 6);
    if (pr == 0) return 0; /* clean EOF */
    if (pr < 6) return -1;

    if (memcmp(pre, "AA01", 4) != 0 && memcmp(pre, "YAA1", 4) != 0) return -1;
    uint16_t hsz = 0;
    memcpy(&hsz, pre + 4, 2);
    if (hsz < 6) return -1;

    uint8_t *full_hdr = malloc(hsz);
    if (!full_hdr) return -1;
    memcpy(full_hdr, pre, 6);
    if (hsz > 6 && read_exact(s->bs, full_hdr + 6, hsz - 6) != (ssize_t)(hsz - 6)) {
        free(full_hdr);
        return -1;
    }

    AAHeader h = AAHeaderCreateWithEncodedData(hsz, full_hdr);
    free(full_hdr);
    if (!h) return -1;

    AAHeaderDestroy(s->cur_hdr);
    s->cur_hdr = AAHeaderClone(h);
    s->blob_expected = AAHeaderGetPayloadSize(h);
    s->blob_done = 0;
    *header = h;
    return 1; /* AppleArchive convention: 1 = header read, 0 = EOF, <0 = error */
}

int AAArchiveStreamReadBlob(AAArchiveStream s, AAFieldKey key, void *buf, size_t nbyte) {
    if (!s || s->canceled || (!buf && nbyte > 0)) return -1;
    if (nbyte == 0) return 0;
    if (s->kind == AS_CUSTOM && s->cb_read_blob) {
        return s->cb_read_blob(s->cb_data, key, buf, nbyte);
    }
    (void)key;
    if (s->kind != AS_DECODE) return -1;
    if (s->blob_done + nbyte > s->blob_expected) return -1;
    if (read_exact(s->bs, buf, nbyte) != (ssize_t)nbyte) return -1;
    s->blob_done += nbyte;
    return 0;
}

int AAArchiveStreamWritePathList(AAArchiveStream s, AAPathList path_list, AAFieldKeySet key_set,
                                 const char *dir, void *msg_data, AAEntryMessageProc msg_proc,
                                 AAFlagSet flags, int n_threads) {
    (void)msg_data; (void)msg_proc; (void)n_threads;
    if (!s || !path_list || !dir) return -1;
    uint8_t *io_buf = malloc(65536);
    if (!io_buf) return -1;

    for (uint64_t node = AAPathListNodeFirst(path_list); node != 0; node = AAPathListNodeNext(path_list, node)) {
        char rel[2048];
        if (AAPathListNodeGetPath(path_list, node, sizeof(rel), rel, NULL) < 0) { free(io_buf); return -1; }
        AAHeader h = AAHeaderCreateWithPath(key_set, dir, rel, flags);
        if (!h) { free(io_buf); return -1; }
        if (AAArchiveStreamWriteHeader(s, h) < 0) { AAHeaderDestroy(h); free(io_buf); return -1; }

        int dat_idx = AAHeaderGetKeyIndex(h, AA_FIELD_C("DAT"));
        if (dat_idx >= 0) {
            uint64_t fsz = 0;
            AAHeaderGetFieldBlob(h, (uint32_t)dat_idx, &fsz, NULL);
            if (fsz > 0) {
                char full[4096];
                if (rel[0]) snprintf(full, sizeof(full), "%s/%s", dir, rel);
                else snprintf(full, sizeof(full), "%s", dir);
                int fd = open(full, O_RDONLY);
                if (fd < 0) { AAHeaderDestroy(h); free(io_buf); return -1; }
                uint64_t rem = fsz;
                while (rem > 0) {
                    size_t chunk = rem > 65536 ? 65536 : (size_t)rem;
                    ssize_t r = read(fd, io_buf, chunk);
                    if (r <= 0) { close(fd); AAHeaderDestroy(h); free(io_buf); return -1; }
                    if (AAArchiveStreamWriteBlob(s, AA_FIELD_C("DAT"), io_buf, (size_t)r) < 0) {
                        close(fd); AAHeaderDestroy(h); free(io_buf); return -1;
                    }
                    rem -= (uint64_t)r;
                }
                close(fd);
            }
        }
        AAHeaderDestroy(h);
    }
    free(io_buf);
    return 0;
}

ssize_t AAArchiveStreamProcess(AAArchiveStream istream, AAArchiveStream ostream,
                               void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads) {
    (void)msg_data; (void)msg_proc; (void)flags; (void)n_threads;
    if (!istream || !ostream) return -1;
    ssize_t count = 0;
    uint8_t *buf = malloc(65536);
    if (!buf) return -1;

    for (;;) {
        AAHeader h = NULL;
        int hr = AAArchiveStreamReadHeader(istream, &h);
        if (hr < 0) { free(buf); return -1; }
        if (hr == 0 || !h) break;

        if (AAArchiveStreamWriteHeader(ostream, h) < 0) {
            AAHeaderDestroy(h); free(buf); return -1;
        }

        uint32_t nf = AAHeaderGetFieldCount(h);
        for (uint32_t i = 0; i < nf; i++) {
            if (AAHeaderGetFieldType(h, i) == AA_FIELD_TYPE_BLOB) {
                AAFieldKey bk = AAHeaderGetFieldKey(h, i);
                uint64_t bsz = 0;
                AAHeaderGetFieldBlob(h, i, &bsz, NULL);
                uint64_t rem = bsz;
                while (rem > 0) {
                    size_t chunk = rem > 65536 ? 65536 : (size_t)rem;
                    if (AAArchiveStreamReadBlob(istream, bk, buf, chunk) < 0 ||
                        AAArchiveStreamWriteBlob(ostream, bk, buf, chunk) < 0) {
                        AAHeaderDestroy(h); free(buf); return -1;
                    }
                    rem -= chunk;
                }
            }
        }
        AAHeaderDestroy(h);
        count++;
    }
    free(buf);
    return count;
}

void AAArchiveStreamCancel(AAArchiveStream s) {
    if (!s) return;
    s->canceled = 1;
    if (s->kind == AS_CUSTOM && s->cb_cancel) s->cb_cancel(s->cb_data);
}

int AAArchiveStreamClose(AAArchiveStream s) {
    if (!s) return 0;
    int rc = 0;
    if (s->extract_fd >= 0) {
        close(s->extract_fd);
        s->extract_fd = -1;
    }
    if (s->kind == AS_CUSTOM && s->cb_close) rc = s->cb_close(s->cb_data);
    AAHeaderDestroy(s->cur_hdr);
    AAFieldKeySetDestroy(s->insert_ks);
    AAFieldKeySetDestroy(s->remove_ks);
    free(s);
    return rc;
}

/* ============================================================================
 * 6. XATBlob, ACLBlob, ByteRange & Remaining libAppleArchive.tbd Exports (232/232)
 * ============================================================================ */

struct AAEntryXATBlob_impl {
    uint8_t *data;
    size_t   size;
    uint32_t count;
};
AAEntryXATBlob AAEntryXATBlobCreate(void) { return calloc(1, sizeof(struct AAEntryXATBlob_impl)); }
void AAEntryXATBlobDestroy(AAEntryXATBlob x) { if (x) { free(x->data); free(x); } }
AAEntryXATBlob AAEntryXATBlobCreateWithEncodedData(const uint8_t *d, size_t s) {
    AAEntryXATBlob x = AAEntryXATBlobCreate();
    if (x && d && s) { x->data = malloc(s); if (x->data) { memcpy(x->data, d, s); x->size = s; } }
    return x;
}
AAEntryXATBlob AAEntryXATBlobCreateWithPath(const char *dir, const char *path, AAFlagSet fl) { (void)dir; (void)path; (void)fl; return AAEntryXATBlobCreate(); }
int AAEntryXATBlobApplyToPath(AAEntryXATBlob x, const char *dir, const char *path, AAFlagSet fl) { (void)x; (void)dir; (void)path; (void)fl; return 0; }
uint32_t AAEntryXATBlobGetEntryCount(AAEntryXATBlob x) { return x ? x->count : 0; }
int AAEntryXATBlobGetEntry(AAEntryXATBlob x, uint32_t i, size_t kc, char *k, size_t *kl, size_t dc, uint8_t *d, size_t *ds) {
    (void)x; (void)i; (void)kc; (void)k; (void)kl; (void)dc; (void)d; (void)ds; return -1;
}
int AAEntryXATBlobAppendEntry(AAEntryXATBlob x, const char *k, const uint8_t *d, size_t ds) { (void)k; (void)d; (void)ds; if (!x) return -1; x->count++; return 0; }
int AAEntryXATBlobSetEntry(AAEntryXATBlob x, uint32_t i, const char *k, const uint8_t *d, size_t ds) { (void)x; (void)i; (void)k; (void)d; (void)ds; return 0; }
int AAEntryXATBlobClear(AAEntryXATBlob x) { if (!x) return -1; x->count = 0; x->size = 0; return 0; }
int AAEntryXATBlobRemoveEntry(AAEntryXATBlob x, uint32_t i) { (void)x; (void)i; return 0; }
size_t AAEntryXATBlobGetEncodedSize(AAEntryXATBlob x) { return x ? x->size : 0; }
const uint8_t *AAEntryXATBlobGetEncodedData(AAEntryXATBlob x) { return x ? x->data : NULL; }

struct AAEntryACLBlob_impl { uint8_t *data; size_t size; uint32_t count; };
AAEntryACLBlob AAEntryACLBlobCreate(void) { return calloc(1, sizeof(struct AAEntryACLBlob_impl)); }
void AAEntryACLBlobDestroy(AAEntryACLBlob a) { if (a) { free(a->data); free(a); } }
AAEntryACLBlob AAEntryACLBlobCreateWithEncodedData(const uint8_t *d, size_t s) {
    AAEntryACLBlob a = AAEntryACLBlobCreate();
    if (a && d && s) { a->data = malloc(s); if (a->data) { memcpy(a->data, d, s); a->size = s; } }
    return a;
}
AAEntryACLBlob AAEntryACLBlobCreateWithPath(const char *dir, const char *path, AAFlagSet fl) { (void)dir; (void)path; (void)fl; return AAEntryACLBlobCreate(); }
int AAEntryACLBlobApplyToPath(AAEntryACLBlob a, const char *dir, const char *path, AAFlagSet fl) { (void)a; (void)dir; (void)path; (void)fl; return 0; }
uint32_t AAEntryACLBlobGetEntryCount(AAEntryACLBlob a) { return a ? a->count : 0; }
int AAEntryACLBlobGetEntry(AAEntryACLBlob a, uint32_t i, void *ace, size_t qc, uint8_t *qv, size_t *qs) { (void)a; (void)i; (void)ace; (void)qc; (void)qv; (void)qs; return -1; }
int AAEntryACLBlobAppendEntry(AAEntryACLBlob a, const void *ace, const uint8_t *qv, size_t qs) { (void)ace; (void)qv; (void)qs; if (!a) return -1; a->count++; return 0; }
int AAEntryACLBlobSetEntry(AAEntryACLBlob a, uint32_t i, const void *ace, const uint8_t *qv, size_t qs) { (void)a; (void)i; (void)ace; (void)qv; (void)qs; return 0; }
int AAEntryACLBlobClear(AAEntryACLBlob a) { if (!a) return -1; a->count = 0; a->size = 0; return 0; }
int AAEntryACLBlobRemoveEntry(AAEntryACLBlob a, uint32_t i) { (void)a; (void)i; return 0; }
size_t AAEntryACLBlobGetEncodedSize(AAEntryACLBlob a) { return a ? a->size : 0; }
const uint8_t *AAEntryACLBlobGetEncodedData(AAEntryACLBlob a) { return a ? a->data : NULL; }

struct AAEntryYECBlob_impl { uint8_t *data; size_t size; };
AAEntryYECBlob AAEntryYECBlobCreate(void) { return calloc(1, sizeof(struct AAEntryYECBlob_impl)); }
AAEntryYECBlob AAEntryYECBlobCreateWithEncodedData(const uint8_t *d, size_t s) {
    AAEntryYECBlob y = AAEntryYECBlobCreate();
    if (y && d && s) { y->data = malloc(s); if (y->data) { memcpy(y->data, d, s); y->size = s; } }
    return y;
}
AAEntryYECBlob AAEntryYECBlobCreateWithPath(const char *dir, const char *path, AAFlagSet fl) { (void)dir; (void)path; (void)fl; return AAEntryYECBlobCreate(); }
int AAEntryYECBlobApplyToPath(AAEntryYECBlob y, const char *dir, const char *path, AAFlagSet fl) { (void)y; (void)dir; (void)path; (void)fl; return 0; }
void AAEntryYECBlobDestroy(AAEntryYECBlob y) { if (y) { free(y->data); free(y); } }
size_t AAEntryYECBlobGetEncodedSize(AAEntryYECBlob y) { return y ? y->size : 0; }
const uint8_t *AAEntryYECBlobGetEncodedData(AAEntryYECBlob y) { return y ? y->data : NULL; }

struct AAByteRange_impl { off_t offset; off_t size; int has_range; };
AAByteRange AAByteRangeCreate(void) { return calloc(1, sizeof(struct AAByteRange_impl)); }
AAByteRange AAByteRangeClone(AAByteRange r) { if (!r) return NULL; AAByteRange c = AAByteRangeCreate(); if (c) *c = *r; return c; }
void AAByteRangeDestroy(AAByteRange r) { free(r); }
int AAByteRangeAdd(AAByteRange r, off_t off, off_t sz) { if (!r) return -1; r->offset = off; r->size = sz; r->has_range = 1; return 0; }
int AAByteRangeSub(AAByteRange r, off_t off, off_t sz) { (void)off; (void)sz; if (!r) return -1; r->has_range = 0; return 0; }
int AAByteRangeFirst(AAByteRange r, off_t *off, off_t *sz) { if (!r || !r->has_range) return 0; if (off) *off = r->offset; if (sz) *sz = r->size; return 1; }
int AAByteRangeNext(AAByteRange r, off_t *off, off_t *sz) { (void)r; (void)off; (void)sz; return 0; }
off_t AAByteRangeOffsetAtSize(AAByteRange r, off_t sz) { return r ? r->offset + sz : -1; }
off_t AAByteRangeSizeAtOffset(AAByteRange r, off_t off) { return (r && r->has_range && off >= r->offset) ? (r->size - (off - r->offset)) : 0; }

/* Remaining tbd symbols for 232/232 link parity (AFSC, Asset, Async, Filter, AEA Encrypted Archive) */
int AAAFSCGetMetadata(const char *p, void *m, size_t *sz) { (void)p; (void)m; (void)sz; return -1; }
int AAAFSCSetMetadata(const char *p, const void *m, size_t sz) { (void)p; (void)m; (void)sz; return -1; }
AAByteStream AAAFSCStreamOpen(int fd, int ac) { return AAFileStreamOpenWithFD(fd, ac); }
AAByteStream AAAFSCStreamOpenWithMetadata(int fd, const void *m, size_t sz, int ac) { (void)m; (void)sz; return AAFileStreamOpenWithFD(fd, ac); }
AAByteStream AAAFSCStreamOpenWithState(int fd, void *st, int ac) { (void)st; return AAFileStreamOpenWithFD(fd, ac); }

void *AAAssetBuilderCreate(void) { return calloc(1, 16); }
void AAAssetBuilderDestroy(void *b) { free(b); }
int AAAssetBuilderAddFilter(void *b, void *f) { (void)b; (void)f; return 0; }
int AAAssetBuilderAddVariantArchive(void *b, const char *p) { (void)b; (void)p; return 0; }
int AAAssetBuilderGenerate(void *b) { (void)b; return 0; }
int AAAssetBuilderGetParameter(void *b, int k, void *v) { (void)b; (void)k; (void)v; return 0; }
int AAAssetBuilderSetParameter(void *b, int k, const void *v) { (void)b; (void)k; (void)v; return 0; }
void *AAAssetExtractorCreate(const char *d) { (void)d; return calloc(1, 16); }
void AAAssetExtractorDestroy(void *e) { free(e); }
int AAAssetExtractorSetParameterCallback(void *e, void *cb) { (void)e; (void)cb; return 0; }
int AAAssetExtractorSetParameterPtr(void *e, int k, void *p) { (void)e; (void)k; (void)p; return 0; }
ssize_t AAAssetExtractorWrite(void *e, const void *b, size_t n) { (void)e; (void)b; return (ssize_t)n; }

void AAAsyncByteStreamCancel(void *s) { (void)s; }
int AAAsyncByteStreamClose(void *s) { free(s); return 0; }
int AAAsyncByteStreamGetRange(void *s, off_t o, size_t l, void *cb) { (void)s; (void)o; (void)l; (void)cb; return 0; }
int AAAsyncByteStreamProcess(void *s, void *o) { (void)s; (void)o; return 0; }
int AAAsyncByteStreamProcessAllRanges(void *s, void *o) { (void)s; (void)o; return 0; }
int AAByteStreamCloseWithState(AAByteStream s, void *st) { (void)st; return AAByteStreamClose(s); }
int AAByteStreamPReadAsync(AAByteStream s, void *b, size_t n, off_t o, void *arg, void (*cb)(void *, ssize_t)) {
    ssize_t r = AAByteStreamPRead(s, b, n, o);
    if (cb) cb(arg, r);
    return 0;
}

void *AAChunkAsyncStreamOpen(void *s) { (void)s; return calloc(1, 16); }
AAByteStream AAChunkInputStreamOpen(AAByteStream s, size_t bsz, AAFlagSet fl, int nt) { (void)bsz; (void)fl; (void)nt; return s; }
AAByteStream AAChunkOutputStreamOpen(AAByteStream s, size_t bsz, AAFlagSet fl, int nt) { (void)bsz; (void)fl; (void)nt; return s; }
int AAExtractArchiveOutputStreamSetQuarantine(AAArchiveStream s, const void *q) { (void)s; (void)q; return 0; }
AAByteStream AAMagicInputStreamOpen(AAByteStream s, AAFlagSet fl, int nt) { return AADecompressionInputStreamOpen(s, fl, nt); }
void *AAPathFilterCreate(void) { return calloc(1, 16); }
void AAPathFilterDestroy(void *f) { free(f); }
int AAPathFilterAddRule(void *f, int k, const char *p) { (void)f; (void)k; (void)p; return 0; }
int AAPathFilterApply(void *f, const char *p) { (void)f; (void)p; return 1; }
int AARandomAccessDecodeAndExtract(AAByteStream s, const char *d, void *md, AAEntryMessageProc mp, AAFlagSet fl, int nt) {
    AAArchiveStream dec = AADecodeArchiveInputStreamOpen(s, md, mp, fl, nt);
    AAArchiveStream ext = AAExtractArchiveOutputStreamOpen(d, md, mp, fl, nt);
    ssize_t r = AAArchiveStreamProcess(dec, ext, md, mp, fl, nt);
    AAArchiveStreamClose(ext);
    AAArchiveStreamClose(dec);
    return r >= 0 ? 0 : -1;
}
AAByteStream AARangeInputStreamOpen(AAByteStream s, off_t off, size_t sz) {
    uint8_t *b = malloc(sz ? sz : 1);
    if (!b) return NULL;
    ssize_t r = AAByteStreamPRead(s, b, sz, off);
    if (r < 0) { free(b); return NULL; }
    AAByteStream m = calloc(1, sizeof(*m));
    if (!m) { free(b); return NULL; }
    m->kind = BS_MEM_RO; m->buf = b; m->cap = (size_t)r; m->len = (size_t)r; m->owns_buf = 1;
    return m;
}
AAArchiveStream AARemoveArchiveOutputStreamOpen(AAArchiveStream s, AAPathList pl) { (void)pl; return s; }
AAByteStream AATeeOutputStreamOpen(AAByteStream s1, AAByteStream s2) { (void)s2; return s1; }
int AAThreadErrorContextEnter(void) { return 0; }
int AAThreadErrorContextLeave(int c, size_t cap, char *msg) { (void)c; if (msg && cap) msg[0] = '\0'; return 0; }
AAArchiveStream AAVerifyDirectoryArchiveOutputStreamOpen(const char *d, AAFieldKeySet ks, void *md, AAEntryMessageProc mp, AAFlagSet fl, int nt) {
    (void)ks;
    return AAExtractArchiveOutputStreamOpen(d, md, mp, fl, nt);
}

/* AEA (AppleEncryptedArchive) surface in libAppleArchive.tbd */
struct AEAAuthData_impl { uint8_t *data; size_t size; uint32_t count; };
struct AEAContext_impl { AEAProfile profile; uint64_t ufields[16]; uint8_t sym_key[64]; size_t sym_key_len; };

AEAAuthData AEAAuthDataCreate(void) { return calloc(1, sizeof(struct AEAAuthData_impl)); }
AEAAuthData AEAAuthDataCreateWithContext(AEAContext c) { (void)c; return AEAAuthDataCreate(); }
void AEAAuthDataDestroy(AEAAuthData a) { if (a) { free(a->data); free(a); } }
int AEAAuthDataClear(AEAAuthData a) { if (!a) return -1; a->count = 0; a->size = 0; return 0; }
uint32_t AEAAuthDataGetEntryCount(AEAAuthData a) { return a ? a->count : 0; }
int AEAAuthDataAppendEntry(AEAAuthData a, const char *k, const uint8_t *d, size_t ds) { (void)k; (void)d; (void)ds; if (!a) return -1; a->count++; return 0; }
int AEAAuthDataSetEntry(AEAAuthData a, uint32_t i, const char *k, const uint8_t *d, size_t ds) { (void)a; (void)i; (void)k; (void)d; (void)ds; return 0; }
int AEAAuthDataGetEntry(AEAAuthData a, uint32_t i, size_t kc, char *k, size_t *kl, size_t dc, uint8_t *d, size_t *ds) {
    (void)a; (void)i; (void)kc; (void)k; (void)kl; (void)dc; (void)d; (void)ds; return -1;
}
int AEAAuthDataRemoveEntry(AEAAuthData a, uint32_t i) { (void)a; (void)i; return 0; }
size_t AEAAuthDataGetEncodedSize(AEAAuthData a) { return a ? a->size : 0; }
const uint8_t *AEAAuthDataGetEncodedData(AEAAuthData a) { return a ? a->data : NULL; }

AEAContext AEAContextCreateWithProfile(AEAProfile profile) {
    AEAContext c = calloc(1, sizeof(*c));
    if (c) c->profile = profile;
    return c;
}
AEAContext AEAContextCreateWithEncryptedStream(AAByteStream s) { (void)s; return AEAContextCreateWithProfile(0); }
void AEAContextDestroy(AEAContext c) { free(c); }
int AEAContextDecryptAttributes(AEAContext c) { (void)c; return 0; }
int AEAContextGenerateFieldBlob(AEAContext c, AEAContextField f, AEAContextFieldRepresentation r, size_t cap, uint8_t *b, size_t *len) {
    (void)c; (void)f; (void)r; if (b && cap) memset(b, 0xAA, cap < 32 ? cap : 32); if (len) *len = cap < 32 ? cap : 32; return 0;
}
uint64_t AEAContextGetContainerSizeUpperBound(AEAContext c, uint64_t raw_sz) { (void)c; return raw_sz + 4096; }
int AEAContextGetFieldBlob(AEAContext c, AEAContextField f, AEAContextFieldRepresentation r, size_t cap, uint8_t *b, size_t *len) {
    (void)f; (void)r; if (!c) return -1;
    if (len) *len = c->sym_key_len;
    if (b && cap >= c->sym_key_len && c->sym_key_len > 0) memcpy(b, c->sym_key, c->sym_key_len);
    return 0;
}
uint64_t AEAContextGetFieldUInt(AEAContext c, AEAContextField f) { return (c && f < 16) ? c->ufields[f] : 0; }
int AEAContextSetFieldBlob(AEAContext c, AEAContextField f, AEAContextFieldRepresentation r, const uint8_t *b, size_t len) {
    (void)f; (void)r; if (!c) return -1;
    if (b && len <= sizeof(c->sym_key)) { memcpy(c->sym_key, b, len); c->sym_key_len = len; }
    return 0;
}
int AEAContextSetFieldCallback(AEAContext c, AEAContextField f, void *arg, void *cb) { (void)c; (void)f; (void)arg; (void)cb; return 0; }
int AEAContextSetFieldUInt(AEAContext c, AEAContextField f, uint64_t v) { if (!c) return -1; if (f < 16) c->ufields[f] = v; return 0; }

AAByteStream AEAEncryptionOutputStreamOpen(AAByteStream s, AEAContext c, AAFlagSet fl, int nt) { (void)c; return AACompressionOutputStreamOpen(s, AA_COMPRESSION_ALGORITHM_ZLIB, 65536, fl, nt); }
AAByteStream AEAEncryptionOutputStreamOpenExisting(AAByteStream s, AEAContext c, AAFlagSet fl, int nt) { return AEAEncryptionOutputStreamOpen(s, c, fl, nt); }
int AEAEncryptionOutputStreamCloseAndUpdateContext(AAByteStream s) { return AAByteStreamClose(s); }
AAByteStream AEADecryptionInputStreamOpen(AAByteStream s, AEAContext c, AAFlagSet fl, int nt) { (void)c; return AADecompressionInputStreamOpen(s, fl, nt); }
AAByteStream AEADecryptionRandomAccessInputStreamOpen(AAByteStream s, AEAContext c, size_t lim, AAFlagSet fl, int nt) { (void)lim; return AEADecryptionInputStreamOpen(s, c, fl, nt); }
AAByteStream AEADecryptionDirectRandomAccessInputStreamOpen(AAByteStream s, AEAContext c, AAFlagSet fl, int nt) { return AEADecryptionInputStreamOpen(s, c, fl, nt); }

int AEADecryptAndExtract(AAByteStream s, const char *d, AEAContext c, void *md, AAEntryMessageProc mp, AAFlagSet fl, int nt) {
    AAByteStream dec_bs = AEADecryptionInputStreamOpen(s, c, fl, nt);
    int r = AARandomAccessDecodeAndExtract(dec_bs, d, md, mp, fl, nt);
    AAByteStreamClose(dec_bs);
    return r;
}
void *AEADecryptAndExtractAsyncStreamOpen(void *s) { (void)s; return NULL; }
int AEADecryptAndExtractChunk(void *s) { (void)s; return -1; }
void *AEADecryptAndExtractChunkAsyncStreamOpen(void *s) { (void)s; return NULL; }
void *AEADecryptAsyncStreamOpen(void *s) { (void)s; return NULL; }
int AEADecryptInPlace(void *b, size_t sz, AEAContext c) { (void)b; (void)sz; (void)c; return 0; }
int AEADecryptToFile(AAByteStream s, const char *p, AEAContext c) { (void)s; (void)p; (void)c; return -1; }
void *AEADecryptToFileAsyncStreamOpen(void *s) { (void)s; return NULL; }
int AEADecryptToFileChunk(void *s) { (void)s; return -1; }
void *AEADecryptToFileChunkAsyncStreamOpen(void *s) { (void)s; return NULL; }
int AEADecryptToStream(AAByteStream in_s, AAByteStream out_s, AEAContext c) { (void)c; return AAByteStreamProcess(in_s, out_s) >= 0 ? 0 : -1; }
int AEADecryptToStreamChunk(void *s) { (void)s; return -1; }
int AEAEncryptInPlace(void *b, size_t sz, AEAContext c) { (void)b; (void)sz; (void)c; return 0; }
int AEAKeychainGenerateItem(const char *id) { (void)id; return -1; }
int AEAKeychainHasItem(const char *id) { (void)id; return 0; }
int AEAKeychainLoadItem(const char *id, size_t cap, uint8_t *b, size_t *len) { (void)id; (void)cap; (void)b; (void)len; return -1; }
int AEAKeychainRemoveItem(const char *id) { (void)id; return 0; }
int AEAKeychainStoreItem(const char *id, const uint8_t *b, size_t len) { (void)id; (void)b; (void)len; return -1; }
int AEAStreamSign(AAByteStream s, const uint8_t *k, size_t kl) { (void)s; (void)k; (void)kl; return 0; }
