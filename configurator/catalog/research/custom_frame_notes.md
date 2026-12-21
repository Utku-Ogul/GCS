# Custom (non-standard) frames — ArduCopter 4.7 notes

Source: local ArduPilot tree, tag `Copter-4.7.3` (`external/ardupilot`, commit d9c5097c).
Line numbers refer to this tag. On GitHub:
`https://github.com/ArduPilot/ardupilot/blob/Copter-4.7.3/<file>#L<line>`.

## 0. FRAME_CLASS values (the relevant ones)

`ArduCopter/Parameters.cpp:683`:
`... 14:Deca, 15:Scripting Matrix, 16:6DoF Scripting, 17:Dynamic Scripting Matrix`
(enum: `libraries/AP_Motors/AP_Motors_Class.h:70-72`).

- 15 → an `AP_MotorsMatrix` object is created (`ArduCopter/system.cpp:374`), but
  `AP_MotorsMatrix::init(frame_class, frame_type)` sets up no motors; Lua must call its own `init`
  (`AP_MotorsMatrix.cpp:29-32`: "if Scripting frame class, do nothing scripting must call its own dedicated init function").
- 17 → `AP_MotorsMatrix_Scripting_Dynamic` (`ArduCopter/system.cpp:404-408`).
- FRAME_TYPE is not used with 15 and 17.

## 1. From angle to roll/pitch factor (AP_MotorsMatrix's own formula)

`libraries/AP_Motors/AP_MotorsMatrix.cpp:537-544`:

```cpp
void AP_MotorsMatrix::add_motor(int8_t motor_num, float roll_factor_in_degrees, float pitch_factor_in_degrees, float yaw_factor, uint8_t testing_order)
{
    add_motor_raw(
        motor_num,
        cosf(radians(roll_factor_in_degrees + 90)),   // line 541
        cosf(radians(pitch_factor_in_degrees)),       // line 542
        yaw_factor,
        testing_order);
}
```

The single-angle version (`AP_MotorsMatrix.cpp:531-534`) uses the same angle for roll and pitch.
Angle: 0° = nose, **clockwise positive** (right = +90°, tail = ±180°, left = -90°).
So: `roll = cos(angle+90°) = -sin(angle)`, `pitch = cos(angle)`.

The Lua examples copy the same formula:
`libraries/AP_Scripting/examples/MotorMatrix_fault_tolerant_hex.lua:18-24` and
`MotorMatrix_hexadeca_octa.lua:25-31`:
`MotorsMatrix:add_motor_raw(motor_num, math.cos(math.rad(angle_degrees + 90)), math.cos(math.rad(angle_degrees)), yaw_factor, testing_order)`.

## 2. Sign conventions (verified)

| Position | angle | roll_factor | pitch_factor |
|---|---|---|---|
| Front right | 45° | cos(135°) = **-0.707** (negative) | cos(45°) = **+0.707** (positive) |
| Rear right | 135° | -0.707 | -0.707 |
| Rear left | -135° | +0.707 | -0.707 |
| Front left | -45° | +0.707 | +0.707 |
| Right (plus) | 90° | -1 | 0 |
| Front (plus) | 0° | 0 | +1 |

- **Motor on the right → negative roll**, left → positive roll.
- **Motor at the front → positive pitch**, rear → negative pitch.
- **Yaw**: `AP_MotorsMatrix.h:10-11`:
  `#define AP_MOTORS_MATRIX_YAW_FACTOR_CW -1`, `#define AP_MOTORS_MATRIX_YAW_FACTOR_CCW 1`.
  So a **CCW (counter-clockwise) propeller → yaw +1, a CW propeller → yaw -1.**
- Cross-check (standard Quad X, `AP_MotorsMatrix.cpp:592-602`):
  M1 `{45, CCW, 1}`, M2 `{-135, CCW, 3}`, M3 `{-45, CW, 4}`, M4 `{135, CW, 2}` →
  M1 front right CCW: roll -0.707, pitch +0.707, yaw +1.
- Cross-check (Plus example, `examples/MotorMatrix_setup.lua:4-7`):
  `add_motor_raw(0,-1, 0, 1, 2)` → M1 right, CCW; `add_motor_raw(1, 1, 0, 1, 4)` → M2 left, CCW;
  `add_motor_raw(2, 0, 1,-1, 1)` → M3 front, CW; `add_motor_raw(3, 0,-1,-1, 3)` → M4 rear, CW.
  This equals the C++ Plus definition (`{90, CCW, 2}` …).

## 3. Normalisation

`AP_MotorsMatrix::normalise_rpy_factors()` — `AP_MotorsMatrix.cpp:1353-1385`:
for each axis the largest |factor| of the enabled motors is found, then
`_roll_factor[i] = 0.5f * _roll_factor[i] / roll_fac;` (same for pitch, yaw) → every axis is **[-0.5, +0.5]**.
Throttle: `MAX(0, thr / max_thr)` → largest 1, never negative.
This function runs when Lua's `MotorsMatrix:init(n)` succeeds (`AP_MotorsMatrix.cpp:88`).
Result: the absolute scale does not matter, **only the ratios** do. For a frame with arms of different length,
multiplying the roll/pitch factor by the arm length (`roll = -sin(a)*d`, `pitch = cos(a)*d`) keeps the ratios
(ArduPilot's `add_motor` does not do this — it assumes equal arms, see the comment on line 530; the multiplication is
an approach derived by our tool).

## 4. FRAME_CLASS = 15 (Scripting Matrix) — Lua API

`libraries/AP_Scripting/docs/docs.lua:2114-2133`:

