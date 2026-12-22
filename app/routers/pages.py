"""Server-rendered pages (Jinja2). Admin data is loaded by the page scripts from /admin/api."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from .. import __version__, config, i18n
from ..db import session_scope
from ..deps import require_admin_page
from ..models import AdminUser, Channel, ModelPool, ModelPrice
from ..presets import PROVIDER_PRESETS
from ..security import hash_password, login_throttle, verify_password
from ..services import locale, routing, runtime_settings
from ..utils import client_ip

templates = Jinja2Templates(directory=str(config.TEMPLATE_DIR))
templates.env.globals["v"] = __version__
templates.env.globals["vega_name"] = config.VEGA_NAME
templates.env.globals["vega_repo_url"] = config.VEGA_REPO_URL
i18n.install_jinja(templates.env)

public = APIRouter()
private = APIRouter(dependencies=[Depends(require_admin_page)])

_PROVIDER_NAMES = {p["id"]: p["name"] for p in PROVIDER_PRESETS}
_dummy_hash: Optional[str] = None


def _dummy() -> str:
    """Hash checked when the username is unknown, so both failure paths cost the same."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("not-a-real-password")
    return _dummy_hash


def _current_path(request: Request) -> str:
    return request.url.path + (("?" + request.url.query) if request.url.query else "")


