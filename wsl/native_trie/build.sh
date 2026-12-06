#!/bin/bash
# Build the Rust export-trie library (WSL root) and put it where dyld_cache.py looks (native_trie/target/release/liblumenwing_trie.so).
# Uses Lumenwing's existing Rust toolchain (the Metal bridge's) unless cargo is already on PATH. No crates are downloaded.
set -eu
S=/root/macrun-prof/metal-scout.aLdEY5
command -v cargo >/dev/null || export CARGO_HOME=$S/cargo RUSTUP_HOME=$S/toolchains PATH=$S/cargo/bin:$PATH
cd "$(dirname "$0")"; T=${TARGET_DIR:-/root/macrun-prof/native-trie-target}
cargo build --release --offline --target-dir $T
mkdir -p target/release && cp $T/release/liblumenwing_trie.so target/release/
