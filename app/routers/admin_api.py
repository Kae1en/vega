"""JSON API behind the admin UI. Every route requires the admin session cookie."""

from __future__ import annotations

import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from math import ceil
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import config, i18n
from ..db import get_db, session_scope
from ..deps import require_admin_api
from ..models import (
    AdminUser,
    ApiToken,
    Channel,
    EmailCode,
    ModelPool,
    ModelPrice,
    OAuthAccount,
    RequestLog,
    User,
    Voucher,
    VoucherRedemption,
    WalletTransaction,
)
from ..security import generate_api_key, hash_key, hash_password, verify_password
from ..services import accounting, routing, runtime_settings, upstream
from ..services.relay import Caller, playground_serving, relay
from ..utils import client_ip, iso, mask_secret, utcnow

router = APIRouter(prefix="/admin/api", dependencies=[Depends(require_admin_api)])

_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_PROTECTED_HEADERS = {
    "authorization",
    "proxy-authorization",
    "accept",
    "content-type",
    "content-length",
    "host",
    "connection",
    "transfer-encoding",
    "cookie",
}


def _clean_headers(value: dict[str, str]) -> dict[str, str]:
    """Validate admin-supplied upstream headers and reject protected or malformed ones."""
    out: dict[str, str] = {}
    seen: set[str] = set()
    for raw_name, raw_value in value.items():
        name = (raw_name or "").strip()
        val = (raw_value or "").strip()
        if not name and not val:
            continue
        if not name or not val:
            continue
        if not _HEADER_NAME_RE.match(name):
            raise ValueError(f"Invalid header name: {name!r}")
        lower = name.lower()
        if lower in _PROTECTED_HEADERS:
            raise ValueError(f"Header '{name}' is managed by the gateway and cannot be set here.")
        if lower in seen:
            raise ValueError(f"Duplicate header: {name}")
        if any(ord(ch) < 32 and ch != "\t" or ord(ch) == 127 for ch in val) or len(val) > 4096:
            raise ValueError(f"Invalid header value for '{name}'.")
        seen.add(lower)
        out[name] = val
    return out


def _safe_upstream_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """Filter stored headers down to safe, non-protected ones (legacy rows may predate validation)."""
    out: dict[str, str] = {}
    for raw_name, raw_value in (headers or {}).items():
        name = str(raw_name or "").strip()
        val = str(raw_value or "").strip()
        if not name or not val or name.lower() in _PROTECTED_HEADERS:
            continue
        if not _HEADER_NAME_RE.match(name):
            continue
        if any((ord(ch) < 32 and ch != "\t") or ord(ch) == 127 for ch in val) or len(val) > 4096:
            continue
        out[name] = val
    return out


def _same_url_host(a: str, b: str) -> bool:
    try:
        pa = urlparse(a)
        pb = urlparse(b)
    except ValueError:
        return False
    if not pa.hostname or not pb.hostname:
        return False
    port_a = pa.port or (443 if pa.scheme == "https" else 80)
    port_b = pb.port or (443 if pb.scheme == "https" else 80)
    return pa.hostname.lower() == pb.hostname.lower() and port_a == port_b


# ---------------------------------------------------------------- schemas


class ChannelIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    provider: str = Field("custom", max_length=40)
    protocol: str = Field("openai", max_length=20)
    base_url: str = Field(min_length=8, max_length=500)
    api_key: str = ""
    models: list[str] = Field(default_factory=list)
    model_mapping: dict[str, str] = Field(default_factory=dict)
    extra_headers: dict[str, str] = Field(default_factory=dict)
    priority: int = Field(0, ge=-1000, le=1000)
    weight: int = Field(1, ge=1, le=1000)
    timeout: float = Field(120.0, ge=5, le=1800)
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name is required")
        return value

    @field_validator("protocol")
    @classmethod
    def _protocol(cls, value: str) -> str:
        proto = (value or "openai").strip().lower()
        if proto not in upstream.PROTOCOLS:
            raise ValueError("protocol must be one of: " + ", ".join(upstream.PROTOCOLS))
        return proto

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return value

    @field_validator("api_key")
    @classmethod
    def _api_key(cls, value: str) -> str:
        return value.strip()

    @field_validator("models")
    @classmethod
    def _models(cls, value: list[str]) -> list[str]:
        seen: list[str] = []
        for item in value:
            item = item.strip()
            if item and item not in seen:
                seen.append(item)
        return seen

    @field_validator("model_mapping")
    @classmethod
    def _pairs(cls, value: dict[str, str]) -> dict[str, str]:
        return {k.strip(): v.strip() for k, v in value.items() if k.strip() and v.strip()}

    @field_validator("extra_headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        return _clean_headers(value)


class FetchModelsIn(BaseModel):
    channel_id: Optional[int] = None
    protocol: Optional[str] = None
    base_url: str = ""
    api_key: str = ""
    extra_headers: dict[str, str] = Field(default_factory=dict)

    @field_validator("protocol")
    @classmethod
    def _protocol(cls, value: Optional[str]) -> Optional[str]:
        if value is None or not value.strip():
            return None
        proto = value.strip().lower()
        if proto not in upstream.PROTOCOLS:
            raise ValueError("protocol must be one of: " + ", ".join(upstream.PROTOCOLS))
        return proto

    @field_validator("extra_headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        return _clean_headers(value)


class ProbeIn(BaseModel):
    mode: str = Field("models", pattern="^(models|chat)$")
    model: str = ""


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    quota_usd: float = Field(0.0, ge=0)
    rpm_limit: int = Field(0, ge=0, le=100000)
    allowed_models: list[str] = Field(default_factory=list)
    expires_at: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name is required")
        return value

    @field_validator("allowed_models")
    @classmethod
    def _allowed(cls, value: list[str]) -> list[str]:
        return [m for m in dict.fromkeys(v.strip() for v in value) if m]


class PriceIn(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    input_per_mtok: float = Field(0.0, ge=0)
    output_per_mtok: float = Field(0.0, ge=0)
    note: str = Field("", max_length=200)
    context_length: int = Field(0, ge=0, le=10_000_000)
    max_output_tokens: int = Field(0, ge=0, le=10_000_000)
    free: bool = False
    endpoint_url: str = Field("", max_length=500)
    endpoint_api_key: str = Field("", max_length=500)

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("model is required")
        return value

    @field_validator("endpoint_url")
    @classmethod
    def _endpoint_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("endpoint_url must start with http:// or https://")
        return value

    @field_validator("endpoint_api_key", "note")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class PoolMemberIn(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    weight: int = Field(1, ge=1, le=1000)

    @field_validator("model")
    @classmethod
    def _model(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("model is required")
        if "*" in value or "?" in value or any(ch.isspace() for ch in value):
            raise ValueError("pool members must be exact model names (no wildcards or spaces)")
        return value


class PoolIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=300)
    strategy: str = Field("failover")
    free: bool = False
    enabled: bool = True
    members: list[PoolMemberIn] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name is required")
        if "*" in value or "?" in value or any(ch.isspace() for ch in value):
            raise ValueError("pool name must be a single model id without spaces or wildcards")
        return value

    @field_validator("strategy")
    @classmethod
    def _strategy(cls, value: str) -> str:
        value = (value or "failover").strip().lower()
        if value not in routing.STRATEGIES:
            raise ValueError("strategy must be 'failover' or 'random'")
        return value

    @field_validator("members")
    @classmethod
    def _members(cls, value: list[PoolMemberIn]) -> list[PoolMemberIn]:
        if not value:
            raise ValueError("add at least one member model")
        if len(value) > 20:
            raise ValueError("a pool can hold at most 20 models")
        return value


class SettingsIn(BaseModel):
    site_name: str = Field("AI Gateway", min_length=1, max_length=60)
    ui_language: str = Field(default_factory=lambda: i18n.normalize(config.DEFAULT_LANGUAGE))
    admin_language: str = Field(default_factory=lambda: i18n.normalize(config.ADMIN_LANGUAGE))
    inject_stream_usage: bool = True
    auto_disable_after: int = Field(5, ge=0, le=1000)
    log_retention_days: int = Field(30, ge=0, le=3650)
    allow_signups: bool = True
    signup_bonus_usd: float = Field(1.0, ge=0, le=100000)
    affiliate_enabled: bool = True
    affiliate_rate_pct: float = Field(10.0, ge=0, le=100)

    @field_validator("ui_language", "admin_language")
    @classmethod
    def _language(cls, value: str) -> str:
        code = (value or "").strip().lower()
        if not i18n.is_supported(code):
            raise ValueError("unsupported language")
        return code


class PasswordIn(BaseModel):
    current: str
    new: str = Field(min_length=8, max_length=200)


class PurgeIn(BaseModel):
    days: int = Field(ge=0, le=3650)


class VoucherIn(BaseModel):
    code: str = Field("", max_length=48)
    amount_usd: float = Field(gt=0, le=100000)
    note: str = Field("", max_length=160)
    max_uses: int = Field(1, ge=1, le=100000)
    expires_at: Optional[str] = None

    @field_validator("note")
    @classmethod
    def _note(cls, value: str) -> str:
        return value.strip()


class UserWalletIn(BaseModel):
    amount_usd: float = Field(ge=-100000, le=100000)
    description: str = Field("", max_length=200)

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        return value.strip()


class UserStatusIn(BaseModel):
    status: str = Field(pattern="^(active|suspended)$")


class UserPasswordIn(BaseModel):
    new: str = Field(min_length=8, max_length=200)


# ---------------------------------------------------------------- serializers


def channel_out(c: Channel) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "provider": c.provider,
        "protocol": upstream.normalize_protocol(c.protocol),
        "base_url": c.base_url,
        "api_key_masked": mask_secret(c.api_key),
        "has_key": bool(c.api_key),
        "models": c.models or [],
        "model_mapping": c.model_mapping or {},
        "extra_headers": c.extra_headers or {},
        "priority": c.priority,
        "weight": c.weight,
        "timeout": c.timeout,
        "enabled": c.enabled,
        "consecutive_failures": c.consecutive_failures,
        "total_requests": c.total_requests,
        "total_failures": c.total_failures,
        "last_test_at": iso(c.last_test_at),
        "last_test_ok": c.last_test_ok,
        "last_test_ms": c.last_test_ms,
        "last_error": c.last_error,
        "created_at": iso(c.created_at),
    }


def token_out(t: ApiToken) -> dict[str, Any]:
    return {
        "id": t.id,
        "name": t.name,
        "user_id": t.user_id,
        "key_display": f"{t.key_prefix}...{t.key_hint}",
        "enabled": t.enabled,
        "quota_usd": t.quota_usd,
        "used_usd": t.used_usd,
        "used_tokens": t.used_tokens,
        "request_count": t.request_count,
        "allowed_models": t.allowed_models or [],
        "rpm_limit": t.rpm_limit,
        "expires_at": iso(t.expires_at),
        "expired": bool(t.expires_at and t.expires_at < utcnow()),
        "created_at": iso(t.created_at),
        "last_used_at": iso(t.last_used_at),
    }


def voucher_out(v: Voucher) -> dict[str, Any]:
    expired = bool(v.expires_at and v.expires_at < utcnow())
    return {
        "id": v.id,
        "code": v.code,
        "amount_usd": v.amount_usd,
        "note": v.note,
        "max_uses": v.max_uses,
        "uses": v.uses,
        "expires_at": iso(v.expires_at),
        "expired": expired,
        "exhausted": v.uses >= v.max_uses,
        "created_at": iso(v.created_at),
    }


def _new_voucher_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "GW-" + "".join(secrets.choice(alphabet) for _ in range(4)) + "-" + "".join(
        secrets.choice(alphabet) for _ in range(4)
    )


def price_out(p: ModelPrice) -> dict[str, Any]:
    return {
        "id": p.id,
        "model": p.model,
        "input_per_mtok": p.input_per_mtok,
        "output_per_mtok": p.output_per_mtok,
        "note": p.note,
        "context_length": int(p.context_length or 0),
        "max_output_tokens": int(p.max_output_tokens or 0),
        "free": bool(p.free),
        "endpoint_url": p.endpoint_url or "",
        "endpoint_api_key_masked": mask_secret(p.endpoint_api_key or ""),
        "has_endpoint_key": bool(p.endpoint_api_key),
    }


def pool_out(pool: ModelPool, info: dict[str, dict]) -> dict[str, Any]:
    members = []
    for item in routing.normalize_members(pool.members):
        cfg = info.get(item["model"], {})
        members.append(
            {
                "model": item["model"],
                "weight": item["weight"],
                "available": bool(cfg.get("available")),
                "routes": cfg.get("routes", []),
                "free": bool(cfg.get("free")),
                "input_per_mtok": cfg.get("input_per_mtok", 0.0),
                "output_per_mtok": cfg.get("output_per_mtok", 0.0),
                "context_length": cfg.get("context_length", 0),
                "max_output_tokens": cfg.get("max_output_tokens", 0),
            }
        )
    effective_free = bool(pool.free) or (bool(members) and all(m["free"] for m in members))
    return {
        "id": pool.id,
        "name": pool.name,
        "description": pool.description or "",
        "strategy": pool.strategy or "failover",
        "free": bool(pool.free),
        "effective_free": effective_free,
        "enabled": bool(pool.enabled),
        "members": members,
        "available_count": sum(1 for m in members if m["available"]),
        "created_at": iso(pool.created_at),
    }


def log_out(r: RequestLog) -> dict[str, Any]:
    return {
        "id": r.id,
        "ts": iso(r.ts),
        "token_name": r.token_name,
        "channel_name": r.channel_name,
        "endpoint": r.endpoint,
        "model": r.model,
        "upstream_model": r.upstream_model,
        "stream": r.stream,
        "status_code": r.status_code,
        "success": r.success,
        "prompt_tokens": r.prompt_tokens,
        "completion_tokens": r.completion_tokens,
        "total_tokens": r.total_tokens,
        "cost_usd": r.cost_usd,
        "estimated": r.estimated,
        "latency_ms": r.latency_ms,
        "ttfb_ms": r.ttfb_ms,
        "attempts": r.attempts,
        "error": r.error,
        "client_ip": r.client_ip,
    }


def _get_or_404(db: Session, model: type, row_id: int, label: str):
    row = db.get(model, row_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"{label} not found")
    return row


def _parse_expiry(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        if len(value) == 10:
            return datetime.fromisoformat(value) + timedelta(hours=23, minutes=59, seconds=59)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="expires_at must be an ISO date or datetime")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


# ---------------------------------------------------------------- upstream probes


async def _call_upstream(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    headers: dict[str, str],
    timeout: float,
    json_body: Optional[dict] = None,
) -> tuple[Optional[httpx.Response], int, str]:
    started = time.perf_counter()
    try:
        resp = await http.request(
            method,
            url,
            headers=headers,
            json=json_body,
            timeout=httpx.Timeout(timeout, connect=min(10.0, timeout)),
        )
    except httpx.HTTPError as exc:
        return None, int((time.perf_counter() - started) * 1000), f"{type(exc).__name__}: {exc}"
    return resp, int((time.perf_counter() - started) * 1000), ""


def _parse_model_ids(payload: Any, protocol: str = "openai") -> list[str]:
    return upstream.parse_model_ids(payload, protocol)


# ---------------------------------------------------------------- channels


def _ensure_models_not_pools(db: Session, models: list[str]) -> None:
    pools = {p.name for p in db.scalars(select(ModelPool)).all()}
    if not pools:
        return
    for model in models or []:
        if not model:
            continue
        if routing.is_pattern(model):
            for name in pools:
                if routing.matches([model], name):
                    raise HTTPException(
                        status_code=409,
                        detail=f"Channel model pattern '{model}' matches routing pool '{name}'. Pick a different model or rename the pool.",
                    )
        elif model in pools:
            raise HTTPException(
                status_code=409,
                detail=f"'{model}' is a routing pool name and cannot also be a channel model.",
            )


@router.get("/channels")
def list_channels(db: Session = Depends(get_db)):
    rows = db.scalars(select(Channel).order_by(Channel.priority.desc(), Channel.id)).all()
    return [channel_out(c) for c in rows]


@router.post("/channels", status_code=201)
def create_channel(payload: ChannelIn, db: Session = Depends(get_db)):
    _ensure_models_not_pools(db, payload.models)
    channel = Channel(
        name=payload.name,
        provider=payload.provider,
        protocol=payload.protocol,
        base_url=payload.base_url,
        api_key=payload.api_key,
        models=payload.models,
        model_mapping=payload.model_mapping,
        extra_headers=payload.extra_headers,
        priority=payload.priority,
        weight=payload.weight,
        timeout=payload.timeout,
        enabled=payload.enabled,
    )
    db.add(channel)
    db.commit()
    return channel_out(channel)


@router.post("/channels/fetch-models")
async def fetch_models(payload: FetchModelsIn, request: Request):
    base = payload.base_url.strip().rstrip("/")
    key = payload.api_key.strip()
    protocol = payload.protocol or "openai"
    headers = dict(payload.extra_headers)
    if payload.channel_id is not None:
        with session_scope() as db:
            stored = db.get(Channel, payload.channel_id)
            if stored is not None:
                requested_base = base
                base = base or stored.base_url
                same_host = _same_url_host(requested_base, stored.base_url) if requested_base else True
                if not key and same_host:
                    key = stored.api_key
                if payload.protocol is None:
                    protocol = upstream.normalize_protocol(stored.protocol)
                headers = headers or dict(stored.extra_headers or {})
    if not base.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="A valid base URL is required.")

    url, request_headers = upstream.model_list_request(
        protocol, base, key, _safe_upstream_headers(headers)
    )
    resp, _, error = await _call_upstream(request.app.state.http, "GET", url, request_headers, 20.0)
    if resp is None:
        raise HTTPException(status_code=502, detail=f"Could not reach the upstream: {error}")
    if resp.status_code >= 300:
        raise HTTPException(status_code=502, detail=f"Upstream answered HTTP {resp.status_code}: {resp.text[:200]}")
    try:
        ids = _parse_model_ids(resp.json(), protocol)
    except ValueError:
        raise HTTPException(status_code=502, detail="Upstream /models did not return JSON.")
    return {"models": ids}


@router.put("/channels/{channel_id}")
def update_channel(channel_id: int, payload: ChannelIn, db: Session = Depends(get_db)):
    channel = _get_or_404(db, Channel, channel_id, "Channel")
    _ensure_models_not_pools(db, payload.models)
    host_changed = not _same_url_host(channel.base_url, payload.base_url)
    channel.name = payload.name
    channel.provider = payload.provider
    channel.protocol = payload.protocol
    channel.base_url = payload.base_url
    if payload.api_key:
        channel.api_key = payload.api_key
    elif host_changed:
        # Never send the old host's API key to a different upstream host.
        channel.api_key = ""
    channel.models = payload.models
    channel.model_mapping = payload.model_mapping
    channel.extra_headers = payload.extra_headers
    channel.priority = payload.priority
    channel.weight = payload.weight
    channel.timeout = payload.timeout
    if payload.enabled and not channel.enabled:
        channel.consecutive_failures = 0
    channel.enabled = payload.enabled
    db.commit()
    return channel_out(channel)


@router.post("/channels/{channel_id}/toggle")
def toggle_channel(channel_id: int, db: Session = Depends(get_db)):
    channel = _get_or_404(db, Channel, channel_id, "Channel")
    channel.enabled = not channel.enabled
    if channel.enabled:
        channel.consecutive_failures = 0
    db.commit()
    return channel_out(channel)


@router.delete("/channels/{channel_id}")
def delete_channel(channel_id: int, db: Session = Depends(get_db)):
    channel = _get_or_404(db, Channel, channel_id, "Channel")
    db.delete(channel)
    db.commit()
    return {"ok": True}


@router.post("/channels/{channel_id}/test")
async def test_channel(channel_id: int, request: Request, payload: Optional[ProbeIn] = None):
    payload = payload or ProbeIn()
    with session_scope() as db:
        channel = db.get(Channel, channel_id)
        if channel is None:
            raise HTTPException(status_code=404, detail="Channel not found")
        base = channel.base_url
        key = channel.api_key
        protocol = upstream.normalize_protocol(channel.protocol)
        headers = dict(channel.extra_headers or {})
        mapping = dict(channel.model_mapping or {})
        timeout = min(float(channel.timeout), 30.0)
        models = list(channel.models or [])

    http = request.app.state.http
    safe_headers = _safe_upstream_headers(headers)
    if payload.mode == "chat":
        model = payload.model or next((m for m in models if not routing.is_pattern(m)), "")
        if not model:
            raise HTTPException(status_code=422, detail="Pick a model for the chat test.")
        url, request_headers, body = upstream.chat_probe_request(
            protocol, base, key, mapping.get(model, model), safe_headers
        )
        resp, ms, error = await _call_upstream(http, "POST", url, request_headers, timeout, body)
    else:
        url, request_headers = upstream.model_list_request(protocol, base, key, safe_headers)
        resp, ms, error = await _call_upstream(http, "GET", url, request_headers, timeout)

    ok = resp is not None and resp.status_code < 300
    if resp is None:
        detail = error
    elif ok:
        detail = f"HTTP {resp.status_code}"
        if payload.mode == "models":
            try:
                detail += f" - {len(_parse_model_ids(resp.json(), protocol))} models listed"
            except ValueError:
                pass
    else:
        detail = f"HTTP {resp.status_code}: {resp.text[:200]}"

    with session_scope() as db:
        channel = db.get(Channel, channel_id)
        if channel is not None:
            channel.last_test_at = utcnow()
            channel.last_test_ok = ok
            channel.last_test_ms = ms
            channel.last_error = None if ok else detail[:500]
    return {"ok": ok, "ms": ms, "detail": detail}


# ---------------------------------------------------------------- tokens


@router.get("/tokens")
def list_tokens(db: Session = Depends(get_db)):
    rows = db.scalars(select(ApiToken).order_by(ApiToken.id.desc())).all()
    return [token_out(t) for t in rows]


@router.post("/tokens", status_code=201)
def create_token(payload: TokenIn, db: Session = Depends(get_db)):
    key = generate_api_key()
    token = ApiToken(
        name=payload.name,
        key_hash=hash_key(key),
        key_prefix=key[:10],
        key_hint=key[-4:],
        enabled=payload.enabled,
        quota_usd=payload.quota_usd,
        rpm_limit=payload.rpm_limit,
        allowed_models=payload.allowed_models,
        expires_at=_parse_expiry(payload.expires_at),
    )
    db.add(token)
    db.commit()
    return {**token_out(token), "key": key}


@router.put("/tokens/{token_id}")
def update_token(token_id: int, payload: TokenIn, db: Session = Depends(get_db)):
    token = _get_or_404(db, ApiToken, token_id, "Token")
    token.name = payload.name
    token.enabled = payload.enabled
    token.quota_usd = payload.quota_usd
    token.rpm_limit = payload.rpm_limit
    token.allowed_models = payload.allowed_models
    token.expires_at = _parse_expiry(payload.expires_at)
    db.commit()
    return token_out(token)


@router.post("/tokens/{token_id}/reset-usage")
def reset_token_usage(token_id: int, db: Session = Depends(get_db)):
    token = _get_or_404(db, ApiToken, token_id, "Token")
    token.used_usd = 0.0
    token.used_tokens = 0
    token.request_count = 0
    db.commit()
    return token_out(token)


@router.delete("/tokens/{token_id}")
def delete_token(token_id: int, db: Session = Depends(get_db)):
    token = _get_or_404(db, ApiToken, token_id, "Token")
    db.delete(token)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- models and prices


@router.get("/models")
def list_gateway_models():
    return {"models": routing.list_models(None)}


@router.get("/prices")
def list_prices(db: Session = Depends(get_db)):
    prices = db.scalars(select(ModelPrice).order_by(ModelPrice.model)).all()
    served: dict[str, list[str]] = {}
    for channel in db.scalars(select(Channel).order_by(Channel.id)).all():
        for model in channel.models or []:
            if not routing.is_pattern(model):
                served.setdefault(model, []).append(channel.name)
    discovered = [{"model": m, "channels": names} for m, names in sorted(served.items())]
    return {"prices": [price_out(p) for p in prices], "discovered": discovered}


@router.put("/prices")
def upsert_price(payload: PriceIn, db: Session = Depends(get_db)):
    row = db.scalar(select(ModelPrice).where(ModelPrice.model == payload.model))
    if row is None:
        pool = db.scalar(select(ModelPool).where(ModelPool.name == payload.model))
        if pool is not None:
            raise HTTPException(
                status_code=409,
                detail="This name is a routing pool. Configure its member models or mark the pool free in Routing pools.",
            )
        row = ModelPrice(model=payload.model)
        db.add(row)
    row.input_per_mtok = payload.input_per_mtok
    row.output_per_mtok = payload.output_per_mtok
    row.note = payload.note
    row.context_length = payload.context_length
    row.max_output_tokens = payload.max_output_tokens
    row.free = payload.free
    old_endpoint = row.endpoint_url or ""
    row.endpoint_url = payload.endpoint_url
    if payload.endpoint_url:
        if payload.endpoint_api_key:
            row.endpoint_api_key = payload.endpoint_api_key
        elif old_endpoint and not _same_url_host(old_endpoint, payload.endpoint_url):
            row.endpoint_api_key = ""
    else:
        row.endpoint_api_key = ""
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Model settings were changed concurrently; try again.") from None
    return price_out(row)


@router.delete("/prices/{price_id}")
def delete_price(price_id: int, db: Session = Depends(get_db)):
    row = _get_or_404(db, ModelPrice, price_id, "Price")
    db.delete(row)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- routing pools


def _validate_pool(payload: PoolIn, db: Session, current: Optional[ModelPool] = None) -> list[dict]:
    clash = db.scalar(select(ModelPool).where(ModelPool.name == payload.name))
    if clash is not None and (current is None or clash.id != current.id):
        raise HTTPException(status_code=409, detail=f"A routing pool named '{payload.name}' already exists.")
    price_row = db.scalar(select(ModelPrice).where(ModelPrice.model == payload.name))
    channel_models = {
        m
        for channel in db.scalars(select(Channel)).all()
        for m in (channel.models or [])
        if not routing.is_pattern(m)
    }
    if price_row is not None or payload.name in channel_models:
        raise HTTPException(
            status_code=409,
            detail=f"'{payload.name}' is already a model name or has model settings. Pick a different pool name.",
        )

    other_pools = {
        p.name for p in db.scalars(select(ModelPool)).all() if current is None or p.id != current.id
    }
    seen: set[str] = set()
    members: list[dict] = []
    for item in payload.members:
        if item.model == payload.name:
            raise HTTPException(status_code=422, detail="A pool cannot include itself as a member.")
        if item.model in other_pools:
            raise HTTPException(
                status_code=422, detail=f"'{item.model}' is another routing pool; pools cannot be nested."
            )
        if item.model in seen:
            raise HTTPException(status_code=422, detail=f"'{item.model}' is listed more than once.")
        seen.add(item.model)
        members.append({"model": item.model, "weight": item.weight})
    return members


@router.get("/pools")
def list_pools(db: Session = Depends(get_db)):
    rows = db.scalars(select(ModelPool).order_by(ModelPool.id)).all()
    names = [m["model"] for p in rows for m in routing.normalize_members(p.members)]
    info = routing.describe_models(names)
    return {"pools": [pool_out(p, info) for p in rows], "models": routing.pool_candidates()}


@router.post("/pools", status_code=201)
def create_pool(payload: PoolIn, db: Session = Depends(get_db)):
    members = _validate_pool(payload, db)
    pool = ModelPool(
        name=payload.name,
        description=payload.description,
        strategy=payload.strategy,
        members=members,
        free=payload.free,
        enabled=payload.enabled,
    )
    db.add(pool)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"A routing pool named '{payload.name}' already exists.") from None
    info = routing.describe_models([m["model"] for m in members])
    return pool_out(pool, info)


@router.put("/pools/{pool_id}")
def update_pool(pool_id: int, payload: PoolIn, db: Session = Depends(get_db)):
    pool = _get_or_404(db, ModelPool, pool_id, "Pool")
    members = _validate_pool(payload, db, current=pool)
    pool.name = payload.name
    pool.description = payload.description
    pool.strategy = payload.strategy
    pool.members = members
    pool.free = payload.free
    pool.enabled = payload.enabled
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"A routing pool named '{payload.name}' already exists.") from None
    info = routing.describe_models([m["model"] for m in members])
    return pool_out(pool, info)


