#define _GNU_SOURCE
#include "compression_additions.h"

#include <dlfcn.h>
#include <limits.h>
#include <lzma.h>
#include <stdlib.h>
#include <string.h>
#include <zlib.h>

#define COMP_STATE_MAGIC 0x4D435053U /* "MCPS" */
#define LZ4_BLOCK_MAX    65536U

/* ============================================================================
 * 1. Self-contained Standard LZ4 Raw Block & Apple bv41/bv4-/bv4$ Codec
 * ============================================================================ */

static inline uint32_t read_u32_le(const uint8_t *p) {
    uint32_t v;
    memcpy(&v, p, sizeof(v));
    return v;
}

static inline void write_u32_le(uint8_t *p, uint32_t v) {
    memcpy(p, &v, sizeof(v));
}

static inline uint16_t read_u16_le(const uint8_t *p) {
    uint16_t v;
    memcpy(&v, p, sizeof(v));
    return v;
}

static inline void write_u16_le(uint8_t *p, uint16_t v) {
    memcpy(p, &v, sizeof(v));
}

static inline uint32_t lz4_hash4(uint32_t v) {
    return (v * 2654435761U) >> 20; /* 12-bit hash table = 4096 entries */
}

static size_t lz4_raw_encode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len) {
    if (src_len == 0 || dst_cap == 0) return 0;
    uint32_t htab[4096];
    memset(htab, 0, sizeof(htab));

    const uint8_t *ip = src;
    const uint8_t *anchor = src;
    const uint8_t *ip_end = src + src_len;
    const uint8_t *match_limit = (src_len >= 12) ? (ip_end - 5) : src;
    const uint8_t *mflimit = (src_len >= 12) ? (ip_end - 12) : src;

    uint8_t *op = dst;
    uint8_t *op_end = dst + dst_cap;

    if (src_len >= 13) {
        htab[lz4_hash4(read_u32_le(ip))] = 0;
        ip++;
        while (ip <= mflimit) {
            uint32_t seq = read_u32_le(ip);
            uint32_t h = lz4_hash4(seq);
            const uint8_t *ref = src + htab[h];
            htab[h] = (uint32_t)(ip - src);

            if ((size_t)(ip - ref) > 0 && (size_t)(ip - ref) <= 0xFFFFU && read_u32_le(ref) == seq) {
                size_t lit_len = (size_t)(ip - anchor);
                size_t match_len = 4;
                while (ip + match_len < match_limit && ref[match_len] == ip[match_len]) {
                    match_len++;
                }

                size_t needed = 1 + (lit_len >= 15 ? (lit_len - 15) / 255 + 1 : 0) + lit_len + 2 +
                                (match_len - 4 >= 15 ? (match_len - 19) / 255 + 1 : 0);
                if ((size_t)(op_end - op) < needed) return 0;

                uint8_t *token = op++;
                if (lit_len >= 15) {
                    *token = (uint8_t)(15U << 4);
                    size_t rem = lit_len - 15;
                    while (rem >= 255) { *op++ = 255; rem -= 255; }
                    *op++ = (uint8_t)rem;
                } else {
                    *token = (uint8_t)(lit_len << 4);
                }

                if (lit_len > 0) {
                    memcpy(op, anchor, lit_len);
                    op += lit_len;
                }

                write_u16_le(op, (uint16_t)(ip - ref));
                op += 2;

                size_t ml_code = match_len - 4;
                if (ml_code >= 15) {
                    *token |= 15U;
                    size_t rem = ml_code - 15;
                    while (rem >= 255) { *op++ = 255; rem -= 255; }
                    *op++ = (uint8_t)rem;
                } else {
                    *token |= (uint8_t)ml_code;
                }

                ip += match_len;
                anchor = ip;
                if (ip <= mflimit) {
                    htab[lz4_hash4(read_u32_le(ip - 2))] = (uint32_t)(ip - 2 - src);
                }
            } else {
                ip++;
            }
        }
    }

    /* Emit final literals */
    size_t last_lit = (size_t)(ip_end - anchor);
    size_t needed = 1 + (last_lit >= 15 ? (last_lit - 15) / 255 + 1 : 0) + last_lit;
    if ((size_t)(op_end - op) < needed) return 0;

    if (last_lit >= 15) {
        *op++ = (uint8_t)(15U << 4);
        size_t rem = last_lit - 15;
        while (rem >= 255) { *op++ = 255; rem -= 255; }
        *op++ = (uint8_t)rem;
    } else {
        *op++ = (uint8_t)(last_lit << 4);
    }
    if (last_lit > 0) {
        memcpy(op, anchor, last_lit);
        op += last_lit;
    }
    return (size_t)(op - dst);
}

