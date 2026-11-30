# Let Luna Lumia switch the PC's fan modes (Silent, Standard, Turbo, Full Speed) through FanControl
# (https://getfancontrol.com). Run from an admin PowerShell; install.ps1 -Fans runs it for you. See
# "Fan modes" in the README.
#
# Each mode is a FanControl configuration ("Lumia Silent.json", ...). FanControl runs as admin, so the fan
# helper (lumia_fans.ps1) that switches them does too, from a scheduled task at sign-in. It is copied to
# Program Files, where only an admin can change it, and talks to the bridge (which runs as you) through
# two files in the bridge's folder.

param(
    [string]$InstallDir = "$env:LOCALAPPDATA\LunaLumia\icue-bridge",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$TaskName = "Luna Lumia fans"
$HelperDir = Join-Path $env:ProgramFiles "LunaLumia"
$Helper = Join-Path $HelperDir "lumia_fans.ps1"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not (New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Fan modes need an admin PowerShell: open one and run this again."
}

function Stop-Helper {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name = 'powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*lumia_fans.ps1*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($Uninstall) {
    Stop-Helper
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $HelperDir -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $InstallDir "fans_state.json"), (Join-Path $InstallDir "fans_request.json"), (Join-Path $InstallDir "fans_mode.txt") -ErrorAction SilentlyContinue
    Write-Host "Removed the fan helper. FanControl keeps its last configuration."
    return
}

$fanControl = "${env:ProgramFiles(x86)}\FanControl\FanControl.exe"
if (-not (Test-Path $fanControl)) { throw "FanControl is not installed: winget install Rem0o.FanControl, open it once, then run this again." }
if (-not (Test-Path $InstallDir)) { throw "The bridge is not installed in ${InstallDir}: run install.ps1 first." }

Stop-Helper
New-Item -ItemType Directory -Force -Path $HelperDir | Out-Null
Copy-Item (Join-Path $PSScriptRoot "lumia_fans.ps1") $Helper -Force
# The Super I/O unlock for NCT6701D boards, and the signed PawnIO module it loads.
Copy-Item (Join-Path $PSScriptRoot "pawnio_lpc.ps1") $HelperDir -Force
Copy-Item (Join-Path $PSScriptRoot "pawnio") $HelperDir -Recurse -Force

$user = "$env:USERDOMAIN\$env:USERNAME"
$powerShell = Join-Path $PSHOME "powershell.exe"
$action = New-ScheduledTaskAction -Execute $powerShell `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Helper`" -Folder `"$InstallDir`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

$state = Join-Path $InstallDir "fans_state.json"
foreach ($second in 1..10) {
    if (Test-Path $state) { break }
    Start-Sleep -Seconds 1
}
if (Test-Path $state) {
    $ready = (Get-Content $state -Raw | ConvertFrom-Json).ready
    Write-Host "The fan helper is running. Modes with a FanControl configuration: $($ready -join ', ')"
} else {
    Write-Host "The fan helper did not start. Check $InstallDir\lumia_fans.log"
}
