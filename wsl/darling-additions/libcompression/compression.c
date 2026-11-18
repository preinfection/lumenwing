/*
 * macrun: libcompression's buffer API for Darling (original glue code).
 * Darling's libcompression was all stubs returning 0, so every app or
 * framework that decompressed data (asset catalogs, archives) got nothing.
 *
 *   LZFSE  -> Darling's bundled lzfse library (src/external/lzfse)
 *   LZVN   -> the same decoder, using its low-level raw decoder (formerly an LZFSE
 *             "bvxn" block container
 *   ZLIB   -> raw deflate through the system zlib (loaded at runtime)
 * Other algorithms (LZ4, LZMA, Brotli) and the streaming API still report
 * failure.
 */
#include <compression.h>
#include <dlfcn.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include "lzfse.h"
#include "lzvn_decode_base.h"

/* LZVN is a public algorithm id that Darling's header lacks */
#ifndef COMPRESSION_LZVN
#define COMPRESSION_LZVN ((compression_algorithm) 0x900)
#endif

/* ---- raw deflate through zlib, resolved at runtime ---- */

typedef struct {
    const uint8_t *next_in; unsigned avail_in; unsigned long total_in;
    uint8_t *next_out; unsigned avail_out; unsigned long total_out;
    const char *msg; void *state;
    void *zalloc, *zfree, *opaque;
    int data_type; unsigned long adler, reserved;
} macrun_z_stream;

typedef int (*inflate_init2_fn)(macrun_z_stream *, int, const char *, int);
typedef int (*inflate_fn)(macrun_z_stream *, int);
typedef int (*inflate_end_fn)(macrun_z_stream *);

static size_t inflate_raw(uint8_t *dst, size_t dst_size, const uint8_t *src, size_t src_size) {
    if (src_size > UINT_MAX || dst_size > UINT_MAX)
        return 0;
    static void *z = NULL;
    static inflate_init2_fn init2;
    static inflate_fn inflate_;
    static inflate_end_fn end;
    if (z == NULL) {
        z = dlopen("/usr/lib/libz.1.dylib", RTLD_LAZY);
        if (z == NULL)
            return 0;
        init2 = (inflate_init2_fn) dlsym(z, "inflateInit2_");
        inflate_ = (inflate_fn) dlsym(z, "inflate");
        end = (inflate_end_fn) dlsym(z, "inflateEnd");
    }
    if (!init2 || !inflate_ || !end)
        return 0;
    macrun_z_stream s;
    memset(&s, 0, sizeof s);
    s.next_in = src;
    s.avail_in = (unsigned) src_size;
    s.next_out = dst;
    s.avail_out = (unsigned) dst_size;
    if (init2(&s, -15 /* raw deflate */, "1.2.11", (int) sizeof s) != 0)
        return 0;
    int r = inflate_(&s, 4 /* Z_FINISH */);
    /* Partial output is valid only when the caller's destination is full.
       Input exhaustion alone must not turn a truncated stream into success. */
    size_t out = (r == 1 /* Z_STREAM_END */ ||
                  ((r == 0 || r == -5) && s.avail_out == 0)) ? s.total_out : 0;
    end(&s);
    return out;
}

/* ---- raw LZVN: wrap as an LZFSE "bvxn" block so lzfse can decode it ---- */

static size_t lzvn_raw_decode(uint8_t *dst, size_t dst_size, const uint8_t *src, size_t src_size) {
    lzvn_decoder_state state;
    memset(&state, 0, sizeof state);
    state.src = src;
    state.src_end = src + src_size;
    state.dst = state.dst_begin = state.dst_current = dst;
    state.dst_end = dst + dst_size;
    lzvn_decode(&state);
    return state.end_of_stream || state.dst == state.dst_end ? (size_t)(state.dst - dst) : 0;
}
/* ---- public API ---- */

size_t
compression_encode_scratch_buffer_size(compression_algorithm algorithm) {
    return algorithm == COMPRESSION_LZFSE ? lzfse_encode_scratch_size() : 0;
}

size_t
compression_encode_buffer(uint8_t * __restrict dst_buffer, size_t dst_size,
                          const uint8_t * __restrict src_buffer, size_t src_size,
                          void * __restrict __nullable scratch_buffer,
                          compression_algorithm algorithm) {
    if (algorithm == COMPRESSION_LZFSE)
        return lzfse_encode_buffer(dst_buffer, dst_size, src_buffer, src_size, scratch_buffer);
    return 0;
}

size_t
compression_decode_scratch_buffer_size(compression_algorithm algorithm) {
    return algorithm == COMPRESSION_LZFSE || algorithm == COMPRESSION_LZVN ? lzfse_decode_scratch_size() : 0;
}

size_t
compression_decode_buffer(uint8_t * __restrict dst_buffer, size_t dst_size,
                          const uint8_t * __restrict src_buffer, size_t src_size,
                          void * __restrict __nullable scratch_buffer,
                          compression_algorithm algorithm) {
    if (dst_buffer == NULL || src_buffer == NULL || dst_size == 0)
        return 0;
    switch (algorithm) {
    case COMPRESSION_LZFSE:
        return lzfse_decode_buffer(dst_buffer, dst_size, src_buffer, src_size, scratch_buffer);
    case COMPRESSION_LZVN:
        return lzvn_raw_decode(dst_buffer, dst_size, src_buffer, src_size);
    case COMPRESSION_ZLIB:
        return inflate_raw(dst_buffer, dst_size, src_buffer, src_size);
    default:
        return 0;
    }
}

compression_status
compression_stream_init(compression_stream * stream,
                        compression_stream_operation operation,
                        compression_algorithm algorithm) {
    return COMPRESSION_STATUS_ERROR;
}

compression_status
compression_stream_process(compression_stream * stream, int flags) {
    return COMPRESSION_STATUS_ERROR;
}

compression_status
compression_stream_destroy(compression_stream * stream) {
    return COMPRESSION_STATUS_OK;
}
