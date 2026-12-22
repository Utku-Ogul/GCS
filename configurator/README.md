# Parts Configurator

You enter the **properties** of the parts fitted to a drone (propeller diameter, cell count, ESC protocol,
the port the GPS is on...). The module calculates the ArduCopter parameters from them, shows
**which part each value comes from and why**, writes them to the vehicle and verifies them by reading them back.

```bash
./scripts/configurator.sh          # http://127.0.0.1:8080
```

## Workflow

1. **Enter the parts.** Each card is a part category. Choosing a template fills in the fields; you can change any
   field, or type everything yourself without a template. Optional parts
   (GPS, RC, telemetry, lidar...) are switched on at the top right of the card.
2. **Review the parameters.** The table on the right updates live: value, current value on the vehicle,
   source part and reason. Errors (port clash, DroneCAN GPS without CAN...) block writing.
3. **Connect to the vehicle and write.** Before writing, all parameters on the vehicle are backed up to `backups/`.
   Writing and rebooting are refused while the vehicle is ARMED.
4. **Reboot, write again.** Some parameters only appear after another one is enabled and the vehicle is
   rebooted (e.g. `SERVO_BLH_*` once DShot is on). The result screen lists these as "not on the vehicle";
   writing the same build again after the reboot is enough.

It also works without a connection: the `.param` download gives a file in Mission Planner / MAVProxy format.
Builds (`builds/*.json`) are saved by name and can be reused for drones of the same type.

## Linux and Windows

`app/platform_files.py` is the only place that knows the differences; other modules must not call `chmod`, `os.open` or `SO_REUSEADDR` (a test
checks that).

| | Linux | Windows |
|---|---|---|
| Settings, keys | `~/.config/gcs-configurator` | `%LOCALAPPDATA%\gcs-configurator` (not the roaming profile, which is copied to servers) |
| Builds, backups, logs from source / packaged | this folder / `~/.local/share/gcs-configurator` | this folder / `%LOCALAPPDATA%\gcs-configurator` |
| Private files | mode 0600, folders 0700 | access list: only the user, SYSTEM, Administrators; set when the file is created |
| Drive without access rights (FAT, exFAT) | as before | nothing is written, an error is shown |
| Names of saved builds | capitals matter | `Drone` and `drone` are the same file; `NUL`, `COM1`... get an underscore |

`GCS_DATA_DIR`, `GCS_LOG_DIR`, `GCS_SETTINGS_FILE` and `GCS_SIGNING_FILE` override the places on both.

## Language

The user interface and the server messages are available in English and Turkish. Switch with the **EN / TR** buttons
at the top of each page; the choice is stored in the browser.

English is the source language in the code. Turkish translations live in `web/locales/tr.js` (UI and part catalog)
and `app/locales/tr.py` (server messages). After adding or changing a text run:

```bash
.venv/bin/python tools/i18n_check.py     # missing/unused translations, leftover Turkish outside the locale files
```

In JavaScript wrap texts with `tt("Text {x}", { x })`, in Python with `_("Text {x}", x=...)`. Do not call `_()` at
import time: the language is only known during a request. Mark such constants with `N_()` and translate them when shown.

## Connection

| Situation | Address |
|---|---|
| No vehicle | **Run simulation** button, see below |
| SITL (`scripts/sitl.sh`) | `udpin:127.0.0.1:14551` |
| Real vehicle + QGC at the same time | `scripts/router.sh /dev/ttyACM0` → `udpin:127.0.0.1:14551` |
| Real vehicle, QGC closed | `/dev/ttyACM0`, on Windows `COM3` |
| SITL directly | `tcp:127.0.0.1:5760` |

Only one program can open a serial port at a time, so for use together with QGC
`router.sh` (MAVProxy) shares the link between 14550 (QGC) and 14551 (configurator).
The configurator uses MAVLink system ID 254 (QGC uses 255).

## Simulation

**Run simulation** in the connection bar starts ArduPilot's own simulator (SITL) with the current build: weight, battery, propellers,
motor layout and GPS port. A dialog warns that the station is switching to simulation mode, and "SIMULATION: no real vehicle" stays on
the screen. It cannot be started while a vehicle is connected.

- Writing parameters, reboot, missions, geofence, failsafes and logs go through the same code as with a real vehicle, because the
  simulated vehicle runs the same firmware. It keeps its parameters between runs (one memory per airframe type).
- Differences are shown, not hidden: analog pins, CAN and board settings are not written, and digital power modules, GPS receivers and
  distance sensors are replaced by their simulated type. A real vehicle always gets the unchanged values.
- The flight behaviour is calculated from your numbers but is not a measurement: vibration, wind on your frame, ESC behaviour and PIDs
  still need test flights. QuadPlanes use ArduPilot's general wing model.
- On first use the program is downloaded from `firmware.ardupilot.org` (7 MB on Linux, 19 MB on Windows). `GCS_SITL_DIR` uses programs
  of your own; a build in `external/ardupilot` is found by itself. Ready-made versions exist for x86-64 and 32-bit ARM Linux and for
  Windows.

## Security, observers and recording

*Settings > Security* (flight screen):

| Switch | Default | Effect |
|---|---|---|
| Local only | on | UDP/TCP listeners accept only this computer |
| Source lock | on | the first autopilot address is the only accepted sender |
| Message budget | on | above 2000 messages per second telemetry is dropped first, heartbeats and answers are kept |
| Control lock | on | one browser controls the vehicle, others are refused |
| Observers | off | other computers can watch through a separate read-only port with an access code |

