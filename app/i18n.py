"""Interface translations.

Source text is English and is used as the lookup key, so templates and scripts stay
readable and developers can add a language by dropping one JSON file in ``app/locales``:

    {
      "name": "Español",
      "dir": "ltr",
      "strings": {"Sign in": "Iniciar sesión", ...}
    }

A missing key falls back to the English source text. Placeholders use ``{name}``.
This module only holds the catalogue logic; request/setting resolution lives in
``app/services/locale.py``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from jinja2 import pass_context

from . import config

LOCALES_DIR = config.PACKAGE_DIR / "locales"

# English is built in: keys are the English source strings, values come from an
# optional en.json override file if one exists.
_BUILTIN: dict[str, dict[str, Any]] = {
    "en": {"name": "English", "short": "UK", "dir": "ltr", "strings": {}},
}

_cache_key: tuple | None = None
_cache_meta: dict[str, dict[str, Any]] = {}
_cache_strings: dict[str, dict[str, str]] = {}


def _load() -> None:
    global _cache_key, _cache_meta, _cache_strings
    files = sorted(LOCALES_DIR.glob("*.json")) if LOCALES_DIR.is_dir() else []
    key = tuple((f.name, f.stat().st_mtime_ns) for f in files)
    if key == _cache_key:
        return
    meta: dict[str, dict[str, Any]] = {code: dict(info) for code, info in _BUILTIN.items()}
    tables: dict[str, dict[str, str]] = {code: {} for code in _BUILTIN}
    for path in files:
        code = path.stem.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{2,20}", code):
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        strings = raw.get("strings")
        if not isinstance(strings, dict):
            strings = {}
        cleaned = {str(k): str(v) for k, v in strings.items() if isinstance(k, str) and isinstance(v, str)}
        existing_meta = meta.get(code, {})
        meta[code] = {
            "name": str(raw.get("name") or existing_meta.get("name") or code.upper()),
            "short": str(raw.get("short") or existing_meta.get("short") or code.upper()),
            "dir": "rtl" if str(raw.get("dir") or "").lower() == "rtl" else "ltr",
        }
        tables.setdefault(code, {}).update(cleaned)
    _cache_key = key
    _cache_meta = meta
    _cache_strings = tables


def available_codes() -> list[str]:
    _load()
    return sorted(_cache_meta, key=lambda c: (c != "en", c))


def available_languages() -> list[dict[str, str]]:
    _load()
    return [
        {"code": code, "name": _cache_meta[code]["name"], "short": _cache_meta[code].get("short", code.upper())}
        for code in available_codes()
    ]


def is_supported(code: str) -> bool:
    _load()
    return (code or "").strip().lower() in _cache_meta


def normalize(code: Any) -> str:
    value = str(code or "").strip().lower()
    _load()
    return value if value in _cache_meta else "en"


def language_name(code: str) -> str:
    _load()
    return _cache_meta.get(normalize(code), {}).get("name", "English")


def direction(code: str) -> str:
    _load()
    return _cache_meta.get(normalize(code), {}).get("dir", "ltr")


def strings_for(code: str) -> dict[str, str]:
    """Strings to ship to the browser: English overrides, then the chosen language."""
    _load()
    out = dict(_cache_strings.get("en", {}))
    if code != "en":
        out.update(_cache_strings.get(code, {}))
    return out


def tr(lang: str, text: str, **vars: Any) -> str:
    """Translate English source ``text`` into ``lang`` and fill ``{placeholders}``."""
    if not isinstance(text, str):
        return text
    _load()
    code = normalize(lang)
    translated = _cache_strings.get(code, {}).get(text)
    if translated is None:
        translated = _cache_strings.get("en", {}).get(text, text)
    if vars:
        for name, value in vars.items():
            translated = translated.replace("{" + str(name) + "}", str(value))
    return translated


def js_bundle(lang: str) -> str:
    """JavaScript that exposes the selected language and its string table to the UI."""
    code = normalize(lang)
    payload = json.dumps(strings_for(code), ensure_ascii=False).replace("</", "<\\/")
    return f"window.GW_LANG = {json.dumps(code)}; window.GW_I18N = {{ strings: {payload} }};\n"


def install_jinja(env) -> None:
    """Register the ``_()`` translation helper on a Jinja environment."""

    @pass_context
    def _(ctx, text, **vars):
        lang = ctx.get("lang") or "en"
        return tr(lang, text, **vars)

    def tn(ctx, one, many, count, **vars):
        lang = ctx.get("lang") or "en"
        if "n" not in vars:
            vars["n"] = count
        return tr(lang, one if count == 1 else many, **vars)

    env.globals["_"] = _
    env.globals["tn"] = pass_context(tn)
    env.globals["lang_name"] = language_name
