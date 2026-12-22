#!/usr/bin/env python
"""License and branding tests: Apache 2.0 + mandatory Vega identity on every interface.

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
TMP = Path(tempfile.mkdtemp(prefix="vega-branding-test-"))
DATA = TMP / "data"
DATA.mkdir(parents=True)

os.environ["GATEWAY_DATA_DIR"] = str(DATA)
os.environ["GATEWAY_SECRET_KEY"] = "test-secret-key-for-branding-suite-0123456789abcdef"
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

from app import config  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.services import runtime_settings  # noqa: E402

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


def has_attribution(html: str) -> bool:
    return (
        'class="vega-attrib"' in html
        and "Powered by" in html
        and "<strong>Vega</strong>" in html
        and config.VEGA_REPO_URL in html
    )


def has_logo(html: str) -> bool:
    return 'class="brand-mark vega-mark"' in html and 'class="vega-v"' in html


try:
    print("== license files and constants")
    license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    notice_text = (ROOT / "NOTICE").read_text(encoding="utf-8")
    attribution_text = (ROOT / "ATTRIBUTION.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")

    check(license_text.lstrip().startswith("Apache License"), "LICENSE starts with the Apache License")
    check("Version 2.0, January 2004" in license_text, "LICENSE is Apache License 2.0")
    check("VEGA ADDITIONAL ATTRIBUTION AND BRAND-RETENTION TERMS" in license_text, "LICENSE carries the additional Vega terms")
    check(config.VEGA_NAME == "Vega", "Vega brand name constant is fixed")
    check(config.VEGA_REPO_URL == "https://github.com/Kae1en/vega", "Vega repository URL constant is the canonical repo")
    for name, text in (("LICENSE", license_text), ("NOTICE", notice_text), ("ATTRIBUTION.md", attribution_text)):
        check(config.VEGA_REPO_URL in text, f"{name} links to the Vega repository")
        check("Powered by Vega" in text or "Powered by" in text, f"{name} requires Powered by Vega")
        check("logo" in text.lower(), f"{name} requires the Vega logo")
    check("MIT License" not in license_text and "MIT License" not in readme and "MIT License" not in contributing, "MIT references are gone")
    check("Apache License 2.0" in readme and config.VEGA_REPO_URL in readme, "README documents Apache 2.0 and the repository")
    check("Apache License, Version 2.0" in contributing, "CONTRIBUTING documents the new license")

    image_licenses = ROOT / "docs" / "IMAGE-LICENSES.md"
    check(image_licenses.is_file(), "docs/IMAGE-LICENSES.md exists")
    image_text = image_licenses.read_text(encoding="utf-8") if image_licenses.is_file() else ""
    check("Apache License, Version 2.0" in image_text and config.VEGA_REPO_URL in image_text, "image license names Apache 2.0 and the repository")
    check("fictional" in image_text.lower() and "Powered by Vega" in image_text, "image license covers demo data and attribution")
    check("docs/IMAGE-LICENSES.md" in readme and "docs/SCREENSHOTS.md" in readme, "README links the screenshot gallery and image license")
    check((ROOT / "docs" / "assets" / "banner.webp").is_file() and "docs/assets/banner.webp" in readme, "README shows the banner image")
    gallery = (ROOT / "docs" / "SCREENSHOTS.md").read_text(encoding="utf-8") if (ROOT / "docs" / "SCREENSHOTS.md").is_file() else ""
    shots = re.findall(r"screenshots/([a-z0-9-]+\.webp)", gallery)
    check(len(shots) >= 40 and all((ROOT / "docs" / "screenshots" / s).is_file() for s in shots), "gallery screenshots exist")
    check("public-home.webp" in gallery and "admin-dashboard.webp" in gallery and "mobile-admin.webp" in gallery, "gallery covers public, admin and mobile UI")

    print("== source templates and CSS")
    for name in ("public_base.html", "portal_base.html", "base.html", "portal_auth_base.html", "login.html", "_app_topbar.html"):
        src = (ROOT / "app" / "templates" / name).read_text(encoding="utf-8")
        has_attrib = "_vega_attrib.html" in src or "_app_topbar.html" in src
        check(has_attrib, f"{name} includes the Vega attribution")
    for name in ("public_base.html", "portal_base.html", "base.html", "login.html", "_app_topbar.html"):
        src = (ROOT / "app" / "templates" / name).read_text(encoding="utf-8")
        check("_vega_mark.html" in src, f"{name} uses the Vega logo mark")
    css = (ROOT / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")
    check(not re.search(r"\.vega-attrib\s*\{[^}]*display\s*:\s*none", css), "CSS does not hide the attribution pill")
    check(not re.search(r"\.vega-attrib\s*\{[^}]*visibility\s*:\s*hidden", css), "CSS does not make the attribution invisible")
    check(not re.search(r"\.vega-attrib\s*\{[^}]*opacity\s*:\s*0(?![.\d])", css), "CSS does not zero the attribution opacity")

    with TestClient(app) as client:
        print("== logo asset")
        r = client.get("/static/img/vega-logo.svg")
        check(r.status_code == 200 and "image/svg+xml" in r.headers.get("content-type", ""), "Vega logo SVG is served locally")
        check("<svg" in r.text and "#5b5bf0" in r.text, "Vega logo SVG has the brand mark")

        print("== public and auth pages")
        for path in ("/", "/models", "/chat", "/docs", "/signin", "/signup", "/login"):
            r = client.get(path)
            check(r.status_code == 200, f"{path} loads")
            check(has_attribution(r.text), f"{path} shows Powered by Vega with the repo link")
            check(has_logo(r.text), f"{path} shows the Vega logo mark")
            check("img/vega-logo.svg" in r.text, f"{path} uses the Vega favicon")
            if path.startswith("/login") or path.startswith("/signin") or path.startswith("/signup"):
                tools = re.search(r'<div class="auth-tools">(.*?)</div>', r.text, re.S)
                check(bool(tools) and has_attribution(tools.group(1)), f"{path} keeps attribution in the top auth bar")
            else:
                header = re.search(r'<header class="pub-top">(.*?)</header>', r.text, re.S)
                check(bool(header) and has_attribution(header.group(1)), f"{path} keeps attribution in the top header")
                check(bool(header) and has_logo(header.group(1)), f"{path} keeps the Vega logo in the top header")

        r = client.get("/")
        footer = re.search(r'<footer class="pub-foot">(.*?)</footer>', r.text, re.S)
        check(bool(footer) and config.VEGA_REPO_URL in footer.group(1) and "Powered by Vega" in footer.group(1), "public footer links the Vega repository")

        print("== admin panel")
        r = client.post("/login", data={"username": "admin", "password": "AdminTestPassword123!"}, follow_redirects=False)
        check(r.status_code == 303, "admin can sign in")
        r = client.get("/admin")
        check(r.status_code == 200, "admin panel loads")
        check(has_attribution(r.text) and has_logo(r.text), "admin panel shows the Vega logo and attribution")
        topbar = re.search(r'<header class="app-topbar">(.*?)</header>', r.text, re.S)
        check(bool(topbar) and has_attribution(topbar.group(1)), "admin top bar keeps the attribution")
        check("Powered by Vega · GitHub" in r.text, "admin sidebar links Powered by Vega")

        print("== customer portal")
        portal = TestClient(app)
        r = portal.post(
            "/signup",
            data={
                "username": "branduser",
                "email": "branduser@example.com",
                "name": "Brand User",
                "password": "PortalPass123!",
                "confirm": "PortalPass123!",
                "ref": "",
                "next": "/dashboard",
            },
            follow_redirects=False,
        )
        check(r.status_code == 303, "portal signup works")
        r = portal.get("/dashboard")
        check(r.status_code == 200, "portal dashboard loads")
        check(has_attribution(r.text) and has_logo(r.text), "portal dashboard shows the Vega logo and attribution")
        topbar = re.search(r'<header class="app-topbar">(.*?)</header>', r.text, re.S)
        check(bool(topbar) and has_attribution(topbar.group(1)), "portal top bar keeps the attribution")
        check("Powered by Vega · GitHub" in r.text, "portal sidebar links Powered by Vega")

        print("== rebranding keeps Vega identity")
        with session_scope() as db:
            runtime_settings.update(db, {"site_name": "Acme Gateway"})
        anon = TestClient(app)
        for path in ("/", "/signin", "/login"):
            r = anon.get(path)
            check(r.status_code == 200, f"rebranded {path} loads")
            check("Acme Gateway" in r.text, f"rebranded {path} shows the new site name")
            check(has_attribution(r.text), f"rebranded {path} still shows Powered by Vega")
            check(has_logo(r.text), f"rebranded {path} still shows the Vega logo")
            check(config.VEGA_REPO_URL in r.text, f"rebranded {path} still links the Vega repo")
        r = anon.get("/")
        header = re.search(r'<header class="pub-top">(.*?)</header>', r.text, re.S)
        check(bool(header) and has_attribution(header.group(1)) and has_logo(header.group(1)), "rebranded top header keeps Vega logo and attribution")
        with session_scope() as db:
            runtime_settings.update(db, {"site_name": "Vega"})
        r = anon.get("/")
        check("Vega" in r.text and has_attribution(r.text), "site name can be restored")
finally:
    pass

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILED out of {CHECKS}:")
    for f in FAILURES:
        print("  -", f)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)
print(f"ALL BRANDING TESTS PASSED ({CHECKS} checks)")
shutil.rmtree(TMP, ignore_errors=True)
print("cleanup done (temp data dir removed; live data untouched)")
