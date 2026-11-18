# Security Trinity Framework Gap Stubs (`feat/gap-security-trinity-2026-11`)

## Overview

Xcode 27.2 links strongly against three security- and process-assertion frameworks that have missing or hollow `STUB:` exports in Darling (`c8` audit ranks `#3`, `#13`, and `#15`):

1. **`Security.framework` (`wsl/gap-stubs/Security/`)** — Audit Rank `#15` (`208` transitive / `24` direct Xcode Mach-O references; `9` missing Xcode symbols).
2. **`SecurityFoundation.framework` (`wsl/gap-stubs/SecurityFoundation/`)** — Audit Rank `#3` (`89` transitive Xcode Mach-O references; `SFCertificateData` hollow `STUB:` + UI/auth classes).
3. **`AssertionServices.framework` (`wsl/gap-stubs/AssertionServices/`)** — Audit Rank `#13` (`110` transitive Xcode Mach-O references; `BKSWatchdogAssertionCreateForPID` hollow `STUB:` + Simulator process-management classes).

## Coordination with `e2`

Inspected `e2`'s `feat/codesign-xcodebuild-clean-2026-11` (`wsl/security_framework_shim.py`): `e2` provides Python-side hooks for `SecCodeCopySelf`, `SecCodeCheckValidity`, `SecStaticCodeCreateWithPath`, `SecRequirementCreateWithString`, `SecTrustEvaluateWithError`, `SecKeyCreateRandomKey`, `SecKeyCreateSignature`, `SecKeychainFindGenericPassword`, and `SecIdentityCopyCertificate`. None of Xcode's 9 missing C/constant symbols (`SecGenerateSelfSignedCertificateWithError`, `SecIdentitySignCertificateWithParameters`, `SecPolicyCreateAppleExternalDeveloperOptionalExpiry`, `kSecCSRBasicConstraintsCA`, `kSecCertificateExtendedKeyUsage`, `kSecCertificateLifetime`, `kSecCertificateSerialNumber`, `kSecEKUServerAuth`, `kSecSubjectAltNameIPAddress`) or `SecTransform` helpers overlap with `e2`.

## Coverage Summary

| Framework | Target Directory | Symbols & Classes Implemented | Verification |
|---|---|---|---|
| `Security.framework` | `wsl/gap-stubs/Security/` | All 9 missing Xcode symbols + `SecSignTransformCreate`, `SecVerifyTransformCreate`, `SecDigestTransformCreate`, `SecTransformSetAttribute`, `SecTransformGetAttribute`, `SecTransformExecute`, `SecCertificateCopyData`, `SecCertificateCopySubjectSummary`, `SecCertificateCopySerialNumberData`, `SecPolicyCopyProperties` (X.509v3 ASN.1 DER generator) | `make test` (`PASS`) |
| `SecurityFoundation.framework` | `wsl/gap-stubs/SecurityFoundation/` | `SFCertificateData`, `SFAuthorization`, `SFPasswordAssistant`, `SFCertificateView`, `SFChooseIdentityPanel` (`OBJC_CLASS_$_*` exports + `libobjc` registration + DER parser + rights tracker + Shannon password entropy & generator) | `make test` (`PASS`) |
| `AssertionServices.framework` | `wsl/gap-stubs/AssertionServices/` | `BKSWatchdogAssertionCreateForPID` + `BKSProcessAssertion`, `BKSApplication`, `BKSApplicationStateMonitor`, `RBSProcessHandle` | `make test` (`PASS`) |
