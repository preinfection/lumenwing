#define _POSIX_C_SOURCE 200809L
#include "QuartzCore_additions.h"

#include <math.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

/* ============================================================================
 * 1. Global Constants & Identity Matrices
 * ============================================================================ */

const CAColorMatrix CAColorMatrixIdentity = {
    1.0f, 0.0f, 0.0f, 0.0f, 0.0f,
    0.0f, 1.0f, 0.0f, 0.0f, 0.0f,
    0.0f, 0.0f, 1.0f, 0.0f, 0.0f,
    0.0f, 0.0f, 0.0f, 1.0f, 0.0f
};

const CAFrameRateRange CAFrameRateRangeDefault = { 0.0f, 0.0f, 0.0f };
const uint64_t CAInvalidRenderId = 0ULL;

const char * const CADynamicRangeStandard = "standard";
const char * const CADynamicRangeConstrainedHigh = "constrainedHigh";
const char * const CADynamicRangeHigh = "high";

const char * const kCACornerCurveCircular = "circular";
const char * const kCACornerCurveContinuous = "continuous";
const char * const kCADepthNormalizationNone = "none";
const char * const kCAContextPortName = "contextPortName";
const char * const kCAContextPortNumber = "contextPortNumber";
const char * const kCALayerContentsSwizzleAAAA = "AAAA";
const char * const kCALayerSeparatedOptionMarkerId = "markerId";

const char * const kCALayerRegisterSeparatedCallbacksKeyAddedToNewSuperlayer = "addedToNewSuperlayer";
const char * const kCALayerRegisterSeparatedCallbacksKeyRemoveFromSuperlayer = "removeFromSuperlayer";
const char * const kCALayerRegisterSeparatedCallbacksKeyReplaceSublayerWith = "replaceSublayerWith";
const char * const kCALayerRegisterSeparatedCallbacksKeySetHidden = "setHidden";
const char * const kCALayerRegisterSeparatedCallbacksKeySetSeparatedState = "setSeparatedState";
const char * const kCALayerRegisterSeparatedCallbacksKeySetSublayers = "setSublayers";
const char * const kCALayerRegisterSeparatedCallbacksKeyTransformRelatedPropertyModified = "transformRelatedPropertyModified";

const char * const kCAFilterAlphaThreshold = "alphaThreshold";
const char * const kCAFilterColorAdd = "colorAdd";
const char * const kCAFilterColorContrast = "colorContrast";
const char * const kCAFilterColorInvert = "colorInvert";
const char * const kCAFilterColorMonochrome = "colorMonochrome";
const char * const kCAFilterColorSaturate = "colorSaturate";
const char * const kCAFilterColorSubtract = "colorSubtract";
const char * const kCAFilterCurves = "curves";
const char * const kCAFilterGaussianBlur = "gaussianBlur";
const char * const kCAFilterInputAlphaValues = "inputAlphaValues";
const char * const kCAFilterInputAmount = "inputAmount";
const char * const kCAFilterInputAngle = "inputAngle";
const char * const kCAFilterInputBias = "inputBias";
const char * const kCAFilterInputBlueValues = "inputBlueValues";
const char * const kCAFilterInputBounds = "inputBounds";
const char * const kCAFilterInputColor = "inputColor";
const char * const kCAFilterInputColorMap = "inputColorMap";
const char * const kCAFilterInputColorMatrix = "inputColorMatrix";
const char * const kCAFilterInputDither = "inputDither";
const char * const kCAFilterInputGreenValues = "inputGreenValues";
const char * const kCAFilterInputHardEdges = "inputHardEdges";
const char * const kCAFilterInputLinear = "inputLinear";
const char * const kCAFilterInputNormalizeEdges = "inputNormalizeEdges";
const char * const kCAFilterInputPremultipliedValues = "inputPremultipliedValues";
const char * const kCAFilterInputRadius = "inputRadius";
const char * const kCAFilterInputRedValues = "inputRedValues";
const char * const kCAFilterInputValues = "inputValues";
const char * const kCAFilterLuminanceCurveMap = "luminanceCurveMap";
const char * const kCAFilterLuminanceMap = "luminanceMap";
const char * const kCAFilterLuminanceToAlpha = "luminanceToAlpha";
const char * const kCAFilterMultiplyColor = "multiplyColor";
const char * const kCAFilterPlusD = "plusD";
const char * const kCAFilterPlusL = "plusL";
const char * const kCAFilterScreenBlendMode = "screenBlendMode";
const char * const kCAFilterVariableBlur = "variableBlur";
const char * const kCAFilterVibrantColorMatrix = "vibrantColorMatrix";

const char * const kCAPackageTypeArchive = "com.apple.coreanimation-archive";
const char * const kCAPackageTypeCAMLBundle = "com.apple.coreanimation-bundle";
const char * const kCAPackageTypeCAMLFile = "com.apple.coreanimation-xml";

const char * const kCARenderMetalCallbacksRef = "metalCallbacksRef";
const char * const kCARendererClearsDestination = "clearsDestination";
const char * const kCARendererMetalCommandQueue = "metalCommandQueue";
const char * const kCAWindowServerDisableUpdatesOnMainDisplay = "disableUpdatesOnMainDisplay";
const char * const kCAWindowServerLocal = "local";

static uint64_t qc_monotonic_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec;
}

/* ============================================================================
 * 2. Thread-Safe Bidirectional String-Atom Table
 * ============================================================================ */

#define QC_MAX_ATOMS 4096

static pthread_mutex_t g_atom_mutex = PTHREAD_MUTEX_INITIALIZER;
static char *g_atoms[QC_MAX_ATOMS];
static uint32_t g_atom_count = 0;

uint32_t CAInternAtom(const char *name) {
    if (!name || !*name) {
        return 0;
    }
    pthread_mutex_lock(&g_atom_mutex);
    for (uint32_t i = 0; i < g_atom_count; ++i) {
        if (strcmp(g_atoms[i], name) == 0) {
            pthread_mutex_unlock(&g_atom_mutex);
            return i + 1;
        }
    }
    if (g_atom_count >= QC_MAX_ATOMS) {
        pthread_mutex_unlock(&g_atom_mutex);
        return 0;
    }
    char *copy = strdup(name);
    if (!copy) {
        pthread_mutex_unlock(&g_atom_mutex);
        return 0;
    }
    g_atoms[g_atom_count] = copy;
    uint32_t id = ++g_atom_count;
    pthread_mutex_unlock(&g_atom_mutex);
    return id;
}

const char *CAAtomGetString(uint32_t atom) {
    if (atom == 0) {
        return NULL;
    }
    pthread_mutex_lock(&g_atom_mutex);
    const char *res = (atom <= g_atom_count) ? g_atoms[atom - 1] : NULL;
    pthread_mutex_unlock(&g_atom_mutex);
    return res;
}

/* ============================================================================
 * 3. CAColorMatrix, CAFrameRateRange & Fast CATransform3D_* Math
 * ============================================================================ */

CAColorMatrix CAColorMatrixMakeColorSourceOver(float r, float g, float b, float a) {
    /* Porter-Duff source-over constant color (r,g,b,a) over input pixel:
     * out.rgb = r*a + in.rgb * (1 - a)
     * out.a   = a   + in.a   * (1 - a)
     */
    float inv_a = 1.0f - a;
    CAColorMatrix m = {
        inv_a, 0.0f,  0.0f,  0.0f, r * a,
        0.0f,  inv_a, 0.0f,  0.0f, g * a,
        0.0f,  0.0f,  inv_a, 0.0f, b * a,
        0.0f,  0.0f,  0.0f,  inv_a, a
    };
    return m;
}

