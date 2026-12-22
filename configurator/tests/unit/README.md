# Unit tests

One test file per module (or per topic of a large module); the name must be unique: `test_unit_<module>[_<topic>].py`.
Browser code is tested in `tests/web/` with Node's test runner and jsdom.

Rules:

- **No hardware, network, SITL or real sleeping.** Use `tests/fakes.py` (`fake_vehicle`), `tmp_path` and `monkeypatch`
  (`time.monotonic`, `time.time`). A test takes milliseconds.
- **Test behaviour, not the implementation.** The expected value comes from the MAVLink/ArduPilot specification or from the
  documented intent of the function. Never copy what the code happens to return into the assertion.
- **Every test must be able to fail.** No assertion that is always true, no `try/except: pass`, no bare "does not raise"
  when there is a result to check.
- For each function cover: normal case, boundaries (min, max, just outside), wrong type, missing/None, NaN/Inf, empty,
  very large, duplicate, out of order, timeout, refusal by the vehicle, link lost half way, concurrent use.
- After a refused command also check that **nothing was sent** to the vehicle.
- A defect found in the application: keep the correct expectation and mark it
  `@pytest.mark.xfail(strict=True, reason="BUG: ...")`. The mark is removed together with the fix.
- Comments and names in English.

Run: `make test-unit`, `make test-web`, coverage: `make coverage`.
