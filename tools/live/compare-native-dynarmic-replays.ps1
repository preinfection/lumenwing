param([string]$Prefix='native-dynarmic-recorded')
$ErrorActionPreference='Stop'
# Run only after the separate live scrolling measurement has ended.
$taskOldBatch=$env:MACRUN_TEST_BATCH_CLEAR
$taskOldTime=$env:MACRUN_TEST_RECORDED_TIME
try {
    $env:MACRUN_TEST_BATCH_CLEAR='1';$env:MACRUN_TEST_RECORDED_TIME='1'
    foreach($taskCase in @(@('control-a',$false),@('enabled-a',$true),@('enabled-b',$true),@('control-b',$false))){
        $taskUseVictim=[bool]$taskCase[1]
        & (Join-Path $PSScriptRoot 'run-native-case.ps1') -Name "$Prefix-$($taskCase[0])" -CpuPageSize 4096 `
            -ClearTarget -DeferSubmits -Commits 40 -EmulatorBuild build-coordinated-tuned -Profile -BinaryQueue `
            -NativeDamage -Dynarmic:$taskUseVictim
        if($LASTEXITCODE){throw "Saved replay failed: $($taskCase[0])"}
    }
} finally {
    $env:MACRUN_TEST_BATCH_CLEAR=$taskOldBatch;$env:MACRUN_TEST_RECORDED_TIME=$taskOldTime
}
