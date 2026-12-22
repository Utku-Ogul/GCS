# Installs Qt with aqtinstall into QT_INSTALL_DIR (config\versions.env); no administrator rights needed.
. (Join-Path $PSScriptRoot 'common.ps1')
if (Test-Path -LiteralPath (Join-Path $QtRoot 'bin\qmake.exe')) { Write-Log "Qt is already installed: $QtRoot"; exit 0 }
if (-not (Test-Path -LiteralPath $QgcDir)) { Invoke-Script 'fetch_qgc' }
Assert-Uv

$venv = Join-Path $ExternalDir '.venv-qt'
$python = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { Invoke-Program uv @('venv', '--quiet', '--seed', '--python', '3.13', $venv) }
if (-not (Test-Path -LiteralPath (Join-Path $venv 'Scripts\aqt.exe'))) {
    Invoke-Program uv @('pip', 'install', '--quiet', '--python', $python, 'aqtinstall')
}
$env:Path = (Join-Path $venv 'Scripts') + ';' + $env:Path      # the QGC tool uses the aqt it finds on the PATH

Write-Log "Installing Qt $($Config['QT_VERSION']) -> $($Config['QT_INSTALL_DIR'])  (a download of several GB)"
Invoke-Program $python @((Join-Path $QgcDir 'tools\setup\install_qt.py'), 'install',
    '--version', $Config['QT_VERSION'], '--host', 'windows', '--target', 'desktop', '--arch', $Config['QT_ARCH_WINDOWS'],
    '--outdir', $Config['QT_INSTALL_DIR'], '--modules', $Config['QT_MODULES'])
Write-Log "Qt installed: $QtRoot"
