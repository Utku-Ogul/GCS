# Independent reference cases (golden cases)

The `*.yaml` files in this folder were prepared by research agents that **never saw** the configurator's code,
using only the ArduPilot documentation and manufacturer data. The aim is to compare the output of the
rule engine with a source that is independent of it (a test oracle).

See `FORMAT.md` for the format. Tests: `tests/test_golden.py`.
