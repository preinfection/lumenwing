# Opens one converted app, waits, reports windows/errors, captures its window, closes it.
#   powershell -File try-app.ps1 -Name OpenMTP -Shots <dir> [-Wait 20] [-Keep]
param([Parameter(Mandatory)] [string]$Name, [Parameter(Mandatory)] [string]$Shots, [int]$Wait = 20, [switch]$Keep, [switch]$TrayClick,
      [string]$AppsHome = "C:\Users\ekfb2\projects\macrun\.test-home")
$d = Join-Path $AppsHome "apps\$Name"
$exe = Get-ChildItem $d -Filter *.exe | Where-Object { $_.Name -notmatch '^(crashpad|squirrel|chrome_|notification_helper)' } | Select-Object -First 1
Get-Process | Where-Object { $_.Path -like "$d\*" } | Stop-Process -Force -EA SilentlyContinue
if ($TrayClick) { $env:LUMENWING_TRAY_CLICK = "1" } else { Remove-Item Env:LUMENWING_TRAY_CLICK -EA SilentlyContinue }
$p = Start-Process $exe.FullName -WorkingDirectory $d -RedirectStandardError "$d\run.err" -RedirectStandardOutput "$d\run.out" -PassThru
Start-Sleep $Wait
$procs = Get-Process | Where-Object { $_.Path -like "$d\*" }
$wins = ($procs | Where-Object MainWindowTitle | ForEach-Object MainWindowTitle | Select-Object -Unique) -join ' | '
"$Name -> alive=$($procs.Count -gt 0) windows=[$wins]"
Get-Content "$d\run.err", "$d\run.out" -EA SilentlyContinue | Select-String 'macrun:|Uncaught|Error:|TypeError|Cannot find module' |
  Select-Object -First 6 | ForEach-Object { "   ! " + $_.Line.Trim().Substring(0, [Math]::Min(180, $_.Line.Trim().Length)) }
if ($wins) { & "$PSScriptRoot\winshot.ps1" -PathPrefix $d -Out (Join-Path $Shots "$($Name -replace '[^\w-]','_').png") }
if (-not $Keep) { Get-Process | Where-Object { $_.Path -like "$d\*" } | Stop-Process -Force -EA SilentlyContinue }
