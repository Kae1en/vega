#!/usr/bin/env python
"""Interface language tests: catalogs, env defaults, cookie switching, admin independence, settings API."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="vega-i18n-test-"))
DATA = TMP / "data"
DATA.mkdir(parents=True)

os.environ["GATEWAY_DATA_DIR"] = str(DATA)
os.environ["GATEWAY_SECRET_KEY"] = "test-secret-key-for-i18n-suite-0123456789abcdef"
os.environ["GATEWAY_ADMIN_PASSWORD"] = "AdminTestPassword123!"
os.environ["GATEWAY_COOKIE_SECURE"] = "0"
os.environ["GATEWAY_PUBLIC_URL"] = ""
os.environ["GATEWAY_DEFAULT_LANGUAGE"] = "es"
os.environ["GATEWAY_ADMIN_LANGUAGE"] = "ko"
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
from jinja2 import Environment, nodes  # noqa: E402

from app import config, i18n  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.services import locale, runtime_settings  # noqa: E402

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


def html_lang(resp) -> str:
    m = re.search(r'<html[^>]*\blang="([^"]*)"', resp.text)
    return m.group(1) if m else ""


def cookie_header(resp) -> str:
    return "; ".join(resp.headers.get_list("set-cookie"))


def extract_template_keys() -> set[str]:
    keys: set[str] = set()
    env = Environment()
    for path in sorted((ROOT / "app/templates").glob("*.html")):
        tree = env.parse(path.read_text(encoding="utf-8"))
        for node in tree.find_all(nodes.Call):
            if not isinstance(node.node, nodes.Name):
                continue
            if node.node.name == "_" and node.args:
                arg = node.args[0]
                if isinstance(arg, nodes.Const) and isinstance(arg.value, str):
                    keys.add(arg.value)
            elif node.node.name == "tn":
                for idx in (0, 1):
                    if len(node.args) > idx:
                        arg = node.args[idx]
                        if isinstance(arg, nodes.Const) and isinstance(arg.value, str):
                            keys.add(arg.value)
    return keys


def js_unquote(raw: str, quote: str) -> str:
    if quote == '"':
        src = '"' + raw.replace("\\'", "'") + '"'
    else:
        src = "'" + raw + "'"
    try:
        return ast.literal_eval(src)
    except Exception:
        return raw.replace("\\'", "'").replace('\\"', '"')


def extract_js_keys() -> set[str]:
    keys: set[str] = set()
    call_re = re.compile(r"""(?<![\w.$])(?:t|tn|toast)\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')""")
    second_re = re.compile(r"""(?:,\s*)(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')""")
    for path in sorted((ROOT / "app/static/js").glob("*.js")):
        src = path.read_text(encoding="utf-8")
        for m in call_re.finditer(src):
            if m.group(1) is not None:
                keys.add(js_unquote(m.group(1), '"'))
            else:
                keys.add(js_unquote(m.group(2), "'"))
            if m.group(0).lstrip().startswith("tn("):
                m2 = second_re.match(src, m.end())
                if m2:
                    if m2.group(1) is not None:
                        keys.add(js_unquote(m2.group(1), '"'))
                    else:
                        keys.add(js_unquote(m2.group(2), "'"))
    return keys


def catalog(code: str) -> dict[str, str]:
    return json.loads((ROOT / f"app/locales/{code}.json").read_text(encoding="utf-8"))["strings"]


# ---------------------------------------------------------------- catalog tests
print("== catalogs and helpers")
ko = catalog("ko")
es = catalog("es")
zh = catalog("zh")
check({"en", "ko", "es", "zh"}.issubset(set(i18n.available_codes())), "en, ko, es and zh are available")
check(i18n.available_languages()[0]["code"] == "en", "English sorts first")
check([x.get("short") for x in i18n.available_languages()] == ["UK", "Spain", "Korea", "China"], "language short country labels load from files")
check(i18n.language_name("ko") == "한국어" and i18n.language_name("es") == "Español" and i18n.language_name("zh") == "简体中文", "language names load from files")
check(i18n.normalize("KO") == "ko" and i18n.normalize("xx") == "en", "normalize handles case and unknown codes")
check(i18n.is_supported("es") and not i18n.is_supported("de"), "is_supported checks catalog codes")
check(i18n.tr("ko", "Sign in") == "로그인" and i18n.tr("es", "Sign in") == "Iniciar sesión" and i18n.tr("zh", "Sign in") == "登录", "tr translates known keys")
check(i18n.tr("ko", "Added {n} free models", n=4) == "무료 모델 4개 추가됨", "tr fills placeholders (ko)")
check(i18n.tr("zh", "Added {n} free models", n=4) == "已添加 4 个免费模型", "tr fills placeholders (zh)")
check(
    i18n.tr("es", "Added {n} free models", n=4) == "Se añadieron 4 modelos gratuitos",
    "tr fills placeholders (es)",
)
check(i18n.tr("ko", "A key that does not exist") == "A key that does not exist", "missing keys fall back to English")
check(i18n.tr("en", "Sign in") == "Sign in", "English passes through unchanged")
check(i18n.tr("xx", "Sign in") == "Iniciar sesión" or i18n.tr("xx", "Sign in") == "Sign in", "unknown language behaves safely")

