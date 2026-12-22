# Builds the desktop GCS.   Usage: scripts\build.ps1 [-DebugBuild] [-Clean] [-Installer]
param([switch]$DebugBuild, [switch]$Clean, [switch]$Installer)
. (Join-Path $PSScriptRoot 'common.ps1')

$type = $Config['BUILD_TYPE']
if ($DebugBuild) { $type = 'Debug' }
if ($Clean -and (Test-Path -LiteralPath $BuildDir)) { Write-Log 'cleaning build'; Remove-Item -LiteralPath $BuildDir -Recurse -Force }

if (-not (Test-Path -LiteralPath (Join-Path $QgcDir 'custom'))) { Invoke-Script 'fetch_qgc' }
if (-not (Test-Path -LiteralPath (Join-Path $QtRoot 'bin\qt-cmake.bat'))) { Stop-Script "Qt was not found ($QtRoot). First run: scripts\install_qt.ps1" }

# The compiler works only with the variables that Visual Studio's own batch file sets: run it and take them over.
if (-not (Test-Program 'cl')) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path -LiteralPath $vswhere)) { Stop-Script 'Visual Studio 2022 build tools are missing. First run: scripts\install_deps.ps1' }
    $vs = & $vswhere -latest -version '[17.0,18.0)' -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $vs) { Stop-Script 'The Visual Studio 2022 C++ tools are missing. First run: scripts\install_deps.ps1' }
    $vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
    foreach ($line in (& $env:ComSpec /s /c "`"$vcvars`" >nul && set")) {
        if ($line -match '^([^=]+)=(.*)$') { [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process') }
    }
    if (-not (Test-Program 'cl')) { Stop-Script "The compiler was not found after $vcvars" }
}

if (-not (Test-Path -LiteralPath (Join-Path $BuildDir 'build.ninja'))) {
    Write-Log "Configuring CMake ($type)..."
    Invoke-Program python @((Join-Path $QgcDir 'tools\configure.py'), '-S', $QgcDir, '-B', $BuildDir, '-t', $type, '--qt-root', $QtRoot)
}
Write-Log "Building ($Jobs jobs)..."
Invoke-Program cmake @('--build', $BuildDir, '--config', $type, '--parallel', "$Jobs")
if ($Installer) {
    Write-Log 'Creating the installer (NSIS)...'
    Invoke-Program cmake @('--install', $BuildDir, '--config', $type)
}
Write-Log 'Done. To run it: scripts\run.ps1'