CAColorMatrix CAColorMatrixConcat(CAColorMatrix a, CAColorMatrix b) {
    /* Apply a first, then b: out = B * A */
    const float *A = &a.m11;
    const float *B = &b.m11;
    CAColorMatrix out;
    float *O = &out.m11;
    for (int r = 0; r < 4; ++r) {
        for (int c = 0; c < 4; ++c) {
            float sum = 0.0f;
            for (int k = 0; k < 4; ++k) {
                sum += B[r * 5 + k] * A[k * 5 + c];
            }
            O[r * 5 + c] = sum;
        }
        float bias = B[r * 5 + 4];
        for (int k = 0; k < 4; ++k) {
            bias += B[r * 5 + k] * A[k * 5 + 4];
        }
        O[r * 5 + 4] = bias;
    }
    return out;
}

CAFrameRateRange CAFrameRateRangeMake(float minimum, float maximum, float preferred) {
    CAFrameRateRange r = { minimum, maximum, preferred };
    return r;
}

bool CAFrameRateRangeIsEqualToRange(CAFrameRateRange a, CAFrameRateRange b) {
    return fabsf(a.minimum - b.minimum) < 1e-4f &&
           fabsf(a.maximum - b.maximum) < 1e-4f &&
           fabsf(a.preferred - b.preferred) < 1e-4f;
}

static const CATransform3D kQCIdentityTransform = {
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0
};

void CATransform3DMakeTranslation_(CATransform3D *out, double tx, double ty, double tz) {
    if (!out) return;
    *out = kQCIdentityTransform;
    out->m41 = tx;
    out->m42 = ty;
    out->m43 = tz;
}

void CATransform3DConcat_(CATransform3D *out, const CATransform3D *a, const CATransform3D *b) {
    if (!out || !a || !b) return;
    CATransform3D tmp;
    const double *A = &a->m11;
    const double *B = &b->m11;
    double *R = &tmp.m11;
    for (int i = 0; i < 4; ++i) {
        for (int j = 0; j < 4; ++j) {
            R[i * 4 + j] =
                A[i * 4 + 0] * B[0 * 4 + j] +
                A[i * 4 + 1] * B[1 * 4 + j] +
                A[i * 4 + 2] * B[2 * 4 + j] +
                A[i * 4 + 3] * B[3 * 4 + j];
        }
    }
    *out = tmp;
}

void CATransform3DTranslate_(CATransform3D *out, const CATransform3D *t, double tx, double ty, double tz) {
    if (!out || !t) return;
    CATransform3D tr;
    CATransform3DMakeTranslation_(&tr, tx, ty, tz);
    CATransform3DConcat_(out, &tr, t);
}

void CATransform3DTranslateRight_(CATransform3D *out, const CATransform3D *t, double tx, double ty, double tz) {
    if (!out || !t) return;
    CATransform3D tr;
    CATransform3DMakeTranslation_(&tr, tx, ty, tz);
    CATransform3DConcat_(out, t, &tr);
}

void CATransform3DScale_(CATransform3D *out, const CATransform3D *t, double sx, double sy, double sz) {
    if (!out || !t) return;
    CATransform3D sc = kQCIdentityTransform;
    sc.m11 = sx;
    sc.m22 = sy;
    sc.m33 = sz;
    CATransform3DConcat_(out, &sc, t);
}

void CATransform3DRotate_(CATransform3D *out, const CATransform3D *t, double angle_rad, double x, double y, double z) {
    if (!out || !t) return;
    double len = sqrt(x * x + y * y + z * z);
    if (len < 1e-12) {
        *out = *t;
        return;
    }
    x /= len; y /= len; z /= len;
    double c = cos(angle_rad);
    double s = sin(angle_rad);
    double ic = 1.0 - c;

    CATransform3D rot = kQCIdentityTransform;
    rot.m11 = c + x * x * ic;
    rot.m12 = y * x * ic + z * s;
    rot.m13 = z * x * ic - y * s;

    rot.m21 = x * y * ic - z * s;
    rot.m22 = c + y * y * ic;
    rot.m23 = z * y * ic + x * s;

    rot.m31 = x * z * ic + y * s;
    rot.m32 = y * z * ic - x * s;
    rot.m33 = c + z * z * ic;

    CATransform3DConcat_(out, &rot, t);
}

/* ============================================================================
 * 4. CABackingStore Stateful Implementation
 * ============================================================================ */

struct CABackingStore {
    uint32_t width;
    uint32_t height;
    uint32_t pixel_format;
    uint32_t flags;
    uint32_t update_count;
    bool updating;
    void *colorspace;
    void *tint_color;
    uint8_t *pixels;
    size_t byte_size;
};

CABackingStore *CABackingStoreCreate(void) {
    CABackingStore *s = (CABackingStore *)calloc(1, sizeof(CABackingStore));
    if (s) {
        s->pixel_format = 0x42475241U; /* 'BGRA' */
    }
    return s;
}

void CABackingStoreDestroy(CABackingStore *store) {
    if (!store) return;
    free(store->pixels);
    free(store);
}

bool CABackingStoreBeginUpdateWithFormat(CABackingStore *store, uint32_t width, uint32_t height, uint32_t pixel_format, uint32_t flags) {
    if (!store || width == 0 || height == 0 || width > 16384 || height > 16384) {
        return false;
    }
    size_t needed = (size_t)width * (size_t)height * 4U;
    if (needed != store->byte_size) {
        uint8_t *buf = (uint8_t *)realloc(store->pixels, needed);
        if (!buf) return false;
        memset(buf, 0, needed);
        store->pixels = buf;
        store->byte_size = needed;
    }
    store->width = width;
    store->height = height;
    store->pixel_format = pixel_format ? pixel_format : 0x42475241U;
    store->flags = flags;
    store->updating = true;
    return true;
}

bool CABackingStoreBeginUpdate(CABackingStore *store, uint32_t width, uint32_t height, uint32_t flags) {
    return CABackingStoreBeginUpdateWithFormat(store, width, height, 0x42475241U, flags);
}

void CABackingStoreEndUpdate(CABackingStore *store) {
    if (!store || !store->updating) return;
    store->updating = false;
    store->update_count++;
}

void CABackingStoreCollect(double timestamp) {
    (void)timestamp;
}

void CABackingStoreCollectBlocking(void) {
}

void *CABackingStoreCopyCGImage(CABackingStore *store) {
    return store ? store->pixels : NULL;
}

void *CABackingStoreCopyColorSpace(CABackingStore *store) {
    return store ? store->colorspace : NULL;
}

void CABackingStoreSetColorSpace(CABackingStore *store, void *colorspace) {
    if (store) store->colorspace = colorspace;
}

void *CABackingStoreCopyTintColor(CABackingStore *store) {
    return store ? store->tint_color : NULL;
}

uint32_t CABackingStoreGetUpdateCount(const CABackingStore *store) {
    return store ? store->update_count : 0;
}

/* ============================================================================
 * 5. CAImageQueue Ring-Buffer & Buffer Registry Implementation
 * ============================================================================ */

#define QC_MAX_IQ_BUFFERS 128

typedef struct QCImageSlot {
    bool occupied;
    bool consumed;
    int type;
    uint64_t buffer_id;
    uint32_t flags;
    uint32_t rotation_flags;
    double timestamp;
    void (*release_cb)(void *);
    void *release_info;
} QCImageSlot;

typedef struct QCIQBufferEntry {
    uint64_t id;
    void *surface;
    bool is_cvbuffer;
} QCIQBufferEntry;

struct CAImageQueue {
    uint32_t width;
    uint32_t height;
    uint32_t capacity;
    uint32_t flags;
    uint32_t last_rotation_flags;
    uint64_t last_update_host_time;
    uint64_t next_buffer_id;
    bool invalidated;

