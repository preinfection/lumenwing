# `libcompression` Gap Additions (`wsl/gap-stubs/libcompression`)

Implements `/usr/lib/libcompression.dylib` (`54 / 54` exported symbols from `MacOSX27.2.sdk/usr/lib/libcompression.tbd`, including all `7 / 7` symbols directly imported across `18` Xcode 27.2 bundled frameworks/tools such as `SymbolicationDT`, `LoggingSupportHost`, `LLDB`, `debugserver`, `GPUTools`, `DTXConnectionServices`, and `DNTDocumentationSupport`).

## What Is Implemented
- **Buffer API (`compression_encode_buffer`, `compression_decode_buffer`, `compression_*_scratch_buffer_size`):**
  - `COMPRESSION_ZLIB` (`0x205` raw deflate) and `0x505` (RFC1950 zlib) via `libz`
  - `COMPRESSION_LZMA` (`0x306` XZ/LZMA2 preset 6) via `liblzma`
  - `COMPRESSION_LZ4` (`0x100` Apple `bv41`/`bv4-`/`bv4$` framed blocks) and `COMPRESSION_LZ4_RAW` (`0x101` raw LZ4 block)
  - `COMPRESSION_LZFSE` (`0x801` `bvx-`/`bvx$` container + runtime `dlsym` delegation to Darling `liblzfse` when loaded) and `COMPRESSION_LZVN` (`0x900`)
- **Streaming Lifecycle (`compression_stream_init`, `compression_stream_init_with_state_buffer`, `compression_stream_reinit`, `compression_stream_process`, `compression_stream_destroy`, `compression_stream_get_*_state_size`, `compression_stream_is_state_valid`, `compression_stream_identify_algorithm`):**
  - Full arbitrary-chunk streaming encode/decode across `ZLIB`, `LZMA`, `LZ4`, and `LZFSE`.
- **Full `.tbd` Export Parity (`54 / 54`):** Includes working `zero_coder_encode` / `zero_coder_decode` RLE plus link-compatible stubs for private `cosl_*`, `cosmix_*`, `touchpad*`, and `yzip_*` entry points.

## Build & Test
```bash
make test
```
