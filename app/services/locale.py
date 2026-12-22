"""Resolve the interface language for a request (public/portal vs admin panel).

The two scopes are independent:
- ``ui``: the public site, portal and auth pages. A visitor's ``gw_lang`` cookie wins,
  otherwise the ``ui_language`` runtime setting (which defaults to GATEWAY_DEFAULT_LANGUAGE).
- ``admin``: the admin panel only. Uses the ``admin_language`` runtime setting
  (defaults to GATEWAY_ADMIN_LANGUAGE) and ignores the portal language cookie.
"""

from __future__ import annotations

from fastapi import Request

from .. import config, i18n
from ..db import session_scope
from . import runtime_settings

UI_SCOPE = "ui"
ADMIN_SCOPE = "admin"


def setting_language(scope: str = UI_SCOPE) -> str:
    key = "admin_language" if scope == ADMIN_SCOPE else "ui_language"
    with session_scope() as db:
        value = runtime_settings.get(db, key)
    return i18n.normalize(value)


def resolve(request: Request, scope: str = UI_SCOPE) -> str:
    attr = "admin_lang" if scope == ADMIN_SCOPE else "ui_lang"
    cached = getattr(request.state, attr, None)
    if cached:
        return cached
    lang = ""
    if scope == UI_SCOPE:
        cookie = (request.cookies.get(config.LANG_COOKIE) or "").strip().lower()
        if cookie and i18n.is_supported(cookie):
            lang = cookie
    if not lang:
        lang = setting_language(scope)
    setattr(request.state, attr, lang)
    return lang