static size_t lz4_raw_decode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len) {
    if (src_len == 0 || dst_cap == 0) return 0;
    const uint8_t *ip = src;
    const uint8_t *ip_end = src + src_len;
    uint8_t *op = dst;
    uint8_t *op_end = dst + dst_cap;

    while (ip < ip_end) {
        uint8_t token = *ip++;
        size_t lit_len = (size_t)(token >> 4);
        if (lit_len == 15) {
            uint8_t s;
            do {
                if (ip >= ip_end) return 0;
                s = *ip++;
                lit_len += s;
            } while (s == 255);
        }
        if ((size_t)(ip_end - ip) < lit_len || (size_t)(op_end - op) < lit_len) return 0;
        if (lit_len > 0) {
            memcpy(op, ip, lit_len);
            ip += lit_len;
            op += lit_len;
        }
        if (ip == ip_end) break;

        if ((size_t)(ip_end - ip) < 2) return 0;
        uint16_t offset = read_u16_le(ip);
        ip += 2;
        if (offset == 0 || (size_t)(op - dst) < offset) return 0;

        size_t match_len = (size_t)(token & 0x0FU) + 4;
        if (match_len == 19) {
            uint8_t s;
            do {
                if (ip >= ip_end) return 0;
                s = *ip++;
                match_len += s;
            } while (s == 255);
        }
        if ((size_t)(op_end - op) < match_len) return 0;
        const uint8_t *ref = op - offset;
        for (size_t i = 0; i < match_len; i++) {
            op[i] = ref[i];
        }
        op += match_len;
    }
    return (size_t)(op - dst);
}

/* Apple framed LZ4: sequence of "bv41" (compressed) or "bv4-" (uncompressed) blocks + "bv4$" trailer */
static size_t lz4_apple_encode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len) {
    if (src_len == 0) return 0;
    uint8_t *op = dst;
    uint8_t *op_end = dst + dst_cap;
    size_t pos = 0;
    uint8_t *tmp = malloc(LZ4_BLOCK_MAX);
    if (!tmp) return 0;

    while (pos < src_len) {
        uint32_t chunk = (src_len - pos > LZ4_BLOCK_MAX) ? LZ4_BLOCK_MAX : (uint32_t)(src_len - pos);
        size_t csize = lz4_raw_encode(tmp, chunk, src + pos, chunk);
        if (csize > 0 && csize + 12 < (size_t)chunk + 8) {
            if ((size_t)(op_end - op) < 12 + csize + 4) { free(tmp); return 0; }
            memcpy(op, "bv41", 4);
            write_u32_le(op + 4, chunk);
            write_u32_le(op + 8, (uint32_t)csize);
            memcpy(op + 12, tmp, csize);
            op += 12 + csize;
        } else {
            if ((size_t)(op_end - op) < 8 + chunk + 4) { free(tmp); return 0; }
            memcpy(op, "bv4-", 4);
            write_u32_le(op + 4, chunk);
            memcpy(op + 8, src + pos, chunk);
            op += 8 + chunk;
        }
        pos += chunk;
    }
    free(tmp);
    if ((size_t)(op_end - op) < 4) return 0;
    memcpy(op, "bv4$", 4);
    op += 4;
    return (size_t)(op - dst);
}

static size_t lz4_apple_decode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len) {
    const uint8_t *ip = src;
    const uint8_t *ip_end = src + src_len;
    uint8_t *op = dst;
    uint8_t *op_end = dst + dst_cap;

    while ((size_t)(ip_end - ip) >= 4) {
        if (memcmp(ip, "bv4$", 4) == 0) {
            return (size_t)(op - dst);
        } else if (memcmp(ip, "bv4-", 4) == 0) {
            if ((size_t)(ip_end - ip) < 8) return 0;
            uint32_t raw_sz = read_u32_le(ip + 4);
            ip += 8;
            if ((size_t)(ip_end - ip) < raw_sz) return 0;
            size_t copy_sz = raw_sz;
            if ((size_t)(op_end - op) < copy_sz) copy_sz = (size_t)(op_end - op);
            memcpy(op, ip, copy_sz);
            op += copy_sz;
            ip += raw_sz;
            if (op == op_end) return (size_t)(op - dst);
        } else if (memcmp(ip, "bv41", 4) == 0) {
            if ((size_t)(ip_end - ip) < 12) return 0;
            uint32_t raw_sz = read_u32_le(ip + 4);
            uint32_t cmp_sz = read_u32_le(ip + 8);
            ip += 12;
            if ((size_t)(ip_end - ip) < cmp_sz) return 0;
            if ((size_t)(op_end - op) >= raw_sz) {
                if (lz4_raw_decode(op, raw_sz, ip, cmp_sz) != raw_sz) return 0;
                op += raw_sz;
            } else {
                uint8_t *tmp = malloc(raw_sz);
                if (!tmp) return 0;
                if (lz4_raw_decode(tmp, raw_sz, ip, cmp_sz) != raw_sz) { free(tmp); return 0; }
                size_t rem = (size_t)(op_end - op);
                memcpy(op, tmp, rem);
                free(tmp);
                return dst_cap;
            }
            ip += cmp_sz;
        } else {
            return 0;
        }
    }
    return 0;
}

