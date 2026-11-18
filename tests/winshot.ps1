# Captures one window (by process path prefix) to a PNG, even if other windows cover it.
# Uses PrintWindow with PW_RENDERFULLCONTENT, so no keyboard/mouse input is needed.
#   powershell -File winshot.ps1 -PathPrefix "C:\...\apps\OpenMTP" -Out shot.png
param([string]$PathPrefix, [Parameter(Mandatory)] [string]$Out, [string]$Title)
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class W {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint flags);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindow(string c, string t);
}
"@
if ($Title) {
  $h = [W]::FindWindow($null, $Title)
  if ($h -eq [IntPtr]::Zero) { Write-Output "no window titled $Title"; exit 1 }
  $p = [pscustomobject]@{ MainWindowTitle = $Title }
} else {
  $p = Get-Process | Where-Object { $_.Path -like "$PathPrefix\*" -and $_.MainWindowHandle -ne 0 } |
    Sort-Object { $_.MainWindowTitle -eq 'Error' } | Select-Object -First 1
  if (-not $p) { Write-Output "no window"; exit 1 }
  $h = $p.MainWindowHandle
}
$r = New-Object W+RECT; [void][W]::GetWindowRect($h, [ref]$r)
$w = $r.R - $r.L; $hh = $r.B - $r.T
if ($w -le 0 -or $hh -le 0) { Write-Output "window has no size"; exit 1 }
$bmp = New-Object System.Drawing.Bitmap $w, $hh
$g = [System.Drawing.Graphics]::FromImage($bmp); $dc = $g.GetHdc()
[void][W]::PrintWindow($h, $dc, 2)
$g.ReleaseHdc($dc); $g.Dispose(); $bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
Write-Output "$($p.MainWindowTitle) ${w}x${hh} -> $Out"
