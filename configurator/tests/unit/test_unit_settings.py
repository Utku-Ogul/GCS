"""Security settings: validation, safe defaults for damaged files, all-or-nothing atomic saving."""
import itertools
import json
import os
import threading

import pytest

from app import platform_files as pf
from app import settings as st
from app.settings import DEFAULTS, PROTECTIONS, RANGES, Settings, valid
from platform_checks import assert_private

BOOLS = sorted(k for k, v in DEFAULTS.items() if type(v) is bool)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "conf" / "settings.json"


def stored(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return Settings(path)


def test_the_safe_defaults():
    """Every protection is on and everything that opens the station to others is off."""
    assert DEFAULTS == {"local_only": True, "source_lock": True, "flood_guard": True, "operator_lock": True, "observers": False,
                        "max_observers": 2, "record_telemetry": True, "adsb": False}
    assert set(PROTECTIONS) == {"local_only", "source_lock", "flood_guard", "operator_lock"} and all(DEFAULTS[p] is True for p in PROTECTIONS)
    assert set(RANGES) == {"max_observers"} and valid("max_observers", DEFAULTS["max_observers"])


@pytest.mark.parametrize("name", BOOLS)
@pytest.mark.parametrize("value", [True, False])
def test_switches_accept_booleans(name, value):
    assert valid(name, value) is True


@pytest.mark.parametrize("name", BOOLS)
@pytest.mark.parametrize("value", [0, 1, "true", "false", "", None, 1.0, float("nan"), [], {}])
def test_switches_accept_nothing_but_booleans(name, value):
    assert valid(name, value) is False


@pytest.mark.parametrize("value,ok", [(1, True), (2, True), (10, True), (0, False), (11, False), (-1, False), (10**30, False), (True, False), (False, False),
                                      (2.0, False), ("2", False), (None, False), (float("inf"), False), (float("nan"), False)])
def test_observer_limit(value, ok):
    assert valid("max_observers", value) is ok


@pytest.mark.parametrize("name", ["", "unknown", "LOCAL_ONLY", "local_only ", "__class__"])
def test_unknown_names_are_invalid(name):
    assert valid(name, True) is False


# ---------------------------------------------------------------- loading
@pytest.mark.parametrize("content", [
    "", " ", "{", "{}x", "null", "true", "1", '"text"', "[]", "[1]", '[["local_only", false]]', b"\xff\xfe\x00bad", b"\x00" * 100,
    '{"local_only": false,}', "{'local_only': false}"])
def test_damaged_file_gives_the_defaults(path, content):
    assert stored(path, content).all() == DEFAULTS


def test_missing_file_and_missing_folder(path):
    assert Settings(path).all() == DEFAULTS and not path.parent.exists()          # loading writes nothing


def test_a_folder_instead_of_the_file(path):
    path.mkdir(parents=True)
    assert Settings(path).all() == DEFAULTS


@pytest.mark.parametrize("name,bad", [(n, b) for n in DEFAULTS for b in ("yes", None, 99, [False])])
def test_one_bad_value_rejects_the_whole_file(path, name, bad):
    others = {"local_only": False, "source_lock": False, "flood_guard": False, "operator_lock": False, "observers": True}
    assert stored(path, {**others, name: bad}).all() == DEFAULTS


def test_valid_partial_file_keeps_the_other_defaults_and_ignores_unknown_keys(path):
    s = stored(path, {"adsb": True, "max_observers": 7, "from_a_newer_version": {"x": 1}})
    assert s.all() == {**DEFAULTS, "adsb": True, "max_observers": 7}


def test_reload_drops_earlier_values_when_the_file_gets_damaged(path):
    s = stored(path, {"local_only": False})
    assert s.get("local_only") is False
    path.write_text("{broken", encoding="utf-8")
    s.reload()
    assert s.all() == DEFAULTS
    path.unlink()
    s.force(source_lock=False)
    s.reload()
    assert s.get("source_lock") is True


def test_deeply_nested_file_gives_the_defaults(path):
    assert stored(path, "[" * 200_000).all() == DEFAULTS


# ---------------------------------------------------------------- reading
def test_all_is_a_copy_and_get_refuses_unknown_names(path):
    s = Settings(path)
    s.all()["local_only"] = False
    assert s.get("local_only") is True
    with pytest.raises(KeyError):
        s.get("nothing")
    with pytest.raises(KeyError):
        Settings.default("nothing")
    s.force(local_only=False)
    assert Settings.default("local_only") is True and s.get("local_only") is False and DEFAULTS["local_only"] is True
    assert not path.exists()                                     # force() does not save


def test_two_objects_share_no_values(path, tmp_path):
    a, b = Settings(path), Settings(tmp_path / "other.json")
    a.force(adsb=True)
    assert b.get("adsb") is False


# ---------------------------------------------------------------- updating
def test_update_saves_owner_only_and_leaves_no_temporary_file(path):
    s = Settings(path)
    s.update({"source_lock": False, "max_observers": 5})
    assert s.get("source_lock") is False and s.get("max_observers") == 5
    assert json.loads(path.read_text(encoding="utf-8")) == {**DEFAULTS, "source_lock": False, "max_observers": 5}
    assert_private(path)
    assert_private(path.parent)
    assert os.listdir(path.parent) == ["settings.json"]
    assert Settings(path).all() == s.all()


def test_updates_accumulate(path):
    s = Settings(path)
    for name in BOOLS:
        s.update({name: not DEFAULTS[name]})
    assert Settings(path).all() == {**DEFAULTS, **{n: not DEFAULTS[n] for n in BOOLS}}


@pytest.mark.parametrize("changes", [{}, {"nothing": True}, {"local_only": 0}, {"max_observers": 11}, {"local_only": False, "nothing": 1},
                                     {"local_only": False, "max_observers": True}, {"max_observers": 3, "adsb": "on"}])
def test_bad_change_changes_nothing(path, changes):
    s = Settings(path)
    s.update({"adsb": True})
    before = path.read_bytes()
    with pytest.raises(ValueError):
        s.update(changes)
    assert s.all() == {**DEFAULTS, "adsb": True} and path.read_bytes() == before


def test_error_names_the_bad_keys(path):
    with pytest.raises(ValueError, match="^a, adsb$"):
        Settings(path).update({"a": 1, "local_only": False, "adsb": 2})


@pytest.mark.parametrize("step", ["create", "serialise", "replace"])
def test_failed_write_keeps_old_file_and_old_values(path, monkeypatch, step):
    s = Settings(path)
    s.update({"adsb": True})
    before = path.read_bytes()

    def fail(*a, **k):
        raise OSError(28, "No space left")
    target, name = {"create": (pf, "create_private"), "serialise": (st.json, "dumps"), "replace": (pf.os, "replace")}[step]
    monkeypatch.setattr(target, name, fail)
    with pytest.raises(OSError):
        s.update({"source_lock": False})
    monkeypatch.undo()
    assert s.get("source_lock") is True and path.read_bytes() == before
    s.update({"source_lock": False})                     # the lock was released and a leftover temporary file does not disturb
    assert Settings(path).get("source_lock") is False


def test_folder_cannot_be_created(tmp_path):
    (tmp_path / "file").write_text("", encoding="utf-8")
    s = Settings(tmp_path / "file" / "settings.json")
    with pytest.raises(OSError):
        s.update({"adsb": True})
    assert s.get("adsb") is False


def test_old_longer_temporary_file_is_truncated(path):
    s = Settings(path)
    path.parent.mkdir(parents=True)
    path.with_name("settings.json.tmp").write_text("x" * 5000, encoding="utf-8")
    s.update({"adsb": True})
    assert json.loads(path.read_text(encoding="utf-8"))["adsb"] is True


def test_file_is_owner_only_even_with_a_leftover_temporary_file(path):
    path.parent.mkdir(parents=True)
    tmp = path.with_name("settings.json.tmp")
    tmp.write_text("", encoding="utf-8")
    os.chmod(tmp, 0o644)
    Settings(path).update({"adsb": True})
    assert_private(path)


def test_concurrent_updates_lose_nothing(path, monkeypatch):
    s = Settings(path)
    real = json.dumps
    gate = threading.Barrier(len(BOOLS))

    def slow(*a, **k):
        threading.Event().wait(0.002)                    # widen the window between reading and saving
        return real(*a, **k)
    monkeypatch.setattr(st.json, "dumps", slow)
    errors = []

    def change(name):
        try:
            gate.wait(5)
            s.update({name: not DEFAULTS[name]})
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=change, args=(n,)) for n in BOOLS]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    want = {**DEFAULTS, **{n: not DEFAULTS[n] for n in BOOLS}}
    assert not errors and s.all() == want and json.loads(path.read_text(encoding="utf-8")) == want


@pytest.mark.parametrize("a,b", list(itertools.combinations(PROTECTIONS, 2)))
def test_protections_are_independent(path, a, b):
    s = Settings(path)
    s.update({a: False})
    assert s.get(a) is False and s.get(b) is True
