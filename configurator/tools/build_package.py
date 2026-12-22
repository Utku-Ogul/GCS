#!/usr/bin/env python3
"""Builds the end-user package of the web GCS for the system it runs on (PyInstaller, one folder, no Python needed).

    uv run --frozen --no-default-groups --group package python tools/build_package.py
    -> dist/GCS-<version>-linux-x86_64.tar.gz   or   dist/GCS-<version>-windows-x64.zip

The program is tested (gcs --self-test) before it is packed. `make package` / scripts/package.ps1 do all of this in an
environment of their own.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess  # nosec B404 - fixed commands, no shell
import sys
import tarfile
import zipfile
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent            # configurator/
REPO = ROOT.parent
DIST = ROOT / "dist"
WINDOWS = os.name == "nt"
VERSION = (REPO / "VERSION").read_text(encoding="utf-8").strip()
LICENSE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|notice|authors)")

README = """GCS {version} - ArduPilot ground control station (web version) for {system}
{line}

Start      {start}
           Your browser opens http://127.0.0.1:8080. The program needs no installation and no Python.
Stop       close the window of the program, or press Ctrl+C in it
Options    {exe} --port 8081      another port
           {exe} --no-browser     do not open the browser
           {exe} --self-test      check this copy
           {exe} --help
Your files {data}
           (saved builds, parameter backups, flight logs, recordings, settings, signing keys). An update never touches them:
           unpack the new version into a new folder and delete the old one.
{notes}
It controls aircraft: test every setup without propellers and in the simulator first. There is no warranty (LICENSE).

Licence and source code
-----------------------
GNU General Public License version 3, see LICENSE. The complete source code of this version:
    https://github.com/Utku-Ogul/GCS/releases/tag/v{version}
