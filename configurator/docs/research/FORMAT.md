# Output format: mp_features.yaml

A YAML list. One entry per user-facing feature of Mission Planner (ArduPilot ground station).

```yaml
- id: short_snake_case_id
  screen: flight_data | flight_plan
  area: e.g. "map", "HUD", "Actions tab", "Quick tab", "Gauges", "Messages", "waypoint grid",
        "right-click menu", "toolbar", "geofence", "rally", "survey", "status bar", "tlog/playback"
  name: short human name
  what: one or two sentences — what the user sees and does with it
  vehicle_effect: what is sent to / changed on the vehicle (MAVLink command or "none, display only")
  importance: core | common | niche     # core = most operators use it every flight
  source: URL where this is documented
```

Rules:
- Every entry needs a working source URL (ardupilot.org Mission Planner docs preferred).
- No duplicates. 60–120 entries total, both screens covered.
- Plain YAML that parses with Python `yaml.safe_load`.
