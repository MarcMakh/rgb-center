# Sets up RAM lighting. Run elevated by the app's "Enable RAM" button.
#  - copies a RAM-only OpenRGB config to Program Files (so only admins can alter it)
#  - registers a logon task that runs OpenRGB elevated, reachable from this PC only
param([switch]$Remove, [Parameter(Mandatory)][string]$User)
$ErrorActionPreference = 'Stop'
$task = 'RGB Center RAM'
$dir  = Join-Path $env:ProgramFiles 'RGBCenter\openrgb'
$exe  = Join-Path $env:ProgramFiles 'OpenRGB\OpenRGB.exe'
$log  = Join-Path $PSScriptRoot '..\data\ram_setup.log'
try {
  if (Get-ScheduledTask $task -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask $task -ErrorAction SilentlyContinue
    Unregister-ScheduledTask $task -Confirm:$false
  }
  if ($Remove) { 'removed' | Out-File $log -Encoding utf8; exit 0 }
  if (-not (Test-Path $exe)) { throw "OpenRGB is not installed at $exe" }
  New-Item -ItemType Directory -Force $dir | Out-Null
  Copy-Item (Join-Path $PSScriptRoot 'openrgb_ram_only.json') (Join-Path $dir 'OpenRGB.json') -Force
  $a = New-ScheduledTaskAction -Execute $exe -Argument "--server --server-host 127.0.0.1 --server-port 6743 --startminimized --config `"$dir`""
  $t = New-ScheduledTaskTrigger -AtLogOn -User $User
  $p = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Highest
  $s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
  Register-ScheduledTask $task -Action $a -Trigger $t -Principal $p -Settings $s -Description 'OpenRGB for RAM lighting only, used by RGB Center' | Out-Null
  Start-ScheduledTask $task
  'ok' | Out-File $log -Encoding utf8
} catch { "error: $_" | Out-File $log -Encoding utf8; exit 1 }
