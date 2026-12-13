# GCS güvenlik değerlendirmesi — 2026-12-13

Kaynaklar:
- kırmızı takım ajanı (Claude Opus, kodu okuyup yerel sunucuya + SITL'e saldırdı);
- Codex saldırı kataloğu (`attacks.yaml`, kodu görmeden, 39 saldırı);
- Codex ArduPilot entegrasyon tuzakları (`../integration/pitfalls.yaml`, kodu görmeden, 35 madde);
- Schemathesis API fuzzing (`tests/test_fuzz_api.py`);
- Bandit (kod) ve pip-audit (bağımlılık CVE'leri);
- SITL uçtan uca testleri.

Bulguların hepsi testle korunur: düzeltme geri alınırsa ilgili test kırmızıya döner.

## Bulgular

| id | seviye | bulgu | kaynak | durum | test |
|---|---|---|---|---|---|
| RT-01 | kritik | `/api/flight/command` bütün uçuş korumalarını atlatıyordu. Buradan ARM, kalkış 9999 m, 111 km reposition, uçuş sonlandırma (185), paraşüt (208), motor testi (209) ve motor çıkışına servo gönderilebiliyordu | kırmızı takım | düzeltildi: izin listesi, motor çıkışı servo yasağı, bayat görüntü ve param yükleme korumaları | `redteam/test_redteam_command_endpoint.py` |
| GF-01 | kritik | GCS failsafe hiç çalışmıyordu. Araç yalnız `SYSID_MYGCS`/`MAV_GCS_SYSID` (255) heartbeat'ini izliyor, bu GCS 254 ile konuşuyor. Yapılandırıcı da `FS_GCS_ENABLE`'ı açmıyordu | SITL testi | düzeltildi: yapılandırıcı `FS_GCS_ENABLE=1` ve `MAV_GCS_SYSID=254` yazıyor, uçuş ekranı uyumsuzlukta uyarıyor | `test_fault_scenarios.py` (SITL dahil) |
| RT-02 | orta | Bayat görüntü koruması başlık gönderilmeyince atlanıyordu | kırmızı takım | düzeltildi: başlık yoksa bayat sayılır (güvenli modlar hariç) | `redteam/test_redteam_presence_and_view.py` |
| RT-03 | orta | Başka sitedeki `<img>`/no-cors GET operatör varlığını tazeleyip heartbeat'i canlı tutabiliyordu | kırmızı takım | düzeltildi: yalnız `X-GCS-Request` taşıyan istek varlık sayılır | aynı dosya |
| RT-04 | orta | Leaflet ve hls.js CDN'den SRI olmadan yükleniyordu (tedarik zinciri) | kırmızı takım + katalog | düzeltildi: SHA-384 SRI ve sabit sürüm (hls.js 1.7.5) | `redteam/test_redteam_static_web.py` |
| RT-05 | orta | Tarayıcıda saklanan plan alanları HTML'e kaçışsız yazılıyordu (DOM XSS) | kırmızı takım | düzeltildi: `cleanPlan` ile sayısal alanlar ve `esc()` | aynı dosya |
| FZ-01 | orta | Geçersiz sürüm metni sunucuda 500 hatası veriyordu | Schemathesis | düzeltildi | `test_fuzz_api.py` |
| FZ-02 | orta | Güvenlik bayrakları gevşek dönüşüyordu: `{"arm":0}`, `{"confirm":1}`, `{"seq":true}` | Schemathesis | düzeltildi: bütün istek modelleri katı (strict), parametre adı deseni zorunlu | `test_fuzz_api.py` |
| AC-01 | orta | İstek gövdesinde boyut sınırı yoktu (5 MB tamamen okunuyordu), parçalı gövde kabul ediliyordu | katalog `body_limit` | düzeltildi: 2 MB sınırı, 413/411 | `test_attack_catalog.py` |
| AC-02 | düşük | Araç metnindeki satır sonu sahte kayıt satırı uydurabiliyordu | katalog `log_forgery` | düzeltildi: kontrol karakterleri temizleniyor | `test_attack_catalog.py` |
| AC-03 | düşük | Kamera adresinde şema denetimi yoktu (`javascript:`, aynı köken iframe) | katalog `camera_url` | düzeltildi: yalnız http/https, kendi kökenine iframe yok | `test_attack_catalog.py` |
| AC-04 | düşük | Yapı ve yedek dosyaları herkese okunur oluşuyordu (644) | katalog `backup_access` | düzeltildi: 0600 | `test_attack_catalog.py` |
| IP-01 | orta | Bir komut için `IN_PROGRESS` ACK'i "tamamlandı" sayılıyordu | Codex tuzak `command_ack_state_machine` | düzeltildi: son ACK bekleniyor, gelmezse "sürüyor" | `integration/test_pitfalls.py` |
| IP-02 | orta | Mod değişimi yalnız ACK ile başarılı sayılıyordu | Codex tuzak `vehicle_specific_modes_and_ack` | düzeltildi: HEARTBEAT'te modun değiştiği bekleniyor (SITL'de doğrulandı) | aynı |
| IP-03 | orta | Araçta arazi verisi ve mesafe sensörü yokken arazi irtifalı (frame 10) görev kabul ediliyordu | Codex tuzak `terrain_data_availability_and_rtl` | düzeltildi: 422 | aynı |
| IP-04 | düşük | 4.7 yeniden adlandırmaları dönüşüm tablosunda eksikti: `SYSID_THISMAV`, `RTL_ALT(_FINAL)` cm→m, `WPNAV_SPEED`→`WP_SPD`, `SRn_*`→`MAV(n+1)_*`. Kullanıcının eklediği eski adlar 4.7'de var olmayan parametreye yazılıyordu | Codex tuzak | düzeltildi: tablo ve metadata eşleşiyor, iki yönlü çeviri yapılıyor | aynı |
| IP-05 | düşük | ACK zamanı sistem saatine bağlıydı | Codex tuzak `timesync_clock_domains` | düzeltildi: monotonik saat | aynı |
| SG-01 | yüksek | MAVLink imzalama yoktu: yerel ağdan aynı sysid ile gönderilen imzasız paket (ör. sahte `PARAM_VALUE`) önbelleği zehirliyordu (RT-06, `udp_injection`, `link_replay`) | kırmızı takım + katalog | düzeltildi: MAVLink2 imzalama aç/kapat (araca `SETUP_SIGNING`), imzasız ve yanlış imzalı paket reddi, tekrar oynatma reddi, anahtar `~/.config/gcs-configurator` (0600), araç anahtarı kabul etmezse geri alma, uyuşmazlık uyarıları. SITL'de kanıtlandı: imzasızken sahte paket giriyor, imzalıyken reddediliyor | `security/test_signing.py` (SITL dahil) |
| B-01 | düşük | `vehicle.py` içinde 3 yerde hata sessizce yutuluyor (`except: pass`) | Bandit | bilinçli (bağlantı döngüsü düşmesin), izleniyor | — |

## Bilinen riskler (henüz çözülmedi)
- **İki istemci yarışı** (`client_race`): son yazan kazanır. Kontrol kilidi (lease) ve revizyon numarası yapılacaklarda.
- **UDP seli** (`link_flood`): kaba hız sınırı yok.

## Doğru savunulan saldırılar
Aşağıdaki saldırılar denendi ve doğru savunuldu:
- CSRF: başlıksız, yabancı/null Origin, text/plain ve form gövdeleri.
- DNS rebinding ve Host varyantları: büyük harf, sonda nokta, IPv6.
- LAN erişimi token istiyor; X-Forwarded-* başlıklarına güvenilmiyor.
- Yapı adında klasör dışına çıkma (path traversal).
- NaN/Inf değerler.
- Zorlamalı disarm/reboot sihirli sayıları.
- ARM durumunda reboot ve kalibrasyon.
- Görev doğrulaması.
- Başka sysid'li otopilot heartbeat'i hedefi ya da önbelleği değiştirmiyor.
- Araç metinleri arayüzde kaçışlı gösteriliyor.
- CORS izni verilmiyor.

## Çalıştırma
```bash
.venv/bin/python -m pytest -q                      # hepsi (SITL hariç)
GCS_SITL=1 .venv/bin/python -m pytest -q -k sitl   # çalışan SITL + sunucu ile uçtan uca (failsafe + imzalama)
```
