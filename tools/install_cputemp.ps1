# Sets up CPU temperature. Run elevated by the app's "Enable CPU temperature" button.
#  - builds the small helper (cputemp.cs) into Program Files, so only admins can alter it
#  - registers a logon task that runs it elevated, reachable from this PC only
param([switch]$Remove, [Parameter(Mandatory)][string]$User)
$ErrorActionPreference = 'Stop'
$task = 'RGB Center CPU temperature'
$dir  = Join-Path $env:ProgramFiles 'RGBCenter\cputemp'
$exe  = Join-Path $dir 'cputemp.exe'
$log  = Join-Path $PSScriptRoot '..\data\cputemp_setup.log'
try {
  if (Get-ScheduledTask $task -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask $task -ErrorAction SilentlyContinue
    Unregister-ScheduledTask $task -Confirm:$false
    Start-Sleep 1
  }
  if ($Remove) { 'removed' | Out-File $log -Encoding utf8; exit 0 }
  if (-not (Test-Path "$env:ProgramFiles\PawnIO\PawnIOLib.dll")) { throw 'the PawnIO driver (installed with FanControl) was not found' }
  New-Item -ItemType Directory -Force $dir | Out-Null
  Copy-Item (Join-Path $PSScriptRoot 'IntelMSR.bin') $dir -Force
  if (Test-Path $exe) { Remove-Item $exe -Force }
  Add-Type -Path (Join-Path $PSScriptRoot 'cputemp.cs') -OutputAssembly $exe -OutputType WindowsApplication
  $a = New-ScheduledTaskAction -Execute $exe
  $t = New-ScheduledTaskTrigger -AtLogOn -User $User
  $p = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Highest
  $s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
  Register-ScheduledTask $task -Action $a -Trigger $t -Principal $p -Settings $s -Description 'Reads the CPU temperature for RGB Center' | Out-Null
  Start-ScheduledTask $task
  'ok' | Out-File $log -Encoding utf8
} catch { "error: $_" | Out-File $log -Encoding utf8; exit 1 }
