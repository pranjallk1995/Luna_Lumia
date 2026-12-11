# Luna Lumia's fan helper: sets the PC's fan speeds through FanControl (https://getfancontrol.com).
#
# Each mode (Silent, Standard, Turbo, Full Speed) is a preset: a speed in percent for each fan. Switching
# writes it into a FanControl configuration ("Lumia Silent.json", ...) built from the one FanControl made
# when it found the fans (userConfig.json), then loads it with FanControl.exe -c, which changes the
# configuration of the FanControl already running. FanControl runs as admin and keeps its configurations
# in Program Files, so this helper runs as admin too.
#
# install_fans.ps1 copies this to Program Files (so only an admin can change what runs as admin) and starts
# it at sign-in. The bridge, which runs as you, asks through fans_request.json ({"id", "mode", "speeds"?})
# in its folder and reads the answer from fans_state.json there. Presets live in fans_presets.json.

param(
    [Parameter(Mandatory = $true)][string]$Folder,
    [string]$FanControl = "${env:ProgramFiles(x86)}\FanControl\FanControl.exe"
)

$ErrorActionPreference = "Stop"
$Request = Join-Path $Folder "fans_request.json"
$StateFile = Join-Path $Folder "fans_state.json"
$PresetFile = Join-Path $Folder "fans_presets.json"
$ModeFile = Join-Path $Folder "fans_mode.txt"
$Log = Join-Path $Folder "lumia_fans.log"
$Configurations = Join-Path (Split-Path $FanControl) "Configurations"
$Template = Join-Path $Configurations "userConfig.json"
$Utf8NoBom = New-Object Text.UTF8Encoding($false)
$Modes = [ordered]@{ "silent" = "Silent"; "standard" = "Standard"; "turbo" = "Turbo"; "full speed" = "Full Speed" }
$Defaults = @{ "silent" = 35; "standard" = 55; "turbo" = 80; "full speed" = 100 }
$Floor = 25  # no fan is ever set below this, so none stops (the CPU fan is one of them)

function Write-Log($text) {
    # A log that cannot be written (open in an editor, say) never stops the helper.
    try { Add-Content -Path $Log -Value "$(Get-Date -Format s) $text" -Encoding UTF8 } catch { }
}

function Read-Json($path) {
    [IO.File]::ReadAllText($path) | ConvertFrom-Json
}

function Write-Json($path, $value) {
    $temporary = "$path.tmp"
    [IO.File]::WriteAllText($temporary, ($value | ConvertTo-Json -Depth 12 -Compress), $Utf8NoBom)
    # The bridge may be reading the file just then, and Windows refuses to replace an open file: try again shortly.
    foreach ($try in 1..10) {
        try {
            Move-Item -Path $temporary -Destination $path -Force
            return
        } catch {
            if ($try -eq 10) { throw }
            Start-Sleep -Milliseconds 50
        }
    }
}

# Fan outputs with nothing on them, hidden from Lumia and left alone ({"hidden": [id, ...]}, from
# install_fans.ps1 -Hide). It sits beside this helper in Program Files, so only an admin can change it.
$LayoutFile = Join-Path $PSScriptRoot "fans_layout.json"

function Get-Fans {
    # The motherboard's fan outputs FanControl found; the graphics card's fans stay with its driver.
    if (-not (Test-Path $Template)) { return @() }
    $hidden = @(if (Test-Path $LayoutFile) { (Read-Json $LayoutFile).hidden })
    @((Read-Json $Template).FanControl.Controls |
        Where-Object { $_.Identifier -like "/lpc/*" -and $hidden -notcontains $_.Identifier } |
        ForEach-Object { [pscustomobject][ordered]@{ id = $_.Identifier; name = $_.NickName } })
}

