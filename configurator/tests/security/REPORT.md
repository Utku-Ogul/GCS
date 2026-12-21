# GCS security assessment — 2026-12-13

Sources:
- red team agent (Claude Opus; read the code and attacked the local server + SITL);
- Codex attack catalog (`attacks.yaml`, without seeing the code, 39 attacks);
- Codex ArduPilot integration pitfalls (`../integration/pitfalls.yaml`, without seeing the code, 35 items);
- Schemathesis API fuzzing (`tests/test_fuzz_api.py`);
- Bandit (code) and pip-audit (dependency CVEs);
- SITL end-to-end tests.

Fixed findings are protected by tests: if a fix is reverted, the matching test turns red.

## Findings

| id | severity | finding | source | status | test |
|---|---|---|---|---|---|
| RT-01 | critical | `/api/flight/command` bypassed all flight protections. It could send ARM, a 9999 m takeoff, a 111 km reposition, flight termination (185), parachute (208), motor test (209) and servo commands to a motor output | red team | fixed: allow list, no servo command on motor outputs, stale view and parameter loading guards | `redteam/test_redteam_command_endpoint.py` |
| GF-01 | critical | The GCS failsafe never worked. The vehicle only watches the heartbeat of `SYSID_MYGCS`/`MAV_GCS_SYSID` (255) while this GCS talks as 254. The configurator did not enable `FS_GCS_ENABLE` either | SITL test | fixed: the configurator writes `FS_GCS_ENABLE=1` and `MAV_GCS_SYSID=254`, the flight screen warns about a mismatch | `test_fault_scenarios.py` (including SITL) |
| RT-02 | medium | The stale view guard was skipped when the header was missing | red team | fixed: no header counts as stale (except for safe modes) | `redteam/test_redteam_presence_and_view.py` |
| RT-03 | medium | An `<img>`/no-cors GET on another site could refresh operator presence and keep the heartbeat alive | red team | fixed: only requests with `X-GCS-Request` count as presence | same file |
| RT-04 | medium | Leaflet and hls.js were loaded from a CDN without SRI (supply chain) | red team + catalog | fixed: SHA-384 SRI and pinned versions (hls.js 1.7.5) | `redteam/test_redteam_static_web.py` |
| RT-05 | medium | Plan fields stored in the browser were written to HTML unescaped (DOM XSS) | red team | fixed: numeric fields through `cleanPlan`, and `esc()` | same file |
| FZ-01 | medium | An invalid version string caused a 500 error on the server | Schemathesis | fixed | `test_fuzz_api.py` |
| FZ-02 | medium | Safety flags were converted loosely: `{"arm":0}`, `{"confirm":1}`, `{"seq":true}` | Schemathesis | fixed: all request models are strict, a parameter name pattern is required | `test_fuzz_api.py` |
| AC-01 | medium | There was no size limit on request bodies (5 MB was read completely) and chunked bodies were accepted | catalog `body_limit` | fixed: 2 MB limit, 413/411 | `test_attack_catalog.py` |
| AC-02 | low | A line end in vehicle text could forge a log line | catalog `log_forgery` | fixed: control characters are cleaned | `test_attack_catalog.py` |
| AC-03 | low | The camera address had no scheme check (`javascript:`, same-origin iframe) | catalog `camera_url` | fixed: http/https only, no iframe to our own origin | `test_attack_catalog.py` |
| AC-04 | low | Build and backup files were created world-readable (644) | catalog `backup_access` | fixed: 0600 | `test_attack_catalog.py` |
| IP-01 | medium | An `IN_PROGRESS` ACK for a command was counted as done | Codex pitfall `command_ack_state_machine` | fixed: waits for the final ACK, otherwise reports "in progress" | `integration/test_pitfalls.py` |
| IP-02 | medium | A mode change was counted as successful on the ACK alone | Codex pitfall `vehicle_specific_modes_and_ack` | fixed: waits until the mode changes in HEARTBEAT (verified in SITL) | same |
| IP-03 | medium | A mission with terrain altitude (frame 10) was accepted when the vehicle had no terrain data and no distance sensor | Codex pitfall `terrain_data_availability_and_rtl` | fixed: 422 | same |
| IP-04 | low | 4.7 renames were missing from the translation table: `SYSID_THISMAV`, `RTL_ALT(_FINAL)` cm→m, `WPNAV_SPEED`→`WP_SPD`, `SRn_*`→`MAV(n+1)_*`. Old names added by the user were written to parameters that do not exist in 4.7 | Codex pitfall | fixed: the table matches the metadata and translates both ways | same |
| IP-05 | low | The ACK time depended on the system clock | Codex pitfall `timesync_clock_domains` | fixed: monotonic clock | same |
| SG-01 | high | There was no MAVLink signing: an unsigned packet sent from the local network with the same sysid (e.g. a fake `PARAM_VALUE`) poisoned the cache (RT-06, `udp_injection`, `link_replay`) | red team + catalog | fixed: MAVLink2 signing on/off (`SETUP_SIGNING` to the vehicle), unsigned and wrongly signed packets rejected, replays rejected, key in `~/.config/gcs-configurator` (0600), rollback if the vehicle does not accept the key, mismatch warnings. Proven in SITL: the fake packet gets in without signing and is rejected with it | `security/test_signing.py`, `test_simulator_sitl.py` |
| B-01 | low | Errors are silently swallowed in 3 places in `vehicle.py` (`except: pass`) | Bandit | deliberate (so the link loop does not stop), being watched | — |
| SG-02 | high | One forged packet, sent without the key but with a timestamp in the future, made signing refuse every later packet of the real vehicle: pymavlink stores the timestamp before it checks the signature | failing test on Windows, then proven with a forged packet | fixed: the signature is checked first | `features/test_signing_cases.py::test_forged_packet_does_not_block_the_vehicle` |
| CL-01 | medium | Two clients could command the vehicle at the same time; the last writer won | catalog `client_race` | fixed: control lock, one browser holds control and it expires 10 s after that browser is gone; others are refused or watch read-only | `features/test_operator_cases.py` |
| CL-02 | medium | A UDP flood slowed the read loop | catalog `link_flood` | fixed: listeners accept only this computer, the first autopilot address is locked, 2000 messages/s budget that drops telemetry first and keeps heartbeats, answers and warnings | `features/test_link_cases.py` |
| FL-01 | medium | After "Reboot" the vehicle forgot the telemetry requests and the display could freeze on old values | flights in the in-app simulator | fixed: requested again when the vehicle clock restarts or the stream stops for 3 s | `test_flight_streams.py` |
| FL-02 | medium | A takeoff command within 2 s of arming was acknowledged but the copter stayed on the ground with the motors idling | flights in the in-app simulator | fixed: the command waits for ArduCopter's arming delay | same |

## Known limits
- The protections of the link can be switched off one by one in *Settings > Security*. All are on by default.
- A flood from an address that is allowed (e.g. after "local only" is switched off) still costs processor time.

## Attacks that were defended correctly
These attacks were tried and defended correctly:
- CSRF: no header, foreign/null Origin, text/plain and form bodies.
- DNS rebinding and Host variants: upper case, trailing dot, IPv6.
- LAN access requires a token; X-Forwarded-* headers are not trusted.
- Leaving the folder through a build name (path traversal).
- NaN/Inf values.
- Magic numbers for forced disarm/reboot.
- Reboot and calibration while ARMED.
- Mission validation.
- A heartbeat from an autopilot with another sysid changes neither the target nor the cache.
- Vehicle texts are shown escaped in the UI.
- No CORS permission is given.

## Running
```bash
.venv/bin/python -m pytest -q                      # everything (except SITL)
GCS_SITL=1 .venv/bin/python -m pytest -q tests/test_simulator_sitl.py   # real flights: parameters, signing, failsafe
```
