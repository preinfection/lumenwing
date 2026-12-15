# Host-only. Select the three launcher statements through its AST without running Xcode.
$ErrorActionPreference='Stop'
$errorsParse=$null
$path=Join-Path $PSScriptRoot ../tools/live/xcode-live.ps1
$ast=[Management.Automation.Language.Parser]::ParseFile($path,[ref]$null,[ref]$errorsParse)
if($errorsParse){throw $errorsParse[0]}
if('InstrumentsArbiter' -notin $ast.ParamBlock.Parameters.Name.VariablePath.UserPath){throw 'Missing parameter'}
$stmts=$ast.EndBlock.Statements | Where-Object { $_.Extent.Text -match '^if\(\$(InstrumentsArbiter|SystemServices|GuestDeveloperMode)\b' }
if($stmts.Count -ne 3){throw 'Unexpected services statement shape'}
$program=[scriptblock]::Create(($stmts.Extent.Text -join [Environment]::NewLine))
for($flags=0;$flags -lt 8;$flags++){
    $InstrumentsArbiter=[bool]($flags -band 1)
    $SystemServices=[bool]($flags -band 2)
    $GuestDeveloperMode=[bool]($flags -band 4)
    $wslArgs=@()
    $rejected=$false
    try{. $program}
    catch{
        if($_.Exception.Message -notlike 'The Instruments arbiter requires*'){throw}
        $rejected=$true
    }
    if($rejected -ne ($InstrumentsArbiter -and $flags -ne 7)){throw "Invalid request handling $flags"}
    if($rejected){continue}
    $list=@($wslArgs | Where-Object { $_ -like 'LUMENWING_LAUNCH_SERVICES=*' })
    if($list.Count -ne [int]$SystemServices){throw "Service list count $flags"}
    $names=($list -join '').Replace('LUMENWING_LAUNCH_SERVICES=','').Split(',')
    if(('com.apple.trustd' -in $names) -ne $SystemServices){throw "trustd $flags"}
    if(('LUMENWING_DEVELOPER_MODE=1' -in $wslArgs) -ne $GuestDeveloperMode){throw "Developer mode $flags"}
    if(('com.apple.dt.instruments.dtarbiter.xpc' -in $names) -ne $InstrumentsArbiter){throw "Arbiter $flags"}
}
Write-Output '8 launcher combinations passed'
