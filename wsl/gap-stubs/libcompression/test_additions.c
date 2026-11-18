#define _GNU_SOURCE
#include "compression_additions.h"

#include <assert.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void fill_pattern(uint8_t *buf, size_t len) {
    const char *phrase = "Xcode-27.2-SymbolicationDT-GPUTools-DTXConnection-CompressionPayload! ";
    size_t plen = strlen(phrase);
    for (size_t i = 0; i < len; i++) {
        buf[i] = (uint8_t)phrase[i % plen];
    }
}

static void test_buffer_roundtrip(compression_algorithm algo, const char *name, size_t len) {
    uint8_t *src = malloc(len);
    size_t cap = len + (len / 4) + 1024;
    uint8_t *enc = malloc(cap);
    uint8_t *dec = malloc(len + 64);
    size_t enc_scr_sz = compression_encode_scratch_buffer_size(algo);
    size_t dec_scr_sz = compression_decode_scratch_buffer_size(algo);
    assert(enc_scr_sz > 0 && dec_scr_sz > 0);
    void *scr = calloc(1, enc_scr_sz > dec_scr_sz ? enc_scr_sz : dec_scr_sz);

    fill_pattern(src, len);
    size_t clen = compression_encode_buffer(enc, cap, src, len, scr, algo);
    assert(clen > 0);

    if (algo == COMPRESSION_LZ4) {
        assert(memcmp(enc, "bv41", 4) == 0 || memcmp(enc, "bv4-", 4) == 0);
        assert(memcmp(enc + clen - 4, "bv4$", 4) == 0);
        assert(compression_stream_identify_algorithm(enc, clen) == COMPRESSION_LZ4);
    } else if (algo == COMPRESSION_LZMA) {
        assert(compression_stream_identify_algorithm(enc, clen) == COMPRESSION_LZMA);
    } else if (algo == COMPRESSION_LZFSE) {
        assert(compression_stream_identify_algorithm(enc, clen) == COMPRESSION_LZFSE);
    }

    size_t dlen = compression_decode_buffer(dec, len + 64, enc, clen, scr, algo);
    assert(dlen == len);
    assert(memcmp(src, dec, len) == 0);

    printf("  [PASS] buffer roundtrip %-10s: %zu B -> %zu B -> %zu B\n", name, len, clen, dlen);
    free(scr);
    free(src);
    free(enc);
    free(dec);
}

static void test_stream_chunked(compression_algorithm algo, const char *name, size_t len, size_t chunk_sz) {
    uint8_t *src = malloc(len);
    fill_pattern(src, len);

    size_t enc_cap = len + (len / 4) + 2048;
    uint8_t *enc = malloc(enc_cap);
    uint8_t *dec = malloc(len + 256);

    /* Multi-chunk streaming encode */
    compression_stream es;
    memset(&es, 0, sizeof(es));
    assert(compression_stream_init(&es, COMPRESSION_STREAM_ENCODE, algo) == COMPRESSION_STATUS_OK);
    assert(compression_stream_is_state_valid(&es) == 1);

    size_t in_off = 0, out_off = 0;
    compression_status st = COMPRESSION_STATUS_OK;
    while (st != COMPRESSION_STATUS_END) {
        size_t feed = (len - in_off > chunk_sz) ? chunk_sz : (len - in_off);
        es.src_ptr = src + in_off;
        es.src_size = feed;
        size_t out_chunk = (enc_cap - out_off > chunk_sz) ? chunk_sz : (enc_cap - out_off);
        es.dst_ptr = enc + out_off;
        es.dst_size = out_chunk;

        int flags = (in_off + feed >= len) ? COMPRESSION_STREAM_FINALIZE : 0;
        st = compression_stream_process(&es, flags);
        assert(st == COMPRESSION_STATUS_OK || st == COMPRESSION_STATUS_END);

        in_off += (feed - es.src_size);
        out_off += (out_chunk - es.dst_size);
    }
    size_t total_enc = out_off;
    assert(total_enc > 0);
    assert(compression_stream_destroy(&es) == COMPRESSION_STATUS_OK);

    /* Multi-chunk streaming decode (also test reinit & state_buffer on ZLIB) */
    compression_stream ds;
    memset(&ds, 0, sizeof(ds));
    void *ext_state = NULL;
    if (algo == COMPRESSION_ZLIB) {
        size_t ssz = compression_stream_get_decode_state_size(algo);
        assert(ssz > 0);
        ext_state = calloc(1, ssz);
        assert(compression_stream_init_with_state_buffer(&ds, COMPRESSION_STREAM_DECODE, algo, ext_state) == COMPRESSION_STATUS_OK);
        assert(compression_stream_reinit(&ds, 0) == COMPRESSION_STATUS_OK);
    } else {
        assert(compression_stream_init(&ds, COMPRESSION_STREAM_DECODE, algo) == COMPRESSION_STATUS_OK);
    }

    in_off = 0;
    out_off = 0;
    st = COMPRESSION_STATUS_OK;
    while (st != COMPRESSION_STATUS_END) {
        size_t feed = (total_enc - in_off > chunk_sz) ? chunk_sz : (total_enc - in_off);
        ds.src_ptr = enc + in_off;
        ds.src_size = feed;
        size_t out_chunk = (len + 256 - out_off > chunk_sz) ? chunk_sz : (len + 256 - out_off);
        ds.dst_ptr = dec + out_off;
        ds.dst_size = out_chunk;

        int flags = (in_off + feed >= total_enc) ? COMPRESSION_STREAM_FINALIZE : 0;
        st = compression_stream_process(&ds, flags);
        assert(st == COMPRESSION_STATUS_OK || st == COMPRESSION_STATUS_END);

        in_off += (feed - ds.src_size);
        out_off += (out_chunk - ds.dst_size);
    }
    assert(out_off == len);
    assert(memcmp(src, dec, len) == 0);
    assert(compression_stream_destroy(&ds) == COMPRESSION_STATUS_OK);
    free(ext_state);

    printf("  [PASS] stream chunk=%-4zu %-10s: %zu B -> %zu B -> %zu B\n", chunk_sz, name, len, total_enc, out_off);
    free(src);
    free(enc);
    free(dec);
}

