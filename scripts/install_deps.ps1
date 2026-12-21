# Installs the tools for building the desktop GCS with winget: Git, Python, CMake, Ninja, NSIS, uv and the Visual Studio 2022
# C++ build tools (several GB). Windows asks for administrator rights. GStreamer is fetched by QGroundControl's own CMake.
. (Join-Path $PSScriptRoot 'common.ps1')
if (-not (Test-Program 'winget')) { Stop-Script 'winget is missing: install "App Installer" from the Microsoft Store' }

$agree = @('--exact', '--source', 'winget', '--accept-package-agreements', '--accept-source-agreements')
foreach ($id in @('Git.Git', 'Python.Python.3.13', 'Kitware.CMake', 'Ninja-build.Ninja', 'NSIS.NSIS', 'astral-sh.uv')) {
    & winget list --id $id --exact --source winget --accept-source-agreements | Out-Null
    if ($LASTEXITCODE -eq 0) { Write-Log "$id is already installed"; continue }
    Write-Log "Installing $id"
    Invoke-Program winget (@('install', '--id', $id) + $agree)
}

$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$tools = 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64'
if ((Test-Path -LiteralPath $vswhere) -and (& $vswhere -version '[17.0,18.0)' -products '*' -requires $tools -property installationPath)) {
    Write-Log 'The Visual Studio 2022 C++ tools are already installed'
} else {
    Write-Log 'Installing the Visual Studio 2022 C++ build tools (takes a while)'
    Invoke-Program winget (@('install', '--id', 'Microsoft.VisualStudio.2022.BuildTools', '--override',
        '--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended') + $agree)
}
Update-Path
Write-Log 'Done. Next: scripts\install_qt.ps1'