@router.post("/pools/{pool_id}/toggle")
def toggle_pool(pool_id: int, db: Session = Depends(get_db)):
    pool = _get_or_404(db, ModelPool, pool_id, "Pool")
    pool.enabled = not pool.enabled
    db.commit()
    info = routing.describe_models([m["model"] for m in routing.normalize_members(pool.members)])
    return pool_out(pool, info)


@router.delete("/pools/{pool_id}")
def delete_pool(pool_id: int, db: Session = Depends(get_db)):
    pool = _get_or_404(db, ModelPool, pool_id, "Pool")
    db.delete(pool)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- logs


@router.get("/logs")
def list_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    model: str = "",
    token: str = "",
    channel: str = "",
    status: str = "",
    q: str = "",
    db: Session = Depends(get_db),
):
    conds = []
    if model:
        conds.append(func.lower(RequestLog.model).contains(model.lower(), autoescape=True))
    if token:
        conds.append(func.lower(RequestLog.token_name).contains(token.lower(), autoescape=True))
    if channel:
        conds.append(func.lower(RequestLog.channel_name).contains(channel.lower(), autoescape=True))
    if status == "ok":
        conds.append(RequestLog.success.is_(True))
    elif status == "error":
        conds.append(RequestLog.success.is_(False))
    if q:
        needle = q.lower()
        conds.append(
            or_(
                func.lower(RequestLog.error).contains(needle, autoescape=True),
                func.lower(RequestLog.client_ip).contains(needle, autoescape=True),
            )
        )
    total = db.scalar(select(func.count()).select_from(RequestLog).where(*conds)) or 0
    rows = db.scalars(
        select(RequestLog).where(*conds).order_by(RequestLog.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return {"total": total, "page": page, "page_size": page_size, "items": [log_out(r) for r in rows]}


@router.post("/logs/purge")
def purge_logs(payload: PurgeIn):
    if payload.days == 0:
        with session_scope() as db:
            deleted = int(db.execute(delete(RequestLog)).rowcount or 0)
    else:
        deleted = accounting.purge_logs(payload.days)
    return {"deleted": deleted}


# ---------------------------------------------------------------- stats


@router.get("/stats")
def stats(hours: int = Query(24, ge=1, le=720), db: Session = Depends(get_db)):
    daily = hours > 48
    step = timedelta(days=1) if daily else timedelta(hours=1)
    now = utcnow()
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) if daily else now.replace(minute=0, second=0, microsecond=0)
    count = ceil(hours / (24 if daily else 1))
    first = end - step * (count - 1)

    buckets = [{"t": iso(first + step * i), "ok": 0, "err": 0} for i in range(count)]
    for ts, success in db.execute(select(RequestLog.ts, RequestLog.success).where(RequestLog.ts >= first)).all():
        index = int((ts - first) / step)
        if 0 <= index < count:
            buckets[index]["ok" if success else "err"] += 1

    row = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(case((RequestLog.success.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(RequestLog.prompt_tokens), 0),
            func.coalesce(func.sum(RequestLog.completion_tokens), 0),
            func.coalesce(func.sum(RequestLog.cost_usd), 0.0),
            func.coalesce(func.avg(RequestLog.latency_ms), 0.0),
        ).where(RequestLog.ts >= first)
    ).one()
    requests, ok, prompt_tokens, completion_tokens, cost, avg_latency = row

    top = db.execute(
        select(
            RequestLog.model,
            func.count(),
            func.coalesce(func.sum(RequestLog.total_tokens), 0),
            func.coalesce(func.sum(RequestLog.cost_usd), 0.0),
        )
        .where(RequestLog.ts >= first, RequestLog.model != "")
        .group_by(RequestLog.model)
        .order_by(func.count().desc())
        .limit(8)
    ).all()

    channels_total = db.scalar(select(func.count()).select_from(Channel)) or 0
    channels_active = db.scalar(select(func.count()).select_from(Channel).where(Channel.enabled.is_(True))) or 0
    tokens_total = db.scalar(select(func.count()).select_from(ApiToken)) or 0
    tokens_active = db.scalar(select(func.count()).select_from(ApiToken).where(ApiToken.enabled.is_(True))) or 0

    return {
        "hours": hours,
        "daily": daily,
        "since": iso(first),
        "totals": {
            "requests": int(requests),
            "ok": int(ok),
            "errors": int(requests) - int(ok),
            "prompt_tokens": int(prompt_tokens),
            "completion_tokens": int(completion_tokens),
            "cost_usd": float(cost),
            "avg_latency_ms": int(avg_latency),
        },
        "buckets": buckets,
        "top_models": [{"model": m, "requests": int(n), "tokens": int(t), "cost_usd": float(c)} for m, n, t, c in top],
        "channels_total": channels_total,
        "channels_active": channels_active,
        "tokens_total": tokens_total,
        "tokens_active": tokens_active,
    }


# ---------------------------------------------------------------- vouchers


@router.get("/vouchers")
def list_vouchers(db: Session = Depends(get_db)):
    rows = db.scalars(select(Voucher).order_by(Voucher.id.desc())).all()
    return [voucher_out(v) for v in rows]


@router.post("/vouchers", status_code=201)
def create_voucher(payload: VoucherIn, db: Session = Depends(get_db)):
    code = payload.code.strip().upper()
    if code:
        if len(code) < 3:
            raise HTTPException(status_code=422, detail="Voucher code must be at least 3 characters.")
        if any(ch.isspace() for ch in code):
            raise HTTPException(status_code=422, detail="Voucher code cannot contain spaces.")
        if db.scalar(select(Voucher).where(func.upper(Voucher.code) == code)) is not None:
            raise HTTPException(status_code=409, detail="That voucher code already exists.")
    else:
        for _ in range(25):
            code = _new_voucher_code()
            if db.scalar(select(Voucher).where(Voucher.code == code)) is None:
                break
        else:
            raise HTTPException(status_code=500, detail="Could not generate a unique voucher code.")
    voucher = Voucher(
        code=code,
        amount_usd=round(float(payload.amount_usd), 4),
        note=payload.note,
        max_uses=payload.max_uses,
        expires_at=_parse_expiry(payload.expires_at),
    )
    db.add(voucher)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That voucher code already exists.") from None
    return voucher_out(voucher)


@router.delete("/vouchers/{voucher_id}")
def delete_voucher(voucher_id: int, db: Session = Depends(get_db)):
    voucher = _get_or_404(db, Voucher, voucher_id, "Voucher")
    db.execute(delete(VoucherRedemption).where(VoucherRedemption.voucher_id == voucher.id))
    db.delete(voucher)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- affiliates


@router.get("/affiliates")
def list_affiliates(db: Session = Depends(get_db)):
    enabled = bool(runtime_settings.get(db, "affiliate_enabled"))
    rate = float(runtime_settings.get(db, "affiliate_rate_pct") or 0.0)
    counts = db.execute(
        select(
            User.referred_by_id,
            func.count(),
            func.coalesce(func.sum(case((User.status == "active", 1), else_=0)), 0),
        )
        .where(User.referred_by_id.isnot(None))
        .group_by(User.referred_by_id)
    ).all()
    ids = [row[0] for row in counts]
    referrers = {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids))).all()} if ids else {}
    earnings = {
        uid: float(amount)
        for uid, amount in db.execute(
            select(WalletTransaction.user_id, func.coalesce(func.sum(WalletTransaction.amount_usd), 0.0))
            .where(WalletTransaction.kind == "affiliate")
            .group_by(WalletTransaction.user_id)
        ).all()
    }
    total_earned = float(
        db.scalar(
            select(func.coalesce(func.sum(WalletTransaction.amount_usd), 0.0)).where(
                WalletTransaction.kind == "affiliate"
            )
        )
        or 0.0
    )
    rows = []
    for referrer_id, total, active in counts:
        user = referrers.get(referrer_id)
        if user is None:
            continue
        rows.append(
            {
                "id": user.id,
                "username": user.username,
                "code": user.referral_code,
                "referrals": int(total),
                "active": int(active),
                "earned_usd": round(earnings.get(user.id, 0.0), 6),
                "joined_at": iso(user.created_at),
            }
        )
    rows.sort(key=lambda r: (r["earned_usd"], r["referrals"]), reverse=True)
    recent = db.execute(
        select(WalletTransaction, User.username)
        .join(User, User.id == WalletTransaction.user_id)
        .where(WalletTransaction.kind == "affiliate")
        .order_by(WalletTransaction.id.desc())
        .limit(25)
    ).all()
    return {
        "enabled": enabled,
        "rate_pct": rate,
        "totals": {
            "referrers": len(rows),
            "referrals": sum(r["referrals"] for r in rows),
            "earned_usd": round(total_earned, 6),
        },
        "affiliates": rows,
        "recent": [
            {
                "ts": iso(t.ts),
                "username": username,
                "description": t.description,
                "amount_usd": t.amount_usd,
                "balance_after": t.balance_after,
            }
            for t, username in recent
        ],
    }


