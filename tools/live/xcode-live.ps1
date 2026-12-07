<#
Open real Xcode 27.2 under Lumenwing in a native Windows window, on this checkout's kernel (all current fixes), for a person to use.

  .\tools\live\xcode-live.ps1 [-Dark] [-Minutes 60] [-Name xcode-1] [-BinDir <folder with the built Windows DLLs>]

What runs: windows/native_metal_server.py (Metal on the Windows Vulkan driver, DXGI window, mouse/keyboard back to WSL) and, in WSL,
tools/live/launch-labelled-live.py -> capture-profiled-source.py (Xcode on the Dynarmic CPU) + render-native-window-live.py
(QuartzCore commits replayed and sent to the window) + wsl/arm64_input_stream.py (input). Interactive: no scripted input.
-Dark launches Xcode with "-AppleInterfaceStyle Dark" (argument-domain default; saved preferences are not needed).

Limits (2026-12-06): the renderer follows Xcode's first window (the 480x632 first-launch window); later windows are not shown yet.
Built Windows pieces (xnu_m2v_gpu_present.dll, macrun_native_viewer_gpu.dll, the shader cache) come from -BinDir, by default the
folder where they were built in November. Runtime files go to ..\lumenwing-runs\live\<Name>, outside the repository.
#>
param(
    [ValidatePattern('^[a-z0-9-]+$')][string]$Name=('xcode-'+(Get-Date -Format 'MMdd-HHmmss')),
    [switch]$Dark,
    [switch]$FirstWindowOnly,
    [switch]$AcceptXcodeLicense,  # you accept Apple's Xcode licence: recorded as Xcode's Agree would, read from your Xcode (Agree itself needs an admin prompt Lumenwing does not offer yet)
    [switch]$GpuPresent,  # experimental swapchain presentation; 2026-12-06 its DLL pair answered "Device was not opened for GPU presentation"
    [ValidateRange(5,600)][int]$Minutes=60,
    [string]$BinDir='C:\Users\ekfb2\Documents\Codex\2026-11-27\files-mentioned-by-the-user-xcode\work'
)
$ErrorActionPreference='Stop'
$repo=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$run=Join-Path (Split-Path -Parent $repo) "lumenwing-runs\live\$Name"
if(Test-Path -LiteralPath $run){throw "Run folder exists: $run"}
New-Item -ItemType Directory -Force $run | Out-Null
$metalDll=if($GpuPresent){'xnu_m2v_gpu_present.dll'}else{'xnu_m2v_before_gpu_present.dll'}
$viewerDll=if($GpuPresent){'macrun_native_viewer_gpu.dll'}else{'macrun_native_viewer_direct.dll'}
foreach($f in $metalDll,$viewerDll){if(-not (Test-Path (Join-Path $BinDir $f))){throw "Missing $f in $BinDir"}}
function ToLinux([string]$p){(& wsl -d Ubuntu-24.04 -u root -- wslpath -u ($p.Replace('\','/'))).Trim()}
$runL=ToLinux $run;$repoL=ToLinux $repo
# Addresses: WSL's own (bound by the vblank clock and input relay) and Windows as WSL reaches it (the native server's).
$wslIp=((& wsl -d Ubuntu-24.04 -u root -- hostname -I).Trim() -split '\s+')[0]
$route=(& wsl -d Ubuntu-24.04 -u root -- ip route show default) -join ' '
$hostIp=if($route -match 'via (\d+\.\d+\.\d+\.\d+)'){$Matches[1]}else{''}
if($wslIp -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' -or $hostIp -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)'){throw "Unexpected WSL addresses $wslIp / $hostIp"}
$descriptor=Join-Path $run "$Name.json";$inputDescriptor=Join-Path $run "$Name-input.json";$clock=Join-Path $run "native-vblank-$Name.endpoint.json"
$seconds=$Minutes*60

# 1. The Windows side: Metal server + native window (GPU presentation), launched without a console.
$rust='C:/Users/ekfb2/.rustup/toolchains/1.98.1-x86_64-pc-windows-gnu/lib/rustlib/x86_64-pc-windows-gnu/bin'
$serverArgs=@("$repo\windows\native_metal_server.py",'--library',(Join-Path $BinDir $metalDll),
    '--descriptor',$descriptor,'--cache',(Join-Path $BinDir 'native-metal-replay-windows-1\shader-cache'),'--host',$hostIp,
    '--dll-directory',$rust,'--dll-directory',"$rust/self-contained")
if($GpuPresent){$serverArgs+='--gpu-presentation'}
$serverArgs+=@('--native-viewer-library',(Join-Path $BinDir $viewerDll),
    '--presentation-log',(Join-Path $run 'presentation.jsonl'),'--snapshot-directory',(Join-Path $run 'snapshots'),
    '--timing-descriptor-base',$clock,'--input-stream-descriptor',$inputDescriptor,'--input-log',(Join-Path $run 'input.jsonl'))
$env:LUMENWING_METAL_WORKER='1'
$launch=Join-Path $run 'server-launch.json'
@{arguments=$serverArgs;stdout=(Join-Path $run 'server.stdout.txt');stderr=(Join-Path $run 'server.stderr.txt')} | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $launch
$serverPid=[int](& python "$PSScriptRoot\launch-native-window-server.py" $launch)
& wsl -d Ubuntu-24.04 -u root -- python3 "$repoL/tools/live/probe-native-endpoint.py" (ToLinux $descriptor)
if($LASTEXITCODE){throw 'The native server could not be reached from WSL (see server.stderr.txt).'}

# 2. WSL: Xcode + renderer + input relay, on this checkout.
$flags=@(
    'LUMENWING_INCREMENTAL_MAP=1','LUMENWING_TCG_DYLD=1','LUMENWING_RAM_HOST_CACHE=1','LUMENWING_TB_PAGE_HASH=0','LUMENWING_CPU_PAGE_SIZE=4096',
    'LUMENWING_CA_COALESCE_COMMITS=1','LUMENWING_CA_CLEAR_TARGET=0','LUMENWING_FILE_EXTENSIONS=0',
    'LUMENWING_TEST_SETTERS=/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi4_remote2.so',
    'LUMENWING_METAL_REMOTE_DEFER_RESOURCES=1','LUMENWING_METAL_REMOTE_DEFER_ENCODERS=1',
    'LUMENWING_METAL_REMOTE_COMMANDS=/root/macrun-tools/unicorn-fast/libmacrun_metal_remote_queue_v3.so',
    "LUMENWING_METAL_REMOTE_DESCRIPTOR=$(ToLinux $descriptor)",'LUMENWING_METAL_REMOTE_DIFF=/root/macrun-tools/unicorn-fast/libmacrun_metal_dirty.so',
    'LUMENWING_TEST_UNICORN=/root/macrun-tools/unicorn-src/unicorn-2.1.4/build-incremental-map',
    'LUMENWING_TLB_DIRTY_INDEX=1','LUMENWING_TCG_PACGA=1','LUMENWING_TCG_MEMMOVE=1','LUMENWING_NATIVE_MEMMOVE_MIN_BYTES=0','LUMENWING_ENV_EXIT_TEST=1',
    'LUMENWING_HOST_VBLANK_PAGE=1',"LUMENWING_HOST_VBLANK_DESCRIPTOR_BASE=$(ToLinux $clock)","LUMENWING_HOST_VBLANK_BIND=$wslIp",
    "LUMENWING_TEST_RENDER_HARNESS=$repoL/tools/live/render-native-window-live.py","LUMENWING_INPUT_STREAM_DESCRIPTOR=$(ToLinux $inputDescriptor)",
    'LUMENWING_NATIVE_TLV=/root/macrun-tools/unicorn-fast/libmacrun_tlv_v1.so',
    'LUMENWING_NATIVE_ASYNC_READBACK=1','LUMENWING_METAL_REMOTE_DEFER_WAITS=1','LUMENWING_TEST_RENDER_DYNARMIC=1','LUMENWING_TEST_SOURCE_DYNARMIC=1',
    # today's: compiled kernel modules (stale ones fall back to source by hash), Rust export tries
    'LUMENWING_CYTHON_DIR=/root/macrun-tools/cython-kernel-new','LUMENWING_NATIVE_TRIE=1',
    'LUMENWING_INTERACTIVE=1',"LUMENWING_XCODE_SECONDS=$seconds","LUMENWING_RENDER_SECONDS=$seconds","LUMENWING_LIVE_RUN_DIR=$runL"
)
$wslArgs=@('-d','Ubuntu-24.04','-u','root','--','env')+$flags
$wslArgs+=$(if($Dark){'LUMENWING_XCODE_APPEARANCE=Dark'}else{'LUMENWING_XCODE_APPEARANCE=Light'})
if($AcceptXcodeLicense){$wslArgs+='LUMENWING_XCODE_ACCEPT_LICENSE=1'}
# The whole 1280x800 display (every window, menu and sheet, composed by Apple's CALayerHost); -FirstWindowOnly shows Xcode's first window alone.
if(-not $FirstWindowOnly){$wslArgs+='LUMENWING_DISPLAY_COMPOSITE=1'}
# Xcode's first-launch components, installed from its own packages (tools/project/mkfirstlaunch.sh), when present
& wsl -d Ubuntu-24.04 -u root -- test -d /root/macrun-tools/first-launch-27.2/Library
if($LASTEXITCODE -eq 0){$wslArgs+='LUMENWING_XCODE_FIRST_LAUNCH=/root/macrun-tools/first-launch-27.2'}
$wslArgs+=@('python3','-u',"$repoL/tools/live/launch-labelled-live.py","xcode-$Name","$Name-stream.json")
# wsl.exe gets the dark-mode value as one quoted argument
$quoted=$wslArgs | ForEach-Object { if($_ -match '\s'){'"'+$_+'"'}else{$_} }
$source=Start-Process wsl.exe -ArgumentList $quoted -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $run 'launch.stdout.txt') -RedirectStandardError (Join-Path $run 'launch.stderr.txt')
@{server_pid=$serverPid;wsl_pid=$source.Id;run=$run;output="/root/macrun-prof/xcode-$Name";dark=$Dark.IsPresent;minutes=$Minutes;display=(-not $FirstWindowOnly)} |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $run 'processes.json')
"Started. Xcode's window appears in a few minutes (first launch is the slow part). Run folder: $run"
