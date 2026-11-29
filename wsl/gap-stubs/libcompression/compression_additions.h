#ifndef LUMENWING_COMPRESSION_ADDITIONS_H
#define LUMENWING_COMPRESSION_ADDITIONS_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef int compression_algorithm;
enum {
    COMPRESSION_LZ4      = 0x100,
    COMPRESSION_LZ4_RAW  = 0x101,
    COMPRESSION_ZLIB     = 0x205,
    COMPRESSION_ZLIB_RFC = 0x505, /* RFC1950 zlib stream (used by AppleArchive) */
    COMPRESSION_LZMA     = 0x306,
    COMPRESSION_BITMAP   = 0x702,
    COMPRESSION_LZFSE    = 0x801,
    COMPRESSION_LZVN     = 0x900,
    COMPRESSION_BROTLI   = 0xB02
};

typedef struct {
    uint8_t       *dst_ptr;
    size_t         dst_size;
    const uint8_t *src_ptr;
    size_t         src_size;
    void          *state;
} compression_stream;

typedef enum {
    COMPRESSION_STREAM_ENCODE = 0,
    COMPRESSION_STREAM_DECODE = 1
} compression_stream_operation;

typedef enum {
    COMPRESSION_STREAM_FINALIZE = 0x0001
} compression_stream_flags;

typedef enum {
    COMPRESSION_STATUS_OK    = 0,
    COMPRESSION_STATUS_ERROR = -1,
    COMPRESSION_STATUS_END   = 1
} compression_status;

size_t compression_encode_scratch_buffer_size(compression_algorithm algorithm);
size_t compression_encode_buffer(uint8_t *dst_buffer, size_t dst_size,
                                 const uint8_t *src_buffer, size_t src_size,
                                 void *scratch_buffer,
                                 compression_algorithm algorithm);

size_t compression_decode_scratch_buffer_size(compression_algorithm algorithm);
size_t compression_decode_buffer(uint8_t *dst_buffer, size_t dst_size,
                                 const uint8_t *src_buffer, size_t src_size,
                                 void *scratch_buffer,
                                 compression_algorithm algorithm);

compression_status compression_stream_init(compression_stream *stream,
                                           compression_stream_operation operation,
                                           compression_algorithm algorithm);
compression_status compression_stream_init_with_state_buffer(
    compression_stream *stream,
    compression_stream_operation operation,
    compression_algorithm algorithm,
    void *state_buffer);
compression_status compression_stream_reinit(compression_stream *stream, int flags);
compression_status compression_stream_process(compression_stream *stream, int flags);
compression_status compression_stream_destroy(compression_stream *stream);

size_t compression_stream_get_state_size(compression_stream_operation operation,
                                         compression_algorithm algorithm);
size_t compression_stream_get_encode_state_size(compression_algorithm algorithm);
size_t compression_stream_get_decode_state_size(compression_algorithm algorithm);
int compression_stream_is_state_valid(const compression_stream *stream);
compression_algorithm compression_stream_identify_algorithm(const uint8_t *buf, size_t size);

size_t zero_coder_encode(uint8_t *dst, size_t dst_size, const uint8_t *src, size_t src_size);
size_t zero_coder_decode(uint8_t *dst, size_t dst_size, const uint8_t *src, size_t src_size);

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_COMPRESSION_ADDITIONS_H */