# ---------------------------------------------------------------- users


def _user_rows(db: Session, users: list[User]) -> list[dict[str, Any]]:
    if not users:
        return []
    ids = [u.id for u in users]
    key_counts = dict(
        db.execute(
            select(ApiToken.user_id, func.count())
            .where(ApiToken.user_id.in_(ids))
            .group_by(ApiToken.user_id)
        ).all()
    )
    logs = {
        uid: (int(n), float(cost), int(tokens))
        for uid, n, cost, tokens in db.execute(
            select(
                RequestLog.user_id,
                func.count(),
                func.coalesce(func.sum(RequestLog.cost_usd), 0.0),
                func.coalesce(func.sum(RequestLog.total_tokens), 0),
            )
            .where(RequestLog.user_id.in_(ids))
            .group_by(RequestLog.user_id)
        ).all()
    }
    ref_counts = dict(
        db.execute(
            select(User.referred_by_id, func.count())
            .where(User.referred_by_id.in_(ids))
            .group_by(User.referred_by_id)
        ).all()
    )
    referrer_ids = {u.referred_by_id for u in users if u.referred_by_id}
    referrers = (
        {u.id: u.username for u in db.scalars(select(User).where(User.id.in_(referrer_ids))).all()}
        if referrer_ids
        else {}
    )
    rows = []
    for u in users:
        count, spend, tokens = logs.get(u.id, (0, 0.0, 0))
        rows.append(
            {
                "id": u.id,
                "username": u.username,
                "name": u.name,
                "email": u.email,
                "balance_usd": round(float(u.balance_usd or 0.0), 6),
                "status": u.status,
                "referral_code": u.referral_code or "",
                "referred_by": referrers.get(u.referred_by_id) if u.referred_by_id else None,
                "referrals": int(ref_counts.get(u.id, 0)),
                "keys": int(key_counts.get(u.id, 0)),
                "requests": count,
                "spend_usd": round(spend, 6),
                "tokens": tokens,
                "created_at": iso(u.created_at),
                "last_login_at": iso(u.last_login_at),
            }
        )
    return rows


