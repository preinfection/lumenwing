#ifndef LUMENWING_APPLE_ARCHIVE_ADDITIONS_H
#define LUMENWING_APPLE_ARCHIVE_ADDITIONS_H

#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>
#include <time.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef uint64_t AAFlagSet;
typedef uint32_t AAHashFunction;
typedef uint32_t AACompressionAlgorithm;
typedef uint32_t AAEntryType;
typedef uint32_t AAFieldType;
typedef uint32_t AAEntryMessage;
typedef uint32_t AEAProfile;
typedef uint32_t AEAContextField;
typedef uint32_t AEAContextFieldRepresentation;

enum {
    AA_HASH_FUNCTION_CRC32  = 1,
    AA_HASH_FUNCTION_SHA1   = 2,
    AA_HASH_FUNCTION_SHA256 = 3,
    AA_HASH_FUNCTION_SHA384 = 4,
    AA_HASH_FUNCTION_SHA512 = 5
};

enum {
    AA_COMPRESSION_ALGORITHM_NONE  = 0x000,
    AA_COMPRESSION_ALGORITHM_LZ4   = 0x100,
    AA_COMPRESSION_ALGORITHM_ZLIB  = 0x505,
    AA_COMPRESSION_ALGORITHM_LZMA  = 0x306,
    AA_COMPRESSION_ALGORITHM_LZFSE = 0x801
};

enum {
    AA_ENTRY_TYPE_REG      = 'F',
    AA_ENTRY_TYPE_DIR      = 'D',
    AA_ENTRY_TYPE_LNK      = 'L',
    AA_ENTRY_TYPE_FIFO     = 'P',
    AA_ENTRY_TYPE_CHR      = 'C',
    AA_ENTRY_TYPE_BLK      = 'B',
    AA_ENTRY_TYPE_SOCK     = 'S',
    AA_ENTRY_TYPE_METADATA = 'M'
};

enum {
    AA_FIELD_TYPE_FLAG     = 0,
    AA_FIELD_TYPE_UINT     = 1,
    AA_FIELD_TYPE_STRING   = 2,
    AA_FIELD_TYPE_HASH     = 3,
    AA_FIELD_TYPE_TIMESPEC = 4,
    AA_FIELD_TYPE_BLOB     = 5
};

typedef union {
    char     skey[4];
    uint32_t ikey;
} AAFieldKey;

#define AA_FIELD_C(s) ((AAFieldKey){ .skey = s })

typedef struct AAByteStream_impl      *AAByteStream;
typedef struct AAArchiveStream_impl   *AAArchiveStream;
typedef struct AAHeader_impl          *AAHeader;
typedef struct AAFieldKeySet_impl     *AAFieldKeySet;
typedef struct AAPathList_impl        *AAPathList;
typedef struct AAEntryACLBlob_impl    *AAEntryACLBlob;
typedef struct AAEntryXATBlob_impl    *AAEntryXATBlob;
typedef struct AAEntryYECBlob_impl    *AAEntryYECBlob;
typedef struct AAByteRange_impl       *AAByteRange;
typedef struct AAEntryIndex_impl      *AAEntryIndex;
typedef struct AEAContext_impl        *AEAContext;
typedef struct AEAAuthData_impl       *AEAAuthData;

typedef int (*AAEntryMessageProc)(void *arg, AAEntryMessage message, const char *path, void *data);

typedef ssize_t (*AAByteStreamWriteProc)(void *arg, const void *buf, size_t nbyte);
typedef ssize_t (*AAByteStreamPWriteProc)(void *arg, const void *buf, size_t nbyte, off_t offset);
typedef ssize_t (*AAByteStreamReadProc)(void *arg, void *buf, size_t nbyte);
typedef ssize_t (*AAByteStreamPReadProc)(void *arg, void *buf, size_t nbyte, off_t offset);
typedef off_t   (*AAByteStreamSeekProc)(void *arg, off_t offset, int whence);
typedef void    (*AAByteStreamCancelProc)(void *arg);
typedef int     (*AAByteStreamCloseProc)(void *arg);

