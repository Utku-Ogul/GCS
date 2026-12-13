# Golden case format (YAML)

```yaml
cases:
  - id: holybro_x500v2_pixhawk6c        # unique, lowercase_underscore
    title: "Holybro X500 V2 + Pixhawk 6C, 4S, M10 GPS, ELRS"
    firmware: "4.6"                    # ArduCopter major.minor the expected params are written for (4.5, 4.6 or 4.7)
    vehicle_class: "10in_quad"         # free text size/role class
    sources: [urls]                    # where the build itself comes from (product page, wiki build log …)
    parts:                             # PHYSICAL description, plain language + numbers; no ArduPilot param names here
      frame: {layout: quad_x | quad_plus | quad_h | hexa_x | hexa_plus | octa_x | octa_plus | x8_coax | y6 | tri | custom,
              motor_order: ardupilot | betaflight | dji | custom, wheelbase_mm: 500, auw_g: 1900,
              custom_motors: [{angle_deg: 45, dist_mm: 250, rotation: ccw|cw}]   # only for custom}
      flight_controller: {model: "Pixhawk 6C", ports: {TELEM1: 1, TELEM2: 2, GPS1: 3, GPS2: 4}, can_ports: 2, has_iomcu: true}
      esc: {model: "...", protocol: pwm|oneshot125|dshot150|dshot300|dshot600|dronecan, firmware: blheli_s|bluejay|blheli32|am32|other,
            bidirectional_dshot: false, serial_telemetry: false, telemetry_port: null, current_a: 20, max_cells: 4}
      motor: {model: "...", kv: 920, poles: 14, stator: "2216", max_current_a: 21}
      propeller: {model: "...", diameter_in: 10, pitch_in: 4.5, blades: 2}
      battery: [{chemistry: lipo|liion|lihv, cells: 4, capacity_mah: 5000, c_rating: 25}]
      power_module: [{type: analog|i2c_ina|dronecan|esc_telemetry, model: "PM02", voltage_pin: 8, current_pin: 4,
                      volt_mult: 18.0, amp_per_volt: 36.36, amp_offset: 0, max_cells: 6}]
      gps: [{model: "...", interface: uart|dronecan, port: GPS1, protocol: ublox|nmea|auto|dronecan,
             role: single|moving_base|moving_rover, has_compass: true, antenna_pos_m: [x, y, z]}]
      rc_receiver: {model: "...", protocol: crsf|elrs|sbus|ppm|fport|dsm|ghst|srxl2, port: TELEM2 | RCIN}
      telemetry: [{model: "...", type: sik|wifi|elrs_mavlink|ethernet, port: TELEM1, baud: 57600}]
      companion: {model: "...", port: TELEM2, baud: 921600, protocol: mavlink2|dds}
      rangefinder: [{model: "...", interface: uart|i2c|dronecan, port: null, min_m: 0.2, max_m: 12, orientation: down}]
      optical_flow: {model: "...", interface: uart|i2c|dronecan, port: null}
      # omit categories the vehicle does not have
    expected_params:                   # ONLY params you can justify from docs; parameter names valid for `firmware`
      FRAME_CLASS: {value: 1, why: "Quad", source: "https://ardupilot.org/copter/docs/frame-type-configuration.html"}
      MOT_PWM_TYPE: {value: 6, why: "DShot300", source: "..."}
      BATT_CAPACITY: {value: 5000, why: "battery capacity", source: "..."}
      # numeric ranges allowed when docs give a guideline not an exact value:
      INS_GYRO_FILTER: {min: 40, max: 80, why: "...", source: "..."}
      # bitmask params: give the bits that MUST be set
      SERVO_BLH_MASK: {bits_set: [0, 1, 2, 3], why: "...", source: "..."}
    must_not_be:                       # optional: params that must NOT take a value (e.g. SERIAL3_PROTOCOL: 23 when GPS on SERIAL3)
      SERIAL3_PROTOCOL: {value: 23, why: "..."}
    notes: "free text: assumptions, ambiguities"
```

Rules
- Every expected value must come from ArduPilot documentation (ardupilot.org wiki, parameter reference
  ardupilot.org/copter/docs/parameters.html, AP source on GitHub) or the manufacturer's ArduPilot setup page.
  Cite the URL. Do not guess; if unsure, use a range or omit the param.
- Only include params that are **determined by the hardware** (frame, ESC protocol, serial port protocols,
  battery monitor, GPS types, RC protocol, rangefinder type, notch/initial-tune formulas, failsafe voltages).
- Parameter names must match the stated firmware version (e.g. GPS_TYPE vs GPS1_TYPE in 4.6+).
