# Third-party software, data and marks

This project is licensed under the **GNU General Public License v3** (see [LICENSE](LICENSE)). It is an independent
project: it is not made, endorsed or supported by the QGroundControl, Dronecode, ArduPilot or Mission Planner projects,
nor by any hardware manufacturer named in the part catalog.

## Desktop application

| Component | Licence | How it is used |
|---|---|---|
| [QGroundControl](https://github.com/mavlink/qgroundcontrol) | Apache 2.0 **or** GPLv3; we use it under the **GPLv3** | Not part of this repository. `scripts/fetch_qgc.sh` downloads the release named in `config/versions.env`; our plugin in `gcs-custom/` is built into it. The result is a *modified version of QGroundControl*. `gcs-custom/CMakeLists.txt` and the plugin structure follow QGroundControl's `custom-example`. |
| [Qt](https://www.qt.io/licensing/open-source-lgpl-obligations) (open-source edition) | LGPLv3 / GPLv3, depending on the module | Downloaded by `scripts/install_qt.sh` |
| Libraries bundled by QGroundControl | see the QGroundControl source tree | Built by QGroundControl's own CMake |

Whoever hands out a **built** desktop application must also offer the complete corresponding source under the GPLv3:
this repository at the released tag plus the QGroundControl release named in `config/versions.env`, and keep the licence texts.

## Web application

Python packages (installed by `uv`/`pip`, not included in this repository; exact versions in `configurator/uv.lock`). The end-user
packages of a release contain most of them, with their licence texts in the folder `licenses`; `README.txt` in the package lists
exactly which, with links to their source:

| Licence | Packages |
|---|---|
| LGPLv3 | pymavlink |
| MIT | fastapi, pydantic, pydantic-core, anyio, annotated-doc, annotated-types, h11, httptools, pyyaml, typing-inspection, watchfiles, fastcrc |
| MIT or Apache 2.0 | uvloop |
| BSD | starlette, uvicorn, websockets, click, idna, lxml, python-dotenv, pyserial |
| Apache 2.0 | opentelemetry-api |
| PSF 2.0 | typing-extensions |

Additionally inside the end-user packages (Linux `.tar.gz`, Windows `.zip`):

| Component | Licence | How it is used |
|---|---|---|
| [Python](https://www.python.org/) 3.13, built by [python-build-standalone](https://github.com/astral-sh/python-build-standalone) | PSF 2.0; contains OpenSSL (Apache 2.0), libffi, Expat (MIT), zlib, bzip2, libmpdec (BSD), SQLite, liblzma | Runs the program |
| [PyInstaller](https://pyinstaller.org/) start program | GPL 2.0 or later, with an exception that allows any licence for the packed program | Starts Python; built with `configurator/tools/build_package.py` |
| Microsoft Visual C++ runtime (Windows only) | Microsoft "Distributable Code" | Needed by Python on Windows; a system library in the sense of the GPL |

Browser libraries, loaded from a CDN with a pinned version and checksum:

| Library | Licence |
|---|---|
| [Leaflet](https://github.com/Leaflet/Leaflet) 1.9.4 | BSD 2-Clause |
| [hls.js](https://github.com/video-dev/hls.js) 1.7.5 | Apache 2.0 |

## Data

| Data | Source | Terms |
|---|---|---|
| `configurator/data/metadata/*.json` | [ArduPilot](https://github.com/ArduPilot/ardupilot) parameter documentation, converted by `configurator/tools/build_metadata.py` | GPLv3, © ArduPilot contributors |
| Simulator (not included) | Downloaded from firmware.ardupilot.org by the user's click, as built by [ArduPilot](https://github.com/ArduPilot/ardupilot); the Windows build comes with Cygwin libraries | GPLv3, © ArduPilot contributors; Cygwin LGPLv3+ |
| Initial tune formulas in `configurator/app/rules.py` | Follow the calculation of [Mission Planner's](https://github.com/ArduPilot/MissionPlanner) *Initial Parameters* page and the tables of the ArduPilot wiki | Mission Planner is GPLv3, compatible with this project |
| `configurator/catalog/` | Technical facts from manufacturer pages and the ArduPilot documentation; the source links are in each entry | Entries written for this project; no manufacturer images |
| Satellite map | Esri World Imagery, loaded live | Not covered by the GPL. [Esri terms of use](https://www.esri.com/en-us/legal/terms/full-master-agreement) apply; check them before commercial use |
| Street map | [OpenStreetMap](https://www.openstreetmap.org/copyright) tiles, loaded live | Data ODbL; the [tile usage policy](https://operations.osmfoundation.org/policies/tiles/) applies (no heavy or offline use) |

## Names

QGroundControl, ArduPilot, Mission Planner, Pixhawk, Holybro, T-Motor, Hobbywing, DJI, Cube and other product names belong to
their owners. They are used only to say what this software works with. The logo of this application (`gcs-custom/res/icons/`)
was drawn for this project.

If you think something here infringes your rights or is credited wrongly, please open an issue; it will be corrected or removed.
