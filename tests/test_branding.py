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
    """Minimal bottom attribution: logo + Powered by Vega + icon-only repo link."""
    return (
        'class="vega-attrib"' in html
        and "Powered by" in html
        and "<strong>Vega</strong>" in html
        and 'class="vega-gh-link"' in html
        and html.count(config.VEGA_REPO_URL) >= 2
        and "img/vega-logo.png" in html
    )


def has_logo(html: str) -> bool:
    return 'class="brand-mark vega-mark"' in html and 'class="vega-mark-img"' in html and "img/vega-logo.png" in html


def has_icon_only_repo_link(html: str) -> bool:
    """The GitHub link is icon-only: no 'GitHub' or repo URL as visible text."""
    gh = re.search(r'<a class="vega-gh-link"[^>]*>(.*?)</a>', html, re.S)
    if not gh:
        return False
    inner = re.sub(r"<svg.*?</svg>", "", gh.group(1), flags=re.S).strip()
    return inner == "" and config.VEGA_REPO_URL in gh.group(0) and "aria-label=" in gh.group(0)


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
    check("Non-removable top header identity" not in license_text, "LICENSE no longer requires a top-header attribution plaque")
    check("bottom of the page" in license_text and "icon-only" in license_text, "LICENSE requires bottom attribution and allows an icon-only repo link")
    check(config.VEGA_NAME == "Vega", "Vega brand name constant is fixed")
    check(config.VEGA_REPO_URL == "https://github.com/Kae1en/vega", "Vega repository URL constant is the canonical repo")
    for name, text in (("LICENSE", license_text), ("NOTICE", notice_text), ("ATTRIBUTION.md", attribution_text)):
        check(config.VEGA_REPO_URL in text, f"{name} links to the Vega repository")
        check("Powered by Vega" in text or "Powered by" in text, f"{name} requires Powered by Vega")
        check("logo" in text.lower(), f"{name} requires the Vega logo")
    check("MIT License" not in license_text and "MIT License" not in readme and "MIT License" not in contributing, "MIT references are gone")
    check("Apache License 2.0" in readme and config.VEGA_REPO_URL in readme, "README documents Apache 2.0 and the repository")
    check("Apache License, Version 2.0" in contributing, "CONTRIBUTING documents the new license")
    check("attribution plaque" not in readme and "attribution pill" not in contributing, "README/CONTRIBUTING use the new bottom-attribution wording")

    image_licenses = ROOT / "docs" / "IMAGE-LICENSES.md"
    check(image_licenses.is_file(), "docs/IMAGE-LICENSES.md exists")
    image_text = image_licenses.read_text(encoding="utf-8") if image_licenses.is_file() else ""
    check("Apache License, Version 2.0" in image_text and config.VEGA_REPO_URL in image_text, "image license names Apache 2.0 and the repository")
    check("fictional" in image_text.lower() and "Powered by Vega" in image_text, "image license covers demo data and attribution")
    check("docs/IMAGE-LICENSES.md" in readme and "docs/SCREENSHOTS.md" in readme, "README links the screenshot gallery and image license")
    check((ROOT / "docs" / "assets" / "banner.webp").is_file() and "docs/assets/banner.webp" in readme, "README shows the banner image")

    brand_doc = ROOT / "docs" / "BRAND.md"
    check(brand_doc.is_file(), "docs/BRAND.md exists")
    brand_text = brand_doc.read_text(encoding="utf-8") if brand_doc.is_file() else ""
    check(
        "docs/BRAND.md" in readme and "docs/assets/brand-sheet.webp" in readme,
        "README links the brand guide and brand sheet",
    )
    check(
        (ROOT / "docs" / "assets" / "brand-sheet.webp").is_file()
        and (ROOT / "docs" / "assets" / "vega-logo.png").is_file(),
        "brand sheet and docs logo assets exist",
    )
    check(
        "vega-logo.png" in brand_text and "vega-favicon.png" in brand_text
        and "vega-touch-icon.png" in brand_text and "Powered by Vega" in brand_text,
        "brand guide covers logo, favicon, touch icon and attribution",
    )
    check(
        "four-point" in brand_text.lower() and "orbital" in brand_text.lower()
        and "winged" not in brand_text.lower()
        and "Space Grotesk" in brand_text and "Tabler" in brand_text,
        "brand guide describes the four-point orbital logo and local fonts/icons",
    )
    check(
        "#070516" in brand_text and "#C9963A" in brand_text and "Playfair Display" in brand_text,
        "brand guide documents palette and typography",
    )
    check(
        "Apache License, Version 2.0" in brand_text and config.VEGA_REPO_URL in brand_text,
        "brand guide names license and repository",
    )
    check(
        "brand sheet" in image_text.lower() and "vega-logo.png" in image_text and "touch icon" in image_text.lower(),
        "image license covers logo and brand assets",
    )
    app_logo = (ROOT / "app" / "static" / "img" / "vega-logo.png")
    docs_logo = ROOT / "docs" / "assets" / "vega-logo.png"
    check(
        docs_logo.is_file() and app_logo.read_bytes().startswith(b"\x89PNG") and docs_logo.read_bytes().startswith(b"\x89PNG"),
        "Vega logo is a PNG and the docs copy exists",
    )
    check(not (ROOT / "app" / "static" / "img" / "vega-logo.svg").exists(), "obsolete V-tile SVG logo is removed")
    check((ROOT / "app" / "static" / "img" / "vega-favicon.png").is_file(), "Vega PNG favicon exists")
    check((ROOT / "app" / "static" / "img" / "vega-touch-icon.png").is_file(), "Vega touch icon exists")
    third_party = ROOT / "docs" / "THIRD-PARTY.md"
    third_text = third_party.read_text(encoding="utf-8") if third_party.is_file() else ""
    check(third_party.is_file() and "OFL" in third_text and "Tabler Icons" in third_text and "MIT" in third_text,
        "third-party font and icon licenses are documented")
    check("THIRD-PARTY.md" in brand_text and "THIRD-PARTY.md" in readme, "BRAND and README link third-party licenses")
    gallery = (ROOT / "docs" / "SCREENSHOTS.md").read_text(encoding="utf-8") if (ROOT / "docs" / "SCREENSHOTS.md").is_file() else ""
    shots = re.findall(r"screenshots/([a-z0-9-]+\.webp)", gallery)
    check(len(shots) >= 40 and all((ROOT / "docs" / "screenshots" / s).is_file() for s in shots), "gallery screenshots exist")
    check("public-home.webp" in gallery and "admin-dashboard.webp" in gallery and "mobile-admin.webp" in gallery, "gallery covers public, admin and mobile UI")

    print("== source templates and CSS")
    for name in ("public_base.html", "portal_base.html", "base.html", "portal_auth_base.html", "login.html"):
        src = (ROOT / "app" / "templates" / name).read_text(encoding="utf-8")
        check("_vega_attrib.html" in src, f"{name} includes the bottom Vega attribution")
        check('href="#i-' in src or "_icons.html" in src, f"{name} loads the local icon sprite")
        check("vega-logo.svg" not in src and "vega-favicon.png" in src, f"{name} uses the PNG favicon")
        check("fonts.googleapis" not in src and "cdn." not in src, f"{name} has no CDN references")
    topbar_src = (ROOT / "app" / "templates" / "_app_topbar.html").read_text(encoding="utf-8")
    check("_vega_attrib.html" not in topbar_src and "Powered by" not in topbar_src, "app top bar has no attribution plaque")
    public_base_src = (ROOT / "app" / "templates" / "public_base.html").read_text(encoding="utf-8")
    pub_header_src = public_base_src.split('<header class="pub-top">')[1].split("</header>")[0]
    check("_vega_mark.html" in public_base_src and 'class="pub-foot-brand"' in public_base_src,
          "public footer brand block uses the Vega logo mark")
    check("_vega_mark.html" not in pub_header_src and "vega-mark-img" not in pub_header_src,
          "public top header has no Vega logo mark")
    for name in ("_app_topbar.html", "portal_base.html", "base.html", "login.html",
                 "portal_auth_base.html", "portal_signin.html", "portal_signup.html",
                 "portal_email_signin.html", "portal_email_verify.html"):
        src = (ROOT / "app" / "templates" / name).read_text(encoding="utf-8")
        check("_vega_mark.html" not in src and "vega-mark-img" not in src,
              f"{name} has no top/auth/sidebar Vega logo mark")
    for name in ("portal_base.html", "base.html", "login.html", "portal_auth_base.html"):
        src = (ROOT / "app" / "templates" / name).read_text(encoding="utf-8")
        check("vega-touch-icon.png" in src and 'name="theme-color"' in src, f"{name} sets the touch icon and theme color")
    for name in ("base.html", "portal_base.html"):
        src = (ROOT / "app" / "templates" / name).read_text(encoding="utf-8")
        check('class="app-foot"' in src and "_vega_attrib.html" in src, f"{name} places attribution in the bottom app footer")
        check("vega-side-link" not in src and "Powered by" not in src, f"{name} sidebar has no attribution link")
        check('include "_icons.html"' in src, f"{name} includes the local icon sprite")
    css = (ROOT / "app" / "static" / "css" / "app.css").read_text(encoding="utf-8")
    check("--brand-serif" in css and "Playfair Display" in css, "CSS defines the serif brand wordmark stack")
    check("@font-face" in css and "../fonts/space-grotesk.woff2" in css and "../fonts/jetbrains-mono.woff2" in css,
        "CSS self-hosts Space Grotesk and JetBrains Mono")
    check("fonts.googleapis" not in css and "fonts.gstatic" not in css, "CSS has no CDN font imports")
    check(".vega-attrib" in css and ".vega-gh-link" in css and ".app-foot" in css and ".auth-foot" in css,
        "CSS styles the minimal bottom attribution and footers")
    check("prefers-reduced-motion" in css, "CSS respects reduced motion for microanimations")
    mark_src = (ROOT / "app" / "templates" / "_vega_mark.html").read_text(encoding="utf-8")
    attrib_src = (ROOT / "app" / "templates" / "_vega_attrib.html").read_text(encoding="utf-8")
    check("vega-logo.png" in mark_src and "vega-mark-img" in mark_src, "logo mark uses the Vega PNG logo")
    check("vega-logo.png" in attrib_src and "vega-attrib" in attrib_src and "vega-gh-link" in attrib_src,
        "attribution partial has the logo, Powered by Vega and icon-only GitHub link")
    check("GitHub" not in attrib_src.replace("{{ vega_name }}", ""), "attribution partial does not print the GitHub name as visible text")
    for f in ("space-grotesk.woff2", "jetbrains-mono.woff2", "playfair-display.woff2",
              "OFL-SpaceGrotesk.txt", "OFL-JetBrainsMono.txt", "OFL-PlayfairDisplay.txt"):
        check((ROOT / "app" / "static" / "fonts" / f).is_file(), f"local font asset {f} exists")
    check((ROOT / "app" / "static" / "icons" / "LICENSE-Tabler.txt").is_file(), "Tabler Icons license text is bundled")
    check("symbol id=\"i-github\"" in (ROOT / "app" / "templates" / "_icons.html").read_text(encoding="utf-8"),
        "local icon sprite includes the GitHub icon")
    check(not re.search(r"\.vega-attrib\s*\{[^}]*display\s*:\s*none", css), "CSS does not hide the attribution bar")
    check(not re.search(r"\.vega-attrib\s*\{[^}]*visibility\s*:\s*hidden", css), "CSS does not make the attribution invisible")
    check(not re.search(r"\.vega-attrib\s*\{[^}]*opacity\s*:\s*0(?![.\d])", css), "CSS does not zero the attribution opacity")
    check(not re.search(r"\.vega-gh-link\s*\{[^}]*display\s*:\s*none", css), "CSS does not hide the repository link")

    with TestClient(app) as client:
        print("== logo asset and local static assets")
        r = client.get("/static/img/vega-logo.png")
        check(r.status_code == 200 and "image/png" in r.headers.get("content-type", ""), "Vega logo PNG is served locally")
        check(r.content.startswith(b"\x89PNG") and len(r.content) > 5000, "Vega logo PNG has image data")
        r = client.get("/static/img/vega-favicon.png")
        check(r.status_code == 200 and "image/png" in r.headers.get("content-type", ""), "Vega favicon PNG is served locally")
        r = client.get("/static/img/vega-touch-icon.png")
        check(r.status_code == 200 and "image/png" in r.headers.get("content-type", ""), "Vega touch icon is served locally")
        r = client.get("/static/fonts/space-grotesk.woff2")
        check(r.status_code == 200 and len(r.content) > 1000, "Space Grotesk font is served locally")
        r = client.get("/static/icons/LICENSE-Tabler.txt")
        check(r.status_code == 200 and "MIT" in r.text, "Tabler Icons license is served locally")

        print("== public and auth pages")
        for path in ("/", "/models", "/chat", "/docs", "/signin", "/signup", "/login"):
            r = client.get(path)
            check(r.status_code == 200, f"{path} loads")
            check(has_attribution(r.text), f"{path} shows the minimal bottom attribution")
            check(has_icon_only_repo_link(r.text), f"{path} has an icon-only repository link")
            check("img/vega-favicon.png" in r.text, f"{path} uses the PNG favicon")
            check("img/vega-touch-icon.png" in r.text, f"{path} links the Vega touch icon")
            check("Powered by Vega · GitHub" not in r.text, f"{path} has no old attribution pill text")
            if path.startswith("/login") or path.startswith("/signin") or path.startswith("/signup"):
                tools = re.search(r'<div class="auth-tools">(.*?)</div>', r.text, re.S)
                check(bool(tools) and "Powered by" not in tools.group(1) and "vega-attrib" not in tools.group(1),
                    f"{path} has no attribution in the top auth tools")
                foot = re.search(r'<footer class="auth-foot">(.*?)</footer>', r.text, re.S)
                check(bool(foot) and has_attribution(foot.group(1)), f"{path} places attribution in the bottom auth footer")
                card = re.search(r'<form class="card login-card[^"]*"[^>]*>(.*?)</form>', r.text, re.S)
                check(bool(card) and "vega-mark-img" not in card.group(1) and "brand-mark" not in card.group(1),
                    f"{path} auth card has no Vega logo mark")
            else:
                header = re.search(r'<header class="pub-top">(.*?)</header>', r.text, re.S)
                check(bool(header) and "vega-mark-img" not in header.group(1) and "brand-mark" not in header.group(1),
                    f"{path} top header has no Vega logo mark")
                check(bool(header) and "Powered by" not in header.group(1) and "vega-attrib" not in header.group(1),
                    f"{path} has no attribution in the top header")
                footer = re.search(r'<footer class="pub-foot">(.*?)</footer>', r.text, re.S)
                check(bool(footer) and has_logo(footer.group(1)), f"{path} keeps the Vega logo in the public footer brand block")

        r = client.get("/")
        footer = re.search(r'<footer class="pub-foot">(.*?)</footer>', r.text, re.S)
        check(bool(footer) and config.VEGA_REPO_URL in footer.group(1) and "Powered by" in footer.group(1),
            "public footer carries the minimal attribution")
        check(bool(footer) and "github.com/Kae1en/vega" not in re.sub(r"<[^>]+>", "", footer.group(1)),
            "public footer does not print the repo URL as visible text")

        print("== admin panel")
        r = client.post("/login", data={"username": "admin", "password": "AdminTestPassword123!"}, follow_redirects=False)
        check(r.status_code == 303, "admin can sign in")
        r = client.get("/admin")
        check(r.status_code == 200, "admin panel loads")
        check(has_attribution(r.text), "admin panel shows the bottom attribution with the Vega logo")
        check(has_icon_only_repo_link(r.text), "admin panel has an icon-only repository link")
        topbar = re.search(r'<header class="app-topbar">(.*?)</header>', r.text, re.S)
        check(bool(topbar) and "Powered by" not in topbar.group(1) and "vega-attrib" not in topbar.group(1),
            "admin top bar has no attribution plaque")
        check(bool(topbar) and "vega-mark-img" not in topbar.group(1) and "brand-mark" not in topbar.group(1),
            "admin top bar has no Vega logo mark")
        sidebar = re.search(r'<aside class="sidebar[^"]*"[^>]*>(.*?)</aside>', r.text, re.S)
        check(bool(sidebar) and "vega-mark-img" not in sidebar.group(1) and "brand-mark" not in sidebar.group(1),
            "admin sidebar has no Vega logo mark")
        main = re.search(r'<main class="main">(.*?)</main>', r.text, re.S)
        check(bool(main) and 'class="app-foot"' in main.group(1) and "Powered by" in main.group(1),
            "admin attribution sits at the bottom of the main content")
        check("Powered by Vega · GitHub" not in r.text and "vega-side-link" not in r.text, "admin sidebar has no attribution link")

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
        check(has_attribution(r.text), "portal dashboard shows the bottom attribution with the Vega logo")
        check(has_icon_only_repo_link(r.text), "portal dashboard has an icon-only repository link")
        topbar = re.search(r'<header class="app-topbar">(.*?)</header>', r.text, re.S)
        check(bool(topbar) and "Powered by" not in topbar.group(1) and "vega-attrib" not in topbar.group(1),
            "portal top bar has no attribution plaque")
        check(bool(topbar) and "vega-mark-img" not in topbar.group(1) and "brand-mark" not in topbar.group(1),
            "portal top bar has no Vega logo mark")
        sidebar = re.search(r'<aside class="sidebar[^"]*"[^>]*>(.*?)</aside>', r.text, re.S)
        check(bool(sidebar) and "vega-mark-img" not in sidebar.group(1) and "brand-mark" not in sidebar.group(1),
            "portal sidebar has no Vega logo mark")
        main = re.search(r'<main class="main">(.*?)</main>', r.text, re.S)
        check(bool(main) and 'class="app-foot"' in main.group(1) and "Powered by" in main.group(1),
            "portal attribution sits at the bottom of the main content")
        check("Powered by Vega · GitHub" not in r.text and "vega-side-link" not in r.text, "portal sidebar has no attribution link")

        print("== rebranding keeps Vega identity")
        with session_scope() as db:
            runtime_settings.update(db, {"site_name": "Acme Gateway"})
        anon = TestClient(app)
        for path in ("/", "/signin", "/login"):
            r = anon.get(path)
            check(r.status_code == 200, f"rebranded {path} loads")
            check("Acme Gateway" in r.text, f"rebranded {path} shows the new site name")
            check(has_attribution(r.text), f"rebranded {path} still shows Powered by Vega with the Vega logo")
            check(config.VEGA_REPO_URL in r.text, f"rebranded {path} still links the Vega repo")
        r = anon.get("/")
        header = re.search(r'<header class="pub-top">(.*?)</header>', r.text, re.S)
        footer = re.search(r'<footer class="pub-foot">(.*?)</footer>', r.text, re.S)
        check(bool(header) and not has_logo(header.group(1)) and "vega-mark-img" not in header.group(1)
            and "Powered by" not in header.group(1),
            "rebranded top header has no Vega logo mark")
        check(bool(footer) and has_logo(footer.group(1)) and has_attribution(footer.group(1)),
            "rebranded public footer keeps the logo and bottom attribution")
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