@router.get("/users")
def list_users(
    q: str = Query("", max_length=120),
    status: str = Query("all", pattern="^(all|active|suspended)$"),
    db: Session = Depends(get_db),
):
    stmt = select(User)
    term = q.strip().lower()
    if term:
        stmt = stmt.where(
            or_(
                func.lower(User.username).contains(term, autoescape=True),
                func.lower(User.email).contains(term, autoescape=True),
                func.lower(User.name).contains(term, autoescape=True),
            )
        )
    if status != "all":
        stmt = stmt.where(User.status == status)
    users = db.scalars(stmt.order_by(User.id.desc())).all()

    since = utcnow() - timedelta(days=30)
    totals = {
        "users": int(db.scalar(select(func.count()).select_from(User)) or 0),
        "active": int(
            db.scalar(select(func.count()).select_from(User).where(User.status == "active")) or 0
        ),
        "suspended": int(
            db.scalar(select(func.count()).select_from(User).where(User.status == "suspended")) or 0
        ),
        "balance_usd": round(
            float(db.scalar(select(func.coalesce(func.sum(User.balance_usd), 0.0))) or 0.0), 6
        ),
        "new_30d": int(
            db.scalar(
                select(func.count()).select_from(User).where(User.created_at >= since)
            )
            or 0
        ),
    }
    return {"users": _user_rows(db, list(users)), "totals": totals}


