# Builds the end-user package configurator\dist\GCS-<version>-windows-x64.zip (counterpart of "make package").
. (Join-Path $PSScriptRoot 'common.ps1')
Assert-Uv
$env:UV_PROJECT_ENVIRONMENT = Join-Path $AppDir 'dist\venv'
Push-Location $AppDir
try {
    Invoke-Program uv @('sync', '--frozen', '--no-default-groups', '--group', 'package', '--python', '3.13', '--managed-python')
    Invoke-Program (Join-Path $AppDir 'dist\venv\Scripts\python.exe') @('tools\build_package.py')
} finally { Pop-Location; $env:UV_PROJECT_ENVIRONMENT = $null }
