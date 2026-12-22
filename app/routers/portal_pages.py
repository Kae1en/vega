"""Self-service user portal pages and sign-up / sign-in routes.

Everything here belongs to the customer-facing portal and is completely separate
from the admin panel (``/admin``): the session keys are ``portal_*`` and never
touch ``uid`` / ``user`` used by the admin UI.
"""

from __future__ import annotations

import logging
import re
import secrets
from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from .. import __version__, config, i18n
from ..db import session_scope
from ..deps import PortalIdentity, require_user_page
from ..models import User
from ..security import LoginThrottle, hash_password, user_throttle, verify_password
from ..services import accounting, accounts, email_auth, locale, oauth, referrals, runtime_settings
from ..utils import client_ip, iso, utcnow
from .pages import _dummy, _public_context

templates = Jinja2Templates(directory=str(config.TEMPLATE_DIR))
templates.env.globals["v"] = __version__
templates.env.globals["vega_name"] = config.VEGA_NAME
templates.env.globals["vega_repo_url"] = config.VEGA_REPO_URL
i18n.install_jinja(templates.env)

portal = APIRouter()

_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,31}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PORTAL_KEYS = ("portal_uid", "portal_username", "portal_email", "portal_name", "portal_sv")
_OAUTH_SESSION_KEYS = ("oauth_state", "oauth_provider", "oauth_next", "oauth_ref", "oauth_link_uid")
_email_send_throttle = LoginThrottle(limit=5, window=600.0)

log = logging.getLogger("gateway.portal")

_AUTH_ERRORS = {
    "state": "That sign-in link expired or was interrupted. Please try again.",
    "cancelled": "Sign-in was cancelled.",
    "provider": "That sign-in provider isn't available.",
    "provider_off": "That sign-in provider isn't configured on this site.",
    "github": "GitHub sign-in failed. Please try again.",
    "github_email": "GitHub didn't share a verified email address. Verify an email on GitHub (and allow email access), then try again.",
    "google": "Google sign-in failed. Please try again.",
    "google_unverified": "Your Google email address isn't verified.",
    "invalid": "Could not complete sign-in. Please try again.",
    "invalid_profile": "The provider didn't return a usable account.",
    "suspended": "This account is suspended. Please contact support.",
    "signups_paused": "New sign-ups are temporarily paused. Please check back soon.",
    "email_off": "Email sign-in isn't configured on this site.",
    "email_send": "Could not send the sign-in email. Please try again shortly.",
    "already_linked": "That account is already linked to a different user.",
    "provider_linked": "This account already has a login from that provider connected. Disconnect it first to connect a different one.",
    "last_method": "You need at least one way to sign in. Set a password or connect another provider first.",
}


def _auth_error_message(code: str, lang: str = "en") -> str:
    code = (code or "").strip()
    if not code:
        return ""
    return i18n.tr(lang, _AUTH_ERRORS.get(code, _AUTH_ERRORS["invalid"]))


def _usd(value: float) -> str:
    v = float(value or 0.0)
    if v == 0:
        return "$0.00"
    if abs(v) < 0.01:
        return "$" + f"{v:.6f}".rstrip("0").rstrip(".")
    return f"${v:.2f}"


def _initials(name: str) -> str:
    parts = [part for part in (name or "").split() if part]
    if len(parts) > 1:
        return (parts[0][0] + parts[1][0]).upper()
    return (parts[0][0] if parts else "?").upper()


def _user_ctx(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "name": user.name or user.username,
        "bio": user.bio or "",
        "avatar": user.avatar or "",
        "initials": _initials(user.name or user.username or "?"),
        "balance_usd": float(user.balance_usd or 0.0),
        "balance_text": _usd(user.balance_usd),
        "status": user.status,
        "created_at": iso(user.created_at),
    }