    QCImageSlot *slots;
    uint32_t head;
    uint32_t count;

    bool has_released_info;
    uint64_t last_released_id;
    double last_released_time;

    QCIQBufferEntry buffers[QC_MAX_IQ_BUFFERS];
};

CAImageQueue *CAImageQueueCreate(uint32_t width, uint32_t height, uint32_t capacity) {
    if (capacity == 0) capacity = 8;
    if (capacity > 1024) capacity = 1024;
    CAImageQueue *iq = (CAImageQueue *)calloc(1, sizeof(CAImageQueue));
    if (!iq) return NULL;
    iq->slots = (QCImageSlot *)calloc(capacity, sizeof(QCImageSlot));
    if (!iq->slots) {
        free(iq);
        return NULL;
    }
    iq->width = width;
    iq->height = height;
    iq->capacity = capacity;
    iq->next_buffer_id = 1;
    return iq;
}

static void qc_release_slot(CAImageQueue *iq, QCImageSlot *slot) {
    if (!slot->occupied) return;
    iq->has_released_info = true;
    iq->last_released_id = slot->buffer_id;
    iq->last_released_time = slot->timestamp;
    if (slot->release_cb) {
        slot->release_cb(slot->release_info);
    }
    memset(slot, 0, sizeof(*slot));
}

void CAImageQueueInvalidate(CAImageQueue *iq) {
    if (!iq || iq->invalidated) return;
    iq->invalidated = true;
    for (uint32_t i = 0; i < iq->capacity; ++i) {
        qc_release_slot(iq, &iq->slots[i]);
    }
    iq->count = 0;
    iq->head = 0;
}

void CAImageQueueDestroy(CAImageQueue *iq) {
    if (!iq) return;
    CAImageQueueInvalidate(iq);
    free(iq->slots);
    free(iq);
}

void CAImageQueueSetSize(CAImageQueue *iq, uint32_t width, uint32_t height) {
    if (!iq) return;
    iq->width = width;
    iq->height = height;
}

void CAImageQueueGetSize(const CAImageQueue *iq, uint32_t *out_w, uint32_t *out_h) {
    if (out_w) *out_w = iq ? iq->width : 0;
    if (out_h) *out_h = iq ? iq->height : 0;
}

void CAImageQueueSetFlags(CAImageQueue *iq, uint32_t mask, uint32_t flags) {
    if (!iq) return;
    iq->flags = (iq->flags & ~mask) | (flags & mask);
}

uint32_t CAImageQueueGetFlags(const CAImageQueue *iq) {
    return iq ? iq->flags : 0;
}

uint32_t CAImageQueueGetRotationFlags(const CAImageQueue *iq) {
    return iq ? iq->last_rotation_flags : 0;
}

uint64_t CAImageQueueGetLastUpdateHostTime(const CAImageQueue *iq) {
    return iq ? iq->last_update_host_time : 0;
}

static uint64_t qc_iq_register(CAImageQueue *iq, void *ptr, bool is_cv) {
    if (!iq || iq->invalidated) return 0;
    for (size_t i = 0; i < QC_MAX_IQ_BUFFERS; ++i) {
        if (iq->buffers[i].id == 0) {
            uint64_t id = iq->next_buffer_id++;
            iq->buffers[i].id = id;
            iq->buffers[i].surface = ptr;
            iq->buffers[i].is_cvbuffer = is_cv;
            return id;
        }
    }
    return 0;
}

uint64_t CAImageQueueRegisterIOSurfaceBuffer(CAImageQueue *iq, void *iosurface) {
    return qc_iq_register(iq, iosurface, false);
}

uint64_t CAImageQueueRegisterCVImageBuffer(CAImageQueue *iq, void *pixel_buffer) {
    return qc_iq_register(iq, pixel_buffer, true);
}

void CAImageQueueUnregisterBuffer(CAImageQueue *iq, uint64_t buffer_id) {
    if (!iq || buffer_id == 0) return;
    for (size_t i = 0; i < QC_MAX_IQ_BUFFERS; ++i) {
        if (iq->buffers[i].id == buffer_id) {
            memset(&iq->buffers[i], 0, sizeof(iq->buffers[i]));
            return;
        }
    }
}

void CAImageQueueDeleteBuffer(CAImageQueue *iq, uint64_t buffer_id) {
    CAImageQueueUnregisterBuffer(iq, buffer_id);
}

bool CAImageQueueInsertImageWithRotation(
    CAImageQueue *iq,
    int type,
    uint64_t buffer_id,
    uint32_t flags,
    uint32_t rotation_flags,
    void (*release_cb)(void *),
    void *info,
    double timestamp
) {
    if (!iq || iq->invalidated) return false;
    if (iq->count == iq->capacity) {
        /* Evict oldest slot */
        qc_release_slot(iq, &iq->slots[iq->head]);
        iq->head = (iq->head + 1) % iq->capacity;
        iq->count--;
    }
    uint32_t tail = (iq->head + iq->count) % iq->capacity;
    QCImageSlot *s = &iq->slots[tail];
    s->occupied = true;
    s->consumed = false;
    s->type = type;
    s->buffer_id = buffer_id;
    s->flags = flags;
    s->rotation_flags = rotation_flags;
    s->timestamp = timestamp;
    s->release_cb = release_cb;
    s->release_info = info;
    iq->count++;
    iq->last_rotation_flags = rotation_flags;
    iq->last_update_host_time = qc_monotonic_ns();
    return true;
}

bool CAImageQueueInsertImage(
    CAImageQueue *iq,
    int type,
    uint64_t buffer_id,
    uint32_t flags,
    void (*release_cb)(void *),
    void *info,
    double timestamp
) {
    return CAImageQueueInsertImageWithRotation(iq, type, buffer_id, flags, 0, release_cb, info, timestamp);
}

size_t CAImageQueueConsumeUnconsumedInRange(CAImageQueue *iq, double min_time, double max_time) {
    if (!iq) return 0;
    size_t consumed_now = 0;
    for (uint32_t i = 0; i < iq->count; ++i) {
        uint32_t idx = (iq->head + i) % iq->capacity;
        QCImageSlot *s = &iq->slots[idx];
        if (s->occupied && !s->consumed && s->timestamp >= min_time && s->timestamp <= max_time) {
            s->consumed = true;
            consumed_now++;
        }
    }
    return consumed_now;
}

size_t CAImageQueueCollect(CAImageQueue *iq) {
    if (!iq) return 0;
    size_t freed = 0;
    while (iq->count > 0 && iq->slots[iq->head].consumed) {
        qc_release_slot(iq, &iq->slots[iq->head]);
        iq->head = (iq->head + 1) % iq->capacity;
        iq->count--;
        freed++;
    }
    return freed;
}

bool CAImageQueueGetReleasedImageInfo(CAImageQueue *iq, uint64_t *out_buffer_id, double *out_timestamp) {
    if (!iq || !iq->has_released_info) return false;
    if (out_buffer_id) *out_buffer_id = iq->last_released_id;
    if (out_timestamp) *out_timestamp = iq->last_released_time;
    iq->has_released_info = false;
    return true;
}

/* ============================================================================
 * 6. CAMachPort, CARenderServer, CARenderContext, CARenderUpdate & RenderOGL
 * ============================================================================ */

struct CAMachPort {
    uint32_t port;
};

CAMachPort *CAMachPortCreate(uint32_t mach_port) {
    CAMachPort *mp = (CAMachPort *)calloc(1, sizeof(CAMachPort));
    if (mp) mp->port = mach_port;
    return mp;
}

uint32_t CAMachPortGetPort(const CAMachPort *mp) {
    return mp ? mp->port : 0;
}

