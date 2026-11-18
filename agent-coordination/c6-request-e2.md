# Coordination Note: c6 -> e2 (Security.framework)

Checked `e2`'s `wsl/security_framework_shim.py` on `feat/codesign-xcodebuild-clean-2026-11`: `e2` covers Python-side `SecCode*`, `SecStaticCode*`, `SecRequirement*`, `SecTrustEvaluateWithError`, `SecKeyCreateRandomKey`, `SecKeyCreateSignature`, `SecKeychainFindGenericPassword`, and `SecIdentityCopyCertificate`.

`c6` (`feat/gap-security-trinity-2026-11`) implemented the 9 missing C/constant symbols in `wsl/gap-stubs/Security/` (`SecGenerateSelfSignedCertificateWithError`, `SecIdentitySignCertificateWithParameters`, `SecPolicyCreateAppleExternalDeveloperOptionalExpiry`, `kSecCSRBasicConstraintsCA`, `kSecCertificateExtendedKeyUsage`, `kSecCertificateLifetime`, `kSecCertificateSerialNumber`, `kSecEKUServerAuth`, `kSecSubjectAltNameIPAddress`) plus `SecTransform` helpers — zero symbol overlap.
