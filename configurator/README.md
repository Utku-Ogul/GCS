# Parça Yapılandırıcı

Drona takılan parçaların **özelliklerini** girersiniz (pervane çapı, hücre sayısı, ESC protokolü,
GPS'in bağlı olduğu port…). Modül bunlardan ArduCopter parametrelerini hesaplar, her birinin
**hangi parçadan ve neden** geldiğini gösterir, araca yazar ve araçtan geri okuyarak doğrular.

```bash
./scripts/configurator.sh          # http://127.0.0.1:8080
```

## Akış

1. **Parçaları gir.** Her kart bir parça kategorisi. Şablon seçmek alanları doldurur; istediğiniz
   alanı değiştirebilir ya da hiç şablon seçmeden elle girebilirsiniz. Opsiyonel parçalar
   (GPS, RC, telemetri, lidar…) sağ üstteki anahtarla takılır.
2. **Parametreleri incele.** Sağdaki tablo canlı güncellenir: değer, araçtaki mevcut değer,
   kaynak parça ve gerekçe. Hatalar (port çakışması, CAN'sız DroneCAN GPS…) yazmayı engeller.
3. **Araca bağlan ve yaz.** Yazmadan önce araçtaki tüm parametreler `backups/` altına yedeklenir.
   Araç ARM durumdaysa yazma ve yeniden başlatma reddedilir.
4. **Yeniden başlat, tekrar yaz.** Bazı parametreler başka bir parametre açılıp araç yeniden
   başlatılınca görünür (ör. DShot açılınca `SERVO_BLH_*`). Sonuç ekranı bunları "araçta yok"
   olarak listeler; reboot sonrası aynı yapıyı tekrar yazmak yeterli.

Bağlantı olmadan da çalışır: `.param indir` ile Mission Planner / MAVProxy formatında dosya alınır.
Yapılar (`builds/*.json`) ada göre kaydedilir; aynı tip dronlar için tekrar kullanılır.

## Bağlantı

| Durum | Adres |
|---|---|
| SITL (`scripts/sitl.sh`) | `udpin:0.0.0.0:14551` |
| Gerçek araç + QGC aynı anda | `scripts/router.sh /dev/ttyACM0` → `udpin:0.0.0.0:14551` |
| Gerçek araç, QGC kapalı | `/dev/ttyACM0` |
| SITL doğrudan | `tcp:127.0.0.1:5760` |

Seri port aynı anda yalnız bir programa açılabildiği için QGC ile birlikte kullanımda
`router.sh` (MAVProxy) bağlantıyı 14550 (QGC) ve 14551 (yapılandırıcı) arasında paylaştırır.
Yapılandırıcı MAVLink sistem kimliği 254 kullanır (QGC 255).

## Yapı

```
configurator/
├── catalog/components.yaml   # parça alanları + şablonlar + başlangıç yapısı  ← parça eklemek burada
├── app/
│   ├── rules.py              # özellik -> parametre kuralları                ← yeni kural burada
│   ├── versions.py           # 4.5/4.6/4.7 isim-birim çevirisi + resmi listeyle doğrulama
│   ├── vehicle.py            # MAVLink: parametre okuma, doğrulamalı yazma, reboot
│   ├── catalog.py            # şema yükleme, tip dönüşümü, port eşlemesi
│   ├── paramfile.py          # .param okuma/yazma
│   └── main.py               # FastAPI uç noktaları
├── data/metadata/            # ArduPilot resmi parametre tanımları (tools/build_metadata.py)
├── web/                      # arayüz (derleme adımı yok)
├── builds/                   # kayıtlı dron yapıları
└── backups/                  # yazma öncesi otomatik yedekler (git dışı)
```

### Yeni parça eklemek
`catalog/components.yaml` içinde ilgili kategoriye bir `presets` girdisi ekleyin. Kod değişmez.

### Yeni özellik/kural eklemek
1. Kategoriye bir `fields` girdisi ekleyin (form otomatik oluşur).
2. `app/rules.py` içinde ilgili `rule_*` fonksiyonunda `b.set(PARAM, değer, kaynak, gerekçe)` çağırın.
   Parametre adını **4.7 (kanonik)** adıyla yazın; eski sürümlerde adı/birimi farklıysa
   `versions.py` → `RENAMES` tablosuna ekleyin.
3. `pytest tests` — tüm şablonlar her sürümün resmi parametre listesine karşı test edilir.

### Firmware sürümleri
Araç bağlıyken sürüm araçtan okunur (`AUTOPILOT_VERSION`), en yakın metadata seçilir.
Yeni sürüm eklemek: `python tools/build_metadata.py 4.8=stable-4.8.0`.

## Kaynaklar ve sınırlar

- Başlangıç ayarı formülleri (ivme limitleri, gyro filtresi, itki eğrisi, batarya eşikleri)
  Mission Planner'ın *Initial Parameters* hesaplayıcısıyla aynı matematiği kullanır.
- Şimdilik yalnız **ArduCopter**. Plane/QuadPlane için `Q_` önekleri ve ayrı kurallar gerekir.
- Port eşlemeleri ve güç modülü katsayıları şablonlarda örnek değerlerdir; kartınızın ve
  modülünüzün dökümanından doğrulayın. Analog güç modülü her zaman kalibre edilmelidir.
- Harmonik notch frekansı (`INS_HNTCH_FREQ/BW`), PID'ler ve hover gazı ilk uçuş logundan
  ayarlanır. Bu modül güvenli bir başlangıç noktası üretir, AutoTune'un yerini tutmaz.

## Katalog v2 (parça özellikleri, çoklu parça, özel ayarlar)

- **Alan şemaları:** `catalog/parts/<kategori>.yaml` (biçim: `catalog/SCHEMA.md`). Bir alanın `param:` anahtarı varsa
  değer doğrudan o parametreye yazılır. Yer tutucular: `{n}` örnek no (GPS1/GPS2), `{b}` batarya öneki
  (BATT / BATT2), `{s}` parçanın bağlı olduğu SERIAL numarası.
- **Şablonlar:** `catalog/research/<kategori>.yaml` — araştırılmış gerçek parçalar (kaynaklı). Verisi bulunamayan
  alanlar `need_input` listesindedir: arayüzde sarı işaretlenir, sunucu varsayılanı sessizce kullanmaz.
  `verify: true` olanlar kaynağı zayıf olanlardır.
- **Çoklu parça:** GPS, batarya, güç modülü, telemetri, mesafe sensörü 2 adede kadar.
- **Gelişmiş ayarlar:** her parçada katlanır grup; boş bırakılan alan araca yazılmaz.
- **Özel parametreler:** her parçada `AD=değer` satırları. Öncelik: özel > alan > türetilmiş kural
  (ezilen değer not olarak gösterilir). Eski sürümlere ad çevirisi bunlara da uygulanır.
- **Özel gövde:** Gövde sınıfı "Özel (Lua)" → motor açısı/mesafe/yön/gaz tablosu; `APM/scripts/gcs_frame.lua`
  üretilir (katsayılar AP_MotorsMatrix::add_motor ile aynı: roll=cos(açı+90°), pitch=cos(açı), CCW=+1, CW=-1).
  SITL'de Quad-X matrisiyle kalkış/10 m hover doğrulandı.
- **GPS:** UART / DroneCAN (CAN1/CAN2) / dahili; tip, hız, uydu sistemleri, anten konumu, moving baseline
  (17/18, 22/23, 25/26) ve ofsetleri, DroneCAN düğüm sabitleme (`GPSn_CAN_OVRIDE`).
- Özel gövde notları: `catalog/research/custom_frame_notes.md`.