unsigned long CAMachPortGetTypeID(void) {
    return 0xCA4D5054UL; /* 'CAMP' */
}

void CAMachPortDestroy(CAMachPort *mp) {
    free(mp);
}

typedef struct QCRenderObjectHeader {
    atomic_int refcount;
    void (*dtor)(void *);
} QCRenderObjectHeader;

void *CARenderRetain(void *obj) {
    if (!obj) return NULL;
    QCRenderObjectHeader *hdr = (QCRenderObjectHeader *)obj;
    atomic_fetch_add(&hdr->refcount, 1);
    return obj;
}

void CARenderRelease(void *obj) {
    if (!obj) return;
    QCRenderObjectHeader *hdr = (QCRenderObjectHeader *)obj;
    if (atomic_fetch_sub(&hdr->refcount, 1) == 1) {
        if (hdr->dtor) hdr->dtor(obj);
        free(obj);
    }
}

void *CARenderCopyStatistics(void) {
    return NULL;
}

#define QC_MAX_DEBUG_OPTIONS 256
#define QC_MAX_CONTEXTS 128

static pthread_mutex_t g_server_mutex = PTHREAD_MUTEX_INITIALIZER;
static bool g_server_running = false;
static uint32_t g_server_port = 0xCA01U;
static char g_server_name[128] = "com.apple.CARenderServer";
static atomic_uint_fast64_t g_frame_counter = 1;
static bool g_debug_options[QC_MAX_DEBUG_OPTIONS];

struct CARenderContext {
    QCRenderObjectHeader hdr;
    pthread_mutex_t lock;
    uint32_t id;
    uint32_t root_id;
    uint32_t options;
    int32_t pid;
    float level;
    uint32_t changed_seed;
    double begin_time;
    double begin_threshold;
    bool hosted;
    bool sws_active;
    bool separation_enabled;
    float shadow_dir[3];
    void *escaped_block;
    void *framing_layer_block;
    void *framing_ports_block;
};

static CARenderContext *g_contexts[QC_MAX_CONTEXTS];

bool CARenderServerStart(const char *name) {
    pthread_mutex_lock(&g_server_mutex);
    g_server_running = true;
    if (name && *name) {
        snprintf(g_server_name, sizeof(g_server_name), "%s", name);
    }
    pthread_mutex_unlock(&g_server_mutex);
    return true;
}

void CARenderServerShutdown(void) {
    pthread_mutex_lock(&g_server_mutex);
    g_server_running = false;
    pthread_mutex_unlock(&g_server_mutex);
}

bool CARenderServerIsRunning(void) {
    pthread_mutex_lock(&g_server_mutex);
    bool r = g_server_running;
    pthread_mutex_unlock(&g_server_mutex);
    return r;
}

uint32_t CARenderServerGetServerPort(const char *name) {
    (void)name;
    pthread_mutex_lock(&g_server_mutex);
    uint32_t p = g_server_running ? g_server_port : 0;
    pthread_mutex_unlock(&g_server_mutex);
    return p;
}

bool CARenderServerRegister(const char *name, uint32_t port) {
    pthread_mutex_lock(&g_server_mutex);
    if (name && *name) {
        snprintf(g_server_name, sizeof(g_server_name), "%s", name);
    }
    if (port != 0) g_server_port = port;
    g_server_running = true;
    pthread_mutex_unlock(&g_server_mutex);
    return true;
}

uint64_t CARenderServerGetFrameCounter(uint32_t display_id) {
    (void)display_id;
    return atomic_load(&g_frame_counter);
}

uint64_t CARenderServerAdvanceFrameCounter(uint32_t display_id) {
    (void)display_id;
    return atomic_fetch_add(&g_frame_counter, 1) + 1;
}

bool CARenderServerGetDebugOption(uint32_t option_index) {
    if (option_index >= QC_MAX_DEBUG_OPTIONS) return false;
    pthread_mutex_lock(&g_server_mutex);
    bool v = g_debug_options[option_index];
    pthread_mutex_unlock(&g_server_mutex);
    return v;
}

void CARenderServerSetDebugOption(uint32_t option_index, bool enabled) {
    if (option_index >= QC_MAX_DEBUG_OPTIONS) return;
    pthread_mutex_lock(&g_server_mutex);
    g_debug_options[option_index] = enabled;
    pthread_mutex_unlock(&g_server_mutex);
}

static void qc_context_dtor(void *ptr) {
    CARenderContext *ctx = (CARenderContext *)ptr;
    pthread_mutex_destroy(&ctx->lock);
}

CARenderContext *CARenderContextNew(uint32_t context_id, uint32_t options) {
    pthread_mutex_lock(&g_server_mutex);
    if (context_id == 0) {
        static uint32_t s_next_ctx = 100;
        context_id = ++s_next_ctx;
    }
    for (size_t i = 0; i < QC_MAX_CONTEXTS; ++i) {
        if (g_contexts[i] && g_contexts[i]->id == context_id) {
            CARenderContext *existing = (CARenderContext *)CARenderRetain(g_contexts[i]);
            pthread_mutex_unlock(&g_server_mutex);
            return existing;
        }
    }
    CARenderContext *ctx = (CARenderContext *)calloc(1, sizeof(CARenderContext));
    if (!ctx) {
        pthread_mutex_unlock(&g_server_mutex);
        return NULL;
    }
    atomic_init(&ctx->hdr.refcount, 1);
    ctx->hdr.dtor = qc_context_dtor;
    pthread_mutex_init(&ctx->lock, NULL);
    ctx->id = context_id;
    ctx->root_id = context_id;
    ctx->options = options;
    ctx->pid = (int32_t)getpid();
    ctx->changed_seed = 1;
    ctx->begin_time = (double)qc_monotonic_ns() * 1e-9;

    for (size_t i = 0; i < QC_MAX_CONTEXTS; ++i) {
        if (!g_contexts[i]) {
            g_contexts[i] = ctx;
            break;
        }
    }
    pthread_mutex_unlock(&g_server_mutex);
    return ctx;
}

CARenderContext *CARenderContextById(uint32_t context_id) {
    pthread_mutex_lock(&g_server_mutex);
    for (size_t i = 0; i < QC_MAX_CONTEXTS; ++i) {
        if (g_contexts[i] && g_contexts[i]->id == context_id) {
            CARenderContext *found = (CARenderContext *)CARenderRetain(g_contexts[i]);
            pthread_mutex_unlock(&g_server_mutex);
            return found;
        }
    }
    pthread_mutex_unlock(&g_server_mutex);
    return NULL;
}

void CARenderContextDestroy(CARenderContext *ctx) {
    if (!ctx) return;
    pthread_mutex_lock(&g_server_mutex);
    for (size_t i = 0; i < QC_MAX_CONTEXTS; ++i) {
        if (g_contexts[i] == ctx) {
            g_contexts[i] = NULL;
            break;
        }
    }
    pthread_mutex_unlock(&g_server_mutex);
    CARenderRelease(ctx);
}

uint32_t CARenderContextGetId(const CARenderContext *ctx) { return ctx ? ctx->id : 0; }
uint32_t CARenderContextGetOptions(const CARenderContext *ctx) { return ctx ? ctx->options : 0; }
int32_t CARenderContextGetProcessId(const CARenderContext *ctx) { return ctx ? ctx->pid : 0; }
float CARenderContextGetLevel(const CARenderContext *ctx) { return ctx ? ctx->level : 0.0f; }
void CARenderContextSetLevel(CARenderContext *ctx, float level) { if (ctx) { ctx->level = level; ctx->changed_seed++; } }
uint32_t CARenderContextGetRootContextId(const CARenderContext *ctx) { return ctx ? ctx->root_id : 0; }
uint32_t CARenderContextGetChangedSeed(const CARenderContext *ctx) { return ctx ? ctx->changed_seed : 0; }
double CARenderContextGetBeginTime(const CARenderContext *ctx) { return ctx ? ctx->begin_time : 0.0; }
bool CARenderContextIsHosted(const CARenderContext *ctx) { return ctx ? ctx->hosted : false; }
void CARenderContextLock(CARenderContext *ctx) { if (ctx) pthread_mutex_lock(&ctx->lock); }
void CARenderContextUnlock(CARenderContext *ctx) { if (ctx) pthread_mutex_unlock(&ctx->lock); }
void *CARenderContextCopyPayload(const CARenderContext *ctx) { (void)ctx; return NULL; }

