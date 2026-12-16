# Run from the extracted Windows ZIP in an interactive PowerShell window.
[CmdletBinding()]
param([string]$Xip, [string]$Ipsw)
$ErrorActionPreference='Stop'
if($Xip){$Xip=(Resolve-Path -LiteralPath $Xip).Path}
if($Ipsw){$Ipsw=(Resolve-Path -LiteralPath $Ipsw).Path}
Set-Location -LiteralPath $PSScriptRoot
if(!(Test-Path -LiteralPath '.\runtime\windows\xnu_m2v_before_gpu_present.dll')){
    throw 'Extract the Windows ZIP with the runtime. GitHub source archives do not include the binaries.'
}
foreach($command in 'wsl.exe','node.exe','python.exe'){
    if(!(Get-Command $command -ErrorAction SilentlyContinue)){throw "Missing $command. See START-HERE.txt."}
}
Write-Host 'Lumenwing v0.0.2  |  Experimental setup'
Write-Host 'Use a dedicated Ubuntu-24.04 distro on WSL 2. Setup installs packages as root,'
Write-Host 'builds local helpers and imports Xcode, macOS and iOS support files.'
Write-Host 'Expect large downloads. Plan for at least 110 GiB free plus the XIP archive.'
if(!$Xip){
    $Xip=(Read-Host 'Path to Xcode_27.2.xip (leave blank to reuse an installed copy)').Trim().Trim('"')
}
if((Read-Host 'Type INSTALL to continue') -cne 'INSTALL'){return}
$params=@{Bundle=(Join-Path $PSScriptRoot 'runtime');InstallPrerequisites=$true;InstallSimulatorRuntime=$true}
if($Xip){$params.Xip=$Xip}
if($Ipsw){$params.Ipsw=$Ipsw}
& "$PSScriptRoot\launcher\backend\setup.ps1" @params
Write-Host 'Review the Xcode licence in the launcher if requested. Then run node launcher/backend/cli.mjs verify.'
Write-Host 'Open Lumenwing.exe from this folder.'
