# `libAppleArchive` Gap Additions (`wsl/gap-stubs/libAppleArchive`)

Implements `/usr/lib/libAppleArchive.dylib` (`232 / 232` exported symbols from `MacOSX27.2.sdk/usr/lib/libAppleArchive.tbd` plus `8` convenience/index entrypoints: `AAByteStreamCreateWithMemoryBuffer`, `AAArchiveStreamCreate`, `AAEntryIndex*`).

Unblocks `DebugSymbolsDT.framework` (`dlopen` startup blocker on Xcode's load graph, `106` transitive Xcode binaries) as well as `AppleArchive.framework` / `libswiftAppleArchive.dylib` consumers (`DVTDownloads`, `ba-serve`, `ba-package`, `CoreDevice`, `CoreSimulator`).

## What Is Implemented
- **Real `.aar` (`AA01` / `YAA1`) Binary Container Format:**
  - `AAHeader`: `Create`, `CreateWithPath`, `CreateWithEncodedData`, `Clone`, `Assign`, `SetField*` / `GetField*` (`FLAG`, `UINT` 1/2/4/8B, `STRING`, `HASH`, `TIMESPEC`, `BLOB` 2/4/8B), `GetPayloadSize`, `GetEncodedData` / `Size`.
  - `AAFieldKeySet`: `Create`, `CreateWithString`, `Clone`, `InsertKey`, `RemoveKey`, `ContainsKey`, `Serialize`, set algebra (`InsertKeySet`, `RemoveKeySet`, `SelectKeySet`).
- **Byte & Compression Streams (`AAByteStream`):**
  - Memory (`AAByteStreamCreateWithMemoryBuffer`, `AAMemoryInputStreamOpen`, `AAMemoryOutputStreamOpen`, `AAMemoryOutputStreamCloseWithSize`), File (`FD` & `Path`), Temp, Pipe, Custom callbacks, and `ZLIB` / `LZMA` `AACompressionOutputStreamOpen` + `AADecompressionInputStreamOpen`.
- **Archive Streams & Directory Extraction (`AAArchiveStream`, `AAPathList`, `AAEntryIndex`):**
  - `AAArchiveStreamCreate`, `AAEncodeArchiveOutputStreamOpen`, `AADecodeArchiveInputStreamOpen`, `AAExtractArchiveOutputStreamOpen` (with path-traversal containment guards), `AAArchiveStreamWritePathList`, `AAArchiveStreamProcess`, and `AAEntryIndex*`.
- **Complete `.tbd` Export Parity (`232 / 232`):** Includes `AAEntryXATBlob*`, `AAEntryACLBlob*`, `AAEntryYECBlob*`, `AAByteRange*`, and `AEA*` (`AppleEncryptedArchive`) entry points.

## Build & Test
```bash
make test
```
