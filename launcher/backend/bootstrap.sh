#!/usr/bin/env bash
# Run as root inside a new Ubuntu-24.04 WSL2 instance, from this checkout.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $EUID == 0 && $(uname -m) == x86_64 && -f /sys/fs/cgroup/cgroup.controllers ]] ||
  { echo 'Requires x86_64 WSL 2, cgroups v2 and root.' >&2; exit 1; }
source /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 ]] || { echo 'Expected Ubuntu 24.04.' >&2; exit 1; }
apt-get update
apt-get install -y build-essential python3-dev python3-pip python3-numpy python3-pil clang-15 lld-15 g++-mingw-w64-x86-64-posix \
  curl openssl ca-certificates xz-utils pkg-config liblzma-dev libicu-dev libxml2-dev libcurl4-openssl-dev poppler-utils iproute2 libzstd1 git ninja-build cmake \
  libfuse3-dev fuse3 libbz2-dev libattr1-dev zlib1g-dev libssl-dev
tools=/root/macrun-tools
mkdir -p "$tools" /root/macrun-prof
if [[ ! -e "$tools/arm64-deps" ]]; then
  deps=$(mktemp -d "$tools/.lw-deps-XXXXXXXX")
  python3 -m pip install --only-binary=:all: --target "$deps" -r wsl/arm64-experiment-requirements.txt
  mv -T "$deps" "$tools/arm64-deps"
fi
test -e "$tools/arm64-deps/unicorn/__init__.py"
suffix=$(python3-config --extension-suffix)
if [[ ! -e "wsl/arm64_task_link_native_v2$suffix" || ! -e "wsl/arm64_dict_watch$suffix" ]]; then
  build=$(mktemp -d "$tools/.lw-helpers-XXXXXXXX")
  python3 -B tools/simulator/build_task_link_native.py --output-directory "$build"
  for module in "$build"/*"$suffix"; do
    cp -n "$module" wsl/
  done
  python3 -B tools/simulator/kernel_options.py --cached-sweeps
fi
if [[ ! -x "$tools/ipsw-v3.1.741/ipsw" ]]; then
  mkdir -p "$tools/ipsw-v3.1.741"
  archive=$(mktemp "$tools/ipsw-v3.1.741/ipsw-XXXXXXXX")
  curl -fL --proto '=https' --proto-redir '=https' -o "$archive" \
    https://github.com/blacktop/ipsw/releases/download/v3.1.741/ipsw_3.1.741_linux_x86_64.tar.gz
  echo "992a93c708861c14118ebd69c3493d2f5d0af08f57fb345839630ece3e227b20  $archive" | sha256sum -c -
  tar -xzf "$archive" -C "$tools/ipsw-v3.1.741" ipsw
fi
if [[ ! -d "$tools/apfs-fuse" ]]; then
  git clone https://github.com/sgan81/apfs-fuse.git "$tools/apfs-fuse"
  git -C "$tools/apfs-fuse" checkout --detach 66b86bd525e8cb90f9012543be89b1f092b75cf3
  git -C "$tools/apfs-fuse" submodule update --init --recursive
fi
if [[ ! -x "$tools/apfs-fuse/build/apfs-fuse" ]]; then
  [[ $(git -C "$tools/apfs-fuse" rev-parse HEAD) == 66b86bd525e8cb90f9012543be89b1f092b75cf3 ]]
  cmake -S "$tools/apfs-fuse" -B "$tools/apfs-fuse/build" -G Ninja -DCMAKE_BUILD_TYPE=Release
  cmake --build "$tools/apfs-fuse/build" --target apfs-fuse -j2
fi
echo 'Ready for the included native runtime and your Xcode archive.'

