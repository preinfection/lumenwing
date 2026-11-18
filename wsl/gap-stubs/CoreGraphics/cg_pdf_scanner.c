#include "cg_internal.h"
#include <ctype.h>

/* ============================================================================
 * 1. TypeIDs & Lab / CalibratedGray / CalibratedRGB / DeviceN ColorSpaces
 * ============================================================================ */

CFTypeID CGColorSpaceGetTypeID(void) {
    cg_stub_log("CGColorSpaceGetTypeID", "");
    return (CFTypeID)0x43474353ULL; /* 'CGCS' */
}
CG_EXPORT(CGColorSpaceGetTypeID);

CFTypeID CGContextGetTypeID(void) {
    cg_stub_log("CGContextGetTypeID", "");
    return (CFTypeID)0x43474358ULL; /* 'CGCX' */
}
CG_EXPORT(CGContextGetTypeID);

CFTypeID CGDataConsumerGetTypeID(void) {
    cg_stub_log("CGDataConsumerGetTypeID", "");
    return (CFTypeID)0x43474443ULL; /* 'CGDC' */
}
CG_EXPORT(CGDataConsumerGetTypeID);

bool CGColorSpaceSupportsHighDynamicRange(CGColorSpaceRef space) {
    cg_stub_log("CGColorSpaceSupportsHighDynamicRange", "space=%p", (void *)space);
    CGColorSpaceImpl *cs = cg_colorspace_get_or_wrap(space);
    return cs ? (cs->is_hdr || cs->is_extended) : false;
}
CG_EXPORT(CGColorSpaceSupportsHighDynamicRange);

CGColorSpaceRef CGColorSpaceCreateLab(
    const CGFloat whitePoint[3], const CGFloat blackPoint[3], const CGFloat range[4])
{
    (void)blackPoint; (void)range;
    cg_stub_log("CGColorSpaceCreateLab", "wp=%p", (const void *)whitePoint);
    if (!whitePoint) return NULL;
    CGColorSpaceImpl *cs = (CGColorSpaceImpl *)CGAdditionsColorSpaceCreateNamed("kCGColorSpaceGenericLab");
    if (!cs) return NULL;
    cs->model = kCGColorSpaceModelLab;
    cs->num_components = 3;
    snprintf(cs->family, sizeof(cs->family), "Lab");
    return (CGColorSpaceRef)cs;
}
CG_EXPORT(CGColorSpaceCreateLab);

CGColorSpaceRef CGColorSpaceCreateCalibratedGray(
    const CGFloat whitePoint[3], const CGFloat blackPoint[3], CGFloat gamma)
{
    (void)blackPoint;
    cg_stub_log("CGColorSpaceCreateCalibratedGray", "gamma=%g", gamma);
    if (!whitePoint || gamma <= 0.0) return NULL;
    CGColorSpaceImpl *cs = (CGColorSpaceImpl *)CGAdditionsColorSpaceCreateNamed("CalibratedGray");
    if (!cs) return NULL;
    cs->model = kCGColorSpaceModelMonochrome;
    cs->num_components = 1;
    cs->gamma = (float)gamma;
    cs->is_linear = fabs(gamma - 1.0) < 1e-4;
    snprintf(cs->family, sizeof(cs->family), "Gray");
    return (CGColorSpaceRef)cs;
}
CG_EXPORT(CGColorSpaceCreateCalibratedGray);

CGColorSpaceRef CGColorSpaceCreateCalibratedRGB(
    const CGFloat whitePoint[3], const CGFloat blackPoint[3],
    const CGFloat gamma[3], const CGFloat matrix[9])
{
    (void)blackPoint; (void)matrix;
    cg_stub_log("CGColorSpaceCreateCalibratedRGB", "wp=%p", (const void *)whitePoint);
    if (!whitePoint) return NULL;
    CGColorSpaceImpl *cs = (CGColorSpaceImpl *)CGAdditionsColorSpaceCreateNamed("CalibratedRGB");
    if (!cs) return NULL;
    cs->model = kCGColorSpaceModelRGB;
    cs->num_components = 3;
    cs->gamma = gamma ? (float)((gamma[0] + gamma[1] + gamma[2]) / 3.0) : 2.2f;
    cs->is_linear = fabs(cs->gamma - 1.0f) < 1e-4f;
    snprintf(cs->family, sizeof(cs->family), "sRGB");
    return (CGColorSpaceRef)cs;
}
CG_EXPORT(CGColorSpaceCreateCalibratedRGB);

