# Installs uv (with winget, if it is missing) and the Python environment of the web GCS with the exact versions of uv.lock.
# uv downloads Python by itself when no suitable version is installed. No administrator rights needed.
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
. (Join-Path $PSScriptRoot 'common.ps1')

if (-not (Test-Program 'uv')) { Update-Path }
if (-not (Test-Program 'uv')) {
    if (-not (Test-Program 'winget')) {
        Stop-Script 'winget is missing (it is part of "App Installer" in the Microsoft Store). Install uv by hand: https://docs.astral.sh/uv/'
    }
    Write-Log 'Installing uv with winget'
    Invoke-Program winget @('install', '--id', 'astral-sh.uv', '--exact', '--source', 'winget',
        '--accept-package-agreements', '--accept-source-agreements')
    Update-Path
}
Assert-Uv
Push-Location $AppDir
try { Invoke-Program uv @('sync', '--frozen') } finally { Pop-Location }
Write-Log 'Ready. Start the web GCS: scripts\configurator.ps1    Tests: scripts\test.ps1'
