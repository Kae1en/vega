from __future__ import annotations

import os
import secrets
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT_DIR = PACKAGE_DIR.parent
TEMPLATE_DIR = PACKAGE_DIR / "templates"
STATIC_DIR = PACKAGE_DIR / "static"

# Non-removable brand identity required by LICENSE, NOTICE and ATTRIBUTION.md.
# The runtime `site_name` setting may be rebranded, but this identity, logo and
# repository link must stay visible in the top header and bottom attribution area of every page.
VEGA_NAME = "Vega"
VEGA_REPO_URL = "https://github.com/Kae1en/vega"


def _load_dotenv(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines, # comments, optional quotes. Real env vars win."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


_load_dotenv(ROOT_DIR / ".env")


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


_raw_data_dir = Path(os.environ.get("GATEWAY_DATA_DIR") or "data").expanduser()
DATA_DIR = (_raw_data_dir if _raw_data_dir.is_absolute() else ROOT_DIR / _raw_data_dir).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
try:
    os.chmod(DATA_DIR, 0o700)
except OSError:
    pass

DATABASE_URL = os.environ.get("GATEWAY_DATABASE_URL") or f"sqlite:///{DATA_DIR / 'gateway.db'}"

ADMIN_USER = os.environ.get("GATEWAY_ADMIN_USER", "admin").strip() or "admin"
ADMIN_PASSWORD = os.environ.get("GATEWAY_ADMIN_PASSWORD", "")

COOKIE_SECURE = _flag("GATEWAY_COOKIE_SECURE")
TRUST_PROXY = _flag("GATEWAY_TRUST_PROXY")
MAX_ATTEMPTS = max(1, _int("GATEWAY_MAX_ATTEMPTS", 3))
MAX_BODY_BYTES = max(1, _int("GATEWAY_MAX_BODY_MB", 32)) * 1024 * 1024
CORS_ORIGINS = [o.strip() for o in os.environ.get("GATEWAY_CORS_ORIGINS", "").split(",") if o.strip()]

KEY_PREFIX = "sk-gw-"
SESSION_COOKIE = "gw_session"
SESSION_MAX_AGE = 7 * 24 * 3600

# ---------------------------------------------------------------- portal sign-in providers
# Every provider below is optional. Portal buttons appear only when fully configured.

# Public base URL used to build OAuth callback URLs (e.g. http://127.0.0.1:8000).
# Empty = use the request's Host header.
PUBLIC_URL = os.environ.get("GATEWAY_PUBLIC_URL", "").strip().rstrip("/")

GITHUB_CLIENT_ID = os.environ.get("GATEWAY_GITHUB_CLIENT_ID", "").strip()
GITHUB_CLIENT_SECRET = os.environ.get("GATEWAY_GITHUB_CLIENT_SECRET", "").strip()
GITHUB_REDIRECT_URI = os.environ.get("GATEWAY_GITHUB_REDIRECT_URI", "").strip()

GOOGLE_CLIENT_ID = os.environ.get("GATEWAY_GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GATEWAY_GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI = os.environ.get("GATEWAY_GOOGLE_REDIRECT_URI", "").strip()

SMTP_HOST = os.environ.get("GATEWAY_SMTP_HOST", "").strip()
SMTP_SSL = _flag("GATEWAY_SMTP_SSL")
SMTP_TLS = _flag("GATEWAY_SMTP_TLS", True)
SMTP_PORT = _int("GATEWAY_SMTP_PORT", 465 if SMTP_SSL else 587)
SMTP_USER = os.environ.get("GATEWAY_SMTP_USER", "").strip()
SMTP_PASSWORD = os.environ.get("GATEWAY_SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("GATEWAY_SMTP_FROM", "").strip()
SMTP_TIMEOUT = max(3, _int("GATEWAY_SMTP_TIMEOUT", 15))
EMAIL_CODE_TTL_MINUTES = max(2, _int("GATEWAY_EMAIL_CODE_TTL_MINUTES", 10))


# ---------------------------------------------------------------- interface languages
# Default language for the public site + customer portal. Supported codes come from
# app/locales/*.json (English is built in). Runtime default can be changed in the
# admin panel and each visitor can pick a language from the interface switcher.
DEFAULT_LANGUAGE = (os.environ.get("GATEWAY_DEFAULT_LANGUAGE") or "en").strip().lower()
# Default language for the admin panel only. Empty = same as GATEWAY_DEFAULT_LANGUAGE.
# Independent from the customer-facing interface language.
ADMIN_LANGUAGE = (os.environ.get("GATEWAY_ADMIN_LANGUAGE") or "").strip().lower() or DEFAULT_LANGUAGE
LANG_COOKIE = "gw_lang"


def load_secret_key() -> str:
    env = os.environ.get("GATEWAY_SECRET_KEY", "").strip()
    if env:
        return env
    path = DATA_DIR / "secret.key"
    if path.exists():
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        stored = path.read_text(encoding="utf-8").strip()
        if stored:
            return stored
    key = secrets.token_urlsafe(48)
    path.write_text(key, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key
