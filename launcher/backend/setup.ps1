# Explicit clean-machine setup. Run from a Windows checkout, on a disposable WSL instance.
[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$Bundle,
  [string]$Xip,
  [string]$Ipsw,
  [switch]$InstallPrerequisites,
  [switch]$InstallSimulatorRuntime
)
$ErrorActionPreference='Stop'
$repo=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$ubuntu=@('-d','Ubuntu-24.04','-u','root','--exec')
function Invoke-LumenwingLinux {
  param([string[]]$Arguments)
  & wsl.exe @ubuntu @Arguments
  if($LASTEXITCODE){throw "WSL stopped at $($Arguments[0]) (exit $LASTEXITCODE)"}
}
function Get-LumenwingPath([string]$Path) {
  $p=(Resolve-Path -LiteralPath $Path).Path
  if($p -notmatch '^[A-Za-z]:\\'){throw 'A local Windows drive is required.'}
  $s=(& wsl.exe @ubuntu wslpath -u $p.Replace('\','/')).Trim()
  if($LASTEXITCODE -or !$s){throw 'Unable to resolve the file inside WSL.'}
  $s
}
function Get-LumenwingState {
  $s=Invoke-LumenwingLinux -Arguments @('python3','-B',"$root/launcher/backend/runtime.py",'probe')
  $s | ConvertFrom-Json
}
if(!([Environment]::Is64BitOperatingSystem)){throw 'Use Windows x64.'}
& node -e 'process.exit(parseInt(process.versions.node)<22?1:0)'
if($LASTEXITCODE){throw 'Node 22 or newer is required.'}
& python -c 'import sys;sys.exit(sys.version_info<(3,11))'
if($LASTEXITCODE){throw 'Install Python 3.11 or newer for Windows.'}
$root=Get-LumenwingPath $repo
$initial=Get-LumenwingState
if($initial.active.Count){ throw 'Close the running Xcode guest before installing.' }
$tools='/root/macrun-tools'
$needMacOS=$initial.macOSMissing
$restoreSource='--download'
if(!$initial.build){
  if(!$Xip -or (Split-Path $Xip -Leaf) -ne 'Xcode_27.2.xip'){throw 'Supply -Xip with the original Xcode_27.2.xip.'}
  $xipLinux=Get-LumenwingPath $Xip
}
if($needMacOS -and $Ipsw){
  if((Split-Path $Ipsw -Leaf) -ne 'UniversalMac_27.2_26B123_Restore.ipsw'){throw 'Supply -Ipsw with the original UniversalMac_27.2_26B123_Restore.ipsw.'}
  $restoreSource=Get-LumenwingPath $Ipsw
}
$needSimulator=$InstallSimulatorRuntime -and $initial.system -contains 'iOS 27.2 simulator (24B8117)'
$required=0
if(!$initial.build){$required+=12GB}
if($initial.packagesMissing){$required+=1GB}
if($needMacOS){$required+=40GB}
if($needSimulator){$required+=40GB}
if($InstallPrerequisites){$required+=5GB}
if($required){
  $distro=Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Lxss' | Get-ItemProperty | Where-Object DistributionName -eq 'Ubuntu-24.04'
  if(!$distro -or $distro.Version -ne 2){throw 'Ubuntu-24.04 on WSL 2 is required.'}
  $drive=([IO.DriveInfo]::new(($distro.BasePath -replace '^\\\\\?\\','').Substring(0,3)))
  if($drive.AvailableFreeSpace -lt $required -or $initial.free -lt $required){
    throw "Allow at least $($required/1GB) GiB free in Ubuntu and on $($drive.Name) before extraction."
  }
}
if($InstallPrerequisites){
  Invoke-LumenwingLinux -Arguments @('bash',"$root/launcher/backend/bootstrap.sh")
}elseif($initial.wsl -like 'Run python3 tools/simulator/build_task_link_native.py*'){
  Invoke-LumenwingLinux -Arguments @('python3','-B',"$root/tools/simulator/build_task_link_native.py")
}
& "$PSScriptRoot\..\install-runtime.ps1" -Bundle $Bundle
$state=Get-LumenwingState
if($state.wsl.Count -or $state.emulator.Count -or $state.presenter.Count){
  throw "Check prerequisites. $($state.wsl) $($state.emulator) $($state.presenter)"
}
if(!$state.build){
  Invoke-LumenwingLinux -Arguments @('python3','-B',"$root/launcher/backend/runtime.py",'install',$xipLinux)
  $state=Get-LumenwingState
}
if($state.xcode.Count){throw "Check the Xcode installation. $($state.xcode)"}
if($state.packagesMissing){
  Invoke-LumenwingLinux -Arguments @('python3','-B',"$root/launcher/backend/runtime.py",'packages')
}
if($needMacOS){
  Invoke-LumenwingLinux -Arguments @('env',"PATH=$tools/ipsw-v3.1.741:$tools/apfs-fuse/build:/usr/bin:/bin:/usr/sbin:/sbin",'python3','-B',"$root/launcher/backend/restore.py",$restoreSource)
}
$state=Get-LumenwingState
if($InstallSimulatorRuntime -and $state.system -contains 'iOS 27.2 simulator (24B8117)'){
  Invoke-LumenwingLinux -Arguments @('bash',"$root/launcher/backend/simulator.sh")
}
& node "$PSScriptRoot\cli.mjs" status
if($LASTEXITCODE){throw 'Launcher status check failed.'}
$state=Get-LumenwingState
if($state.system.Count){throw "Setup incomplete. $($state.system)"}
if(!$state.accepted){Write-Output 'Review the licence with node launcher/backend/cli.mjs license if this profile has not accepted it yet.'}
Write-Output 'Run node launcher/backend/cli.mjs verify before your first launch.'
