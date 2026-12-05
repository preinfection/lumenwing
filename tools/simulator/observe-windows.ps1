[CmdletBinding()]
param(
    [Parameter(Mandatory)] [int] $ViewerPid,
    [Parameter(Mandatory)] [string] $Output,
    [ValidateRange(1, 86400)] [int] $Seconds = 3600,
    [ValidateRange(1, 3600)] [int] $Interval = 30
)

$ErrorActionPreference = 'Stop'
$viewer = Get-Process -Id $ViewerPid
$viewerStart = $viewer.StartTime.ToUniversalTime()
$os = Get-CimInstance Win32_OperatingSystem
$outputPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
$file = [IO.File]::Open($outputPath, [IO.FileMode]::CreateNew)
$writer = [IO.StreamWriter]::new($file)
$writer.AutoFlush = $true
$timer = [Diagnostics.Stopwatch]::StartNew()
$reason = 'interrupted'
$result = 1

try {
    $writer.WriteLine((@{
        kind = 'start'
        viewer_pid = $ViewerPid
        viewer_start_utc = $viewerStart.ToString('o')
        physical_kib = $os.TotalVisibleMemorySize
        planned_seconds = $Seconds
    } | ConvertTo-Json -Compress))

    while ($true) {
        $elapsed = $timer.Elapsed.TotalSeconds
        $final = $elapsed -ge $Seconds
        $current = Get-Process -Id $ViewerPid -ErrorAction SilentlyContinue
        if ($null -eq $current -or $current.StartTime.ToUniversalTime() -ne $viewerStart) {
            $reason = 'original viewer process exited'
            break
        }
        $memory = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
        $writer.WriteLine((@{
            kind = 'sample'
            utc = [DateTime]::UtcNow.ToString('o')
            elapsed_seconds = $elapsed
            viewer_pid = $ViewerPid
            viewer_handles = $current.HandleCount
            viewer_threads = $current.Threads.Count
            viewer_cpu_seconds = $current.TotalProcessorTime.TotalSeconds
            viewer_working_set_bytes = $current.WorkingSet64
            viewer_private_bytes = $current.PrivateMemorySize64
            committed_bytes = $memory.CommittedBytes
            commit_limit_bytes = $memory.CommitLimit
            available_bytes = $memory.AvailableBytes
        } | ConvertTo-Json -Compress))
        if ($final) {
            $reason = 'viewer and Windows resources observed'
            $result = 0
            break
        }
        $next = [Math]::Min($elapsed + $Interval, $Seconds)
        $pause = [Math]::Max(0, $next - $timer.Elapsed.TotalSeconds)
        Start-Sleep -Milliseconds ([int]($pause * 1000))
    }
} catch {
    $reason = $_.Exception.Message
} finally {
    $writer.WriteLine((@{
        kind = 'end'
        reason = $reason
        elapsed_seconds = $timer.Elapsed.TotalSeconds
    } | ConvertTo-Json -Compress))
    $writer.Dispose()
}
exit $result