Parts written by others are listed in THIRD_PARTY.md; their licences are in the folder "licenses". This package contains:
{parts}
"""


def die(msg: str) -> None:
    sys.exit(f"error: {msg}")


def bundled(contents: list[str]) -> list[metadata.Distribution]:
    """The installed distributions of which at least one file is in the package."""
    inside = {os.path.normcase(os.path.realpath(p)) for p in contents if p}
    out = []
    for d in metadata.distributions():
        files = [f for f in d.files or [] if ".dist-info" not in str(f)]
        if any(os.path.normcase(os.path.realpath(d.locate_file(f))) in inside for f in files):
            out.append(d)
    return sorted(out, key=lambda d: d.metadata["Name"].lower())


def copy_licenses(dists: list[metadata.Distribution], target: Path) -> None:
    for d in dists:
        name, folder = d.metadata["Name"].lower(), target / d.metadata["Name"]
        n = 0
        for f in d.files or []:
            if ".dist-info" in str(f) and LICENSE_FILE.match(f.name):
                folder.mkdir(parents=True, exist_ok=True)
                n += 1
                shutil.copyfile(d.locate_file(f), folder / (f.name if not (folder / f.name).exists() else f"{n}-{f.name}"))
        extra = ROOT / "tools" / "licenses" / f"{name}.txt"
        if not n and not extra.exists():
            die(f"{name} has no licence text: add tools/licenses/{name}.txt")
        if not n:
            folder.mkdir(parents=True)
            shutil.copyfile(extra, folder / "LICENSE.txt")
    python = target / "Python"
    python.mkdir(parents=True)
    std = Path(sys.base_prefix)
    found = [p for p in (std / "LICENSE.txt", std / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "LICENSE.txt") if p.is_file()]
    if not found:
        die("the licence of Python was not found")
    shutil.copyfile(found[0], python / "LICENSE.txt")
    shutil.copyfile(ROOT / "tools" / "licenses" / "python-libraries.txt", python / "libraries.txt")
    # OpenSSL is under the Apache licence; its full text comes with PyInstaller's or another package of this environment
    apache = next((p for d in metadata.distributions() for f in d.files or [] if LICENSE_FILE.match(f.name)
                   and (p := Path(d.locate_file(f))).is_file() and re.search(r"Apache License\s+Version 2\.0, January 2004",
                                                                             head := p.read_text(encoding="utf-8", errors="replace"))
                   and "END OF TERMS AND CONDITIONS" in head), None)
    if not apache:
        die("no copy of the Apache licence was found")
    shutil.copyfile(apache, python / "OpenSSL-Apache-2.0.txt")
    boot = metadata.distribution("pyinstaller")
    folder = target / "PyInstaller"
    folder.mkdir()
    for f in boot.files or []:
        if LICENSE_FILE.match(f.name) and ".dist-info" in str(f):
            shutil.copyfile(boot.locate_file(f), folder / f.name)
    if not any(folder.iterdir()):
        die("the licence of PyInstaller was not found")


def pack(folder: Path, archive: Path) -> None:
    archive.unlink(missing_ok=True)
    if WINDOWS:
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for p in sorted(folder.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(folder.parent))
    else:
        def plain(t: tarfile.TarInfo) -> tarfile.TarInfo:      # no user names of the build machine
            t.uid = t.gid = 0
            t.uname = t.gname = ""
            return t
        with tarfile.open(archive, "w:gz", compresslevel=9) as t:
            t.add(folder, folder.name, filter=plain)


def size(path: Path) -> int:
    return path.stat().st_size if path.is_file() else sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink())


def main() -> None:
    if platform.machine().lower() not in ("x86_64", "amd64"):
        die(f"only x86-64 packages are built, this is {platform.machine()}")
    name = f"GCS-{VERSION}-" + ("windows-x64" if WINDOWS else "linux-x86_64")
    work, out = DIST / "work", DIST / name
    for p in (work, out):
        shutil.rmtree(p, ignore_errors=True)
    if out.exists():
        die(f"{out} is in use")
    env = {**os.environ, "PYTHONHASHSEED": "1", "PYTHONUTF8": "1"}
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--distpath", str(work / "dist"),      # nosec B603
                    "--workpath", str(work / "build"), str(ROOT / "tools" / "gcs.spec")], cwd=ROOT, env=env, check=True)
    shutil.move(work / "dist" / "gcs", out)

    contents = json.loads(next((work / "build").rglob("contents.json")).read_text(encoding="utf-8"))
    dists = bundled(contents)
    copy_licenses(dists, out / "licenses")
    for f in ("VERSION", "LICENSE", "THIRD_PARTY.md"):
        shutil.copyfile(REPO / f, out / f)
    exe = out / ("GCS.exe" if WINDOWS else "gcs")
    parts = "\n".join(f"    {d.metadata['Name']} {d.version}   https://pypi.org/project/{d.metadata['Name']}/{d.version}/" for d in dists)
    text = README.format(
        version=VERSION, system="Windows 10/11 (64 bit)" if WINDOWS else "Linux (x86-64)", line="=" * 60,
        exe=exe.name if WINDOWS else "./gcs", start="double-click GCS.exe" if WINDOWS else "./gcs   (in a terminal)",
        data="%LOCALAPPDATA%\\gcs-configurator" if WINDOWS else "~/.local/share/gcs-configurator and ~/.config/gcs-configurator",
        notes="Note       The program is not signed: Windows SmartScreen may warn at the first start (More info > Run anyway). Compare the\n"
              "           checksum in SHA256SUMS.txt of the release first.\n" if WINDOWS else
              "Note       For a USB or radio link your user must be in the group \"dialout\":  sudo usermod -aG dialout $USER\n",
        parts=f"    Python {platform.python_version()}   https://www.python.org/downloads/source/\n"
              f"    PyInstaller {metadata.version('pyinstaller')} (start program)   https://pypi.org/project/pyinstaller/\n{parts}")
    (out / "README.txt").write_text(text, encoding="utf-8", newline="\r\n" if WINDOWS else "\n")

    subprocess.run([str(exe), "--self-test"], check=True, timeout=180)      # nosec B603
    archive = DIST / (name + (".zip" if WINDOWS else ".tar.gz"))
    pack(out, archive)
    print(f"\n{archive}\n  {size(archive) / 1e6:.1f} MB compressed, {size(out) / 1e6:.1f} MB unpacked, "
          f"{len(dists)} Python packages: {', '.join(d.metadata['Name'] for d in dists)}")


if __name__ == "__main__":
    main()
