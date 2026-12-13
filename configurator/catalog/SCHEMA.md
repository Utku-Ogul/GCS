# Parça kataloğu şeması (v2)

Her kategori `catalog/parts/<kategori>.yaml` dosyasıdır. Kural motoru **yalnızca alan
değerlerine** bakar; preset adı hesaba girmez. Preset = alanları dolduran hazır değerler +
bilgi amaçlı teknik özellikler.

```yaml
id: gps                     # kategori kimliği (dosya adıyla aynı)
title: GPS / Pusula
required: false             # zorunlu parça mı
max_instances: 2            # aynı parçadan en fazla kaç tane takılabilir (GPS1, GPS2)
fields: [...]               # aşağıda
presets:
  - id: holybro_m10         # benzersiz, küçük harf, alt çizgi
    name: Holybro M10 GPS   # kullanıcıya görünen ad
    vendor: Holybro
    specs:                  # BİLGİ AMAÇLI, parametre üretimine girmez (UI'da gösterilir)
      gnss: u-blox M10
      compass: IST8310
      connector: JST-GH 6pin
    values:                 # alan id -> değer. Yalnız 'fields' içinde tanımlı id'ler.
      interface: uart
      gps_type: 1
      baud: 230
      compass: true
    need_input: [antenna_offset_x]   # veri bulunamadı -> kullanıcı girmeli (UI kırmızı işaretler)
    sources: [https://...]           # değerlerin kaynağı (zorunlu)
    notes: "kısa Türkçe not (isteğe bağlı)"
    verify: false                    # true -> değerlerden biri belirsiz, kullanıcı doğrulamalı
```

## Kurallar
- **Uydurma değer yok.** Kaynağı olmayan sayıyı yazma: alanı `values`'a koyma, id'sini
  `need_input` listesine ekle. Emin olmadığın değerde `verify: true` ve `notes` ile açıkla.
- Seçim (select) alanlarında yalnız şemada listelenen `value`'ları kullan.
- Bilinmeyen/opsiyonel alanı hiç yazma (varsayılan kullanılır).

## Alan tipleri (motorun anladığı)
| type | anlamı |
|---|---|
| number | sayı (`min`, `max`, `step`, `unit`) |
| select | seçenek listesi `options: [{value, label}]` |
| bool | açık/kapalı |
| bitmask | çoklu seçim, değer = bitlerin toplamı (`bits: [{bit, label}]`) |
| port | uçuş kontrolcüsünün seri port etiketlerinden biri (ör. TELEM2) |
| portmap | "ETİKET=SERIALn, ..." metni (yalnız uçuş kontrolcüsü) |
| text | serbest metin |
| motors | özel gövde motor tablosu (yalnız gövde) |

Alan seçenekleri:
- `show_if: {alan: değer | [değerler]}` koşullu görünüm
- `param: "GPS{n}_RATE_MS"` alan doğrudan bu parametreye yazılır (`{n}` = parça sırası 1,2..).
  İsim kanoniktir (ArduCopter 4.7); eski sürüm isimleri `app/versions.py` RENAMES'te.
- `scale: 0.01` parametreye yazarken çarpan
- `default: null` + `required: true` -> kullanıcı girmeden yapı geçersiz

## Kategoriler ve alan id'leri
Güncel alan listeleri her `parts/<kategori>.yaml` dosyasının `fields` bölümündedir.
Araştırma verisi `catalog/research/*.yaml` içinde aynı `presets` biçimiyle tutulur ve
`parts/` dosyalarına işlenir.
