# PawnIO module

`LpcIO.bin` is the signed PawnIO module LibreHardwareMonitor uses for Super I/O port access, copied
unmodified from LibreHardwareMonitor (`LibreHardwareMonitorLib/Resources/PawnIo/LpcIO.bin`) and identical
to the one inside FanControl's `LibreHardwareMonitorLib.dll`. Its source is in
[namazso/PawnIO.Modules](https://github.com/namazso/PawnIO.Modules); it is licensed under the LGPL 2.1
(`COPYING`). The PawnIO driver, which FanControl installs, only runs modules signed by its author.

The fan helper loads it to keep the NCT6701D's hardware-monitor I/O space unlocked (see `pawnio_lpc.ps1`).
