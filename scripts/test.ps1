# Runs the tests of the web GCS (counterpart of "make test"). Arguments are passed to pytest:
#   scripts\test.ps1 -k signing
. (Join-Path $PSScriptRoot 'common.ps1')
Assert-Uv
$PytestArgs = @($args)
Push-Location $AppDir
try {
    Invoke-Program uv @('sync', '--frozen', '--quiet')
    Invoke-Program uv (@('run', '--frozen', 'pytest', '-q') + $PytestArgs)
} finally { Pop-Location }