static void test_zero_coder_and_exports(void) {
    uint8_t src[512];
    memset(src, 0, sizeof(src));
    src[0] = 0x42;
    src[300] = 0x99;
    uint8_t enc[512], dec[512];
    size_t clen = zero_coder_encode(enc, sizeof(enc), src, sizeof(src));
    assert(clen > 0 && clen < 20);
    size_t dlen = zero_coder_decode(dec, sizeof(dec), enc, clen);
    assert(dlen == sizeof(src));
    assert(memcmp(src, dec, sizeof(src)) == 0);

    /* Verify all 54 macOS 27.2 libcompression.tbd symbols resolve dynamically */
    static const char *const tbd_syms[54] = {
        "compression_decode_buffer", "compression_decode_scratch_buffer_size",
        "compression_encode_buffer", "compression_encode_scratch_buffer_size",
        "compression_stream_destroy", "compression_stream_get_decode_state_size",
        "compression_stream_get_encode_state_size", "compression_stream_get_state_size",
        "compression_stream_identify_algorithm", "compression_stream_init",
        "compression_stream_init_with_state_buffer", "compression_stream_is_state_valid",
        "compression_stream_process", "compression_stream_reinit",
        "cosl_codec_decode", "cosl_codec_encode", "cosl_codec_get_decoded_size",
        "cosl_codec_get_id", "cosl_codec_map", "cosl_codec_unmap",
        "cosl_model_create", "cosl_model_destroy", "cosl_model_save_codec", "cosl_model_update",
        "cosmix_codec_decode", "cosmix_codec_encode", "cosmix_codec_get_decoded_size",
        "cosmix_codec_get_id", "cosmix_codec_map", "cosmix_codec_unmap",
        "cosmix_model_create", "cosmix_model_destroy", "cosmix_model_save_codec", "cosmix_model_update",
        "touchpadCodecCreate", "touchpadCodecDecodeImage", "touchpadCodecDestroy",
        "touchpadCodecEncodeImage", "touchpadGetInfoWithCompressedBuffer",
        "yzip_codec_create", "yzip_codec_destroy", "yzip_image_create",
        "yzip_image_create_with_payload", "yzip_image_decode", "yzip_image_destroy",
        "yzip_image_encode", "yzip_image_get_descriptor", "yzip_image_get_max_payload_size",
        "yzip_image_get_plane_descriptor", "yzip_image_set_data", "yzip_image_set_identifier",
        "yzip_image_set_plane_data", "zero_coder_decode", "zero_coder_encode"
    };
    void *h = dlopen("./libcompression_additions.so", RTLD_NOW);
    assert(h != NULL);
    for (int i = 0; i < 54; i++) {
        void *sym = dlsym(h, tbd_syms[i]);
        if (!sym) {
            fprintf(stderr, "Missing symbol: %s\n", tbd_syms[i]);
            assert(sym != NULL);
        }
    }
    dlclose(h);
    printf("  [PASS] zero_coder RLE & 54/54 libcompression.tbd symbol resolution\n");
}

int main(void) {
    printf("=== libcompression_additions verification suite ===\n");
    test_buffer_roundtrip(COMPRESSION_ZLIB,     "ZLIB-raw",  100000);
    test_buffer_roundtrip(COMPRESSION_ZLIB_RFC, "ZLIB-rfc",   32768);
    test_buffer_roundtrip(COMPRESSION_LZMA,     "LZMA",       65536);
    test_buffer_roundtrip(COMPRESSION_LZ4,      "LZ4-bv41",  150000);
    test_buffer_roundtrip(COMPRESSION_LZ4_RAW,  "LZ4-raw",    49152);
    test_buffer_roundtrip(COMPRESSION_LZFSE,    "LZFSE",      32768);

    test_stream_chunked(COMPRESSION_ZLIB,  "ZLIB",  70000, 137);
    test_stream_chunked(COMPRESSION_LZMA,  "LZMA",  50000, 251);
    test_stream_chunked(COMPRESSION_LZ4,   "LZ4",   90000, 509);
    test_stream_chunked(COMPRESSION_LZFSE, "LZFSE", 24000, 127);

    /* Error / edge-case guards */
    assert(compression_encode_buffer(NULL, 10, (const uint8_t *)"a", 1, NULL, COMPRESSION_ZLIB) == 0);
    assert(compression_stream_init(NULL, COMPRESSION_STREAM_ENCODE, COMPRESSION_ZLIB) == COMPRESSION_STATUS_ERROR);
    assert(compression_stream_is_state_valid(NULL) == 0);

    test_zero_coder_and_exports();
    printf("ALL libcompression TESTS PASSED (54/54 symbols verified).\n");
    return 0;
}
