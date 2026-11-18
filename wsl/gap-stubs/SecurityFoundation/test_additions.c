#define _GNU_SOURCE
#include "sf_additions.h"

#include <assert.h>
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    /* 1. SFCertificateData DER parsing (Audit #3 top gap) */
    const uint8_t sample_der[] = {
        0x30, 0x36,
        0x02, 0x04, 0x11, 0x22, 0x33, 0x44,
        0x0C, 0x10, 'A', 'p', 'p', 'l', 'e', ' ', 'D', 'e', 'v', ' ', 'I', 's', 's', 'u', 'e', 'r',
        0x0C, 0x16, 'X', 'c', 'o', 'd', 'e', ' ', '2', '7', '.', '2', ' ', 'C', 'o', 'd', 'e', ' ', 'S', 'i', 'g', 'n', 'e', 'r'
    };
    SFCertificateDataRef cert = SFCertificateData_createWithDER(sample_der, sizeof(sample_der));
    assert(cert != NULL);
    assert(strcmp(SFCertificateData_issuerSummary(cert), "Apple Dev Issuer") == 0);
    assert(strcmp(SFCertificateData_subjectSummary(cert), "Xcode 27.2 Code Signer") == 0);
    size_t slen = 0;
    const uint8_t *sbytes = SFCertificateData_serialBytes(cert, &slen);
    assert(slen == 4 && sbytes[0] == 0x11 && sbytes[3] == 0x44);
    assert(SFCertificateData_isExpired(cert) == false);
    assert(SFCertificateData_trustStatus(cert) == 0);

    /* 2. SFAuthorization rights acquisition & invalidation */
    SFAuthorizationRef auth = SFAuthorization_authorization();
    assert(auth != NULL && SFAuthorization_authorizationRef(auth) != NULL);
    OSStatus err = -1;
    const char *rights[2] = { "com.apple.dt.Xcode.DeveloperTools", "system.privilege.taskport" };
    assert(SFAuthorization_obtainWithRights(auth, rights, 2, 0x3, &err) == true && err == 0);
    assert(SFAuthorization_hasRight(auth, "com.apple.dt.Xcode.DeveloperTools") == true);
    SFAuthorization_invalidateCredentials(auth);
    assert(SFAuthorization_hasRight(auth, "com.apple.dt.Xcode.DeveloperTools") == false);
    assert(SFAuthorization_authorizationRef(auth) == NULL);
    SFAuthorization_release(auth);

    /* 3. SFPasswordAssistant entropy & password suggestion */
    SFPasswordAssistantRef pwa = SFPasswordAssistant_sharedAssistant();
    assert(SFPasswordAssistant_qualityForPassword(pwa, "abc") < 0.35);
    char suggested[24];
    assert(SFPasswordAssistant_suggestPassword(pwa, 16, suggested, sizeof(suggested)) == true);
    assert(strlen(suggested) == 16);
    assert(SFPasswordAssistant_qualityForPassword(pwa, suggested) > 0.85);

    /* 4. SFCertificateView & SFChooseIdentityPanel */
    SFCertificateViewRef view = SFCertificateView_create();
    SFCertificateView_setCertificateData(view, cert);
    SFCertificateView_setEditableTrust(view, true);
    SFCertificateView_setDisplayDetails(view, true);
    assert(SFCertificateView_isEditable(view) == true);
    assert(SFCertificateView_isDisplayedDetails(view) == true);
    assert(SFCertificateView_saveTrustSettings(view) == 0);
    SFCertificateView_release(view);
    SFCertificateData_release(cert);

    SFChooseIdentityPanelRef panel = SFChooseIdentityPanel_sharedChooseIdentityPanel();
    void *fake_ids[2] = { (void *)0xCAFE1, (void *)0xCAFE2 };
    assert(SFChooseIdentityPanel_runModalForIdentities(panel, fake_ids, 2, "Choose Signing Identity") == 1);
    assert(SFChooseIdentityPanel_selectedIdentity(panel) == (void *)0xCAFE1);
    SFChooseIdentityPanel_setAlternateButtonTitle(panel, "Use Ad-Hoc");
    assert(strcmp(SFChooseIdentityPanel_alternateButtonTitle(panel), "Use Ad-Hoc") == 0);

    /* 5. Verify exported ObjC class symbols via dlsym */
    void *h = dlopen("./libSecurityFoundation_additions.so", RTLD_NOW);
    assert(h != NULL);
    const char *classes[5] = {
        "OBJC_CLASS_$_SFCertificateData",
        "OBJC_CLASS_$_SFAuthorization",
        "OBJC_CLASS_$_SFPasswordAssistant",
        "OBJC_CLASS_$_SFCertificateView",
        "OBJC_CLASS_$_SFChooseIdentityPanel",
    };
    for (int i = 0; i < 5; i++) {
        assert(dlsym(h, classes[i]) != NULL);
    }
    dlclose(h);

    assert(sf_stub_logged_calls() >= 10);
    printf("PASS: SecurityFoundation.framework gap-stubs verified (%llu logged calls, 5 ObjC classes + C surface).\n",
           (unsigned long long)sf_stub_logged_calls());
    return 0;
}