CGColorSpaceRef CGColorSpaceCreateDeviceN(
    size_t numComponents, CGColorSpaceRef alternate, void *tintTransform)
{
    (void)tintTransform;
    cg_stub_log("CGColorSpaceCreateDeviceN", "n=%zu alt=%p", numComponents, (void *)alternate);
    if (numComponents == 0 || numComponents > 7) return NULL;
    CGColorSpaceImpl *cs = (CGColorSpaceImpl *)CGAdditionsColorSpaceCreateNamed("DeviceN");
    if (!cs) return NULL;
    cs->model = kCGColorSpaceModelDeviceN;
    cs->num_components = numComponents;
    snprintf(cs->family, sizeof(cs->family), "DeviceN");
    if (alternate) {
        cs->alt_space = (CGColorSpaceRef)cg_obj_retain(alternate);
        cs->base_space = (CGColorSpaceRef)cg_obj_retain(alternate);
    }
    return (CGColorSpaceRef)cs;
}
CG_EXPORT(CGColorSpaceCreateDeviceN);

/* ============================================================================
 * 2. CGPDFOperatorTable, CGPDFContentStream & RPN Stack-Based CGPDFScanner
 * ============================================================================ */

typedef struct CGPDFOpEntry {
    char                  name[32];
    CGPDFOperatorCallback cb;
    bool                  used;
} CGPDFOpEntry;

typedef struct CGPDFOperatorTableImpl {
    CGObjectHeader hdr;
    CGPDFOpEntry   ops[64];
} CGPDFOperatorTableImpl;

typedef struct CGPDFContentStreamImpl {
    CGObjectHeader        hdr;
    CGPDFPageRef          page;
    CGPDFStreamRef        stream;
    CGPDFContentStreamRef parent;
    char                 *commands;
} CGPDFContentStreamImpl;

typedef enum CGPDFTokKind {
    CG_PDF_TOK_OBJ = 0,
    CG_PDF_TOK_BOOL,
    CG_PDF_TOK_INT,
    CG_PDF_TOK_REAL,
    CG_PDF_TOK_NAME,
    CG_PDF_TOK_STRING,
    CG_PDF_TOK_ARRAY,
    CG_PDF_TOK_DICT,
    CG_PDF_TOK_STREAM
} CGPDFTokKind;

typedef struct CGPDFStackVal {
    CGPDFTokKind kind;
    CGPDFBoolean bval;
    CGPDFInteger ival;
    CGPDFReal    rval;
    char         sval[64];
    void        *ptr;
} CGPDFStackVal;

typedef struct CGPDFScannerImpl {
    CGObjectHeader        hdr;
    CGPDFContentStreamRef cs;
    CGPDFOperatorTableRef table;
    void                 *user_info;
    CGPDFStackVal         stack[64];
    size_t                sp;
    CGPDFStackVal         last_popped;
} CGPDFScannerImpl;

static void cg_pdf_cs_dtor(void *p) {
    CGPDFContentStreamImpl *cs = (CGPDFContentStreamImpl *)p;
    free(cs->commands);
    if (cs->page) cg_obj_release(cs->page);
    if (cs->parent) cg_obj_release(cs->parent);
}

static void cg_pdf_scanner_dtor(void *p) {
    CGPDFScannerImpl *sc = (CGPDFScannerImpl *)p;
    if (sc->cs) cg_obj_release(sc->cs);
    if (sc->table) cg_obj_release(sc->table);
}

CGPDFOperatorTableRef CGPDFOperatorTableCreate(void) {
    cg_stub_log("CGPDFOperatorTableCreate", "");
    return (CGPDFOperatorTableRef)cg_obj_alloc(
        sizeof(CGPDFOperatorTableImpl), CG_OBJ_PDF_OP_TABLE, NULL);
}
CG_EXPORT(CGPDFOperatorTableCreate);

