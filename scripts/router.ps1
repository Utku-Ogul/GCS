# MAVLink router for a real vehicle: shares one serial link between QGC and the Parts Configurator
# (only one program can open a serial port at a time).
#
#   Flight controller --(USB/telemetry)--> router --> UDP 14550 (QGC)
#                                                 \-> UDP 14551 (Configurator)
#
# Usage: scripts\router.ps1 [-Device COM3] [-Baud 115200]
#   In QGC: TURN OFF the options under Application Settings > General > "AutoConnect: USB",
#   otherwise QGC takes the serial port before the router does. UDP 14550 connects automatically.
param([string]$Device = '', [int]$Baud = 115200)
. (Join-Path $PSScriptRoot 'common.ps1')
Assert-Uv

if (-not $Device) {
    $python = Join-Path $AppDir '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { Stop-Script 'First run: scripts\setup.ps1' }
    $ports = @(& $python -m serial.tools.list_ports -q | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($ports.Count -ne 1) { Stop-Script "Name the serial port: scripts\router.ps1 -Device COM3   (found: $($ports -join ', '))" }
    $Device = $ports[0]
}

# MAVProxy in an environment of its own, like the ArduPilot tools on Linux
$venv = Join-Path $ExternalDir '.venv-mavproxy'
$mavproxy = Join-Path $venv 'Scripts\mavproxy.exe'
$script = Join-Path $venv 'Scripts\mavproxy.py'
if (-not ((Test-Path -LiteralPath $mavproxy) -or (Test-Path -LiteralPath $script))) {
    Write-Log "Installing MAVProxy into $venv"
    New-Item -ItemType Directory -Force -Path $ExternalDir | Out-Null
    Invoke-Program uv @('venv', '--quiet', '--python', '3.12', $venv)
    Invoke-Program uv @('pip', 'install', '--quiet', '--python', (Join-Path $venv 'Scripts\python.exe'), 'MAVProxy')
}
$options = @("--master=$Device", '--baudrate', "$Baud", '--out=udp:127.0.0.1:14550', '--out=udp:127.0.0.1:14551',
    '--daemon', '--non-interactive', "--state-basedir=$env:TEMP")
Write-Log "$Device @ $Baud  ->  udp:14550 (QGC), udp:14551 (Configurator)"
if (Test-Path -LiteralPath $mavproxy) { & $mavproxy @options }
else { & (Join-Path $venv 'Scripts\python.exe') $script @options }
exit $LASTEXITCODE
