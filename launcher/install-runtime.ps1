[CmdletBinding()]
param([Parameter(Mandatory)][string]$Bundle)
$ErrorActionPreference = 'Stop'
$source = (Resolve-Path -LiteralPath $Bundle).Path
if($source -notmatch '^[a-zA-Z]:\\'){throw 'Select a bundle on a local drive.'}
$manifest = Get-Content -Raw -LiteralPath "$PSScriptRoot\backend\native-27.2.json" | ConvertFrom-Json
function Test-LumenwingFiles([string]$folder,[string]$prefix) {
    foreach($entry in $manifest.PSObject.Properties) {
        if(!$entry.Name.StartsWith($prefix)){continue}
        $file = Join-Path $folder $entry.Name.Substring($prefix.Length)
        if((Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash -ne $entry.Value){
            throw "Incorrect runtime file $($entry.Name)"
        }
    }
}
Test-LumenwingFiles $source ''
$target = Join-Path $env:LOCALAPPDATA 'Lumenwing\native-27.2-v002'
if(Test-Path -LiteralPath $target){Test-LumenwingFiles $target 'windows/'}
$wsl = @('-d','Ubuntu-24.04','-u','root','--exec')
$script = (& wsl.exe @wsl wslpath -u "$PSScriptRoot/backend/provision.py".Replace('\','/')).Trim()
if($LASTEXITCODE){throw 'Ubuntu-24.04 is required.'}
$linux = (& wsl.exe @wsl wslpath -u $source.Replace('\','/')).Trim()
if($LASTEXITCODE){throw 'The bundle is inaccessible to WSL.'}
& wsl.exe @wsl python3 -B $script native $linux
if($LASTEXITCODE){throw 'The Linux runtime was not installed.'}
if(!(Test-Path -LiteralPath $target)){
    $stage = "$target.$([guid]::NewGuid())"
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    foreach($entry in $manifest.PSObject.Properties){
        if($entry.Name.StartsWith('windows/')){
            Copy-Item -LiteralPath (Join-Path $source $entry.Name) -Destination $stage
        }
    }
    Test-LumenwingFiles $stage 'windows/'
    [IO.Directory]::Move($stage,$target)
}
$cache=Join-Path $target 'native-metal-replay-windows-1\shader-cache'
[IO.Directory]::CreateDirectory($cache) | Out-Null
Write-Output "Verified local runtime at $target"

