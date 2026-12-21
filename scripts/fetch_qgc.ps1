# Downloads the QGroundControl source at the version of config\versions.env and links our overlay (counterpart of fetch_qgc.sh).
. (Join-Path $PSScriptRoot 'common.ps1')
if (-not (Test-Program 'git')) { Update-Path }
if (-not (Test-Program 'git')) { Stop-Script 'Git is missing. First run: scripts\install_deps.ps1' }

$tag = $Config['QGC_TAG']
New-Item -ItemType Directory -Force -Path $ExternalDir | Out-Null
if (-not (Test-Path -LiteralPath (Join-Path $QgcDir '.git'))) {
    Write-Log "QGroundControl ${tag}: downloading..."
    # long paths: some submodules exceed the 260 characters of old Windows programs
    Invoke-Program git @('-c', 'core.longpaths=true', 'clone', '--depth', '1', '--branch', $tag, '--recurse-submodules', '--shallow-submodules',
        '--config', 'core.longpaths=true', $Config['QGC_REPO'], $QgcDir)
} else {
    $current = & git -C $QgcDir describe --tags --always
    if ($current -ne $tag) {
        Write-Log "Updating QGC $current -> $tag..."
        Invoke-Program git @('-C', $QgcDir, 'fetch', '--depth', '1', 'origin', 'tag', $tag)
        Invoke-Program git @('-C', $QgcDir, 'checkout', '-q', $tag)
        Invoke-Program git @('-C', $QgcDir, 'submodule', 'update', '--init', '--recursive', '--depth', '1')
    } else { Write-Log "QGroundControl is already at $tag" }
}

# Overlay: a directory junction, because symbolic links need administrator rights or developer mode.
$link = Join-Path $QgcDir 'custom'
if (Test-Path -LiteralPath $link) {
    $item = Get-Item -LiteralPath $link -Force
    if (-not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        Stop-Script "$link is a real directory; remove it by hand (our overlay lives in gcs-custom)."
    }
    [IO.Directory]::Delete($link)      # removes the junction only, never what it points to
}
New-Item -ItemType Junction -Path $link -Target $CustomDir | Out-Null
Write-Log 'Linked custom -> gcs-custom'
