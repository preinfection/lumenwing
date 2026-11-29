#ifndef LUMENWING_SECURITY_ADDITIONS_H
#define LUMENWING_SECURITY_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef const void *CFTypeRef;
typedef const struct __CFString *CFStringRef;
typedef const struct __CFData *CFDataRef;
typedef const struct __CFArray *CFArrayRef;
typedef const struct __CFDictionary *CFDictionaryRef;
typedef struct __CFError *CFErrorRef;

typedef struct __SecKey *SecKeyRef;
typedef struct __SecIdentity *SecIdentityRef;
typedef struct __SecCertificate *SecCertificateRef;
typedef struct __SecPolicy *SecPolicyRef;
typedef void *SecTransformRef;

/* 9 Xcode-missing Security.framework symbols (Audit Rank #15) */
SecCertificateRef SecGenerateSelfSignedCertificateWithError(
    CFArrayRef subject,
    CFDictionaryRef parameters,
    SecKeyRef privateKey,
    CFErrorRef *error
);

SecCertificateRef SecIdentitySignCertificateWithParameters(
    SecIdentityRef issuer,
    CFArrayRef subject,
    SecKeyRef publicKey,
    CFDictionaryRef parameters,
    CFErrorRef *error
);

SecPolicyRef SecPolicyCreateAppleExternalDeveloperOptionalExpiry(void);

extern const CFStringRef kSecCSRBasicConstraintsCA;
extern const CFStringRef kSecCertificateExtendedKeyUsage;
extern const CFStringRef kSecCertificateLifetime;
extern const CFStringRef kSecCertificateSerialNumber;
extern const CFStringRef kSecEKUServerAuth;
extern const CFStringRef kSecSubjectAltNameIPAddress;

/* Companion SecTransform / SecCertificate / SecPolicy / SecKey helpers */
extern const CFStringRef kSecTransformInputAttributeName;

SecTransformRef SecSignTransformCreate(SecKeyRef key, CFErrorRef *error);
SecTransformRef SecVerifyTransformCreate(SecKeyRef key, CFDataRef signature, CFErrorRef *error);
SecTransformRef SecDigestTransformCreate(CFTypeRef digestType, long digestLength, CFErrorRef *error);
bool SecTransformSetAttribute(SecTransformRef transformRef, CFStringRef key, CFTypeRef value, CFErrorRef *error);
CFTypeRef SecTransformGetAttribute(SecTransformRef transformRef, CFStringRef key);
CFTypeRef SecTransformExecute(SecTransformRef transformRef, CFErrorRef *error);

CFDataRef SecCertificateCopyData(SecCertificateRef certificate);
SecCertificateRef SecCertificateCreateWithData(const void *allocator, CFDataRef data);
CFStringRef SecCertificateCopySubjectSummary(SecCertificateRef certificate);
CFDataRef SecCertificateCopySerialNumberData(SecCertificateRef certificate, CFErrorRef *error);
SecPolicyRef SecPolicyCreateBasicX509(void);
int32_t SecIdentityCopyCertificate(SecIdentityRef identityRef, SecCertificateRef *certificateRef);
int32_t SecIdentityCopyPrivateKey(SecIdentityRef identityRef, SecKeyRef *privateKeyRef);
CFDictionaryRef SecPolicyCopyProperties(SecPolicyRef policyRef);

/* Test & standalone helpers */
SecKeyRef sec_stub_key_create(const char *label, uint32_t key_bits);
SecIdentityRef sec_stub_identity_create(const char *issuer_cn, SecKeyRef priv_key);
CFStringRef sec_stub_cfstring_create(const char *utf8);
const char *sec_stub_cfstring_cstr(CFStringRef str);
CFDataRef sec_stub_cfdata_create(const uint8_t *bytes, size_t len);
const uint8_t *sec_stub_cfdata_bytes(CFDataRef data);
size_t sec_stub_cfdata_length(CFDataRef data);
CFDictionaryRef sec_stub_cfdict_create(const CFStringRef *keys, const CFTypeRef *vals, size_t count);
CFTypeRef sec_stub_cfdict_get(CFDictionaryRef dict, CFStringRef key);
void sec_stub_cfrelease(CFTypeRef obj);
uint64_t sec_stub_logged_calls(void);

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_SECURITY_ADDITIONS_H */
