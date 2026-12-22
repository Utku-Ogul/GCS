"""tools/i18n_check.py on a small made-up repository: it must find every missing translation and stray Turkish text.

Turkish letters are written as escapes and the made-up words are not real ones, so that this file passes the check itself."""
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent.parent.parent / "tools" / "i18n_check.py"
spec = importlib.util.spec_from_file_location("unit_i18n_check", TOOL)
ic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ic)
SH, G = "\u015f", "\u011f"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "configurator"
    web, app = root / "web", root / "app"
    (web / "locales").mkdir(parents=True)
    (app / "locales").mkdir(parents=True)
    catalog = root / "options.yaml"
    for k, val in {"ROOT": root, "REPO": tmp_path, "WEB": web, "APP": app, "CATALOG_FILES": [catalog],
                   "TURKISH_OK": {web / "locales" / "tr.js", app / "locales" / "tr.py", web / "i18n.js"}}.items():
        monkeypatch.setattr(ic, k, val)

    def git(cmd, **kw):
        assert cmd[:2] == ["git", "ls-files"] and kw["cwd"] == tmp_path
        files = [p.relative_to(tmp_path).as_posix() for p in sorted(tmp_path.rglob("*")) if p.is_file()]
        return subprocess.CompletedProcess(cmd, 0, "\n".join(files + ["deleted.py"]), "")
    monkeypatch.setattr(subprocess, "run", git)

    class Repo:
        def write(self, rel, text):
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            return p

        def catalogs(self, web_tr, py_tr):
            self.write("web/locales/tr.js", "export default " + json.dumps(web_tr) + ";\n")
            self.write("app/locales/tr.py", f"TR: dict = {py_tr!r}\n")
    r = Repo()
    r.catalogs({}, {})
    r.write("options.yaml", "categories: []\n")
    return r


def report(monkeypatch, capsys, *args):
    monkeypatch.setattr(ic.sys, "argv", ["i18n_check.py", "--json", *args])
    code = ic.main()
    return code, json.loads(capsys.readouterr().out)


def test_clean_repository(repo, monkeypatch, capsys):
    code, r = report(monkeypatch, capsys)
    assert code == 0 and not any(r.values())


@pytest.mark.parametrize("call", ['tt("Arm now")', "tt('Arm now')", "tt(`Arm now`)", 'N_("Arm now")', 'tt( "Arm now" , {a})', 'x = tt(\n  "Arm now")'])
def test_screen_strings_without_translation_are_found(repo, monkeypatch, capsys, call):
    repo.write("web/a.js", call + ";\n")
    code, r = report(monkeypatch, capsys)
    assert code == 1 and r["web_missing"] == ["Arm now"]


@pytest.mark.parametrize("literal,value", [(r'"say \"go\""', 'say "go"'), (r"'it\'s'", "it's"), (r'"a\nb"', "a\nb"), (r'`say "go"`', 'say "go"'),
                                           (r'"\u00b0 C"', "\u00b0 C"), (r'"a\\b"', "a\\b"), (r"'x \"y\"'", 'x "y"'), (r"`a\`b`", "a`b")])
def test_escapes_of_javascript_strings(repo, literal, value):
    repo.write("web/a.js", f"tt({literal});")
    assert ic.web_strings() == {value}


@pytest.mark.parametrize("html,found", [
    ("<b>Disarm</b>", {"Disarm"}), ('<i title="Tip one"></i>', {"Tip one"}), ('<input placeholder="Name" aria-label="Who">', {"Name", "Who"}),
    ('<i data-title="Head" label="Lab" class="cls"></i>', {"Head", "Lab"}), ("<script>var Word = 1</script><style>b{color:red}</style>", set()),
    ("<b> 12 % </b><b>x</b>", set()), ('<i title="42"></i>', set()), ("<script></script><p>After</p>", {"After"})])
def test_page_strings(repo, html, found):
    repo.write("web/a.html", html)
    assert ic.web_strings() == found


def test_part_catalog_strings(repo):
    repo.write("options.yaml", "categories:\n - title: Motors\n   name: Zed Pro\n   unit: amps\n   fields: [{label: ' Speed ', help: Why, kv: Ignored, notes: '12'}]\n")
    assert ic.web_strings() == {"Motors", "Speed", "Why"}
    assert ic.catalog_names() == {"Zed Pro", "amps"}


