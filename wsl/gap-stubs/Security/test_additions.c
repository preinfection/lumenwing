#define _GNU_SOURCE
#include "security_additions.h"

#include <assert.h>
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    /* 1. Verify all 6 missing CFStringRef constants carry Apple values */
    assert(strcmp(sec_stub_cfstring_cstr(kSecEKUServerAuth), "1.3.6.1.5.5.7.3.1") == 0);
    assert(sec_stub_cfstring_cstr(kSecCSRBasicConstraintsCA) != NULL);
    assert(sec_stub_cfstring_cstr(kSecCertificateExtendedKeyUsage) != NULL);
    assert(sec_stub_cfstring_cstr(kSecCertificateLifetime) != NULL);
    assert(sec_stub_cfstring_cstr(kSecCertificateSerialNumber) != NULL);
    assert(sec_stub_cfstring_cstr(kSecSubjectAltNameIPAddress) != NULL);

    /* 2. Self-signed certificate generation with custom serial & IP SAN */
    SecKeyRef key = sec_stub_key_create("XcodeLocalSigningKey", 256);
    uint8_t custom_serial[6] = {0x01, 0x23, 0x45, 0x67, 0x89, 0xAB};
    CFDataRef serial_data = sec_stub_cfdata_create(custom_serial, sizeof(custom_serial));
    CFStringRef ip_san = sec_stub_cfstring_create("127.0.0.1");
    CFStringRef pkeys[2] = { kSecCertificateSerialNumber, kSecSubjectAltNameIPAddress };
    CFTypeRef pvals[2] = { serial_data, ip_san };
    CFDictionaryRef params = sec_stub_cfdict_create(pkeys, pvals, 2);
    CFStringRef subj = sec_stub_cfstring_create("Apple Development: Local Tester");

    CFErrorRef err = NULL;
    SecCertificateRef self_cert = SecGenerateSelfSignedCertificateWithError(
        (CFArrayRef)subj, params, key, &err);
    assert(self_cert != NULL && err == NULL);
    assert(SecGenerateSelfSignedCertificateWithError(NULL, NULL, NULL, &err) == NULL);

    CFDataRef der = SecCertificateCopyData(self_cert);
    assert(der != NULL && sec_stub_cfdata_length(der) > 40);
    assert(sec_stub_cfdata_bytes(der)[0] == 0x30); /* ASN.1 SEQUENCE */

    SecCertificateRef reimported = SecCertificateCreateWithData(NULL, der);
    assert(reimported != NULL);
    sec_stub_cfrelease(reimported);
    assert(SecCertificateCreateWithData(NULL, NULL) == NULL);

    CFDataRef got_serial = SecCertificateCopySerialNumberData(self_cert, NULL);
    assert(sec_stub_cfdata_length(got_serial) == 6);
    assert(memcmp(sec_stub_cfdata_bytes(got_serial), custom_serial, 6) == 0);

    CFStringRef summary = SecCertificateCopySubjectSummary(self_cert);
    assert(strcmp(sec_stub_cfstring_cstr(summary), "Apple Development: Local Tester") == 0);

    /* 3. Identity-signed leaf certificate */
    SecIdentityRef issuer = sec_stub_identity_create("Apple Worldwide Developer Relations", key);
    SecKeyRef leaf_pub = sec_stub_key_create("LeafPublicKey", 256);
    SecCertificateRef leaf_cert = SecIdentitySignCertificateWithParameters(
        issuer, (CFArrayRef)subj, leaf_pub, params, &err);
    assert(leaf_cert != NULL && err == NULL);

    /* 4. External Developer Optional Expiry & BasicX509 Policies + SecIdentityCopy* */
    SecPolicyRef pol = SecPolicyCreateAppleExternalDeveloperOptionalExpiry();
    assert(pol != NULL);
    CFDictionaryRef pol_props = SecPolicyCopyProperties(pol);
    assert(pol_props != NULL);

    SecPolicyRef x509_pol = SecPolicyCreateBasicX509();
    assert(x509_pol != NULL);
    sec_stub_cfrelease(x509_pol);

    SecCertificateRef id_cert = NULL;
    SecKeyRef id_key = NULL;
    assert(SecIdentityCopyCertificate(issuer, &id_cert) == 0 && id_cert != NULL);
    assert(SecIdentityCopyPrivateKey(issuer, &id_key) == 0 && id_key == key);
    sec_stub_cfrelease(id_cert);
    sec_stub_cfrelease(id_key);

    /* 5. SecTransform sign + verify round-trip */
    const uint8_t msg[] = "preinfection made THIS.xcodeproj";
    CFDataRef msg_data = sec_stub_cfdata_create(msg, sizeof(msg) - 1);
    SecTransformRef sign_tf = SecSignTransformCreate(key, NULL);
    assert(SecTransformSetAttribute(sign_tf, kSecTransformInputAttributeName, msg_data, NULL));
    CFDataRef sig = (CFDataRef)SecTransformExecute(sign_tf, NULL);
    assert(sig != NULL && sec_stub_cfdata_length(sig) == 32);

    SecTransformRef ver_tf = SecVerifyTransformCreate(key, sig, NULL);
    assert(SecTransformSetAttribute(ver_tf, kSecTransformInputAttributeName, msg_data, NULL));
    CFStringRef ver_ok = (CFStringRef)SecTransformExecute(ver_tf, NULL);
    assert(strcmp(sec_stub_cfstring_cstr(ver_ok), "true") == 0);

    /* 6. Verify all 9 Xcode-missing exports via dlsym */
    void *h = dlopen("./libSecurity_additions.so", RTLD_NOW);
    assert(h != NULL);
    const char *syms[9] = {
        "SecGenerateSelfSignedCertificateWithError",
        "SecIdentitySignCertificateWithParameters",
        "SecPolicyCreateAppleExternalDeveloperOptionalExpiry",
        "kSecCSRBasicConstraintsCA",
        "kSecCertificateExtendedKeyUsage",
        "kSecCertificateLifetime",
        "kSecCertificateSerialNumber",
        "kSecEKUServerAuth",
        "kSecSubjectAltNameIPAddress",
    };
    for (int i = 0; i < 9; i++) {
        assert(dlsym(h, syms[i]) != NULL);
    }
    dlclose(h);

    sec_stub_cfrelease(ver_ok);
    sec_stub_cfrelease(ver_tf);
    sec_stub_cfrelease(sig);
    sec_stub_cfrelease(sign_tf);
    sec_stub_cfrelease(msg_data);
    sec_stub_cfrelease(pol_props);
    sec_stub_cfrelease(pol);
    sec_stub_cfrelease(leaf_cert);
    sec_stub_cfrelease(leaf_pub);
    sec_stub_cfrelease(issuer);
    sec_stub_cfrelease(summary);
    sec_stub_cfrelease(got_serial);
    sec_stub_cfrelease(der);
    sec_stub_cfrelease(self_cert);
    sec_stub_cfrelease(subj);
    sec_stub_cfrelease(params);
    sec_stub_cfrelease(ip_san);
    sec_stub_cfrelease(serial_data);
    sec_stub_cfrelease(key);

    assert(sec_stub_logged_calls() >= 10);
    printf("PASS: Security.framework gap-stubs verified (%llu logged calls, 9/9 missing Xcode symbols + SecTransform).\n",
           (unsigned long long)sec_stub_logged_calls());
    return 0;
}