CGPDFOperatorTableRef CGPDFOperatorTableRetain(CGPDFOperatorTableRef table) {
    cg_stub_log("CGPDFOperatorTableRetain", "table=%p", (void *)table);
    return (CGPDFOperatorTableRef)cg_obj_retain(table);
}
CG_EXPORT(CGPDFOperatorTableRetain);

void CGPDFOperatorTableRelease(CGPDFOperatorTableRef table) {
    cg_stub_log("CGPDFOperatorTableRelease", "table=%p", (void *)table);
    cg_obj_release(table);
}
CG_EXPORT(CGPDFOperatorTableRelease);

void CGPDFOperatorTableSetCallback(
    CGPDFOperatorTableRef table, const char *name, CGPDFOperatorCallback callback)
{
    cg_stub_log("CGPDFOperatorTableSetCallback", "table=%p op=%s",
                (void *)table, name ? name : "(null)");
    if (!cg_obj_is_kind(table, CG_OBJ_PDF_OP_TABLE) || !name || !name[0]) return;
    CGPDFOperatorTableImpl *t = (CGPDFOperatorTableImpl *)table;
    for (size_t i = 0; i < 64; ++i) {
        if (t->ops[i].used && strcmp(t->ops[i].name, name) == 0) {
            t->ops[i].cb = callback;
            return;
        }
    }
    for (size_t i = 0; i < 64; ++i) {
        if (!t->ops[i].used) {
            t->ops[i].used = true;
            snprintf(t->ops[i].name, sizeof(t->ops[i].name), "%s", name);
            t->ops[i].cb = callback;
            return;
        }
    }
}
CG_EXPORT(CGPDFOperatorTableSetCallback);

CGPDFContentStreamRef CGAdditionsPDFContentStreamCreateWithCommands(const char *commands) {
    CGPDFContentStreamImpl *cs = (CGPDFContentStreamImpl *)cg_obj_alloc(
        sizeof(CGPDFContentStreamImpl), CG_OBJ_PDF_CONTENT_STREAM, cg_pdf_cs_dtor);
    if (!cs) return NULL;
    cs->commands = strdup(commands ? commands : "");
    return (CGPDFContentStreamRef)cs;
}

CGPDFContentStreamRef CGPDFContentStreamCreateWithPage(CGPDFPageRef page) {
    cg_stub_log("CGPDFContentStreamCreateWithPage", "page=%p", (void *)page);
    CGPDFContentStreamImpl *cs = (CGPDFContentStreamImpl *)
        CGAdditionsPDFContentStreamCreateWithCommands("q 1 0 0 1 0 0 cm Q");
    if (cs && page) cs->page = (CGPDFPageRef)cg_obj_retain(page);
    return (CGPDFContentStreamRef)cs;
}
CG_EXPORT(CGPDFContentStreamCreateWithPage);

CGPDFContentStreamRef CGPDFContentStreamCreateWithStream(
    CGPDFStreamRef stream, CGPDFDictionaryRef streamResources, CGPDFContentStreamRef parent)
{
    (void)streamResources;
    cg_stub_log("CGPDFContentStreamCreateWithStream", "stream=%p parent=%p",
                (void *)stream, (void *)parent);
    CGPDFContentStreamImpl *cs = (CGPDFContentStreamImpl *)
        CGAdditionsPDFContentStreamCreateWithCommands("");
    if (cs) {
        cs->stream = stream;
        if (parent) cs->parent = (CGPDFContentStreamRef)cg_obj_retain(parent);
    }
    return (CGPDFContentStreamRef)cs;
}
CG_EXPORT(CGPDFContentStreamCreateWithStream);

CGPDFContentStreamRef CGPDFContentStreamRetain(CGPDFContentStreamRef cs) {
    cg_stub_log("CGPDFContentStreamRetain", "cs=%p", (void *)cs);
    return (CGPDFContentStreamRef)cg_obj_retain(cs);
}
CG_EXPORT(CGPDFContentStreamRetain);

void CGPDFContentStreamRelease(CGPDFContentStreamRef cs) {
    cg_stub_log("CGPDFContentStreamRelease", "cs=%p", (void *)cs);
    cg_obj_release(cs);
}
CG_EXPORT(CGPDFContentStreamRelease);