bool CARenderContextGetAuditToken(const CARenderContext *ctx, uint32_t out_token[8]) {
    if (!ctx || !out_token) return false;
    memset(out_token, 0, sizeof(uint32_t) * 8);
    out_token[5] = (uint32_t)ctx->pid;
    return true;
}

uint32_t CARenderContextGetTaskIdToken(const CARenderContext *ctx) { return ctx ? (uint32_t)ctx->pid : 0; }
void CARenderContextSetBeginTimeThreshold(CARenderContext *ctx, double threshold) { if (ctx) ctx->begin_threshold = threshold; }
void CARenderContextSetSWSActive(CARenderContext *ctx, bool active) { if (ctx) ctx->sws_active = active; }
void CARenderContextSetSeparationEnabled(CARenderContext *ctx, bool enabled) { if (ctx) ctx->separation_enabled = enabled; }

void CARenderContextSetSeparatedShadowDirection(CARenderContext *ctx, float dx, float dy, float dz) {
    if (!ctx) return;
    ctx->shadow_dir[0] = dx;
    ctx->shadow_dir[1] = dy;
    ctx->shadow_dir[2] = dz;
}

void CARenderContextSetEscapedLayerBlock(CARenderContext *ctx, void *block) { if (ctx) ctx->escaped_block = block; }
void CARenderContextSetReportFramingLayerBlock(CARenderContext *ctx, void *block) { if (ctx) ctx->framing_layer_block = block; }
void CARenderContextSetReportFramingPortsBlock(CARenderContext *ctx, void *block) { if (ctx) ctx->framing_ports_block = block; }

struct CARenderHitTestTree {
    QCRect root_bounds;
    uint64_t root_layer_id;
};

struct CARenderUpdate {
    double timestamp;
    double next_time;
    uint64_t host_time;
    uint32_t flags;
    uint32_t seed;
    uint32_t display_id;
    float display_scale;
    uint64_t current_sep_id;
    bool allows_hosted;
    QCRect bounds;
    CARenderContext *contexts[32];
    size_t context_count;
    uint64_t portal_layers[16];
    size_t portal_count;
};

CARenderUpdate *CARenderUpdateBegin2(
    void *buffer,
    size_t buffer_size,
    double timestamp,
    uint64_t host_time,
    uint32_t flags,
    const QCRect *bounds
) {
    (void)buffer; (void)buffer_size;
    static atomic_uint s_seed = 1;
    CARenderUpdate *u = (CARenderUpdate *)calloc(1, sizeof(CARenderUpdate));
    if (!u) return NULL;
    u->timestamp = timestamp;
    u->next_time = INFINITY;
    u->host_time = host_time;
    u->flags = flags;
    u->seed = atomic_fetch_add(&s_seed, 1);
    u->display_scale = 1.0f;
    if (bounds) u->bounds = *bounds;
    return u;
}

void CARenderUpdateAddContext3(CARenderUpdate *upd, CARenderContext *ctx, uint32_t flags) {
    (void)flags;
    if (!upd || !ctx || upd->context_count >= 32) return;
    upd->contexts[upd->context_count++] = ctx;
}

void CARenderUpdateAddedAllContexts2(CARenderUpdate *upd) { (void)upd; }
void CARenderUpdateAddedAllContextsWithOptions(CARenderUpdate *upd, uint32_t options) { (void)upd; (void)options; }

void CARenderUpdateRemoveContextNode(CARenderUpdate *upd, CARenderContext *ctx) {
    if (!upd || !ctx) return;
    for (size_t i = 0; i < upd->context_count; ++i) {
        if (upd->contexts[i] == ctx) {
            upd->contexts[i] = upd->contexts[--upd->context_count];
            return;
        }
    }
}

uint32_t CARenderUpdateGetSeed(const CARenderUpdate *upd) { return upd ? upd->seed : 0; }
double CARenderUpdateGetNextTime(const CARenderUpdate *upd) { return upd ? upd->next_time : INFINITY; }
void CARenderUpdateResetNextTime(CARenderUpdate *upd) { if (upd) upd->next_time = INFINITY; }
void CARenderUpdateSetAllowsHostedContexts(CARenderUpdate *upd, bool allows) { if (upd) upd->allows_hosted = allows; }
void CARenderUpdateSetDisplayAttributes(CARenderUpdate *upd, uint32_t display_id, float scale) { if (upd) { upd->display_id = display_id; upd->display_scale = scale; } }
void CARenderUpdateSetCurrentRenderSeparatedId(CARenderUpdate *upd, uint64_t sep_id) { if (upd) upd->current_sep_id = sep_id; }
void CARenderUpdateSetActiveRemoteEffectLayersForContext(CARenderUpdate *upd, CARenderContext *ctx, void *layers) { (void)upd; (void)ctx; (void)layers; }
void CARenderUpdateSetRegionAndInvalidateBackdrops(CARenderUpdate *upd, void *region) { (void)upd; (void)region; }
void CARenderUpdateSetRegionAndInvalidateBackdropsWithForceOption(CARenderUpdate *upd, void *region, bool force) { (void)upd; (void)region; (void)force; }

CARenderHitTestTree *CARenderUpdateBuildHitTestTree(CARenderUpdate *upd) {
    if (!upd) return NULL;
    CARenderHitTestTree *tree = (CARenderHitTestTree *)calloc(1, sizeof(CARenderHitTestTree));
    if (!tree) return NULL;
    tree->root_bounds = upd->bounds;
    tree->root_layer_id = upd->context_count > 0 ? upd->contexts[0]->id : 1ULL;
    return tree;
}

void *CARenderUpdateCopyRegionForLayer(CARenderUpdate *upd, uint64_t layer_id) { (void)upd; (void)layer_id; return NULL; }
void CARenderUpdateFetchRemoteEffectsInHierarchy(CARenderUpdate *upd, void *out_effects) { (void)upd; (void)out_effects; }
size_t CARenderUpdateGetPortalLayerCount(const CARenderUpdate *upd) { return upd ? upd->portal_count : 0; }
uint64_t CARenderUpdateGetPortalLayerAtIndex(const CARenderUpdate *upd, size_t index) { return (upd && index < upd->portal_count) ? upd->portal_layers[index] : 0; }

void CARenderUpdateFinish(CARenderUpdate *upd) {
    if (!upd) return;
    CARenderServerAdvanceFrameCounter(upd->display_id);
    free(upd);
}

struct CARenderOGLContext {
    uint64_t feature_flags;
    void *colorspace;
    int32_t dst_x;
    int32_t dst_y;
    uint32_t dst_tex;
    float edr_scale;
    uint32_t slice;
    bool rendering;
};

CARenderOGLContext *CARenderOGLNew_(uint32_t feature_flags) {
    CARenderOGLContext *c = (CARenderOGLContext *)calloc(1, sizeof(CARenderOGLContext));
    if (c) {
        c->feature_flags = feature_flags;
        c->edr_scale = 1.0f;
    }
    return c;
}