typedef int  (*AAArchiveStreamWriteHeaderProc)(void *arg, AAHeader header);
typedef int  (*AAArchiveStreamWriteBlobProc)(void *arg, AAFieldKey key, const void *buf, size_t nbyte);
typedef int  (*AAArchiveStreamReadHeaderProc)(void *arg, AAHeader *header);
typedef int  (*AAArchiveStreamReadBlobProc)(void *arg, AAFieldKey key, void *buf, size_t nbyte);
typedef void (*AAArchiveStreamCancelProc)(void *arg);
typedef int  (*AAArchiveStreamCloseProc)(void *arg);

/* Core ByteStream API */
AAByteStream AAByteStreamCreateWithMemoryBuffer(void *buf, size_t size);
AAByteStream AAMemoryInputStreamOpen(const void *buf, size_t size);
AAByteStream AAMemoryOutputStreamOpen(void *buf, size_t capacity);
ssize_t      AAMemoryOutputStreamCloseWithSize(AAByteStream s, size_t *out_size);

AAByteStream AAFileStreamOpenWithFD(int fd, int automatic_close);
AAByteStream AAFileStreamOpenWithPath(const char *path, int open_flags, mode_t open_mode);
AAByteStream AATempFileStreamOpen(void);
AAByteStream AATempFileStreamOpenWithDirectory(const char *dir);
AAByteStream AATempStreamOpen(void);
AAByteStream AATempStreamOpenWithDirectory(const char *dir);
int          AASharedBufferPipeOpen(AAByteStream *ostream, AAByteStream *istream, size_t buffer_capacity);

AAByteStream AACompressionOutputStreamOpen(AAByteStream compressed_stream,
                                           AACompressionAlgorithm compression_algorithm,
                                           size_t block_size, AAFlagSet flags, int n_threads);
AAByteStream AACompressionOutputStreamOpenExisting(AAByteStream compressed_stream, AAFlagSet flags, int n_threads);
AAByteStream AADecompressionInputStreamOpen(AAByteStream compressed_stream, AAFlagSet flags, int n_threads);
AAByteStream AADecompressionRandomAccessInputStreamOpen(AAByteStream compressed_stream,
                                                        size_t alloc_limit, AAFlagSet flags, int n_threads);

AAByteStream AACustomByteStreamOpen(void);
void AACustomByteStreamSetData(AAByteStream s, void *data);
void AACustomByteStreamSetCloseProc(AAByteStream s, AAByteStreamCloseProc proc);
void AACustomByteStreamSetReadProc(AAByteStream s, AAByteStreamReadProc proc);
void AACustomByteStreamSetPReadProc(AAByteStream s, AAByteStreamPReadProc proc);
void AACustomByteStreamSetWriteProc(AAByteStream s, AAByteStreamWriteProc proc);
void AACustomByteStreamSetPWriteProc(AAByteStream s, AAByteStreamPWriteProc proc);
void AACustomByteStreamSetSeekProc(AAByteStream s, AAByteStreamSeekProc proc);
void AACustomByteStreamSetCancelProc(AAByteStream s, AAByteStreamCancelProc proc);

ssize_t AAByteStreamWrite(AAByteStream s, const void *buf, size_t nbyte);
ssize_t AAByteStreamPWrite(AAByteStream s, const void *buf, size_t nbyte, off_t offset);
ssize_t AAByteStreamRead(AAByteStream s, void *buf, size_t nbyte);
ssize_t AAByteStreamPRead(AAByteStream s, void *buf, size_t nbyte, off_t offset);
off_t   AAByteStreamSeek(AAByteStream s, off_t offset, int whence);
int     AAByteStreamFlush(AAByteStream s);
int     AAByteStreamTruncate(AAByteStream s, off_t size);
off_t   AAByteStreamProcess(AAByteStream istream, AAByteStream ostream);
off_t   AARandomAccessByteStreamProcess(AAByteStream istream, AAByteStream ostream,
                                        off_t max_offset, size_t block_size, AAFlagSet flags, int n_threads);