def _safe_next(value: str) -> str:
    value = (value or "").strip()
    if (
        value.startswith("/")
        and not value.startswith("//")
        and "\\" not in value
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        return value
    return "/dashboard"


def _clear_portal_session(request: Request) -> None:
    for key in _PORTAL_KEYS:
        request.session.pop(key, None)


def _set_portal_session(
    request: Request, uid: int, username: str, email: str, name: str, session_version: int = 0
) -> None:
    request.session["portal_uid"] = uid
    request.session["portal_username"] = username
    request.session["portal_email"] = email
    request.session["portal_name"] = name
    request.session["portal_sv"] = int(session_version or 0)


def _lang_context(request: Request, lang: str) -> dict[str, Any]:
    return {
        "lang": lang,
        "lang_dir": i18n.direction(lang),
        "languages": i18n.available_languages(),
        "csp_nonce": getattr(request.state, "csp_nonce", ""),
        "lang_next": request.url.path + (("?" + request.url.query) if request.url.query else ""),
    }


def _portal_render(request: Request, name: str, active: str, page: str, **context):
    lang = locale.resolve(request, "ui")
    with session_scope() as db:
        uid = request.session.get("portal_uid")
        try:
            user = db.get(User, int(uid)) if uid else None
        except (TypeError, ValueError):
            user = None
        try:
            sv = int(request.session.get("portal_sv", 0) or 0)
        except (TypeError, ValueError):
            sv = -1
        if (
            user is None
            or user.status != "active"
            or int(user.session_version or 0) != sv
        ):
            _clear_portal_session(request)
            return RedirectResponse("/signin", status_code=303)
        site_name = runtime_settings.get(db, "site_name")
        portal_user = _user_ctx(user)
        has_password = bool(user.password_hash)
        linked = accounts.linked_providers(db, user.id)
    context.update(
        site_name=site_name,
        active=active,
        page=page,
        portal_user=portal_user,
        has_password=has_password,
        linked_providers=linked,
        providers=oauth.enabled_providers(),
        email_enabled=email_auth.enabled(),
        **_lang_context(request, lang),
    )
    return templates.TemplateResponse(request, name, context)


def _auth_render(request: Request, name: str, status_code: int = 200, **context):
    with session_scope() as db:
        site_name = runtime_settings.get(db, "site_name")
        allow_signups = bool(runtime_settings.get(db, "allow_signups"))
        signup_bonus = float(runtime_settings.get(db, "signup_bonus_usd") or 0.0)
        ref = (context.get("ref") or (context.get("form") or {}).get("ref") or "").strip().upper()
        referrer = referrals.find_by_code(db, ref) if ref else None
        referrer_name = (referrer.name or referrer.username) if referrer else ""
    next_url = _safe_next(context.get("next") or request.query_params.get("next") or "")
    error_code = context.pop("error_code", None)
    if error_code is None:
        error_code = request.query_params.get("auth_error", "")
    lang = locale.resolve(request, "ui")
    context.update(
        site_name=site_name,
        allow_signups=allow_signups,
        signup_bonus=signup_bonus,
        ref=ref,
        referrer_name=referrer_name,
        next=next_url,
        providers=oauth.enabled_providers(),
        email_enabled=email_auth.enabled(),
        email_code_ttl=config.EMAIL_CODE_TTL_MINUTES,
        auth_error=_auth_error_message(error_code, lang) if error_code else "",
        **_lang_context(request, lang),
    )
    if isinstance(context.get("error"), str) and context["error"]:
        context["error"] = i18n.tr(lang, context["error"])
    lang_next = context.pop("lang_next_override", None)
    if lang_next:
        context["lang_next"] = lang_next
    return templates.TemplateResponse(request, name, context, status_code=status_code)


# ------------------------------------------------------------------ auth


@portal.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request, ref: str = "", next: str = "", auth_error: str = ""):
    if request.session.get("portal_uid"):
        return RedirectResponse("/dashboard", status_code=303)
    return _auth_render(
        request, "portal_signup.html", error=None, form={}, ref=ref, next=next, error_code=auth_error
    )


