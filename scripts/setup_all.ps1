# Full setup of the desktop GCS from scratch: tools -> QGC source -> Qt -> build (counterpart of setup_all.sh).
. (Join-Path $PSScriptRoot 'common.ps1')
foreach ($step in @('install_deps', 'fetch_qgc', 'install_qt', 'build')) {
    Invoke-Script $step
    Update-Path
}
Write-Log 'Setup finished. The ArduPilot simulator runs in WSL2, see README.md'