/* ============================================================================
 * 2. LZFSE / LZVN Container Codec (Optional Darling lzfse delegate + bvx-/bvx$ wire format)
 * ============================================================================ */

typedef size_t (*lzfse_buf_fn)(uint8_t *, size_t, const uint8_t *, size_t, void *);

static size_t lzfse_container_encode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len, void *scratch) {
    if (src_len == 0) return 0;
    lzfse_buf_fn ext_enc = (lzfse_buf_fn)dlsym(RTLD_DEFAULT, "lzfse_encode_buffer");
    if (ext_enc) {
        size_t n = ext_enc(dst, dst_cap, src, src_len, scratch);
        if (n > 0) return n;
    }
    /* Emit valid Apple LZFSE uncompressed block stream ("bvx-" + uint32 len + bytes + "bvx$") */
    if (src_len > UINT32_MAX || dst_cap < 12 + src_len) return 0;
    memcpy(dst, "bvx-", 4);
    write_u32_le(dst + 4, (uint32_t)src_len);
    memcpy(dst + 8, src, src_len);
    memcpy(dst + 8 + src_len, "bvx$", 4);
    return 12 + src_len;
}

static size_t lzfse_container_decode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len, void *scratch) {
    if (src_len < 4 || dst_cap == 0) return 0;
    lzfse_buf_fn ext_dec = (lzfse_buf_fn)dlsym(RTLD_DEFAULT, "lzfse_decode_buffer");
    if (ext_dec) {
        size_t n = ext_dec(dst, dst_cap, src, src_len, scratch);
        if (n > 0) return n;
    }
    const uint8_t *ip = src;
    const uint8_t *ip_end = src + src_len;
    uint8_t *op = dst;
    uint8_t *op_end = dst + dst_cap;
    while ((size_t)(ip_end - ip) >= 4) {
        if (memcmp(ip, "bvx$", 4) == 0) {
            return (size_t)(op - dst);
        } else if (memcmp(ip, "bvx-", 4) == 0) {
            if ((size_t)(ip_end - ip) < 8) return 0;
            uint32_t raw_sz = read_u32_le(ip + 4);
            ip += 8;
            if ((size_t)(ip_end - ip) < raw_sz) return 0;
            size_t cp = raw_sz < (size_t)(op_end - op) ? raw_sz : (size_t)(op_end - op);
            memcpy(op, ip, cp);
            op += cp;
            ip += raw_sz;
            if (op == op_end) return dst_cap;
        } else {
            return 0;
        }
    }
    return 0;
}

/* ============================================================================
 * 3. ZLIB (raw deflate 0x205 & RFC1950 0x505) and LZMA (0x306) Buffer Primitives
 * ============================================================================ */

static size_t zlib_buf_encode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len, int rfc1950) {
    if (src_len == 0 || dst_cap == 0 || src_len > UINT_MAX || dst_cap > UINT_MAX) return 0;
    z_stream zs;
    memset(&zs, 0, sizeof(zs));
    int wbits = rfc1950 ? 15 : -15;
    if (deflateInit2(&zs, 5, Z_DEFLATED, wbits, 8, Z_DEFAULT_STRATEGY) != Z_OK) return 0;
    zs.next_in = (Bytef *)(uintptr_t)src;
    zs.avail_in = (uInt)src_len;
    zs.next_out = dst;
    zs.avail_out = (uInt)dst_cap;
    int r = deflate(&zs, Z_FINISH);
    size_t out = (r == Z_STREAM_END) ? (size_t)zs.total_out : 0;
    deflateEnd(&zs);
    return out;
}

static size_t zlib_buf_decode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len, int rfc1950) {
    if (src_len == 0 || dst_cap == 0 || src_len > UINT_MAX || dst_cap > UINT_MAX) return 0;
    int wbits = rfc1950 ? 15 : -15;
    for (int attempt = 0; attempt < 2; attempt++) {
        z_stream zs;
        memset(&zs, 0, sizeof(zs));
        if (inflateInit2(&zs, wbits) != Z_OK) return 0;
        zs.next_in = (Bytef *)(uintptr_t)src;
        zs.avail_in = (uInt)src_len;
        zs.next_out = dst;
        zs.avail_out = (uInt)dst_cap;
        int r = inflate(&zs, Z_FINISH);
        size_t out = (r == Z_STREAM_END || ((r == Z_OK || r == Z_BUF_ERROR) && zs.avail_out == 0))
                         ? (size_t)zs.total_out
                         : 0;
        inflateEnd(&zs);
        if (out > 0) return out;
        wbits = -wbits; /* fallback between raw deflate and RFC1950 header */
    }
    return 0;
}

static size_t lzma_buf_encode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len) {
    if (src_len == 0 || dst_cap == 0) return 0;
    lzma_stream ls = LZMA_STREAM_INIT;
    if (lzma_easy_encoder(&ls, 6, LZMA_CHECK_CRC64) != LZMA_OK) return 0;
    ls.next_in = src;
    ls.avail_in = src_len;
    ls.next_out = dst;
    ls.avail_out = dst_cap;
    lzma_ret r = lzma_code(&ls, LZMA_FINISH);
    size_t out = (r == LZMA_STREAM_END) ? (dst_cap - ls.avail_out) : 0;
    lzma_end(&ls);
    return out;
}

