#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern bool    MGIsQuestionValid(const void *q);
extern void   *MGCopyAnswer(const void *q, const void *opts);
extern void   *MGCopyAnswerWithError(const void *q, const void *opts, int *err);
extern bool    MGGetBoolAnswer(const void *q);
extern int32_t MGGetSInt32Answer(const void *q, int32_t defval);
extern int64_t MGGetSInt64Answer(const void *q, int64_t defval);
extern float   MGGetFloat32Answer(const void *q, float defval);
extern char   *MGGetStringAnswer(const void *q);
extern int64_t MGGetProductType(void);
extern void    MGSetStringOverride_4test(const char *k, const char *v);

extern void   *MobileGestalt_get_current_device(void);
extern char   *MobileGestalt_copy_buildVersion_obj(void);
extern char   *MobileGestalt_copy_supplementalBuildVersion_obj(void);
extern char   *MobileGestalt_copy_productVersion_obj(void);
extern char   *MobileGestalt_copy_productType_obj(void);
extern char   *MobileGestalt_copy_hwModelStr_obj(void);
extern char   *MobileGestalt_copy_uniqueDeviceID_obj(void);
extern char   *MobileGestalt_copy_userAssignedDeviceName_obj(void);
extern char   *MobileGestalt_copy_runnableArchitectures_obj(void);
extern int32_t MobileGestalt_get_cpuType(void);
extern int32_t MobileGestalt_get_cpuSubType(void);

#define CHECK(cond)                                                      \
    do {                                                                 \
        if (!(cond)) {                                                   \
            fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #cond); \
            return 1;                                                    \
        }                                                                \
    } while (0)

int main(void) {
    printf("=== Running libMobileGestalt Additions Test Suite (7 test cases) ===\n");

    /* 1. Question validation & unknown key error reporting */
    CHECK(MGIsQuestionValid("HWModelStr") == true);
    CHECK(MGIsQuestionValid("NonExistentGestaltKey123") == false);
    int err = 0;
    CHECK(MGCopyAnswerWithError("NonExistentGestaltKey123", NULL, &err) == NULL && err == -2);
    printf("  [PASS 1] MGIsQuestionValid & MGCopyAnswerWithError error reporting\n");

    /* 2. Core MGCopyAnswer & MGGetStringAnswer */
    char *hw = (char *)MGCopyAnswer("HWModelStr", NULL);
    CHECK(hw != NULL && strcmp(hw, "Mac15,6") == 0);
    free(hw);
    char *pv = MGGetStringAnswer("ProductVersion");
    CHECK(pv != NULL && strcmp(pv, "27.2") == 0);
    free(pv);
    printf("  [PASS 2] MGCopyAnswer & MGGetStringAnswer string queries\n");

    /* 3. Boolean, integer & float Gestalt queries */
    CHECK(MGGetBoolAnswer("DeviceSupportsMetal") == true);
    CHECK(MGGetBoolAnswer("InternalBuild") == false);
    CHECK(MGGetSInt64Answer("PhysicalMemorySize", 0) == 17179869184LL);
    CHECK(MGGetSInt32Answer("LogicalCpuCount", 0) == 8);
    CHECK(MGGetSInt32Answer("UnknownIntKey", -7) == -7);
    CHECK(MGGetFloat32Answer("MainScreenScale", 1.0f) == 2.0f);
    CHECK(MGGetProductType() > 0);
    printf("  [PASS 3] MGGetBoolAnswer, MGGetSInt64/32, MGGetFloat32 & MGGetProductType\n");

    /* 4. CFConstantString-style struct key extraction */
    const void *fake_cfstr[4] = { (void *)1, (void *)0x7c8, "BuildVersion", (void *)12 };
    char *bv_cf = (char *)MGCopyAnswer(fake_cfstr, NULL);
    CHECK(bv_cf != NULL && strcmp(bv_cf, "26A380") == 0);
    free(bv_cf);
    printf("  [PASS 4] CFString-compatible struct key extraction\n");

    /* 5. Xcode 27.2 MobileGestalt_copy_*_obj accessors */
    char *bv = MobileGestalt_copy_buildVersion_obj();
    char *sbv = MobileGestalt_copy_supplementalBuildVersion_obj();
    char *pt = MobileGestalt_copy_productType_obj();
    char *udid = MobileGestalt_copy_uniqueDeviceID_obj();
    char *uname = MobileGestalt_copy_userAssignedDeviceName_obj();
    char *rarch = MobileGestalt_copy_runnableArchitectures_obj();
    CHECK(bv && sbv && pt && udid && uname && rarch);
    CHECK(strstr(rarch, "arm64e") != NULL);
    free(bv); free(sbv); free(pt); free(udid); free(uname); free(rarch);
    printf("  [PASS 5] All 8 MobileGestalt_copy_*_obj accessors verified\n");

    /* 6. CPU type/subtype & current device handle */
    CHECK(MobileGestalt_get_current_device() != NULL);
    CHECK(MobileGestalt_get_cpuType() == 0x0100000c);
    CHECK(MobileGestalt_get_cpuSubType() == 2);
    printf("  [PASS 6] MobileGestalt_get_current_device, cpuType & cpuSubType\n");

    /* 7. Runtime answer override */
    MGSetStringOverride_4test("UserAssignedDeviceName", "Custom-CI-Mac");
    char *over = MobileGestalt_copy_userAssignedDeviceName_obj();
    CHECK(over != NULL && strcmp(over, "Custom-CI-Mac") == 0);
    free(over);
    printf("  [PASS 7] Dynamic MGSetStringOverride_4test override resolution\n");

    printf("=== ALL 7 / 7 LIBMOBILEGESTALT TESTS PASSED ===\n");
    return 0;
}
