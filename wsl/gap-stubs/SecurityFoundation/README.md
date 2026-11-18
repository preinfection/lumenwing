# SecurityFoundation.framework Gap Stubs (`wsl/gap-stubs/SecurityFoundation`)

Implements `SFCertificateData` (Audit Rank `#3`, `89` transitive Xcode Mach-O references) plus the four common Xcode signing/UI classes (`SFAuthorization`, `SFPasswordAssistant`, `SFCertificateView`, `SFChooseIdentityPanel`) with exported `OBJC_CLASS_$_*` / `OBJC_METACLASS_$_*` symbols, automatic `libobjc` runtime registration when loaded in Darling, X.509 DER subject/issuer/serial parsing, rights session tracking, and password entropy/suggestion scoring.

## Build & Test

```bash
make test
```
