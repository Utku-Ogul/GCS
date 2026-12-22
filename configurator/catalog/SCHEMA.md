# Part catalog schema (v2)

Every category is one file, `catalog/parts/<category>.yaml`. The rule engine looks **only at field
values**; the preset name plays no part in the calculation. A preset = ready-made values that fill the fields +
technical specifications for information.

```yaml
id: gps                     # category id (same as the file name)
title: GPS / Compass
required: false             # is the part mandatory
max_instances: 2            # how many of this part can be fitted (GPS1, GPS2)
fields: [...]               # see below
presets:
  - id: holybro_m10         # unique, lower case, underscores
    name: Holybro M10 GPS   # name shown to the user
    vendor: Holybro
    specs:                  # FOR INFORMATION, not used to generate parameters (shown in the UI)
      gnss: u-blox M10
      compass: IST8310
      connector: JST-GH 6pin
    values:                 # field id -> value. Only ids defined in 'fields'.
      interface: uart
      gps_type: 1
      baud: 230
      compass: true
    need_input: [antenna_offset_x]   # no data found -> the user must enter it (highlighted in the UI)
    sources: [https://...]           # source of the values (required)
    notes: "short English note (optional)"
    verify: false                    # true -> one of the values is uncertain, the user should verify it
```

## Rules
- **No invented values.** Never write a number without a source: leave the field out of `values` and add its id
  to `need_input`. For a value you are not sure about use `verify: true` and explain it in `notes`.
- In select fields use only a `value` listed in the schema.
- Leave out unknown/optional fields (the default is used).
- Texts are in English; Turkish translations go to `web/locales/tr.js` (checked by `tools/i18n_check.py`).

## Field types (understood by the engine)
| type | meaning |
|---|---|
| number | number (`min`, `max`, `step`, `unit`) |
| select | list of choices `options: [{value, label}]` |
| bool | on/off |
| bitmask | multiple choice, value = sum of the bits (`bits: [{bit, label}]`) |
| port | one of the serial port labels of the flight controller (e.g. TELEM2) |
| portmap | "LABEL=SERIALn, ..." text (flight controller only) |
| text | free text |
| motors | motor table of a custom frame (frame only) |

Field options:
- `show_if: {field: value | [values]}` conditional visibility
- `param: "GPS{n}_RATE_MS"` the field is written directly to this parameter (`{n}` = instance number 1, 2...).
  The name is canonical (ArduCopter 4.7); names in older versions are in RENAMES in `app/versions.py`.
- `helper: true` the field holds what is printed on the part or measured (22.2 V, 12N14P, 1045). `app/partspec.py`
  calculates the real fields from it; the rule engine never reads helper fields.
- `min`, `max`: checked by the browser and by the server (`catalog.normalize`); a value outside blocks the build
- `whole: true` only whole numbers are accepted
- `scale: 0.01` factor applied when writing the parameter
- `default: null` + `required: true` -> the build is invalid until the user enters a value

## Where a template goes
- `catalog/research/<category>.yaml`: checked by hand, with notes and specifications.
- `catalog/extended/<category>.yaml`: large lists, one entry per line, facts taken from product listings, the ArduPilot
  board definitions and the ArduPilot documentation. No `notes`. An id that also exists in `research/` or `parts/` is
  ignored here. A value the source does not state is left out; two shops that contradict each other also leave it out.

## Categories and field ids
The current field lists are in the `fields` section of each `parts/<category>.yaml`.
Research data is kept in the same `presets` format in `catalog/research/*.yaml` and is
merged into the categories when the catalog is loaded.
