"""GitHub and Google OAuth helpers for portal sign-in.

Only used when the matching env credentials are set (see config.py). The HTTP calls
run on the shared app.state.http client; tests may point the *_URL constants at a
local mock server.
"""

from __future__ import annotations

import base64
import binascii
import io
import logging
import re
import secrets
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import httpx

from .. import config

log = logging.getLogger("gateway.oauth")

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
GITHUB_EMAILS_URL = "https://api.github.com/user/emails"

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

PROVIDERS = ("github", "google")
PROVIDER_NAMES = {"github": "GitHub", "google": "Google"}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Provider avatars are stored in the same format as portal uploads: a small
# square JPEG data URL embedded in users.avatar.
AVATAR_MAX_BYTES = 300_000
AVATAR_MAX_CHARS = 420_000
AVATAR_SIDE = 256


class OAuthError(Exception):
    """User-safe OAuth failure. ``code`` maps to a public message in the portal."""

    def __init__(self, message: str, code: str = "oauth") -> None:
        super().__init__(message)
        self.code = code


def provider_enabled(provider: str) -> bool:
    if provider == "github":
        return bool(config.GITHUB_CLIENT_ID and config.GITHUB_CLIENT_SECRET)
    if provider == "google":
        return bool(config.GOOGLE_CLIENT_ID and config.GOOGLE_CLIENT_SECRET)
    return False


def enabled_providers() -> dict[str, bool]:
    return {provider: provider_enabled(provider) for provider in PROVIDERS}


def new_state() -> str:
    return secrets.token_urlsafe(32)


def callback_url(provider: str, request) -> str:
    if provider == "github":
        explicit = config.GITHUB_REDIRECT_URI
        path = "/auth/github/callback"
    elif provider == "google":
        explicit = config.GOOGLE_REDIRECT_URI
        path = "/auth/google/callback"
    else:
        raise OAuthError("Unknown sign-in provider.", "provider")
    if explicit:
        return explicit.rstrip("/")
    base = config.PUBLIC_URL or str(request.base_url).rstrip("/")
    return base + path


def authorize_url(provider: str, state: str, redirect_uri: str) -> str:
    if provider == "github":
        params = {
            "client_id": config.GITHUB_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "scope": "read:user user:email",
            "state": state,
            "allow_signup": "true",
        }
        return f"{GITHUB_AUTHORIZE_URL}?{urlencode(params)}"
    if provider == "google":
        params = {
            "client_id": config.GOOGLE_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "access_type": "online",
            "prompt": "select_account",
        }
        return f"{GOOGLE_AUTHORIZE_URL}?{urlencode(params)}"
    raise OAuthError("Unknown sign-in provider.", "provider")


def _clean_email(value: Any) -> str:
    email = str(value or "").strip().lower()
    if not email or len(email) > 255 or not _EMAIL_RE.match(email):
        return ""
    return email


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in {"1", "true", "yes"}


def _avatar_mime(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _normalize_avatar(data: bytes) -> bytes | None:
    """Center-crop an image to a 256px square JPEG. Returns None when unreadable."""
    try:
        from PIL import Image  # optional dependency; falls back to the original upload
    except Exception:
        return data
    try:
        with Image.open(io.BytesIO(data)) as img:
            try:
                img.seek(0)
            except Exception:
                pass
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.split()[-1])
                img = flat
            else:
                img = img.convert("RGB")
            w, h = img.size
            side = min(w, h)
            if side <= 0:
                return None
            left = (w - side) // 2
            top = (h - side) // 2
            img = img.crop((left, top, left + side, top + side))
            if side > AVATAR_SIDE:
                resampling = getattr(Image, "Resampling", Image)
                img = img.resize((AVATAR_SIDE, AVATAR_SIDE), resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, "JPEG", quality=86, optimize=True)
            return out.getvalue()
    except Exception:
        return None


def avatar_data_url(data: bytes) -> str:
    """Validate (and shrink when Pillow is installed) an avatar image to a data URL."""
    if not data or len(data) > AVATAR_MAX_BYTES or not _avatar_mime(data):
        return ""
    processed = _normalize_avatar(data)
    if processed is None or len(processed) > AVATAR_MAX_BYTES:
        return ""
    mime = _avatar_mime(processed)
    if not mime:
        return ""
    encoded = base64.b64encode(processed).decode("ascii")
    url = f"data:{mime};base64,{encoded}"
    return url if len(url) <= AVATAR_MAX_CHARS else ""