CFArrayRef CGPDFContentStreamGetStreams(CGPDFContentStreamRef cs) {
    cg_stub_log("CGPDFContentStreamGetStreams", "cs=%p", (void *)cs);
    if (!cs) return NULL;
    const void *arr[1] = { cs };
    return cg_bridge_array_create(arr, 1);
}
CG_EXPORT(CGPDFContentStreamGetStreams);

CGPDFObjectRef CGPDFContentStreamGetResource(
    CGPDFContentStreamRef cs, const char *category, const char *name)
{
    cg_stub_log("CGPDFContentStreamGetResource", "cs=%p cat=%s name=%s",
                (void *)cs, category ? category : "?", name ? name : "?");
    return NULL;
}
CG_EXPORT(CGPDFContentStreamGetResource);

CGPDFScannerRef CGPDFScannerCreate(
    CGPDFContentStreamRef cs, CGPDFOperatorTableRef table, void *info)
{
    cg_stub_log("CGPDFScannerCreate", "cs=%p table=%p info=%p",
                (void *)cs, (void *)table, info);
    if (!cs) return NULL;
    CGPDFScannerImpl *sc = (CGPDFScannerImpl *)cg_obj_alloc(
        sizeof(CGPDFScannerImpl), CG_OBJ_PDF_SCANNER, cg_pdf_scanner_dtor);
    if (!sc) return NULL;
    sc->cs = (CGPDFContentStreamRef)cg_obj_retain(cs);
    sc->table = table ? (CGPDFOperatorTableRef)cg_obj_retain(table) : NULL;
    sc->user_info = info;
    return (CGPDFScannerRef)sc;
}
CG_EXPORT(CGPDFScannerCreate);

CGPDFScannerRef CGPDFScannerRetain(CGPDFScannerRef scanner) {
    cg_stub_log("CGPDFScannerRetain", "scanner=%p", (void *)scanner);
    return (CGPDFScannerRef)cg_obj_retain(scanner);
}
CG_EXPORT(CGPDFScannerRetain);

void CGPDFScannerRelease(CGPDFScannerRef scanner) {
    cg_stub_log("CGPDFScannerRelease", "scanner=%p", (void *)scanner);
    cg_obj_release(scanner);
}
CG_EXPORT(CGPDFScannerRelease);

CGPDFContentStreamRef CGPDFScannerGetContentStream(CGPDFScannerRef scanner) {
    cg_stub_log("CGPDFScannerGetContentStream", "scanner=%p", (void *)scanner);
    if (cg_obj_is_kind(scanner, CG_OBJ_PDF_SCANNER)) {
        return ((const CGPDFScannerImpl *)scanner)->cs;
    }
    return NULL;
}
CG_EXPORT(CGPDFScannerGetContentStream);

static void cg_pdf_push(CGPDFScannerImpl *sc, CGPDFStackVal v) {
    if (sc->sp < 64) {
        sc->stack[sc->sp++] = v;
    }
}

static CGPDFOperatorCallback cg_pdf_lookup_op(const CGPDFOperatorTableImpl *t, const char *op) {
    if (!t) return NULL;
    for (size_t i = 0; i < 64; ++i) {
        if (t->ops[i].used && strcmp(t->ops[i].name, op) == 0) {
            return t->ops[i].cb;
        }
    }
    return NULL;
}

