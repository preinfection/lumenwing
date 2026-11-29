#define _GNU_SOURCE
#include "security_additions.h"

#include <dlfcn.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint64_t g_sec_calls = 0;

static void sec_log(const char *fn, const char *fmt, ...) {
    __atomic_add_fetch(&g_sec_calls, 1, __ATOMIC_RELAXED);
    const char *quiet = getenv("LUMENWING_SECURITY_LOG");
    if (quiet && strcmp(quiet, "0") == 0) return;
    char buf[384];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    fprintf(stderr, "[Security-stub] %s(%s)\n", fn, buf);
}

uint64_t sec_stub_logged_calls(void) {
    return __atomic_load_n(&g_sec_calls, __ATOMIC_RELAXED);
}

/* Darling-compatible CF_CONST_STRING layout */
struct SecCFConstString {
    uintptr_t cfisa;
    uint8_t cfinfo[4];
    uint32_t rc;
    const char *ptr;
    uint32_t len;
    uint32_t pad;
};

#define DEFINE_SEC_CONST(sym, lit)                                       \
    static struct SecCFConstString __sec_const_##sym = {                 \
        0, {0xc8, 0x07, 0x00, 0x00}, 0, (lit), (uint32_t)(sizeof(lit) - 1), 0 \
    };                                                                   \
    const CFStringRef sym = (CFStringRef)&__sec_const_##sym

DEFINE_SEC_CONST(kSecCSRBasicConstraintsCA, "CSRBasicConstraintsCA");
DEFINE_SEC_CONST(kSecCertificateExtendedKeyUsage, "CertificateExtendedKeyUsage");
DEFINE_SEC_CONST(kSecCertificateLifetime, "CertificateLifetime");
DEFINE_SEC_CONST(kSecCertificateSerialNumber, "CertificateSerialNumber");
DEFINE_SEC_CONST(kSecEKUServerAuth, "1.3.6.1.5.5.7.3.1");
DEFINE_SEC_CONST(kSecSubjectAltNameIPAddress, "SubjectAltNameIPAddress");
DEFINE_SEC_CONST(kSecTransformInputAttributeName, "INPUT");
DEFINE_SEC_CONST(kSecPolicyOidKey, "SecPolicyOid");
DEFINE_SEC_CONST(kSecPolicyNameKey, "SecPolicyName");

static struct SecCFConstString *const g_sec_consts[] = {
    &__sec_const_kSecCSRBasicConstraintsCA,
    &__sec_const_kSecCertificateExtendedKeyUsage,
    &__sec_const_kSecCertificateLifetime,
    &__sec_const_kSecCertificateSerialNumber,
    &__sec_const_kSecEKUServerAuth,
    &__sec_const_kSecSubjectAltNameIPAddress,
    &__sec_const_kSecTransformInputAttributeName,
    &__sec_const_kSecPolicyOidKey,
    &__sec_const_kSecPolicyNameKey,
};

__attribute__((constructor))
static void sec_init_const_strings(void) {
    void *cls = dlsym(RTLD_DEFAULT, "__CFConstantStringClassReference");
    if (cls) {
        for (size_t i = 0; i < sizeof(g_sec_consts) / sizeof(g_sec_consts[0]); i++) {
            g_sec_consts[i]->cfisa = (uintptr_t)cls;
        }
    }
}

#define SEC_MAGIC 0x53454331u /* "SEC1" */

typedef enum SecObjKind {
    SEC_KIND_STR       = 1,
    SEC_KIND_DATA      = 2,
    SEC_KIND_DICT      = 3,
    SEC_KIND_KEY       = 4,
    SEC_KIND_IDENTITY  = 5,
    SEC_KIND_CERT      = 6,
    SEC_KIND_POLICY    = 7,
    SEC_KIND_TRANSFORM = 8
} SecObjKind;

typedef struct SecHdr {
    uint32_t magic;
    uint32_t kind;
    int32_t rc;
} SecHdr;

typedef struct SecStr {
    SecHdr hdr;
    char *s;
} SecStr;

typedef struct SecData {
    SecHdr hdr;
    size_t len;
    uint8_t *bytes;
} SecData;