@router.get("/users/{user_id}")
def get_user(user_id: int, db: Session = Depends(get_db)):
    user = _get_or_404(db, User, user_id, "User")
    keys = db.scalars(
        select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.id.desc())
    ).all()
    txns = db.scalars(
        select(WalletTransaction)
        .where(WalletTransaction.user_id == user.id)
        .order_by(WalletTransaction.id.desc())
        .limit(25)
    ).all()
    reqs = db.scalars(
        select(RequestLog)
        .where(RequestLog.user_id == user.id)
        .order_by(RequestLog.id.desc())
        .limit(15)
    ).all()
    row = _user_rows(db, [user])[0]
    row["bio"] = user.bio or ""
    row["avatar"] = user.avatar or ""
    return {
        "user": row,
        "keys": [token_out(t) for t in keys],
        "transactions": [
            {
                "id": t.id,
                "ts": iso(t.ts),
                "amount_usd": t.amount_usd,
                "balance_after": t.balance_after,
                "kind": t.kind,
                "description": t.description,
            }
            for t in txns
        ],
        "requests": [log_out(r) for r in reqs],
    }


@router.post("/users/{user_id}/wallet")
def adjust_user_wallet(user_id: int, payload: UserWalletIn, db: Session = Depends(get_db)):
    user = _get_or_404(db, User, user_id, "User")
    amount = round(float(payload.amount_usd), 6)
    if amount == 0:
        raise HTTPException(status_code=422, detail="Amount must not be zero.")
    default_note = "Admin credit" if amount > 0 else "Admin debit"
    try:
        txn = accounting.apply_wallet(
            db,
            user,
            amount,
            "adjustment",
            payload.description or default_note,
            nonnegative=amount < 0,
        )
    except ValueError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Adjustment would make the balance negative.") from None
    db.commit()
    db.refresh(user)
    db.refresh(txn)
    return {
        "user": _user_rows(db, [user])[0],
        "transaction": {
            "id": txn.id,
            "ts": iso(txn.ts),
            "amount_usd": txn.amount_usd,
            "balance_after": txn.balance_after,
            "kind": txn.kind,
            "description": txn.description,
        },
    }


