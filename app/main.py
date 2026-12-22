from __future__ import annotations

import asyncio
import logging
import os
import secrets
from contextlib import asynccontextmanager
from typing import AsyncIterator
from urllib.parse import quote, urlparse

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select
from starlette.middleware.sessions import SessionMiddleware

from . import __version__, config, models  # noqa: F401  (models import registers the tables)
from .db import Base, engine, migrate_schema, session_scope
from .deps import LoginRequired, UserLoginRequired
from .models import AdminUser
from .routers import admin_api, pages, portal_api, portal_pages, public_api, relay_api
from .security import hash_password
from .services import accounting, runtime_settings
from .services.relay import RelayError

log = logging.getLogger("gateway")


def bootstrap_admin() -> None:
    """Create the first admin account if the table is empty."""
    generated = ""
    with session_scope() as db:
        if db.scalar(select(func.count()).select_from(AdminUser)):
            return
        password = config.ADMIN_PASSWORD
        if not password:
            password = generated = secrets.token_urlsafe(12)
        db.add(AdminUser(username=config.ADMIN_USER, password_hash=hash_password(password)))

    if generated:
        path = config.DATA_DIR / "initial_admin_password.txt"
        path.write_text(f"{config.ADMIN_USER}\n{generated}\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        print("=" * 64)
        print(f" First run: admin login created.  user: {config.ADMIN_USER}  password: {generated}")
        print(f" Also saved to {path}. Change it under Settings, then delete that file.")
        print("=" * 64)


def purge_old_logs() -> None:
    with session_scope() as db:
        days = int(runtime_settings.get(db, "log_retention_days") or 0)
    if days > 0:
        deleted = accounting.purge_logs(days)
        if deleted:
            log.info("purged %s request logs older than %s days", deleted, days)


async def _janitor() -> None:
    while True:
        await asyncio.sleep(3600)
        try:
            await asyncio.to_thread(purge_old_logs)
        except Exception:
            log.exception("log purge failed")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    Base.metadata.create_all(engine)
    migrate_schema()
    bootstrap_admin()
    lock_down_db_file()
    purge_old_logs()
    app.state.http = httpx.AsyncClient(
        limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
        timeout=httpx.Timeout(120.0, connect=10.0),
        follow_redirects=False,
    )
    janitor = asyncio.create_task(_janitor())
    try:
        yield
    finally:
        janitor.cancel()
        await app.state.http.aclose()


class _BodyTooLarge(BaseException):
    """BaseException so FastAPI's body-parsing `except Exception` cannot turn it into a 400."""

    pass


def _allowed_origin(origin: str, request_host: str, scheme: str) -> bool:
    """True when an Origin/Referer host matches the request host or configured PUBLIC_URL."""
    origin = (origin or "").strip()
    if not origin or origin.lower() == "null":
        return False
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    candidates = {request_host.strip().lower()}
    if config.PUBLIC_URL:
        try:
            candidates.add(urlparse(config.PUBLIC_URL).netloc.lower())
        except ValueError:
            pass
    candidates.discard("")
    return parsed.netloc.lower() in candidates


class SecurityHeaders:
    """Pure ASGI middleware (safe with streaming responses) that adds hardening headers,
    a per-request CSP nonce, CSRF origin validation and a request body size cap."""

    HEADERS = [
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"same-origin"),
        (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
    ]
    NO_STORE_PREFIXES = ("/admin", "/account", "/dashboard", "/login", "/logout", "/signup", "/signin", "/auth/", "/language")

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        state = scope.setdefault("state", {})
        nonce = secrets.token_urlsafe(16)
        state["csp_nonce"] = nonce

        csp = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; "
            "font-src 'self'; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "form-action 'self'; "
            "frame-ancestors 'none'"
        )
        no_store = path.startswith(self.NO_STORE_PREFIXES)
        started = False

        async def send_wrapper(message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                present = {name for name, _ in message.get("headers", [])}
                extra = [h for h in self.HEADERS if h[0] not in present]
                if b"content-security-policy" not in present:
                    extra.append((b"content-security-policy", csp.encode("latin-1")))
                if (config.COOKIE_SECURE or scope.get("scheme") == "https") and b"strict-transport-security" not in present:
                    extra.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                if path.startswith("/static/") and b"cache-control" not in present:
                    extra.append((b"cache-control", b"no-cache"))
                elif no_store and b"cache-control" not in present:
                    extra.append((b"cache-control", b"no-store"))
                message["headers"] = list(message.get("headers", [])) + extra
            await send(message)

        # CSRF: unsafe browser requests carrying an Origin/Referer must come from this site.
        # API-key routes under /v1, /v1beta and /api (Ollama) are exempt (they do not rely
        # on cookies). Non-browser clients that omit both headers are allowed so CLI/test
        # clients keep working.
        if method in ("POST", "PUT", "PATCH", "DELETE") and not path.startswith(("/v1/", "/v1beta/", "/api/")):
            scope_headers = dict(scope.get("headers") or [])
            request_host = (scope_headers.get(b"host") or b"").decode("latin-1")
            origin_hdr = (scope_headers.get(b"origin") or b"").decode("latin-1")
            referer_hdr = (scope_headers.get(b"referer") or b"").decode("latin-1")
            if origin_hdr:
                ok = _allowed_origin(origin_hdr, request_host, scope.get("scheme", "http"))
            elif referer_hdr:
                ok = _allowed_origin(referer_hdr, request_host, scope.get("scheme", "http"))
            else:
                ok = True
            if not ok:
                response = JSONResponse(
                    {"error": {"message": "Cross-site request blocked.", "type": "invalid_request_error", "code": "csrf_failed"}},
                    status_code=403,
                )
                await response(scope, receive, send_wrapper)
                return

        limit = config.MAX_BODY_BYTES
        # Relay endpoints read their own body with a size cap so they can log the 413
        # in the inbound dialect; every other route (including /v1/search and /v1/models)
        # is capped here before body parsing.
        is_api = path in (
            "/v1/chat/completions",
            "/v1/completions",
            "/v1/embeddings",
            "/v1/messages",
            "/v1/messages/count_tokens",
            "/v1/responses",
            "/api/chat",
            "/api/generate",
            "/api/embeddings",
            "/api/embed",
        ) or path.startswith("/v1beta/models/")
        declared = 0
        for name, value in scope.get("headers") or []:
            if name.lower() == b"content-length":
                try:
                    declared = int(value)
                except (TypeError, ValueError):
                    declared = 0
                break
        if not is_api and declared > limit:
            response = JSONResponse(
                {"error": {"message": "Request body is too large.", "type": "invalid_request_error", "code": "body_too_large"}},
                status_code=413,
            )
            await response(scope, receive, send_wrapper)
            return

        received = 0

        async def receive_wrapper():
            nonlocal received
            message = await receive()
            if not is_api and message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLarge()
            return message

        try:
            await self.app(scope, receive_wrapper, send_wrapper)
        except _BodyTooLarge:
            if started:
                raise
            response = JSONResponse(
                {"error": {"message": "Request body is too large.", "type": "invalid_request_error", "code": "body_too_large"}},
                status_code=413,
            )
            await response(scope, receive, send_wrapper)


def lock_down_db_file() -> None:
    """The DB holds upstream API keys in clear text; keep it owner-readable only."""
    if not config.DATABASE_URL.startswith("sqlite:///"):
        return
    base = config.DATABASE_URL[len("sqlite:///"):]
    for suffix in ("", "-wal", "-shm"):
        try:
            os.chmod(base + suffix, 0o600)
        except OSError:
            pass


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI Gateway",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(SecurityHeaders)
    app.add_middleware(
        SessionMiddleware,
        secret_key=config.load_secret_key(),
        session_cookie=config.SESSION_COOKIE,
        max_age=config.SESSION_MAX_AGE,
        same_site="lax",
        https_only=config.COOKIE_SECURE,
    )
    if config.CORS_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=config.CORS_ORIGINS,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=[
                "authorization",
                "content-type",
                "x-api-key",
                "x-goog-api-key",
                "api-key",
                "anthropic-version",
                "anthropic-beta",
            ],
        )

    app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")
    app.include_router(relay_api.router)
    app.include_router(public_api.router)
    app.include_router(admin_api.router)
    app.include_router(portal_api.router)
    app.include_router(pages.public)
    app.include_router(pages.private)
    app.include_router(portal_pages.portal)

    @app.exception_handler(RelayError)
    async def _relay_error(request: Request, exc: RelayError) -> Response:
        path = request.url.path or ""
        if path.startswith("/v1/messages"):
            dialect = "anthropic"
        elif path.startswith("/v1beta/"):
            dialect = "gemini"
        elif path.startswith("/v1/responses"):
            dialect = "responses"
        elif path.startswith("/api/"):
            dialect = "ollama"
        else:
            dialect = "openai"
        return exc.response(dialect)

    @app.exception_handler(LoginRequired)
    async def _login_required(_request: Request, _exc: LoginRequired) -> Response:
        return RedirectResponse("/login", status_code=303)

    @app.exception_handler(UserLoginRequired)
    async def _user_login_required(request: Request, _exc: UserLoginRequired) -> Response:
        target = request.url.path or "/dashboard"
        if request.url.query:
            target += "?" + request.url.query
        return RedirectResponse("/signin?next=" + quote(target, safe="/?=&"), status_code=303)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    return app


app = create_app()