@portal.post("/signup", response_class=HTMLResponse)
def signup_submit(
    request: Request,
    username: str = Form(""),
    email: str = Form(""),
    name: str = Form(""),
    password: str = Form(""),
    confirm: str = Form(""),
    ref: str = Form(""),
    next: str = Form(""),
):
    ip = client_ip(request)
    form = {"username": username.strip(), "email": email.strip(), "name": name.strip(), "ref": ref.strip()}
    next_url = _safe_next(next)
    if request.session.get("portal_uid"):
        return RedirectResponse("/dashboard", status_code=303)

    with session_scope() as db:
        allow = bool(runtime_settings.get(db, "allow_signups"))
        bonus = float(runtime_settings.get(db, "signup_bonus_usd") or 0.0)

    if not allow:
        return _auth_render(
            request,
            "portal_signup.html",
            status_code=403,
            error="New sign-ups are temporarily paused. Please check back soon.",
            form=form,
            next=next_url,
        )
    signup_key = f"signup:{ip}"
    if user_throttle.blocked(ip) or user_throttle.blocked(signup_key):
        return _auth_render(
            request,
            "portal_signup.html",
            status_code=429,
            error="Too many attempts. Please try again in a few minutes.",
            form=form,
            next=next_url,
        )

    uname = username.strip().lower()
    mail = email.strip().lower()
    display = name.strip()
    error: Optional[str] = None
    if not _USERNAME_RE.match(uname):
        error = "Username must be 3–32 characters: letters, numbers, dots, dashes or underscores."
    elif not _EMAIL_RE.match(mail) or len(mail) > 255:
        error = "Enter a valid email address."
    elif len(password) < 8:
        error = "Password must be at least 8 characters."
    elif len(password) > 200:
        error = "Password is too long (max 200 characters)."
    elif password != confirm:
        error = "Passwords don't match."
    elif len(display) > 80:
        error = "Display name is too long (max 80 characters)."

    if error:
        return _auth_render(request, "portal_signup.html", status_code=422, error=error, form=form, next=next_url)

    created: Optional[tuple[int, str, str, str, int]] = None
    try:
        with session_scope() as db:
            existing = db.scalar(
                select(User).where(or_(User.username == uname, User.email == mail))
            )
            if existing is not None:
                if existing.username == uname:
                    error = "That username is already taken."
                else:
                    error = "An account with that email already exists."
            else:
                referrer = referrals.find_by_code(db, form.get("ref", ""))
                user = User(
                    username=uname,
                    email=mail,
                    name=display or uname,
                    password_hash=hash_password(password),
                    status="active",
                    balance_usd=0.0,
                    referral_code=referrals.new_code(db),
                    referred_by_id=referrer.id if referrer is not None else None,
                    last_login_at=utcnow(),
                )
                db.add(user)
                db.flush()
                if bonus > 0:
                    accounting.apply_wallet(db, user, bonus, "bonus", "Welcome credit")
                created = (
                    user.id,
                    user.username,
                    user.email,
                    user.name or user.username,
                    int(user.session_version or 0),
                )
    except IntegrityError:
        error = "That username or email is already taken."
        created = None

    if error or created is None:
        return _auth_render(
            request,
            "portal_signup.html",
            status_code=409,
            error=error or "Could not create the account.",
            form=form,
            next=next_url,
        )

    user_throttle.hit(signup_key)
    _set_portal_session(request, *created)
    return RedirectResponse(next_url, status_code=303)


@portal.get("/signin", response_class=HTMLResponse)
def signin_page(request: Request, next: str = "", ref: str = "", auth_error: str = ""):
    if request.session.get("portal_uid"):
        return RedirectResponse("/dashboard", status_code=303)
    return _auth_render(
        request,
        "portal_signin.html",
        error=None,
        identifier="",
        next=next,
        ref=ref,
        error_code=auth_error,
    )


@portal.post("/signin", response_class=HTMLResponse)
def signin_submit(
    request: Request,
    identifier: str = Form(""),
    password: str = Form(""),
    next: str = Form(""),
):
    ip = client_ip(request)
    if user_throttle.blocked(ip):
        return _auth_render(
            request,
            "portal_signin.html",
            status_code=429,
            error="Too many failed attempts. Try again in a few minutes.",
            identifier=identifier.strip(),
            next=next,
        )

    key = identifier.strip().lower()
    outcome = "invalid"
    account: Optional[tuple[int, str, str, str]] = None
    with session_scope() as db:
        user = (
            db.scalar(select(User).where(or_(User.username == key, User.email == key)))
            if key
            else None
        )
        valid = verify_password(password, user.password_hash if user else _dummy())
        if user is not None and valid:
            if user.status != "active":
                outcome = "suspended"
            else:
                outcome = "ok"
                user.last_login_at = utcnow()
                account = (
                    user.id,
                    user.username,
                    user.email,
                    user.name or user.username,
                    int(user.session_version or 0),
                )

    if outcome == "invalid":
        user_throttle.fail(ip)
        return _auth_render(
            request,
            "portal_signin.html",
            status_code=401,
            error="Wrong username/email or password.",
            identifier=identifier.strip(),
            next=next,
        )
    if outcome == "suspended":
        return _auth_render(
            request,
            "portal_signin.html",
            status_code=403,
            error="This account is suspended. Please contact support.",
            identifier=identifier.strip(),
            next=next,
        )

    user_throttle.clear(ip)
    if account:
        _set_portal_session(request, *account)
    return RedirectResponse(_safe_next(next), status_code=303)