function Get-Presets {
    $saved = if (Test-Path $PresetFile) { Read-Json $PresetFile } else { $null }
    $presets = [ordered]@{}
    foreach ($mode in $Modes.Keys) {
        $speeds = [ordered]@{}
        foreach ($fan in Get-Fans) {
            $value = if ($saved -and $saved.$mode -and $null -ne $saved.$mode.($fan.id)) { [int]$saved.$mode.($fan.id) } else { $Defaults[$mode] }
            $speeds[$fan.id] = [Math]::Max($Floor, [Math]::Min(100, $value))
        }
        $presets[$mode] = $speeds
    }
    return $presets
}

function Get-Mode {
    if (Test-Path $ModeFile) { return ([IO.File]::ReadAllText($ModeFile)).Trim() }
    return $null
}

function Save-State($id, $problem) {
    $current = [ordered]@{
        at          = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        id          = $id
        mode        = Get-Mode
        ready       = @(if (Test-Path $Template) { $Modes.Keys } else { @() })
        fans        = @(Get-Fans)
        presets     = Get-Presets
        floor       = $Floor
        fan_control = [bool](Get-Process FanControl -ErrorAction SilentlyContinue)
        error       = $problem
    }
    Write-Json $StateFile $current
}

function Set-Mode($mode, $speeds) {
    if (-not $Modes.Contains($mode)) { return "Unknown fan mode: $mode" }
    if (-not (Test-Path $FanControl)) { return "FanControl is not installed in $FanControl" }
    if (-not (Test-Path $Template)) { return "FanControl has not found the fans yet: open it once as admin" }
    $presets = Get-Presets
    if ($speeds) {
        # New speeds for this mode's fans become its preset.
        foreach ($property in $speeds.PSObject.Properties) {
            if ($presets[$mode].Contains($property.Name)) {
                $presets[$mode][$property.Name] = [Math]::Max($Floor, [Math]::Min(100, [int]$property.Value))
            }
        }
        Write-Json $PresetFile $presets
    }
    $config = Read-Json $Template
    foreach ($control in $config.FanControl.Controls) {
        if ($presets[$mode].Contains($control.Identifier)) {
            $control.IsHidden = $false
            $control.Enable = $true
            $control.ManualControl = $true
            $control.ManualControlValue = $presets[$mode][$control.Identifier]
        }
    }
    $name = "Lumia $($Modes[$mode]).json"
    Write-Json (Join-Path $Configurations $name) $config
    # Hands the configuration to the FanControl already running, or starts it with that configuration.
    Start-Process -FilePath $FanControl -ArgumentList "-c", "`"$name`"", "-m" -WorkingDirectory (Split-Path $FanControl)
    [IO.File]::WriteAllText($ModeFile, $mode, $Utf8NoBom)
    $script:FanControlStarted = Get-Date
    return $null
}

# FanControl does not start itself at sign-in, and until it runs no mode reaches the fans: start it (with the
# last mode's configuration, minimized) when the helper starts and whenever it is found closed. A start just
# made gets a minute to show up before it is tried again.
$FanControlStarted = [datetime]::MinValue
function Confirm-FanControl {
    if (Get-Process FanControl -ErrorAction SilentlyContinue) { return }
    if (-not (Test-Path $FanControl)) { return }
    if (((Get-Date) - $script:FanControlStarted).TotalSeconds -lt 60) { return }
    $script:FanControlStarted = Get-Date
    $arguments = @("-m")
    $mode = Get-Mode
    if ($mode -and $Modes.Contains($mode)) {
        $name = "Lumia $($Modes[$mode]).json"
        if (Test-Path (Join-Path $Configurations $name)) { $arguments = @("-c", "`"$name`"", "-m") }
    }
    Start-Process -FilePath $FanControl -ArgumentList $arguments -WorkingDirectory (Split-Path $FanControl)
    Write-Log "FanControl was not running, so it was started ($($arguments -join ' '))"
}

