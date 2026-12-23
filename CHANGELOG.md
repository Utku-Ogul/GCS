# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html):

- **MAJOR** – incompatible changes (saved builds/plans no longer load, API or parameter behaviour changes)
- **MINOR** – new features, backwards compatible
- **PATCH** – bug fixes only

Add every change under **Unreleased** as you work; `make release-patch|minor|major` turns it into a version.

## [Unreleased]

## [0.3.0] - 2026-12-23

### Added
- Alarms for an ARMED vehicle, on every tab: a strip below the toolbar, a tone and a voice (Turkish or English, if the browser has one).
  They report a lost link, a dead or restarted ground station, failsafes, geofence, GPS, EKF, battery, critical messages and mode changes
  that did not come from this screen. They sound until they are acknowledged or over. Limits and sound: Settings > Alarms.
- `tests/test_hostile_vehicle.py`: the real server against a vehicle that sends nonsense, loses 15 % of all packets, falls silent in
  flight or is replaced by another one.
- The flight screen says so when one "yes" covers several concerns: all questions about a mission or a parameter are in one message.
- "OLD DATA" on the horizon, in the banner and as an alarm when the vehicle is connected but attitude, position, GPS, EKF or battery stop
  arriving; values that never came are named as well.
- `POST /api/flight/altitude`: another altitude in GUIDED without a new target.
- Compass calibration shows progress and result of every compass; the accelerometer calibration marks the position the vehicle asks for.
- PARAMETERS: bit masks are shown bit by bit, and "takes effect after a reboot" for every parameter that needs it.
- Radio failsafe of ArduPlane, free servo outputs 9-16, WP and loiter radius of a plane, fix and satellites of a second GPS.
- Flight plan: more mission commands (`DO_FENCE_ENABLE`, `DO_LAND_START`, `DO_VTOL_TRANSITION` ...), plane parameters of the points,
  and a flight time that counts climbing, holding, loitering and speed changes.
- A saved build can be deleted in the Parts Configurator.
- A browser on another computer asks for `GCS_TOKEN` as the password (any user name). Before, the pages could not be opened there at all.

### Changed
- The newest order of the operator wins: a takeoff, target or mission start that is still waiting for the vehicle ends as soon as
  there is a newer order. An order that armed the vehicle and is then refused disarms it again.
- "Fly here" with a QuadPlane asks first below 15 m, because it sinks by several metres when it changes to forward flight.
- Mode changes, arming and disarming are repeated until the vehicle answers; the newest command wins over an older one that is still
  being repeated. DISARM and the emergency stop count only when the vehicle really reports "disarmed".
- RTL, LAND and the other safe modes, DISARM and the emergency stop are also sent when no heartbeat arrives.
- The map library is loaded by the page itself. Without internet the flight screen starts without a map; everything else works.
- A mission with terrain altitudes asks first if the vehicle has no distance sensor: this ground station sends no ground heights.
- Disconnecting from an armed vehicle asks first. "No PreArm errors" is only ticked when the vehicle itself reports it.
- The emergency buttons stay at the top of the Actions panel in every ready-made layout, on small screens and when it is scrolled.
- Arming with an incomplete parameter list asks first: the limits and failsafes of the vehicle are not known then.
- The survey angle is a compass direction (0 = north).

### Fixed
- `FENCE_ALT_MAX` that is not a usable number let a takeoff to any height through without a question.
- NaN, infinity or an unknown firmware version from the vehicle made the server answer with an error, and the screen froze.
- The horizon stopped for good after one drawing error, and one failing panel stopped the map and the warnings.
- In a background tab the browser slows timers down after five minutes: the ground station heartbeat stopped.
- On a radio link that loses packets the parameter list stayed incomplete, missions were refused, and every lost piece of a log cost
  more than a second.
- A USB radio that is unplugged and plugged in again is found under its new name (Linux).
- Takeoff was still sent after the operator had changed the mode; a mission transfer could go on with another vehicle.
- Another vehicle with the same system ID on the same link kept the parameters and limits of the first one.
- A mission or a target outside the circle fence of the vehicle, where it breaks off the flight, was accepted without a question.
- A waypoint below home (altitude above sea level), a forbidden zone around home, and a mission far away while home is not known yet
  were accepted without a question.
