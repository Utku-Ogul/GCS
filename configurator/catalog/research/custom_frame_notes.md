# Özel (standart dışı) gövdeler — ArduCopter 4.7 notları

Kaynak: yerel ArduPilot ağacı, etiket `Copter-4.7.3` (`external/ardupilot`, commit d9c5097c).
Satır numaraları bu etikete göredir. GitHub karşılığı:
`https://github.com/ArduPilot/ardupilot/blob/Copter-4.7.3/<dosya>#L<satır>`.

## 0. FRAME_CLASS değerleri (ilgili olanlar)

`ArduCopter/Parameters.cpp:683`:
`... 14:Deca, 15:Scripting Matrix, 16:6DoF Scripting, 17:Dynamic Scripting Matrix`
(enum: `libraries/AP_Motors/AP_Motors_Class.h:70-72`).

- 15 → `AP_MotorsMatrix` nesnesi oluşturulur (`ArduCopter/system.cpp:374`) ama
  `AP_MotorsMatrix::init(frame_class, frame_type)` motor kurmaz; Lua kendi `init`'ini çağırmalıdır
  (`AP_MotorsMatrix.cpp:29-32`: "if Scripting frame class, do nothing scripting must call its own dedicated init function").
- 17 → `AP_MotorsMatrix_Scripting_Dynamic` (`ArduCopter/system.cpp:404-408`).
- FRAME_TYPE 15 ve 17'de kullanılmaz.

## 1. Açıdan roll/pitch katsayısına (AP_MotorsMatrix'in kendi formülü)

`libraries/AP_Motors/AP_MotorsMatrix.cpp:537-544`:

```cpp
void AP_MotorsMatrix::add_motor(int8_t motor_num, float roll_factor_in_degrees, float pitch_factor_in_degrees, float yaw_factor, uint8_t testing_order)
{
    add_motor_raw(
        motor_num,
        cosf(radians(roll_factor_in_degrees + 90)),   // satır 541
        cosf(radians(pitch_factor_in_degrees)),       // satır 542
        yaw_factor,
        testing_order);
}
```

Tek açılı sürüm (`AP_MotorsMatrix.cpp:531-534`) roll ve pitch açısını aynı alır.
Açı: 0° = burun, **saat yönünde pozitif** (sağ = +90°, kuyruk = ±180°, sol = -90°).
Dolayısıyla: `roll = cos(açı+90°) = -sin(açı)`, `pitch = cos(açı)`.

Lua örnekleri aynı formülü kopyalar:
`libraries/AP_Scripting/examples/MotorMatrix_fault_tolerant_hex.lua:18-24` ve
`MotorMatrix_hexadeca_octa.lua:25-31`:
`MotorsMatrix:add_motor_raw(motor_num, math.cos(math.rad(angle_degrees + 90)), math.cos(math.rad(angle_degrees)), yaw_factor, testing_order)`.

## 2. İşaret kuralları (doğrulandı)

| Konum | açı | roll_factor | pitch_factor |
|---|---|---|---|
| Ön-sağ | 45° | cos(135°) = **-0.707** (negatif) | cos(45°) = **+0.707** (pozitif) |
| Arka-sağ | 135° | -0.707 | -0.707 |
| Arka-sol | -135° | +0.707 | -0.707 |
| Ön-sol | -45° | +0.707 | +0.707 |
| Sağ (plus) | 90° | -1 | 0 |
| Ön (plus) | 0° | 0 | +1 |

- **Sağ taraftaki motor → negatif roll**, sol → pozitif roll.
- **Öndeki motor → pozitif pitch**, arka → negatif pitch.
- **Yaw**: `AP_MotorsMatrix.h:10-11`:
  `#define AP_MOTORS_MATRIX_YAW_FACTOR_CW -1`, `#define AP_MOTORS_MATRIX_YAW_FACTOR_CCW 1`.
  Yani **CCW (saat yönü tersine dönen) pervane → yaw +1, CW pervane → yaw -1.**
- Çapraz kontrol (standart Quad X, `AP_MotorsMatrix.cpp:592-602`):
  M1 `{45, CCW, 1}`, M2 `{-135, CCW, 3}`, M3 `{-45, CW, 4}`, M4 `{135, CW, 2}` →
  M1 ön-sağ CCW: roll -0.707, pitch +0.707, yaw +1.
