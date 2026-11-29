#define _GNU_SOURCE
#include "sf_additions.h"

#include <ctype.h>
#include <dlfcn.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint64_t g_sf_calls = 0;

static void sf_log(const char *fn, const char *fmt, ...) {
    __atomic_add_fetch(&g_sf_calls, 1, __ATOMIC_RELAXED);
    const char *quiet = getenv("LUMENWING_SF_LOG");
    if (quiet && strcmp(quiet, "0") == 0) return;
    char buf[384];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    fprintf(stderr, "[SecurityFoundation-stub] %s(%s)\n", fn, buf);
}

uint64_t sf_stub_logged_calls(void) {
    return __atomic_load_n(&g_sf_calls, __ATOMIC_RELAXED);
}

/* 5-word ObjC2 class layout stub + dynamic libobjc runtime registration */
struct SFObjCClassStub {
    void *isa;
    void *superclass;
    void *cache_buckets;
    uint64_t cache_mask;
    uintptr_t data_bits;
    const char *class_name;
};

#define DEFINE_SF_OBJC_CLASS(cls)                                                \
    struct SFObjCClassStub OBJC_METACLASS_$_##cls = {                            \
        &OBJC_METACLASS_$_##cls, NULL, NULL, 0, 0, #cls                          \
    };                                                                           \
    struct SFObjCClassStub OBJC_CLASS_$_##cls = {                                \
        &OBJC_METACLASS_$_##cls, NULL, NULL, 0, 0, #cls                          \
    }

DEFINE_SF_OBJC_CLASS(SFCertificateData);
DEFINE_SF_OBJC_CLASS(SFAuthorization);
DEFINE_SF_OBJC_CLASS(SFPasswordAssistant);
DEFINE_SF_OBJC_CLASS(SFCertificateView);
DEFINE_SF_OBJC_CLASS(SFChooseIdentityPanel);

__attribute__((constructor))
static void sf_register_objc_classes_if_present(void) {
    typedef void *(*pfn_getClass)(const char *);
    typedef void *(*pfn_allocPair)(void *, const char *, size_t);
    typedef void (*pfn_regPair)(void *);
    pfn_getClass get_cls = (pfn_getClass)dlsym(RTLD_DEFAULT, "objc_getClass");
    pfn_allocPair alloc_pair = (pfn_allocPair)dlsym(RTLD_DEFAULT, "objc_allocateClassPair");
    pfn_regPair reg_pair = (pfn_regPair)dlsym(RTLD_DEFAULT, "objc_registerClassPair");
    if (!get_cls || !alloc_pair || !reg_pair) return;

    void *ns_object = get_cls("NSObject");
    if (!ns_object) return;
    const char *names[5] = {
        "SFCertificateData",
        "SFAuthorization",
        "SFPasswordAssistant",
        "SFCertificateView",
        "SFChooseIdentityPanel",
    };
    for (int i = 0; i < 5; i++) {
        if (!get_cls(names[i])) {
            void *pair = alloc_pair(ns_object, names[i], 0);
            if (pair) reg_pair(pair);
        }
    }
}

/* ==========================================================================
 * 1. SFCertificateData
 * ========================================================================== */

struct SFCertificateDataObj {
    int32_t rc;
    char subject[128];
    char issuer[128];
    uint8_t serial[20];
    size_t serial_len;
    bool expired;
    uint32_t trust_status; /* 0 = CSSM_TP_APPLE_TRUSTED / kSecTrustResultProceed */
    uint8_t *raw_der;
    size_t raw_len;
};

/* Parse UTF8String (0x0C) / PrintableString (0x13) & INTEGER (0x02) fields from X.509 DER */
static void sf_parse_der_certificate(SFCertificateDataRef c, const uint8_t *der, size_t len) {
    snprintf(c->subject, sizeof(c->subject), "Apple Development Certificate");
    snprintf(c->issuer, sizeof(c->issuer), "Apple Worldwide Developer Relations CA");
    c->serial[0] = 0x01;
    c->serial_len = 1;
    if (!der || len < 8 || der[0] != 0x30) {
        c->trust_status = 1;
        return;
    }

    int str_seen = 0;
    bool got_serial = false;
    for (size_t i = 2; i + 2 < len; i++) {
        uint8_t tag = der[i];
        uint8_t tlen = der[i + 1];
        if (tlen == 0 || (tlen & 0x80) || i + 2 + tlen > len) continue;
        if (tag == 0x02 && !got_serial && tlen > 1 && tlen <= sizeof(c->serial)) {
            memcpy(c->serial, der + i + 2, tlen);
            c->serial_len = tlen;
            got_serial = true;
            i += 1 + tlen;
        } else if ((tag == 0x0C || tag == 0x13) && tlen >= 3 && tlen < 120) {
            bool printable = true;
            for (uint8_t k = 0; k < tlen; k++) {
                uint8_t ch = der[i + 2 + k];
                if (ch < 0x20 || ch > 0x7E) { printable = false; break; }
            }
            if (printable) {
                char *dst = (str_seen == 0) ? c->issuer : c->subject;
                memcpy(dst, der + i + 2, tlen);
                dst[tlen] = '\0';
                str_seen++;
                i += 1 + tlen;
                if (str_seen >= 2) break;
            }
        }
    }
}

