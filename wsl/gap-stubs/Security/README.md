# Security.framework Gap Stubs (`wsl/gap-stubs/Security`)

Implements all **9** missing `Security.framework` symbols imported by Xcode 27.2 (Audit Rank `#15`, `208` transitive / `24` direct Xcode Mach-O references), plus companion `SecTransform`, `SecCertificate`, and `SecPolicy` signing/verification helpers:

- `SecGenerateSelfSignedCertificateWithError` (generates ASN.1 DER X.509v3 self-signed certificates honoring `kSecCertificateSerialNumber` and `kSecSubjectAltNameIPAddress`)
- `SecIdentitySignCertificateWithParameters`
- `SecPolicyCreateAppleExternalDeveloperOptionalExpiry` (`OID 1.2.840.113635.100.6.1.12`)
- `kSecCSRBasicConstraintsCA`, `kSecCertificateExtendedKeyUsage`, `kSecCertificateLifetime`, `kSecCertificateSerialNumber`, `kSecEKUServerAuth`, `kSecSubjectAltNameIPAddress`
- `SecSignTransformCreate`, `SecVerifyTransformCreate`, `SecDigestTransformCreate`, `SecTransformSetAttribute`, `SecTransformGetAttribute`, `SecTransformExecute`

## Build & Test

```bash
make test
```
