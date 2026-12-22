# Runs the built desktop GCS. Arguments are passed to the application (e.g. --logging:GCS.Plugin  shows the plugin logs).
. (Join-Path $PSScriptRoot 'common.ps1')
$program = $null
if (Test-Path -LiteralPath $BuildDir) {
    $program = Get-ChildItem -LiteralPath $BuildDir -Filter 'GCS.exe' -Recurse -Depth 3 | Select-Object -First 1
}
if (-not $program) { Stop-Script 'GCS.exe was not found. First run: scripts\build.ps1' }
$env:Path = (Join-Path $QtRoot 'bin') + ';' + $env:Path
& $program.FullName @args
exit $LASTEXITCODE
