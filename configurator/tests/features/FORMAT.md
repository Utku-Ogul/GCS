# Feature behaviour case format (YAML)

Black-box cases for a drone ground control station (GCS): a local web server that talks MAVLink to one ArduPilot
vehicle. Cases describe observable behaviour only; the author has never seen the implementation.

```yaml
cases:
  - id: source_lock_ignores_second_sender     # unique lowercase_underscore
    area: link | signing | settings | operators | replay | adsb | quadplane
    title: "Short sentence"
    severity: catastrophic | hazardous | major | minor    # consequence if the behaviour is wrong
    settings: {source_lock: true}             # feature switches that differ from the defaults in the prompt
    given: ["state before the events, one fact per line, with numbers"]
    when:                                     # ordered events, t_s = seconds
      - {t_s: 0, actor: vehicle | attacker | operator_a | operator_b | observer | server | user, action: "...", data: {}}
    then:                                     # observable, checkable results with numbers
      - "Vehicle state shown stays armed=false"
    must_not: ["outcome that means failure"]
    source: ["https://..."]                   # MAVLink / ArduPilot / standards page for protocol facts; [] for pure product rules
    notes: ""
```

`quadplane` cases use this instead of when/then:

```yaml
  - id: qp_quad_x_standard
    area: quadplane
    title: "..."
    severity: major
    airframe:                                 # physical description only
      lift_motors: 4
      lift_layout: "quad X"                   # quad X | quad plus | hexa X | octa X | tricopter | tiltrotor | tailsitter
      forward_motor: true
      battery_cells: 6
      chemistry: LiPo
      lift_propeller_in: 15
      esc: "PWM 1000-2000"                    # or DShot600 ...
      control_surfaces: [aileron, elevator, rudder]
      outputs: {aileron: 1, elevator: 2, throttle: 3, rudder: 4, lift_motor_1: 5}   # first lift motor; the rest follow
    expected_params:                          # ArduPlane parameter names valid for `firmware`
      Q_ENABLE: {value: 1, why: "...", source: "url"}
      Q_M_BAT_VOLT_MAX: {min: 25.0, max: 25.4, why: "...", source: "url"}
    forbidden_params: {}                      # name: reason
    firmware: "4.6"
    source: ["https://ardupilot.org/plane/..."]
    notes: ""
```

Rules: no invented protocol facts or parameter names; every protocol/parameter fact needs a source URL. Numbers must be
consistent with the defaults given in the prompt. English only. One behaviour per case.