- Çapraz kontrol (Plus örneği, `examples/MotorMatrix_setup.lua:4-7`):
  `add_motor_raw(0,-1, 0, 1, 2)` → M1 sağ, CCW; `add_motor_raw(1, 1, 0, 1, 4)` → M2 sol, CCW;
  `add_motor_raw(2, 0, 1,-1, 1)` → M3 ön, CW; `add_motor_raw(3, 0,-1,-1, 3)` → M4 arka, CW.
  Bu, C++ Plus tanımıyla (`{90, CCW, 2}` …) aynıdır.

## 3. Normalizasyon

`AP_MotorsMatrix::normalise_rpy_factors()` — `AP_MotorsMatrix.cpp:1353-1385`:
her eksende etkin motorların en büyük |katsayı|'sı bulunur, sonra
`_roll_factor[i] = 0.5f * _roll_factor[i] / roll_fac;` (pitch, yaw aynı) → her eksen **[-0.5, +0.5]**.
Throttle: `MAX(0, thr / max_thr)` → en büyük 1, negatif yok.
Lua `MotorsMatrix:init(n)` başarılı olunca bu fonksiyon çağrılır (`AP_MotorsMatrix.cpp:88`).
Sonuç: mutlak ölçek önemsizdir, **yalnız oranlar** önemlidir. Kolları farklı uzunlukta gövdede
roll/pitch katsayısını kol uzunluğuyla çarpmak (`roll = -sin(a)*d`, `pitch = cos(a)*d`) oranları korur
(bu, ArduPilot'un `add_motor`'unda yoktur — o eşit kol varsayar, satır 530 yorumu; bu çarpım bizim
aracın türettiği yaklaşımdır).

## 4. FRAME_CLASS = 15 (Scripting Matrix) — Lua API

`libraries/AP_Scripting/docs/docs.lua:2114-2133`:

```lua
MotorsMatrix:add_motor_raw(motor_num, roll_factor, pitch_factor, yaw_factor, testing_order)  -- 2128
MotorsMatrix:init(expected_num_motors) -> boolean                                          -- 2133
MotorsMatrix:set_throttle_factor(motor_num, throttle_factor) -> boolean                    -- 2120
```

- `motor_num`: **0 tabanlı** (0 = Motor1 = SERVOn_FUNCTION 33). Üst sınır `AP_MOTORS_MAX_NUM_MOTORS`
  (`AP_Motors_config.h:7-11`: 32 veya kartta az kanal varsa 12).
- `testing_order`: **1 tabanlı**, motor testi sırası (Mission Planner Motor Test A,B,C… sırası).
- C++ imzası: `add_motor_raw(int8_t motor_num, float roll_fac, float pitch_fac, float yaw_fac, uint8_t testing_order, float throttle_factor)` (`AP_MotorsMatrix.cpp:503`); Lua'dan throttle verilmez, varsayılan 1 — farklı thrust için `set_throttle_factor` (`AP_MotorsMatrix.cpp:96`, yalnız sınıf 15'te çalışır).
- `init` sonrası `add_motor_raw` yok sayılır (`AP_MotorsMatrix.cpp:505-508`).
- `init(n)`: etkin motor sayısı n'ye eşit değilse `false` (`AP_MotorsMatrix.cpp:43-58`) → `assert(...)` ile kullan.
- İsteğe bağlı: `motors:set_frame_string("ad")` (örneklerin son satırı).

Örnek (Quad X, ön-sağ M1 CCW):

```lua
MotorsMatrix:add_motor_raw(0, -0.7071,  0.7071,  1, 1) -- ön-sağ  CCW
MotorsMatrix:add_motor_raw(1,  0.7071, -0.7071,  1, 3) -- arka-sol CCW
MotorsMatrix:add_motor_raw(2,  0.7071,  0.7071, -1, 4) -- ön-sol  CW
MotorsMatrix:add_motor_raw(3, -0.7071, -0.7071, -1, 2) -- arka-sağ CW
assert(MotorsMatrix:init(4), "Failed to init MotorsMatrix")
motors:set_frame_string("GCS ozel govde")
```