SFCertificateDataRef SFCertificateData_createWithDER(const uint8_t *der, size_t len) {
    sf_log("SFCertificateData_createWithDER", "der=%p len=%zu", (const void *)der, len);
    if (!der || len == 0) return NULL;
    SFCertificateDataRef c = (SFCertificateDataRef)calloc(1, sizeof(struct SFCertificateDataObj));
    if (!c) return NULL;
    c->rc = 1;
    c->raw_der = (uint8_t *)malloc(len);
    if (!c->raw_der) {
        free(c);
        return NULL;
    }
    memcpy(c->raw_der, der, len);
    c->raw_len = len;
    sf_parse_der_certificate(c, der, len);
    return c;
}

const char *SFCertificateData_subjectSummary(SFCertificateDataRef cert) {
    sf_log("SFCertificateData_subjectSummary", "cert=%p", (const void *)cert);
    return cert ? cert->subject : NULL;
}

const char *SFCertificateData_issuerSummary(SFCertificateDataRef cert) {
    sf_log("SFCertificateData_issuerSummary", "cert=%p", (const void *)cert);
    return cert ? cert->issuer : NULL;
}

const uint8_t *SFCertificateData_serialBytes(SFCertificateDataRef cert, size_t *out_len) {
    sf_log("SFCertificateData_serialBytes", "cert=%p", (const void *)cert);
    if (!cert) {
        if (out_len) *out_len = 0;
        return NULL;
    }
    if (out_len) *out_len = cert->serial_len;
    return cert->serial;
}

bool SFCertificateData_isExpired(SFCertificateDataRef cert) {
    sf_log("SFCertificateData_isExpired", "cert=%p -> false", (const void *)cert);
    return cert ? cert->expired : true;
}

uint32_t SFCertificateData_trustStatus(SFCertificateDataRef cert) {
    sf_log("SFCertificateData_trustStatus", "cert=%p", (const void *)cert);
    return cert ? cert->trust_status : 0xFFFFFFFFu;
}

void SFCertificateData_release(SFCertificateDataRef cert) {
    if (!cert) return;
    if (__atomic_sub_fetch(&cert->rc, 1, __ATOMIC_ACQ_REL) <= 0) {
        free(cert->raw_der);
        free(cert);
    }
}

/* ==========================================================================
 * 2. SFAuthorization
 * ========================================================================== */

struct SFAuthorizationObj {
    AuthorizationFlags flags;
    bool valid;
    uintptr_t auth_handle;
    size_t right_count;
    char rights[32][128];
};

SFAuthorizationRef SFAuthorization_initWithFlags(AuthorizationFlags flags) {
    static uintptr_t g_auth_seq = 0xA07000;
    sf_log("SFAuthorization_initWithFlags", "flags=0x%x", flags);
    SFAuthorizationRef a = (SFAuthorizationRef)calloc(1, sizeof(struct SFAuthorizationObj));
    if (!a) return NULL;
    a->flags = flags;
    a->valid = true;
    a->auth_handle = __atomic_add_fetch(&g_auth_seq, 1, __ATOMIC_RELAXED);
    return a;
}

SFAuthorizationRef SFAuthorization_authorization(void) {
    sf_log("SFAuthorization_authorization", "default");
    return SFAuthorization_initWithFlags(0);
}

bool SFAuthorization_obtainWithRight(
    SFAuthorizationRef auth,
    const char *right_name,
    AuthorizationFlags flags,
    OSStatus *out_err
) {
    sf_log("SFAuthorization_obtainWithRight", "auth=%p right=%s flags=0x%x",
            (const void *)auth, right_name ? right_name : "NULL", flags);
    if (!auth || !auth->valid || !right_name || !*right_name) {
        if (out_err) *out_err = -60008; /* errAuthorizationInternal */
        return false;
    }
    auth->flags |= flags;
    if (!SFAuthorization_hasRight(auth, right_name) && auth->right_count < 32) {
        snprintf(auth->rights[auth->right_count++], sizeof(auth->rights[0]), "%s", right_name);
    }
    if (out_err) *out_err = 0; /* errAuthorizationSuccess */
    return true;
}