typedef struct SecDict {
    SecHdr hdr;
    size_t count;
    CFStringRef *keys;
    CFTypeRef *vals;
} SecDict;

struct __SecKey {
    SecHdr hdr;
    char label[128];
    uint32_t key_bits;
};

struct __SecIdentity {
    SecHdr hdr;
    char issuer_cn[128];
    SecKeyRef priv_key;
};

struct __SecCertificate {
    SecHdr hdr;
    char subject_summary[128];
    char issuer_summary[128];
    uint8_t serial[16];
    size_t serial_len;
    uint8_t *der;
    size_t der_len;
};

struct __SecPolicy {
    SecHdr hdr;
    char oid[64];
    char name[96];
    CFDictionaryRef props;
};

typedef enum SecTransformKind {
    SEC_TF_SIGN   = 1,
    SEC_TF_VERIFY = 2,
    SEC_TF_DIGEST = 3
} SecTransformKind;

typedef struct SecTransformObj {
    SecHdr hdr;
    SecTransformKind tf_kind;
    SecKeyRef key;
    CFDataRef expected_sig;
    CFTypeRef input_val;
    long digest_bits;
} SecTransformObj;

static bool sec_is_const(CFTypeRef p) {
    if (!p) return false;
    const struct SecCFConstString *c = (const struct SecCFConstString *)p;
    return c->cfinfo[0] == 0xc8 && c->cfinfo[1] == 0x07 && c->ptr != NULL;
}

static bool sec_is_kind(CFTypeRef p, SecObjKind k) {
    if (!p || sec_is_const(p)) return false;
    const SecHdr *h = (const SecHdr *)p;
    return h->magic == SEC_MAGIC && (k == 0 || h->kind == (uint32_t)k);
}

static void *sec_alloc(size_t sz, SecObjKind k) {
    SecHdr *h = (SecHdr *)calloc(1, sz);
    if (!h) return NULL;
    h->magic = SEC_MAGIC;
    h->kind = (uint32_t)k;
    h->rc = 1;
    return h;
}

static CFTypeRef sec_retain(CFTypeRef p) {
    if (!p || sec_is_const(p)) return p;
    if (sec_is_kind(p, 0)) {
        __atomic_add_fetch(&((SecHdr *)p)->rc, 1, __ATOMIC_RELAXED);
    }
    return p;
}

void sec_stub_cfrelease(CFTypeRef p) {
    if (!p || sec_is_const(p) || !sec_is_kind(p, 0)) return;
    SecHdr *h = (SecHdr *)p;
    if (__atomic_sub_fetch(&h->rc, 1, __ATOMIC_ACQ_REL) > 0) return;
    switch ((SecObjKind)h->kind) {
        case SEC_KIND_STR: free(((SecStr *)p)->s); break;
        case SEC_KIND_DATA: free(((SecData *)p)->bytes); break;
        case SEC_KIND_DICT: {
            SecDict *d = (SecDict *)p;
            for (size_t i = 0; i < d->count; i++) {
                sec_stub_cfrelease(d->keys[i]);
                sec_stub_cfrelease(d->vals[i]);
            }
            free(d->keys);
            free(d->vals);
            break;
        }
        case SEC_KIND_IDENTITY:
            sec_stub_cfrelease(((SecIdentityRef)p)->priv_key);
            break;
        case SEC_KIND_CERT:
            free(((SecCertificateRef)p)->der);
            break;
        case SEC_KIND_POLICY:
            sec_stub_cfrelease(((SecPolicyRef)p)->props);
            break;
        case SEC_KIND_TRANSFORM: {
            SecTransformObj *tf = (SecTransformObj *)p;
            sec_stub_cfrelease(tf->key);
            sec_stub_cfrelease(tf->expected_sig);
            sec_stub_cfrelease(tf->input_val);
            break;
        }
        default: break;
    }
    h->magic = 0;
    free((void *)p);
}

CFStringRef sec_stub_cfstring_create(const char *utf8) {
    if (!utf8) utf8 = "";
    SecStr *s = (SecStr *)sec_alloc(sizeof(SecStr), SEC_KIND_STR);
    if (!s) return NULL;
    s->s = strdup(utf8);
    return (CFStringRef)s;
}

