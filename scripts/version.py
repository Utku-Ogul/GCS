#!/usr/bin/env python3
"""Version management for the whole repository (Semantic Versioning, https://semver.org).

Single source of truth: the VERSION file at the repository root. It is mirrored into
configurator/pyproject.toml (and its uv.lock) and must have a matching section in CHANGELOG.md.
Releases are git tags named vMAJOR.MINOR.PATCH, created on main by .github/workflows/release.yml.

    scripts/version.py show                 print version and git build string
    scripts/version.py check [--tag vX.Y.Z] verify VERSION, pyproject.toml, uv.lock, CHANGELOG (and tag) agree
    scripts/version.py bump patch|minor|major
        - requires a clean working tree on branch main and notes under "## [Unreleased]" in CHANGELOG.md
        - writes the new version everywhere, moves the Unreleased notes into a dated section,
          and commits "Release vX.Y.Z" on a new branch release/vX.Y.Z (nothing is pushed). Open a pull request from it:
          after the merge the Release workflow creates the tag vX.Y.Z and the GitHub release
    scripts/version.py notes vX.Y.Z         print the CHANGELOG section of a version (used for GitHub releases)
    scripts/version.py downloads vX.Y.Z     print the "which file do I need" part of the release notes
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import subprocess  # nosec B404 - fixed git/uv commands, no shell
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
PYPROJECT = ROOT / "configurator" / "pyproject.toml"
UV_LOCK = ROOT / "configurator" / "uv.lock"
CHANGELOG = ROOT / "CHANGELOG.md"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
REPO_URL = "https://github.com/Utku-Ogul/GCS"


def die(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def run(*cmd: str, cwd: Path = ROOT, check: bool = True) -> str:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8", check=False)  # nosec B603
    if check and r.returncode != 0:
        die(f"{' '.join(cmd)} failed:\n{r.stderr.strip()}")
    return r.stdout.strip()


def read_version() -> str:
    v = VERSION_FILE.read_text(encoding="utf-8").strip()
    if not SEMVER.match(v):
        die(f"VERSION must be MAJOR.MINOR.PATCH, got {v!r}")
    return v


def pyproject_version() -> str | None:
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', PYPROJECT.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def lock_version() -> str | None:
    if not UV_LOCK.exists():
        return None
    m = re.search(r'(?ms)^\[\[package\]\]\nname = "gcs-configurator"\nversion = "([^"]+)"', UV_LOCK.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def changelog_sections() -> dict[str, str]:
    """{"Unreleased": body, "0.1.0": body, ...} in file order."""
    text = CHANGELOG.read_text(encoding="utf-8")
    parts = re.split(r"(?m)^## \[([^\]]+)\][^\n]*\n", text)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


def notes(version: str) -> str:
    body = changelog_sections().get(version.lstrip("v"))
    if body is None:
        die(f"CHANGELOG.md has no section for {version}")
    # drop link reference definitions at the end of the file
    return re.sub(r"(?m)^\[[^\]]+\]: .*$", "", body).strip()


def downloads(version: str) -> str:
    """Head of the release notes: which file is for whom."""
    v = version.lstrip("v")
    return f"""## Downloads

| Your system | Download this | Then |
|---|---|---|
| **Windows** 10/11 (64 bit) | `GCS-{v}-windows-x64.zip` | unpack, double-click `GCS.exe` |
| **Linux** (x86-64) | `GCS-{v}-linux-x86_64.tar.gz` | unpack, run `./gcs` |

Both contain the web ground control station {v}, need no installation and no Python, and open it in your browser.
`SHA256SUMS.txt` has the checksums, `gcs-v{v}.tar.gz` is the source code.

Check a download: Linux `sha256sum --check --ignore-missing SHA256SUMS.txt`, Windows (PowerShell) `Get-FileHash GCS-{v}-windows-x64.zip`.
The Windows program is not signed, so SmartScreen may warn at the first start.