def test_missing_catalog_file_is_skipped_by_the_screen_strings(repo, monkeypatch):
    monkeypatch.setattr(ic, "CATALOG_FILES", [ic.ROOT / "nothing.yaml"])
    assert ic.web_strings() == set()


def test_server_strings_and_unused_entries(repo, monkeypatch, capsys):
    repo.write("app/x.py", 'a = _("Lost link")\nb = N_("Later")\nc = _("Known")\nd = _(variable)\ne = obj._("Method")\nf = _()\n')
    repo.write("web/a.js", 'tt("Shown")')
    repo.write("options.yaml", "- name: Product\n")
    repo.catalogs({"Shown": "Shown", "Product": "Product", "Old": "Old"}, {"Known": "Known", "Gone": "Gone"})
    code, r = report(monkeypatch, capsys)
    assert code == 1 and r["py_missing"] == ["Later", "Lost link"] and r["py_unused"] == ["Gone"] and r["web_unused"] == ["Old"]


def test_unused_entries_alone_do_not_fail(repo, monkeypatch, capsys):
    repo.catalogs({"Old": "Old"}, {"Gone": "Gone"})
    assert report(monkeypatch, capsys)[0] == 0


@pytest.mark.parametrize("line", ['_(f"a {x}")', "_(f'a {x}')", '_( f"a")'])
def test_translated_f_string_fails(repo, monkeypatch, capsys, line):
    repo.write("app/x.py", f"x = 1\ny = {line}\n")
    code, r = report(monkeypatch, capsys)
    assert code == 1 and r["fstring"] == ["configurator/app/x.py:2"]


@pytest.mark.parametrize("source", ['y = _(\n    f"a {x}")\n', 'y = _(F"a {x}")\n', 'y = _(rf"a {x}")\n', 'y = i18n._(f"a {x}")\n'])
def test_translated_f_string_in_other_spellings(repo, monkeypatch, capsys, source):
    repo.write("app/x.py", source)
    assert report(monkeypatch, capsys)[0] == 1


@pytest.mark.parametrize("letter", list("\u00e7\u011f\u0131\u00f6\u015f\u00fc\u00c7\u011e\u0130\u00d6\u015e\u00dc"))
def test_every_turkish_letter_outside_the_catalogs_fails(repo, monkeypatch, capsys, letter):
    repo.write("web/b.js", f"// ok\n// zor{letter}ak\n")
    code, r = report(monkeypatch, capsys)
    assert code == 1 and r["turkish"] == [f"configurator/web/b.js:2: // zor{letter}ak"]


def test_places_where_turkish_is_allowed_or_not_read(repo):
    for rel in ("web/i18n.js", "a.png", "a.svg", "a.lock", "a.json"):
        repo.write(rel, f"zor{SH}ak")
    (ic.ROOT / "bin.dat").write_bytes(b"\xff\xfe\xfd")
    assert ic.turkish_leftovers() == []


def test_turkish_without_special_letters_is_found_by_the_catalog_words(repo, monkeypatch, capsys):
    repo.catalogs({"Start motor": "Zorbak motor"}, {"Stop": f"Kelvor Mu{G}ak", "Sameword": "Sameword"})
    repo.write("options.yaml", "- title: Start motor\n")
    repo.write("app/x.py", 'a = _("Stop")\nb = _("Sameword")\n# zorbak kelvor start motor sameword ekran metre\n')
    code, r = report(monkeypatch, capsys)
    assert code == 1 and len(r["turkish_ascii"]) == 1
    assert r["turkish_ascii"][0].startswith("configurator/app/x.py:3: kelvor, zorbak:")


def test_python_catalog_without_a_dictionary(repo):
    repo.write("app/locales/tr.py", '"""doc"""\nX = 1\n')
    assert ic.py_catalog() == {}


def test_missing_only_output(repo, monkeypatch, capsys):
    repo.write("web/a.js", 'tt("Arm")')
    monkeypatch.setattr(ic.sys, "argv", ["x", "--missing"])
    assert ic.main() == 1 and json.loads(capsys.readouterr().out) == {"web": ["Arm"], "py": []}


def test_summary_shows_counts_and_at_most_fifteen(repo, monkeypatch, capsys):
    repo.write("web/a.js", "".join(f'tt("Item {i:02}");' for i in range(20)))
    monkeypatch.setattr(ic.sys, "argv", ["x"])
    assert ic.main() == 1
    out = capsys.readouterr().out
    assert "web_missing: 20" in out and "Item 14" in out and "Item 15" not in out and "py_missing: 0" in out
