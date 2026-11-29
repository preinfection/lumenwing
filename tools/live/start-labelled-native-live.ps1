param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-z0-9-]+$')][string]$Name,
    [ValidateSet(1024,4096)][int]$CpuPageSize=4096,
    [switch]$Services,[switch]$FileExtensions,[switch]$ClearTarget,[switch]$DeferSubmits,[switch]$DirectWindow,[switch]$NativeQuantum,
    [ValidateSet('build-incremental-map','build-coordinated-tuned','build-forward-trace','build-victim-cache')][string]$EmulatorBuild='build-incremental-map',[switch]$Profile,[switch]$BinaryQueue,
    [switch]$DatabaseServices,[switch]$ChildProgress,[switch]$EventWait,[switch]$BatchClear,[switch]$NativePixels,[switch]$ForwardTrace,[switch]$NativeTLV,[switch]$VictimCache,[switch]$GpuPresentation,[switch]$GpuBuffered,[switch]$SparseStage,[switch]$SourceProfile,[switch]$AsyncPresent,[switch]$RenderDynarmic,[switch]$SourceDynarmic,[switch]$SourceBranchCache,[switch]$SourceVictimCache,[switch]$NoSourceProgress
)
$taskWork=$PSScriptRoot;$taskRoot=Split-Path -Parent $taskWork
if($GpuPresentation -and -not $DirectWindow){throw 'GPU presentation requires its direct native window.'}
if($GpuBuffered -and -not $GpuPresentation){throw 'Buffered GPU presentation requires GPU presentation.'}
$taskLinuxWork='/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work'
$taskOld='C:/Users/ekfb2/Documents/Codex/2026-11-26/c/work'
$taskIp=((& wsl -d Ubuntu-24.04 -u root -- hostname -I).Trim() -split '\s+')[0]
if($taskIp -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)'){throw 'A verified private WSL interface is required.'}
$taskStream="$Name-stream.json";$taskClock="native-vblank-$Name.endpoint.json"
$taskFlags=@(
    'LUMENWING_INCREMENTAL_MAP=1','LUMENWING_TCG_DYLD=1','LUMENWING_RAM_HOST_CACHE=1','LUMENWING_TB_PAGE_HASH=0',
    "LUMENWING_CPU_PAGE_SIZE=$CpuPageSize",'LUMENWING_CA_COALESCE_COMMITS=1',
    "LUMENWING_CA_CLEAR_TARGET=$([int]$ClearTarget.IsPresent)",
    "LUMENWING_FILE_EXTENSIONS=$([int]$FileExtensions.IsPresent)",
    "LUMENWING_SPAWN_CHILDREN=$(if($Services){'1'}else{''})",
    "LUMENWING_LAUNCH_SERVICES=$(if($Services){'com.apple.iconservices,com.apple.iconservices.store'}else{''})",
    "LUMENWING_METAL_REMOTE_DEFER_SUBMITS=$([int]$DeferSubmits.IsPresent)",
    'LUMENWING_TEST_SETTERS=/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi4_remote2.so',
    'LUMENWING_METAL_REMOTE_DEFER_RESOURCES=1','LUMENWING_METAL_REMOTE_DEFER_ENCODERS=1',
    'LUMENWING_METAL_REMOTE_COMMANDS=/root/macrun-tools/unicorn-fast/libmacrun_metal_remote_queue_v3.so',
    "LUMENWING_METAL_REMOTE_DESCRIPTOR=$taskLinuxWork/$Name.json",
    'LUMENWING_METAL_REMOTE_DIFF=/root/macrun-tools/unicorn-fast/libmacrun_metal_dirty.so',
    "LUMENWING_TEST_UNICORN=/root/macrun-tools/unicorn-src/unicorn-2.1.4/$EmulatorBuild",
    'LUMENWING_TLB_DIRTY_INDEX=1','LUMENWING_TCG_PACGA=1','LUMENWING_TCG_MEMMOVE=1',
    'LUMENWING_NATIVE_MEMMOVE_MIN_BYTES=0','LUMENWING_ENV_EXIT_TEST=1',
    'LUMENWING_HOST_VBLANK_PAGE=1',"LUMENWING_HOST_VBLANK_DESCRIPTOR_BASE=$taskLinuxWork/$taskClock",
    "LUMENWING_HOST_VBLANK_BIND=$taskIp"
)
if($DirectWindow){
    $taskFlags+=@("LUMENWING_TEST_RENDER_HARNESS=$taskLinuxWork/render-native-window-live.py",
        "LUMENWING_INPUT_STREAM_DESCRIPTOR=$taskLinuxWork/$Name-input.json")
}
if($NativeQuantum){$taskFlags+='LUMENWING_TEST_SOURCE_QUANTUM=/root/macrun-tools/unicorn-fast/libmacrun_quantum.so'}
if($BinaryQueue){$taskFlags+='LUMENWING_METAL_BINARY_QUEUE=1'}
if($SparseStage){
    $taskFlags=$taskFlags | Where-Object {-not $_.StartsWith('LUMENWING_TEST_SETTERS=') -and -not $_.StartsWith('LUMENWING_METAL_REMOTE_COMMANDS=')}
    $taskFlags+=@('LUMENWING_TEST_SETTERS=/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi5_sparse.so',
        'LUMENWING_METAL_REMOTE_COMMANDS=/root/macrun-tools/unicorn-fast/libmacrun_metal_remote_queue_sparse_v4.so','LUMENWING_METAL_SPARSE_STAGE=1')
}
if($EventWait){$taskFlags+='LUMENWING_CA_EVENT_WAIT=1'}
if($VictimCache){
    if($EmulatorBuild -ne 'build-victim-cache'){throw 'Victim cache requires its isolated emulator build.'}
    $taskFlags+='LUMENWING_TB_VICTIM_CACHE=1'
}
if($NativeTLV){$taskFlags+='LUMENWING_NATIVE_TLV=/root/macrun-tools/unicorn-fast/libmacrun_tlv_v1.so'}
if($SourceProfile){
    $taskFlags+=@("LUMENWING_TEST_SOURCE_HARNESS=$taskLinuxWork/capture-profiled-source.py",
        "LUMENWING_SOURCE_PROFILE_SCRIPT=$taskLinuxWork/profile-source-active.py",
        "LUMENWING_SOURCE_PROFILE_OUT=/root/macrun-prof/xcode-$Name-source-profile.pstats")
}
if($env:LUMENWING_TEST_EXTRA){$taskFlags+=($env:LUMENWING_TEST_EXTRA -split ',')}
if($AsyncPresent){$taskFlags+=@('LUMENWING_NATIVE_ASYNC_READBACK=1','LUMENWING_METAL_REMOTE_DEFER_WAITS=1')}
if($RenderDynarmic){$taskFlags+='LUMENWING_TEST_RENDER_DYNARMIC=1'}
if($SourceDynarmic){$taskFlags+='LUMENWING_TEST_SOURCE_DYNARMIC=1'}
if($SourceBranchCache){
    if($SourceVictimCache){throw 'Choose one source emulator build.'}
    $taskFlags+=@('LUMENWING_TEST_SOURCE_UNICORN=/root/macrun-tools/unicorn-src/unicorn-2.1.4/build-branch-cache','LUMENWING_TEST_SOURCE_BRANCH_CACHE=1')
}
if($SourceVictimCache){$taskFlags+=@('LUMENWING_TEST_SOURCE_UNICORN=/root/macrun-tools/unicorn-src/unicorn-2.1.4/build-victim-cache','LUMENWING_TEST_SOURCE_TB_VICTIM_CACHE=1')}
if($NoSourceProgress){$taskFlags+=@("LUMENWING_TEST_SOURCE_HARNESS=$taskLinuxWork/capture-profiled-source.py",'LUMENWING_SOURCE_PROGRESS=','LUMENWING_CHILD_REPORT_ON_CLOSE=1')}
if($ForwardTrace){
    if($EmulatorBuild -ne 'build-forward-trace'){throw 'Forward trace requires its isolated emulator build.'}
    $taskFlags+='LUMENWING_TCG_FORWARD_TRACE=1'
}
if($BatchClear){
    if(-not $ClearTarget){throw 'Batched clear requires transparent target clearing.'}
    $taskFlags+='LUMENWING_CA_BATCH_CLEAR=1'
}
if($DatabaseServices){
    if(-not $Services){throw 'Database service run requires child services.'}
    $taskFlags=$taskFlags | Where-Object {-not $_.StartsWith('LUMENWING_LAUNCH_SERVICES=')}
    $taskFlags+='LUMENWING_LAUNCH_SERVICES=com.apple.iconservices,com.apple.iconservices.store,com.apple.lsd.mapdb,com.apple.lsd.modifydb'
}
if($ChildProgress){$taskFlags+=@('LUMENWING_CHILD_PROGRESS=1','LUMENWING_CHILD_REPORT_ON_CLOSE=1')}
if($Profile){$taskFlags+='LUMENWING_RENDER_CPU_TIMES=1'}
$taskConfig=Join-Path $taskRoot "outputs/$Name-config.json"
if(Test-Path -LiteralPath $taskConfig){throw 'Use a fresh live name.'}
@{name=$Name;environment=$taskFlags;actual_live_source=$true;sustained_60_fps_verified=$false;
    gpu_presentation=$GpuPresentation.IsPresent;gpu_buffered=$GpuBuffered.IsPresent} |
    ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $taskConfig