void    AAByteStreamCancel(AAByteStream s);
int     AAByteStreamClose(AAByteStream s);

/* FieldKeySet API */
AAFieldKeySet AAFieldKeySetCreate(void);
AAFieldKeySet AAFieldKeySetCreateWithString(const char *s);
AAFieldKeySet AAFieldKeySetClone(AAFieldKeySet key_set);
void          AAFieldKeySetDestroy(AAFieldKeySet key_set);
int           AAFieldKeySetClear(AAFieldKeySet key_set);
int           AAFieldKeySetContainsKey(AAFieldKeySet key_set, AAFieldKey key);
int           AAFieldKeySetInsertKey(AAFieldKeySet key_set, AAFieldKey key);
int           AAFieldKeySetRemoveKey(AAFieldKeySet key_set, AAFieldKey key);
int           AAFieldKeySetInsertKeySet(AAFieldKeySet key_set, AAFieldKeySet s);
int           AAFieldKeySetRemoveKeySet(AAFieldKeySet key_set, AAFieldKeySet s);
int           AAFieldKeySetSelectKeySet(AAFieldKeySet key_set, AAFieldKeySet s);
uint32_t      AAFieldKeySetGetKeyCount(AAFieldKeySet key_set);
AAFieldKey    AAFieldKeySetGetKey(AAFieldKeySet key_set, uint32_t i);
int           AAFieldKeySetSerialize(AAFieldKeySet key_set, size_t capacity, char *s);

/* Header API (.aar AA01/YAA1 binary encoding) */
AAHeader       AAHeaderCreate(void);
void           AAHeaderDestroy(AAHeader header);
AAHeader       AAHeaderCreateWithEncodedData(size_t data_size, const uint8_t *data);
AAHeader       AAHeaderClone(AAHeader header);
int            AAHeaderAssign(AAHeader header, AAHeader from_header);
AAHeader       AAHeaderCreateWithPath(AAFieldKeySet key_set, const char *dir, const char *path, AAFlagSet flags);
uint32_t       AAHeaderGetFieldCount(AAHeader header);
int            AAHeaderGetKeyIndex(AAHeader header, AAFieldKey key);
int            AAHeaderGetFieldType(AAHeader header, uint32_t i);
AAFieldKey     AAHeaderGetFieldKey(AAHeader header, uint32_t i);
uint64_t       AAHeaderGetPayloadSize(AAHeader header);
int            AAHeaderRemoveField(AAHeader header, uint32_t i);
int            AAHeaderClear(AAHeader header);
int            AAHeaderSetFieldFlag(AAHeader header, uint32_t i, AAFieldKey key);
int            AAHeaderSetFieldUInt(AAHeader header, uint32_t i, AAFieldKey key, uint64_t value);
int            AAHeaderSetFieldString(AAHeader header, uint32_t i, AAFieldKey key, const char *value, size_t length);
int            AAHeaderSetFieldHash(AAHeader header, uint32_t i, AAFieldKey key, AAHashFunction hash_fn, const uint8_t *value);
int            AAHeaderSetFieldTimespec(AAHeader header, uint32_t i, AAFieldKey key, const struct timespec *value);
int            AAHeaderSetFieldBlob(AAHeader header, uint32_t i, AAFieldKey key, uint64_t size);
int            AAHeaderGetFieldUInt(AAHeader header, uint32_t i, uint64_t *value);
int            AAHeaderGetFieldString(AAHeader header, uint32_t i, size_t capacity, char *value, size_t *length);
int            AAHeaderGetFieldHash(AAHeader header, uint32_t i, size_t capacity, AAHashFunction *hash_fn, uint8_t *value);
int            AAHeaderGetFieldTimespec(AAHeader header, uint32_t i, struct timespec *value);
int            AAHeaderGetFieldBlob(AAHeader header, uint32_t i, uint64_t *size, uint64_t *offset);
size_t         AAHeaderGetEncodedSize(AAHeader header);
const uint8_t *AAHeaderGetEncodedData(AAHeader header);