MAVLink2 signing is set up from the padlock in the connection bar, with a random key or your own passphrase. Keys stay in the user's
folder and are never part of a build or a log. Every connection is recorded as `.tlog` (can be switched off) and can be played back from
the Logs tab. ADS-B traffic is optional and needs a receiver on the vehicle.

## Layout

```
configurator/
├── catalog/
│   ├── parts/                # part fields (one file per category)          ← new field here
│   ├── extended/             # large part lists (one line per part)
│   ├── research/             # part templates with sources, drone types     ← new part here
│   ├── options.yaml          # flight options
│   └── starter.yaml          # the build a new user starts from
├── app/
│   ├── rules.py              # property -> parameter rules                  ← new rule here
│   ├── versions.py           # 4.5/4.6/4.7 name and unit translation + validation against the official list
│   ├── vehicle.py            # MAVLink: reading parameters, verified writing, reboot
│   ├── flight.py  logs.py    # flight data, commands, missions; DataFlash logs
│   ├── safety.py             # safety rules for commands, missions and web access
│   ├── catalog.py            # schema loading, type conversion, port mapping
│   ├── paramfile.py          # reading/writing .param
│   ├── platform_files.py     # Linux / Windows differences: folders, private files, ports
│   ├── launcher.py           # start program of the packages (--port, --self-test)
│   ├── i18n.py  locales/     # server messages in the user's language
│   └── main.py               # FastAPI endpoints
├── data/metadata/            # official ArduPilot parameter definitions (tools/build_metadata.py)
├── web/                      # user interface (no build step), web/locales: translations
├── builds/                   # saved drone builds
└── backups/                  # automatic backups before writing (not in git)
```

### Adding a part
Add a `presets` entry to `catalog/research/<category>.yaml`. No code changes. Format: `catalog/SCHEMA.md`.

### Adding a property/rule
1. Add a `fields` entry to `catalog/parts/<category>.yaml` (the form is generated).
2. Call `b.set(PARAM, value, source, reason)` in the matching `rule_*` function in `app/rules.py`.
   Use the **4.7 (canonical)** parameter name; if the name/unit differs in older versions,
   add it to the `RENAMES` table in `versions.py`.
3. `pytest tests` — every template is tested against the official parameter list of each version.

### Firmware versions
When a vehicle is connected its version is read from it (`AUTOPILOT_VERSION`) and the closest metadata is used.
To add a version: `python tools/build_metadata.py 4.8=stable-4.8.0`.

## Sources and limits

- The initial tune formulas (acceleration limits, gyro filter, thrust curve, battery thresholds)
  use the same maths as Mission Planner's *Initial Parameters* calculator.
- **ArduCopter** and **QuadPlanes** (ArduPlane with lift motors). Plain fixed-wing aircraft have no rules of their own yet. For a QuadPlane the
  stall and cruise speeds and the directions of all surfaces and tilt servos must be checked on the aircraft.
- Port mappings and power module multipliers in the templates are example values; check them against the
  documentation of your board and module. An analog power module must always be calibrated.
- The harmonic notch frequency (`INS_HNTCH_FREQ/BW`), the PIDs and the hover throttle are set from the first
  flight log. This module gives a safe starting point; it does not replace AutoTune.

## Catalog v2 (part properties, multiple parts, custom settings)

- **Field schemas:** `catalog/parts/<category>.yaml` (format: `catalog/SCHEMA.md`). If a field has a `param:` key
  its value is written directly to that parameter. Placeholders: `{n}` instance number (GPS1/GPS2), `{b}` battery
  prefix (BATT / BATT2), `{s}` number of the SERIAL port the part is on.
- **No-name parts:** choose "No-name part / own values" and enter what is on the label (22.2 V, 111 Wh, 12N14P, 1045,
  40 mV/A, arm length). The missing fields are calculated and the calculation is shown (`app/partspec.py`). "Save as my
  part" keeps the part in the browser.
- **Templates:** `catalog/research/<category>.yaml` — researched real parts (with sources); `catalog/extended/` — about
  2,800 more from product listings, the ArduPilot board definitions and documentation. Fields without
  data are in the `need_input` list: they are marked yellow in the UI and the server never silently uses the default.
  `verify: true` marks parts with weak sources.
- **Multiple parts:** up to 2 GPS units, batteries, power modules, telemetry links and distance sensors.
- **Advanced settings:** a collapsible group in every part; a field left empty is not written to the vehicle.
- **Custom parameters:** `NAME=value` lines in every part. Priority: custom > field > derived rule
  (an overridden value is shown as a note). Names from older versions are translated here too.
- **Custom frame:** frame class "Custom (Lua)" → table of motor angle/distance/direction/throttle;
  `APM/scripts/gcs_frame.lua` is generated (factors equal AP_MotorsMatrix::add_motor: roll=cos(angle+90°),
  pitch=cos(angle), CCW=+1, CW=-1). Takeoff and a 10 m hover were verified in SITL with a Quad-X matrix.
- **GPS:** UART / DroneCAN (CAN1/CAN2) / built-in; type, rate, satellite systems, antenna position, moving baseline
  (17/18, 22/23, 25/26) and its offsets, DroneCAN node pinning (`GPSn_CAN_OVRIDE`).
- Notes on custom frames: `catalog/research/custom_frame_notes.md`.