bool CGPDFScannerScan(CGPDFScannerRef scanner) {
    cg_stub_log("CGPDFScannerScan", "scanner=%p", (void *)scanner);
    if (!cg_obj_is_kind(scanner, CG_OBJ_PDF_SCANNER)) return false;
    CGPDFScannerImpl *sc = (CGPDFScannerImpl *)scanner;
    if (!cg_obj_is_kind(sc->cs, CG_OBJ_PDF_CONTENT_STREAM)) return true;
    const CGPDFContentStreamImpl *cs = (const CGPDFContentStreamImpl *)sc->cs;
    const CGPDFOperatorTableImpl *tbl = cg_obj_is_kind(sc->table, CG_OBJ_PDF_OP_TABLE)
        ? (const CGPDFOperatorTableImpl *)sc->table
        : NULL;

    const char *p = cs->commands ? cs->commands : "";
    while (*p) {
        while (*p && isspace((unsigned char)*p)) p++;
        if (!*p) break;
        if (*p == '%') {
            while (*p && *p != '\n' && *p != '\r') p++;
            continue;
        }
        /* PDF Name: /Foo */
        if (*p == '/') {
            p++;
            CGPDFStackVal v;
            memset(&v, 0, sizeof(v));
            v.kind = CG_PDF_TOK_NAME;
            size_t n = 0;
            while (*p && !isspace((unsigned char)*p) && *p != '/' && *p != '(' && *p != '[') {
                if (n + 1 < sizeof(v.sval)) v.sval[n++] = *p;
                p++;
            }
            v.sval[n] = '\0';
            cg_pdf_push(sc, v);
            continue;
        }
        /* PDF Literal String: (Hello) */
        if (*p == '(') {
            p++;
            CGPDFStackVal v;
            memset(&v, 0, sizeof(v));
            v.kind = CG_PDF_TOK_STRING;
            size_t n = 0;
            int depth = 1;
            while (*p && depth > 0) {
                if (*p == '(') depth++;
                else if (*p == ')') {
                    depth--;
                    if (depth == 0) { p++; break; }
                }
                if (n + 1 < sizeof(v.sval)) v.sval[n++] = *p;
                p++;
            }
            v.sval[n] = '\0';
            v.ptr = v.sval;
            cg_pdf_push(sc, v);
            continue;
        }
        /* PDF Array: [ ... ] */
        if (*p == '[') {
            p++;
            while (*p && *p != ']') p++;
            if (*p == ']') p++;
            CGPDFStackVal v;
            memset(&v, 0, sizeof(v));
            v.kind = CG_PDF_TOK_ARRAY;
            v.ptr = (void *)0x1;
            cg_pdf_push(sc, v);
            continue;
        }
        /* Number (Integer or Real) */
        if (isdigit((unsigned char)*p) || ((*p == '-' || *p == '+' || *p == '.') &&
            (isdigit((unsigned char)p[1]) || p[1] == '.'))) {
            char *endp = NULL;
            double d = strtod(p, &endp);
            if (endp && endp > p) {
                bool is_real = false;
                for (const char *q = p; q < endp; ++q) {
                    if (*q == '.') { is_real = true; break; }
                }
                CGPDFStackVal v;
                memset(&v, 0, sizeof(v));
                v.kind = is_real ? CG_PDF_TOK_REAL : CG_PDF_TOK_INT;
                v.ival = (CGPDFInteger)d;
                v.rval = (CGPDFReal)d;
                cg_pdf_push(sc, v);
                p = endp;
                continue;
            }
        }
        /* Keyword or Operator */
        char tok[32] = { 0 };
        size_t n = 0;
        while (*p && !isspace((unsigned char)*p) && *p != '/' && *p != '(' && *p != '[') {
            if (n + 1 < sizeof(tok)) tok[n++] = *p;
            p++;
        }
        tok[n] = '\0';
        if (strcmp(tok, "true") == 0 || strcmp(tok, "false") == 0) {
            CGPDFStackVal v;
            memset(&v, 0, sizeof(v));
            v.kind = CG_PDF_TOK_BOOL;
            v.bval = (strcmp(tok, "true") == 0) ? 1 : 0;
            cg_pdf_push(sc, v);
        } else {
            CGPDFOperatorCallback cb = cg_pdf_lookup_op(tbl, tok);
            if (cb) {
                cb(scanner, sc->user_info);
            }
        }
    }
    return true;
}
CG_EXPORT(CGPDFScannerScan);

static bool cg_pdf_pop_raw(CGPDFScannerRef scanner, CGPDFStackVal *out) {
    if (!cg_obj_is_kind(scanner, CG_OBJ_PDF_SCANNER)) return false;
    CGPDFScannerImpl *sc = (CGPDFScannerImpl *)scanner;
    if (sc->sp == 0) return false;
    sc->last_popped = sc->stack[--sc->sp];
    if (out) *out = sc->last_popped;
    return true;
}

bool CGPDFScannerPopObject(CGPDFScannerRef scanner, CGPDFObjectRef *value) {
    cg_stub_log("CGPDFScannerPopObject", "scanner=%p", (void *)scanner);
    if (!cg_pdf_pop_raw(scanner, NULL)) return false;
    if (value) *value = (CGPDFObjectRef)&((CGPDFScannerImpl *)scanner)->last_popped;
    return true;
}
CG_EXPORT(CGPDFScannerPopObject);