if($DirectWindow){
    & (Join-Path $taskWork 'start-native-metal-server.ps1') -SessionName $Name -NativeWindow -Profile:$Profile -BinaryQueue:$BinaryQueue -NativePixels:$NativePixels -GpuPresentation:$GpuPresentation -GpuBuffered:$GpuBuffered `
        -TimingBase "$taskWork/$taskClock" -InputDescriptor "$taskWork/$Name-input.json"
}else{& (Join-Path $taskWork 'start-native-metal-server.ps1') -SessionName $Name -Profile:$Profile -BinaryQueue:$BinaryQueue}
$taskSourceArgs=@('-d','Ubuntu-24.04','-u','root','--','env')+$taskFlags+@(
    'python3','-u',"$taskLinuxWork/launch-labelled-live.py","xcode-$Name",$taskStream)
$taskSource=Start-Process wsl.exe -ArgumentList $taskSourceArgs -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput "$taskWork/$Name-launch.stdout.txt" -RedirectStandardError "$taskWork/$Name-launch.stderr.txt"
$taskViewerArgs=@('C:/Users/ekfb2/projects/macrun/windows/native_viewer.py',
    '--library',"$taskWork/macrun_native_viewer_udp.dll",'--stream-descriptor',"$taskOld/$taskStream",
    '--presentation-log',"$taskRoot/outputs/$Name-presentation.jsonl",'--timing-descriptor-base',"$taskWork/$taskClock")
$taskViewerId=$null
if(-not $DirectWindow){
    $taskViewer=Start-Process python -ArgumentList $taskViewerArgs -WindowStyle Normal -PassThru `
        -RedirectStandardOutput "$taskWork/$Name-viewer.stdout.txt" -RedirectStandardError "$taskWork/$Name-viewer.stderr.txt"
    $taskViewerId=$taskViewer.Id
}
@{source_windows_pid=$taskSource.Id;viewer_pid=$taskViewerId;direct_window=$DirectWindow.IsPresent;name=$Name;output="/root/macrun-prof/xcode-$Name"} |
    ConvertTo-Json | Set-Content -LiteralPath "$taskWork/$Name-processes.json"
@{source_windows_pid=$taskSource.Id;viewer_pid=$taskViewerId;direct_window=$DirectWindow.IsPresent;name=$Name} | ConvertTo-Json -Compress