Gerekli ayarlar:
- `SCR_ENABLE=1` (`AP_Scripting.cpp:66-72`, RebootRequired). Ardından **yeniden başlat**.
- `FRAME_CLASS=15` (yeniden başlatma gerekir; motor sınıfı açılışta seçilir — `system.cpp` `allocate_motors`).
- `SCR_HEAP_SIZE`: varsayılan karta göre 200 KB / 100 KB / 43 KB (`AP_Scripting.cpp:42-50`). Bu küçük
  betik için genelde varsayılan yeter; "out of memory" görülürse artır (RebootRequired, satır 82-89).
- Dosya yeri: SD kartta **`APM/scripts/`** (`lua_common_defs.h:8`: `#define SCRIPTING_DIRECTORY "/APM/scripts"`; SITL/Linux'ta `./scripts`). Dosya `.lua` uzantılı olmalı; MAVFTP ile de yüklenebilir.
- Betik yüklendikten sonra **yeniden başlatma**; betik açılışta bir kez çalışır.
- Betik yoksa / init başarısızsa motorlar kurulmaz, ön-uçuş kontrolü arm'ı engeller.

## 5. FRAME_CLASS = 17 (Dynamic Scripting Matrix)

Uçuşta geometri değişen araçlar için (katlanır kol, tilt vb.). `docs.lua:1976-1990`, örnek
`examples/Motor_mixer_dynamic_setup.lua`:

```lua
Motors_dynamic:add_motor(motor_num, testing_order)        -- 0 tabanlı / 1 tabanlı
local f = motor_factor_table()
f:roll(i, v); f:pitch(i, v); f:yaw(i, v); f:throttle(i, v)
Motors_dynamic:load_factors(f)                             -- init'ten ÖNCE zorunlu
assert(Motors_dynamic:init(n))
Motors_dynamic:load_factors(f)                             -- uçuşta tekrar yüklenebilir
```

- Burada **normalizasyon yoktur**: `load_factors` tabloyu doğrudan kopyalar
  (`AP_MotorsMatrix_Scripting_Dynamic.cpp:45-53`). Örnek ±0.5 roll/pitch/yaw, 1 throttle kullanır —
  kendin [-0.5, 0.5] ölçeğinde ver. İşaret kuralı sınıf 15 ile aynıdır (örnek: M1 sağ → roll -0.5, yaw +0.5 CCW).
- Statik özel gövde için sınıf 15 yeterli ve daha basittir; 17 yalnız uçuşta katsayı değişecekse.

## 6. Motor çıkışlarını yeniden eşleme (SERVOn_FUNCTION)

`libraries/SRV_Channel/SRV_Channel.h`:
- 82-89: `k_motor1 = 33` … `k_motor8 = 40`
- 126-129: `k_motor9 = 82`, `k_motor10 = 83`, `k_motor11 = 84`, `k_motor12 = 85`
- 192-211: `k_motor13 = 160` … `k_motor32 = 179`

Motor N (1 tabanlı) = Lua `motor_num` N-1. Fiziksel çıkış sırası farklıysa kablo değiştirmek yerine
`SERVOx_FUNCTION` ile eşle (ör. motorlar AUX1'den başlıyorsa Cube'da `SERVO9_FUNCTION=33`,
`SERVO10_FUNCTION=34`… ve `SERVO1..4_FUNCTION=0`). Yeniden başlatma önerilir (DShot/çıkış grupları için).

## 7. Dönüş yönünü ters çevirme (DShot / BLHeli)

`SERVO_BLH_RVMASK` — `libraries/AP_BLHeli/AP_BLHeli.cpp:153-159`:
"Mask of channels which are reversed" — bit 0 = çıkış kanalı 1 … (RebootRequired).
Değer = ters dönecek **çıkış kanallarının** (motor numarası değil) bitlerinin toplamı,
ör. çıkış 2 ve 4 → 2 + 8 = 10. `SERVO_BLH_3DMASK` ile birlikte kullanılırsa "ileri" yön değişir
(satır 137). PWM ESC'de bu çalışmaz; motor kablolarından iki fazı değiştir.
Yaw katsayısı işareti **pervanenin gerçek dönüşüne** göre seçilmelidir; motor ters çevrildiyse
pervane tipi (CW/CCW) de uyumlu olmalı.
