# Task: catalogue Mission Planner's Flight Data and Flight Plan screens

Mission Planner is the Windows ground control station for ArduPilot. Using web search
(ardupilot.org/planner docs, ArduPilot wiki, ArduPilot forum, YouTube video descriptions if needed),
list every user-facing feature of its two main screens:

1. **FLIGHT DATA**: HUD details, the tabbed panel below the HUD (Quick, Actions, Messages, Pre Flight,
   Gauges, Status, Servo/Relay, Scripts, Telemetry Logs, DataFlash Logs, Payload control, etc.),
   map features (right-click menu items such as Fly To Here, Fly To Here Alt, Point Camera Here,
   measure distance, set home, etc.), map overlays (track, ADSB, geofence display), status bar,
   tuning graph, telemetry log playback.
2. **FLIGHT PLAN**: waypoint grid columns and actions, right-click menu (insert WP, spline,
   loiter variants, jump, RTL, land, takeoff, draw polygon, survey/grid, auto WP, geofence,
   rally points, clear mission, measure, prefetch/terrain), home location box, default alt /
   verify height / alt warning, Read/Write/Load/Save, terrain/elevation graph, KML overlay,
   map provider choice, waypoint radius / loiter radius fields.

Write the result to `mp_features.yaml` following FORMAT.md exactly.
Focus on what an operator does with each feature; keep `what` short.
When done, validate with: `python3 -c "import yaml;d=yaml.safe_load(open('mp_features.yaml'));print(len(d))"`