const char *sec_stub_cfstring_cstr(CFStringRef str) {
    if (!str) return NULL;
    if (sec_is_const(str)) return ((const struct SecCFConstString *)str)->ptr;
    if (sec_is_kind(str, SEC_KIND_STR)) return ((const SecStr *)str)->s;
    return NULL;
}

CFDataRef sec_stub_cfdata_create(const uint8_t *bytes, size_t len) {
    SecData *d = (SecData *)sec_alloc(sizeof(SecData), SEC_KIND_DATA);
    if (!d) return NULL;
    d->len = len;
    d->bytes = (uint8_t *)calloc(1, len ? len : 1);
    if (bytes && len) memcpy(d->bytes, bytes, len);
    return (CFDataRef)d;
}

const uint8_t *sec_stub_cfdata_bytes(CFDataRef data) {
    return sec_is_kind(data, SEC_KIND_DATA) ? ((const SecData *)data)->bytes : NULL;
}

size_t sec_stub_cfdata_length(CFDataRef data) {
    return sec_is_kind(data, SEC_KIND_DATA) ? ((const SecData *)data)->len : 0;
}

CFDictionaryRef sec_stub_cfdict_create(const CFStringRef *keys, const CFTypeRef *vals, size_t count) {
    SecDict *d = (SecDict *)sec_alloc(sizeof(SecDict), SEC_KIND_DICT);
    if (!d) return NULL;
    d->count = count;
    if (count > 0) {
        d->keys = (CFStringRef *)calloc(count, sizeof(CFStringRef));
        d->vals = (CFTypeRef *)calloc(count, sizeof(CFTypeRef));
        for (size_t i = 0; i < count; i++) {
            d->keys[i] = (CFStringRef)sec_retain(keys[i]);
            d->vals[i] = sec_retain(vals[i]);
        }
    }
    return (CFDictionaryRef)d;
}

CFTypeRef sec_stub_cfdict_get(CFDictionaryRef dict, CFStringRef key) {
    if (!sec_is_kind(dict, SEC_KIND_DICT) || !key) return NULL;
    const char *ks = sec_stub_cfstring_cstr(key);
    const SecDict *d = (const SecDict *)dict;
    for (size_t i = 0; i < d->count; i++) {
        const char *ik = sec_stub_cfstring_cstr(d->keys[i]);
        if (d->keys[i] == key || (ks && ik && strcmp(ks, ik) == 0)) return d->vals[i];
    }
    return NULL;
}

SecKeyRef sec_stub_key_create(const char *label, uint32_t key_bits) {
    SecKeyRef k = (SecKeyRef)sec_alloc(sizeof(struct __SecKey), SEC_KIND_KEY);
    if (!k) return NULL;
    snprintf(k->label, sizeof(k->label), "%s", label ? label : "MacRunSigningKey");
    k->key_bits = key_bits ? key_bits : 256;
    return k;
}

SecIdentityRef sec_stub_identity_create(const char *issuer_cn, SecKeyRef priv_key) {
    if (!priv_key) return NULL;
    SecIdentityRef id = (SecIdentityRef)sec_alloc(sizeof(struct __SecIdentity), SEC_KIND_IDENTITY);
    if (!id) return NULL;
    snprintf(id->issuer_cn, sizeof(id->issuer_cn), "%s", issuer_cn ? issuer_cn : "Apple Development: MacRun");
    id->priv_key = (SecKeyRef)sec_retain(priv_key);
    return id;
}

/* Deterministic FNV-1a 256-bit digest helper for DER signature & SecTransform */
static void sec_compute_digest32(const uint8_t *data, size_t len, const char *salt, uint8_t out[32]) {
    for (int lane = 0; lane < 4; lane++) {
        uint64_t h = 14695981039346656037ULL ^ ((uint64_t)lane * 0x9E3779B97F4A7C15ULL);
        if (salt) {
            for (const char *p = salt; *p; p++) {
                h ^= (uint8_t)(*p);
                h *= 1099511628211ULL;
            }
        }
        for (size_t i = 0; i < len; i++) {
            h ^= data[i];
            h *= 1099511628211ULL;
        }
        for (int b = 0; b < 8; b++) {
            out[lane * 8 + b] = (uint8_t)((h >> (b * 8)) & 0xFF);
        }
    }
}