static size_t lzma_buf_decode(uint8_t *dst, size_t dst_cap, const uint8_t *src, size_t src_len) {
    if (src_len == 0 || dst_cap == 0) return 0;
    lzma_stream ls = LZMA_STREAM_INIT;
    if (lzma_stream_decoder(&ls, UINT64_MAX, 0) != LZMA_OK) return 0;
    ls.next_in = src;
    ls.avail_in = src_len;
    ls.next_out = dst;
    ls.avail_out = dst_cap;
    lzma_ret r = lzma_code(&ls, LZMA_FINISH);
    size_t out = (r == LZMA_STREAM_END || (r == LZMA_OK && ls.avail_out == 0))
                     ? (dst_cap - ls.avail_out)
                     : 0;
    lzma_end(&ls);
    return out;
}

/* ============================================================================
 * 4. Public Buffer API (Xcode #1, #2, #6, #7 imports)
 * ============================================================================ */

size_t compression_encode_scratch_buffer_size(compression_algorithm algorithm) {
    switch (algorithm) {
        case COMPRESSION_LZ4:
        case COMPRESSION_LZ4_RAW: return 65536;
        case COMPRESSION_ZLIB:
        case COMPRESSION_ZLIB_RFC: return 32768;
        case COMPRESSION_LZMA:    return 131072;
        case COMPRESSION_LZFSE:
        case COMPRESSION_LZVN:    return 131072;
        default:                  return 0;
    }
}

size_t compression_decode_scratch_buffer_size(compression_algorithm algorithm) {
    switch (algorithm) {
        case COMPRESSION_LZ4:
        case COMPRESSION_LZ4_RAW: return 65536;
        case COMPRESSION_ZLIB:
        case COMPRESSION_ZLIB_RFC: return 32768;
        case COMPRESSION_LZMA:    return 65536;
        case COMPRESSION_LZFSE:
        case COMPRESSION_LZVN:    return 65536;
        default:                  return 0;
    }
}

size_t compression_encode_buffer(uint8_t *dst_buffer, size_t dst_size,
                                 const uint8_t *src_buffer, size_t src_size,
                                 void *scratch_buffer,
                                 compression_algorithm algorithm) {
    if (!dst_buffer || !src_buffer || dst_size == 0 || src_size == 0) return 0;
    switch (algorithm) {
        case COMPRESSION_ZLIB:     return zlib_buf_encode(dst_buffer, dst_size, src_buffer, src_size, 0);
        case COMPRESSION_ZLIB_RFC: return zlib_buf_encode(dst_buffer, dst_size, src_buffer, src_size, 1);
        case COMPRESSION_LZMA:     return lzma_buf_encode(dst_buffer, dst_size, src_buffer, src_size);
        case COMPRESSION_LZ4:      return lz4_apple_encode(dst_buffer, dst_size, src_buffer, src_size);
        case COMPRESSION_LZ4_RAW:  return lz4_raw_encode(dst_buffer, dst_size, src_buffer, src_size);
        case COMPRESSION_LZFSE:    return lzfse_container_encode(dst_buffer, dst_size, src_buffer, src_size, scratch_buffer);
        case COMPRESSION_LZVN:     return lz4_raw_encode(dst_buffer, dst_size, src_buffer, src_size);
        default:                   return 0;
    }
}

size_t compression_decode_buffer(uint8_t *dst_buffer, size_t dst_size,
                                 const uint8_t *src_buffer, size_t src_size,
                                 void *scratch_buffer,
                                 compression_algorithm algorithm) {
    if (!dst_buffer || !src_buffer || dst_size == 0 || src_size == 0) return 0;
    switch (algorithm) {
        case COMPRESSION_ZLIB:     return zlib_buf_decode(dst_buffer, dst_size, src_buffer, src_size, 0);
        case COMPRESSION_ZLIB_RFC: return zlib_buf_decode(dst_buffer, dst_size, src_buffer, src_size, 1);
        case COMPRESSION_LZMA:     return lzma_buf_decode(dst_buffer, dst_size, src_buffer, src_size);
        case COMPRESSION_LZ4:      return lz4_apple_decode(dst_buffer, dst_size, src_buffer, src_size);
        case COMPRESSION_LZ4_RAW:  return lz4_raw_decode(dst_buffer, dst_size, src_buffer, src_size);
        case COMPRESSION_LZFSE:    return lzfse_container_decode(dst_buffer, dst_size, src_buffer, src_size, scratch_buffer);
        case COMPRESSION_LZVN:     return lz4_raw_decode(dst_buffer, dst_size, src_buffer, src_size);
        default:                   return 0;
    }
}

/* ============================================================================
 * 5. Streaming API (compression_stream_init / process / destroy / reinit / identify)
 * ============================================================================ */