## Changes
"""


def check(tag: str | None) -> None:
    v = read_version()
    problems = []
    if pyproject_version() != v:
        problems.append(f"configurator/pyproject.toml has version {pyproject_version()!r}, VERSION has {v!r}")
    if lock_version() not in (None, v):
        problems.append(f"configurator/uv.lock has version {lock_version()!r} (run: cd configurator && uv lock)")
    secs = changelog_sections()
    if "Unreleased" not in secs:
        problems.append('CHANGELOG.md is missing the "## [Unreleased]" section')
    if v not in secs:
        problems.append(f"CHANGELOG.md has no section for {v}")
    if tag is not None and tag != f"v{v}":
        problems.append(f"tag {tag!r} does not match VERSION (expected v{v})")
    if problems:
        die("version check failed:\n  - " + "\n  - ".join(problems))
    print(f"ok: version {v} is consistent" + (f" with tag {tag}" if tag else ""))


def bump(part: str) -> None:
    if run("git", "status", "--porcelain"):
        die("working tree is not clean; commit or stash first")
    branch = run("git", "rev-parse", "--abbrev-ref", "HEAD")
    if branch != "main":
        die(f"releases are made from main (current branch: {branch})")
    old = read_version()
    major, minor, patch = (int(x) for x in old.split("."))
    new = {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[part]
    if run("git", "tag", "--list", f"v{new}"):
        die(f"tag v{new} already exists")
    text = CHANGELOG.read_text(encoding="utf-8")
    unreleased = changelog_sections().get("Unreleased", "")
    if not re.search(r"(?m)^\s*[-*] ", unreleased):
        die('no release notes: add bullet points under "## [Unreleased]" in CHANGELOG.md first')
    if UV_LOCK.exists() and not shutil.which("uv"):        # checked before anything is changed
        die("uv is not installed: it is needed to update configurator/uv.lock")

    rel = f"release/v{new}"
    run("git", "switch", "-c", rel)
    today = dt.date.today().isoformat()
    text = re.sub(r"(?m)^## \[Unreleased\][^\n]*\n", f"## [Unreleased]\n\n## [{new}] - {today}\n", text, count=1)
    text = re.sub(r"(?m)^\[Unreleased\]: .*$",
                  f"[Unreleased]: {REPO_URL}/compare/v{new}...HEAD\n[{new}]: {REPO_URL}/compare/v{old}...v{new}", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    CHANGELOG.write_text(text, encoding="utf-8", newline="\n")
    VERSION_FILE.write_text(new + "\n", encoding="utf-8", newline="\n")
    py = PYPROJECT.read_text(encoding="utf-8")
    PYPROJECT.write_text(re.sub(r'(?m)^version\s*=\s*"[^"]+"', f'version = "{new}"', py, count=1), encoding="utf-8", newline="\n")
    if UV_LOCK.exists():
        run("uv", "lock", "--offline", cwd=PYPROJECT.parent)
    check(None)
    run("git", "add", "VERSION", "CHANGELOG.md", str(PYPROJECT), *([str(UV_LOCK)] if UV_LOCK.exists() else []))
    run("git", "commit", "-m", f"Release v{new}")
    print(f"v{old} -> v{new}: commit created on branch {rel}\n"
          f"publish with:  git push -u origin {rel} && gh pr create --fill\n"
          "The tag and the GitHub release are created when the pull request is merged.")


def show() -> None:
    v = read_version()
    desc = run("git", "describe", "--tags", "--match", "v[0-9]*", "--dirty", "--always", check=False)
    print(v)
    if desc:
        print(f"build: {desc}")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")      # the release notes are redirected to a file
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    c = sub.add_parser("check")
    c.add_argument("--tag")
    b = sub.add_parser("bump")
    b.add_argument("part", choices=["patch", "minor", "major"])
    n = sub.add_parser("notes")
    n.add_argument("version")
    d = sub.add_parser("downloads")
    d.add_argument("version")
    a = ap.parse_args()
    if a.cmd == "show":
        show()
    elif a.cmd == "check":
        check(a.tag)
    elif a.cmd == "bump":
        bump(a.part)
    elif a.cmd == "downloads":
        print(downloads(a.version))
    else:
        print(notes(a.version))


if __name__ == "__main__":
    main()