- "EKF healthy" ignored the compass and the height. Position and attitude are no longer taken from a gimbal or companion computer.
- An emergency stop during a takeoff that was still waiting for GUIDED: the vehicle was armed and took off after it.
- A lost request for GPS, EKF or battery data was never repeated: the values stayed empty for the whole flight.
- Two vehicles on one UDP port: after a silence of 5 s commands went to the other vehicle, also when ours came back.
- "Apply altitude to all points" also changed DO_SET_HOME, camera targets and landings; home moved in flight.
- In a plan above sea level a landing was written at 0 m above the sea, far below the ground: a plane flew into the ground before it.
- "Start mission" after a mission that ended with a landing left a plane armed at the last item, and a QuadPlane refused to arm.
- A fence type that was added while the fence was on was not watched by the vehicle, although the screen said "written".
- "Change altitude" made a hovering QuadPlane fly away like an aeroplane. "Fly here" during a climb took the height of that moment
  as the target; now it is the altitude that was ordered.
- A QuadPlane that reports itself as a multicopter (`Q_MAV_TYPE`) got the mode numbers of ArduCopter: "RTL" switched it to FBWB.
- Two GPS receivers whose cards are not in the order of their serial ports were swapped: a moving baseline had its heading wrong by 180°.
- "Change altitude" ended "Fly here". Another ground station on the link hid the warning that the GCS failsafe is off.
- Parts Configurator: after "Continue anyway" the question to write, and after writing the result, closed by themselves.
- Half a mission after a lost link: the vehicle holds a mixture of the old and the new one. AUTO is refused until a whole one is written,
  also after reconnecting.
- A shorter mission written in flight, "Go to this WP" with a plan that is not on the vehicle, rally points outside the fence or with an
  altitude above sea level, and a fence type the vehicle does not watch were accepted without a word.
- Items at the present position (0, 0), photos (`DO_DIGICAM_CONTROL`) and unknown commands made a mission impossible to write or did nothing.
- "Reverse order" and the survey: jumps, speed changes and the camera trigger keep their place, the lines reach the edge of the area and stay
  inside a U-shaped one.
- "Speed" was forgotten after a takeoff or a mode change; on a plane it only raised the lowest ground speed.
- "Set home to current position" in flight says that the altitudes are then counted from there.
- A refusal is shown with its own reason, not with an older message.
- A signing key that does not fit is named and can be removed. A second copy of this program and other vehicles on the link are reported.
- An open Parts Configurator tab kept the heartbeat alive after the flight screen was closed: the GCS failsafe did not act.
- The warning about the station that the GCS failsafe watches ignored a range of IDs (`MAV_GCS_SYSID_HI`).
- Writing parameters that switch a group on (`BATT2_MONITOR`, `GRIP_ENABLE`) wrote only a part. `FORMAT_VERSION` is refused: it erases all.
- Changing the system ID of the vehicle is followed, instead of "no confirmation" and a lost link.
- Log download: disconnecting left the vehicle sending, and it refused to arm. An empty log delayed the list by 12 s, "time left" was the
  average since the start, and logging while disarmed looked like a failed erase.
- Log summary: two batteries, highest altitude of planes, names of the errors, "resolved" is no error, and the last messages instead of the first.
- Playback: a lost link is shown as lost, and a jump of the clock no longer fills the whole time line.
- Generated builds: DroneCAN moving baseline without node IDs, receivers with two antennas, `Q_TAILSIT_ENABLE`, failsafe of the second battery,
  too few outputs, overloaded power module, and layouts, PWM limits and spin values with which ArduPilot does not arm are found.
- `.param` files are exported for the real vehicle also while the simulator runs; Y6 and X8 layouts fly in the simulator.
- Long messages of the vehicle arrive in parts and were shown (and alarmed) as separate ones. Charging current was shown as unknown.
- GPS and EKF alarms also when the page is opened after the loss; more than four critical alarms do not push each other out.
- After **Disconnect** the last values are grey. The warning about bad signatures ends when they do.
- Radio calibration took a stick at its end for the centre when the signal was lost.
- Two windows: the selection in the plan stays on its point, and a change that was lost is reported.
- Smaller things: the Panels menu lies over the warning strip, the servo panel goes on while a box is used, copied coordinates are confirmed,
  a camera address that does not work is reported, saved files carry the local time, build names may contain "/", a full disk is named.

## [0.2.0] - 2026-12-22

### Added
- Windows support: the web GCS runs on Windows 10/11, and the whole test suite runs on Linux and Windows in CI.
- Packages that need no Python or installation: `GCS-<version>-windows-x64.zip` and `GCS-<version>-linux-x86_64.tar.gz`, with
  `--port`, `--no-browser`, `--self-test` and `--version`. Each release contains both, `SHA256SUMS.txt` and the source.
