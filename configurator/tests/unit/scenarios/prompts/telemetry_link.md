Research, on the internet only, how defects inside a ground control station (GCS) can cause an ArduPilot vehicle
(ArduCopter, ArduPlane, QuadPlane; firmware 4.5-4.7) to crash or fly away. Your area: telemetry decoding (unknown/sentinel
values, units, wrap-around, scaling), stale data shown as live, battery, GPS and EKF status, heartbeats and GCS failsafe,
several vehicles/components/ground stations on one link, packet loss and reconnection, vehicle reboot, clock jumps, MAVLink 2
signing, DataFlash log download, the user interface. Use the MAVLink specification, the ArduPilot documentation, and real bug
reports of QGroundControl, Mission Planner, MAVProxy, pymavlink and ArduPilot.
Write 25 different cases to telemetry_link.yaml, exactly in the format of FORMAT.md. Check at the end that the YAML parses
and that ids are unique.