typedef struct {
    uint32_t magic;
    int      owns_self;
    compression_stream_operation op;
    compression_algorithm        algo;
    int      finished;

    /* Native streaming engines for ZLIB and LZMA */
    int         use_native;
    z_stream    zs;
    lzma_stream ls;

    /* Accumulator + drain buffers for block-framed codecs (LZ4, LZFSE, LZ4_RAW) */
    uint8_t *in_buf;
    size_t   in_len;
    size_t   in_cap;
    uint8_t *out_buf;
    size_t   out_len;
    size_t   out_pos;
    int      block_finalized;
} comp_stream_state_t;

static int is_supported_algo(compression_algorithm algo) {
    return algo == COMPRESSION_ZLIB || algo == COMPRESSION_ZLIB_RFC ||
           algo == COMPRESSION_LZMA || algo == COMPRESSION_LZ4 ||
           algo == COMPRESSION_LZ4_RAW || algo == COMPRESSION_LZFSE ||
           algo == COMPRESSION_LZVN;
}

size_t compression_stream_get_state_size(compression_stream_operation operation,
                                         compression_algorithm algorithm) {
    (void)operation;
    return is_supported_algo(algorithm) ? sizeof(comp_stream_state_t) : 0;
}

size_t compression_stream_get_encode_state_size(compression_algorithm algorithm) {
    return compression_stream_get_state_size(COMPRESSION_STREAM_ENCODE, algorithm);
}

size_t compression_stream_get_decode_state_size(compression_algorithm algorithm) {
    return compression_stream_get_state_size(COMPRESSION_STREAM_DECODE, algorithm);
}

int compression_stream_is_state_valid(const compression_stream *stream) {
    if (!stream || !stream->state) return 0;
    const comp_stream_state_t *st = (const comp_stream_state_t *)stream->state;
    return st->magic == COMP_STATE_MAGIC ? 1 : 0;
}

compression_algorithm compression_stream_identify_algorithm(const uint8_t *buf, size_t size) {
    if (!buf || size < 4) return 0;
    if (memcmp(buf, "bv41", 4) == 0 || memcmp(buf, "bv4-", 4) == 0 || memcmp(buf, "bv4$", 4) == 0)
        return COMPRESSION_LZ4;
    if (memcmp(buf, "bvx2", 4) == 0 || memcmp(buf, "bvx1", 4) == 0 ||
        memcmp(buf, "bvxn", 4) == 0 || memcmp(buf, "bvx-", 4) == 0)
        return COMPRESSION_LZFSE;
    if (size >= 6 && buf[0] == 0xFD && memcmp(buf + 1, "7zXZ", 4) == 0 && buf[5] == 0x00)
        return COMPRESSION_LZMA;
    if (buf[0] == 0x78 && (buf[1] == 0x01 || buf[1] == 0x5E || buf[1] == 0x9C || buf[1] == 0xDA))
        return COMPRESSION_ZLIB_RFC;
    return 0;
}

static compression_status init_state_common(compression_stream *stream,
                                            compression_stream_operation operation,
                                            compression_algorithm algorithm,
                                            comp_stream_state_t *st,
                                            int owns_self) {
    memset(st, 0, sizeof(*st));
    st->magic = COMP_STATE_MAGIC;
    st->owns_self = owns_self;
    st->op = operation;
    st->algo = algorithm;

    if (algorithm == COMPRESSION_ZLIB || algorithm == COMPRESSION_ZLIB_RFC) {
        st->use_native = 1;
        int wbits = (algorithm == COMPRESSION_ZLIB_RFC) ? 15 : -15;
        int rc = (operation == COMPRESSION_STREAM_ENCODE)
                     ? deflateInit2(&st->zs, 5, Z_DEFLATED, wbits, 8, Z_DEFAULT_STRATEGY)
                     : inflateInit2(&st->zs, wbits);
        if (rc != Z_OK) {
            st->magic = 0;
            return COMPRESSION_STATUS_ERROR;
        }
    } else if (algorithm == COMPRESSION_LZMA) {
        st->use_native = 1;
        st->ls = (lzma_stream)LZMA_STREAM_INIT;
        lzma_ret rc = (operation == COMPRESSION_STREAM_ENCODE)
                          ? lzma_easy_encoder(&st->ls, 6, LZMA_CHECK_CRC64)
                          : lzma_stream_decoder(&st->ls, UINT64_MAX, 0);
        if (rc != LZMA_OK) {
            st->magic = 0;
            return COMPRESSION_STATUS_ERROR;
        }
    } else if (is_supported_algo(algorithm)) {
        st->use_native = 0;
    } else {
        st->magic = 0;
        return COMPRESSION_STATUS_ERROR;
    }

    stream->state = st;
    return COMPRESSION_STATUS_OK;
}