tpl_keys = extract_template_keys()
js_keys = extract_js_keys()
check(len(tpl_keys) > 500, f"template extractor found many keys ({len(tpl_keys)})")
check(len(js_keys) > 200, f"JS extractor found many keys ({len(js_keys)})")
missing_ko = sorted((tpl_keys | js_keys) - set(ko))
missing_es = sorted((tpl_keys | js_keys) - set(es))
missing_zh = sorted((tpl_keys | js_keys) - set(zh))
check(not missing_ko, f"ko covers every template and JS key ({len(missing_ko)} missing)")
check(not missing_es, f"es covers every template and JS key ({len(missing_es)} missing)")
check(not missing_zh, f"zh covers every template and JS key ({len(missing_zh)} missing)")
if missing_ko:
    print("   missing ko:", missing_ko[:10])
if missing_es:
    print("   missing es:", missing_es[:10])
if missing_zh:
    print("   missing zh:", missing_zh[:10])

ph_re = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")


def placeholders_ok(src: str, table: dict[str, str]) -> list[str]:
    bad = []
    for key in tpl_keys | js_keys:
        if key not in table:
            continue
        if set(ph_re.findall(key)) != set(ph_re.findall(table[key])):
            bad.append(key)
    return bad


check(not placeholders_ok(ko, ko), "ko preserves all {placeholders}")
check(not placeholders_ok(es, es), "es preserves all {placeholders}")
check(not placeholders_ok(zh, zh), "zh preserves all {placeholders}")

# tn() singular/plural keys both translated
for src in (
    "{n} model",
    "{n} models",
    "{n} request in 24h · {rate} success · {ms} ms avg",
    "{n} requests in 24h · {rate} success · {ms} ms avg",
    "All {n} provider operational",
    "All {n} providers operational",
):
    check(src in ko and src in es and ko[src] != src and es[src] != src, f"plural pair translated: {src}")

bundle = i18n.js_bundle("ko")
check("window.GW_LANG" in bundle and "window.GW_I18N" in bundle and "로그인" in bundle, "JS bundle contains Korean strings")
check(re.search(r'"Sign in"\s*:\s*"로그인"', bundle) is not None, "JS bundle maps English source to Korean")

# ---------------------------------------------------------------- live client tests
print("== defaults from env")
check(config.DEFAULT_LANGUAGE == "es", "GATEWAY_DEFAULT_LANGUAGE sets ui default")
check(config.ADMIN_LANGUAGE == "ko", "GATEWAY_ADMIN_LANGUAGE sets admin default")
check(config.LANG_COOKIE == "gw_lang", "language cookie name is gw_lang")