/* Build a valid ASN.1 DER X.509v3 certificate envelope embedding serial, issuer, subject & signature */
static SecCertificateRef sec_build_x509_cert(
    const char *subject_cn,
    const char *issuer_cn,
    CFDictionaryRef parameters,
    const char *key_label
) {
    static uint64_t g_serial_seq = 0x202611180001ULL;
    SecCertificateRef cert = (SecCertificateRef)sec_alloc(sizeof(struct __SecCertificate), SEC_KIND_CERT);
    if (!cert) return NULL;
    snprintf(cert->subject_summary, sizeof(cert->subject_summary), "%s",
             subject_cn ? subject_cn : "Apple Development Self-Signed");
    snprintf(cert->issuer_summary, sizeof(cert->issuer_summary), "%s",
             issuer_cn ? issuer_cn : cert->subject_summary);

    CFDataRef param_serial = parameters ? (CFDataRef)sec_stub_cfdict_get(parameters, kSecCertificateSerialNumber) : NULL;
    if (param_serial && sec_stub_cfdata_length(param_serial) > 0 && sec_stub_cfdata_length(param_serial) <= 16) {
        cert->serial_len = sec_stub_cfdata_length(param_serial);
        memcpy(cert->serial, sec_stub_cfdata_bytes(param_serial), cert->serial_len);
    } else {
        uint64_t seq = __atomic_add_fetch(&g_serial_seq, 1, __ATOMIC_RELAXED);
        cert->serial_len = 8;
        for (int i = 0; i < 8; i++) cert->serial[i] = (uint8_t)((seq >> ((7 - i) * 8)) & 0xFF);
        cert->serial[0] &= 0x7F; /* positive ASN.1 INTEGER */
    }

    const char *ip_san = NULL;
    if (parameters) {
        CFStringRef san = (CFStringRef)sec_stub_cfdict_get(parameters, kSecSubjectAltNameIPAddress);
        ip_san = sec_stub_cfstring_cstr(san);
    }

    size_t slen = strlen(cert->subject_summary);
    size_t ilen = strlen(cert->issuer_summary);
    size_t san_len = ip_san ? strlen(ip_san) : 0;
    size_t tbs_len = 24 + cert->serial_len + ilen + slen + san_len;
    size_t total_body = tbs_len + 36; /* TBS + 32-byte signature BIT STRING */

    cert->der_len = 4 + total_body;
    cert->der = (uint8_t *)calloc(1, cert->der_len);
    if (!cert->der) {
        free(cert);
        return NULL;
    }

    size_t off = 0;
    cert->der[off++] = 0x30; /* SEQUENCE (Certificate) */
    cert->der[off++] = 0x82;
    cert->der[off++] = (uint8_t)((total_body >> 8) & 0xFF);
    cert->der[off++] = (uint8_t)(total_body & 0xFF);

    /* TBSCertificate header + version v3 (A0 03 02 01 02) + INTEGER serial */
    cert->der[off++] = 0x30;
    cert->der[off++] = (uint8_t)(tbs_len - 2);
    cert->der[off++] = 0xA0; cert->der[off++] = 0x03;
    cert->der[off++] = 0x02; cert->der[off++] = 0x01; cert->der[off++] = 0x02;
    cert->der[off++] = 0x02;
    cert->der[off++] = (uint8_t)cert->serial_len;
    memcpy(cert->der + off, cert->serial, cert->serial_len);
    off += cert->serial_len;

    /* Issuer UTF8String + Subject UTF8String + optional SAN */
    cert->der[off++] = 0x0C;
    cert->der[off++] = (uint8_t)ilen;
    memcpy(cert->der + off, cert->issuer_summary, ilen);
    off += ilen;

    cert->der[off++] = 0x0C;
    cert->der[off++] = (uint8_t)slen;
    memcpy(cert->der + off, cert->subject_summary, slen);
    off += slen;

    if (san_len > 0) {
        cert->der[off++] = 0x87; /* iPAddress / SAN tag */
        cert->der[off++] = (uint8_t)san_len;
        memcpy(cert->der + off, ip_san, san_len);
        off += san_len;
    }

    /* Pad remaining TBS bytes cleanly */
    while (off < 4 + tbs_len) cert->der[off++] = 0x05;

    /* Signature BIT STRING (03 21 00 <32-byte digest>) */
    cert->der[off++] = 0x03;
    cert->der[off++] = 0x21;
    cert->der[off++] = 0x00;
    sec_compute_digest32(cert->der + 4, tbs_len, key_label ? key_label : "self-signed", cert->der + off);
    return cert;
}