- PowerShell scripts for setup, tests, start, router, package and the desktop build; `make package` and `make measure`.
- Desktop builds for Linux and Windows as a workflow started by hand (not verified yet).
- **Run simulation** button in the connection bar: ArduPilot itself (SITL) flies the airframe of the current build. Parameters are
  written, read back and kept over a reboot exactly as on a real vehicle; parameters of hardware that cannot exist in a simulation are
  listed. The simulator is downloaded from firmware.ardupilot.org on first use, or a local build is used. If the build has errors and a
  standard quadcopter is simulated instead, the errors are listed.
- Panels of the flight screen: resize from every edge and corner, and **⋮ > Layer** keeps a panel always on top or always at the
  bottom; pinned panels can be ordered among each other. The order is stored with the layout.
- **Layout > Lock the layout**: panels cannot be moved, resized or closed by accident. Closing a panel, taking it off the background
  and loading a layout can be undone from the message for 12 seconds.
- Undo in the flight plan (button and Ctrl+Z), also for deleting the whole plan or loading another one.
- QuadPlane support (ArduPlane): airframe category with separate motor, tilting motors and tailsitter, `Q_` parameters, output
  assignment, failsafes, VTOL modes on the flight screen.
- Settings > Security: UDP/TCP listeners for this computer only, lock on the first autopilot, message budget, each with its own switch.
- MAVLink2 signing with a random key or an own passphrase, with a label per key.
- Control lock: one browser controls the vehicle; other computers can watch through a separate read-only door with an access code.
- Telemetry recording (`.tlog`) and playback on the flight screen.
- ADS-B traffic on the map (optional, off by default).
- 82 more parts and 6 QuadPlane airframes in the research catalogue, with sources.
- Panels of the flight screen (HUD, gauges, actions, map, camera, ...) can be opened in separate windows for a second monitor, each on its
  own or several in one shared window.
- README with a step-by-step tour and pictures.
- GPLv3 licence, `THIRD_PARTY.md`, own artwork, pull request checks.
- About 2,800 more parts (1,136 motors, 559 batteries, 318 propellers, 256 frames, 179 flight controllers, 131 ESCs, 103 receivers,
  GPS units, distance sensors ...), each with its source. The part list is now searchable by name, size, KV and manufacturer.
- No-name parts: enter what is on the label or what you measured, the missing fields are calculated and the calculation is
  shown. Own parts can be saved in the browser.
- 24 more distance sensor types, LiFePO4, OneShot and brushed ESCs, more GPS, receiver, telemetry and battery monitor types.
- Thrust check (max thrust against takeoff weight), hover throttle start value from the thrust, propeller limit of the frame.
- Unit tests for every module of the server and for the browser code (Node.js), 50 sourced mission and link scenarios, a coverage limit.
- A quick check on GitHub for every push to a branch, and a check for keys, e-mail addresses and recordings in files and commits
  (`make private-check`; `make hooks` runs it before every push).

### Changed
- Questions are asked inside the page. The question boxes of the browser stopped the whole page: the telemetry stood still and the
  GCS heartbeat to the vehicle ended while one was open.
- The HUD is above the other panels in every ready-made layout. The toolbar takes less room in small windows, and warnings no longer
  cover the tabs and the connection box.