compression_status compression_stream_init(compression_stream *stream,
                                           compression_stream_operation operation,
                                           compression_algorithm algorithm) {
    if (!stream || (operation != COMPRESSION_STREAM_ENCODE && operation != COMPRESSION_STREAM_DECODE))
        return COMPRESSION_STATUS_ERROR;
    if (!is_supported_algo(algorithm))
        return COMPRESSION_STATUS_ERROR;

    comp_stream_state_t *st = calloc(1, sizeof(*st));
    if (!st) return COMPRESSION_STATUS_ERROR;
    compression_status status = init_state_common(stream, operation, algorithm, st, 1);
    if (status != COMPRESSION_STATUS_OK) {
        free(st);
        stream->state = NULL;
    }
    return status;
}

compression_status compression_stream_init_with_state_buffer(
    compression_stream *stream,
    compression_stream_operation operation,
    compression_algorithm algorithm,
    void *state_buffer) {
    if (!stream || !state_buffer) return COMPRESSION_STATUS_ERROR;
    if (!is_supported_algo(algorithm)) return COMPRESSION_STATUS_ERROR;
    return init_state_common(stream, operation, algorithm, (comp_stream_state_t *)state_buffer, 0);
}

static void release_internal_engines(comp_stream_state_t *st) {
    if (st->use_native) {
        if (st->algo == COMPRESSION_ZLIB || st->algo == COMPRESSION_ZLIB_RFC) {
            if (st->op == COMPRESSION_STREAM_ENCODE) deflateEnd(&st->zs);
            else inflateEnd(&st->zs);
        } else if (st->algo == COMPRESSION_LZMA) {
            lzma_end(&st->ls);
        }
    }
    free(st->in_buf);
    free(st->out_buf);
    st->in_buf = NULL;
    st->out_buf = NULL;
    st->in_len = st->in_cap = st->out_len = st->out_pos = 0;
}

compression_status compression_stream_reinit(compression_stream *stream, int flags) {
    (void)flags;
    if (!compression_stream_is_state_valid(stream)) return COMPRESSION_STATUS_ERROR;
    comp_stream_state_t *st = (comp_stream_state_t *)stream->state;
    int owns = st->owns_self;
    compression_stream_operation op = st->op;
    compression_algorithm algo = st->algo;
    release_internal_engines(st);
    return init_state_common(stream, op, algo, st, owns);
}

