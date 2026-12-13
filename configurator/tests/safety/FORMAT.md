# Safety / security scenario format (YAML)

```yaml
scenarios:
  - id: rc_loss_in_loiter                  # unique lowercase_underscore
    title: "RC link lost while hovering in Loiter"
    kind: single | combined | gcs | security
    severity: catastrophic | hazardous | major | minor     # consequence if mishandled
    likelihood: frequent | probable | occasional | remote
    firmware: "4.6"                        # ArduCopter version the expectations are written for
    preconditions:                         # vehicle state before the events
      mode: LOITER                          # flight mode
      armed: true
      altitude_m: 20
      distance_from_home_m: 50
      gps: 3d_fix | rtk | none
      battery_pct: 80
      rc: present | absent
      gcs_link: present | absent
    config:                                # vehicle parameters the expectation ASSUMES (the "safe" configuration)
      FS_THR_ENABLE: {value: 1, why: "...", source: "url"}
      FS_THR_VALUE: {min: 910, max: 975, why: "...", source: "url"}
    events:                                # in order; t_s = seconds after start
      - {t_s: 0, event: rc_loss, detail: "receiver outputs no pulses / failsafe throttle"}
      - {t_s: 10, event: gps_loss}
    # allowed event names: rc_loss, rc_restore, gcs_link_loss, gcs_link_restore, battery_low, battery_critical,
    #   battery_cell_failure, gps_loss, gps_glitch, gps_restore, compass_interference, ekf_variance_high,
    #   motor_failure, vibration_high, fence_breach_alt, fence_breach_radius, terrain_conflict, wind_gust,
    #   payload_change, fc_reboot, operator_command (detail says which), mavlink_spoof, network_exposure, other
    expected:                              # what MUST happen (vehicle behaviour per ArduPilot docs)
      vehicle:
        - {within_s: 2, mode: RTL, note: "...", source: "url"}       # or mode: LAND / SMART_RTL / ...
        - {action: disarm_on_land}
      gcs:                                 # what a well-designed ground station MUST do / show / refuse
        - "Show a red RC failsafe alert with time since loss"
        - "Refuse 'write parameters' while armed without explicit confirmation"
    must_not:                              # outcomes that indicate failure
      - "Vehicle keeps loitering indefinitely"
    sitl:                                  # how to reproduce in ArduPilot SITL (SIM_* params / MAVLink commands)
      steps:
        - "param set SIM_RC_FAIL 1"         # use real SIM_ param names valid for the firmware, cite source
      source: "url"
    notes: "assumptions, failsafe priority reasoning, ambiguous docs"
```

Rules
- Base vehicle expectations ONLY on ArduPilot documentation (ardupilot.org copter failsafe pages, parameter
  reference, SITL docs, ArduPilot source on GitHub) and cite URLs. If behaviour depends on a parameter option,
  put that parameter in `config` and state the assumed value.
- `gcs` expectations are generic requirements for any ground control station (not tied to a product).
