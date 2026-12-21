# Starts the web GCS / Parts Configurator:  http://127.0.0.1:8080      (stop with Ctrl+C)
# Usage: scripts\configurator.ps1 [-Port 8080] [-BindAddress 127.0.0.1] [-Browser]
param([int]$Port = 8080, [string]$BindAddress = '127.0.0.1', [switch]$Browser)
. (Join-Path $PSScriptRoot 'common.ps1')
Assert-Uv
Push-Location $AppDir
try {
    Invoke-Program uv @('sync', '--quiet', '--frozen', '--no-default-groups', '--inexact')
    $python = Join-Path $AppDir '.venv\Scripts\python.exe'
    $options = @('-m', 'app.launcher', '--port', "$Port", '--host', $BindAddress)
    if (-not $Browser) { $options += '--no-browser' }
    & $python @options
    exit $LASTEXITCODE
} finally { Pop-Location }