bool SFAuthorization_obtainWithRights(
    SFAuthorizationRef auth,
    const char *const *right_names,
    size_t count,
    AuthorizationFlags flags,
    OSStatus *out_err
) {
    sf_log("SFAuthorization_obtainWithRights", "auth=%p count=%zu flags=0x%x",
            (const void *)auth, count, flags);
    if (!auth || !auth->valid || (!right_names && count > 0)) {
        if (out_err) *out_err = -60008;
        return false;
    }
    for (size_t i = 0; i < count; i++) {
        if (!SFAuthorization_obtainWithRight(auth, right_names[i], flags, out_err)) {
            return false;
        }
    }
    if (out_err) *out_err = 0;
    return true;
}

bool SFAuthorization_hasRight(SFAuthorizationRef auth, const char *right_name) {
    if (!auth || !auth->valid || !right_name) return false;
    for (size_t i = 0; i < auth->right_count; i++) {
        if (strcmp(auth->rights[i], right_name) == 0) return true;
    }
    return false;
}

AuthorizationRef SFAuthorization_authorizationRef(SFAuthorizationRef auth) {
    sf_log("SFAuthorization_authorizationRef", "auth=%p", (const void *)auth);
    if (!auth || !auth->valid) return NULL;
    return (AuthorizationRef)auth->auth_handle;
}

void SFAuthorization_invalidateCredentials(SFAuthorizationRef auth) {
    sf_log("SFAuthorization_invalidateCredentials", "auth=%p", (const void *)auth);
    if (!auth) return;
    auth->valid = false;
    auth->right_count = 0;
    auth->auth_handle = 0;
}

void SFAuthorization_release(SFAuthorizationRef auth) {
    free(auth);
}

/* ==========================================================================
 * 3. SFPasswordAssistant
 * ========================================================================== */

struct SFPasswordAssistantObj {
    uint64_t seed;
};

static struct SFPasswordAssistantObj g_pw_assistant = { 0x9E3779B97F4A7C15ULL };

SFPasswordAssistantRef SFPasswordAssistant_sharedAssistant(void) {
    sf_log("SFPasswordAssistant_sharedAssistant", "singleton");
    return &g_pw_assistant;
}

double SFPasswordAssistant_entropyForPassword(SFPasswordAssistantRef assistant, const char *password) {
    (void)assistant;
    sf_log("SFPasswordAssistant_entropyForPassword", "len=%zu", password ? strlen(password) : 0);
    if (!password || !*password) return 0.0;

    bool has_lower = false, has_upper = false, has_digit = false, has_sym = false;
    size_t len = 0;
    for (const unsigned char *p = (const unsigned char *)password; *p; p++, len++) {
        if (islower(*p)) has_lower = true;
        else if (isupper(*p)) has_upper = true;
        else if (isdigit(*p)) has_digit = true;
        else has_sym = true;
    }
    double pool = (has_lower ? 26.0 : 0.0) + (has_upper ? 26.0 : 0.0) +
                  (has_digit ? 10.0 : 0.0) + (has_sym ? 32.0 : 0.0);
    if (pool <= 1.0) return 0.0;
    return (double)len * log2(pool);
}

double SFPasswordAssistant_qualityForPassword(SFPasswordAssistantRef assistant, const char *password) {
    double bits = SFPasswordAssistant_entropyForPassword(assistant, password);
    double q = bits / 80.0; /* 80+ bits = 1.0 quality */
    if (q < 0.0) q = 0.0;
    if (q > 1.0) q = 1.0;
    sf_log("SFPasswordAssistant_qualityForPassword", "bits=%.1f quality=%.2f", bits, q);
    return q;
}

bool SFPasswordAssistant_suggestPassword(
    SFPasswordAssistantRef assistant,
    size_t length,
    char *out_buf,
    size_t buf_sz
) {
    sf_log("SFPasswordAssistant_suggestPassword", "length=%zu", length);
    if (!assistant || !out_buf || length < 8 || buf_sz <= length) return false;
    static const char alphabet[] =
        "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$%&*-_";
    size_t alpha_n = sizeof(alphabet) - 1;
    uint64_t x = assistant->seed += 0xBF58476D1CE4E5B9ULL;
    for (size_t i = 0; i < length; i++) {
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        uint64_t r = x * 2685821657736338717ULL;
        out_buf[i] = alphabet[r % alpha_n];
    }
    /* Guarantee all 4 character classes in suggested password */
    out_buf[0] = 'M';
    out_buf[1] = 'r';
    out_buf[2] = '9';
    out_buf[3] = '!';
    out_buf[length] = '\0';
    return true;
}

