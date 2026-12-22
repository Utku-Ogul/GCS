"""Server messages in two languages: language header, translation catalogs, identical placeholders, threads.

No Turkish words may appear in this file (tools/i18n_check.py), so translations are compared with the catalogs."""
import ast
import json
import string
import threading
from pathlib import Path

import pytest

from app import i18n
from app.i18n import LANG, N_, _, catalog_text, lang_from_header, start_thread
from app.locales.tr import TR

ROOT = Path(__file__).resolve().parent.parent.parent
WEB_TR = json.loads((lambda t: t[t.index("{"): t.rindex("}") + 1])((ROOT / "web" / "locales" / "tr.js").read_text(encoding="utf-8")))


@pytest.fixture(autouse=True)
def restore_language():
    token = LANG.set("en")
    yield
    LANG.reset(token)


@pytest.fixture
def web_cache():
    i18n._web_catalog.cache_clear()
    yield
    i18n._web_catalog.cache_clear()


@pytest.mark.parametrize("header,lang", [
    ("tr", "tr"), ("TR", "tr"), ("tr-TR", "tr"), (" tr ", "tr"), ("tr-TR,tr;q=0.9,en;q=0.8", "tr"), ("en", "en"), ("EN-us", "en"),
    (None, "en"), ("", "en"), (" ", "en"), ("t", "en"), ("de", "en"), ("xx", "en"), ("*", "en"), ("\x00tr", "en"), ("e" * 10000, "en")])
def test_language_header(header, lang):
    assert lang_from_header(header) == lang


def test_languages_offered():
    assert i18n.LANGS == ("en", "tr")


# ---------------------------------------------------------------- _()
MSG = "{name} is not in the {firmware} {version} parameter list"


@pytest.mark.parametrize("lang", ["en", "tr", "de", ""])
def test_translation_and_parameters(lang):
    LANG.set(lang)
    out = _(MSG, name="ABC", firmware="ArduCopter", version="4.6")
    assert out == (TR[MSG] if lang == "tr" else MSG).format(name="ABC", firmware="ArduCopter", version="4.6")


@pytest.mark.parametrize("lang", ["en", "tr"])
def test_unknown_message_passes_through(lang):
    LANG.set(lang)
    assert _("not in any catalog {x}", x=3) == "not in any catalog 3"
    assert _("") == ""


def test_without_parameters_braces_are_left_alone():
    assert _("set {a} and {") == "set {a} and {"


def test_parameter_values_are_not_formatted_again():
    assert _("v={x}", x="{y}{0}%s") == "v={y}{0}%s"


def test_missing_parameter_is_loud():
    with pytest.raises(KeyError):
        _("{a} {b}", a=1)


def test_marking_does_not_translate():
    LANG.set("tr")
    key = next(iter(TR))
    assert N_(key) == key


# ---------------------------------------------------------------- catalogs
def fields(text):
    return sorted((f, spec, conv or "") for _lit, f, spec, conv in string.Formatter().parse(text) if f is not None)


def brace_names(text):
    import re
    return sorted(re.findall(r"\{(\w+)\}", text))


@pytest.mark.parametrize("source", sorted(TR), ids=lambda s: s[:50])
def test_server_translation_has_the_same_placeholders(source):
    target = TR[source]
    assert target.strip() or not source.strip()
    assert brace_names(source) == brace_names(target)
    if brace_names(source):                               # these are filled with str.format
        assert fields(source) == fields(target)


@pytest.mark.parametrize("source", sorted(WEB_TR), ids=lambda s: s[:50])
def test_screen_translation_has_the_same_placeholders(source):
    assert WEB_TR[source].strip() or not source.strip()
    assert brace_names(source) == brace_names(WEB_TR[source])


def translated_calls():
    """(place, message, keyword names) of every _("...", ...) in the application."""
    for f in sorted((ROOT / "app").rglob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_" and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                if any(k.arg is None for k in node.keywords):
                    continue
                yield f"{f.name}:{node.lineno}", node.args[0].value, {k.arg for k in node.keywords}


def test_every_call_gives_every_placeholder():
    """A missing one raises KeyError in the middle of a safety message, or shows '{x}' to the operator."""
    calls = list(translated_calls())
    assert len(calls) > 100
    bad = [(where, msg) for where, msg, given in calls if not set(brace_names(msg)) <= given]
    assert bad == []


def test_every_server_message_is_translated():
    assert [(w, m) for w, m, _g in translated_calls() if m not in TR] == []


# ---------------------------------------------------------------- catalog texts of the parts
def test_catalog_text_uses_the_screen_catalog_only_in_turkish():
    source = next(k for k, val in WEB_TR.items() if k != val)
    assert catalog_text(source) == source
    LANG.set("tr")
    assert catalog_text(source) == WEB_TR[source]
    assert catalog_text("no such part text") == "no such part text"


def test_screen_catalog_is_read_from_the_js_module(tmp_path, monkeypatch, web_cache):
    f = tmp_path / "tr.js"
    f.write_text('// header\nexport default {\n  "a {x}": "b {x}"\n};\n', encoding="utf-8")
    monkeypatch.setattr(i18n, "_WEB_TR", f)
    LANG.set("tr")
    assert catalog_text("a {x}") == "b {x}"
    f.write_text("export default {};", encoding="utf-8")
    assert catalog_text("a {x}") == "b {x}"                 # read once


@pytest.mark.parametrize("content", ["", "export default 1;", "export default { broken };"])
def test_damaged_screen_catalog_is_not_needed_for_english(tmp_path, monkeypatch, web_cache, content):
    f = tmp_path / "tr.js"
    f.write_text(content, encoding="utf-8")
    monkeypatch.setattr(i18n, "_WEB_TR", f)
    assert catalog_text("a") == "a"
    LANG.set("tr")
    with pytest.raises(ValueError):
        catalog_text("a")


# ---------------------------------------------------------------- threads
@pytest.mark.parametrize("lang", ["en", "tr"])
def test_background_job_keeps_the_language_of_the_request(lang):
    LANG.set(lang)
    seen, go = [], threading.Event()

    def job(a, b):
        go.wait(5)
        seen.append((LANG.get(), a, b))
        LANG.set("de")
    th = start_thread(job, 1, 2)
    LANG.set("zz")                  # the request goes on or ends
    go.set()
    th.join(5)
    assert th.daemon and seen == [(lang, 1, 2)] and LANG.get() == "zz"


def test_plain_thread_starts_in_english():
    LANG.set("tr")
    seen = []
    th = threading.Thread(target=lambda: seen.append(LANG.get()))
    th.start()
    th.join(5)
    assert seen == ["en"]