void CARenderOGLDestroy(CARenderOGLContext *ogl) { free(ogl); }

bool CARenderOGLBeginRendering(CARenderOGLContext *ogl, CARenderUpdate *upd) {
    (void)upd;
    if (!ogl) return false;
    ogl->rendering = true;
    return true;
}

void CARenderOGLEndRendering(CARenderOGLContext *ogl) { if (ogl) ogl->rendering = false; }
void CARenderOGLFlush(CARenderOGLContext *ogl) { (void)ogl; }
void CARenderOGLWarmup(CARenderOGLContext *ogl) { (void)ogl; }
uint64_t CARenderOGLGetFeatureFlags(const CARenderOGLContext *ogl) { return ogl ? ogl->feature_flags : 0; }
void CARenderOGLSetFeatureFlags(CARenderOGLContext *ogl, uint64_t flags) { if (ogl) ogl->feature_flags = flags; }
void CARenderOGLSetColorSpace(CARenderOGLContext *ogl, void *colorspace) { if (ogl) ogl->colorspace = colorspace; }
void CARenderOGLSetDestinationOffset(CARenderOGLContext *ogl, int32_t x, int32_t y) { if (ogl) { ogl->dst_x = x; ogl->dst_y = y; } }
void CARenderOGLSetDestinationTexture(CARenderOGLContext *ogl, uint32_t tex_id) { if (ogl) ogl->dst_tex = tex_id; }
void CARenderOGLSetEDRScalingFactor(CARenderOGLContext *ogl, float scale) { if (ogl) ogl->edr_scale = scale; }
void CARenderOGLSetSlice(CARenderOGLContext *ogl, uint32_t slice) { if (ogl) ogl->slice = slice; }
void CARenderOGLRenderSeparatedWithOptions(CARenderOGLContext *ogl, CARenderUpdate *upd, uint32_t opts) { (void)ogl; (void)upd; (void)opts; }
void CARenderMTLSetDestinationTextures(void *mtl_ctx, void *color_tex, void *depth_tex) { (void)mtl_ctx; (void)color_tex; (void)depth_tex; }

void CARenderHitTestTreeDestroy(CARenderHitTestTree *tree) { free(tree); }
void CARenderHitTestTreeFetchRemoteEffectsInHierarchy(CARenderHitTestTree *tree, void *out_effects) { (void)tree; (void)out_effects; }

bool CARenderHitTestTreeGetLayerGeometryParams(const CARenderHitTestTree *tree, uint64_t layer_id, QCRect *out_bounds) {
    if (!tree || layer_id == 0) return false;
    if (out_bounds) *out_bounds = tree->root_bounds;
    return true;
}

bool CARenderHitTestTreeGetLayerGeometryProperties(const CARenderHitTestTree *tree, uint64_t layer_id, uint32_t *out_props) {
    if (!tree || layer_id == 0) return false;
    if (out_props) *out_props = 1U;
    return true;
}

uint64_t CARenderHitTestTreeGetLayerSeparatedAncestorId(const CARenderHitTestTree *tree, uint64_t layer_id) {
    return (tree && layer_id != 0) ? tree->root_layer_id : 0ULL;
}

uint64_t CARenderHitTestTreeSeparatedHitTest(const CARenderHitTestTree *tree, double x, double y) {
    if (!tree) return 0ULL;
    const QCRect *b = &tree->root_bounds;
    if (x >= b->origin.x && x <= b->origin.x + b->size.width &&
        y >= b->origin.y && y <= b->origin.y + b->size.height) {
        return tree->root_layer_id;
    }
    return 0ULL;
}

size_t CARenderHitTestTreeSeparatedBatchHitTest(const CARenderHitTestTree *tree, const QCPoint *pts, uint64_t *out_ids, size_t count) {
    if (!tree || !pts || !out_ids) return 0;
    size_t hits = 0;
    for (size_t i = 0; i < count; ++i) {
        out_ids[i] = CARenderHitTestTreeSeparatedHitTest(tree, pts[i].x, pts[i].y);
        if (out_ids[i] != 0) hits++;
    }
    return hits;
}

/* ============================================================================
 * 7. CARenderNotification Observer Registry & Misc Runtime Helpers
 * ============================================================================ */

#define QC_MAX_OBSERVERS 128

typedef struct QCNotificationObserver {
    bool active;
    char name[64];
    void *object;
    CARenderNotificationCallback cb;
    void *user_info;
} QCNotificationObserver;

static pthread_mutex_t g_obs_mutex = PTHREAD_MUTEX_INITIALIZER;
static QCNotificationObserver g_observers[QC_MAX_OBSERVERS];

void CARenderNotificationAddObserver(const char *name, void *object, CARenderNotificationCallback cb, void *user_info) {
    if (!name || !cb) return;
    pthread_mutex_lock(&g_obs_mutex);
    for (size_t i = 0; i < QC_MAX_OBSERVERS; ++i) {
        if (!g_observers[i].active) {
            g_observers[i].active = true;
            snprintf(g_observers[i].name, sizeof(g_observers[i].name), "%s", name);
            g_observers[i].object = object;
            g_observers[i].cb = cb;
            g_observers[i].user_info = user_info;
            break;
        }
    }
    pthread_mutex_unlock(&g_obs_mutex);
}

void CARenderNotificationRemoveObserver(const char *name, void *object, CARenderNotificationCallback cb, void *user_info) {
    pthread_mutex_lock(&g_obs_mutex);
    for (size_t i = 0; i < QC_MAX_OBSERVERS; ++i) {
        if (g_observers[i].active &&
            (!name || strcmp(g_observers[i].name, name) == 0) &&
            g_observers[i].object == object &&
            (!cb || g_observers[i].cb == cb) &&
            g_observers[i].user_info == user_info) {
            memset(&g_observers[i], 0, sizeof(g_observers[i]));
        }
    }
    pthread_mutex_unlock(&g_obs_mutex);
}

void CARenderNotificationRemoveEveryObserver(void *user_info) {
    pthread_mutex_lock(&g_obs_mutex);
    for (size_t i = 0; i < QC_MAX_OBSERVERS; ++i) {
        if (g_observers[i].active && g_observers[i].user_info == user_info) {
            memset(&g_observers[i], 0, sizeof(g_observers[i]));
        }
    }
    pthread_mutex_unlock(&g_obs_mutex);
}

void CARenderNotificationPost(const char *name, void *object) {
    if (!name) return;
    QCNotificationObserver snapshot[QC_MAX_OBSERVERS];
    size_t n = 0;
    pthread_mutex_lock(&g_obs_mutex);
    for (size_t i = 0; i < QC_MAX_OBSERVERS; ++i) {
        if (g_observers[i].active &&
            strcmp(g_observers[i].name, name) == 0 &&
            (g_observers[i].object == NULL || g_observers[i].object == object)) {
            snapshot[n++] = g_observers[i];
        }
    }
    pthread_mutex_unlock(&g_obs_mutex);
    for (size_t i = 0; i < n; ++i) {
        snapshot[i].cb(name, object, snapshot[i].user_info);
    }
}

static pthread_mutex_t g_fence_batch_mutex = PTHREAD_MUTEX_INITIALIZER;

void CAFenceBatchWaitLockAcquire(void) { pthread_mutex_lock(&g_fence_batch_mutex); }
void CAFenceBatchWaitLockRelease(void) { pthread_mutex_unlock(&g_fence_batch_mutex); }

void *CAIOSurfaceCreate(uint32_t width, uint32_t height, uint32_t pixel_format) {
    CABackingStore *bs = CABackingStoreCreate();
    if (bs && !CABackingStoreBeginUpdateWithFormat(bs, width ? width : 1, height ? height : 1, pixel_format, 0)) {
        CABackingStoreDestroy(bs);
        return NULL;
    }
    if (bs) CABackingStoreEndUpdate(bs);
    return bs;
}