# On an NCT6701D board the fan chip's I/O space is locked again every few seconds, which blocks FanControl
# (see pawnio_lpc.ps1); the loop below clears it each turn.
. (Join-Path $PSScriptRoot "pawnio_lpc.ps1")
$Lpc = [IntPtr]::Zero
$Nct6701dSlot = -1
$Relocks = 0
$RelocksSince = Get-Date
function Start-Unlocking {
    try {
        $script:Lpc = Open-LpcIo (Join-Path $PSScriptRoot "pawnio\LpcIO.bin")
        $script:Nct6701dSlot = Find-Nct6701d $script:Lpc
        if ($script:Nct6701dSlot -ge 0) {
            Write-Log "NCT6701D found: keeping its I/O space unlocked so FanControl's speeds reach the fans"
        } else {
            Close-LpcIo $script:Lpc
            $script:Lpc = [IntPtr]::Zero
        }
    } catch {
        Write-Log "Could not check the fan chip's lock: $($_.Exception.Message)"
    }
}
function Step-Unlocking {
    if ($script:Nct6701dSlot -lt 0) { return }
    try {
        if (Clear-IoSpaceLock $script:Lpc $script:Nct6701dSlot) { $script:Relocks++ }
    } catch {
        Write-Log "Clearing the fan chip's lock failed: $($_.Exception.Message)"
    }
    if (((Get-Date) - $script:RelocksSince).TotalMinutes -ge 30) {
        if ($script:Relocks) { Write-Log "The fan chip locked itself $($script:Relocks) times in 30 minutes; each was cleared" }
        $script:Relocks = 0
        $script:RelocksSince = Get-Date
    }
}

# One helper at a time. A helper that was killed (the keeper stops a stuck one) leaves the mutex abandoned:
# the next one then owns it, and .NET says so with an exception.
$single = New-Object Threading.Mutex($false, "Global\LunaLumiaFans")
try { $owned = $single.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned = $true }
if (-not $owned) { exit 0 }
# A turn that fails is logged and the loop goes on, so one bad moment never stops the fans' helper; the same
# message is logged once until it changes, so a lasting problem does not fill the log every 300 ms.
$lastProblem = $null
function Write-Problem($text) {
    if ($text -ne $script:lastProblem) { Write-Log $text }
    $script:lastProblem = $text
}
try {
    $lastId = $null
    try { Save-State $lastId $null } catch { Write-Log "First heartbeat failed, the loop tries again: $($_.Exception.Message)" }
    $saved = Get-Date
    Write-Log "Started; fan mode is $(Get-Mode)"
    Start-Unlocking
    try { Confirm-FanControl } catch { Write-Log "Could not start FanControl: $($_.Exception.Message)" }
    while ($true) {
        try {
            Step-Unlocking
            if (Test-Path $Request) {
                $ask = $null
                try { $ask = Read-Json $Request } catch { }
                Remove-Item $Request -ErrorAction SilentlyContinue
                if ($ask) {
                    $lastId = [string]$ask.id
                    $problem = $null
                    try { $problem = Set-Mode ([string]$ask.mode).ToLower() $ask.speeds } catch { $problem = $_.Exception.Message }
                    if ($problem) { Write-Log $problem } else { Write-Log "Fan mode set to $($ask.mode)" }
                    $saved = Get-Date
                    Save-State $lastId $problem
                }
            } elseif (((Get-Date) - $saved).TotalSeconds -ge 15) {
                # Keep "at" fresh (the bridge treats an old one as a stopped helper) and the fans current.
                $saved = Get-Date
                Confirm-FanControl
                Save-State $lastId $null
            }
            $lastProblem = $null
        } catch {
            Write-Problem "This turn failed, trying again: $($_.Exception.Message)"
        }
        Start-Sleep -Milliseconds 300
    }
} catch {
    Write-Log "Stopped: $($_.Exception.Message)"
    throw
} finally {
    if ($Lpc -ne [IntPtr]::Zero) { Close-LpcIo $Lpc }
    $single.ReleaseMutex()
}
