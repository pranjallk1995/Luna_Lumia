# Super I/O access through the PawnIO driver and LibreHardwareMonitor's signed LpcIO module (pawnio/LpcIO.bin),
# the same path FanControl uses, for the fan helper. Every access holds LibreHardwareMonitor's ISA bus mutex,
# so it never interleaves with FanControl's.
#
# Why: on ASUS boards with a Nuvoton NCT6701D (B860, B850, Z890, ...), LibreHardwareMonitor never clears the
# chip's hardware-monitor I/O space lock, and the board sets it again every few seconds, so FanControl reads
# 0 RPM and its speeds are ignored (LibreHardwareMonitor issue #2613, pull request #2476). Clearing the lock
# again and again, as that pull request does on every update, lets FanControl's speeds through.
$script:PawnTypes = $null
function Initialize-PawnNative {
    if ($script:PawnTypes) { return }
    $asm = [AppDomain]::CurrentDomain.DefineDynamicAssembly((New-Object Reflection.AssemblyName "LumiaPawnNative"), "Run")
    $mod = $asm.DefineDynamicModule("LumiaPawnNative")
    $type = $mod.DefineType("LumiaPawn", "Public,Class")
    $create = $type.DefinePInvokeMethod("CreateFileW", "kernel32.dll", "Public,Static,PinvokeImpl", "Standard", [IntPtr],
        [Type[]]@([string], [uint32], [uint32], [IntPtr], [uint32], [uint32], [IntPtr]), "Winapi", "Unicode")
    $create.SetImplementationFlags("PreserveSig")
    $ioctl = $type.DefinePInvokeMethod("DeviceIoControl", "kernel32.dll", "Public,Static,PinvokeImpl", "Standard", [bool],
        [Type[]]@([IntPtr], [uint32], [byte[]], [uint32], [byte[]], [uint32], [uint32].MakeByRefType(), [IntPtr]), "Winapi", "Auto")
    $ioctl.SetImplementationFlags("PreserveSig")
    $close = $type.DefinePInvokeMethod("CloseHandle", "kernel32.dll", "Public,Static,PinvokeImpl", "Standard", [bool], [Type[]]@([IntPtr]), "Winapi", "Auto")
    $close.SetImplementationFlags("PreserveSig")
    $script:PawnTypes = $type.CreateType()
}
# PawnIO's control codes: device type 41394 << 16, ored with function 0x821 or 0x841 << 2.
$script:LoadBinary = [uint32]2712805508
$script:Execute = [uint32]2712805636

function Open-LpcIo([string]$ModulePath) {
    Initialize-PawnNative
    $handle = $script:PawnTypes::CreateFileW("\\?\GLOBALROOT\Device\PawnIO", [uint32]3221225472, [uint32]3, [IntPtr]::Zero, [uint32]3, [uint32]0x80, [IntPtr]::Zero)
    if ($handle -eq [IntPtr]::Zero -or $handle -eq [IntPtr]-1) { throw "PawnIO is not available (is it installed, and is this running as admin?)" }
    $blob = [IO.File]::ReadAllBytes($ModulePath)
    $read = [uint32]0
    if (-not $script:PawnTypes::DeviceIoControl($handle, $script:LoadBinary, $blob, [uint32]$blob.Length, $null, [uint32]0, [ref]$read, [IntPtr]::Zero)) {
        $script:PawnTypes::CloseHandle($handle) | Out-Null
        throw "PawnIO refused the LpcIO module"
    }
    return $handle
}
function Invoke-Pawn([IntPtr]$Handle, [string]$Name, [long[]]$Arguments, [int]$OutCount) {
    $buffer = New-Object byte[] (32 + 8 * $Arguments.Count)
    $nameBytes = [Text.Encoding]::ASCII.GetBytes($Name)
    [Array]::Copy($nameBytes, $buffer, [Math]::Min(31, $nameBytes.Length))
    for ($i = 0; $i -lt $Arguments.Count; $i++) { [Array]::Copy([BitConverter]::GetBytes([long]$Arguments[$i]), 0, $buffer, 32 + 8 * $i, 8) }
    $output = New-Object byte[] ([Math]::Max(8, 8 * $OutCount))
    $read = [uint32]0
    if (-not $script:PawnTypes::DeviceIoControl($Handle, $script:Execute, $buffer, [uint32]$buffer.Length, $output, [uint32]$output.Length, [ref]$read, [IntPtr]::Zero)) {
        throw "PawnIO call $Name failed"
    }
    if ($OutCount -gt 0) { return [BitConverter]::ToInt64($output, 0) }
}
function Close-LpcIo([IntPtr]$Handle) { $script:PawnTypes::CloseHandle($Handle) | Out-Null }

# The ISA bus lock every LibreHardwareMonitor program shares (FanControl included).
function Use-IsaBus([scriptblock]$Body) {
    $mutex = New-Object Threading.Mutex($false, "Global\Access_ISABUS.HTP.Method")
    $owned = $false
    try {
        try { $owned = $mutex.WaitOne(1000) } catch [Threading.AbandonedMutexException] { $owned = $true }
        if (-not $owned) { throw "The ISA bus is busy" }
        & $Body
    } finally {
        if ($owned) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

# Nuvoton Super I/O on slot 0 (port 0x2E) or 1 (0x4E): config mode in, work, out.
function Use-Nuvoton([IntPtr]$Handle, [int]$Slot, [scriptblock]$Body) {
    $port = if ($Slot -eq 0) { 0x2E } else { 0x4E }
    Invoke-Pawn $Handle "ioctl_select_slot" @($Slot) 0
    Invoke-Pawn $Handle "ioctl_pio_outb" @($port, 0x87) 0
    Invoke-Pawn $Handle "ioctl_pio_outb" @($port, 0x87) 0
    try { & $Body } finally { Invoke-Pawn $Handle "ioctl_pio_outb" @($port, 0xAA) 0 }
}
function Read-Sio([IntPtr]$Handle, [int]$Register) { [int](Invoke-Pawn $Handle "ioctl_superio_inb" @($Register) 1) }
function Write-Sio([IntPtr]$Handle, [int]$Register, [int]$Value) { Invoke-Pawn $Handle "ioctl_superio_outb" @($Register, $Value) 0 }

$script:Nct6701dId = 0xD806
$script:HardwareMonitorDevice = 0x0B
$script:IoSpaceLockRegister = 0x28
$script:IoSpaceLockBit = 0x10

# The slot (0 = port 0x2E, 1 = 0x4E) of an NCT6701D, or -1 when the board has none.
function Find-Nct6701d([IntPtr]$Handle) {
    foreach ($slot in 0, 1) {
        $script:found = $false
        Use-IsaBus { Use-Nuvoton $Handle $slot {
            $id = ((Read-Sio $Handle 0x20) -shl 8) -bor (Read-Sio $Handle 0x21)
            $script:found = $id -eq $script:Nct6701dId
        } }
        if ($script:found) { return $slot }
    }
    return -1
}

# Clears the NCT6701D's I/O space lock; true when it had been set again since the last call.
function Clear-IoSpaceLock([IntPtr]$Handle, [int]$Slot) {
    $script:wasLocked = $false
    Use-IsaBus { Use-Nuvoton $Handle $Slot {
        Write-Sio $Handle 0x07 $script:HardwareMonitorDevice
        $options = Read-Sio $Handle $script:IoSpaceLockRegister
        if ($options -band $script:IoSpaceLockBit) {
            Write-Sio $Handle $script:IoSpaceLockRegister ($options -band (0xFF -bxor $script:IoSpaceLockBit))
            $script:wasLocked = $true
        }
    } }
    return $script:wasLocked
}