void *CAIOSurfaceCreateDefault(uint32_t width, uint32_t height) {
    return CAIOSurfaceCreate(width, height, 0x42475241U);
}

uint32_t CAGetRuntimeSeparatedVersion(void) { return 1U; }
void *CALayerGetDelegate(void *layer) { (void)layer; return NULL; }
uint64_t CALayerGetRenderId(void *layer) { return (uint64_t)(uintptr_t)layer; }
void *CALayerGetSuperlayer(void *layer) { (void)layer; return NULL; }
void CALayerRegisterSeparatedCallbacks(void *callbacks_dict) { (void)callbacks_dict; }

static atomic_uint_fast64_t g_trace_id = 1;
void CAPrepareTrace(void) {}
uint64_t CATraceAddTrace(const char *name) { (void)name; return atomic_fetch_add(&g_trace_id, 1); }
void CATraceRemoveTrace(uint64_t trace_id) { (void)trace_id; }
void CATraceDiscoverLateLayer(void *layer) { (void)layer; }

const char *CASeparatedOptionMetadataGetName(uint32_t option_id) {
    switch (option_id) {
    case 0: return "markerId";
    case 1: return "separatedShadow";
    default: return "unknownSeparatedOption";
    }
}

double CASeparatedOptionMetadataGetDefaultValue(uint32_t option_id) {
    (void)option_id;
    return 0.0;
}

void CASeparatedProxySetValidID(void *proxy, uint64_t valid_id) { (void)proxy; (void)valid_id; }
bool CASupportsFeature(uint32_t feature_id) { return feature_id <= 16U; }
bool CASupportsFullyOpaqueIgnoringEscapement(void) { return true; }

void CARenderSetRemoteEffectChangedBlock(void *block) { (void)block; }
void CARenderSetRemoteEffectTickedBlock(void *block) { (void)block; }
void CARenderSetSeparatedLayerBlock(void *block) { (void)block; }
void CARenderSetSeparatedLayerCulledBlock(void *block) { (void)block; }
void CARenderSetSeparatedLayerUnchangedBlock(void *block) { (void)block; }
void CARenderSetSeparatedOptionsDefaults(void *defaults) { (void)defaults; }

/* ============================================================================
 * Phase 2 Extension: Public CoreAnimation Media Clock, CATransform3D Value API,
 * Affine Transform Bridge, and Standard CoreAnimation Constants
 * ============================================================================ */

const CATransform3D CATransform3DIdentity = {
    1.0, 0.0, 0.0, 0.0,
    0.0, 1.0, 0.0, 0.0,
    0.0, 0.0, 1.0, 0.0,
    0.0, 0.0, 0.0, 1.0
};

double CACurrentMediaTime(void) {
    return (double)qc_monotonic_ns() * 1e-9;
}

bool CATransform3DEqualToTransform(CATransform3D a, CATransform3D b) {
    const double *x = &a.m11;
    const double *y = &b.m11;
    for (int i = 0; i < 16; ++i) {
        if (fabs(x[i] - y[i]) > 1e-12) return false;
    }
    return true;
}

bool CATransform3DIsIdentity(CATransform3D t) {
    return CATransform3DEqualToTransform(t, CATransform3DIdentity);
}

CATransform3D CATransform3DMakeTranslation(double tx, double ty, double tz) {
    CATransform3D out;
    CATransform3DMakeTranslation_(&out, tx, ty, tz);
    return out;
}

CATransform3D CATransform3DMakeScale(double sx, double sy, double sz) {
    CATransform3D out = CATransform3DIdentity;
    out.m11 = sx;
    out.m22 = sy;
    out.m33 = sz;
    return out;
}

CATransform3D CATransform3DMakeRotation(double angle, double x, double y, double z) {
    CATransform3D out;
    CATransform3DRotate_(&out, &CATransform3DIdentity, angle, x, y, z);
    return out;
}

CATransform3D CATransform3DTranslate(CATransform3D t, double tx, double ty, double tz) {
    CATransform3D out;
    CATransform3DTranslate_(&out, &t, tx, ty, tz);
    return out;
}

CATransform3D CATransform3DScale(CATransform3D t, double sx, double sy, double sz) {
    CATransform3D out;
    CATransform3DScale_(&out, &t, sx, sy, sz);
    return out;
}

CATransform3D CATransform3DRotate(CATransform3D t, double angle, double x, double y, double z) {
    CATransform3D out;
    CATransform3DRotate_(&out, &t, angle, x, y, z);
    return out;
}

CATransform3D CATransform3DConcat(CATransform3D a, CATransform3D b) {
    CATransform3D out;
    CATransform3DConcat_(&out, &a, &b);
    return out;
}

CATransform3D CATransform3DInvert(CATransform3D t) {
    const double *m = &t.m11;
    double inv[16];
    inv[0]  =  m[5]*m[10]*m[15] - m[5]*m[11]*m[14] - m[9]*m[6]*m[15] + m[9]*m[7]*m[14] + m[13]*m[6]*m[11] - m[13]*m[7]*m[10];
    inv[4]  = -m[4]*m[10]*m[15] + m[4]*m[11]*m[14] + m[8]*m[6]*m[15] - m[8]*m[7]*m[14] - m[12]*m[6]*m[11] + m[12]*m[7]*m[10];
    inv[8]  =  m[4]*m[9]*m[15]  - m[4]*m[11]*m[13] - m[8]*m[5]*m[15] + m[8]*m[7]*m[13] + m[12]*m[5]*m[11] - m[12]*m[7]*m[9];
    inv[12] = -m[4]*m[9]*m[14]  + m[4]*m[10]*m[13] + m[8]*m[5]*m[14] - m[8]*m[6]*m[13] - m[12]*m[5]*m[10] + m[12]*m[6]*m[9];

    inv[1]  = -m[1]*m[10]*m[15] + m[1]*m[11]*m[14] + m[9]*m[2]*m[15] - m[9]*m[3]*m[14] - m[13]*m[2]*m[11] + m[13]*m[3]*m[10];
    inv[5]  =  m[0]*m[10]*m[15] - m[0]*m[11]*m[14] - m[8]*m[2]*m[15] + m[8]*m[3]*m[14] + m[12]*m[2]*m[11] - m[12]*m[3]*m[10];
    inv[9]  = -m[0]*m[9]*m[15]  + m[0]*m[11]*m[13] - m[8]*m[1]*m[15] + m[8]*m[3]*m[13] - m[12]*m[1]*m[11] + m[12]*m[3]*m[9];
    inv[13] =  m[0]*m[9]*m[14]  - m[0]*m[10]*m[13] - m[8]*m[1]*m[14] + m[8]*m[2]*m[13] + m[12]*m[1]*m[10] - m[12]*m[2]*m[9];

    inv[2]  =  m[1]*m[6]*m[15]  - m[1]*m[7]*m[14]  - m[5]*m[2]*m[15] + m[5]*m[3]*m[14] + m[13]*m[2]*m[7]  - m[13]*m[3]*m[6];
    inv[6]  = -m[0]*m[6]*m[15]  + m[0]*m[7]*m[14]  + m[4]*m[2]*m[15] - m[4]*m[3]*m[14] - m[12]*m[2]*m[7]  + m[12]*m[3]*m[6];
    inv[10] =  m[0]*m[5]*m[15]  - m[0]*m[7]*m[13]  - m[4]*m[1]*m[15] + m[4]*m[3]*m[13] + m[12]*m[1]*m[7]  - m[12]*m[3]*m[5];
    inv[14] = -m[0]*m[5]*m[14]  + m[0]*m[6]*m[13]  + m[4]*m[1]*m[14] - m[4]*m[2]*m[13] - m[12]*m[1]*m[6]  + m[12]*m[2]*m[5];

    inv[3]  = -m[1]*m[6]*m[11]  + m[1]*m[7]*m[10]  + m[5]*m[2]*m[11] - m[5]*m[3]*m[10] - m[9]*m[2]*m[7]   + m[9]*m[3]*m[6];
    inv[7]  =  m[0]*m[6]*m[11]  - m[0]*m[7]*m[10]  - m[4]*m[2]*m[11] + m[4]*m[3]*m[10] + m[8]*m[2]*m[7]   - m[8]*m[3]*m[6];
    inv[11] = -m[0]*m[5]*m[11]  + m[0]*m[7]*m[9]   + m[4]*m[1]*m[11] - m[4]*m[3]*m[9]  - m[8]*m[1]*m[7]   + m[8]*m[3]*m[5];
    inv[15] =  m[0]*m[5]*m[10]  - m[0]*m[6]*m[9]   - m[4]*m[1]*m[10] + m[4]*m[2]*m[9]  + m[8]*m[1]*m[6]   - m[8]*m[2]*m[5];

    double det = m[0] * inv[0] + m[1] * inv[4] + m[2] * inv[8] + m[3] * inv[12];
    if (fabs(det) < 1e-15) {
        return t;
    }
    CATransform3D r;
    double *R = &r.m11;
    double invDet = 1.0 / det;
    for (int i = 0; i < 16; ++i) {
        R[i] = inv[i] * invDet;
    }
    return r;
}