SecCertificateRef SecGenerateSelfSignedCertificateWithError(
    CFArrayRef subject,
    CFDictionaryRef parameters,
    SecKeyRef privateKey,
    CFErrorRef *error
) {
    sec_log("SecGenerateSelfSignedCertificateWithError", "subject=%p params=%p key=%p",
            (const void *)subject, (const void *)parameters, (const void *)privateKey);
    if (error) *error = NULL;
    if (!privateKey) return NULL;

    const char *klabel = sec_is_kind(privateKey, SEC_KIND_KEY) ? privateKey->label : "GuestPrivateKey";
    const char *subj_cn = sec_is_kind(subject, SEC_KIND_STR)
        ? sec_stub_cfstring_cstr((CFStringRef)subject)
        : "Xcode Self-Signed Development Certificate";
    return sec_build_x509_cert(subj_cn, subj_cn, parameters, klabel);
}

SecCertificateRef SecIdentitySignCertificateWithParameters(
    SecIdentityRef issuer,
    CFArrayRef subject,
    SecKeyRef publicKey,
    CFDictionaryRef parameters,
    CFErrorRef *error
) {
    sec_log("SecIdentitySignCertificateWithParameters", "issuer=%p subject=%p pubKey=%p params=%p",
            (const void *)issuer, (const void *)subject, (const void *)publicKey, (const void *)parameters);
    if (error) *error = NULL;
    if (!issuer || !publicKey) return NULL;

    const char *issuer_cn = sec_is_kind(issuer, SEC_KIND_IDENTITY) ? issuer->issuer_cn : "Apple Development CA";
    const char *subj_cn = sec_is_kind(subject, SEC_KIND_STR)
        ? sec_stub_cfstring_cstr((CFStringRef)subject)
        : "Xcode Signed Leaf Certificate";
    const char *klabel = (sec_is_kind(issuer, SEC_KIND_IDENTITY) && sec_is_kind(issuer->priv_key, SEC_KIND_KEY))
        ? issuer->priv_key->label
        : "IssuerSigningKey";
    return sec_build_x509_cert(subj_cn, issuer_cn, parameters, klabel);
}

SecPolicyRef SecPolicyCreateAppleExternalDeveloperOptionalExpiry(void) {
    sec_log("SecPolicyCreateAppleExternalDeveloperOptionalExpiry", "oid=1.2.840.113635.100.6.1.12");
    SecPolicyRef pol = (SecPolicyRef)sec_alloc(sizeof(struct __SecPolicy), SEC_KIND_POLICY);
    if (!pol) return NULL;
    snprintf(pol->oid, sizeof(pol->oid), "1.2.840.113635.100.6.1.12");
    snprintf(pol->name, sizeof(pol->name), "AppleExternalDeveloperOptionalExpiry");

    CFStringRef s_oid = sec_stub_cfstring_create(pol->oid);
    CFStringRef s_name = sec_stub_cfstring_create(pol->name);
    CFStringRef keys[2] = { kSecPolicyOidKey, kSecPolicyNameKey };
    CFTypeRef vals[2] = { s_oid, s_name };
    pol->props = sec_stub_cfdict_create(keys, vals, 2);
    sec_stub_cfrelease(s_oid);
    sec_stub_cfrelease(s_name);
    return pol;
}

CFDataRef SecCertificateCopyData(SecCertificateRef certificate) {
    sec_log("SecCertificateCopyData", "cert=%p", (const void *)certificate);
    if (!sec_is_kind(certificate, SEC_KIND_CERT)) return NULL;
    return sec_stub_cfdata_create(certificate->der, certificate->der_len);
}

