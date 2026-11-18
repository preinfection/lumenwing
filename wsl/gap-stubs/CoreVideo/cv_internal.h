#ifndef CV_INTERNAL_H
#define CV_INTERNAL_H

#include "CoreVideo_additions.h"
#include <pthread.h>
#include <stdatomic.h>

#define CV_MAGIC_BUFFER       0x43564246U /* 'CVBF' */
#define CV_MAGIC_POOL         0x4356504CU /* 'CVPL' */
#define CV_MAGIC_MTLCACHE     0x43564D43U /* 'CVMC' */
#define CV_MAGIC_DISPLAYLINK  0x4356444CU /* 'CVDL' */

#define CV_TYPEID_PIXELBUFFER     0x43560001UL
#define CV_TYPEID_PIXELBUFFERPOOL 0x43560002UL
#define CV_TYPEID_METALTEXTURE    0x43560003UL
#define CV_TYPEID_MTLTEXCACHE     0x43560004UL
#define CV_TYPEID_DISPLAYLINK     0x43560005UL

#define CV_MAX_ATTACHMENTS 32
#define CV_MAX_PLANES      4
#define CV_DICT_MAX_ITEMS  48

typedef enum CVDictValKind {
    CV_VAL_NONE = 0,
    CV_VAL_INT  = 1,
    CV_VAL_BOOL = 2,
    CV_VAL_STR  = 3,
    CV_VAL_PTR  = 4
} CVDictValKind;

typedef struct CVDictEntry {
    char key[80];
    CVDictValKind kind;
    int64_t int_val;
    bool bool_val;
    char str_val[96];
    const void *ptr_val;
} CVDictEntry;

struct CVDictionary {
    size_t count;
    CVDictEntry items[CV_DICT_MAX_ITEMS];
};

typedef struct CVAttachmentSlot {
    bool used;
    char key[80];
    const void *value;
    CVAttachmentMode mode;
} CVAttachmentSlot;

typedef struct CVPlaneInfo {
    size_t width;
    size_t height;
    size_t bytes_per_row;
    void *base_address;
} CVPlaneInfo;

struct __CVBuffer {
    uint32_t magic;
    CFTypeID type_id;
    atomic_int refcount;
    pthread_mutex_t lock;

    /* Image / PixelBuffer dimensions & layout */
    size_t width;
    size_t height;
    OSType pixel_format;
    bool is_planar;
    size_t plane_count;
    CVPlaneInfo planes[CV_MAX_PLANES];
    void *base_address;
    size_t bytes_per_row;
    size_t data_size;
    bool owns_memory;
    void *owned_allocation;

    /* Extended pixels */
    size_t ext_left, ext_right, ext_top, ext_bottom;

    /* Lock state */
    int lock_count;
    CVPixelBufferLockFlags lock_flags;

    /* External release callbacks */
    CVPixelBufferReleaseBytesCallback release_bytes_cb;
    CVPixelBufferReleasePlanarBytesCallback release_planar_cb;
    void *release_refcon;
    const void *planar_ptrs[CV_MAX_PLANES];

    /* IOSurface & Pool ownership */
    void *iosurface;
    bool owns_iosurface;
    CVPixelBufferPoolRef owning_pool;

    /* Clean aperture & display dimensions */
    CVRect clean_rect;
    CVSize display_size;
    bool is_flipped;

    /* Metal texture wrapper payload (when type_id == CV_TYPEID_METALTEXTURE) */
    void *metal_texture_handle;
    CVImageBufferRef backing_image;
    size_t metal_plane_index;

    /* Per-buffer attachments */
    CVAttachmentSlot attachments[CV_MAX_ATTACHMENTS];
};

/* Internal recycle hook implemented by cv_pool_metal_displaylink.c */
bool cv_pool_try_recycle_buffer(CVPixelBufferRef buf);
void cv_buffer_destroy_now(struct __CVBuffer *buf);
uint64_t cv_monotonic_ns(void);

#endif /* CV_INTERNAL_H */
