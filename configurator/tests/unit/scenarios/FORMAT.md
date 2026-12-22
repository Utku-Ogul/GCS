# Ground station failure cases (YAML)

Each case is one situation in which a ground control station (GCS) talking to an ArduPilot vehicle over MAVLink can
endanger the vehicle because of a defect or missing check **in the GCS itself**.

```yaml
cases:
  - id: param_float_rounding                  # unique lowercase_underscore
    title: "..."
    area: command | mission | fence_rally | parameter | telemetry | link | logs | ui | failsafe | time | concurrency
    vehicle: copter | plane | quadplane | any
    situation: "vehicle state and what the operator or link does"
    input: {}                                 # concrete MAVLink messages / field values / file content / timing
    expected: "what a correct GCS does, observable from outside (message sent, not sent, warning, value shown)"
    must_not: "the dangerous outcome"
    consequence: "what can happen to the aircraft"
    severity: catastrophic | hazardous | major | minor
    source: "https://..."                     # mandatory: specification, ArduPilot docs, or a real bug report
    evidence: documented | bug_report | derived
```

One sentence per text field. No case without a source that was actually opened. Give exact numbers in `input`.