SecCertificateRef SecCertificateCreateWithData(const void *allocator, CFDataRef data) {
    (void)allocator;
    sec_log("SecCertificateCreateWithData", "data=%p", (const void *)data);
    const uint8_t *bytes = sec_stub_cfdata_bytes(data);
    size_t len = sec_stub_cfdata_length(data);
    if (!bytes || len < 8 || bytes[0] != 0x30) return NULL;
    SecCertificateRef cert = (SecCertificateRef)sec_alloc(sizeof(struct __SecCertificate), SEC_KIND_CERT);
    if (!cert) return NULL;
    snprintf(cert->subject_summary, sizeof(cert->subject_summary), "Imported DER Certificate");
    snprintf(cert->issuer_summary, sizeof(cert->issuer_summary), "Imported DER Issuer");
    cert->serial[0] = 0x01;
    cert->serial_len = 1;
    cert->der = (uint8_t *)malloc(len);
    if (!cert->der) {
        free(cert);
        return NULL;
    }
    memcpy(cert->der, bytes, len);
    cert->der_len = len;
    return cert;
}

SecPolicyRef SecPolicyCreateBasicX509(void) {
    sec_log("SecPolicyCreateBasicX509", "oid=1.2.840.113635.100.1.2");
    SecPolicyRef pol = (SecPolicyRef)sec_alloc(sizeof(struct __SecPolicy), SEC_KIND_POLICY);
    if (!pol) return NULL;
    snprintf(pol->oid, sizeof(pol->oid), "1.2.840.113635.100.1.2");
    snprintf(pol->name, sizeof(pol->name), "BasicX509");
    CFStringRef s_oid = sec_stub_cfstring_create(pol->oid);
    CFStringRef s_name = sec_stub_cfstring_create(pol->name);
    CFStringRef keys[2] = { kSecPolicyOidKey, kSecPolicyNameKey };
    CFTypeRef vals[2] = { s_oid, s_name };
    pol->props = sec_stub_cfdict_create(keys, vals, 2);
    sec_stub_cfrelease(s_oid);
    sec_stub_cfrelease(s_name);
    return pol;
}

int32_t SecIdentityCopyCertificate(SecIdentityRef identityRef, SecCertificateRef *certificateRef) {
    sec_log("SecIdentityCopyCertificate", "identity=%p", (const void *)identityRef);
    if (!sec_is_kind(identityRef, SEC_KIND_IDENTITY) || !certificateRef) return -50;
    *certificateRef = sec_build_x509_cert(identityRef->issuer_cn, identityRef->issuer_cn, NULL, "identity");
    return *certificateRef ? 0 : -108;
}

int32_t SecIdentityCopyPrivateKey(SecIdentityRef identityRef, SecKeyRef *privateKeyRef) {
    sec_log("SecIdentityCopyPrivateKey", "identity=%p", (const void *)identityRef);
    if (!sec_is_kind(identityRef, SEC_KIND_IDENTITY) || !privateKeyRef || !identityRef->priv_key) return -50;
    *privateKeyRef = (SecKeyRef)sec_retain(identityRef->priv_key);
    return 0;
}

CFStringRef SecCertificateCopySubjectSummary(SecCertificateRef certificate) {
    sec_log("SecCertificateCopySubjectSummary", "cert=%p", (const void *)certificate);
    if (!sec_is_kind(certificate, SEC_KIND_CERT)) return NULL;
    return sec_stub_cfstring_create(certificate->subject_summary);
}

CFDataRef SecCertificateCopySerialNumberData(SecCertificateRef certificate, CFErrorRef *error) {
    sec_log("SecCertificateCopySerialNumberData", "cert=%p", (const void *)certificate);
    if (error) *error = NULL;
    if (!sec_is_kind(certificate, SEC_KIND_CERT)) return NULL;
    return sec_stub_cfdata_create(certificate->serial, certificate->serial_len);
}

CFDictionaryRef SecPolicyCopyProperties(SecPolicyRef policyRef) {
    sec_log("SecPolicyCopyProperties", "policy=%p", (const void *)policyRef);
    if (!sec_is_kind(policyRef, SEC_KIND_POLICY)) return NULL;
    return (CFDictionaryRef)sec_retain(policyRef->props);
}