bool CGPDFScannerPopBoolean(CGPDFScannerRef scanner, CGPDFBoolean *value) {
    cg_stub_log("CGPDFScannerPopBoolean", "scanner=%p", (void *)scanner);
    CGPDFStackVal v;
    if (!cg_pdf_pop_raw(scanner, &v) || v.kind != CG_PDF_TOK_BOOL) return false;
    if (value) *value = v.bval;
    return true;
}
CG_EXPORT(CGPDFScannerPopBoolean);

bool CGPDFScannerPopInteger(CGPDFScannerRef scanner, CGPDFInteger *value) {
    cg_stub_log("CGPDFScannerPopInteger", "scanner=%p", (void *)scanner);
    CGPDFStackVal v;
    if (!cg_pdf_pop_raw(scanner, &v) || v.kind != CG_PDF_TOK_INT) return false;
    if (value) *value = v.ival;
    return true;
}
CG_EXPORT(CGPDFScannerPopInteger);

bool CGPDFScannerPopNumber(CGPDFScannerRef scanner, CGPDFReal *value) {
    cg_stub_log("CGPDFScannerPopNumber", "scanner=%p", (void *)scanner);
    CGPDFStackVal v;
    if (!cg_pdf_pop_raw(scanner, &v) || (v.kind != CG_PDF_TOK_REAL && v.kind != CG_PDF_TOK_INT)) {
        return false;
    }
    if (value) *value = v.rval;
    return true;
}
CG_EXPORT(CGPDFScannerPopNumber);

bool CGPDFScannerPopName(CGPDFScannerRef scanner, const char **value) {
    cg_stub_log("CGPDFScannerPopName", "scanner=%p", (void *)scanner);
    CGPDFStackVal v;
    if (!cg_pdf_pop_raw(scanner, &v) || v.kind != CG_PDF_TOK_NAME) return false;
    if (value) *value = ((const CGPDFScannerImpl *)scanner)->last_popped.sval;
    return true;
}
CG_EXPORT(CGPDFScannerPopName);

bool CGPDFScannerPopString(CGPDFScannerRef scanner, CGPDFStringRef *value) {
    cg_stub_log("CGPDFScannerPopString", "scanner=%p", (void *)scanner);
    CGPDFStackVal v;
    if (!cg_pdf_pop_raw(scanner, &v) || v.kind != CG_PDF_TOK_STRING) return false;
    if (value) *value = (CGPDFStringRef)((CGPDFScannerImpl *)scanner)->last_popped.sval;
    return true;
}
CG_EXPORT(CGPDFScannerPopString);

bool CGPDFScannerPopArray(CGPDFScannerRef scanner, CGPDFArrayRef *value) {
    cg_stub_log("CGPDFScannerPopArray", "scanner=%p", (void *)scanner);
    CGPDFStackVal v;
    if (!cg_pdf_pop_raw(scanner, &v) || v.kind != CG_PDF_TOK_ARRAY) return false;
    if (value) *value = (CGPDFArrayRef)v.ptr;
    return true;
}
CG_EXPORT(CGPDFScannerPopArray);

bool CGPDFScannerPopDictionary(CGPDFScannerRef scanner, CGPDFDictionaryRef *value) {
    cg_stub_log("CGPDFScannerPopDictionary", "scanner=%p", (void *)scanner);
    CGPDFStackVal v;
    if (!cg_pdf_pop_raw(scanner, &v) || v.kind != CG_PDF_TOK_DICT) return false;
    if (value) *value = (CGPDFDictionaryRef)v.ptr;
    return true;
}
CG_EXPORT(CGPDFScannerPopDictionary);

bool CGPDFScannerPopStream(CGPDFScannerRef scanner, CGPDFStreamRef *value) {
    cg_stub_log("CGPDFScannerPopStream", "scanner=%p", (void *)scanner);
    CGPDFStackVal v;
    if (!cg_pdf_pop_raw(scanner, &v) || v.kind != CG_PDF_TOK_STREAM) return false;
    if (value) *value = (CGPDFStreamRef)v.ptr;
    return true;
}
CG_EXPORT(CGPDFScannerPopStream);
