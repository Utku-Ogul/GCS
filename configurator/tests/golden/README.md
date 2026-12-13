# Bağımsız referans vakaları (golden cases)

Bu klasördeki `*.yaml` dosyaları, yapılandırıcının kodunu **hiç görmeyen** araştırma ajanları
tarafından yalnızca ArduPilot belgeleri ve üretici verilerinden hazırlanmıştır. Amaç: kural
motorunun çıktısını, ondan bağımsız bir kaynakla karşılaştırmak (test oracle).

Biçim için `FORMAT.md`'ye bakın. Testler: `tests/test_golden.py`.
