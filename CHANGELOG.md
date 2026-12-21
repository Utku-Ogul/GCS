# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html):

- **MAJOR** – incompatible changes (saved builds/plans no longer load, API or parameter behaviour changes)
- **MINOR** – new features, backwards compatible
- **PATCH** – bug fixes only

Add every change under **Unreleased** as you work; `make release-patch|minor|major` turns it into a version.

## [Unreleased]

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

[Unreleased]: https://github.com/Utku-Ogul/GCS/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Utku-Ogul/GCS/releases/tag/v0.1.0
