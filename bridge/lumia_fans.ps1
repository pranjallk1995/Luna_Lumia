# Luna Lumia's fan helper: switches the PC's fan mode (Silent, Standard, Turbo, Full Speed) by loading the
# matching FanControl configuration ("Lumia Silent.json", ...) with FanControl.exe -c, which changes the
# configuration of the FanControl already running. FanControl runs as admin, so this helper does too.
#
# install_fans.ps1 copies this to Program Files (so only an admin can change what runs as admin) and starts
# it at sign-in. The bridge, which runs as you, asks through fans_request.json ({"id", "mode"}) in its
# folder and reads the answer, and which modes are ready, from fans_state.json there.

param(
    [Parameter(Mandatory = $true)][string]$Folder,
    [string]$FanControl = "${env:ProgramFiles(x86)}\FanControl\FanControl.exe"
)

$ErrorActionPreference = "Stop"
$Request = Join-Path $Folder "fans_request.json"
$StateFile = Join-Path $Folder "fans_state.json"
$ModeFile = Join-Path $Folder "fans_mode.txt"
$Log = Join-Path $Folder "lumia_fans.log"
$Configurations = Join-Path (Split-Path $FanControl) "Configurations"
$Utf8NoBom = New-Object Text.UTF8Encoding($false)
# Lumia's mode names and the FanControl configuration each one loads.
$Configs = [ordered]@{
    "silent"     = "Lumia Silent.json"
    "standard"   = "Lumia Standard.json"
    "turbo"      = "Lumia Turbo.json"
    "full speed" = "Lumia Full Speed.json"
}

function Write-Log($text) {
    Add-Content -Path $Log -Value "$(Get-Date -Format s) $text" -Encoding UTF8
}

function Get-Mode {
    if (Test-Path $ModeFile) { return (Get-Content $ModeFile -Raw).Trim() }
    return $null
}

function Save-State($id, $problem) {
    $ready = @($Configs.Keys | Where-Object { Test-Path (Join-Path $Configurations $Configs[$_]) })
    $current = [ordered]@{
        at          = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        id          = $id
        mode        = Get-Mode
        ready       = $ready
        fan_control = [bool](Get-Process FanControl -ErrorAction SilentlyContinue)
        error       = $problem
    }
    $temporary = "$StateFile.tmp"
    [IO.File]::WriteAllText($temporary, ($current | ConvertTo-Json -Depth 3 -Compress), $Utf8NoBom)
    Move-Item -Path $temporary -Destination $StateFile -Force
}

function Set-Mode($mode) {
    if (-not $Configs.Contains($mode)) { return "Unknown fan mode: $mode" }
    if (-not (Test-Path $FanControl)) { return "FanControl is not installed in $FanControl" }
    $config = $Configs[$mode]
    if (-not (Test-Path (Join-Path $Configurations $config))) {
        return "FanControl has no '$config' configuration yet: save one in FanControl's Configurations folder"
    }
    # Hands the configuration to the FanControl already running, or starts it with that configuration.
    Start-Process -FilePath $FanControl -ArgumentList "-c", "`"$config`"", "-m" -WorkingDirectory (Split-Path $FanControl)
    [IO.File]::WriteAllText($ModeFile, $mode, $Utf8NoBom)
    return $null
}

$single = New-Object Threading.Mutex($false, "Global\LunaLumiaFans")
if (-not $single.WaitOne(0)) { exit 0 }  # one helper at a time
try {
    $lastId = $null
    Save-State $lastId $null
    $saved = Get-Date
    Write-Log "Started; fan mode is $(Get-Mode)"
    while ($true) {
        if (Test-Path $Request) {
            $ask = $null
            try { $ask = Get-Content $Request -Raw | ConvertFrom-Json } catch { }
            Remove-Item $Request -ErrorAction SilentlyContinue
            if ($ask) {
                $lastId = [string]$ask.id
                $problem = $null
                try { $problem = Set-Mode ([string]$ask.mode).ToLower() } catch { $problem = $_.Exception.Message }
                if ($problem) { Write-Log $problem } else { Write-Log "Fan mode set to $($ask.mode)" }
                Save-State $lastId $problem
                $saved = Get-Date
            }
        } elseif (((Get-Date) - $saved).TotalSeconds -ge 15) {
            # Keep "at" fresh (the bridge treats an old one as a stopped helper) and the ready list current.
            try { Save-State $lastId $null } catch { Write-Log $_.Exception.Message }
            $saved = Get-Date
        }
        Start-Sleep -Milliseconds 300
    }
} catch {
    Write-Log "Stopped: $($_.Exception.Message)"
    throw
} finally {
    $single.ReleaseMutex()
}
