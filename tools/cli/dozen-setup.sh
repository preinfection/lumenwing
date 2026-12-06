#!/bin/bash
# Vulkan on the host GPU inside WSL2: Mesa's Dozen driver (Vulkan over WSL's D3D12, /dev/dxg + /usr/lib/wsl/lib/libd3d12.so).
# Ubuntu 24.04's mesa-vulkan-drivers has no Dozen, so this unpacks kisak-mesa's build into a private prefix (no system change).
# Measured 2026-12-06 on an Intel Iris Xe (i7-1165G7): vulkaninfo -> "Microsoft Direct3D12 (Intel(R) Iris(R) Xe Graphics)", driver
# Dozen, Mesa 26.3.1, Vulkan 1.2; Lumenwing's Metal bridge (steelbrain metal2vulkan) passes the no-copy sub-range check on it
# (65536 of 65536 bytes). Dozen lacks VK_EXT_external_memory_host, so the bridge takes its copying path.
# Use: LUMENWING_VK_DRIVER_FILES=$P/dzn_icd.json LUMENWING_VK_LIBRARY_PATH=$P/root/usr/lib/x86_64-linux-gnu:/usr/lib/wsl/lib with
# tools/cli/run_tool.py --sim-metal (lavapipe, on the CPU, stays the default).
set -eu
P=${1:-/root/macrun-tools/mesa-kisak}; V=${MESA_VERSION:-26.3.1~kisak3~n}
mkdir -p $P/deb; cd $P/deb
f="mesa-vulkan-drivers_${V}_amd64.deb"
[ -f "$f" ] || curl -sSL --fail -o "$f" "https://ppa.launchpadcontent.net/kisak/kisak-mesa/ubuntu/pool/main/m/mesa/$(echo "$f" | sed 's/~/%7E/g')"
ls libdisplay-info1_*.deb >/dev/null 2>&1 || apt-get download libdisplay-info1
dpkg -x "$f" $P/root; dpkg -x libdisplay-info1_*.deb $P/root
L=$P/root/usr/lib/x86_64-linux-gnu
printf '{"file_format_version":"1.0.1","ICD":{"library_path":"%s/libvulkan_dzn.so","api_version":"1.1.363"}}\n' $L > $P/dzn_icd.json
LD_LIBRARY_PATH=$L:/usr/lib/wsl/lib VK_DRIVER_FILES=$P/dzn_icd.json vulkaninfo --summary 2>/dev/null | grep -E 'deviceName|driverName'