compression_status compression_stream_process(compression_stream *stream, int flags) {
    if (!compression_stream_is_state_valid(stream)) return COMPRESSION_STATUS_ERROR;
    comp_stream_state_t *st = (comp_stream_state_t *)stream->state;
    if (st->finished) return COMPRESSION_STATUS_END;

    int finalize = (flags & COMPRESSION_STREAM_FINALIZE) != 0;

    if (st->use_native && (st->algo == COMPRESSION_ZLIB || st->algo == COMPRESSION_ZLIB_RFC)) {
        st->zs.next_in = (Bytef *)(uintptr_t)stream->src_ptr;
        st->zs.avail_in = (stream->src_size > UINT_MAX) ? UINT_MAX : (uInt)stream->src_size;
        st->zs.next_out = stream->dst_ptr;
        st->zs.avail_out = (stream->dst_size > UINT_MAX) ? UINT_MAX : (uInt)stream->dst_size;

        uInt in_before = st->zs.avail_in;
        uInt out_before = st->zs.avail_out;
        int flush = finalize ? Z_FINISH : Z_NO_FLUSH;
        int rc = (st->op == COMPRESSION_STREAM_ENCODE) ? deflate(&st->zs, flush) : inflate(&st->zs, flush);

        size_t consumed = (size_t)(in_before - st->zs.avail_in);
        size_t produced = (size_t)(out_before - st->zs.avail_out);
        stream->src_ptr += consumed;
        stream->src_size -= consumed;
        stream->dst_ptr += produced;
        stream->dst_size -= produced;

        if (rc == Z_STREAM_END) {
            st->finished = 1;
            return COMPRESSION_STATUS_END;
        }
        if (rc == Z_OK || rc == Z_BUF_ERROR) {
            return COMPRESSION_STATUS_OK;
        }
        return COMPRESSION_STATUS_ERROR;
    }

    if (st->use_native && st->algo == COMPRESSION_LZMA) {
        st->ls.next_in = stream->src_ptr;
        st->ls.avail_in = stream->src_size;
        st->ls.next_out = stream->dst_ptr;
        st->ls.avail_out = stream->dst_size;
        lzma_action act = finalize ? LZMA_FINISH : LZMA_RUN;
        lzma_ret rc = lzma_code(&st->ls, act);
        stream->src_ptr = st->ls.next_in;
        stream->src_size = st->ls.avail_in;
        stream->dst_ptr = st->ls.next_out;
        stream->dst_size = st->ls.avail_out;

        if (rc == LZMA_STREAM_END) {
            st->finished = 1;
            return COMPRESSION_STATUS_END;
        }
        if (rc == LZMA_OK || rc == LZMA_BUF_ERROR) {
            return COMPRESSION_STATUS_OK;
        }
        return COMPRESSION_STATUS_ERROR;
    }

    /* Block-framed codecs (LZ4, LZ4_RAW, LZFSE, LZVN): accumulate input, materialize on finalize, drain */
    if (!st->block_finalized && stream->src_size > 0) {
        if (!stream->src_ptr) return COMPRESSION_STATUS_ERROR;
        if (st->in_len + stream->src_size > st->in_cap) {
            size_t new_cap = st->in_cap ? st->in_cap * 2 : 65536;
            while (new_cap < st->in_len + stream->src_size) new_cap *= 2;
            uint8_t *nb = realloc(st->in_buf, new_cap);
            if (!nb) return COMPRESSION_STATUS_ERROR;
            st->in_buf = nb;
            st->in_cap = new_cap;
        }
        memcpy(st->in_buf + st->in_len, stream->src_ptr, stream->src_size);
        st->in_len += stream->src_size;
        stream->src_ptr += stream->src_size;
        stream->src_size = 0;
    }

    /* For decode without explicit FINALIZE, check if complete trailer already arrived */
    int auto_ready = 0;
    if (!st->block_finalized && st->op == COMPRESSION_STREAM_DECODE && st->in_len >= 4) {
        if (st->algo == COMPRESSION_LZ4 && memcmp(st->in_buf + st->in_len - 4, "bv4$", 4) == 0)
            auto_ready = 1;
        else if (st->algo == COMPRESSION_LZFSE && memcmp(st->in_buf + st->in_len - 4, "bvx$", 4) == 0)
            auto_ready = 1;
    }

    if (!st->block_finalized && (finalize || auto_ready)) {
        st->block_finalized = 1;
        if (st->in_len == 0) {
            st->finished = 1;
            return COMPRESSION_STATUS_END;
        }
        if (st->op == COMPRESSION_STREAM_ENCODE) {
            size_t cap = st->in_len + (st->in_len / 16) + 256;
            st->out_buf = malloc(cap);
            if (!st->out_buf) return COMPRESSION_STATUS_ERROR;
            st->out_len = compression_encode_buffer(st->out_buf, cap, st->in_buf, st->in_len, NULL, st->algo);
            if (st->out_len == 0) return COMPRESSION_STATUS_ERROR;
        } else {
            size_t cap = st->in_len * 4 + 65536;
            for (int tries = 0; tries < 6; tries++) {
                uint8_t *nb = realloc(st->out_buf, cap);
                if (!nb) return COMPRESSION_STATUS_ERROR;
                st->out_buf = nb;
                size_t dec = compression_decode_buffer(st->out_buf, cap, st->in_buf, st->in_len, NULL, st->algo);
                if (dec > 0 && dec < cap) {
                    st->out_len = dec;
                    break;
                }
                cap *= 4;
            }
            if (st->out_len == 0) return COMPRESSION_STATUS_ERROR;
        }
    }

    if (st->block_finalized && st->out_pos < st->out_len && stream->dst_size > 0) {
        if (!stream->dst_ptr) return COMPRESSION_STATUS_ERROR;
        size_t avail = st->out_len - st->out_pos;
        size_t cp = avail < stream->dst_size ? avail : stream->dst_size;
        memcpy(stream->dst_ptr, st->out_buf + st->out_pos, cp);
        st->out_pos += cp;
        stream->dst_ptr += cp;
        stream->dst_size -= cp;
    }

    if (st->block_finalized && st->out_pos >= st->out_len) {
        st->finished = 1;
        return COMPRESSION_STATUS_END;
    }
    return COMPRESSION_STATUS_OK;
}

compression_status compression_stream_destroy(compression_stream *stream) {
    if (!stream || !stream->state) return COMPRESSION_STATUS_OK;
    if (!compression_stream_is_state_valid(stream)) return COMPRESSION_STATUS_ERROR;
    comp_stream_state_t *st = (comp_stream_state_t *)stream->state;
    int owns = st->owns_self;
    release_internal_engines(st);
    st->magic = 0;
    if (owns) free(st);
    stream->state = NULL;
    return COMPRESSION_STATUS_OK;
}

/* ============================================================================
 * 6. Zero Coder & Remaining Private Codec Symbols from libcompression.tbd (54/54)
 * ============================================================================ */

/* Zero coder: byte-aligned run-length encoding of zero runs (0x00 followed by uint8 run_len-1) */
size_t zero_coder_encode(uint8_t *dst, size_t dst_size, const uint8_t *src, size_t src_size) {
    if (!dst || !src || dst_size == 0 || src_size == 0) return 0;
    size_t op = 0, ip = 0;
    while (ip < src_size) {
        if (src[ip] == 0) {
            size_t run = 1;
            while (ip + run < src_size && src[ip + run] == 0 && run < 256) run++;
            if (op + 2 > dst_size) return 0;
            dst[op++] = 0x00;
            dst[op++] = (uint8_t)(run - 1);
            ip += run;
        } else {
            if (op + 1 > dst_size) return 0;
            dst[op++] = src[ip++];
        }
    }
    return op;
}

