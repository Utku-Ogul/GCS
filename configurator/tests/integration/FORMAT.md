# Integration pitfall format (YAML)

A "pitfall" is a place where a third-party ground control station (GCS) or parameter tool commonly ASSUMES
something about ArduPilot Copter that is not true, so a safety feature silently does not work.
Example: a GCS stops its heartbeat to trigger the vehicle's GCS failsafe, but the vehicle only tracks heartbeats
from the system id in SYSID_MYGCS (4.7: MAV_GCS_SYSID), so the failsafe never fires.

```yaml
pitfalls:
  - id: gcs_failsafe_tracks_only_mygcs_sysid      # unique lowercase_underscore
    title: "GCS failsafe only follows heartbeats from SYSID_MYGCS"
    area: heartbeat | sysid_compid | failsafe | parameters | units_renames | mission_protocol | commands_ack |
          modes | arming | streams_telemetry | rc_override | guided | fence | battery | sensors_can | reboot | signing | other
    severity: catastrophic | hazardous | major | minor
    firmware: ["4.5", "4.6", "4.7"]                # versions the behaviour applies to
    wrong_assumption: "Any GCS heartbeat counts; stopping ours triggers the failsafe"
    actual_behaviour: "Only HEARTBEATs whose sysid == SYSID_MYGCS update the GCS-last-seen time; ..."
    consequence: "Closing the GCS leaves the vehicle flying with no failsafe"
    detect:                                       # machine-checkable conditions a GCS/tool should verify
      - {kind: param_equals_gcs_sysid, param: SYSID_MYGCS, renamed_in: {"4.7": MAV_GCS_SYSID}}
      # kinds: param_equals_gcs_sysid | param_value {param, value|min|max} | param_nonzero {param} |
      #        param_renamed {old, new, version, factor} | message_field {message, field, rule} | behaviour {text}
    test_idea: "Generic test any GCS can run (unit, SITL or HIL) to prove it handles this"
    sitl:                                         # optional SITL recipe
      steps: ["param set FS_GCS_ENABLE 1", "..."]
    sources: ["https://ardupilot.org/...", "https://github.com/ArduPilot/ardupilot/blob/.../file.cpp#Lnn"]
    notes: "version differences, ambiguity"
```
Rules: every pitfall needs at least one ardupilot.org or ArduPilot GitHub source; prefer source-code lines for
behaviour claims. Do not invent parameters: verify names exist for the stated firmware.