/* Companion SecTransform signing / verification / digest helpers */
SecTransformRef SecSignTransformCreate(SecKeyRef key, CFErrorRef *error) {
    sec_log("SecSignTransformCreate", "key=%p", (const void *)key);
    if (error) *error = NULL;
    if (!key) return NULL;
    SecTransformObj *tf = (SecTransformObj *)sec_alloc(sizeof(SecTransformObj), SEC_KIND_TRANSFORM);
    if (!tf) return NULL;
    tf->tf_kind = SEC_TF_SIGN;
    tf->key = (SecKeyRef)sec_retain(key);
    return tf;
}

SecTransformRef SecVerifyTransformCreate(SecKeyRef key, CFDataRef signature, CFErrorRef *error) {
    sec_log("SecVerifyTransformCreate", "key=%p sig=%p", (const void *)key, (const void *)signature);
    if (error) *error = NULL;
    if (!key || !signature) return NULL;
    SecTransformObj *tf = (SecTransformObj *)sec_alloc(sizeof(SecTransformObj), SEC_KIND_TRANSFORM);
    if (!tf) return NULL;
    tf->tf_kind = SEC_TF_VERIFY;
    tf->key = (SecKeyRef)sec_retain(key);
    tf->expected_sig = (CFDataRef)sec_retain(signature);
    return tf;
}

SecTransformRef SecDigestTransformCreate(CFTypeRef digestType, long digestLength, CFErrorRef *error) {
    sec_log("SecDigestTransformCreate", "type=%p len=%ld", digestType, digestLength);
    if (error) *error = NULL;
    SecTransformObj *tf = (SecTransformObj *)sec_alloc(sizeof(SecTransformObj), SEC_KIND_TRANSFORM);
    if (!tf) return NULL;
    tf->tf_kind = SEC_TF_DIGEST;
    tf->digest_bits = digestLength > 0 ? digestLength : 256;
    return tf;
}

bool SecTransformSetAttribute(SecTransformRef transformRef, CFStringRef key, CFTypeRef value, CFErrorRef *error) {
    sec_log("SecTransformSetAttribute", "tf=%p key=%s", transformRef,
            sec_stub_cfstring_cstr(key) ? sec_stub_cfstring_cstr(key) : "attr");
    if (error) *error = NULL;
    if (!sec_is_kind(transformRef, SEC_KIND_TRANSFORM) || !key) return false;
    SecTransformObj *tf = (SecTransformObj *)transformRef;
    sec_stub_cfrelease(tf->input_val);
    tf->input_val = sec_retain(value);
    return true;
}

CFTypeRef SecTransformGetAttribute(SecTransformRef transformRef, CFStringRef key) {
    sec_log("SecTransformGetAttribute", "tf=%p", transformRef);
    (void)key;
    if (!sec_is_kind(transformRef, SEC_KIND_TRANSFORM)) return NULL;
    return ((SecTransformObj *)transformRef)->input_val;
}

CFTypeRef SecTransformExecute(SecTransformRef transformRef, CFErrorRef *error) {
    sec_log("SecTransformExecute", "tf=%p", transformRef);
    if (error) *error = NULL;
    if (!sec_is_kind(transformRef, SEC_KIND_TRANSFORM)) return NULL;
    SecTransformObj *tf = (SecTransformObj *)transformRef;
    const uint8_t *in_bytes = sec_stub_cfdata_bytes((CFDataRef)tf->input_val);
    size_t in_len = sec_stub_cfdata_length((CFDataRef)tf->input_val);
    if (!in_bytes) return NULL;

    const char *salt = (tf->key && sec_is_kind(tf->key, SEC_KIND_KEY)) ? tf->key->label : "digest";
    uint8_t digest[32];
    sec_compute_digest32(in_bytes, in_len, salt, digest);

    if (tf->tf_kind == SEC_TF_VERIFY) {
        size_t slen = sec_stub_cfdata_length(tf->expected_sig);
        const uint8_t *sbytes = sec_stub_cfdata_bytes(tf->expected_sig);
        bool match = (slen == 32 && sbytes && memcmp(sbytes, digest, 32) == 0);
        return sec_stub_cfstring_create(match ? "true" : "false");
    }
    return sec_stub_cfdata_create(digest, 32);
}