@router.post("/users/{user_id}/status")
def set_user_status(user_id: int, payload: UserStatusIn, db: Session = Depends(get_db)):
    user = _get_or_404(db, User, user_id, "User")
    if user.status != payload.status:
        user.status = payload.status
        user.session_version = int(user.session_version or 0) + 1
    db.commit()
    db.refresh(user)
    return {"user": _user_rows(db, [user])[0]}


@router.post("/users/{user_id}/password")
def reset_user_password(user_id: int, payload: UserPasswordIn, db: Session = Depends(get_db)):
    user = _get_or_404(db, User, user_id, "User")
    user.password_hash = hash_password(payload.new)
    user.session_version = int(user.session_version or 0) + 1
    db.commit()
    return {"ok": True}


@router.delete("/users/{user_id}")
def delete_user(user_id: int, db: Session = Depends(get_db)):
    user = _get_or_404(db, User, user_id, "User")
    db.execute(delete(ApiToken).where(ApiToken.user_id == user.id))
    db.execute(delete(WalletTransaction).where(WalletTransaction.user_id == user.id))
    db.execute(delete(VoucherRedemption).where(VoucherRedemption.user_id == user.id))
    db.execute(delete(OAuthAccount).where(OAuthAccount.user_id == user.id))
    if user.email:
        db.execute(delete(EmailCode).where(func.lower(EmailCode.email) == user.email.lower()))
    db.execute(
        update(RequestLog).where(RequestLog.user_id == user.id).values(user_id=None)
    )
    db.execute(
        update(User).where(User.referred_by_id == user.id).values(referred_by_id=None)
    )
    db.delete(user)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- settings and account