@portal.post("/signout")
def signout(request: Request):
    _clear_portal_session(request)
    for key in _OAUTH_SESSION_KEYS:
        request.session.pop(key, None)
    for key in ("email_pending", "email_next", "email_ref"):
        request.session.pop(key, None)
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------------------ OAuth (GitHub / Google)


def _oauth_fail(code: str, link_uid: Any = None) -> RedirectResponse:
    target = "/dashboard/account" if link_uid else "/signin"
    return RedirectResponse(f"{target}?auth_error={quote(code, safe='')}", status_code=303)


@portal.get("/auth/{provider}")
def oauth_start(request: Request, provider: str, next: str = "", ref: str = "", link: str = ""):
    provider = (provider or "").strip().lower()
    if provider not in oauth.PROVIDERS:
        return _oauth_fail("provider")
    linking = bool(link) and bool(request.session.get("portal_uid"))
    if not oauth.provider_enabled(provider):
        return _oauth_fail("provider_off", request.session.get("portal_uid") if linking else None)
    if link and not linking:
        return RedirectResponse("/signin?next=" + quote("/dashboard/account", safe="/"), status_code=303)

    state = oauth.new_state()
    request.session["oauth_state"] = state
    request.session["oauth_provider"] = provider
    request.session["oauth_next"] = "/dashboard/account" if linking else _safe_next(next)
    request.session["oauth_ref"] = (ref or "").strip().upper()[:32]
    if linking:
        request.session["oauth_link_uid"] = int(request.session["portal_uid"])
    else:
        request.session.pop("oauth_link_uid", None)

    redirect_uri = oauth.callback_url(provider, request)
    return RedirectResponse(oauth.authorize_url(provider, state, redirect_uri), status_code=303)


@portal.get("/auth/{provider}/callback")
async def oauth_callback(
    request: Request,
    provider: str,
    code: str = "",
    state: str = "",
    error: str = "",
):
    provider = (provider or "").strip().lower()
    saved_state = request.session.pop("oauth_state", "")
    saved_provider = request.session.pop("oauth_provider", "")
    saved_next = request.session.pop("oauth_next", "") or "/dashboard"
    saved_ref = request.session.pop("oauth_ref", "") or ""
    link_uid = request.session.pop("oauth_link_uid", None)

    if provider not in oauth.PROVIDERS or not oauth.provider_enabled(provider):
        return _oauth_fail("provider_off", link_uid)
    if not state or not saved_state or saved_provider != provider or not secrets.compare_digest(str(saved_state), str(state)):
        return _oauth_fail("state", link_uid)
    if error:
        return _oauth_fail("cancelled", link_uid)
    if not code:
        return _oauth_fail("cancelled", link_uid)

    redirect_uri = oauth.callback_url(provider, request)
    try:
        profile = await oauth.fetch_profile(request.app.state.http, provider, code, redirect_uri)
    except oauth.OAuthError as exc:
        log.warning("OAuth %s callback failed: %s", provider, exc)
        return _oauth_fail(exc.code, link_uid)

    avatar = ""
    avatar_url = profile.get("avatar_url") or ""
    if avatar_url:
        avatar = await oauth.fetch_avatar_data_url(request.app.state.http, avatar_url)

    if link_uid is not None:
        if request.session.get("portal_uid") != link_uid:
            return _oauth_fail("state", link_uid)
        try:
            with session_scope() as db:
                result = accounts.link_oauth(
                    db,
                    int(link_uid),
                    provider,
                    profile["provider_user_id"],
                    profile["email"],
                    avatar=avatar,
                )
        except IntegrityError:
            return _oauth_fail("already_linked", link_uid)
        if result != "ok":
            return _oauth_fail(result, link_uid)
        return RedirectResponse(f"/dashboard/account?linked={provider}", status_code=303)

    try:
        with session_scope() as db:
            user, err = accounts.oauth_login(
                db,
                provider=provider,
                provider_user_id=profile["provider_user_id"],
                email=profile["email"],
                name=profile.get("name", ""),
                username_seed=profile.get("login", "") or profile["email"].split("@", 1)[0],
                ref=saved_ref,
                avatar=avatar,
            )
            if user is None:
                return _oauth_fail(err or "invalid")
            account = (
                user.id,
                user.username,
                user.email,
                user.name or user.username,
                int(user.session_version or 0),
            )
    except IntegrityError:
        return _oauth_fail("invalid")

    user_throttle.clear(client_ip(request))
    _set_portal_session(request, *account)
    return RedirectResponse(_safe_next(saved_next), status_code=303)