# Hosts allowed for provider-controlled avatar downloads. This prevents the OAuth
# callback from being used as an SSRF primitive against arbitrary or internal hosts.
_AVATAR_HOSTS = {
    "avatars.githubusercontent.com",
    "github.com",
    "user-images.githubusercontent.com",
    "lh3.googleusercontent.com",
    "lh4.googleusercontent.com",
    "lh5.googleusercontent.com",
    "lh6.googleusercontent.com",
}
_AVATAR_HOST_SUFFIXES = (".googleusercontent.com", ".githubusercontent.com")


def _provider_origins() -> set[tuple[str, str, int]]:
    """Origins of the configured OAuth endpoints (also covers local mock servers in tests)."""
    urls = (
        GITHUB_AUTHORIZE_URL,
        GITHUB_TOKEN_URL,
        GITHUB_USER_URL,
        GITHUB_EMAILS_URL,
        GOOGLE_AUTHORIZE_URL,
        GOOGLE_TOKEN_URL,
        GOOGLE_USERINFO_URL,
    )
    origins: set[tuple[str, str, int]] = set()
    for raw in urls:
        try:
            parsed = urlparse(raw)
        except ValueError:
            continue
        if parsed.scheme in ("http", "https") and parsed.hostname:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            origins.add((parsed.scheme.lower(), parsed.hostname.lower(), port))
    return origins


def _avatar_fetch_url(url: str) -> str:
    """Validate an avatar URL against the allow-list and return it normalised, or ""."""
    try:
        raw = (url or "").strip()
        if not raw or len(raw) > 2000:
            return ""
        parsed = urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return ""
        if parsed.username or parsed.password:
            return ""
        host = parsed.hostname.lower().rstrip(".")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return ""
    origin = (parsed.scheme.lower(), host, port)
    if origin in _provider_origins():
        pass
    elif parsed.scheme == "https" and (
        host in _AVATAR_HOSTS or any(host.endswith(suffix) for suffix in _AVATAR_HOST_SUFFIXES)
    ):
        pass
    else:
        # Reject everything else, including IP literals and private/internal hostnames.
        return ""
    # GitHub's default avatar is larger than needed; ask for a 256px copy.
    if host == "avatars.githubusercontent.com":
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query.setdefault("s", str(AVATAR_SIDE))
        parsed = parsed._replace(query=urlencode(query))
    return urlunparse(parsed)


async def fetch_avatar_data_url(client: httpx.AsyncClient, url: str, *, max_bytes: int = AVATAR_MAX_BYTES) -> str:
    """Download a provider profile picture and return it as a data URL.

    Any failure (unreachable host, oversized file, non-image content) returns an
    empty string so a missing avatar never blocks sign-in.
    """
    target = _avatar_fetch_url(url)
    if not target:
        return ""
    limit = min(max_bytes, AVATAR_MAX_BYTES)
    try:
        for _ in range(5):
            async with client.stream(
                "GET",
                target,
                headers={"Accept": "image/png,image/jpeg,image/webp,image/gif"},
                follow_redirects=False,
                timeout=httpx.Timeout(12.0, connect=5.0),
            ) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location", "")
                    nxt = _avatar_fetch_url(urljoin(target, location)) if location else ""
                    if not nxt:
                        log.info("Avatar redirect to a disallowed host; skipped")
                        return ""
                    target = nxt
                    continue
                if resp.status_code != 200:
                    log.info("Avatar request returned HTTP %s", resp.status_code)
                    return ""
                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > limit:
                        log.info("Avatar image exceeds %s bytes; skipped", limit)
                        return ""
                    chunks.append(chunk)
                return avatar_data_url(b"".join(chunks))
        log.info("Avatar request had too many redirects; skipped")
        return ""
    except (httpx.HTTPError, ValueError, binascii.Error):
        log.info("Could not fetch provider avatar", exc_info=True)
        return ""


