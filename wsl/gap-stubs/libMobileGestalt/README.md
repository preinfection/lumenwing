# `libMobileGestalt.dylib` Gap Additions (`wsl/gap-stubs/libMobileGestalt`)

Substantive MobileGestalt hardware & OS capability query engine for Xcode 27.2, implementing all 11 missing `MobileGestalt_*` symbols and replacing all 4 `STUB:` `MG*` functions:

- `MGCopyAnswer`, `MGCopyAnswerWithError`, `MGIsQuestionValid`, `MGGetBoolAnswer`, `MGGetSInt32Answer`, `MGGetSInt64Answer`, `MGGetFloat32Answer`, `MGGetStringAnswer`, `MGGetProductType`
- `MobileGestalt_get_current_device`, `MobileGestalt_get_cpuType`, `MobileGestalt_get_cpuSubType`
- `MobileGestalt_copy_buildVersion_obj`, `MobileGestalt_copy_supplementalBuildVersion_obj`, `MobileGestalt_copy_productVersion_obj`, `MobileGestalt_copy_productType_obj`, `MobileGestalt_copy_hwModelStr_obj`, `MobileGestalt_copy_uniqueDeviceID_obj`, `MobileGestalt_copy_userAssignedDeviceName_obj`, `MobileGestalt_copy_runnableArchitectures_obj`

## Build & Verify

```bash
make -C wsl/gap-stubs/libMobileGestalt test
```

## Integration Notes

Compile into Darling's `src/libMobileGestalt` (`/usr/lib/libMobileGestalt.dylib`).
