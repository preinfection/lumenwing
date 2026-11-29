param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-z0-9-]+$')][string]$Name,
    [ValidateSet(1024,4096)][int]$CpuPageSize=1024,
    [ValidateRange(1,8)][int]$Coalesce=1,
    [switch]$ClearTarget,
    [switch]$DeferSubmits,
    [ValidateRange(1,2000)][int]$Commits=40,
    [string]$Source='',
    [ValidateSet('build-incremental-map','build-coordinated-tuned','build-forward-trace','build-victim-cache','build-lazy-fill','build-branch-cache')][string]$EmulatorBuild='build-incremental-map',
    [switch]$Profile,[switch]$CpuProfile,[switch]$SparseStage,[switch]$BinaryQueue,[switch]$EventWait,[ValidateRange(0,2)][int]$RenderSeedMode=0,[switch]$NativeDamage,[switch]$ForwardTrace,[switch]$VictimCache,[switch]$LazyFill,[switch]$BranchCache,[switch]$Dynarmic,[switch]$MirrorDirty
)
$taskWork=$PSScriptRoot
$taskLinuxWork='/mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work'
$taskFlags=@(
    'LUMENWING_INCREMENTAL_MAP=1','LUMENWING_TCG_DYLD=1','LUMENWING_RAM_HOST_CACHE=1','LUMENWING_TB_PAGE_HASH=0',
    "LUMENWING_CPU_PAGE_SIZE=$CpuPageSize","LUMENWING_CA_COALESCE_COMMITS=$Coalesce",
    "LUMENWING_CA_CLEAR_TARGET=$([int]$ClearTarget.IsPresent)",
    "LUMENWING_METAL_REMOTE_DEFER_SUBMITS=$([int]$DeferSubmits.IsPresent)",
    'LUMENWING_TEST_SETTERS=/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi4_remote2.so',
    'LUMENWING_METAL_REMOTE_DEFER_RESOURCES=1','LUMENWING_METAL_REMOTE_DEFER_ENCODERS=1',
    'LUMENWING_METAL_REMOTE_COMMANDS=/root/macrun-tools/unicorn-fast/libmacrun_metal_remote_queue_v3.so',
    "LUMENWING_METAL_REMOTE_DESCRIPTOR=$taskLinuxWork/$Name.json",
    'LUMENWING_METAL_REMOTE_DIFF=/root/macrun-tools/unicorn-fast/libmacrun_metal_dirty.so',
    "LUMENWING_TEST_UNICORN=/root/macrun-tools/unicorn-src/unicorn-2.1.4/$EmulatorBuild",
    'LUMENWING_TLB_DIRTY_INDEX=1','LUMENWING_TCG_PACGA=1','LUMENWING_TCG_MEMMOVE=1',
    'LUMENWING_NATIVE_MEMMOVE_MIN_BYTES=0','LUMENWING_ENV_EXIT_TEST=1','LUMENWING_NO_DIAGNOSTICS=1'
)
if($Source){$taskFlags+="LUMENWING_TEST_SOURCE=$Source"}
if($BinaryQueue){$taskFlags+='LUMENWING_METAL_BINARY_QUEUE=1'}
if($CpuProfile){$taskFlags+=@('LUMENWING_PROFILE=1','LUMENWING_PROFILE_GRAPH=1')}
if($SparseStage){
    $taskFlags=$taskFlags | Where-Object {-not $_.StartsWith('LUMENWING_TEST_SETTERS=') -and -not $_.StartsWith('LUMENWING_METAL_REMOTE_COMMANDS=')}
    $taskFlags+=@('LUMENWING_TEST_SETTERS=/root/macrun-tools/unicorn-fast/libmacrun_metal_batch_abi5_sparse.so',
        'LUMENWING_METAL_REMOTE_COMMANDS=/root/macrun-tools/unicorn-fast/libmacrun_metal_remote_queue_sparse_v4.so','LUMENWING_METAL_SPARSE_STAGE=1')
}
foreach($taskOverride in @(@('LUMENWING_TEST_QUEUE_LIBRARY','LUMENWING_METAL_REMOTE_COMMANDS'),@('LUMENWING_TEST_SETTER_LIBRARY','LUMENWING_TEST_SETTERS'))){
    $taskOverrideValue=[Environment]::GetEnvironmentVariable($taskOverride[0])
    if($taskOverrideValue){
        $taskFlagPrefix=$taskOverride[1]+'='
        $taskFlags=$taskFlags | Where-Object {-not $_.StartsWith($taskFlagPrefix)}
        $taskFlags+=($taskFlagPrefix+$taskOverrideValue)
    }
}
if($EventWait){$taskFlags+='LUMENWING_CA_EVENT_WAIT=1'}
if($VictimCache){
    if($EmulatorBuild -ne 'build-victim-cache'){throw 'Victim cache requires its isolated emulator build.'}
    $taskFlags+='LUMENWING_TB_VICTIM_CACHE=1'
}
if($LazyFill){
    if($EmulatorBuild -ne 'build-lazy-fill'){throw 'Lazy fill restore requires its isolated emulator build.'}
    $taskFlags+='LUMENWING_LAZY_FILL_RESTORE=1'
} elseif($EmulatorBuild -eq 'build-lazy-fill'){$taskFlags+='LUMENWING_LAZY_FILL_RESTORE=0'}
if($EmulatorBuild -eq 'build-branch-cache'){
    $taskBranch=[int]$BranchCache.IsPresent
    $taskFlags+=@("LUMENWING_LAZY_FILL_RESTORE=$taskBranch","LUMENWING_BTI_FLAGLESS=$taskBranch","LUMENWING_KEEP_JMP_ON_MAP=$taskBranch")
} elseif($BranchCache){throw 'Branch cache switches require build-branch-cache.'}
if($ForwardTrace){
    if($EmulatorBuild -ne 'build-forward-trace'){throw 'Forward trace requires its isolated emulator build.'}
    $taskFlags+='LUMENWING_TCG_FORWARD_TRACE=1'
}
if($Dynarmic){$taskFlags+='LUMENWING_TEST_DYNARMIC=1'}
if($MirrorDirty){$taskFlags+='LUMENWING_METAL_MIRROR_DIRTY=1'}
if($env:LUMENWING_TEST_EXTRA){$taskFlags+=($env:LUMENWING_TEST_EXTRA -split ',')}
$taskFlags+="LUMENWING_CA_RENDER_SEED_MODE=$RenderSeedMode"
if($NativeDamage){$taskFlags+='LUMENWING_CA_NATIVE_DAMAGE=1'}
if($env:LUMENWING_TEST_PARTIAL_CLEAR -eq '1'){$taskFlags+='LUMENWING_CA_PARTIAL_CLEAR=1'}
if($env:LUMENWING_TEST_BATCH_CLEAR -eq '1'){$taskFlags+='LUMENWING_CA_BATCH_CLEAR=1'}
if($env:LUMENWING_TEST_RECORDED_TIME -eq '1'){$taskFlags+='LUMENWING_CA_REPLAY_FRAME_TIME=1'}
if($env:LUMENWING_TEST_NATIVE_TLV -eq '1'){$taskFlags+='LUMENWING_NATIVE_TLV=/root/macrun-tools/unicorn-fast/libmacrun_tlv_v1.so'}
$taskConfig=Join-Path (Split-Path -Parent $taskWork) "outputs/$Name-config.json"
if(Test-Path -LiteralPath $taskConfig){throw 'Use a fresh native case name.'}
@{name=$Name;environment=$taskFlags;max_commits=$Commits;saved_sequence=$true;live_fps_evidence=$false} |
    ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $taskConfig
& (Join-Path $taskWork 'start-native-metal-server.ps1') -SessionName $Name -Profile:$Profile -BinaryQueue:$BinaryQueue
& wsl -d Ubuntu-24.04 -u root -- env @taskFlags python3 -u "$taskLinuxWork/run-render.py" "xcode-$Name" `
    --max-commits $Commits --wall-seconds 120 --metal-remote-descriptor "$taskLinuxWork/$Name.json"
exit $LASTEXITCODE