def _local_next(value: str, fallback: str = "/") -> str:
    value = (value or "").strip()
    if (
        value.startswith("/")
        and not value.startswith("//")
        and "\\" not in value
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        return value
    return fallback


def _render(
    request: Request, name: str, status_code: int = 200, scope: str = "ui", **context
) -> HTMLResponse:
    lang = locale.resolve(request, scope)
    with session_scope() as db:
        context["site_name"] = runtime_settings.get(db, "site_name")
    context.setdefault("active", "")
    context["user"] = request.session.get("user", "")
    context["portal_user"] = bool(request.session.get("portal_uid")) and request.session.get("portal_username", "")
    context["lang"] = lang
    context["lang_dir"] = i18n.direction(lang)
    context["languages"] = i18n.available_languages()
    context["csp_nonce"] = getattr(request.state, "csp_nonce", "")
    context.setdefault("lang_next", _current_path(request))
    context.setdefault("lang_scope", scope)
    if isinstance(context.get("error"), str) and context["error"]:
        context["error"] = i18n.tr(lang, context["error"])
    return templates.TemplateResponse(request, name, context, status_code=status_code)


# ------------------------------------------------------------------ public model catalog


def _price(value: float) -> str:
    if not value:
        return "$0"
    if value < 0.01:
        return "$" + f"{value:.6f}".rstrip("0").rstrip(".")
    return "$" + f"{value:.4f}".rstrip("0").rstrip(".")


def _provider_label(slug: str) -> str:
    slug = (slug or "").strip() or "custom"
    return _PROVIDER_NAMES.get(slug, slug.replace("-", " ").replace("_", " ").title())


def _public_catalog() -> list[dict]:
    """Enabled-channel models, custom endpoints and routing pools with public prices. No channel details."""
    with session_scope() as db:
        prices = {p.model: p for p in db.scalars(select(ModelPrice)).all()}
        channels = db.scalars(select(Channel).where(Channel.enabled.is_(True))).all()
        pools = {p.name: p for p in db.scalars(select(ModelPool).where(ModelPool.enabled.is_(True))).all()}

    catalog = []
    for name in routing.list_models(None):
        pool = pools.get(name)
        if pool is not None:
            members = routing.normalize_members(pool.members)
            inputs: list[float] = []
            outputs: list[float] = []
            contexts: list[int] = []
            maxouts: list[int] = []
            all_free = bool(members)
            for member in members:
                price = prices.get(member["model"])
                free_flag = bool(price.free) if price else False
                inp = price.input_per_mtok if price and not free_flag else 0.0
                outp = price.output_per_mtok if price and not free_flag else 0.0
                all_free = all_free and (free_flag or (inp == 0.0 and outp == 0.0))
                inputs.append(inp)
                outputs.append(outp)
                contexts.append(int(price.context_length or 0) if price else 0)
                maxouts.append(int(price.max_output_tokens or 0) if price else 0)
            pool_free = bool(pool.free) or (bool(members) and all_free)
            min_in = min(inputs) if inputs else 0.0
            max_in = max(inputs) if inputs else 0.0
            min_out = min(outputs) if outputs else 0.0
            max_out = max(outputs) if outputs else 0.0
            # A pool can serve through any member, so limits are the widest configured ones.
            # Any member without a cap makes the pool effectively uncapped (0 = not restricted).
            pool_ctx = 0 if not contexts or 0 in contexts else max(contexts)
            pool_maxout = 0 if not maxouts or 0 in maxouts else max(maxouts)
            strategy = pool.strategy or "failover"
            count = len(members)
            if pool_free:
                in_text = out_text = "$0"
                in_raw = out_raw = 0.0
            else:
                in_text = _price(min_in) if min_in == max_in else f"From {_price(min_in)}"
                out_text = _price(min_out) if min_out == max_out else f"From {_price(min_out)}"
                in_raw, out_raw = float(min_in), float(min_out)
            catalog.append(
                {
                    "model": name,
                    "hue": (sum(ord(ch) for ch in name) * 53) % 360,
                    "providers": [routing.POOL_PROVIDER],
                    "provider_text": routing.POOL_PROVIDER,
                    "input": in_text,
                    "output": out_text,
                    "input_raw": in_raw,
                    "output_raw": out_raw,
                    "free": pool_free,
                    "note": (pool.description or "").strip(),
                    "note_is_pool": not (pool.description or "").strip(),
                    "context_length": pool_ctx,
                    "max_output_tokens": pool_maxout,
                    "pool": True,
                    "pool_count": count,
                    "pool_strategy": strategy,
                }
            )
            continue

        labels: list[str] = []
        for channel in channels:
            if routing.matches(channel.models or [], name):
                label = _provider_label(channel.provider)
                if label not in labels:
                    labels.append(label)
        price = prices.get(name)
        if not labels and price is not None and (price.endpoint_url or "").strip():
            labels.append("Custom endpoint")
        is_free_flag = bool(price.free) if price else False
        inp = price.input_per_mtok if price and not is_free_flag else 0.0
        out = price.output_per_mtok if price and not is_free_flag else 0.0
        catalog.append(
            {
                "model": name,
                "hue": (sum(ord(ch) for ch in name) * 53) % 360,
                "providers": labels,
                "provider_text": ", ".join(labels) or "—",
                "input": _price(inp),
                "output": _price(out),
                "input_raw": inp,
                "output_raw": out,
                "free": is_free_flag or (inp == 0 and out == 0),
                "note": price.note if price else "",
                "context_length": int(price.context_length or 0) if price else 0,
                "max_output_tokens": int(price.max_output_tokens or 0) if price else 0,
                "pool": False,
                "pool_count": 0,
                "pool_strategy": "",
            }
        )
    return catalog


def _public_context(request: Request) -> dict:
    catalog = _public_catalog()
    return {
        "catalog": catalog,
        "base_url": (config.PUBLIC_URL or str(request.base_url).rstrip("/")),
        "first_model": catalog[0]["model"] if catalog else "gpt-4o-mini",
        "free_count": sum(1 for m in catalog if m["free"]),
        "provider_count": len(
            {p for m in catalog for p in m["providers"] if p != routing.POOL_PROVIDER}
        ),
        "all_providers": sorted({p for m in catalog for p in m["providers"]}),
    }


# ------------------------------------------------------------------ interface languages


@public.get("/language")
def switch_language(request: Request, lang: str = "", next: str = ""):
    code = (lang or "").strip().lower()
    target = _local_next(next, "/")
    response = RedirectResponse(target, status_code=303)
    if i18n.is_supported(code):
        response.set_cookie(
            config.LANG_COOKIE,
            i18n.normalize(code),
            max_age=365 * 24 * 3600,
            path="/",
            httponly=True,
            samesite="lax",
            secure=config.COOKIE_SECURE,
        )
    return response


@public.get("/i18n.js")
def i18n_bundle(lang: str = ""):
    code = i18n.normalize(lang or locale.setting_language(locale.UI_SCOPE))
    return Response(
        i18n.js_bundle(code),
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=3600"},
    )


# ------------------------------------------------------------------ public pages


@public.get("/", response_class=HTMLResponse)
def home(request: Request):
    ctx = _public_context(request)
    featured = sorted(ctx["catalog"], key=lambda m: (m["input_raw"] + m["output_raw"], m["model"]))[:6]
    return _render(request, "public_home.html", featured=featured, **ctx)


@public.get("/models", response_class=HTMLResponse)
def models_marketplace(request: Request):
    return _render(request, "public_models.html", active="models", **_public_context(request))


@public.get("/chat", response_class=HTMLResponse)
def public_chat(request: Request):
    return _render(request, "public_chat.html", active="chat", **_public_context(request))


@public.get("/docs", response_class=HTMLResponse)
def public_docs(request: Request):
    return _render(request, "public_docs.html", active="docs", **_public_context(request))


@public.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if request.session.get("uid"):
        return RedirectResponse("/admin", status_code=303)
    return _render(request, "login.html", error=None, scope="admin")


@public.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, username: str = Form(""), password: str = Form("")):
    ip = client_ip(request)
    if login_throttle.blocked(ip):
        return _render(
            request, "login.html", status_code=429, scope="admin",
            error="Too many failed attempts. Try again in a few minutes.",
        )

    with session_scope() as db:
        user = db.scalar(select(AdminUser).where(AdminUser.username == username.strip()))
        valid = verify_password(password, user.password_hash if user else _dummy()) and user is not None
        uid = user.id if (valid and user is not None) else None
        uname = user.username if (valid and user is not None) else ""
        admin_sv = int(user.session_version or 0) if (valid and user is not None) else 0

    if uid is None:
        login_throttle.fail(ip)
        return _render(request, "login.html", status_code=401, scope="admin", error="Wrong username or password.")

    login_throttle.clear(ip)
    request.session.clear()
    request.session["uid"] = uid
    request.session["user"] = uname
    request.session["admin_sv"] = admin_sv
    return RedirectResponse("/admin", status_code=303)