async def _github_profile(client: httpx.AsyncClient, code: str, redirect_uri: str) -> dict[str, Any]:
    try:
        token_resp = await client.post(
            GITHUB_TOKEN_URL,
            data={
                "client_id": config.GITHUB_CLIENT_ID,
                "client_secret": config.GITHUB_CLIENT_SECRET,
                "code": code,
                "redirect_uri": redirect_uri,
            },
            headers={"Accept": "application/json"},
            timeout=20.0,
        )
    except httpx.HTTPError:
        log.exception("GitHub token request failed")
        raise OAuthError("Could not reach GitHub. Please try again.", "github") from None

    if token_resp.status_code != 200:
        log.warning("GitHub token endpoint returned HTTP %s", token_resp.status_code)
        raise OAuthError("GitHub sign-in failed. Please try again.", "github")
    try:
        token_data = token_resp.json()
    except ValueError:
        raise OAuthError("GitHub sign-in failed. Please try again.", "github") from None
    access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
    if not access_token:
        log.warning("GitHub token response missing access_token: %s", str(token_data)[:200])
        raise OAuthError("GitHub sign-in failed. Please try again.", "github")

    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        user_resp = await client.get(GITHUB_USER_URL, headers=headers, timeout=20.0)
    except httpx.HTTPError:
        log.exception("GitHub user request failed")
        raise OAuthError("Could not reach GitHub. Please try again.", "github") from None
    if user_resp.status_code != 200:
        log.warning("GitHub user endpoint returned HTTP %s", user_resp.status_code)
        raise OAuthError("GitHub sign-in failed. Please try again.", "github")
    try:
        user = user_resp.json()
    except ValueError:
        raise OAuthError("GitHub sign-in failed. Please try again.", "github") from None
    if not isinstance(user, dict) or not user.get("id"):
        raise OAuthError("GitHub did not return a usable account.", "github")

    # Only a verified address counts, so an unverified GitHub email can never take over
    # an existing gateway account that uses the same address.
    email = ""
    try:
        emails_resp = await client.get(GITHUB_EMAILS_URL, headers=headers, timeout=20.0)
        if emails_resp.status_code == 200:
            emails = emails_resp.json()
            if isinstance(emails, list):
                verified = [
                    item
                    for item in emails
                    if isinstance(item, dict) and item.get("verified") and _clean_email(item.get("email"))
                ]
                primary = [item for item in verified if item.get("primary")]
                chosen = primary[0] if primary else (verified[0] if verified else None)
                if chosen is not None:
                    email = _clean_email(chosen.get("email"))
    except (httpx.HTTPError, ValueError):
        log.warning("GitHub email request failed", exc_info=True)

    if not email:
        raise OAuthError(
            "GitHub did not share a verified email address. Verify an email on GitHub and allow email access, then try again.",
            "github_email",
        )

    return {
        "provider": "github",
        "provider_user_id": str(user["id"]),
        "email": email,
        "name": str(user.get("name") or user.get("login") or "").strip()[:80],
        "login": str(user.get("login") or "").strip(),
        "avatar_url": str(user.get("avatar_url") or ""),
    }


async def _google_profile(client: httpx.AsyncClient, code: str, redirect_uri: str) -> dict[str, Any]:
    try:
        token_resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": config.GOOGLE_CLIENT_ID,
                "client_secret": config.GOOGLE_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
            timeout=20.0,
        )
    except httpx.HTTPError:
        log.exception("Google token request failed")
        raise OAuthError("Could not reach Google. Please try again.", "google") from None
    if token_resp.status_code != 200:
        log.warning("Google token endpoint returned HTTP %s", token_resp.status_code)
        raise OAuthError("Google sign-in failed. Please try again.", "google")
    try:
        token_data = token_resp.json()
    except ValueError:
        raise OAuthError("Google sign-in failed. Please try again.", "google") from None
    access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
    if not access_token:
        log.warning("Google token response missing access_token: %s", str(token_data)[:200])
        raise OAuthError("Google sign-in failed. Please try again.", "google")

    try:
        info_resp = await client.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            timeout=20.0,
        )
    except httpx.HTTPError:
        log.exception("Google userinfo request failed")
        raise OAuthError("Could not reach Google. Please try again.", "google") from None
    if info_resp.status_code != 200:
        log.warning("Google userinfo endpoint returned HTTP %s", info_resp.status_code)
        raise OAuthError("Google sign-in failed. Please try again.", "google")
    try:
        info = info_resp.json()
    except ValueError:
        raise OAuthError("Google sign-in failed. Please try again.", "google") from None
    if not isinstance(info, dict) or not info.get("sub"):
        raise OAuthError("Google did not return a usable account.", "google")
    if not _truthy(info.get("email_verified")):
        raise OAuthError("Your Google email address is not verified.", "google_unverified")
    email = _clean_email(info.get("email"))
    if not email:
        raise OAuthError("Google did not return a usable email address.", "google")
    return {
        "provider": "google",
        "provider_user_id": str(info["sub"]),
        "email": email,
        "name": str(info.get("name") or info.get("given_name") or "").strip()[:80],
        "login": email.split("@", 1)[0],
        "avatar_url": str(info.get("picture") or ""),
    }


async def fetch_profile(
    client: httpx.AsyncClient, provider: str, code: str, redirect_uri: str
) -> dict[str, Any]:
    if not code:
        raise OAuthError("Sign-in was cancelled or the provider did not return a code.", "cancelled")
    if provider == "github":
        return await _github_profile(client, code, redirect_uri)
    if provider == "google":
        return await _google_profile(client, code, redirect_uri)
    raise OAuthError("Unknown sign-in provider.", "provider")