CATransform3D CATransform3DMakeAffineTransform(QCAffineTransform m) {
    CATransform3D t = CATransform3DIdentity;
    t.m11 = m.a;  t.m12 = m.b;
    t.m21 = m.c;  t.m22 = m.d;
    t.m41 = m.tx; t.m42 = m.ty;
    return t;
}

bool CATransform3DIsAffine(CATransform3D t) {
    return fabs(t.m13) < 1e-12 && fabs(t.m14) < 1e-12 &&
           fabs(t.m23) < 1e-12 && fabs(t.m24) < 1e-12 &&
           fabs(t.m31) < 1e-12 && fabs(t.m32) < 1e-12 &&
           fabs(t.m33 - 1.0) < 1e-12 && fabs(t.m34) < 1e-12 &&
           fabs(t.m43) < 1e-12 && fabs(t.m44 - 1.0) < 1e-12;
}

QCAffineTransform CATransform3DGetAffineTransform(CATransform3D t) {
    QCAffineTransform m = { t.m11, t.m12, t.m21, t.m22, t.m41, t.m42 };
    return m;
}

const char * const kCAAlignmentNatural = "natural";
const char * const kCAAlignmentLeft = "left";
const char * const kCAAlignmentRight = "right";
const char * const kCAAlignmentCenter = "center";
const char * const kCAAlignmentJustified = "justified";
const char * const kCATruncationNone = "none";
const char * const kCATruncationStart = "start";
const char * const kCATruncationEnd = "end";
const char * const kCATruncationMiddle = "middle";

const char * const kCAAnimationLinear = "linear";
const char * const kCAAnimationDiscrete = "discrete";
const char * const kCAAnimationPaced = "paced";
const char * const kCAAnimationCubic = "cubic";
const char * const kCAAnimationCubicPaced = "cubicPaced";
const char * const kCAAnimationRotateAuto = "auto";
const char * const kCAAnimationRotateAutoReverse = "autoReverse";

const char * const kCAFillModeForwards = "forwards";
const char * const kCAFillModeBackwards = "backwards";
const char * const kCAFillModeBoth = "both";
const char * const kCAFillModeRemoved = "removed";

const char * const kCAFillRuleNonZero = "non-zero";
const char * const kCAFillRuleEvenOdd = "even-odd";
const char * const kCALineCapButt = "butt";
const char * const kCALineCapRound = "round";
const char * const kCALineCapSquare = "square";
const char * const kCALineJoinMiter = "miter";
const char * const kCALineJoinRound = "round";
const char * const kCALineJoinBevel = "bevel";

const char * const kCAFilterNearest = "nearest";
const char * const kCAFilterLinear = "linear";
const char * const kCAFilterTrilinear = "trilinear";
const char * const kCAFilterColorBrightness = "colorBrightness";
const char * const kCAFilterColorHueRotate = "colorHueRotate";
const char * const kCAFilterColorMatrix = "colorMatrix";
const char * const kCAFilterMultiplyBlendMode = "multiplyBlendMode";

const char * const kCAGradientLayerAxial = "axial";
const char * const kCAGradientLayerRadial = "radial";
const char * const kCAGradientLayerConic = "conic";

const char * const kCAGravityCenter = "center";
const char * const kCAGravityTop = "top";
const char * const kCAGravityBottom = "bottom";
const char * const kCAGravityLeft = "left";
const char * const kCAGravityRight = "right";
const char * const kCAGravityTopLeft = "topLeft";
const char * const kCAGravityTopRight = "topRight";
const char * const kCAGravityBottomLeft = "bottomLeft";
const char * const kCAGravityBottomRight = "bottomRight";
const char * const kCAGravityResize = "resize";
const char * const kCAGravityResizeAspect = "resizeAspect";
const char * const kCAGravityResizeAspectFill = "resizeAspectFill";

const char * const kCAMediaTimingFunctionLinear = "linear";
const char * const kCAMediaTimingFunctionEaseIn = "easeIn";
const char * const kCAMediaTimingFunctionEaseOut = "easeOut";
const char * const kCAMediaTimingFunctionEaseInEaseOut = "easeInEaseOut";
const char * const kCAMediaTimingFunctionDefault = "default";

const char * const kCARendererColorSpace = "colorSpace";
const char * const kCATransactionAnimationDuration = "animationDuration";
const char * const kCATransactionDisableActions = "disableActions";
const char * const kCATransactionAnimationTimingFunction = "animationTimingFunction";
const char * const kCATransactionCompletionBlock = "completionBlock";

const char * const kCATransitionFade = "fade";
const char * const kCATransitionMoveIn = "moveIn";
const char * const kCATransitionPush = "push";
const char * const kCATransitionReveal = "reveal";
const char * const kCATransitionFromRight = "fromRight";
const char * const kCATransitionFromLeft = "fromLeft";
const char * const kCATransitionFromTop = "fromTop";
const char * const kCATransitionFromBottom = "fromBottom";

const char * const kCAScrollNone = "none";
const char * const kCAScrollVertically = "vertically";
const char * const kCAScrollHorizontally = "horizontally";
const char * const kCAScrollBoth = "both";

const char * const kCAValueFunctionTranslate = "translate";
const char * const kCAValueFunctionTranslateX = "translateX";
const char * const kCAValueFunctionTranslateY = "translateY";
const char * const kCAValueFunctionTranslateZ = "translateZ";
const char * const kCAValueFunctionScale = "scale";
const char * const kCAValueFunctionScaleX = "scaleX";
const char * const kCAValueFunctionScaleY = "scaleY";
const char * const kCAValueFunctionScaleZ = "scaleZ";
const char * const kCAValueFunctionRotateX = "rotateX";
const char * const kCAValueFunctionRotateY = "rotateY";
const char * const kCAValueFunctionRotateZ = "rotateZ";

const char * const kCAEmitterLayerPoint = "point";
const char * const kCAEmitterLayerLine = "line";
const char * const kCAEmitterLayerRectangle = "rectangle";
const char * const kCAEmitterLayerAdditive = "additive";
const char * const kCAEmitterLayerUnordered = "unordered";