@public.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ------------------------------------------------------------------ admin pages


@private.post("/admin/language")
def admin_switch_language(request: Request, lang: str = Form(""), next: str = Form("")):
    code = (lang or "").strip().lower()
    if i18n.is_supported(code):
        with session_scope() as db:
            runtime_settings.update(db, {"admin_language": i18n.normalize(code)})
    target = _local_next(next, "/admin")
    if not (target == "/admin" or target.startswith("/admin/") or target.startswith("/admin?")):
        target = "/admin"
    return RedirectResponse(target, status_code=303)


@private.get("/admin", response_class=HTMLResponse)
def dashboard(request: Request):
    return _render(request, "dashboard.html", active="dashboard", scope="admin")


@private.get("/admin/channels", response_class=HTMLResponse)
def channels(request: Request):
    return _render(request, "channels.html", active="channels", presets=PROVIDER_PRESETS, scope="admin")


@private.get("/admin/tokens", response_class=HTMLResponse)
def tokens(request: Request):
    return _render(request, "tokens.html", active="tokens", scope="admin")


@private.get("/admin/models", response_class=HTMLResponse)
def models(request: Request):
    return _render(request, "models.html", active="models", scope="admin")


@private.get("/admin/pools", response_class=HTMLResponse)
def pools(request: Request):
    return _render(request, "pools.html", active="pools", scope="admin")


@private.get("/admin/logs", response_class=HTMLResponse)
def logs(request: Request):
    return _render(request, "logs.html", active="logs", scope="admin")


@private.get("/admin/playground", response_class=HTMLResponse)
def playground(request: Request):
    return _render(request, "playground.html", active="playground", scope="admin")


@private.get("/admin/settings", response_class=HTMLResponse)
def settings(request: Request):
    return _render(request, "settings.html", active="settings", scope="admin")


@private.get("/admin/vouchers", response_class=HTMLResponse)
def vouchers(request: Request):
    return _render(request, "vouchers.html", active="vouchers", scope="admin")


@private.get("/admin/affiliates", response_class=HTMLResponse)
def affiliates(request: Request):
    return _render(request, "affiliates.html", active="affiliates", scope="admin")


@private.get("/admin/users", response_class=HTMLResponse)
def users(request: Request):
    return _render(request, "users.html", active="users", scope="admin")