@router.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    return runtime_settings.get_all(db)


@router.put("/settings")
def put_settings(payload: SettingsIn, db: Session = Depends(get_db)):
    runtime_settings.update(db, payload.model_dump())
    db.commit()
    return runtime_settings.get_all(db)


@router.post("/password")
def change_password(payload: PasswordIn, request: Request, db: Session = Depends(get_db)):
    user = _get_or_404(db, AdminUser, int(request.session["uid"]), "User")
    if not verify_password(payload.current, user.password_hash):
        raise HTTPException(status_code=403, detail="Current password is wrong.")
    user.password_hash = hash_password(payload.new)
    new_version = int(user.session_version or 0) + 1
    user.session_version = new_version
    db.commit()
    # Keep this admin signed in; every other open admin session is now stale.
    request.session["admin_sv"] = new_version
    return {"ok": True}


# ---------------------------------------------------------------- playground


@router.get("/playground/catalog")
def playground_catalog():
    return {"models": routing.playground_catalog(None)}


@router.post("/playground/chat")
async def playground_chat(request: Request):
    caller = Caller(token_id=None, token_name="admin-playground", client_ip=client_ip(request))
    channel, upstream = playground_serving(request)
    return await relay(
        request,
        "chat/completions",
        caller,
        None,
        force_channel=channel,
        force_upstream=upstream,
    )
