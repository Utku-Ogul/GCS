# Variables and functions shared by all PowerShell scripts (counterpart of common.sh).
# Plain ASCII and compatible with Windows PowerShell 5.1, which is part of Windows.
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$RootDir = Split-Path -Parent $PSScriptRoot

function Write-Log([string]$Text) { Write-Host "[gcs] $Text" -ForegroundColor Blue }
function Write-Warn([string]$Text) { Write-Host "[gcs] $Text" -ForegroundColor Yellow }
function Stop-Script([string]$Text) { Write-Host "[gcs] $Text" -ForegroundColor Red; exit 1 }

# Runs a program and stops the script if it reports an error ($ErrorActionPreference does not cover programs).
function Invoke-Program {
    param([Parameter(Mandatory = $true)][string]$Program, [string[]]$Arguments = @())
    # Programs write progress to the error stream; Windows PowerShell must not treat that as a failure
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $Program @Arguments } finally { $ErrorActionPreference = $previous }
    if ($LASTEXITCODE -ne 0) { Stop-Script "$Program failed (exit status $LASTEXITCODE)" }
}

# Runs another script of this folder; its failure ends the caller too.
function Invoke-Script([string]$Name) {
    $global:LASTEXITCODE = 0
    & (Join-Path $PSScriptRoot "$Name.ps1")
    if ($LASTEXITCODE -ne 0) { Stop-Script "$Name.ps1 failed" }
}

function Test-Program([string]$Name) { return [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

# Programs installed a moment ago are on the PATH of new windows only: read it again.
function Update-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
        [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + $env:Path
}

# NAME=value lines of the files that common.sh reads with "source"; $HOME stands for the user's folder.
function Read-EnvFile([string]$Path) {
    $values = @{}
    if (Test-Path -LiteralPath $Path) {
        foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
            if ($line -match '^\s*([A-Z_]+)=(.*)$') {
                $name = $Matches[1]
                $values[$name] = $Matches[2].Trim().Trim('"').Replace('$HOME', $env:USERPROFILE)
            }
        }
    }
    return $values
}

$Config = Read-EnvFile (Join-Path $RootDir 'config\versions.env')
$Local = Read-EnvFile (Join-Path $RootDir 'config\local.env')      # personal overrides (not in git)
foreach ($name in @($Local.Keys)) { $Config[$name] = $Local[$name] }

$AppDir = Join-Path $RootDir 'configurator'
$ExternalDir = Join-Path $RootDir 'external'
$QgcDir = Join-Path $ExternalDir 'qgroundcontrol'
$CustomDir = Join-Path $RootDir 'gcs-custom'
$BuildDir = Join-Path $RootDir 'build'
# aqtinstall names the folder like the architecture, without "win64_"
$QtRoot = Join-Path (Join-Path $Config['QT_INSTALL_DIR'] $Config['QT_VERSION']) ($Config['QT_ARCH_WINDOWS'] -replace '^win64_', '')
if ($Config.ContainsKey('JOBS')) { $Jobs = $Config['JOBS'] } else { $Jobs = $env:NUMBER_OF_PROCESSORS }

function Assert-Uv {
    if (-not (Test-Program 'uv')) { Update-Path }
    if (-not (Test-Program 'uv')) { Stop-Script 'uv is missing. First run: scripts\setup.ps1' }
}
