param(
    [Parameter(Mandatory=$true)][string]$Compiler,
    [Parameter(Mandatory=$true)][string]$Output
)
$ErrorActionPreference='Stop'
$taskRoot=Split-Path -Parent $PSScriptRoot
$taskOutput=[System.IO.Path]::GetFullPath($Output)
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $taskOutput) | Out-Null
& $Compiler -std=c++17 -O2 -Wall -Wextra -Werror -shared -static (Join-Path $taskRoot 'windows/native_metal_dispatch.cpp') -o $taskOutput
if($LASTEXITCODE -ne 0){throw 'Native Metal dispatcher compilation failed'}
Get-FileHash -Algorithm SHA256 -LiteralPath $taskOutput
