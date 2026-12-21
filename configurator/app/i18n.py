"""Server message language (English / Turkish).

Messages are written in English and wrapped in ``_()``; ``app/locales/tr.py`` maps them to Turkish.
The language of a request comes from the ``X-GCS-Lang`` header (set by the web UI) and is kept in a
context variable, so ``_()`` can be called anywhere while the request is handled. Background jobs
started from a request should run in a copy of the request context (see ``start_thread``).
"""
from __future__ import annotations

import contextvars
import json
import threading
from functools import lru_cache
from pathlib import Path

from .locales.tr import TR

LANGS = ("en", "tr")
LANG: contextvars.ContextVar[str] = contextvars.ContextVar("gcs_lang", default="en")
_CATALOGS = {"tr": TR}
_WEB_TR = Path(__file__).resolve().parent.parent / "web" / "locales" / "tr.js"


def _(msg: str, /, **params) -> str:
    """Translate an English message for the current request; ``{name}`` placeholders are filled from params."""
    cat = _CATALOGS.get(LANG.get())
    out = cat.get(msg, msg) if cat else msg
    return out.format(**params) if params else out


def N_(msg: str) -> str:
    """Mark a string for translation without translating it (module-level tables; use ``_()`` when shown)."""
    return msg


@lru_cache(maxsize=1)
def _web_catalog() -> dict[str, str]:
    text = _WEB_TR.read_text(encoding="utf-8")
    return json.loads(text[text.index("{"): text.rindex("}") + 1])


def catalog_text(msg: str) -> str:
    """Translate a part catalog text (category title, field label...). Its translations live with the web UI."""
    return _web_catalog().get(msg, msg) if LANG.get() == "tr" else msg


def lang_from_header(value: str | None) -> str:
    v = (value or "").strip().lower()[:2]
    return v if v in LANGS else "en"


def start_thread(target, *args) -> threading.Thread:
    """Start a daemon thread that keeps the caller's language (context) for its messages."""
    ctx = contextvars.copy_context()
    th = threading.Thread(target=ctx.run, args=(target, *args), daemon=True)
    th.start()
    return th