```lua
MotorsMatrix:add_motor_raw(motor_num, roll_factor, pitch_factor, yaw_factor, testing_order)  -- 2128
MotorsMatrix:init(expected_num_motors) -> boolean                                          -- 2133
MotorsMatrix:set_throttle_factor(motor_num, throttle_factor) -> boolean                    -- 2120
```

- `motor_num`: **0-based** (0 = Motor1 = SERVOn_FUNCTION 33). Upper limit `AP_MOTORS_MAX_NUM_MOTORS`
  (`AP_Motors_config.h:7-11`: 32, or 12 if the board has few channels).
- `testing_order`: **1-based**, the motor test order (Mission Planner Motor Test order A, B, C…).
- C++ signature: `add_motor_raw(int8_t motor_num, float roll_fac, float pitch_fac, float yaw_fac, uint8_t testing_order, float throttle_factor)` (`AP_MotorsMatrix.cpp:503`); throttle is not passed from Lua, the default is 1 — for different thrust use `set_throttle_factor` (`AP_MotorsMatrix.cpp:96`, only works in class 15).
- `add_motor_raw` after `init` is ignored (`AP_MotorsMatrix.cpp:505-508`).
- `init(n)`: `false` if the number of enabled motors is not n (`AP_MotorsMatrix.cpp:43-58`) → use it with `assert(...)`.
- Optional: `motors:set_frame_string("name")` (last line of the examples).

Example (Quad X, front right M1 CCW):

```lua
MotorsMatrix:add_motor_raw(0, -0.7071,  0.7071,  1, 1) -- front right CCW
MotorsMatrix:add_motor_raw(1,  0.7071, -0.7071,  1, 3) -- rear left   CCW
MotorsMatrix:add_motor_raw(2,  0.7071,  0.7071, -1, 4) -- front left  CW
MotorsMatrix:add_motor_raw(3, -0.7071, -0.7071, -1, 2) -- rear right  CW
assert(MotorsMatrix:init(4), "Failed to init MotorsMatrix")
motors:set_frame_string("GCS custom frame")
```

Required settings:
- `SCR_ENABLE=1` (`AP_Scripting.cpp:66-72`, RebootRequired). Then **reboot**.
- `FRAME_CLASS=15` (needs a reboot; the motor class is chosen at boot — `allocate_motors` in `system.cpp`).
- `SCR_HEAP_SIZE`: the default is 200 KB / 100 KB / 43 KB depending on the board (`AP_Scripting.cpp:42-50`). The default
  is usually enough for this small script; raise it if you see "out of memory" (RebootRequired, lines 82-89).
- File location: **`APM/scripts/`** on the SD card (`lua_common_defs.h:8`: `#define SCRIPTING_DIRECTORY "/APM/scripts"`; `./scripts` on SITL/Linux). The file needs the `.lua` extension; it can also be uploaded with MAVFTP.
- **Reboot** after uploading the script; it runs once at boot.
- If the script is missing or init fails, no motors are set up and the pre-arm check blocks arming.

## 5. FRAME_CLASS = 17 (Dynamic Scripting Matrix)

For vehicles whose geometry changes in flight (folding arms, tilt etc.). `docs.lua:1976-1990`, example
`examples/Motor_mixer_dynamic_setup.lua`:

```lua
Motors_dynamic:add_motor(motor_num, testing_order)        -- 0-based / 1-based
local f = motor_factor_table()
f:roll(i, v); f:pitch(i, v); f:yaw(i, v); f:throttle(i, v)
Motors_dynamic:load_factors(f)                             -- required BEFORE init
assert(Motors_dynamic:init(n))
Motors_dynamic:load_factors(f)                             -- can be loaded again in flight
```

- There is **no normalisation** here: `load_factors` copies the table directly
  (`AP_MotorsMatrix_Scripting_Dynamic.cpp:45-53`). The example uses ±0.5 roll/pitch/yaw and throttle 1 —
  scale to [-0.5, 0.5] yourself. The sign convention equals class 15 (example: M1 right → roll -0.5, yaw +0.5 CCW).
- For a static custom frame class 15 is enough and simpler; use 17 only if the factors change in flight.

## 6. Remapping motor outputs (SERVOn_FUNCTION)

`libraries/SRV_Channel/SRV_Channel.h`:
- 82-89: `k_motor1 = 33` … `k_motor8 = 40`
- 126-129: `k_motor9 = 82`, `k_motor10 = 83`, `k_motor11 = 84`, `k_motor12 = 85`
- 192-211: `k_motor13 = 160` … `k_motor32 = 179`

Motor N (1-based) = Lua `motor_num` N-1. If the physical output order differs, map it with `SERVOx_FUNCTION`
instead of moving wires (e.g. if the motors start at AUX1 on a Cube: `SERVO9_FUNCTION=33`,
`SERVO10_FUNCTION=34`… and `SERVO1..4_FUNCTION=0`). A reboot is recommended (for DShot/output groups).

## 7. Reversing the direction of rotation (DShot / BLHeli)

`SERVO_BLH_RVMASK` — `libraries/AP_BLHeli/AP_BLHeli.cpp:153-159`:
"Mask of channels which are reversed" — bit 0 = output channel 1 … (RebootRequired).
Value = sum of the bits of the **output channels** (not motor numbers) to reverse,
e.g. outputs 2 and 4 → 2 + 8 = 10. Together with `SERVO_BLH_3DMASK` the "forward" direction changes
(line 137). This does not work with PWM ESCs; swap two of the motor wires.
The sign of the yaw factor must follow the **actual rotation of the propeller**; if a motor was reversed
the propeller type (CW/CCW) must match too.
