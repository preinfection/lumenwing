param([Parameter(Mandatory=$true)][ValidatePattern('^[a-z0-9-]+$')][string]$SessionName,
    [switch]$NativeWindow,[string]$TimingBase='',[string]$InputDescriptor='',[switch]$Profile,[switch]$BinaryQueue,[switch]$NativePixels,[switch]$GpuPresentation,[switch]$GpuBuffered)
$taskRoot=Split-Path -Parent $PSScriptRoot
$taskDescriptor=Join-Path $PSScriptRoot ($SessionName+'.json')
if (Test-Path -LiteralPath $taskDescriptor) { throw 'Use a fresh session name; do not infer process liveness from an old descriptor.' }
if($GpuBuffered -and -not $GpuPresentation){throw 'Buffered GPU presentation requires GPU presentation.'}
$taskMetalDll=if($GpuBuffered){'xnu_m2v_gpu_present_buffered.dll'}elseif($GpuPresentation){'xnu_m2v_gpu_present.dll'}else{'xnu_m2v_before_gpu_present.dll'}
if($GpuPresentation -and -not $NativeWindow){throw 'GPU presentation requires its native window.'}
$taskArgs=@('C:/Users/ekfb2/projects/macrun/windows/native_metal_server.py',
    '--library',(Join-Path $PSScriptRoot $taskMetalDll),
    '--descriptor',$taskDescriptor,'--cache',(Join-Path $PSScriptRoot 'native-metal-replay-windows-1/shader-cache'),
    '--host','172.17.80.1',
    '--dll-directory','C:/Users/ekfb2/.rustup/toolchains/1.98.1-x86_64-pc-windows-gnu/lib/rustlib/x86_64-pc-windows-gnu/bin',
    '--dll-directory','C:/Users/ekfb2/.rustup/toolchains/1.98.1-x86_64-pc-windows-gnu/lib/rustlib/x86_64-pc-windows-gnu/bin/self-contained')
$env:LUMENWING_METAL_WORKER='1'
if($Profile){$taskArgs+=@('--timings',(Join-Path $taskRoot "outputs/$SessionName-native-operation-timings.json"))}
if($BinaryQueue){$taskArgs+=@('--native-dispatch-library',(Join-Path $PSScriptRoot 'macrun_native_metal_dispatch.dll'))}
if($GpuPresentation){$taskArgs+='--gpu-presentation'}
$taskProgram='python';$taskStyle='Hidden'
if($NativeWindow){
    $taskViewerDll=if($GpuPresentation){'macrun_native_viewer_gpu.dll'}elseif($NativePixels){'macrun_native_viewer_pixels.dll'}else{'macrun_native_viewer_direct.dll'}
    $taskArgs+=@('--native-viewer-library',(Join-Path $PSScriptRoot $taskViewerDll),
        '--presentation-log',(Join-Path $taskRoot "outputs/$SessionName-presentation.jsonl"),
        '--snapshot-directory',(Join-Path $taskRoot "outputs/$SessionName-snapshots"))
    if($TimingBase){$taskArgs+=@('--timing-descriptor-base',$TimingBase)}
    if($InputDescriptor){$taskArgs+=@('--input-stream-descriptor',$InputDescriptor,'--input-log',(Join-Path $taskRoot "outputs/$SessionName-input.jsonl"))}
    $taskStyle='Normal'
}
if($NativeWindow){
    $taskLaunch=Join-Path $PSScriptRoot ($SessionName+'-server-launch.json')
    @{arguments=$taskArgs;stdout=(Join-Path $PSScriptRoot ($SessionName+'.stdout.txt'));
      stderr=(Join-Path $PSScriptRoot ($SessionName+'.stderr.txt'))} | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $taskLaunch
    $taskServerId=[int](& python (Join-Path $PSScriptRoot 'launch-native-window-server.py') $taskLaunch)
}else{
    $taskServer=Start-Process $taskProgram -ArgumentList $taskArgs -WindowStyle $taskStyle -PassThru `
        -RedirectStandardOutput (Join-Path $PSScriptRoot ($SessionName+'.stdout.txt')) `
        -RedirectStandardError (Join-Path $PSScriptRoot ($SessionName+'.stderr.txt'))
    $taskServerId=$taskServer.Id
}
$taskServerId | Set-Content (Join-Path $PSScriptRoot ($SessionName+'.pid'))
if($NativeWindow){
    $taskPortableDescriptor=$taskDescriptor.Replace('\','/')
    $taskTranslated=(& wsl -d Ubuntu-24.04 -u root -- wslpath -u $taskPortableDescriptor)
    if($LASTEXITCODE -or -not $taskTranslated){throw 'Owned descriptor path could not be translated.'}
    $taskLinuxDescriptor=$taskTranslated.Trim()
    & wsl -d Ubuntu-24.04 -u root -- python3 /mnt/c/Users/ekfb2/Documents/Codex/2026-11-27/files-mentioned-by-the-user-xcode/work/probe-native-endpoint.py $taskLinuxDescriptor
    if($LASTEXITCODE){throw 'Owned native server could not be reached from WSL.'}
}
@{pid=$taskServerId;descriptor=$taskDescriptor} | ConvertTo-Json -Compress
