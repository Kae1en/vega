#!/usr/bin/env python
"""Security regression tests: headers/CSP, CSRF, body caps, session invalidation and header validation.

Runs against a throwaway SQLite DB in a temp directory. Never touches the live data dir.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="vega-security-test-"))
DATA = TMP / "data"
DATA.mkdir(parents=True)

os.environ["GATEWAY_DATA_DIR"] = str(DATA)
os.environ["GATEWAY_SECRET_KEY"] = "test-secret-key-for-security-suite-0123456789abcdef"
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
from app.models import User  # noqa: E402
from app.routers import portal_pages  # noqa: E402
from app.security import login_throttle, user_throttle  # noqa: E402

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


def reset_throttles() -> None:
    for key in ("testclient", "signup:testclient"):
        login_throttle.clear(key)
        user_throttle.clear(key)
        portal_pages._email_send_throttle.clear(key)


def has_hardening_headers(resp) -> bool:
    h = resp.headers
    return (
        h.get("x-content-type-options") == "nosniff"
        and h.get("x-frame-options") == "DENY"
        and h.get("referrer-policy") == "same-origin"
        and "camera=()" in h.get("permissions-policy", "")
        and "default-src 'self'" in h.get("content-security-policy", "")
    )


try:
    with TestClient(app) as client:
        print("== security headers and CSP")
        r = client.get("/")
        check(r.status_code == 200, "home page loads")
        check(has_hardening_headers(r), "home page has hardening headers")
        csp = r.headers.get("content-security-policy", "")
        check("object-src 'none'" in csp and "frame-ancestors 'none'" in csp and "base-uri 'self'" in csp, "CSP restricts objects, framing and base URI")
        m = re.search(r"script-src 'self' 'nonce-([^']+)'", csp)
        nonce = m.group(1) if m else ""
        check(bool(nonce), "CSP sets a per-request script nonce")
        check(f'<script nonce="{nonce}">' in r.text, "inline script carries the request nonce")
        check("fonts.googleapis" not in r.text and "fonts.gstatic" not in r.text, "no Google Fonts CDN links")
        check("onchange=" not in r.text and "onclick=" not in r.text, "no inline event handlers in page HTML")

        r2 = client.get("/")
        csp2 = r2.headers.get("content-security-policy", "")
        m2 = re.search(r"script-src 'self' 'nonce-([^']+)'", csp2)
        check(bool(m2) and m2.group(1) != nonce, "nonce changes between requests")

        r = client.get("/login")
        check(r.status_code == 200 and has_hardening_headers(r), "login page has hardening headers")
        check(r.headers.get("cache-control") == "no-store", "auth pages are not cached")
        check("nonce=" in r.text, "login inline script uses a nonce")
        r = client.get("/static/js/common.js")
        check(r.status_code == 200 and r.headers.get("cache-control") == "no-cache", "static assets are revalidated")

        print("== CSRF origin checks")
        r = client.post(
            "/login",
            data={"username": "admin", "password": "wrong"},
            headers={"Origin": "http://evil.example"},
            follow_redirects=False,
        )
        check(r.status_code == 403 and r.json().get("error", {}).get("code") == "csrf_failed", "cross-origin POST rejected")
        check(has_hardening_headers(r), "CSRF rejection still carries hardening headers")
        r = client.post(
            "/login",
            data={"username": "admin", "password": "wrong"},
            headers={"Referer": "http://evil.example/attack"},
            follow_redirects=False,
        )
        check(r.status_code == 403 and r.json().get("error", {}).get("code") == "csrf_failed", "cross-origin Referer rejected")
        r = client.post(
            "/login",
            data={"username": "admin", "password": "wrong"},
            headers={"Origin": "null"},
            follow_redirects=False,
        )
        check(r.status_code == 403, "null Origin rejected")
        r = client.post(
            "/login",
            data={"username": "admin", "password": "wrong"},
            headers={"Origin": "http://testserver"},
            follow_redirects=False,
        )
        check(r.status_code == 401, "same-origin POST passes CSRF and reaches the route")
        r = client.post(
            "/login",
            data={"username": "admin", "password": "wrong"},
            headers={"Referer": "http://testserver/login"},
            follow_redirects=False,
        )
        check(r.status_code == 401, "same-origin Referer passes CSRF")
        r = client.post(
            "/v1/search",
            json={"query": "hello"},
            headers={"Origin": "http://evil.example"},
            follow_redirects=False,
        )
        check(r.status_code == 401 and r.json().get("error", {}).get("code") == "missing_api_key", "/v1 routes are exempt from cookie CSRF checks")
        reset_throttles()

        print("== request body limits")
        old_limit = config.MAX_BODY_BYTES
        config.MAX_BODY_BYTES = 1024
        try:
            r = client.post(
                "/login",
                content=b"x" * 2048,
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
            check(r.status_code == 413 and r.json().get("error", {}).get("code") == "body_too_large", "declared oversized body rejected with 413")
            check(has_hardening_headers(r), "413 response carries hardening headers")

            def big_chunks():
                yield b"a" * 600
                yield b"b" * 600

            r = client.post(
                "/login",
                content=big_chunks(),
                headers={"content-type": "application/x-www-form-urlencoded"},
            )
            check(r.status_code == 413 and r.json().get("error", {}).get("code") == "body_too_large", "chunked oversized body rejected with 413")

            def small_chunks():
                yield b"username=admin&"
                yield b"password=wrong"

            r = client.post(
                "/login",
                content=small_chunks(),
                headers={"content-type": "application/x-www-form-urlencoded"},
                follow_redirects=False,
            )
            check(r.status_code == 401, "chunked body under the limit reaches the route")
            reset_throttles()

            r = client.post(
                "/v1/search",
                content=b"x" * 2048,
                headers={"content-type": "application/json"},
            )
            check(r.status_code == 413 and r.json().get("error", {}).get("code") == "body_too_large", "/v1/search body is capped before parsing")
        finally:
            config.MAX_BODY_BYTES = old_limit

        print("== open redirect protection")
        r = client.get("/language?lang=es&next=//evil.example/x", follow_redirects=False)
        check(r.status_code == 303 and r.headers.get("location") == "/", "protocol-relative next is rejected")
        r = client.get("/language?lang=es&next=/%5Cevil.example", follow_redirects=False)
        check(r.status_code == 303 and r.headers.get("location") == "/", "backslash next is rejected")
        r = client.get("/language?lang=es&next=/models", follow_redirects=False)
        check(r.status_code == 303 and r.headers.get("location") == "/models", "local next still works")

        print("== admin session invalidation")
        r = client.post(
            "/login",
            data={"username": "admin", "password": "AdminTestPassword123!"},
            follow_redirects=False,
        )
        check(r.status_code == 303 and r.headers.get("location") == "/admin", "admin login works")
        old_cookie = client.cookies.get("gw_session")
        check(bool(old_cookie), "admin session cookie issued")
        other_admin = TestClient(app)
        other_admin.cookies.set("gw_session", old_cookie)
        check(other_admin.get("/admin/api/settings").status_code == 200, "second admin session valid before password change")

        r = client.post("/admin/api/password", json={"current": "wrong", "new": "NewAdminPassword456!"})
        check(r.status_code == 403, "admin password change requires current password")
        r = client.post("/admin/api/password", json={"current": "AdminTestPassword123!", "new": "NewAdminPassword456!"})
        check(r.status_code == 200, "admin password change succeeds")
        check(client.get("/admin/api/settings").status_code == 200, "current admin session stays valid")
        check(other_admin.get("/admin/api/settings").status_code == 401, "other admin session invalidated")
        fresh = TestClient(app)
        r = fresh.post("/login", data={"username": "admin", "password": "AdminTestPassword123!"}, follow_redirects=False)
        check(r.status_code == 401, "old admin password rejected")
        reset_throttles()
        r = fresh.post("/login", data={"username": "admin", "password": "NewAdminPassword456!"}, follow_redirects=False)
        check(r.status_code == 303, "new admin password accepted")
        fresh.cookies.clear()

        print("== upstream header validation")
        bad_headers = [
            {"Authorization": "Bearer injected"},
            {"X-Test": "ok\r\nX-Injected: 1"},
        ]
        for headers in bad_headers:
            r = client.post(
                "/admin/api/channels",
                json={
                    "name": "bad-header-channel",
                    "provider": "custom",
                    "base_url": "https://example.com/v1",
                    "api_key": "k",
                    "models": ["m"],
                    "extra_headers": headers,
                },
            )
            check(r.status_code == 422, f"unsafe extra_headers rejected: {list(headers)[0]}")

        print("== relay body cap with a valid key")
        r = client.post("/admin/api/tokens", json={"name": "security-test"})
        check(r.status_code == 201 and r.json().get("key", "").startswith("sk-gw-"), "admin can create an API key")
        api_key = r.json().get("key", "")
        config.MAX_BODY_BYTES = 1024
        try:
            r = client.post(
                "/v1/chat/completions",
                content=b"x" * 2048,
                headers={"content-type": "application/json", "Authorization": "Bearer " + api_key},
            )
            check(r.status_code == 413 and r.json().get("error", {}).get("code") == "body_too_large", "relay rejects declared oversized body")
        finally:
            config.MAX_BODY_BYTES = old_limit

        print("== portal session invalidation")
        portal = TestClient(app)
        r = portal.post(
            "/signup",
            data={
                "username": "secuser",
                "email": "secuser@example.com",
                "name": "Sec User",
                "password": "PortalPass123!",
                "confirm": "PortalPass123!",
                "ref": "",
                "next": "/dashboard",
            },
            follow_redirects=False,
        )
        check(r.status_code == 303 and r.headers.get("location") == "/dashboard", "portal signup works")
        old_portal = portal.cookies.get("gw_session")
        other_portal = TestClient(app)
        other_portal.cookies.set("gw_session", old_portal)
        check(other_portal.get("/account/api/me").status_code == 200, "second portal session valid before password change")
        r = portal.post("/account/api/password", json={"current": "PortalPass123!", "new": "PortalPass456!"})
        check(r.status_code == 200, "portal password change succeeds")
        check(portal.get("/account/api/me").status_code == 200, "current portal session stays valid")
        check(other_portal.get("/account/api/me").status_code == 401, "other portal session invalidated")
        with session_scope() as db:
            user = db.scalar(select(User).where(User.username == "secuser"))
            uid = user.id if user else 0
        r = client.post(f"/admin/api/users/{uid}/status", json={"status": "suspended"})
        check(r.status_code == 200, "admin can suspend a portal user")
        check(portal.get("/account/api/me").status_code == 401, "suspended portal session rejected")
        r = client.post("/admin/api/users/%d/password" % uid, json={"new": "AdminResetPass789!"})
        check(r.status_code == 200, "admin can reset a portal password")
        r = client.post(f"/admin/api/users/{uid}/status", json={"status": "active"})
        check(r.status_code == 200, "admin can reactivate a portal user")
        fresh_portal = TestClient(app)
        r = fresh_portal.post(
            "/signin",
            data={"identifier": "secuser", "password": "AdminResetPass789!", "next": ""},
            follow_redirects=False,
        )
        check(r.status_code == 303, "reactivated user signs in with reset password")
        check(fresh_portal.get("/account/api/me").status_code == 200, "new portal session after reset is valid")
        check(portal.get("/account/api/me").status_code == 401, "old portal session stays invalid after reset")
finally:
    pass

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILED out of {CHECKS}:")
    for f in FAILURES:
        print("  -", f)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)
print(f"ALL SECURITY TESTS PASSED ({CHECKS} checks)")
shutil.rmtree(TMP, ignore_errors=True)
print("cleanup done (temp data dir removed; live data untouched)")
