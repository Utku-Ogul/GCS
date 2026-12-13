# GCS — ArduPilot Yer Kontrol İstasyonu

QGroundControl'ün (QGC) **custom build** mekanizması üzerine kurulu, Linux hedefli,
yalnızca ArduPilot destekleyen yer kontrol istasyonu.

QGC kaynağına dokunmuyoruz: QGC sabit bir sürümde `external/` altına indirilir,
bizim kodumuz `gcs-custom/` dizininde durur ve QGC ağacına `custom/` olarak
sembolik bağlanır. QGC yükseltmek = `config/versions.env` içinde tag değiştirmek.

İki parçadan oluşur:

- **Masaüstü GCS** (C++/Qt, QGC custom build) — `gcs-custom/`, CMake ile derlenir.
- **Web GCS / Parça Yapılandırıcı** (Python FastAPI + tarayıcı arayüzü) — `configurator/`: uçuş ekranı,
  görev/geofence/rally planlama, parametreler, kumanda kalibrasyonu, DataFlash kayıtları, parça → parametre sihirbazı.

## Hızlı başlangıç

Tüm işler kökteki `Makefile` üzerinden (`make help` hepsini listeler):

```bash
make setup        # web GCS Python ortamı (uv.lock'taki kesin sürümler)
make test         # tüm testler
make sitl         # ArduPilot SITL (ayrı terminalde)
make run          # web GCS -> http://127.0.0.1:8080
make qgc          # masaüstü GCS'yi derle (önce: ./scripts/setup_all.sh)
```

`uv` önerilir (`curl -LsSf https://astral.sh/uv/install.sh | sh`); yoksa `make setup` pip ile `requirements-dev.txt` kurar.

## Sürüm yönetimi