- Takeoff is refused in flight: it changed the mode (for example out of RTL) before the vehicle refused it.
- A mission starts only if there is one on the vehicle; if AUTO is refused after arming, the vehicle is disarmed again.
- Leaving a part configurator build with unsaved changes asks first.
- The packaged program keeps builds, logs, recordings and backups in a folder of the user; started from source nothing moves.
- Files with keys, settings, builds, backups, logs and recordings are created private from the first moment and replaced as a whole.
- Failsafe actions of a QuadPlane build are written with the numbers of ArduPlane (ArduCopter's 3 means "Terminate" there).
- The limits of the part fields are also checked by the server; motor lists and custom parameters with a mistake are refused, not shortened.
- A mission item needs a command, a known altitude reference and, where it applies, a position; `DO_JUMP` needs an existing target.
  Moving or deleting items in the plan keeps jumps on their target.
- An empty number box is refused instead of counting as 0 (servo output, altitudes, fence, failsafe threshold).
- A damaged `.waypoints` file is refused as a whole.

### Fixed
- With MAVLink2 signing on, a forged packet with a future timestamp could block the messages of the real vehicle (a flaw in pymavlink).
- The compass letters of the HUD were Turkish in the English interface.
- After **Reboot autopilot** on the flight screen the parameters were not read again, and arming and takeoff stayed blocked.
- Closing the program window (or a crash on Windows) could leave the simulator running in the background.
- The GCS failsafe is no longer switched on when the only telemetry link does not speak MAVLink.
- The flight display could freeze after rebooting the vehicle, because the telemetry was not requested again.
- Takeoff directly after arming was ignored by ArduCopter (arming delay).
- A GPS on `SERIAL4` was not found when nothing was connected to `SERIAL3`: empty ports in front of the receiver are now cleared.
- "Go to" did not move a plane: ArduPlane gets `DO_REPOSITION`.
- A forced reboot (parameter 6) and a home position without coordinates or altitude could be sent.
- A command given from a question that stayed open was checked with the wrong age of the telemetry.
- Answers of a gimbal or for another ground station counted as the answer of the autopilot.
- A refused mission deletion was reported as done; uploads could end before the vehicle had every item.
- Parameter writing could go on with the next vehicle after a reconnect; bit masks that differ by one bit counted as equal.
- A signing key could be lost if the link broke while it was being set; the signing time could go back with the clock.
- Address forms that pymavlink also understands could open a network listener or a local file.
- Log download: unreadable blocks were stored as zeros, and a log shorter than announced never ended.
- Playing a recording while a link was being opened mixed both; after a jump old ADS-B reports looked fresh.
- Without attitude data the HUD showed level flight; old battery values are marked with their age.
- Tricopter outputs are 1, 2 and 4; `.param` files keep the exact 32-bit value.
- Builds with similar names could overwrite each other.
- On Windows the link to the parameter backup did not work after writing.
- A connection attempt to an address that does not answer blocked every other connection, and the program could not be closed. A new
  attempt or **Disconnect** now ends the waiting one; two attempts at the same time no longer mix.
- A simulator that had crashed could not be started again, and a quick stop and start could end the new one.
- The last waypoint of a mission could not be chosen as the target; a mission just written counted as empty for a second.
- A speed command without limits (0 or 9999 m/s) was sent to the vehicle.
- After a lost link the pre-flight checklist kept its green ticks and the HUD looked live; the last values are now greyed out.
- Clicks were lost in lists that are redrawn with new data (checklist, servo outputs, messages, follow button).
- A panel stuck to the mouse if the drag ended outside the window, and could be dropped where it cannot be reached.
- The "Go to" line was drawn for refused commands and stayed after a mode change.
- Radio calibration went on after arming or a lost link, and a refused write lost the measured values.
- An address such as `fly.html#params` typed into an open page did not change the screen.

## [0.1.0] - 2026-12-22

First tracked release.

### Added
- Desktop GCS: QGroundControl v5.1.5 custom build, ArduPilot only (`gcs-custom/`), version taken from this repository.
- Web GCS flight screen: HUD with warnings, map, movable/resizable panels, layout profiles, quick values, graphs,
  camera view, actions (modes, arm, takeoff, RTL), measure tool, unit selection (metric / aviation / imperial).
- Flight plan: Mission Planner style waypoint table, right-click commands, spline/loiter/DO_JUMP,
  altitude profile, survey grid, mission read/write with read-back verification.
- Geofence (inclusion/exclusion polygons and circles, return point) and rally point editor with fence parameters.
- Parameters tab: search, groups, favourites, pending changes with confirmation, `.param` file save/load.
- RC tab: live channels, calibration wizard, flight modes, channel options/reversal, throttle failsafe.
- Logs tab: DataFlash log list, download with retry of lost chunks, summary (vibration, battery, modes, errors), erase.
- Connection box: serial/UDP/TCP with port detection and baud selection; MAVLink2 signing.
- Part configurator wizard: drone parts → ArduPilot parameters, write to vehicle with backup.
- English and Turkish user interface and server messages (EN / TR switch on every page); the repository content is in English.
- Server-side safety rules (mission, geofence, parameter ranges, armed-state guards, CSRF/DNS-rebinding protection).
- Tests: golden cases, safety/fault scenarios, security catalogue, API fuzzing, SITL integration.
- Build and versioning: `Makefile`, `pyproject.toml` + `uv.lock`, generated `requirements*.txt`, GitHub Actions CI.

[Unreleased]: https://github.com/Utku-Ogul/GCS/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/Utku-Ogul/GCS/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Utku-Ogul/GCS/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Utku-Ogul/GCS/releases/tag/v0.1.0
