#!/usr/bin/env python
"""End-to-end tests for portal GitHub / Google OAuth, email codes and account linking.

Runs against a throwaway SQLite DB in a temp directory with a local mock OAuth
provider and an in-process fake SMTP server. Never touches the live data dir.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from datetime import timedelta
from email.utils import parseaddr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="vega-auth-test-"))
DATA = TMP / "data"
DATA.mkdir(parents=True)

os.environ["GATEWAY_DATA_DIR"] = str(DATA)
os.environ["GATEWAY_SECRET_KEY"] = "test-secret-key-for-auth-suite-0123456789abcdef"
os.environ["GATEWAY_ADMIN_PASSWORD"] = "AdminTestPassword123!"
os.environ["GATEWAY_COOKIE_SECURE"] = "0"
os.environ["GATEWAY_PUBLIC_URL"] = ""
for key in (
    "GATEWAY_GITHUB_CLIENT_ID",
    "GATEWAY_GITHUB_CLIENT_SECRET",
    "GATEWAY_GITHUB_REDIRECT_URI",
    "GATEWAY_GOOGLE_CLIENT_ID",
    "GATEWAY_GOOGLE_CLIENT_SECRET",
    "GATEWAY_GOOGLE_REDIRECT_URI",
    "GATEWAY_SMTP_HOST",
    "GATEWAY_SMTP_USER",
    "GATEWAY_SMTP_PASSWORD",
    "GATEWAY_SMTP_FROM",
):
    os.environ[key] = ""

sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app import config  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ApiToken, EmailCode, OAuthAccount, User, WalletTransaction  # noqa: E402
from app.routers import portal_pages  # noqa: E402
from app.services import email_auth, oauth, runtime_settings  # noqa: E402
from app.utils import utcnow  # noqa: E402

# ---------------------------------------------------------------- mock OAuth provider

GITHUB_USERS = {
    "gh-new": {
        "id": 1001,
        "login": "octocat",
        "name": "Octo Cat",
        "emails": [{"email": "octo@example.com", "primary": True, "verified": True}],
    },
    "gh-existing": {
        "id": 1002,
        "login": "gh-existing",
        "name": "Existing GH",
        "emails": [{"email": "normal@example.com", "primary": True, "verified": True}],
    },
    "gh-link": {
        "id": 2001,
        "login": "linker",
        "name": "Linker",
        "emails": [{"email": "link@example.com", "primary": True, "verified": True}],
    },
    "gh-unverified": {
        "id": 1004,
        "login": "unverified",
        "name": "Unverified",
        "emails": [{"email": "notverified@example.com", "primary": True, "verified": False}],
    },
    "gh-new2": {
        "id": 1101,
        "login": "pausedgh",
        "name": "Paused GH",
        "emails": [{"email": "paused@example.com", "primary": True, "verified": True}],
    },
    "gh-suspend": {
        "id": 1201,
        "login": "suspgh",
        "name": "Susp GH",
        "emails": [{"email": "susp@example.com", "primary": True, "verified": True}],
    },
    "gh-linkavatar": {
        "id": 2003,
        "login": "linkavatar",
        "name": "Link Avatar",
        "emails": [{"email": "linkavatar@example.com", "primary": True, "verified": True}],
    },
    "gh-noavatar": {
        "id": 1005,
        "login": "noavatar",
        "name": "No Avatar",
        "emails": [{"email": "noavatar@example.com", "primary": True, "verified": True}],
    },
}

try:
    from PIL import Image as _PILImage
except Exception:  # pragma: no cover - Pillow is optional for the app
    _PILImage = None

if _PILImage is not None:
    _avatar_buf = io.BytesIO()
    _avatar_img = _PILImage.new("RGB", (96, 64), (225, 29, 72))
    for _x in range(32, 64):
        for _y in range(16, 48):
            _avatar_img.putpixel((_x, _y), (255, 255, 255))
    _avatar_img.save(_avatar_buf, "PNG")
    MOCK_AVATAR_PNG = _avatar_buf.getvalue()
else:
    MOCK_AVATAR_PNG = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )

GOOGLE_USERS = {
    "g-new": {"sub": "g-1001", "email": "gnew@example.com", "email_verified": True, "name": "G New"},
    "g-moved": {
        "sub": "g-1001",
        "email": "gnew.moved@example.com",
        "email_verified": True,
        "name": "G New Moved",
    },
    "g-existing": {
        "sub": "g-1002",
        "email": "normal@example.com",
        "email_verified": True,
        "name": "Normal Google",
    },
    "g-link": {"sub": "g-2002", "email": "glink@example.com", "email_verified": True, "name": "G Link"},
    "g-unverified": {
        "sub": "g-1003",
        "email": "gunverified@example.com",
        "email_verified": False,
        "name": "G Unverified",
    },
}

MOCK_REQUESTS: list[dict] = []


class OAuthMock(BaseHTTPRequestHandler):
    def log_message(self, *_args):  # noqa: D401
        pass

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _png(self, data: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _bearer_code(self, prefix: str) -> str:
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return ""
        token = auth[len("Bearer "):]
        if not token.startswith(prefix):
            return ""
        return token[len(prefix):]

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode()
        data = {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}
        MOCK_REQUESTS.append({"method": "POST", "path": self.path, "data": data, "headers": dict(self.headers)})
        if self.path == "/github/token":
            code = data.get("code", "")
            if (
                data.get("client_id") != "gh-client"
                or data.get("client_secret") != "gh-secret"
                or code not in GITHUB_USERS
            ):
                return self._json(400, {"error": "bad_verification_code"})
            return self._json(200, {"access_token": f"gh-token:{code}", "token_type": "bearer"})
        if self.path == "/google/token":
            code = data.get("code", "")
            if (
                data.get("client_id") != "g-client"
                or data.get("client_secret") != "g-secret"
                or data.get("grant_type") != "authorization_code"
                or code not in GOOGLE_USERS
            ):
                return self._json(400, {"error": "invalid_grant"})
            return self._json(200, {"access_token": f"g-token:{code}", "token_type": "Bearer"})
        return self._json(404, {"error": "not_found"})

    def do_GET(self):  # noqa: N802
        MOCK_REQUESTS.append({"method": "GET", "path": self.path, "data": {}, "headers": dict(self.headers)})
        if self.path == "/github/user":
            code = self._bearer_code("gh-token:")
            user = GITHUB_USERS.get(code)
            if not user:
                return self._json(401, {"message": "Bad credentials"})
            return self._json(
                200,
                {
                    "id": user["id"],
                    "login": user["login"],
                    "name": user["name"],
                    "avatar_url": "https://example.invalid/avatar.png",
                    "email": "",
                    # Local mock avatar so tests never touch the network.
                    "avatar_url": MOCK_BASE + "/github/avatar/" + user["login"] + ".png",
                },
            )
        if self.path.startswith("/github/avatar/"):
            if self.path.endswith("/noavatar.png"):
                return self._json(404, {"error": "not_found"})
            return self._png(MOCK_AVATAR_PNG)
        if self.path == "/github/emails":
            code = self._bearer_code("gh-token:")
            user = GITHUB_USERS.get(code)
            if not user:
                return self._json(401, {"message": "Bad credentials"})
            return self._json(200, user["emails"])
        if self.path.startswith("/google/userinfo"):
            code = self._bearer_code("g-token:")
            user = GOOGLE_USERS.get(code)
            if not user:
                return self._json(401, {"error": "invalid_token"})
            return self._json(200, user)
        return self._json(404, {"error": "not_found"})


httpd = ThreadingHTTPServer(("127.0.0.1", 0), OAuthMock)
MOCK_BASE = f"http://127.0.0.1:{httpd.server_address[1]}"
threading.Thread(target=httpd.serve_forever, daemon=True).start()

# Point the OAuth helpers at the local mock provider.
oauth.GITHUB_AUTHORIZE_URL = MOCK_BASE + "/github/authorize"
oauth.GITHUB_TOKEN_URL = MOCK_BASE + "/github/token"
oauth.GITHUB_USER_URL = MOCK_BASE + "/github/user"
oauth.GITHUB_EMAILS_URL = MOCK_BASE + "/github/emails"
oauth.GOOGLE_AUTHORIZE_URL = MOCK_BASE + "/google/authorize"
oauth.GOOGLE_TOKEN_URL = MOCK_BASE + "/google/token"
oauth.GOOGLE_USERINFO_URL = MOCK_BASE + "/google/userinfo"

# ---------------------------------------------------------------- fake SMTP

FAKE_SMTP_SENT: list = []
FAKE_SMTP_CALLS: list[dict] = []


class FakeSMTP:
    fail_next = False

    def __init__(self, host, port, timeout=None, context=None, **_kwargs):
        self.record = {"host": host, "port": port, "timeout": timeout, "tls": False, "login": None, "quit": False}
        FAKE_SMTP_CALLS.append(self.record)

    def ehlo(self):
        return 250, b"ok"

    def starttls(self, context=None):
        self.record["tls"] = True

    def login(self, user, password):
        self.record["login"] = (user, password)

    def send_message(self, msg):
        if FakeSMTP.fail_next:
            FakeSMTP.fail_next = False
            raise OSError("smtp server down for test")
        FAKE_SMTP_SENT.append(msg)

    def quit(self):
        self.record["quit"] = True

    def close(self):
        pass


email_auth.smtplib.SMTP = FakeSMTP
email_auth.smtplib.SMTP_SSL = FakeSMTP

# ---------------------------------------------------------------- helpers

CHECKS = 0
FAILURES: list[str] = []


def check(cond: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    if cond:
        print(f"  ok - {label}")
    else:
        print(f"  FAIL - {label}")
        FAILURES.append(label)


def configure_providers() -> None:
    config.GITHUB_CLIENT_ID = "gh-client"
    config.GITHUB_CLIENT_SECRET = "gh-secret"
    config.GITHUB_REDIRECT_URI = ""
    config.GOOGLE_CLIENT_ID = "g-client"
    config.GOOGLE_CLIENT_SECRET = "g-secret"
    config.GOOGLE_REDIRECT_URI = ""
    config.SMTP_HOST = "smtp.test.invalid"
    config.SMTP_PORT = 587
    config.SMTP_SSL = False
    config.SMTP_TLS = True
    config.SMTP_USER = "mailer@test.invalid"
    config.SMTP_PASSWORD = "smtp-secret"
    config.SMTP_FROM = "Vega <no-reply@example.com>"
    config.SMTP_TIMEOUT = 5
    config.PUBLIC_URL = ""


def reset_throttles(ip: str = "testclient") -> None:
    from app.security import user_throttle

    user_throttle.clear(ip)
    portal_pages._email_send_throttle.clear(ip)


def start_oauth(client: TestClient, provider: str, **params):
    query = "&".join(f"{k}={v}" for k, v in params.items())
    path = f"/auth/{provider}" + (f"?{query}" if query else "")
    resp = client.get(path, follow_redirects=False)
    if resp.status_code != 303:
        return resp, {}
    location = resp.headers.get("location", "")
    parsed = urlparse(location)
    qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    return resp, {"location": location, "path": parsed.path, "qs": qs}


def callback(client: TestClient, provider: str, *, code: str = "", state: str = "", error: str = ""):
    params = {}
    if code:
        params["code"] = code
    if state:
        params["state"] = state
    if error:
        params["error"] = error
    return client.get(f"/auth/{provider}/callback", params=params, follow_redirects=False)


def latest_code() -> str:
    assert FAKE_SMTP_SENT, "no email sent"
    msg = FAKE_SMTP_SENT[-1]
    body = msg.get_body(preferencelist=("plain",)).get_content()
    codes = re.findall(r"\b\d{6}\b", body)
    assert codes, f"no 6 digit code in email body: {body!r}"
    return codes[0]


def avatar_info(value: str):
    """Return (mime, byte_length, (width, height) or None) for a data URL avatar."""
    head, sep, payload = (value or "").partition(";base64,")
    if not sep or not head.startswith("data:image/"):
        return ("", 0, None)
    raw = base64.b64decode(payload)
    size = None
    if _PILImage is not None:
        with _PILImage.open(io.BytesIO(raw)) as img:
            size = img.size
    return (head[len("data:"):], len(raw), size)


def user_by_email(email: str):
    with session_scope() as db:
        return db.scalar(select(User).where(User.email == email))


def set_signups(allowed: bool) -> None:
    with session_scope() as db:
        runtime_settings.update(db, {"allow_signups": allowed})


def links_for(email: str) -> list[tuple[str, str]]:
    user = user_by_email(email)
    with session_scope() as db:
        rows = db.scalars(select(OAuthAccount).where(OAuthAccount.user_id == user.id).order_by(OAuthAccount.id)).all()
        return [(r.provider, r.email) for r in rows]


try:
    with TestClient(app) as client:
        # ------------------------------------------------------------ default (unconfigured) state
        print("== default state (no provider credentials) ==")
        r = client.get("/signin", follow_redirects=False)
        body = r.text
        check(r.status_code == 200, "GET /signin 200")
        check("or sign in with password" not in body, "password divider hidden when no alt methods")
        check("Continue with GitHub" not in body and "Continue with Google" not in body, "OAuth buttons hidden")
        check("/signin/email" not in body, "email button hidden")

        r = client.get("/signin/email", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=email_off", "/signin/email redirects when SMTP off")
        r = client.get("/auth/github", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=provider_off", "/auth/github redirects when GitHub off")
        r = client.get("/auth/twitter", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=provider", "unknown provider rejected")
        r = client.get("/signin?auth_error=email_off", follow_redirects=False)
        check("Email sign-in isn&#39;t configured" in r.text or "configured on this site" in r.text, "auth error shown on /signin")
        r = client.get("/signin?auth_error=some_bogus_code", follow_redirects=False)
        check("Could not complete sign-in" in r.text, "unknown auth error uses generic message")

        # ------------------------------------------------------------ configured pages
        print("== configured provider buttons ==")
        configure_providers()
        r = client.get("/signin?next=/dashboard/keys", follow_redirects=False)
        body = r.text
        check(r.status_code == 200, "GET /signin 200 with providers")
        check("Continue with GitHub" in body and "Continue with Google" in body and "Continue with email" in body, "all three methods shown")
        check("or sign in with password" in body, "password divider shown")
        check("/auth/github?next=/dashboard/keys" in body, "next carried into GitHub link")
        check("/auth/google?next=/dashboard/keys" in body, "next carried into Google link")
        check("/signin/email?next=/dashboard/keys" in body, "next carried into email link")
        check('name="next" value="/dashboard/keys"' in body, "next kept in password form")
        r = client.get("/signup?ref=REFCODE&next=/dashboard/billing", follow_redirects=False)
        body = r.text
        check("Sign up with email code" in body, "signup labels email as sign up")
        check("/auth/github?next=/dashboard/billing&amp;ref=REFCODE" in body, "ref carried into GitHub link")
        check("/auth/google?next=/dashboard/billing&amp;ref=REFCODE" in body, "ref carried into Google link")
        check("/signin/email?next=/dashboard/billing&amp;ref=REFCODE" in body, "ref carried into email link")
        r = client.get("/signin/email?next=/dashboard/keys", follow_redirects=False)
        check(r.status_code == 200 and "Send me a code" in r.text, "GET /signin/email renders")
        r = client.get("/auth/github?link=1", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/signin?next=/dashboard/account", "link without session goes to signin")

        # ------------------------------------------------------------ password signup baseline
        print("== password signup baseline ==")
        r = client.post(
            "/signup",
            data={
                "username": "normaluser",
                "email": "normal@example.com",
                "name": "Normal User",
                "password": "Password123!",
                "confirm": "Password123!",
            },
            follow_redirects=False,
        )
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "password signup works")
        me = client.get("/account/api/me").json()
        check(me["username"] == "normaluser" and me["has_password"] is True and me["linked_providers"] == [], "/me baseline")
        normal = user_by_email("normal@example.com")
        ref_code = normal.referral_code
        check(bool(ref_code), "referral code generated")
        client.post("/signout", follow_redirects=False)
        reset_throttles()
        FAKE_SMTP_SENT.clear()
        FAKE_SMTP_CALLS.clear()
        MOCK_REQUESTS.clear()

        # ------------------------------------------------------------ GitHub OAuth
        print("== GitHub OAuth ==")
        client.cookies.clear()
        resp, info = start_oauth(client, "github", next="/dashboard/keys", ref=ref_code)
        check(resp.status_code == 303 and info["path"] == "/github/authorize", "GitHub start redirects to authorize URL")
        qs = info["qs"]
        check(qs.get("client_id") == "gh-client", "authorize client_id")
        check(qs.get("redirect_uri") == "http://testserver/auth/github/callback", "authorize redirect_uri")
        check("user:email" in qs.get("scope", "") and qs.get("state"), "authorize scope + state")
        check(qs.get("allow_signup") == "true", "allow_signup set")
        state = qs["state"]

        r = callback(client, "github", code="gh-new", state="wrong-state")
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=state", "state mismatch rejected")
        check(user_by_email("octo@example.com") is None, "no user from state mismatch")
        r = client.get("/signin?auth_error=state")
        check("expired or was interrupted" in r.text, "state error text shown")

        # cancelled
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", state=info["qs"]["state"], error="access_denied")
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=cancelled", "provider cancel handled")

        # unverified email
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-unverified", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=github_email", "unverified GitHub email rejected")
        check(user_by_email("notverified@example.com") is None, "no user from unverified GitHub email")

        # token failure
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-token-bogus", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=github", "GitHub token error code")

        # explicit redirect override
        config.GITHUB_REDIRECT_URI = "https://gw.example.test/custom/gh-cb"
        resp, info = start_oauth(client, "github")
        check(info["qs"].get("redirect_uri") == "https://gw.example.test/custom/gh-cb", "explicit GitHub redirect URI used")
        config.GITHUB_REDIRECT_URI = ""

        # new account via GitHub + referral + next
        resp, info = start_oauth(client, "github", next="/dashboard/keys", ref=ref_code)
        r = callback(client, "github", code="gh-new", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/keys", "GitHub new user redirects to next")
        me = client.get("/account/api/me").json()
        check(me["username"] == "octocat" and me["email"] == "octo@example.com" and me["name"] == "Octo Cat", "GitHub profile used for new account")
        check(me["has_password"] is False, "GitHub-created account has no password")
        check(me["linked_providers"] == [{"provider": "github", "email": "octo@example.com", "created_at": me["linked_providers"][0]["created_at"]}], "GitHub link recorded")
        check(abs(me["balance_usd"] - 1.0) < 1e-9, "welcome bonus credited via GitHub")
        mime, nbytes, dims = avatar_info(me.get("avatar", ""))
        check(mime in ("image/jpeg", "image/png") and nbytes > 0, "GitHub signup auto-fills profile picture from GitHub")
        if _PILImage is not None:
            check(mime == "image/jpeg" and dims == (64, 64), "provider avatar is center-cropped to a square JPEG")
        octo = user_by_email("octo@example.com")
        check(octo.referred_by_id == normal.id, "referral attributed on GitHub signup")
        with session_scope() as db:
            txns = db.scalars(select(WalletTransaction).where(WalletTransaction.user_id == octo.id)).all()
            check(len(txns) == 1 and txns[0].kind == "bonus", "one welcome transaction for GitHub signup")
            row = db.scalar(select(OAuthAccount).where(OAuthAccount.user_id == octo.id))
            check(row is not None and row.provider == "github" and row.provider_user_id == "1001" and row.email == "octo@example.com", "OAuthAccount row matches")
        token_calls = [m for m in MOCK_REQUESTS if m["path"] == "/github/token"]
        check(token_calls and token_calls[-1]["data"].get("redirect_uri") == "http://testserver/auth/github/callback", "token exchange sends redirect_uri")
        client.post("/signout", follow_redirects=False)

        # existing account matched by verified email
        client.cookies.clear()
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-existing", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "GitHub existing login redirects")
        me = client.get("/account/api/me").json()
        check(me["username"] == "normaluser" and me["email"] == "normal@example.com", "GitHub login matched by email")
        check(me["has_password"] is True, "existing account keeps password")
        check(abs(me["balance_usd"] - 1.0) < 1e-9, "no extra bonus for existing account")
        check([p["provider"] for p in me["linked_providers"]] == ["github"], "GitHub linked to existing account")
        check(len(links_for("normal@example.com")) == 1, "single link for existing account")
        gh_mime, gh_bytes, _dims = avatar_info(me.get("avatar", ""))
        check(gh_mime.startswith("image/") and gh_bytes > 0, "GitHub login fills missing avatar on existing account")

        # a custom uploaded avatar is never overwritten by a later GitHub login
        # use a real tiny PNG that passes the API validator
        tiny_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        custom_avatar = "data:image/png;base64," + base64.b64encode(tiny_png).decode()
        r = client.put("/account/api/me", json={"name": "Normal User", "bio": "", "avatar": custom_avatar})
        check(r.status_code == 200 and r.json()["avatar"] == custom_avatar, "custom avatar saved on account")
        client.post("/signout", follow_redirects=False)
        client.cookies.clear()
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-existing", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "GitHub re-login works with custom avatar")
        me = client.get("/account/api/me").json()
        check(me["avatar"] == custom_avatar, "GitHub login keeps a custom avatar")
        client.post("/signout", follow_redirects=False)

        # blocked next
        client.cookies.clear()
        resp, info = start_oauth(client, "github", next="//evil.example")
        r = callback(client, "github", code="gh-new", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "external next blocked")
        client.post("/signout", follow_redirects=False)

        # a failed avatar download never blocks sign-in
        client.cookies.clear()
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-noavatar", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "GitHub login works when avatar download fails")
        me = client.get("/account/api/me").json()
        check(me["username"] == "noavatar" and me["avatar"] == "", "failed avatar download leaves new account avatar empty")
        client.post("/signout", follow_redirects=False)

        # ------------------------------------------------------------ Google OAuth
        print("== Google OAuth ==")
        client.cookies.clear()
        resp, info = start_oauth(client, "google", next="/dashboard/models")
        qs = info["qs"]
        check(resp.status_code == 303 and info["path"] == "/google/authorize", "Google start redirects to authorize URL")
        check(qs.get("client_id") == "g-client" and qs.get("response_type") == "code", "Google authorize params")
        check(qs.get("redirect_uri") == "http://testserver/auth/google/callback", "Google redirect_uri")
        check(set(qs.get("scope", "").split()) == {"openid", "email", "profile"}, "Google scopes")
        r = callback(client, "google", code="g-unverified", state=qs["state"])
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=google_unverified", "unverified Google email rejected")
        check(user_by_email("gunverified@example.com") is None, "no account for unverified Google email")

        resp, info = start_oauth(client, "google")
        r = callback(client, "google", code="bogus", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=google", "Google token failure handled")

        resp, info = start_oauth(client, "google")
        r = callback(client, "google", state=info["qs"]["state"], error="access_denied")
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=cancelled", "Google cancel handled")

        resp, info = start_oauth(client, "google", next="/dashboard/models")
        r = callback(client, "google", code="g-new", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/models", "Google new user redirects to next")
        me = client.get("/account/api/me").json()
        check(me["username"] == "gnew" and me["email"] == "gnew@example.com" and me["name"] == "G New", "Google profile used for new account")
        check([p["provider"] for p in me["linked_providers"]] == ["google"], "Google link recorded")
        check(me["has_password"] is False and abs(me["balance_usd"] - 1.0) < 1e-9, "Google account bonus + no password")
        gnew = user_by_email("gnew@example.com")
        client.post("/signout", follow_redirects=False)

        # same Google identity with changed email logs into same user
        client.cookies.clear()
        resp, info = start_oauth(client, "google")
        r = callback(client, "google", code="g-moved", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "Google identity login works after email change")
        me = client.get("/account/api/me").json()
        check(me["username"] == "gnew" and me["email"] == "gnew@example.com", "user keeps gateway email after provider email change")
        check(me["linked_providers"][0]["email"] == "gnew.moved@example.com", "provider link email refreshed")
        check(user_by_email("gnew.moved@example.com") is None, "no duplicate account for changed provider email")
        check(user_by_email("gnew@example.com").id == gnew.id, "same user logged in")
        client.post("/signout", follow_redirects=False)

        # Google existing account by email
        client.cookies.clear()
        resp, info = start_oauth(client, "google")
        r = callback(client, "google", code="g-existing", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "Google existing account login")
        me = client.get("/account/api/me").json()
        check(me["username"] == "normaluser", "Google matched existing account by email")
        check(sorted(p["provider"] for p in me["linked_providers"]) == ["github", "google"], "both providers linked to normal user")
        client.post("/signout", follow_redirects=False)

        # ------------------------------------------------------------ account linking / unlinking
        print("== linking providers from account ==")
        client.cookies.clear()
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-new", state=info["qs"]["state"])
        check(r.status_code == 303, "octocat logs back in")

        # a second identity from the same provider is refused while one is connected
        resp, info = start_oauth(client, "github", link="1")
        r = callback(client, "github", code="gh-link", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/account?auth_error=provider_linked", "second identity from same provider refused")
        r = client.get("/dashboard/account?auth_error=provider_linked")
        check("already has a login from that provider" in r.text, "provider-linked message shown")
        check([p for p, _ in links_for("octo@example.com")] == ["github"], "GitHub link unchanged")

        # linking an identity already owned by another user
        resp, info = start_oauth(client, "google", link="1")
        check(resp.status_code == 303 and info["qs"].get("client_id") == "g-client", "link starts OAuth with Google")
        r = callback(client, "google", code="g-existing", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/account?auth_error=already_linked", "already-linked identity rejected")
        r = client.get("/dashboard/account?auth_error=already_linked")
        check(r.status_code == 200 and "already linked to a different user" in r.text, "already-linked message on account page")

        # linking GitHub to a password account with no avatar picks up the GitHub picture
        client.cookies.clear()
        r = client.post(
            "/signup",
            data={
                "username": "linkavatar",
                "email": "linkavatar@example.com",
                "name": "Link Avatar",
                "password": "Password123!",
                "confirm": "Password123!",
            },
            follow_redirects=False,
        )
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "password signup for link-avatar fixture")
        check(client.get("/account/api/me").json()["avatar"] == "", "new password account has no avatar")
        resp, info = start_oauth(client, "github", link="1")
        r = callback(client, "github", code="gh-linkavatar", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/account?linked=github", "GitHub linked to password account")
        me = client.get("/account/api/me").json()
        la_mime, la_bytes, _la_dims = avatar_info(me.get("avatar", ""))
        check(la_mime.startswith("image/") and la_bytes > 0, "linking GitHub fills missing avatar")
        client.post("/signout", follow_redirects=False)
        client.cookies.clear()

        # log back in as octocat for the rest of the linking flow
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-new", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "octocat signs back in for linking checks")

        # link a fresh Google identity
        resp, info = start_oauth(client, "google", link="1")
        r = callback(client, "google", code="g-link", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/account?linked=google", "Google linked to signed-in account")
        r = client.get("/dashboard/account?linked=google")
        check("Google connected to your account." in r.text and "Connected as glink@example.com" in r.text, "account page shows linked Google")
        me = client.get("/account/api/me").json()
        check(sorted(p["provider"] for p in me["linked_providers"]) == ["github", "google"], "both linked on octocat")
        check(me["has_password"] is False, "octocat still passwordless")

        # unlink Google, then relink and test last_method protection
        r = client.post("/account/auth/unlink/google", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/account?unlinked=google", "unlink Google redirects")
        r = client.get("/dashboard/account?unlinked=google")
        check("Google disconnected." in r.text, "disconnect notice shown")
        me = client.get("/account/api/me").json()
        check([p["provider"] for p in me["linked_providers"]] == ["github"], "Google removed")

        r = client.post("/account/auth/unlink/github", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/account?auth_error=last_method", "last sign-in method cannot be disconnected")
        r = client.get("/dashboard/account?auth_error=last_method")
        check("at least one way to sign in" in r.text, "last-method message shown")
        check(len(links_for("octo@example.com")) == 1, "GitHub stays linked")

        # relink Google then unlink GitHub: allowed because Google remains
        resp, info = start_oauth(client, "google", link="1")
        callback(client, "google", code="g-link", state=info["qs"]["state"])
        r = client.post("/account/auth/unlink/github", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/account?unlinked=github", "GitHub can be disconnected when Google remains")
        me = client.get("/account/api/me").json()
        check([p["provider"] for p in me["linked_providers"]] == ["google"], "only Google remains")
        r = client.post("/account/auth/unlink/google", follow_redirects=False)
        check(r.headers["location"] == "/dashboard/account?auth_error=last_method", "last remaining provider cannot be disconnected")
        r = client.post("/account/auth/unlink/twitter", follow_redirects=False)
        check(r.headers["location"] == "/dashboard/account?auth_error=provider", "unknown unlink provider rejected")

        # set initial password without a current password
        r = client.post("/account/api/password", json={"current": "bogus", "new": "NewPass123!"})
        check(r.status_code == 403 and "Current password is wrong" in r.text, "non-empty current rejected on passwordless account")
        r = client.post("/account/api/password", json={"current": "", "new": "NewPass123!"})
        check(r.status_code == 200 and r.json().get("has_password") is True, "passwordless account can set a password")
        me = client.get("/account/api/me").json()
        check(me["has_password"] is True, "/me reports password set")
        r = client.post("/account/auth/unlink/google", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/account?unlinked=google", "provider can be disconnected once password exists")
        me = client.get("/account/api/me").json()
        check(me["linked_providers"] == [], "all providers disconnected after password set")
        client.post("/signout", follow_redirects=False)

        # password login still works
        client.cookies.clear()
        r = client.post(
            "/signin",
            data={"identifier": "octocat", "password": "NewPass123!", "next": "/dashboard/keys"},
            follow_redirects=False,
        )
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/keys", "password login after OAuth account")
        client.post("/signout", follow_redirects=False)

        # ------------------------------------------------------------ email sign-in codes
        print("== email code sign-in ==")
        reset_throttles()
        FAKE_SMTP_SENT.clear()
        FAKE_SMTP_CALLS.clear()
        client.cookies.clear()

        r = client.post(
            "/signin/email",
            data={"email": "not-an-email", "ref": "", "next": "/dashboard"},
            follow_redirects=False,
        )
        check(r.status_code == 422 and "Enter a valid email address" in r.text, "invalid email rejected on send")
        check(len(FAKE_SMTP_SENT) == 0, "no email sent for invalid address")

        r = client.post(
            "/signin/email",
            data={"email": "emailnew@example.com", "ref": ref_code, "next": "/dashboard/billing"},
            follow_redirects=False,
        )
        check(r.status_code == 200 and "Check your email" in r.text and "emailnew@example.com" in r.text, "verify page rendered")
        check(len(FAKE_SMTP_SENT) == 1, "one email sent")
        msg = FAKE_SMTP_SENT[0]
        check(msg["To"] == "emailnew@example.com", "email To header")
        check(parseaddr(msg["From"])[1] == "no-reply@example.com", "email From header")
        check("Vega sign-in code" in msg["Subject"], "email subject has site name")
        body_text = msg.get_body(preferencelist=("plain",)).get_content()
        html_text = msg.get_body(preferencelist=("html",)).get_content()
        code1 = latest_code()
        check(code1 in body_text and code1 in html_text, "code present in plain + html parts")
        check(bool(FAKE_SMTP_CALLS) and FAKE_SMTP_CALLS[-1]["tls"] is True, "STARTTLS used when SMTP_SSL off")
        check(FAKE_SMTP_CALLS[-1]["login"] == ("mailer@test.invalid", "smtp-secret"), "SMTP login used")
        check(FAKE_SMTP_CALLS[-1]["host"] == "smtp.test.invalid" and FAKE_SMTP_CALLS[-1]["port"] == 587, "SMTP host/port used")

        wrong = "000000" if code1 != "000000" else "000001"
        r = client.post(
            "/signin/email/verify",
            data={"email": "emailnew@example.com", "code": wrong, "next": "/dashboard/billing"},
            follow_redirects=False,
        )
        check(r.status_code == 401 and "wrong or has expired" in r.text, "wrong code rejected")
        check(client.get("/account/api/me").status_code == 401, "not signed in after wrong code")

        r = client.post(
            "/signin/email/verify",
            data={"email": "emailnew@example.com", "code": code1, "next": "/dashboard/billing"},
            follow_redirects=False,
        )
        check(r.status_code == 303 and r.headers["location"] == "/dashboard/billing", "correct code signs in and uses next")
        me = client.get("/account/api/me").json()
        check(me["username"] == "emailnew" and me["email"] == "emailnew@example.com" and me["name"] == "emailnew", "email account created")
        check(me["has_password"] is False and me["linked_providers"] == [], "email account is passwordless with no oauth links")
        check(abs(me["balance_usd"] - 1.0) < 1e-9, "welcome bonus credited via email signup")
        enew = user_by_email("emailnew@example.com")
        check(enew.referred_by_id == normal.id, "referral attributed on email signup")
        with session_scope() as db:
            check(db.scalar(select(EmailCode).where(EmailCode.email == "emailnew@example.com")) is None, "code consumed")
        client.post("/signout", follow_redirects=False)

        # replay without pending request
        r = client.post(
            "/signin/email/verify",
            data={"email": "emailnew@example.com", "code": code1, "next": "/dashboard"},
            follow_redirects=False,
        )
        check(r.status_code == 400 and "expired" in r.text, "verify without pending request rejected")
        check(client.get("/account/api/me").status_code == 401, "not signed in after replay")

        # existing account signs in by email code, no duplicate bonus
        reset_throttles()
        client.cookies.clear()
        r = client.post("/signin/email", data={"email": "normal@example.com", "ref": "", "next": ""}, follow_redirects=False)
        check(r.status_code == 200, "code send for existing account")
        code = latest_code()
        r = client.post("/signin/email/verify", data={"email": "normal@example.com", "code": code, "next": ""}, follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "existing account signs in via email code")
        me = client.get("/account/api/me").json()
        check(me["username"] == "normaluser" and abs(me["balance_usd"] - 1.0) < 1e-9, "existing account unchanged by email login")
        client.post("/signout", follow_redirects=False)

        # resend replaces the previous code
        reset_throttles()
        client.cookies.clear()
        r = client.post("/signin/email", data={"email": "resend@example.com", "ref": "", "next": ""}, follow_redirects=False)
        first = latest_code()
        r = client.post("/signin/email", data={"email": "resend@example.com", "ref": "", "next": ""}, follow_redirects=False)
        second = latest_code()
        check(r.status_code == 200, "resend renders verify page")
        if first != second:
            r = client.post("/signin/email/verify", data={"email": "resend@example.com", "code": first, "next": ""}, follow_redirects=False)
            check(r.status_code == 401, "old code rejected after resend")
        r = client.post("/signin/email/verify", data={"email": "resend@example.com", "code": second, "next": ""}, follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "new code works after resend")
        check(user_by_email("resend@example.com") is not None, "resend account created")
        client.post("/signout", follow_redirects=False)

        # expired code
        reset_throttles()
        client.cookies.clear()
        client.post("/signin/email", data={"email": "expired@example.com", "ref": "", "next": ""}, follow_redirects=False)
        expired_code = latest_code()
        with session_scope() as db:
            row = db.scalar(select(EmailCode).where(EmailCode.email == "expired@example.com"))
            row.expires_at = utcnow() - timedelta(minutes=1)
        r = client.post("/signin/email/verify", data={"email": "expired@example.com", "code": expired_code, "next": ""}, follow_redirects=False)
        check(r.status_code == 401 and "wrong or has expired" in r.text, "expired code rejected")
        check(user_by_email("expired@example.com") is None, "no account from expired code")

        # attempt cap
        reset_throttles()
        client.cookies.clear()
        client.post("/signin/email", data={"email": "attempts@example.com", "ref": "", "next": ""}, follow_redirects=False)
        good_code = latest_code()
        bad_code = "000000" if good_code != "000000" else "000001"
        for _ in range(5):
            client.post("/signin/email/verify", data={"email": "attempts@example.com", "code": bad_code, "next": ""}, follow_redirects=False)
        r = client.post("/signin/email/verify", data={"email": "attempts@example.com", "code": good_code, "next": ""}, follow_redirects=False)
        check(r.status_code == 401, "code disabled after 5 wrong guesses")
        check(user_by_email("attempts@example.com") is None, "no account after attempt cap")
        reset_throttles()

        # SMTP failure surfaces friendly error
        client.cookies.clear()
        count_before = len(FAKE_SMTP_SENT)
        FakeSMTP.fail_next = True
        r = client.post("/signin/email", data={"email": "smtpfail@example.com", "ref": "", "next": ""}, follow_redirects=False)
        check(r.status_code == 502 and "Could not send the sign-in email" in r.text, "SMTP failure shows send error")
        check(len(FAKE_SMTP_SENT) == count_before, "no message recorded on SMTP failure")

        # verify with a different pending email in session is rejected
        reset_throttles()
        client.cookies.clear()
        client.post("/signin/email", data={"email": "one@example.com", "ref": "", "next": ""}, follow_redirects=False)
        one_code = latest_code()
        r = client.post("/signin/email/verify", data={"email": "two@example.com", "code": one_code, "next": ""}, follow_redirects=False)
        check(r.status_code == 400, "verify email mismatch vs pending rejected")
        check(user_by_email("two@example.com") is None and user_by_email("one@example.com") is None, "no account from mismatched pending email")
        reset_throttles()

        # ------------------------------------------------------------ signups paused + suspended
        print("== paused signups & suspended users ==")
        set_signups(False)
        client.cookies.clear()
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-new2", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=signups_paused", "new GitHub signup blocked when paused")
        check(user_by_email("paused@example.com") is None, "no account created while paused")

        reset_throttles()
        client.cookies.clear()
        client.post("/signin/email", data={"email": "pausedemail@example.com", "ref": "", "next": ""}, follow_redirects=False)
        paused_code = latest_code()
        r = client.post("/signin/email/verify", data={"email": "pausedemail@example.com", "code": paused_code, "next": ""}, follow_redirects=False)
        check(r.status_code == 403 and "temporarily paused" in r.text, "new email signup blocked when paused")
        check(user_by_email("pausedemail@example.com") is None, "no account created via email while paused")

        # existing users still sign in while paused
        reset_throttles()
        client.cookies.clear()
        client.post("/signin/email", data={"email": "normal@example.com", "ref": "", "next": ""}, follow_redirects=False)
        code = latest_code()
        r = client.post("/signin/email/verify", data={"email": "normal@example.com", "code": code, "next": ""}, follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "existing email user can sign in while paused")
        client.post("/signout", follow_redirects=False)
        client.cookies.clear()
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-existing", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "existing GitHub user can sign in while paused")
        client.post("/signout", follow_redirects=False)
        set_signups(True)

        # create suspended account then block both OAuth and email sign-in
        client.cookies.clear()
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-suspend", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/dashboard", "suspend fixture account created")
        with session_scope() as db:
            susp = db.scalar(select(User).where(User.email == "susp@example.com"))
            susp.status = "suspended"
        client.post("/signout", follow_redirects=False)
        client.cookies.clear()
        resp, info = start_oauth(client, "github")
        r = callback(client, "github", code="gh-suspend", state=info["qs"]["state"])
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=suspended", "suspended GitHub user blocked")
        check(client.get("/account/api/me").status_code == 401, "no session for suspended user")

        reset_throttles()
        client.cookies.clear()
        client.post("/signin/email", data={"email": "susp@example.com", "ref": "", "next": ""}, follow_redirects=False)
        susp_code = latest_code()
        r = client.post("/signin/email/verify", data={"email": "susp@example.com", "code": susp_code, "next": ""}, follow_redirects=False)
        check(r.status_code == 403 and "suspended" in r.text, "suspended email user blocked")
        check(client.get("/account/api/me").status_code == 401, "no session for suspended email user")

        # ------------------------------------------------------------ misc provider/api edges
        print("== misc ==")
        # OAuth disabled after being configured
        config.GOOGLE_CLIENT_ID = ""
        client.cookies.clear()
        resp, info = start_oauth(client, "google")
        check(resp.status_code == 303 and resp.headers["location"] == "/signin?auth_error=provider_off", "disabled Google start redirects with error")
        config.GOOGLE_CLIENT_ID = "g-client"
        r = client.get("/auth/google/callback?code=x", follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/signin?auth_error=state", "callback without state rejected")
        check(client.get("/signin?auth_error=cancelled").status_code == 200, "cancelled error page renders")

        # password change for existing password user still requires current
        client.cookies.clear()
        r = client.post("/signin", data={"identifier": "normaluser", "password": "Password123!", "next": ""}, follow_redirects=False)
        check(r.status_code == 303, "normal password login works")
        r = client.post("/account/api/password", json={"current": "wrong", "new": "AnotherPass123!"})
        check(r.status_code == 403, "wrong current password rejected")
        r = client.post("/account/api/password", json={"current": "Password123!", "new": "AnotherPass123!"})
        check(r.status_code == 200, "password change with correct current works")
        client.post("/signout", follow_redirects=False)

        # admin session remains separate from portal session
        client.cookies.clear()
        r = client.post("/login", data={"username": "admin", "password": "AdminTestPassword123!"}, follow_redirects=False)
        check(r.status_code == 303 and r.headers["location"] == "/admin", "admin login works with auth changes")
        r = client.get("/account/api/me")
        check(r.status_code == 401, "admin session is not a portal session")
        r = client.get("/admin", follow_redirects=False)
        check(r.status_code == 200, "admin page still accessible")
finally:
    httpd.shutdown()

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILED out of {CHECKS}:")
    for f in FAILURES:
        print("  -", f)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)
print(f"ALL AUTH TESTS PASSED ({CHECKS} checks)")
shutil.rmtree(TMP, ignore_errors=True)
print("cleanup done (temp data dir removed; live data untouched)")
