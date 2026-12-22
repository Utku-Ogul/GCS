#!/usr/bin/env python3
"""Translation check for the web GCS.

English is the source language; Turkish lives only in the translation catalogs
(web/locales/tr.js, app/locales/tr.py). This tool collects every translatable string and reports:

  missing   strings used in the code/pages/catalog that have no Turkish translation
  unused    catalog entries no longer used anywhere (stale)
  turkish   Turkish text left outside the catalogs (the repository must be English)
  fstring   _(f"...") calls (placeholders must be passed as _("... {x}", x=...))

Usage:  tools/i18n_check.py [--missing] [--json]
        exit status 1 if anything is missing, Turkish text remains or an f-string is translated.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent          # configurator/
REPO = ROOT.parent
WEB, APP = ROOT / "web", ROOT / "app"
TURKISH = re.compile(r"[çğıöşüÇĞİÖŞÜ]")
# Translatable keys in the part catalog (rendered through tt() by the wizard)
CATALOG_KEYS = {"title", "label", "help", "notes", "description", "hint"}
CATALOG_FILES = [ROOT / "catalog" / "options.yaml", *sorted((ROOT / "catalog" / "parts").glob("*.yaml")),
                 *sorted((ROOT / "catalog" / "research").glob("*.yaml")),
                 *sorted((ROOT / "catalog" / "extended").glob("*.yaml"))]
CATALOG_NAMES = {"name", "unit"}      # mostly product names: translated only when the catalog has an entry
# Files allowed to contain Turkish: the catalogs themselves and the language name
TURKISH_OK = {WEB / "locales" / "tr.js", APP / "locales" / "tr.py", WEB / "i18n.js",
              Path(__file__).resolve().parents[1] / "tests" / "test_windows_use.py"}          # Turkish folder names on purpose

JS_T = re.compile(r"""\b(?:tt|N_)\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|`((?:[^`\\$]|\\.)*)`)\s*[,)]""")


def _yaml(path: Path):
    return yaml.load(path.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))


def js_catalog() -> dict[str, str]:
    text = (WEB / "locales" / "tr.js").read_text(encoding="utf-8")
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


def py_catalog() -> dict[str, str]:
    tree = ast.parse((APP / "locales" / "tr.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign | ast.Assign) and isinstance(node.value, ast.Dict):
            return ast.literal_eval(node.value)
    return {}


def unescape_js(s: str) -> str:
    """Value of a JS string literal body (quotes already stripped)."""
    s = s.replace("\\'", "'").replace("\\`", "`")
    return json.loads('"' + re.sub(r'(?<!\\)"', r'\\"', s) + '"')


class _Html(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out: set[str] = set()
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        for k, v in attrs:
            if k in ("title", "placeholder", "aria-label", "label", "data-title") and v and re.search(r"[A-Za-z]", v):
                self.out.add(v)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip -= 1

    def handle_data(self, data):
        s = data.strip()
        if not self._skip and s and re.search(r"[A-Za-z]{2}", s):
            self.out.add(s)


def web_strings() -> set[str]:
    out: set[str] = set()
    for f in WEB.glob("*.js"):
        for m in JS_T.finditer(f.read_text(encoding="utf-8")):
            s = next(g for g in m.groups() if g is not None)
            out.add(unescape_js(s))
    for f in WEB.glob("*.html"):
        p = _Html()
        p.feed(f.read_text(encoding="utf-8"))
        out |= p.out
    for f in CATALOG_FILES:
        if f.exists():
            _walk_yaml(_yaml(f), out)
    return out


def catalog_names() -> set[str]:
    out: set[str] = set()
    for f in CATALOG_FILES:
        _walk_yaml(_yaml(f), out, CATALOG_NAMES)
    return out


def _walk_yaml(node, out: set[str], keys: set[str] = CATALOG_KEYS) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in keys and isinstance(v, str) and re.search(r"[A-Za-z]{2}", v):
                out.add(v.strip())
            else:
                _walk_yaml(v, out, keys)
    elif isinstance(node, list):
        for v in node:
            _walk_yaml(v, out, keys)


def py_strings() -> tuple[set[str], list[str]]:
    out: set[str] = set()
    bad: list[str] = []
    for f in APP.rglob("*.py"):
        src = f.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(src)):
            if not (isinstance(node, ast.Call) and node.args):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name == "_" and isinstance(node.args[0], ast.JoinedStr):
                bad.append(f"{f.relative_to(REPO).as_posix()}:{node.lineno}")
            elif (isinstance(node.func, ast.Name) and name in ("_", "N_")
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                out.add(node.args[0].value)
    return out, bad


def repo_lines():
    """(relative path, line number, line) of every text file in the repository except the locale files."""
    import subprocess
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=REPO, capture_output=True, encoding="utf-8",
                           check=False).stdout.splitlines()
    skip = {*TURKISH_OK, Path(__file__).resolve()}
    for rel in files:
        p = REPO / rel
        if p in skip or p.suffix in (".png", ".jpg", ".svg", ".lock", ".json") or not p.is_file():
            continue
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for i, line in enumerate(lines, 1):
            yield rel, i, line


def turkish_leftovers() -> list[str]:
    return [f"{rel}:{i}: {line.strip()[:100]}" for rel, i, line in repo_lines() if TURKISH.search(line)]


WORD = re.compile(r"[A-Za-zçğıöşüÇĞİÖŞÜ]{4,}")
# words of the Turkish catalogs that are also English / technical terms
NOT_TURKISH = {"ekran", "metre"}          # a URL in the research notes, the unit


def ascii_turkish(catalogs) -> list[str]:
    """Turkish words without special letters: words the translations use but no English text does."""
    en, tr = set(), set()
    for cat in catalogs:
        for k, v in cat.items():
            en |= {w.lower() for w in WORD.findall(k)}
            if k != v:
                tr |= {w.lower() for w in WORD.findall(v)}
    vocabulary = {w for w in tr - en if w.isascii()} - NOT_TURKISH
    out = []
    for rel, i, line in repo_lines():
        found = sorted({w for w in WORD.findall(line) if w.lower() in vocabulary})
        if found:
            out.append(f"{rel}:{i}: {', '.join(found)}: {line.strip()[:100]}")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")      # a Windows console or pipe may use an old code page
    web_tr, py_tr = js_catalog(), py_catalog()
    web_used = web_strings()
    py_used, fstrings = py_strings()
    report = {
        "web_missing": sorted(web_used - web_tr.keys()),
        "py_missing": sorted(py_used - py_tr.keys()),
        "web_unused": sorted(web_tr.keys() - web_used - catalog_names()),
        "py_unused": sorted(py_tr.keys() - py_used),
        "fstring": fstrings,
        "turkish": turkish_leftovers(),
        "turkish_ascii": ascii_turkish([web_tr, py_tr]),
    }
    if "--json" in sys.argv:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    elif "--missing" in sys.argv:
        print(json.dumps({"web": report["web_missing"], "py": report["py_missing"]}, ensure_ascii=False, indent=1))
    else:
        for k, v in report.items():
            print(f"{k}: {len(v)}")
            for x in v[:15]:
                print(f"    {x}")
    failed = report["web_missing"] or report["py_missing"] or report["fstring"] or report["turkish"] or report["turkish_ascii"]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