| Ne | Nerede sabit | Nasıl yükseltilir |
|---|---|---|
| QGC, Qt, ArduPilot | `config/versions.env` (tag'ler) | tag değiştir → `make qgc-clean` |
| Masaüstü derleme | CMake (`gcs-custom/CMakeLists.txt`, QGC'nin CMake'i) | — |
| Python bağımlılıkları (aralık) | `configurator/pyproject.toml` | aralığı düzenle |
| Python bağımlılıkları (kesin sürüm + hash) | `configurator/uv.lock` | `make lock` → `make test` → commit |
| pip kullananlar için | `configurator/requirements*.txt` | `uv.lock`'tan üretilir, elle düzenlenmez |

Her push'ta GitHub Actions (`.github/workflows/ci.yml`): kilit dosyası tutarlılığı, Python 3.11 / 3.13 / 3.14 ile
tüm testler, bağımlılık açık taraması (pip-audit) ve kod güvenlik taraması (bandit).

## Dizin yapısı

```
gcs/
├── Makefile                  # tek komut noktası (make help)
├── .github/workflows/ci.yml  # otomatik testler
├── config/
│   ├── versions.env          # QGC / Qt / ArduPilot sürümleri (tek doğruluk kaynağı)
│   └── local.env.example     # kişisel override şablonu
├── gcs-custom/               # >>> BİZİM KODUMUZ (QGC'de custom/ olarak görünür)
│   ├── CMakeLists.txt        # kaynak dosya listesi, CUSTOMCLASS tanımı
│   ├── cmake/CustomOverrides.cmake  # uygulama adı, PX4 kapalı / APM açık
│   ├── custom.qrc            # görseller, QML kaynakları
│   ├── res/                  # ikonlar, QML
│   └── src/GcsPlugin.{h,cc}  # QGCCorePlugin türevi — ana eklenti noktası
├── scripts/
│   ├── setup_all.sh          # sıfırdan tam kurulum
│   ├── fetch_qgc.sh          # QGC indir + overlay bağla
│   ├── install_deps.sh       # apt paketleri, GStreamer, dialout grubu (sudo)
│   ├── install_qt.sh         # Qt 6.11 -> ~/Qt (aqtinstall, sudo yok)
│   ├── build.sh              # derle  [--debug] [--clean]
│   ├── run.sh                # çalıştır
│   ├── setup_ardupilot.sh    # ArduPilot indir + SITL derle
│   ├── sitl.sh               # SITL başlat (UDP 14550 + 14551)
│   ├── router.sh             # gerçek araç: seri bağlantıyı QGC + yapılandırıcıya paylaştır
│   └── configurator.sh       # Parça Yapılandırıcı (http://127.0.0.1:8080)
├── configurator/             # >>> Web GCS + Parça Yapılandırıcı (Python)
│   ├── pyproject.toml        # bağımlılık aralıkları  |  uv.lock: kesin sürümler
│   ├── app/                  # FastAPI arka uç (MAVLink, güvenlik kuralları, görev/fence/kayıt protokolleri)
│   ├── web/                  # tarayıcı arayüzü (fly.html: uçuş ekranı, index.html: sihirbaz)
│   ├── catalog/  data/       # parça kataloğu, ArduPilot parametre metadata'sı
│   ├── tools/                # metadata üretme araçları
│   ├── docs/                 # araştırma notları
│   └── tests/                # >>> TÜM TESTLER (golden, güvenlik, arıza, fuzz, SITL entegrasyon)
├── external/                 # (git dışı) qgroundcontrol/, ardupilot/
└── build/                    # (git dışı) derleme çıktısı
```

## Masaüstü GCS kurulumu

```bash
./scripts/setup_all.sh
```

Adım adım yapmak isterseniz sırasıyla: `fetch_qgc.sh` → `install_deps.sh` →
`install_qt.sh` → `build.sh`.

> **Neden ayrı Qt?** QGC v5.1.x, Qt ≥ 6.11 ister. Ubuntu 26.04 deposundaki Qt 6.10
> yetmediği ve birçok modül (Location, Multimedia, SerialPort…) eksik olduğu için
> Qt, QGC'nin kendi aqtinstall aracıyla `~/Qt/6.11.1/gcc_64` altına kurulur.

## Çalıştırma

```bash
./scripts/run.sh
./scripts/run.sh --logging:GCS.Plugin     # eklenti loglarını aç
```

## SITL ile test (donanımsız)

```bash
./scripts/setup_ardupilot.sh copter        # ilk sefer: indir + derle
./scripts/sitl.sh copter                   # simülasyonu başlat
./scripts/run.sh                           # GCS aracı UDP 14550'den otomatik bulur
```

Ev konumu: `SITL_HOME=lat,lon,alt,heading ./scripts/sitl.sh plane`

Gerçek araç: USB telemetri/uçuş kontrolcüsü otomatik bağlanır (kullanıcının `dialout`
grubunda olması gerekir — `install_deps.sh` ekler, ardından oturumu yeniden açın).

## Parça Yapılandırıcı

Drona takılan parçaların özelliklerini girip ArduPilot parametrelerini otomatik üreten ve
araca yükleyen web modülü. Ayrıntılar: [configurator/README.md](configurator/README.md)

```bash
./scripts/sitl.sh copter           # veya gerçek araç: ./scripts/router.sh /dev/ttyACM0
./scripts/configurator.sh          # http://127.0.0.1:8080  ->  adres: udpin:0.0.0.0:14551
```

## Geliştirme — nereye ne yazılır?

| İstenen | Yer |
|---|---|
| Uygulama adı, paket adı, ikon | `gcs-custom/cmake/CustomOverrides.cmake` |
| Özel MAVLink mesajı işleme | `GcsPlugin::mavlinkMessage()` |
| Ayar varsayılanları / gizleme | `GcsPlugin::adjustSettingMetaData()` |
| Arayüz seçenekleri (paneller, butonlar) | `GcsOptions` / `GcsFlyViewOptions` (`QGCOptions.h`'daki sanal metodlar) |
| Renk paleti | `paletteOverride()` override edin |
| Yeni C++ dosyası | `gcs-custom/src/` + `gcs-custom/CMakeLists.txt` `CUSTOM_SOURCES` |
| QML ekran değiştirme | QGC'nin `custom-example/` dizinindeki URL interceptor örneğine bakın |

Override edilebilecek tüm kancalar: `external/qgroundcontrol/src/API/QGCCorePlugin.h`
ve `QGCOptions.h`. Kapsamlı örnek: `external/qgroundcontrol/custom-example/`.

CMake dosyası değiştiyse: `./scripts/build.sh --clean`.

## QGC sürümünü yükseltme

1. `config/versions.env` → `QGC_TAG` (ve gerekirse `QT_VERSION`; QGC'nin
   `.github/build-config.json` dosyasındaki `qt.version` ile eşleşmeli)
2. `./scripts/fetch_qgc.sh && ./scripts/install_qt.sh && ./scripts/build.sh --clean`
