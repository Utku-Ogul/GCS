# GCS — ArduPilot Ground Control Station

Set up a drone from its parts, try it in a simulator, plan a mission, fly it and look at the flight afterwards, all in one
program for Linux and Windows. It supports ArduPilot only: multicopters and QuadPlanes (VTOL). The interface is in English and Turkish.

![A simulated copter flying a mission: artificial horizon, gauges and actions on the left, mission and geofence on the map](docs/images/flight.jpg)

**Contents:** [What you can do, step by step](#what-you-can-do-step-by-step) · [Download and run](#download-and-run) ·
[Run from source](#quick-start-from-source-linux) · [Two programs in this repository](#two-programs-in-this-repository) ·
[Development](#development--what-goes-where) · [License](#license)

## What you can do, step by step

You need no drone to follow these steps: step 3 starts a simulated one. All pictures are from the program itself, with a simulated vehicle.

| | You want to | Screen |
|---|---|---|
| 1 | [describe your drone by its parts](#1-describe-your-drone-by-its-parts) | Parts Configurator |
| 2 | [check the warnings](#2-check-the-warnings) | Parts Configurator |
| 3 | [try it in the simulator, or connect the real vehicle](#3-start-the-simulator-or-connect-your-vehicle) | connection bar |
| 4 | [write the parameters](#4-write-the-parameters) | Parts Configurator |
| 5 | [set up the radio](#5-set-up-the-radio) | Radio |
| 6 | [plan a mission and a geofence](#6-plan-a-mission-and-a-geofence) | Flight Plan |
| 7 | [fly and watch the flight](#7-fly) | Flight Data |
| 8 | [change a single parameter](#8-change-single-parameters) | Parameters |
| 9 | [read the logs and replay the flight](#9-look-at-the-flight-afterwards) | Logs |
| 10 | [protect the link and let others watch](#10-protect-the-link-and-let-others-watch) | Settings > Security |

### 1. Describe your drone by its parts

Open **Parts Configurator** and choose the class of your drone. Typical parts are filled in for you.

![Step 1 of 9: drone classes from 2.5 inch cinewhoop to industrial quad](docs/images/wizard-type.jpg)

Then go through the steps: frame, flight controller, propulsion, power, sensors, communication, options. You can

- pick a part from the catalogue; its data links to the source, and unverified data is marked,
- change any value, or enter a part that is not in the catalogue,
- choose a QuadPlane with a separate motor, tilting motors or a tailsitter,
- save the build under a name and use it for the next drone of the same type.

![Step 4 of 9: ESC, motor and propeller with warnings about missing data](docs/images/wizard-parts.jpg)

### 2. Check the warnings

The last step calculates the ArduPilot parameters and shows what needs attention. **Critical** problems, such as two parts on one port, block
writing. The button next to a warning takes you to the step where you can solve it.

![Step 9 of 9: number of parameters and a list of warnings](docs/images/wizard-checks.jpg)

### 3. Start the simulator, or connect your vehicle

**Without a drone:** press **Run simulation**. ArduPilot itself then runs on your computer with the weight, propellers, battery and motor layout
of your build. A purple label shows all the time that there is no real vehicle. The simulator is downloaded on first use.

![Dialog before the simulation starts, with the start position](docs/images/simulation.jpg)

**With a drone:** take the propellers off, choose USB/serial, UDP or TCP in the connection bar and press **Connect**.

### 4. Write the parameters

The table shows the new value, the value on the vehicle now, which part it comes from and why. **Write to vehicle** makes a backup first, then
writes and reads every value back. Writing is refused while the vehicle is armed. You can also download a `.param` file instead.

![Table of parameters with new value, current value, source part and reason](docs/images/wizard-write.jpg)

### 5. Set up the radio

On **Radio** you see the channels live. You can calibrate the sticks, choose the flight mode for each switch position, set what happens when the
radio is lost, and give functions to other channels.

![Radio channels, flight modes and radio loss settings](docs/images/radio.jpg)

### 6. Plan a mission and a geofence

On **Flight Plan** click the map to add points and drag them to move them. You can

- edit command, altitude and position of each point in the table,
- add takeoff, landing and return, or let the program fill an area with survey lines,
- draw allowed (green) and forbidden (red) areas and rally points,
- write everything to the vehicle, read it back, or save it to a file.

![Mission with eight waypoints, a geofence, a forbidden circle and a rally point](docs/images/plan.jpg)

### 7. Fly

**Flight Data** shows the horizon, gauges, map and camera. The **Actions** window has the flight modes, arm, takeoff, start mission, return and
land. You can move, resize and hide the windows and save your own layout. You can also choose the units and the map type.
Warnings of the vehicle appear on the screen as they arrive.

While the vehicle is armed, **alarms** show on every tab and sound until you press **Acknowledge**: lost link, failsafe, geofence, GPS, EKF,
battery, and mode changes that did not come from this screen. Browsers play no sound before the first click on the page; 🔇 in the toolbar
shows it. Test the sound and set the battery limits under **Settings > Alarms** before you fly.

In the picture at the top, the simulated copter is flying the mission from step 6.

**Overlapping panels:** drag any edge or corner of a panel to resize it. A click brings a panel to the front, unless **⋮ > Layer** keeps
it always on top or always at the bottom; **One layer up / down** orders the pinned panels among each other.
For the field, **Layout > Lock the layout** keeps every panel in its place; a panel closed by mistake comes back with **Undo**.

**Two monitors:** press **⧉** in the title of a panel to open it in a window of its own and drag that window to the other monitor. With
**⋮ > Add to the shared separate window** you collect several panels in one window. **⛶** fills the monitor, **↩** brings the panel back. The
separate windows work like the main screen, commands included, and close together with it. If the browser blocks the window, allow pop-ups for
this address.

![HUD, gauges and actions together in a separate window](docs/images/separate-window.jpg)

### 8. Change single parameters

**Parameters** lists everything on the vehicle with unit, range and description. You can search by name or by meaning, mark favourites,
load values from a file and undo changes before writing.

![Parameter list filtered by the word failsafe](docs/images/parameters.jpg)

### 9. Look at the flight afterwards

On **Logs** you can download the log of the vehicle and get a summary: duration, altitude, battery, vibration, important messages.

![Log list and the summary of a flight of three minutes](docs/images/logs.jpg)

The program also records the telemetry of every connection. **Play** shows the flight again on the flight screen, up to 20 times faster.
Commands are blocked meanwhile, so a replay cannot move a real vehicle.

![Replay of the same flight with the playback bar at the bottom](docs/images/replay.jpg)

### 10. Protect the link and let others watch

In **Settings > Security** each protection has its own switch. You can

- accept vehicle data only from this computer and only from the first vehicle that answers,
- sign the link (MAVLink2), so that the vehicle ignores commands without your key,
- let only one browser control the vehicle,
- let people on other computers watch with an access code; they cannot send anything,
- show aircraft from an ADS-B receiver on the vehicle.

![Security settings](docs/images/security.jpg)

### In Turkish

**EN / TR** at the top changes the language of the screens, warnings and messages.

![The flight screen in Turkish](docs/images/turkish.jpg)

Map in the pictures: © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.

## Download and run

Every [release](https://github.com/Utku-Ogul/GCS/releases) after 0.1.0 has one version for all systems and one package for each. The
packages contain the web GCS; nothing is installed and no Python is needed.

| | Windows 10/11 (64 bit) | Linux (x86-64) |
|---|---|---|
| Download | `GCS-<version>-windows-x64.zip` | `GCS-<version>-linux-x86_64.tar.gz` |
| Start | unpack, double-click `GCS.exe` | unpack, `./gcs` |
| Page | opens in your browser: http://127.0.0.1:8080 | the same |
| Stop | close the window or Ctrl+C | Ctrl+C |
| Your files (builds, logs, recordings, backups) | `%LOCALAPPDATA%\gcs-configurator` | `~/.local/share/gcs-configurator` |
| Settings and signing keys | `%LOCALAPPDATA%\gcs-configurator` | `~/.config/gcs-configurator` |
| USB / radio link | `COM3`, ... (listed in the connection box) | `/dev/ttyACM0`, ...; your user must be in the group `dialout` |
| Checksum | `Get-FileHash <file>` | `sha256sum --check --ignore-missing SHA256SUMS.txt` |

Options on both: `--port 8081`, `--no-browser`, `--self-test`, `--help`. `GCS_DATA_DIR` chooses another folder for your files. The Windows
program is not signed, so SmartScreen may warn at the first start; compare the checksum first.

| Packaged program | Linux | Windows |
|---|---|---|
| Download / unpacked | 23 MB / 61 MB | 19 MB / 44 MB |
| Memory: idle / with a vehicle | 70 MB / 71 MB | 70 MB / 71 MB |
| CPU of one core: idle / with a vehicle | 0.1 % / 1.6 % | 0.2 % / 2.5 % |
| Start-up | 0.5 s | 0.7 s |

Measured on GitHub's machines with `make measure` (`configurator/tools/measure.py`) and a simulated vehicle sending about 60 messages per
second. CI measures both systems for every pull request and shows them side by side in the run summary.

## Quick start from source (Linux)

Everything runs through the `Makefile` in the root (`make help` lists all targets):

```bash
make setup        # web GCS Python environment (exact versions from uv.lock)
make test         # all Python tests
make test-web     # tests of the browser code (Node.js 22.15+)
make sitl         # ArduPilot SITL (in a separate terminal)
make run          # web GCS -> http://127.0.0.1:8080
make qgc          # build the desktop GCS (first: ./scripts/setup_all.sh)
```

### On Windows

PowerShell scripts take the place of `make` and bash. Windows PowerShell 5.1, which is part of Windows, is enough:

| Task | Linux | Windows (PowerShell, in the project folder) |
|---|---|---|
| Allow scripts in this window | - | `Set-ExecutionPolicy -Scope Process Bypass` |
| Install uv and the Python environment | `make setup` | `.\scripts\setup.ps1` (uv comes from winget) |
| Tests | `make test` | `.\scripts\test.ps1` |
| Start the web GCS | `make run` | `.\scripts\configurator.ps1` (`-Port 8081`, `-Browser`) |
| Share a serial link with QGC | `scripts/router.sh /dev/ttyACM0` | `.\scripts\router.ps1 -Device COM3` |
| Build the end-user package | `make package` | `.\scripts\package.ps1` |
| Desktop GCS: everything | `scripts/setup_all.sh` | `.\scripts\setup_all.ps1` |
| Desktop GCS: step by step | `fetch_qgc.sh` `install_deps.sh` `install_qt.sh` `build.sh` `run.sh` | `install_deps.ps1` `fetch_qgc.ps1` `install_qt.ps1` `build.ps1` `run.ps1` |
| Simulator for the web GCS | **Run simulation** button | **Run simulation** button |
| Simulator (SITL) built from source | `make sitl` | in WSL2, see [Testing with SITL](#testing-with-sitl-no-hardware) |

Both sets of scripts read the versions of QGC, Qt and ArduPilot from `config/versions.env`. The web GCS runs the same test suite on Linux and
Windows in CI. The desktop build on Windows follows QGroundControl's own Windows workflow but **has not been run yet**.

`uv` is recommended (`curl -LsSf https://astral.sh/uv/install.sh | sh`); without it `make setup` installs `requirements-dev.txt` with pip.

## Two programs in this repository

- **Web GCS / Parts Configurator** (Python FastAPI + browser UI) — `configurator/`: everything shown above.
- **Desktop GCS** (C++/Qt) — `gcs-custom/`, built with CMake on the **custom build** mechanism of QGroundControl (QGC).

We do not touch the QGC source: a pinned version of QGC is downloaded into `external/`, our code lives in `gcs-custom/` and is symlinked into
the QGC tree as `custom/`. Upgrading QGC = changing a tag in `config/versions.env`.

## Versions and dependencies

The version of the project itself is in `VERSION` (`make version`); changes are listed in [CHANGELOG.md](CHANGELOG.md).
`make release-patch` / `release-minor` / `release-major` raise the version on a `release/vX.Y.Z` branch;
when its pull request is merged, GitHub tests and builds the packages on Linux and Windows and then creates the tag and one
release with both packages, `SHA256SUMS.txt` and the source. If one system fails, nothing is published.

| What | Pinned in | How to upgrade |
|---|---|---|
| QGC, Qt, ArduPilot | `config/versions.env` (tags) | change the tag → `make qgc-clean` |
| Desktop build | CMake (`gcs-custom/CMakeLists.txt`, QGC's CMake) | — |
| Python dependencies (ranges) | `configurator/pyproject.toml` | edit the range |
| Python dependencies (exact version + hash) | `configurator/uv.lock` | `make lock` → `make test` → commit |
| For pip users | `configurator/requirements*.txt` | generated from `uv.lock`, not edited by hand |

### Tests

| Command | What it does |
|---|---|
| `make test` | all Python tests; flights are skipped without the simulator |
| `make test-unit` | unit tests only (`configurator/tests/unit`), about a minute |
| `make test-web` | tests of the browser code (`configurator/tests/web`, Node.js 22.15 or newer) |
| `make coverage` | all Python tests with a coverage report |
| `make private-check` | looks for keys, e-mail addresses, home folders and recordings in the files and the new commits |
| `make hooks` | runs the private data check and the unit and browser tests before every `git push` of this clone |

Rules for new tests: `configurator/tests/unit/README.md`. GitHub runs a quick check for every push to a branch (`push.yml`).

### How a change reaches `main`

1. Work on a branch: `git switch -c feature/my-change`
2. Push it and open a pull request: `git push -u origin HEAD` and `gh pr create --fill`
3. GitHub runs all checks. The pull request can only be merged when **All checks** is green.
4. Merge on the pull request page, or `gh pr merge --auto --squash` to let GitHub merge as soon as the checks pass.

GitHub Actions runs for every pull request and every merge (`.github/workflows/ci.yml`): lock file consistency, all tests on
Linux and Windows with Python 3.11 / 3.13 / 3.14, the browser code tests, the private data check, flights in the ArduPilot simulator on both systems, both end-user packages (built, self-tested, measured), the PowerShell scripts, a dependency vulnerability scan (pip-audit) and a code security scan (bandit).

## Directory layout

```
gcs/
├── Makefile                  # single entry point (make help)
├── VERSION  CHANGELOG.md     # project version and change history
├── .github/workflows/        # ci.yml: automatic tests, package.yml: end-user packages, release.yml: release when VERSION changes,
│                             # desktop.yml: desktop builds, started by hand, unverified
├── config/
│   ├── versions.env          # QGC / Qt / ArduPilot versions (single source of truth)
│   └── local.env.example     # template for personal overrides
├── gcs-custom/               # >>> OUR CODE (appears as custom/ in QGC)
│   ├── CMakeLists.txt        # source file list, CUSTOMCLASS definition
│   ├── cmake/CustomOverrides.cmake  # application name, PX4 off / APM on
│   ├── custom.qrc            # images, QML resources
│   ├── res/                  # icons, QML
│   └── src/GcsPlugin.{h,cc}  # QGCCorePlugin subclass — the main extension point
├── scripts/                  # each .sh for Linux has a .ps1 for Windows where it makes sense
│   ├── setup_all.sh          # full setup from scratch
│   ├── fetch_qgc.sh          # download QGC + link the overlay
│   ├── install_deps.sh       # apt packages, GStreamer, dialout group (sudo)
│   ├── install_qt.sh         # Qt 6.11 -> ~/Qt (aqtinstall, no sudo)
│   ├── build.sh              # build  [--debug] [--clean]
│   ├── run.sh                # run
│   ├── setup_ardupilot.sh    # download ArduPilot + build SITL
│   ├── sitl.sh               # start SITL (UDP 14550 + 14551)
│   ├── router.sh             # real vehicle: share the serial link between QGC and the configurator
│   ├── configurator.sh       # Parts Configurator (http://127.0.0.1:8080)
│   └── version.py            # version check and bump
├── configurator/             # >>> Web GCS + Parts Configurator (Python)
│   ├── pyproject.toml        # dependency ranges  |  uv.lock: exact versions
│   ├── app/                  # FastAPI backend (MAVLink, safety rules, mission/fence/log protocols)
│   ├── web/                  # browser UI (fly.html: flight screen, index.html: wizard)
│   ├── catalog/  data/       # part catalog, ArduPilot parameter metadata
│   ├── tools/                # package build and measuring, metadata generation, translation check
│   ├── docs/                 # research notes
│   └── tests/                # >>> ALL TESTS (unit, web, golden, security, faults, fuzz, SITL integration)
├── external/                 # (not in git) qgroundcontrol/, ardupilot/
└── build/                    # (not in git) build output
```

## Installing the desktop GCS

```bash
./scripts/setup_all.sh
```

To do it step by step, in this order: `fetch_qgc.sh` → `install_deps.sh` →
`install_qt.sh` → `build.sh`.

> **Why a separate Qt?** QGC v5.1.x needs Qt ≥ 6.11. Qt 6.10 in the Ubuntu 26.04 repository
> is too old and lacks many modules (Location, Multimedia, SerialPort…), so
> Qt is installed under `~/Qt/6.11.1/gcc_64` with QGC's own aqtinstall tool.

## Running

```bash
./scripts/run.sh
./scripts/run.sh --logging:GCS.Plugin     # show the plugin logs
```

## Testing with SITL (no hardware)

Web GCS: press **Run simulation** in the connection bar; nothing else is needed. For the desktop GCS or your own ArduPilot build:

```bash
./scripts/setup_ardupilot.sh copter        # first time: download + build
./scripts/sitl.sh copter                   # start the simulation
./scripts/run.sh                           # the GCS finds the vehicle on UDP 14550 automatically
```

On **Windows** the ArduPilot simulator is built and run inside [WSL2](https://learn.microsoft.com/windows/wsl/install) (`wsl --install`, then the
two `scripts/*.sh` lines above in the Ubuntu window). Connect from the web GCS on Windows to `tcp:127.0.0.1:5762`: WSL2 forwards TCP ports to
Windows by itself. The UDP ports 14550/14551 arrive only with `networkingMode=mirrored` in `%USERPROFILE%\.wslconfig` (Windows 11).

Home position: `SITL_HOME=lat,lon,alt,heading ./scripts/sitl.sh plane`

Real vehicle: a USB telemetry radio/flight controller connects automatically (the user must be in the `dialout`
group — `install_deps.sh` adds it, then log out and in again).

## Parts Configurator

A web module where you enter the properties of the parts fitted to a drone; it generates the ArduPilot parameters
and writes them to the vehicle. Details: [configurator/README.md](configurator/README.md)

```bash
./scripts/sitl.sh copter           # or a real vehicle: ./scripts/router.sh /dev/ttyACM0
./scripts/configurator.sh          # http://127.0.0.1:8080  ->  address: udpin:127.0.0.1:14551
```

## Development — what goes where?

| Goal | Place |
|---|---|
| Application name, package name, icon | `gcs-custom/cmake/CustomOverrides.cmake` |
| Handling a custom MAVLink message | `GcsPlugin::mavlinkMessage()` |
| Setting defaults / hiding settings | `GcsPlugin::adjustSettingMetaData()` |
| UI options (panels, buttons) | `GcsOptions` / `GcsFlyViewOptions` (virtual methods in `QGCOptions.h`) |
| Colour palette | override `paletteOverride()` |
| New C++ file | `gcs-custom/src/` + `CUSTOM_SOURCES` in `gcs-custom/CMakeLists.txt` |
| Replacing a QML screen | see the URL interceptor example in QGC's `custom-example/` directory |

All hooks that can be overridden: `external/qgroundcontrol/src/API/QGCCorePlugin.h`
and `QGCOptions.h`. Full example: `external/qgroundcontrol/custom-example/`.

After changing a CMake file: `./scripts/build.sh --clean`.

## Upgrading QGC

1. `config/versions.env` → `QGC_TAG` (and `QT_VERSION` if needed; it must match
   `qt.version` in QGC's `.github/build-config.json`)
2. `./scripts/fetch_qgc.sh && ./scripts/install_qt.sh && ./scripts/build.sh --clean`

## License

GNU General Public License v3.0 — see [LICENSE](LICENSE). The desktop application is a modified version of
[QGroundControl](https://github.com/mavlink/qgroundcontrol), used under its GPLv3 option. This is an independent project, not
affiliated with QGroundControl, Dronecode, ArduPilot or Mission Planner. Components, data sources, their licences
and trademarks are listed in [THIRD_PARTY.md](THIRD_PARTY.md).

The software comes without any warranty (LICENSE, sections 15 and 16). It controls aircraft: test every setup without
propellers and in the simulator first, and follow the aviation rules of your country.
