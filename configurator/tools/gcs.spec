# PyInstaller recipe of the end-user package (one folder); run by tools/build_package.py.
import json
import os
from pathlib import Path

ROOT = Path(SPECPATH).parent            # configurator/

# Imported by name at run time, so PyInstaller cannot see it. The message set pymavlink uses by default, the same one as when started
# from source; the other ones are left out. ("ardupilotmega" alone is not smaller in memory: 104 against 101 MB, 188 of 194 messages.)
HIDDEN = ["pymavlink.dialects.v20.all"]

# Not needed to run the program:
EXCLUDE = [
    "tkinter", "_tkinter", "turtle", "idlelib", "curses", "_curses", "readline", "sqlite3", "_sqlite3", "ensurepip", "venv",
    "lib2to3", "pydoc_data", "unittest", "doctest", "pdb", "test",
    "uvloop",                           # the standard event loop is enough for one user, and is what runs on Windows
    "watchfiles", "websockets", "wsproto", "dotenv",      # reloading, WebSockets, .env files: extras of uvicorn we do not use
    "lxml",                             # only for validating XML when a MAVLink dialect is generated
    "numpy", "matplotlib", "pytest", "hypothesis", "schemathesis", "setuptools", "pip",
]

a = Analysis(
    [str(ROOT / "tools" / "gcs_main.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / d), d) for d in ("web", "catalog", os.path.join("data", "metadata"))],
    hiddenimports=HIDDEN,
    excludes=EXCLUDE,
    noarchive=False,
)
# Every Linux system has this one, and the copy of the build machine would raise the oldest system the package runs on
a.binaries = [b for b in a.binaries if not b[0].startswith("libgcc_s")]
# what is really inside, for collecting the licences
Path(workpath, "contents.json").write_text(json.dumps([str(src) for _name, src, _kind in [*a.pure, *a.binaries, *a.datas]]),
                                           encoding="utf-8")
exe = EXE(
    PYZ(a.pure), a.scripts, [], exclude_binaries=True,
    name="GCS" if os.name == "nt" else "gcs",
    console=True,                       # the window shows the address, and closing it stops the server
    upx=False,                          # packed programs trigger virus scanners
    icon=None,
)
COLLECT(exe, a.binaries, a.datas, upx=False, name="gcs")