/* ArchiveStream API */
AAArchiveStream AAArchiveStreamCreate(AAByteStream stream, int mode); /* 0 = decode/read, 1 = encode/write */
AAArchiveStream AAEncodeArchiveOutputStreamOpen(AAByteStream stream, void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads);
AAArchiveStream AADecodeArchiveInputStreamOpen(AAByteStream stream, void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads);
AAArchiveStream AAExtractArchiveOutputStreamOpen(const char *dir, void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads);
AAArchiveStream AAConvertArchiveOutputStreamOpen(AAArchiveStream stream, AAFieldKeySet insert_key_set, AAFieldKeySet remove_key_set, void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads);
AAArchiveStream AACustomArchiveStreamOpen(void);
void            AACustomArchiveStreamSetData(AAArchiveStream s, void *data);
void            AACustomArchiveStreamSetCloseProc(AAArchiveStream s, AAArchiveStreamCloseProc proc);
void            AACustomArchiveStreamSetCancelProc(AAArchiveStream s, AAArchiveStreamCancelProc proc);
void            AACustomArchiveStreamSetWriteHeaderProc(AAArchiveStream s, AAArchiveStreamWriteHeaderProc proc);
void            AACustomArchiveStreamSetWriteBlobProc(AAArchiveStream s, AAArchiveStreamWriteBlobProc proc);
void            AACustomArchiveStreamSetReadHeaderProc(AAArchiveStream s, AAArchiveStreamReadHeaderProc proc);
void            AACustomArchiveStreamSetReadBlobProc(AAArchiveStream s, AAArchiveStreamReadBlobProc proc);

int     AAArchiveStreamWriteHeader(AAArchiveStream s, AAHeader header);
int     AAArchiveStreamWriteBlob(AAArchiveStream s, AAFieldKey key, const void *buf, size_t nbyte);
int     AAArchiveStreamReadHeader(AAArchiveStream s, AAHeader *header);
int     AAArchiveStreamReadBlob(AAArchiveStream s, AAFieldKey key, void *buf, size_t nbyte);
int     AAArchiveStreamWritePathList(AAArchiveStream s, AAPathList path_list, AAFieldKeySet key_set,
                                     const char *dir, void *msg_data, AAEntryMessageProc msg_proc,
                                     AAFlagSet flags, int n_threads);
ssize_t AAArchiveStreamProcess(AAArchiveStream istream, AAArchiveStream ostream,
                               void *msg_data, AAEntryMessageProc msg_proc, AAFlagSet flags, int n_threads);
void    AAArchiveStreamCancel(AAArchiveStream s);
int     AAArchiveStreamClose(AAArchiveStream s);

/* PathList API */
AAPathList AAPathListCreate(void);
AAPathList AAPathListCreateWithPath(const char *dir, const char *path);
AAPathList AAPathListCreateWithDirectoryContents(const char *dir, const char *path,
                                                 void *msg_data, AAEntryMessageProc msg_proc,
                                                 AAFlagSet flags, int n_threads);
void       AAPathListDestroy(AAPathList path_list);
int        AAPathListNodeGetPath(AAPathList path_list, uint64_t node, size_t path_capacity, char *path, size_t *path_length);

/* EntryIndex API (for fast in-memory .aar random-access lookup used by DeviceHub / archive indexing) */
AAEntryIndex AAEntryIndexCreate(void);
void         AAEntryIndexDestroy(AAEntryIndex idx);
int          AAEntryIndexAddEntry(AAEntryIndex idx, const char *path, uint64_t offset, uint64_t size, AAEntryType type);
uint32_t     AAEntryIndexGetCount(AAEntryIndex idx);
int          AAEntryIndexLookupPath(AAEntryIndex idx, const char *path, uint64_t *offset, uint64_t *size, AAEntryType *type);
int          AAEntryIndexGetEntry(AAEntryIndex idx, uint32_t i, char *path_buf, size_t cap, uint64_t *offset, uint64_t *size, AAEntryType *type);

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_APPLE_ARCHIVE_ADDITIONS_H */
