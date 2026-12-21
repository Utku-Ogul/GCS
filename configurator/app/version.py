"""Application version: the repository's VERSION file is the single source of truth.

The build string adds git information when available (e.g. ``v0.1.0``, ``v0.1.0-3-gabc1234``,
``v0.1.0-dev+gabc1234-dirty``), using the same rules as the desktop build (gcs-custom/cmake/version/Git.cmake).
"""
from __future__ import annotations

import re
import shutil
import subprocess  # nosec B404 - fixed git command, no shell, no user input
from functools import lru_cache
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent.parent
VERSION_FILE = REPO_DIR / "VERSION"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def read_version() -> str:
    v = VERSION_FILE.read_text(encoding="utf-8").strip()
    if not SEMVER.match(v):
        raise ValueError(f"VERSION must be MAJOR.MINOR.PATCH, got {v!r}")
    return v


def _git(*args: str) -> str | None:
    git = shutil.which("git")
    if not git or not (REPO_DIR / ".git").exists():
        return None
    try:
        r = subprocess.run([git, *args], cwd=REPO_DIR, capture_output=True, encoding="utf-8", errors="replace",
                           timeout=3, check=False)  # nosec B603
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() or None if r.returncode == 0 else None


@lru_cache(maxsize=1)
def version_info() -> dict:
    v = read_version()
    desc = _git("describe", "--tags", "--match", "v[0-9]*", "--dirty", "--always")
    commit = _git("rev-parse", "--short", "HEAD")
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if desc and re.match(rf"^v{re.escape(v)}(-|$)", desc):
        build = desc
    elif commit:
        build = f"v{v}-dev+g{commit}" + ("-dirty" if desc and desc.endswith("-dirty") else "")
    else:
        build = f"v{v}"
    return {"version": v, "build": build, "commit": commit, "branch": branch,
            "release": build == f"v{v}"}


VERSION = read_version()