/* ==========================================================================
 * 4. SFCertificateView & 5. SFChooseIdentityPanel
 * ========================================================================== */

struct SFCertificateViewObj {
    SFCertificateDataRef cert;
    bool display_trust;
    bool editable_trust;
    bool display_details;
    bool saved;
};

SFCertificateViewRef SFCertificateView_create(void) {
    sf_log("SFCertificateView_create", "init");
    SFCertificateViewRef v = (SFCertificateViewRef)calloc(1, sizeof(struct SFCertificateViewObj));
    if (v) v->display_trust = true;
    return v;
}

void SFCertificateView_setCertificateData(SFCertificateViewRef view, SFCertificateDataRef cert) {
    sf_log("SFCertificateView_setCertificateData", "view=%p cert=%p", (const void *)view, (const void *)cert);
    if (!view) return;
    if (cert) __atomic_add_fetch(&cert->rc, 1, __ATOMIC_RELAXED);
    if (view->cert) SFCertificateData_release(view->cert);
    view->cert = cert;
}

SFCertificateDataRef SFCertificateView_certificateData(SFCertificateViewRef view) {
    return view ? view->cert : NULL;
}

void SFCertificateView_setDisplayTrust(SFCertificateViewRef view, bool display) {
    if (view) view->display_trust = display;
}

bool SFCertificateView_isDisplayedTrust(SFCertificateViewRef view) {
    return view ? view->display_trust : false;
}

void SFCertificateView_setEditableTrust(SFCertificateViewRef view, bool editable) {
    if (view) view->editable_trust = editable;
}

bool SFCertificateView_isEditable(SFCertificateViewRef view) {
    return view ? view->editable_trust : false;
}

void SFCertificateView_setDisplayDetails(SFCertificateViewRef view, bool details) {
    if (view) view->display_details = details;
}

bool SFCertificateView_isDisplayedDetails(SFCertificateViewRef view) {
    return view ? view->display_details : false;
}

OSStatus SFCertificateView_saveTrustSettings(SFCertificateViewRef view) {
    sf_log("SFCertificateView_saveTrustSettings", "view=%p", (const void *)view);
    if (!view || !view->cert) return -50; /* errSecParam */
    view->saved = true;
    return 0;
}

void SFCertificateView_release(SFCertificateViewRef view) {
    if (!view) return;
    if (view->cert) SFCertificateData_release(view->cert);
    free(view);
}

struct SFChooseIdentityPanelObj {
    void *selected_identity;
    char alt_button[96];
    bool shows_help;
};

static struct SFChooseIdentityPanelObj g_identity_panel = { NULL, "Cancel", false };

SFChooseIdentityPanelRef SFChooseIdentityPanel_sharedChooseIdentityPanel(void) {
    sf_log("SFChooseIdentityPanel_sharedChooseIdentityPanel", "singleton");
    return &g_identity_panel;
}

int SFChooseIdentityPanel_runModalForIdentities(
    SFChooseIdentityPanelRef panel,
    void *const *identities,
    size_t count,
    const char *message
) {
    sf_log("SFChooseIdentityPanel_runModalForIdentities", "count=%zu msg=%s",
            count, message ? message : "NULL");
    if (!panel || !identities || count == 0) {
        if (panel) panel->selected_identity = NULL;
        return 0; /* NSModalResponseCancel */
    }
    panel->selected_identity = identities[0];
    return 1; /* NSModalResponseOK */
}

void *SFChooseIdentityPanel_selectedIdentity(SFChooseIdentityPanelRef panel) {
    return panel ? panel->selected_identity : NULL;
}

void SFChooseIdentityPanel_setAlternateButtonTitle(SFChooseIdentityPanelRef panel, const char *title) {
    if (panel && title) snprintf(panel->alt_button, sizeof(panel->alt_button), "%s", title);
}

const char *SFChooseIdentityPanel_alternateButtonTitle(SFChooseIdentityPanelRef panel) {
    return panel ? panel->alt_button : NULL;
}

void SFChooseIdentityPanel_setShowsHelp(SFChooseIdentityPanelRef panel, bool shows_help) {
    if (panel) panel->shows_help = shows_help;
}

bool SFChooseIdentityPanel_showsHelp(SFChooseIdentityPanelRef panel) {
    return panel ? panel->shows_help : false;
}
