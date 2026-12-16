<#
Open real Xcode 27.2 under Lumenwing in a native Windows window, on this checkout's kernel (all current fixes), for a person to use.

  .\tools\live\xcode-live.ps1 [-Dark] [-Minutes 60] [-Name xcode-1] [-BinDir <folder with the built Windows DLLs>]

What runs: windows/native_metal_server.py (Metal on the Windows Vulkan driver, DXGI window, mouse/keyboard back to WSL) and, in WSL,
tools/live/launch-labelled-live.py -> capture-profiled-source.py (Xcode on the Dynarmic CPU) + render-native-window-live.py
(QuartzCore commits replayed and sent to the window) + wsl/arm64_input_stream.py (input). Interactive: no scripted input.
-Dark requests dark appearance in the guest and on the native Windows title bars.
By default each visible Xcode window gets its own native window. -Desktop keeps the single composite display;
-FirstWindowOnly follows the original first window. -GpuPresent uses the single-window presentation path.
The Windows bridge and shader cache come from -BinDir (default build). Runtime files go to ..\lumenwing-runs\live\<Name>, outside the repository.
#>
param(
    [ValidatePattern('^[a-z0-9-]+$')][string]$Name=('xcode-'+(Get-Date -Format 'MMdd-HHmmss')),
    [switch]$Dark,
    [switch]$FirstWindowOnly,
    [switch]$Desktop,
    [switch]$WindowServerLog,  # every WindowServer request and window action, in order: <source>/live/windowserver-all.log
    [switch]$Project,  # open a project at start, so Xcode shows its main window (no Open panel): -ProjectFolder, else the Hello sample
    [string]$ProjectFolder,  # a folder holding one .xcodeproj (Windows path); implies -Project
    [string]$ExtraLibraryRoot, # optional additional guest system files, after the installed roots
    [string]$PreferencesSourceDirectory,  # an existing owned Xcode source-run directory; retain native preferences, including recorded licence acceptance
    [string]$IndexCacheSourceDirectory,  # retain genuine SDK symbol caches from a previous owned run, checking the SDK build before copying
    [switch]$AcceptXcodeLicense,  # you accept Apple's Xcode licence: recorded as Xcode's Agree would, read from your Xcode (Agree itself needs an admin prompt Lumenwing does not offer yet)
    [switch]$GpuPresent,  # experimental swapchain presentation; 2026-12-06 its DLL pair answered "Device was not opened for GPU presentation"
    [switch]$SystemServices,  # run the real lsd (file types: a project's workspace) and the iOS runtime's real notifyd (power-source notifications the Previews canvas asks for) as child processes, as tools/simulator/run.py does
    [switch]$BatchTaskLinks,  # opt-in readiness batching for the source, renderer and their child processes
    [switch]$CachedTaskLinkSweep,  # opt-in mutation-validated negative Mach rights scans
    [string]$CompiledKernelDirectory,  # a separately built, source-matched kernel snapshot (Windows or absolute Linux path)
    [string]$DecodedCacheRoot,  # immutable offline-decoded cache artifacts; never builds them during app startup
    [string]$CacheHeadersRoot,  # immutable copies of actual shared-cache headers, packed offline
    [switch]$PackagedRuntime,
    [string]$BackendDirectory,  # explicit Unicorn-compatible backend, Windows or absolute Linux path
    [switch]$KeepSharedTranslations,
    [switch]$PrewarmKeptTranslations,  # also selects bounded private cache chunks
    [switch]$DensePrewarm,  # opt in to prioritizing groups with more inherited pages per byte
    [switch]$PrivateCacheChunks,
    [switch]$SpawnAudit,  # optional bounded process lifecycle trace in the private WSL run
    [switch]$FileMetadataTrace,  # bounded, path-free records per process
    [switch]$TaskCpu,      # opt-in local dispatch CPU measurements, includes -TaskMetrics
    [switch]$TaskMetrics,  # publish per-process measurements for task_info
    [switch]$InstrumentsArbiter, # real Apple service, requires -GuestDeveloperMode and -SystemServices
    [switch]$FilePanelService, # allow AppKit to request its installed Open and Save XPC service
    [switch]$GuestDeveloperMode, # opt-in emulated sysctl for local developer services, no host change
    [switch]$ReuseSdkCache, # validate the installed SDK and reuse matching clang-stat-cache output
    [switch]$SwiftAnswers, # reuse immutable table entries, still check whether images are loaded
    [string]$ImplicitModuleSourceDirectory, # optional trusted prior native run of this same project
    [string]$SdkModuleSourceDirectory, # optional previous run with matching SDK and compilers
    [switch]$BootTiming, # log loader and guest startup times to the run directory
    [switch]$LaunchTiming, # record debugger hold durations and request counts in the private run
    [switch]$BatchLookup, # verify plain parent directories together when the host supports it
    [switch]$RejectUnsupportedSandbox, # diagnose unsupported profile installation. Does not provide isolation.
    [switch]$SwiftInline, # answer repeated Swift conformance lookups without stopping the CPU
    [switch]$NativeObjCWalk, # walk the cache's Objective-C class and protocol tables in guest code
    [switch]$DyldPair, # native two-register results on compatible non-shared backends
    [switch]$PruneLookupRoots, # skip missing overlay directories during each individual lookup
    [switch]$RecordChildJobs, # private diagnostics including child arguments and error tails
    [switch]$RecordNativeJobs, # include compiler arguments in the private diagnostic log
    [switch]$NativeSwift, # trusted projects only, use installed WSL Swift for implicit-module jobs
    [switch]$PrestartRenderer, # overlap fixed-size atlas setup with Xcode startup
    [ValidateRange(1,32)][int]$RenderBatchSize=1, # only group already queued transactions
    [string]$NativeQuantumLibrary,  # ABI-checked translated CPU scheduling checkpoint
    [string]$ZstdLibrary,  # optional native Windows Zstandard DLL for lossless large graphics replies
    [ValidateRange(5,600)][int]$Minutes=60,
    [ValidateRange(4,12)][int]$MemoryGB=8,  # aggregate WSL memory limit for this owned Xcode source, renderer and helpers
    [string]$RunRoot,
    [string]$BinDir=(Join-Path $PSScriptRoot '..\..\build')
)
$ErrorActionPreference='Stop'
if($FilePanelService -and -not $SystemServices){
    throw 'The AppKit panel service requires -SystemServices in this guest.'
}
if($InstrumentsArbiter -and (-not $SystemServices -or -not $GuestDeveloperMode)){
    throw 'The Instruments arbiter requires -SystemServices and -GuestDeveloperMode in this guest.'
}
if($DensePrewarm){$PrewarmKeptTranslations=$true}
if($FirstWindowOnly -and $Desktop){throw 'Choose either -FirstWindowOnly or -Desktop.'}
$separateWindows=-not ($FirstWindowOnly -or $Desktop -or $GpuPresent)
$repo=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if(-not $RunRoot){$RunRoot=Join-Path (Split-Path -Parent $repo) 'lumenwing-runs'}
$run=Join-Path $RunRoot "live\$Name"
if(Test-Path -LiteralPath $run){throw "Run folder exists: $run"}
New-Item -ItemType Directory -Force $run | Out-Null
$metalDll=if($GpuPresent){'xnu_m2v_gpu_present.dll'}else{'xnu_m2v_before_gpu_present.dll'}
$viewerDll=if($GpuPresent){'macrun_native_viewer_gpu.dll'}else{'macrun_native_viewer_direct.dll'}
function ToLinux([string]$p){(& wsl -d Ubuntu-24.04 -u root -- wslpath -u ($p.Replace('\','/'))).Trim()}
$runL=ToLinux $run;$repoL=ToLinux $repo
$zstdWindows=$null
$zstdReceipt=$null
if($ZstdLibrary){
    $zstdWindows=(Resolve-Path -LiteralPath $ZstdLibrary).Path
    $zstdCheck=& python "$PSScriptRoot/zstd_options.py" $zstdWindows
    if($LASTEXITCODE){throw 'Native graphics compression preflight failed.'}
    $zstdReceipt=($zstdCheck -join "`n") | ConvertFrom-Json
}
$compiledKernelL=$null
$decodedCacheL=$null
$cacheHeadersL=$null
$backendL=$null
$quantumL=$null
if($BackendDirectory){$backendL=if($BackendDirectory.StartsWith('/')){$BackendDirectory}else{ToLinux (Resolve-Path -LiteralPath $BackendDirectory).Path}}
if($NativeQuantumLibrary){$quantumL=if($NativeQuantumLibrary.StartsWith('/')){$NativeQuantumLibrary}else{ToLinux (Resolve-Path -LiteralPath $NativeQuantumLibrary).Path}}
$validationArgs=@('-d','Ubuntu-24.04','-u','root','--','python3',"$repoL/tools/simulator/kernel_options.py")
$needsValidation=$false
if($KeepSharedTranslations -or $PrewarmKeptTranslations){
    if(-not $backendL){$backendL='/root/macrun-tools/dynarmic-unicorn'}
    $validationArgs+=@('--translation-backend',$backendL);$needsValidation=$true
    if($PrewarmKeptTranslations){$validationArgs+='--prewarm-translations'}
}elseif($backendL -or $quantumL){
    if(-not $backendL){$backendL='/root/macrun-tools/dynarmic-unicorn'}
    $validationArgs+=@('--cpu-backend',$backendL);$needsValidation=$true
}
if($quantumL){$validationArgs+=@('--native-quantum-library',$quantumL);$needsValidation=$true}
if($CachedTaskLinkSweep){
    $validationArgs+='--cached-sweeps';$needsValidation=$true
}
if($CompiledKernelDirectory){
    $compiledKernelL=if($CompiledKernelDirectory.StartsWith('/')){$CompiledKernelDirectory}else{ToLinux (Resolve-Path -LiteralPath $CompiledKernelDirectory).Path}
    $validationArgs+=$compiledKernelL;$needsValidation=$true
}
if($DecodedCacheRoot){
    $decodedCacheL=if($DecodedCacheRoot.StartsWith('/')){$DecodedCacheRoot}else{ToLinux (Resolve-Path -LiteralPath $DecodedCacheRoot).Path}
    $validationArgs+=@('--decoded-cache-root',$decodedCacheL);$needsValidation=$true
}
if($CacheHeadersRoot){
    $cacheHeadersL=if($CacheHeadersRoot.StartsWith('/')){$CacheHeadersRoot}else{ToLinux (Resolve-Path -LiteralPath $CacheHeadersRoot).Path}
    $validationArgs+=@('--cache-headers-root',$cacheHeadersL);$needsValidation=$true
}
if($needsValidation){
    # Validate all selected options in one host invocation, before any server.
    & wsl @validationArgs
    if($LASTEXITCODE){throw 'Runtime preflight failed; no Xcode or native server was started.'}
}
$viewer=Join-Path $BinDir $viewerDll
if($separateWindows){
    # Cache the viewer built from this checkout. Keep the existing GPU and benchmark DLLs intact.
    $source=Join-Path $repo 'windows/native_viewer.cpp'
    $hash=(Get-FileHash -Algorithm SHA256 -LiteralPath $source).Hash
    $cache=Join-Path (Split-Path -Parent $run) 'viewer-builds'
    New-Item -ItemType Directory -Force -Path $cache | Out-Null
    $viewer=Join-Path $cache "lumenwing-viewer-$hash.dll"
    if(-not (Test-Path -LiteralPath $viewer)){
        $temporary="$viewer.$PID.tmp"
        $buildFile=(& wsl -d Ubuntu-24.04 -u root -- mktemp /tmp/lumenwing-viewer.XXXXXXXX).Trim()
        if($LASTEXITCODE -or $buildFile -notmatch '^/tmp/lumenwing-viewer\.[a-zA-Z0-9]{8}$'){throw 'Could not create a WSL build file.'}
        try {
            & wsl -d Ubuntu-24.04 -u root -- x86_64-w64-mingw32-g++ -std=c++17 -O2 -Wall -Wextra -Werror -shared -static `
                "$repoL/windows/native_viewer.cpp" -o $buildFile -luser32 -lgdi32 -ldwmapi -lbcrypt -ldxgi -ldxguid -lws2_32
            if($LASTEXITCODE){throw 'Could not build the native viewer. Install g++-mingw-w64-x86-64-posix in Ubuntu and see the compiler output.'}
            & wsl -d Ubuntu-24.04 -u root -- cp -- $buildFile (ToLinux $temporary)
            if($LASTEXITCODE){throw 'Could not copy the native viewer out of WSL.'}
            try {
                [System.IO.File]::Move($temporary,$viewer)
            } catch [System.IO.IOException] {
                if(-not (Test-Path -LiteralPath $viewer)){throw}
            }
        } finally {
            & wsl -d Ubuntu-24.04 -u root -- rm -f -- $buildFile
            if(Test-Path -LiteralPath $temporary){Remove-Item -LiteralPath $temporary}
        }
    }
}
if(-not (Test-Path -LiteralPath $viewer)){throw "Missing native viewer DLL $viewer"}
if(-not (Test-Path -LiteralPath (Join-Path $BinDir $metalDll))){throw "Missing $metalDll in $BinDir"}
# Addresses: WSL's own (bound by the vblank clock and input relay) and Windows as WSL reaches it (the native server's).
$wslIp=((& wsl -d Ubuntu-24.04 -u root -- hostname -I).Trim() -split '\s+')[0]
$route=(& wsl -d Ubuntu-24.04 -u root -- ip route show default) -join ' '
$hostIp=if($route -match 'via (\d+\.\d+\.\d+\.\d+)'){$Matches[1]}else{''}
if($wslIp -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' -or $hostIp -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)'){throw "Unexpected WSL addresses $wslIp / $hostIp"}
$descriptor=Join-Path $run "$Name.json";$inputDescriptor=Join-Path $run "$Name-input.json";$clock=Join-Path $run "native-vblank-$Name.endpoint.json"
$seconds=$Minutes*60

# 1. The Windows side: Metal server + native window (GPU presentation), launched without a console.
$BinDir=(Resolve-Path -LiteralPath $BinDir).Path
$serverArgs=@("$repo\windows\native_metal_server.py",'--library',(Join-Path $BinDir $metalDll),
    '--descriptor',$descriptor,'--cache',(Join-Path $BinDir 'native-metal-replay-windows-1\shader-cache'),'--host',$hostIp,
    '--dll-directory',$BinDir)
if($GpuPresent){$serverArgs+='--gpu-presentation'}
if($zstdWindows){$serverArgs+=@('--zstd-library',$zstdWindows)}
if($Dark){$serverArgs+='--dark-window-chrome'}
$serverArgs+=@('--native-viewer-library',$viewer,
    '--presentation-log',(Join-Path $run 'presentation.jsonl'),'--snapshot-directory',(Join-Path $run 'snapshots'),
    '--timing-descriptor-base',$clock,'--input-stream-descriptor',$inputDescriptor,'--input-log',(Join-Path $run 'input.jsonl'))
$env:LUMENWING_METAL_WORKER='1'
$launch=Join-Path $run 'server-launch.json'
$serverConfig=@{arguments=$serverArgs;stdout=(Join-Path $run 'server.stdout.txt');stderr=(Join-Path $run 'server.stderr.txt')}
if($separateWindows){
    $xcodeIcon='/root/macrun-apps/Xcode27_2/Xcode.app/Contents/Resources/Xcode.icns'
    & wsl -d Ubuntu-24.04 -u root -- test -f $xcodeIcon
    if($LASTEXITCODE -eq 0){
        $iconSource=Join-Path $run 'xcode.icns'
        & wsl -d Ubuntu-24.04 -u root -- cp -- $xcodeIcon (ToLinux $iconSource)
        if($LASTEXITCODE){throw 'Could not copy the icon from the installed Xcode bundle.'}
        $serverConfig.icon_source=$iconSource
    }
}
$serverConfig | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $launch -Encoding UTF8
if($PackagedRuntime){$env:LUMENWING_INPUT_PIPE='1'}
$serverPid=[int](& python "$PSScriptRoot\launch-native-window-server.py" $launch)
& wsl -d Ubuntu-24.04 -u root -- python3 "$repoL/tools/live/probe-native-endpoint.py" (ToLinux $descriptor)
if($LASTEXITCODE){
    if($serverPid -gt 0){Stop-Process -Id $serverPid -ErrorAction SilentlyContinue}
    throw 'The native server could not be reached from WSL (see server.stderr.txt).'
}

# 2. WSL: Xcode + renderer + input relay, on this checkout.
$flags=@(
    'LUMENWING_INCREMENTAL_MAP=1','LUMENWING_TCG_DYLD=1','LUMENWING_RAM_HOST_CACHE=1','LUMENWING_TB_PAGE_HASH=0','LUMENWING_CPU_PAGE_SIZE=4096',
    "LUMENWING_CA_COALESCE_COMMITS=$RenderBatchSize",'LUMENWING_CA_CLEAR_TARGET=0','LUMENWING_FILE_EXTENSIONS=1','LUMENWING_FILE_IDENTITIES=1','LUMENWING_THREAD_DIRECTORIES=1',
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
    'LUMENWING_INTERACTIVE=1',"LUMENWING_XCODE_SECONDS=$seconds","LUMENWING_RENDER_SECONDS=$seconds","LUMENWING_LIVE_RUN_DIR=$runL","LUMENWING_XCODE_MEMORY_GIB=$MemoryGB"
)
if($PackagedRuntime){$flags+='LUMENWING_PACKAGED_RUNTIME=1'}
$wslArgs=@('-d','Ubuntu-24.04','-u','root','--','env')+$flags
$wslArgs+=$(if($Dark){'LUMENWING_XCODE_APPEARANCE=Dark'}else{'LUMENWING_XCODE_APPEARANCE=Light'})
if($BatchTaskLinks){$wslArgs+='LUMENWING_BATCH_TASK_LINK_POLL=1'}
if($CachedTaskLinkSweep){$wslArgs+='LUMENWING_CACHED_TASK_LINK_SWEEP=1'}
if($cacheHeadersL){$wslArgs+="LUMENWING_CACHE_HEADERS_ROOT=$cacheHeadersL"}
if($compiledKernelL){$wslArgs+="LUMENWING_CYTHON_DIR=$compiledKernelL";$wslArgs+='LUMENWING_LIVE_RELOAD=0'}
if($decodedCacheL){$wslArgs+="LUMENWING_DECODED_CACHE_ROOT=$decodedCacheL"}
if($backendL){$wslArgs+="LUMENWING_DYNARMIC_BACKEND_DIRECTORY=$backendL"}
if($KeepSharedTranslations -or $PrewarmKeptTranslations){$wslArgs+='LUMENWING_DYNARMIC_KEEP=1'}
if($PrewarmKeptTranslations){$wslArgs+='LUMENWING_DYNARMIC_KEEP_PREWARM=1'}
if($DensePrewarm){$wslArgs+='LUMENWING_PREWARM_POLICY=dense'}
if($PrivateCacheChunks -or $PrewarmKeptTranslations){$wslArgs+='LUMENWING_CACHE_PRIVATE_CHUNKS=1'}
if($quantumL){$wslArgs+="LUMENWING_NATIVE_QUANTUM_LIBRARY=$quantumL"}
if($AcceptXcodeLicense){$wslArgs+='LUMENWING_XCODE_ACCEPT_LICENSE=1'}
# Render every guest window unless the original first-window mode was requested.
if(-not $FirstWindowOnly){$wslArgs+='LUMENWING_DISPLAY_COMPOSITE=1'
    # No full display draw for a transaction to a window the layout does not show (each cost ~95 ms; clicks showed 14 s late).
    $wslArgs+='LUMENWING_CA_SKIP_HIDDEN=1'}
if($separateWindows){$wslArgs+='LUMENWING_NATIVE_WINDOWS=1'}
# Limit concurrent guest linking when Xcode retries slow helper launches.
$wslArgs+='LUMENWING_START_SLOTS=2'
if($WindowServerLog){$wslArgs+='LUMENWING_WS_FULL_LOG=1'}
if($SpawnAudit){$wslArgs+='LUMENWING_SPAWN_AUDIT=1'}
if($FileMetadataTrace){$wslArgs+='LUMENWING_FILE_METADATA_TRACE=1'}
if($TaskCpu){$TaskMetrics=$true;$wslArgs+='LUMENWING_TASK_CPU=1'}
if($TaskMetrics){$wslArgs+='LUMENWING_TASK_METRICS=1'}
if($GuestDeveloperMode){$wslArgs+='LUMENWING_DEVELOPER_MODE=1'}
if($ReuseSdkCache){$wslArgs+='LUMENWING_TOOL_CACHE=1'}
if($SwiftAnswers){$wslArgs+='LUMENWING_SWIFT_ANSWERS=1'}
if($ImplicitModuleSourceDirectory){
    $wslArgs+="LUMENWING_IMPLICIT_MODULE_SOURCE=$ImplicitModuleSourceDirectory"
}
if($SdkModuleSourceDirectory){
    $wslArgs+="LUMENWING_SDK_MODULE_SOURCE=$SdkModuleSourceDirectory"
}
if($BootTiming){$wslArgs+='LUMENWING_RECORD_BOOT=1'}
if($LaunchTiming){$wslArgs+='LUMENWING_RECORD_LAUNCH=1'}
if($BatchLookup){$wslArgs+='LUMENWING_LOOKUP_BATCH=1'}
if($RejectUnsupportedSandbox){$wslArgs+='LUMENWING_REJECT_UNSUPPORTED_SANDBOX=1'}
if($SwiftInline){$wslArgs+='LUMENWING_SWIFT_INLINE=1'}
if($NativeObjCWalk){$wslArgs+='LUMENWING_NATIVE_OBJC_WALK=1'}
if($DyldPair){$wslArgs+='LUMENWING_DYLD_PAIR=1'}
if($PruneLookupRoots){$wslArgs+='LUMENWING_LOOKUP_PRUNE=1'}
if($RecordChildJobs){$wslArgs+='LUMENWING_RECORD_CHILD_JOBS=1'}
if($RecordNativeJobs){$wslArgs+='LUMENWING_RECORD_NATIVE_JOBS=1'}
if($NativeSwift){$wslArgs+='LUMENWING_NATIVE_TOOLS=1'}
if($PrestartRenderer -and $separateWindows){$wslArgs+='LUMENWING_PRESTART_RENDERER=1'}
if($PreferencesSourceDirectory){
    $preferencesSourceL=if($PreferencesSourceDirectory.StartsWith('/')){$PreferencesSourceDirectory}else{ToLinux (Resolve-Path -LiteralPath $PreferencesSourceDirectory).Path}
    $wslArgs+="LUMENWING_XCODE_PREFERENCES_SOURCE=$preferencesSourceL"
}
if($IndexCacheSourceDirectory){
    $indexSourceL=if($IndexCacheSourceDirectory.StartsWith('/')){$IndexCacheSourceDirectory}else{ToLinux (Resolve-Path -LiteralPath $IndexCacheSourceDirectory).Path}
    $wslArgs+="LUMENWING_XCODE_INDEX_CACHE_SOURCE=$indexSourceL"
}
if($SystemServices){
    # Measured 2026-12-07: with neither, a project's workspace had no file type (nothing served com.apple.lsd.mapdb) and the project
    # window's Previews canvas crashed on a nil IOPSNotificationCreateRunLoopSource (com.apple.system.notification_center absent).
    # Native lsd validates CoreTypes and Xcode signatures through trustd. Without it, registration fails
    # and NSURLTypeIdentifierKey returns -10813 even for a writable Swift file (native probe, 2026-12-09).
    # After Git creates the checkout, Xcode asks its scanner to validate the working copy.
    $services='LUMENWING_LAUNCH_SERVICES=com.apple.lsd.mapdb,com.apple.lsd.modifydb,com.apple.trustd,com.apple.FileCoordination,com.apple.system.notification_center,com.apple.dt.SKAgent,com.apple.SourceKitService.6.4.2.1.9_default,com.apple.dt.Xcode.sourcecontrol.Git,com.apple.dt.Xcode.sourcecontrol.WorkingCopyScanner'
    # DVTInstrumentsFoundation embeds this service. The real service verifies its client
    # through trustd, which is present in this system service list.
    if($InstrumentsArbiter){$services+=',com.apple.dt.instruments.dtarbiter.xpc'}
    if($FilePanelService){$services+=',com.apple.appkit.xpc.openAndSavePanelService'}
    $wslArgs+=$services
    $wslArgs+='LUMENWING_SANDBOX_UNSANDBOXED=1'
    $wslArgs+='LUMENWING_NATIVE_TRUST_CACHE=1'
    # The real file-coordination daemon needs disk callback sessions. The host view has no
    # mountable physical devices. Strict mode implements the measured session operations and
    # returns NotFound for device descriptions; any unsupported request stops explicitly.
    $wslArgs+='LUMENWING_DISKARBITRATION=1'
    $wslArgs+='LUMENWING_DISKARBITRATION_STRICT=1'
    $wslArgs+='LUMENWING_POWER_ASSERTIONS=1'
    $wslArgs+='LUMENWING_RUNTIME_DAEMONS=/Library/Developer/CoreSimulator/Profiles/Runtimes/iOS 27.2.simruntime/Contents/Resources/RuntimeRoot'}
if($ExtraLibraryRoot){
    $extraRootL=if($ExtraLibraryRoot.StartsWith('/')){$ExtraLibraryRoot}else{ToLinux (Resolve-Path -LiteralPath $ExtraLibraryRoot).Path}
    $wslArgs+="LUMENWING_XCODE_EXTRA_ROOT=$extraRootL"
}
if($Project -or $ProjectFolder){
    $folder=$(if($ProjectFolder){(Resolve-Path -LiteralPath $ProjectFolder).Path}else{Join-Path $repo 'tools/cli/fixtures/Hello'})
    if(-not (Get-ChildItem -LiteralPath $folder -Filter *.xcodeproj -Directory)){throw "No .xcodeproj in $folder"}
    $wslArgs+="LUMENWING_XCODE_PROJECT=$(ToLinux $folder)"}
# Xcode's first-launch components, installed from its own packages (tools/project/mkfirstlaunch.sh), when present
& wsl -d Ubuntu-24.04 -u root -- test -d /root/macrun-tools/first-launch-27.2/Library
if($LASTEXITCODE -eq 0){$wslArgs+='LUMENWING_XCODE_FIRST_LAUNCH=/root/macrun-tools/first-launch-27.2'}
$wslArgs+=@('python3','-u',"$repoL/tools/live/launch-labelled-live.py","xcode-$Name","$Name-stream.json")
# wsl.exe gets the dark-mode value as one quoted argument
$quoted=$wslArgs | ForEach-Object { if($_ -match '\s'){'"'+$_+'"'}else{$_} }
$source=Start-Process wsl.exe -ArgumentList $quoted -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput (Join-Path $run 'launch.stdout.txt') -RedirectStandardError (Join-Path $run 'launch.stderr.txt')
@{server_pid=$serverPid;wsl_pid=$source.Id;run=$run;output="/root/macrun-prof/xcode-$Name";dark=$Dark.IsPresent;minutes=$Minutes;display=(-not $FirstWindowOnly);native_windows=$separateWindows;render_batch_size=$RenderBatchSize;swift_inline=$SwiftInline.IsPresent;boot_timing=$BootTiming.IsPresent;native_swift=$NativeSwift.IsPresent;batch_task_links=$BatchTaskLinks.IsPresent;cached_task_link_sweep=$CachedTaskLinkSweep.IsPresent;compiled_kernel_directory=$compiledKernelL;decoded_cache_root=$decodedCacheL;cache_headers_root=$cacheHeadersL;backend_directory=$backendL;keep_shared_translations=($KeepSharedTranslations -or $PrewarmKeptTranslations);prewarm_kept_translations=$PrewarmKeptTranslations.IsPresent;dense_prewarm=$DensePrewarm.IsPresent;private_cache_chunks=($PrivateCacheChunks -or $PrewarmKeptTranslations);native_quantum_library=$quantumL;zstd=$zstdReceipt} |
    ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath (Join-Path $run 'processes.json')
"Started. Xcode's window appears in a few minutes (first launch is the slow part). Run folder: $run"
