# Download bytes [START, START+SIZE) of the macOS 27.2 IPSW (the stored system volume member) in 16 resumable ranges with Windows curl.
$url='https://updates.cdn-apple.com/2026FallFCS/c9671975-52db-4fb5-9af2-00217169ba8d/UniversalMac_27.2_26B123_Restore.ipsw'
$start=[int64]1929874981; $size=[int64]11274289152; $n=16; $dir='E:\lumenwing-macos-27.2\parts'
New-Item -ItemType Directory -Force $dir | Out-Null
$step=[int64][math]::Ceiling($size/$n)
$jobs=foreach($i in 0..($n-1)){
  $a=$i*$step; $b=[math]::Min($size,($i+1)*$step)-1; $f=Join-Path $dir ('p{0:D2}' -f $i)
  Start-Job -ArgumentList $url,$start,$a,$b,$f -ScriptBlock { param($url,$start,$a,$b,$f)
    for($t=0;$t -lt 200;$t++){
      $have=if(Test-Path $f){(Get-Item $f).Length}else{0}; $want=$b-$a+1
      if($have -ge $want){break}
      $s=$start+$a+$have; $e=$start+$b
      & curl.exe -s -S --fail --max-time 1800 --speed-limit 20000 --speed-time 60 -r "$s-$e" $url -o "$f.tmp" 2>$null
      if(Test-Path "$f.tmp"){ $in=[IO.File]::OpenRead("$f.tmp"); $out=[IO.File]::Open($f,'Append'); $in.CopyTo($out); $in.Close(); $out.Close(); Remove-Item "$f.tmp" }
      Start-Sleep 2 }
  } }
$t0=Get-Date
while(($jobs|Where-Object State -eq 'Running').Count -gt 0){
  Start-Sleep 30
  $got=(Get-ChildItem $dir -File | Measure-Object Length -Sum).Sum
  "PROGRESS {0:N2}/{1:N2} GB {2:N1} MB/s" -f ($got/1GB),($size/1GB),($got/1MB/((Get-Date)-$t0).TotalSeconds) | Out-File -Append E:\lumenwing-macos-27.2\dl.log -Encoding ascii
}
$got=(Get-ChildItem $dir -File -Filter 'p??' | Measure-Object Length -Sum).Sum
$(if($got -eq $size){"DONE $got"}else{"INCOMPLETE $got"}) | Out-File -Append E:\lumenwing-macos-27.2\dl.log -Encoding ascii