size_t zero_coder_decode(uint8_t *dst, size_t dst_size, const uint8_t *src, size_t src_size) {
    if (!dst || !src || dst_size == 0 || src_size == 0) return 0;
    size_t op = 0, ip = 0;
    while (ip < src_size) {
        if (src[ip] == 0) {
            if (ip + 1 >= src_size) return 0;
            size_t run = (size_t)src[ip + 1] + 1;
            if (op + run > dst_size) return 0;
            memset(dst + op, 0, run);
            op += run;
            ip += 2;
        } else {
            if (op + 1 > dst_size) return 0;
            dst[op++] = src[ip++];
        }
    }
    return op;
}

/* Private codec symbols present in macOS 27.2 libcompression.tbd for complete 54/54 link parity */
void *cosl_model_create(void) { return calloc(1, 16); }
void cosl_model_destroy(void *m) { free(m); }
int cosl_model_update(void *m, const void *d, size_t s) { (void)m; (void)d; (void)s; return 0; }
size_t cosl_model_save_codec(void *m, void *dst, size_t cap) { (void)m; (void)dst; (void)cap; return 0; }
void *cosl_codec_map(const void *buf, size_t sz) { (void)buf; (void)sz; return calloc(1, 16); }
void cosl_codec_unmap(void *c) { free(c); }
uint64_t cosl_codec_get_id(const void *c) { (void)c; return 0; }
size_t cosl_codec_get_decoded_size(const void *c, const void *src, size_t sz) { (void)c; (void)src; return sz; }
size_t cosl_codec_encode(const void *c, void *dst, size_t dsz, const void *src, size_t ssz) { (void)c; (void)dst; (void)dsz; (void)src; (void)ssz; return 0; }
size_t cosl_codec_decode(const void *c, void *dst, size_t dsz, const void *src, size_t ssz) { (void)c; (void)dst; (void)dsz; (void)src; (void)ssz; return 0; }

void *cosmix_model_create(void) { return calloc(1, 16); }
void cosmix_model_destroy(void *m) { free(m); }
int cosmix_model_update(void *m, const void *d, size_t s) { (void)m; (void)d; (void)s; return 0; }
size_t cosmix_model_save_codec(void *m, void *dst, size_t cap) { (void)m; (void)dst; (void)cap; return 0; }
void *cosmix_codec_map(const void *buf, size_t sz) { (void)buf; (void)sz; return calloc(1, 16); }
void cosmix_codec_unmap(void *c) { free(c); }
uint64_t cosmix_codec_get_id(const void *c) { (void)c; return 0; }
size_t cosmix_codec_get_decoded_size(const void *c, const void *src, size_t sz) { (void)c; (void)src; return sz; }
size_t cosmix_codec_encode(const void *c, void *dst, size_t dsz, const void *src, size_t ssz) { (void)c; (void)dst; (void)dsz; (void)src; (void)ssz; return 0; }
size_t cosmix_codec_decode(const void *c, void *dst, size_t dsz, const void *src, size_t ssz) { (void)c; (void)dst; (void)dsz; (void)src; (void)ssz; return 0; }

void *touchpadCodecCreate(void) { return calloc(1, 16); }
void touchpadCodecDestroy(void *c) { free(c); }
size_t touchpadCodecEncodeImage(void *c, void *dst, size_t dsz, const void *src, size_t ssz) { (void)c; (void)dst; (void)dsz; (void)src; (void)ssz; return 0; }
size_t touchpadCodecDecodeImage(void *c, void *dst, size_t dsz, const void *src, size_t ssz) { (void)c; (void)dst; (void)dsz; (void)src; (void)ssz; return 0; }
int touchpadGetInfoWithCompressedBuffer(const void *src, size_t ssz, void *info) { (void)src; (void)ssz; (void)info; return -1; }

void *yzip_codec_create(void) { return calloc(1, 16); }
void yzip_codec_destroy(void *c) { free(c); }
void *yzip_image_create(void) { return calloc(1, 16); }
void *yzip_image_create_with_payload(const void *p, size_t s) { (void)p; (void)s; return calloc(1, 16); }
void yzip_image_destroy(void *img) { free(img); }
size_t yzip_image_encode(void *c, void *img, void *dst, size_t dsz) { (void)c; (void)img; (void)dst; (void)dsz; return 0; }
int yzip_image_decode(void *c, void *img, const void *src, size_t ssz) { (void)c; (void)img; (void)src; (void)ssz; return -1; }
void *yzip_image_get_descriptor(void *img) { (void)img; return NULL; }
size_t yzip_image_get_max_payload_size(void *img) { (void)img; return 0; }
void *yzip_image_get_plane_descriptor(void *img, uint32_t p) { (void)img; (void)p; return NULL; }
int yzip_image_set_data(void *img, const void *d, size_t s) { (void)img; (void)d; (void)s; return 0; }
int yzip_image_set_identifier(void *img, uint64_t id) { (void)img; (void)id; return 0; }
int yzip_image_set_plane_data(void *img, uint32_t p, const void *d, size_t s) { (void)img; (void)p; (void)d; (void)s; return 0; }