# ------------------------------------------------------------------ email sign-in codes


@portal.get("/signin/email", response_class=HTMLResponse)
def email_signin_page(request: Request, ref: str = "", next: str = "", email: str = ""):
    if request.session.get("portal_uid"):
        return RedirectResponse("/dashboard", status_code=303)
    if not email_auth.enabled():
        return RedirectResponse("/signin?auth_error=email_off", status_code=303)
    return _auth_render(
        request, "portal_email_signin.html", email=email, ref=ref, next=next, error=None
    )


@portal.post("/signin/email", response_class=HTMLResponse)
async def email_signin_send(
    request: Request,
    email: str = Form(""),
    ref: str = Form(""),
    next: str = Form(""),
):
    if not email_auth.enabled():
        return RedirectResponse("/signin?auth_error=email_off", status_code=303)
    mail = email_auth.normalize_email(email)
    ref_code = (ref or "").strip().upper()[:32]
    next_url = _safe_next(next)
    ip = client_ip(request)
    form = {"email": mail, "ref": ref_code, "next": next_url}

    if not accounts.valid_email(mail):
        return _auth_render(
            request,
            "portal_email_signin.html",
            status_code=422,
            error="Enter a valid email address.",
            **form,
        )
    email_key = f"email:{mail}"
    if _email_send_throttle.blocked(ip) or _email_send_throttle.blocked(email_key):
        return _auth_render(
            request,
            "portal_email_signin.html",
            status_code=429,
            error="Too many code requests. Please try again in a few minutes.",
            **form,
        )
    _email_send_throttle.hit(ip)
    _email_send_throttle.hit(email_key)

    with session_scope() as db:
        site_name = runtime_settings.get(db, "site_name")
    code = await run_in_threadpool(email_auth.issue_code, mail)
    try:
        await run_in_threadpool(email_auth.send_code, mail, code, site_name)
    except Exception:  # noqa: BLE001 - smtplib / socket / TLS errors
        log.exception("Email sign-in code delivery failed")
        return _auth_render(
            request,
            "portal_email_signin.html",
            status_code=502,
            error=_AUTH_ERRORS["email_send"],
            **form,
        )

    request.session["email_pending"] = mail
    request.session["email_next"] = next_url
    request.session["email_ref"] = ref_code
    return _auth_render(
        request,
        "portal_email_verify.html",
        email=mail,
        ref=ref_code,
        next=next_url,
        ttl=config.EMAIL_CODE_TTL_MINUTES,
        error=None,
    )


@portal.get("/signin/email/verify", response_class=HTMLResponse)
def email_signin_verify_page(request: Request):
    if request.session.get("portal_uid"):
        return RedirectResponse("/dashboard", status_code=303)
    if not email_auth.enabled():
        return RedirectResponse("/signin?auth_error=email_off", status_code=303)
    pending = request.session.get("email_pending", "")
    if not pending:
        return RedirectResponse("/signin/email", status_code=303)
    return _auth_render(
        request,
        "portal_email_verify.html",
        email=pending,
        ref=request.session.get("email_ref", "") or "",
        next=_safe_next(request.session.get("email_next", "")),
        ttl=config.EMAIL_CODE_TTL_MINUTES,
        error=None,
    )


@portal.post("/signin/email/verify", response_class=HTMLResponse)
async def email_signin_verify(
    request: Request,
    email: str = Form(""),
    code: str = Form(""),
    next: str = Form(""),
):
    if not email_auth.enabled():
        return RedirectResponse("/signin?auth_error=email_off", status_code=303)
    mail = email_auth.normalize_email(email)
    pending = request.session.get("email_pending", "")
    ref_code = request.session.get("email_ref", "") or ""
    next_url = _safe_next(next or request.session.get("email_next", ""))
    ttl = config.EMAIL_CODE_TTL_MINUTES
    render_ctx = {"email": mail, "ref": ref_code, "next": next_url, "ttl": ttl}
    ip = client_ip(request)

    if not pending or pending != mail:
        return _auth_render(
            request,
            "portal_email_signin.html",
            status_code=400,
            error="That code request expired. Request a new code.",
            email=mail,
            ref=ref_code,
            next=next_url,
        )
    if user_throttle.blocked(ip):
        return _auth_render(
            request,
            "portal_email_verify.html",
            status_code=429,
            error="Too many attempts. Please request a new code in a few minutes.",
            **render_ctx,
        )

    ok = await run_in_threadpool(email_auth.verify_code, mail, code)
    if not ok:
        user_throttle.fail(ip)
        return _auth_render(
            request,
            "portal_email_verify.html",
            status_code=401,
            error="That code is wrong or has expired. Check the latest email or send a new code.",
            **render_ctx,
        )

    error_code = ""
    account: Optional[tuple[int, str, str, str, int]] = None
    try:
        with session_scope() as db:
            user, err = accounts.email_login(db, email=mail, ref=ref_code)
            if user is None:
                error_code = err or "invalid"
            else:
                account = (
                    user.id,
                    user.username,
                    user.email,
                    user.name or user.username,
                    int(user.session_version or 0),
                )
    except IntegrityError:
        error_code = "invalid"

    if account is None:
        return _auth_render(
            request,
            "portal_email_verify.html",
            status_code=403,
            error=_auth_error_message(error_code),
            **render_ctx,
        )

    user_throttle.clear(ip)
    for key in ("email_pending", "email_next", "email_ref"):
        request.session.pop(key, None)
    _set_portal_session(request, *account)
    return RedirectResponse(next_url, status_code=303)


