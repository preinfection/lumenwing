#ifndef LUMENWING_SF_ADDITIONS_H
#define LUMENWING_SF_ADDITIONS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef int32_t OSStatus;
typedef uint32_t AuthorizationFlags;
typedef struct AuthorizationOpaqueRef *AuthorizationRef;

typedef struct SFCertificateDataObj *SFCertificateDataRef;
typedef struct SFAuthorizationObj *SFAuthorizationRef;
typedef struct SFPasswordAssistantObj *SFPasswordAssistantRef;
typedef struct SFCertificateViewObj *SFCertificateViewRef;
typedef struct SFChooseIdentityPanelObj *SFChooseIdentityPanelRef;

/* Exported Objective-C class symbols (Audit Rank #3 + Phase 3 UI/Auth classes) */
extern struct SFObjCClassStub OBJC_CLASS_$_SFCertificateData;
extern struct SFObjCClassStub OBJC_METACLASS_$_SFCertificateData;
extern struct SFObjCClassStub OBJC_CLASS_$_SFAuthorization;
extern struct SFObjCClassStub OBJC_METACLASS_$_SFAuthorization;
extern struct SFObjCClassStub OBJC_CLASS_$_SFPasswordAssistant;
extern struct SFObjCClassStub OBJC_METACLASS_$_SFPasswordAssistant;
extern struct SFObjCClassStub OBJC_CLASS_$_SFCertificateView;
extern struct SFObjCClassStub OBJC_METACLASS_$_SFCertificateView;
extern struct SFObjCClassStub OBJC_CLASS_$_SFChooseIdentityPanel;
extern struct SFObjCClassStub OBJC_METACLASS_$_SFChooseIdentityPanel;

/* 1. SFCertificateData (Audit #3 top gap: DER parsing + subject/issuer/serial/trust) */
SFCertificateDataRef SFCertificateData_createWithDER(const uint8_t *der, size_t len);
const char *SFCertificateData_subjectSummary(SFCertificateDataRef cert);
const char *SFCertificateData_issuerSummary(SFCertificateDataRef cert);
const uint8_t *SFCertificateData_serialBytes(SFCertificateDataRef cert, size_t *out_len);
bool SFCertificateData_isExpired(SFCertificateDataRef cert);
uint32_t SFCertificateData_trustStatus(SFCertificateDataRef cert);
void SFCertificateData_release(SFCertificateDataRef cert);

/* 2. SFAuthorization (AuthorizationRef rights & credential session management) */
SFAuthorizationRef SFAuthorization_authorization(void);
SFAuthorizationRef SFAuthorization_initWithFlags(AuthorizationFlags flags);
bool SFAuthorization_obtainWithRight(SFAuthorizationRef auth, const char *right_name, AuthorizationFlags flags, OSStatus *out_err);
bool SFAuthorization_obtainWithRights(SFAuthorizationRef auth, const char *const *right_names, size_t count, AuthorizationFlags flags, OSStatus *out_err);
bool SFAuthorization_hasRight(SFAuthorizationRef auth, const char *right_name);
AuthorizationRef SFAuthorization_authorizationRef(SFAuthorizationRef auth);
void SFAuthorization_invalidateCredentials(SFAuthorizationRef auth);
void SFAuthorization_release(SFAuthorizationRef auth);

/* 3. SFPasswordAssistant (Password entropy, quality score & deterministic suggestion) */
SFPasswordAssistantRef SFPasswordAssistant_sharedAssistant(void);
double SFPasswordAssistant_entropyForPassword(SFPasswordAssistantRef assistant, const char *password);
double SFPasswordAssistant_qualityForPassword(SFPasswordAssistantRef assistant, const char *password);
bool SFPasswordAssistant_suggestPassword(SFPasswordAssistantRef assistant, size_t length, char *out_buf, size_t buf_sz);

/* 4. SFCertificateView (Certificate inspection & trust toggle state) */
SFCertificateViewRef SFCertificateView_create(void);
void SFCertificateView_setCertificateData(SFCertificateViewRef view, SFCertificateDataRef cert);
SFCertificateDataRef SFCertificateView_certificateData(SFCertificateViewRef view);
void SFCertificateView_setDisplayTrust(SFCertificateViewRef view, bool display);
bool SFCertificateView_isDisplayedTrust(SFCertificateViewRef view);
void SFCertificateView_setEditableTrust(SFCertificateViewRef view, bool editable);
bool SFCertificateView_isEditable(SFCertificateViewRef view);
void SFCertificateView_setDisplayDetails(SFCertificateViewRef view, bool details);
bool SFCertificateView_isDisplayedDetails(SFCertificateViewRef view);
OSStatus SFCertificateView_saveTrustSettings(SFCertificateViewRef view);
void SFCertificateView_release(SFCertificateViewRef view);

/* 5. SFChooseIdentityPanel (Modal / sheet identity selection for Xcode signing UI) */
SFChooseIdentityPanelRef SFChooseIdentityPanel_sharedChooseIdentityPanel(void);
int SFChooseIdentityPanel_runModalForIdentities(SFChooseIdentityPanelRef panel, void *const *identities, size_t count, const char *message);
void *SFChooseIdentityPanel_selectedIdentity(SFChooseIdentityPanelRef panel);
void SFChooseIdentityPanel_setAlternateButtonTitle(SFChooseIdentityPanelRef panel, const char *title);
const char *SFChooseIdentityPanel_alternateButtonTitle(SFChooseIdentityPanelRef panel);
void SFChooseIdentityPanel_setShowsHelp(SFChooseIdentityPanelRef panel, bool shows_help);
bool SFChooseIdentityPanel_showsHelp(SFChooseIdentityPanelRef panel);

uint64_t sf_stub_logged_calls(void);

#ifdef __cplusplus
}
#endif

#endif /* LUMENWING_SF_ADDITIONS_H */
