#!/bin/bash
# Builds and installs Darling (macOS translation layer) inside WSL Ubuntu 24.04.
set -euxo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y cmake automake clang-15 bison flex libfuse-dev libudev-dev pkg-config \
  libc6-dev-i386 gcc-multilib libcairo2-dev libgl1-mesa-dev curl libglu1-mesa-dev libtiff-dev \
  libfreetype6-dev git git-lfs libelf-dev libxml2-dev libegl1-mesa-dev libfontconfig1-dev libbsd-dev \
  libxrandr-dev libxcursor-dev libgif-dev libavutil-dev libpulse-dev libavformat-dev libavcodec-dev \
  libswresample-dev libdbus-1-dev libxkbfile-dev libssl-dev libstdc++-12-dev llvm-15-dev lld-15 \
  python3 fuse ninja-build libcap2-bin libvulkan-dev
cd /root
if [ ! -d darling/.git ]; then
  git clone --recursive --depth 1 --shallow-submodules https://github.com/darlinghq/darling.git
else
  cd darling && git submodule update --init --recursive --depth 1 && cd ..
fi
cd darling && git lfs install && git lfs pull || true
mkdir -p build && cd build
# No CMAKE_BUILD_TYPE: Darling expects its default. objc4 hard-codes
# OBJC_IS_DEBUG_BUILD=1, and Release's NDEBUG makes DEBUG=0 -> "#error mismatch
# in debug-ness macros". If an older configure set Release, start clean.
if grep -q 'CMAKE_BUILD_TYPE:STRING=Release' CMakeCache.txt 2>/dev/null; then rm -rf ./*; fi
cmake .. -G Ninja -DCMAKE_C_COMPILER=clang-15 -DCMAKE_CXX_COMPILER=clang++-15
# 4 jobs: WSL gets about 8 GB, and the PC has to stay usable meanwhile.
ninja -j4
ninja install
echo DARLING_BUILD_DONE