# ------------------------------------------------------------------ linked provider management


@portal.post("/account/auth/unlink/{provider}")
def unlink_provider(request: Request, provider: str):
    uid = request.session.get("portal_uid")
    if not uid:
        return RedirectResponse("/signin?next=" + quote("/dashboard/account", safe="/"), status_code=303)
    provider = (provider or "").strip().lower()
    if provider not in oauth.PROVIDERS:
        return RedirectResponse("/dashboard/account?auth_error=provider", status_code=303)
    try:
        sv = int(request.session.get("portal_sv", 0) or 0)
        uid_int = int(uid)
    except (TypeError, ValueError):
        _clear_portal_session(request)
        return RedirectResponse("/signin", status_code=303)
    with session_scope() as db:
        user = db.get(User, uid_int)
        if user is None or user.status != "active" or int(user.session_version or 0) != sv:
            _clear_portal_session(request)
            return RedirectResponse("/signin", status_code=303)
        result = accounts.unlink_oauth(db, user, provider)
    if result != "ok":
        return RedirectResponse(f"/dashboard/account?auth_error={quote(result, safe='')}", status_code=303)
    return RedirectResponse(f"/dashboard/account?unlinked={provider}", status_code=303)


# ------------------------------------------------------------------ portal pages


@portal.get("/dashboard", response_class=HTMLResponse)
def portal_overview(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_overview.html", "overview", "overview")


@portal.get("/dashboard/keys", response_class=HTMLResponse)
def portal_keys(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_keys.html", "keys", "keys")


@portal.get("/dashboard/models", response_class=HTMLResponse)
def portal_models(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_models.html", "models", "models", **_public_context(request))


@portal.get("/dashboard/playground", response_class=HTMLResponse)
def portal_playground(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_playground.html", "playground", "playground")


@portal.get("/dashboard/usage", response_class=HTMLResponse)
def portal_usage(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_usage.html", "usage", "usage")


@portal.get("/dashboard/billing", response_class=HTMLResponse)
def portal_billing(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_billing.html", "billing", "billing")


@portal.get("/dashboard/affiliate", response_class=HTMLResponse)
def portal_affiliate(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_affiliate.html", "affiliate", "affiliate")


@portal.get("/dashboard/status", response_class=HTMLResponse)
def portal_status(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_status.html", "status", "status")


@portal.get("/dashboard/providers", response_class=HTMLResponse)
def portal_providers(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    return _portal_render(request, "portal_providers.html", "providers", "providers")


@portal.get("/dashboard/account", response_class=HTMLResponse)
def portal_account(request: Request, ident: PortalIdentity = Depends(require_user_page)):
    notice = ""
    linked = request.query_params.get("linked", "")
    unlinked = request.query_params.get("unlinked", "")
    lang = locale.resolve(request, "ui")
    if linked in oauth.PROVIDERS:
        notice = i18n.tr(lang, "{provider} connected to your account.", provider=oauth.PROVIDER_NAMES[linked])
    elif unlinked in oauth.PROVIDERS:
        notice = i18n.tr(lang, "{provider} disconnected.", provider=oauth.PROVIDER_NAMES[unlinked])
    error_code = request.query_params.get("auth_error", "")
    return _portal_render(
        request,
        "portal_account.html",
        "account",
        "account",
        account_notice=notice,
        account_error=_auth_error_message(error_code, lang) if error_code else "",
    )