with TestClient(app) as client:
    with session_scope() as db:
        check(runtime_settings.get(db, "ui_language") == "es", "runtime ui_language defaults to env")
        check(runtime_settings.get(db, "admin_language") == "ko", "runtime admin_language defaults to env")

    r = client.get("/")
    check(r.status_code == 200 and html_lang(r) == "es", "public home renders in Spanish by default")
    check("Todos los modelos." in r.text and "Every model." not in r.text, "public home body text is Spanish")
    check("/i18n.js?lang=es" in r.text, "page loads Spanish i18n bundle")
    check('name="lang"' in r.text and 'value="es" selected' in r.text, "public switcher lists languages with es selected")
    check('data-flag="es"' in r.text and '>UK</option>' in r.text and '>Spain</option>' in r.text and '>Korea</option>' in r.text and '>China</option>' in r.text, "public switcher shows flags and short country names")

    r = client.get("/models")
    check(r.status_code == 200 and html_lang(r) == "es", "models marketplace renders in Spanish")
    check("Abrir chat" in r.text, "models marketplace copy is Spanish")
    r = client.get("/chat")
    check(r.status_code == 200 and html_lang(r) == "es", "public chat renders in Spanish")
    check("Borrar chat" in r.text, "public chat copy is Spanish")
    r = client.get("/docs")
    check(r.status_code == 200 and html_lang(r) == "es", "public docs render in Spanish")

    r = client.get("/admin")  # unauthenticated -> login page, admin scope
    login_lang = html_lang(r)
    check(r.status_code in (200, 303, 307), "admin route responds")
    r = client.get("/login", follow_redirects=False)
    check(r.status_code == 200 and html_lang(r) == "ko", "admin login renders in Korean (admin scope)")
    check("로그인" in r.text and "사용자 이름" in r.text and "Every model." not in r.text, "admin login labels are Korean")
    check("/i18n.js?lang=ko" in r.text, "login page loads Korean i18n bundle")

    r = client.get("/i18n.js")
    check(r.status_code == 200 and r.headers["content-type"].startswith("application/javascript"), "i18n.js served as JS")
    check("Iniciar sesión" in r.text, "default i18n.js uses UI runtime language (es)")
    r = client.get("/i18n.js?lang=ko")
    check("로그인" in r.text, "i18n.js?lang=ko serves Korean")
    r = client.get("/i18n.js?lang=zz")
    check('window.GW_LANG = "en"' in r.text and 'strings: {}' in r.text, "i18n.js unknown lang falls back to English source")

    r = client.get("/signin")
    check(r.status_code == 200 and html_lang(r) == "es", "portal sign-in renders in UI language (es)")
    check("Iniciar sesión" in r.text, "portal sign-in copy is Spanish")
    r = client.get("/signin?auth_error=invalid")
    check("No se pudo completar el inicio de sesión. Inténtalo de nuevo." in r.text, "portal auth error is translated")
    r = client.get("/signup")
    check(r.status_code == 200 and html_lang(r) == "es" and "Crea tu cuenta" in r.text, "portal sign-up is Spanish")

    print("== cookie switching (/language)")
    r = client.get("/language?lang=ko&next=/models", follow_redirects=False)
    check(r.status_code == 303 and r.headers["location"] == "/models", "language switch redirects to local next")
    hdr = cookie_header(r)
    check("gw_lang=ko" in hdr, "language switch sets gw_lang cookie")
    check("httponly" in hdr.lower() and "samesite=lax" in hdr.lower(), "cookie is HttpOnly and SameSite=Lax")
    check("Max-Age=31536000" in hdr and "Path=/" in hdr, "cookie lasts one year at root path")
    check("Secure" not in hdr, "cookie omits Secure when COOKIE_SECURE is off")

    r = client.get("/")
    check(html_lang(r) == "ko" and "모든 모델." in r.text, "public home follows gw_lang cookie (ko)")
    check("/i18n.js?lang=ko" in r.text, "page i18n bundle follows cookie")
    r = client.get("/signin")
    check(html_lang(r) == "ko" and "로그인" in r.text, "portal pages follow gw_lang cookie")
    r = client.get("/signin?auth_error=invalid")
    check(
        "로그인을 완료할 수 없습니다. 다시 시도하세요." in r.text,
        "portal auth error is translated to Korean",
    )
    # admin panel ignores the portal cookie
    r = client.get("/login")
    check(html_lang(r) == "ko", "admin login still uses admin language")
    r = client.get("/language?lang=es&next=https://evil.example/steal", follow_redirects=False)
    check(r.status_code == 303 and r.headers["location"] == "/", "external next is rejected to /")
    check("gw_lang=es" in cookie_header(r), "valid language still applied on rejected next")
    for bad_next in ("//evil.example", "/\\evil.example", "javascript:alert(1)", "models"):
        r = client.get(f"/language?lang=ko&next={bad_next}", follow_redirects=False)
        check(r.headers["location"] == "/", f"unsafe next rejected: {bad_next!r}")
    r = client.get("/language?lang=ko&next=/docs%3Fx%3D1", follow_redirects=False)
    check(r.headers["location"] == "/docs?x=1", "local next with query is kept")

    r = client.get("/language?lang=zz&next=/signin", follow_redirects=False)
    check(r.status_code == 303 and r.headers["location"] == "/signin", "unknown language still redirects")
    check("gw_lang=" not in cookie_header(r), "unknown language does not set a cookie")
    r = client.get("/")
    check(html_lang(r) == "ko", "existing cookie stays after unknown language attempt")

    print("== Chinese cookie switching")
    r = client.get("/language?lang=zh&next=/models", follow_redirects=False)
    check(r.status_code == 303 and r.headers["location"] == "/models", "Chinese language switch redirects")
    check("gw_lang=zh" in cookie_header(r), "Chinese language switch sets gw_lang=zh")
    r = client.get("/")
    check(html_lang(r) == "zh" and "所有模型。" in r.text, "public home follows gw_lang cookie (zh)")
    check("/i18n.js?lang=zh" in r.text, "page i18n bundle follows Chinese cookie")
    r = client.get("/models")
    check(r.status_code == 200 and html_lang(r) == "zh" and "打开对话" in r.text, "models marketplace renders in Chinese")
    r = client.get("/signin")
    check(html_lang(r) == "zh" and "登录" in r.text, "portal sign-in renders in Chinese")
    r = client.get("/signin?auth_error=invalid")
    check("无法完成登录。请重试。" in r.text, "portal auth error is translated to Chinese")
    r = client.get("/signup")
    check(r.status_code == 200 and html_lang(r) == "zh" and "创建您的账户" in r.text, "portal sign-up is Chinese")
    r = client.get("/login", follow_redirects=False)
    check(html_lang(r) == "ko", "admin login ignores Chinese portal cookie")
    r = client.get("/i18n.js?lang=zh")
    check("登录" in r.text and "所有模型" in r.text, "Chinese i18n bundle contains translations")
    r = client.get("/language?lang=ko&next=/", follow_redirects=False)
    check("gw_lang=ko" in cookie_header(r), "switch back to Korean cookie")

    r = client.get("/")
    check(html_lang(r) == "ko", "setup before admin tests: public is Korean via cookie")

    print("== admin panel language is independent")
    r = client.post("/login", data={"username": "admin", "password": "AdminTestPassword123!"}, follow_redirects=False)
    check(r.status_code == 303 and r.headers["location"] == "/admin", "admin can sign in")
    r = client.get("/admin")
    check(r.status_code == 200 and html_lang(r) == "ko", "admin page uses admin language, not portal cookie")
    with session_scope() as db:
        check(
            runtime_settings.get(db, "admin_language") == "ko" and runtime_settings.get(db, "ui_language") == "es",
            "admin and UI runtime settings are separate",
        )

    # change admin language to Spanish via POST form
    r = client.post("/admin/language", data={"lang": "es", "next": "/admin/settings"}, follow_redirects=False)
    check(r.status_code == 303 and r.headers["location"] == "/admin/settings", "admin language switch redirects within admin")
    r = client.get("/admin/settings")
    check(html_lang(r) == "es" and "/i18n.js?lang=es" in r.text, "admin page switches to Spanish")
    check('id="s-ui-lang"' in r.text and 'id="s-admin-lang"' in r.text, "settings page has separate language selects")
    with session_scope() as db:
        check(runtime_settings.get(db, "admin_language") == "es" and runtime_settings.get(db, "ui_language") == "es", "admin switch stores only admin_language")
    # public with portal cookie is still Korean, public without cookie is still default Spanish
    r = client.get("/")
    check(html_lang(r) == "ko" and "모든 모델." in r.text, "admin language change does not touch UI cookie language")
    client.cookies.delete("gw_lang")
    r = client.get("/")
    check(html_lang(r) == "es" and "Todos los modelos." in r.text, "admin language change does not touch UI default")
    client.cookies.set("gw_lang", "ko")

    # next confined to admin
    for bad_next in ("/", "/dashboard", "https://evil.example/admin", "//evil.example/admin", "/administer"):
        r = client.post("/admin/language", data={"lang": "ko", "next": bad_next}, follow_redirects=False)
        check(r.headers["location"] == "/admin", f"admin language next confined: {bad_next!r}")
    r = client.post("/admin/language", data={"lang": "ko", "next": "/admin/channels?x=1"}, follow_redirects=False)
    check(r.headers["location"] == "/admin/channels?x=1", "valid admin next with query is kept")
    r = client.post("/admin/language", data={"lang": "zz", "next": "/admin"}, follow_redirects=False)
    with session_scope() as db:
        check(runtime_settings.get(db, "admin_language") == "ko", "unknown admin language ignored")
    r = client.post("/admin/language", data={"lang": "en", "next": "/admin"}, follow_redirects=False)
    r = client.get("/admin")
    check(html_lang(r) == "en" and "Dashboard" in r.text, "admin panel can be switched to English")
    r = client.get("/")
    check(html_lang(r) == "ko", "portal cookie unaffected by admin English")

    print("== admin settings API")
    r = client.get("/admin/api/settings")
    check(r.status_code == 200, "GET settings works")
    settings = r.json()
    check(settings.get("ui_language") == "es" and settings.get("admin_language") == "en", "settings returns both languages")
    check([x["code"] for x in i18n.available_languages()] == ["en", "es", "ko", "zh"], "language catalog order is stable")

    payload = dict(settings)
    payload["ui_language"] = "ko"
    payload["admin_language"] = "es"
    r = client.put("/admin/api/settings", json=payload)
    check(r.status_code == 200, "PUT settings with supported languages works")
    body = r.json()
    check(body.get("ui_language") == "ko" and body.get("admin_language") == "es", "PUT settings saves both languages")
    client.cookies.delete("gw_lang")
    r = client.get("/")
    check(html_lang(r) == "ko" and "모든 모델." in r.text, "saving ui_language changes default public language")
    r = client.get("/admin")
    check(html_lang(r) == "es" and "Canales" in r.text, "saving admin_language changes admin panel language")
    client.cookies.clear()
    r = client.get("/login", follow_redirects=False)
    check(r.status_code == 200 and html_lang(r) == "es" and "Iniciar sesión" in r.text, "admin login uses saved admin_language (es)")
    r = client.post("/login", data={"username": "admin", "password": "AdminTestPassword123!"}, follow_redirects=False)
    check(r.status_code == 303, "admin can sign in again for later checks")
    client.cookies.set("gw_lang", "en")
    r = client.get("/")
    check(html_lang(r) == "en" and "Every model." in r.text, "visitor cookie can still override UI language")
    client.cookies.delete("gw_lang")
    r = client.get("/login")
    check(html_lang(r) == "es", "UI cookie never affects admin page")

    base = dict(body)
    bad = dict(base)
    bad["ui_language"] = "de"
    r = client.put("/admin/api/settings", json=bad)
    check(r.status_code == 422, "unsupported ui_language rejected with 422")
    bad = dict(base)
    bad["admin_language"] = "fr"
    r = client.put("/admin/api/settings", json=bad)
    check(r.status_code == 422, "unsupported admin_language rejected with 422")
    with session_scope() as db:
        vals = runtime_settings.get_all(db)
        check(vals["ui_language"] == "ko" and vals["admin_language"] == "es", "rejected updates do not change stored values")
    bad = dict(base)
    bad["ui_language"] = "ES"
    r = client.put("/admin/api/settings", json=bad)
    check(r.status_code == 200 and r.json().get("ui_language") == "es", "language codes are normalized to lowercase")
    payload = dict(r.json())
    payload["ui_language"] = "ko"
    payload["admin_language"] = "ko"
    r = client.put("/admin/api/settings", json=payload)
    check(r.status_code == 200, "restore test settings")

    print("== unauthenticated admin language route")
    client.cookies.clear()
    client.post("/logout", follow_redirects=False)
    r = client.post("/admin/language", data={"lang": "es", "next": "/admin"}, follow_redirects=False)
    check(r.status_code in (302, 303, 307), "unauthenticated admin language POST redirects")
    with session_scope() as db:
        check(runtime_settings.get(db, "admin_language") == "ko", "unauthenticated POST cannot change admin language")

    print("== portal pages after UI default changes")
    client.cookies.set("gw_lang", "es")
    r = client.get("/signin")
    check(html_lang(r) == "es" and "Iniciar sesión" in r.text, "Spanish cookie still works on portal after admin tests")
    r = client.get("/i18n.js?lang=ko")
    check("로그인" in r.text and "Iniciar sesión" not in r.text, "Korean bundle has no Spanish leakage for known key")
    r = client.get("/i18n.js?lang=zh")
    check("登录" in r.text and "Iniciar sesión" not in r.text, "Chinese bundle has no Spanish leakage for known key")

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILED out of {CHECKS}:")
    for f in FAILURES:
        print("  -", f)
    shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(1)
shutil.rmtree(TMP, ignore_errors=True)
print(f"ALL I18N TESTS PASSED ({CHECKS} checks)")
