param(
    [Parameter(Mandatory=$true)][string]$Compiler,
    [Parameter(Mandatory=$true)][string]$Output
)
$ErrorActionPreference='Stop'
$taskRoot=Split-Path -Parent $PSScriptRoot
$taskSource=Join-Path $taskRoot 'windows/native_viewer.cpp'
$taskOutput=[System.IO.Path]::GetFullPath($Output)
$taskParent=Split-Path -Parent $taskOutput
New-Item -ItemType Directory -Force -Path $taskParent | Out-Null
& $Compiler -std=c++17 -O2 -Wall -Wextra -Werror -shared -static $taskSource -o $taskOutput -luser32 -lgdi32 -ldwmapi -lbcrypt -ldxgi -ldxguid -lws2_32
if($LASTEXITCODE -ne 0){throw 'Native viewer compilation failed'}
Get-FileHash -Algorithm SHA256 -LiteralPath $taskOutput
