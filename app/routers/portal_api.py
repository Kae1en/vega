"""Self-service portal JSON API. Every route requires the portal session cookie (separate from admin)."""

from __future__ import annotations

import base64
import binascii
import math
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db, session_scope
from ..deps import PortalIdentity, active_user, require_user_api
from ..models import (
    ApiToken,
    Channel,
    ModelPrice,
    RequestLog,
    User,
    Voucher,
    VoucherRedemption,
    WalletTransaction,
)
from ..security import generate_api_key, hash_key, hash_password, verify_password
from ..services import accounting, accounts, referrals, routing, runtime_settings
from ..services.relay import Caller, playground_serving, relay
from ..utils import client_ip, iso, utcnow
from .pages import _public_catalog, _provider_label

router = APIRouter(prefix="/account/api")

MAX_KEYS_PER_USER = 50
_key_create_lock = threading.Lock()


# ---------------------------------------------------------------- schemas


class KeyIn(BaseModel):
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


class RedeemIn(BaseModel):
    code: str = Field(min_length=1, max_length=48)


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    bio: str = Field(default="", max_length=280)
    avatar: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name is required")
        return value

    @field_validator("bio")
    @classmethod
    def _bio(cls, value: str) -> str:
        return value.strip()

    @field_validator("avatar")
    @classmethod
    def _avatar(cls, value: Optional[str]) -> Optional[str]:
        if value is None or value == "":
            return value
        if len(value) > 420_000:
            raise ValueError("Image is too large (max 300 KB).")
        head, sep, payload = value.partition(";base64,")
        mime = head[len("data:"):] if head.startswith("data:image/") else ""
        if not sep or mime not in ("image/png", "image/jpeg", "image/webp", "image/gif"):
            raise ValueError("Unsupported image format.")
        try:
            raw = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("Invalid image data.")
        if len(raw) > 300_000:
            raise ValueError("Image is too large (max 300 KB).")
        valid = (
            raw.startswith(b"\x89PNG\r\n\x1a\n")
            or raw.startswith(b"\xff\xd8\xff")
            or raw.startswith((b"GIF87a", b"GIF89a"))
            or (len(raw) > 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
        )
        if not valid:
            raise ValueError("Invalid image data.")
        return value


class PasswordIn(BaseModel):
    current: str
    new: str = Field(min_length=8, max_length=200)


# ---------------------------------------------------------------- helpers


def _parse_expiry(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        if len(value) == 10:
            return datetime.fromisoformat(value) + timedelta(hours=23, minutes=59, seconds=59)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="Expiry must be an ISO date or datetime")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def user_out(user: User, linked: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "name": user.name or user.username,
        "bio": user.bio or "",
        "avatar": user.avatar or "",
        "balance_usd": round(float(user.balance_usd or 0.0), 6),
        "status": user.status,
        "has_password": bool(user.password_hash),
        "linked_providers": [
            {"provider": item["provider"], "email": item["email"], "created_at": iso(item["created_at"])}
            for item in (linked or [])
        ],
        "created_at": iso(user.created_at),
        "last_login_at": iso(user.last_login_at),
    }


def key_out(t: ApiToken) -> dict[str, Any]:
    return {
        "id": t.id,
        "name": t.name,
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


def log_out(r: RequestLog) -> dict[str, Any]:
    return {
        "id": r.id,
        "ts": iso(r.ts),
        "token_name": r.token_name,
        "endpoint": r.endpoint,
        "model": r.model,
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
    }


def txn_out(t: WalletTransaction) -> dict[str, Any]:
    return {
        "id": t.id,
        "ts": iso(t.ts),
        "amount_usd": t.amount_usd,
        "balance_after": t.balance_after,
        "kind": t.kind,
        "description": t.description,
        "ref_id": t.ref_id,
    }


def _own_token(db: Session, user: User, key_id: int) -> ApiToken:
    token = db.get(ApiToken, key_id)
    if token is None or token.user_id != user.id:
        raise HTTPException(status_code=404, detail="API key not found")
    return token


def _since(hours: int) -> datetime:
    return utcnow() - timedelta(hours=hours)


def _window_totals(db: Session, conds: list) -> dict[str, Any]:
    row = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(case((RequestLog.success.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(RequestLog.prompt_tokens), 0),
            func.coalesce(func.sum(RequestLog.completion_tokens), 0),
            func.coalesce(func.sum(RequestLog.cost_usd), 0.0),
            func.coalesce(func.avg(RequestLog.latency_ms), 0.0),
        ).where(*conds)
    ).one()
    requests, ok, prompt, completion, cost, latency = row
    requests = int(requests)
    ok = int(ok)
    return {
        "requests": requests,
        "ok": ok,
        "errors": requests - ok,
        "success_rate": (ok / requests) if requests else None,
        "prompt_tokens": int(prompt),
        "completion_tokens": int(completion),
        "total_tokens": int(prompt) + int(completion),
        "cost_usd": float(cost),
        "avg_latency_ms": int(latency) if requests else 0,
    }


def _buckets(db: Session, conds: list, hours: int) -> tuple[list[dict], bool]:
    daily = hours > 48
    step = timedelta(days=1) if daily else timedelta(hours=1)
    now = utcnow()
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) if daily else now.replace(minute=0, second=0, microsecond=0)
    count = math.ceil(hours / 24) if daily else hours
    first = end - step * (count - 1)
    buckets = [{"t": iso(first + step * i), "ok": 0, "err": 0} for i in range(count)]
    rows = db.execute(select(RequestLog.ts, RequestLog.success).where(*conds, RequestLog.ts >= first)).all()
    for ts, success in rows:
        index = int((ts - first) / step)
        if 0 <= index < count:
            buckets[index]["ok" if success else "err"] += 1
    return buckets, daily


def _rate_label(requests: int, ok: int) -> tuple[str, str]:
    if requests == 0:
        return "operational", "Operational"
    rate = ok / requests
    if rate >= 0.98:
        return "operational", "Operational"
    if rate >= 0.90:
        return "degraded", "Degraded"
    return "outage", "Outage"


# ---------------------------------------------------------------- account


def _profile_stats(db: Session, user: User) -> dict[str, Any]:
    keys = int(
        db.scalar(
            select(func.count()).select_from(ApiToken).where(ApiToken.user_id == user.id)
        )
        or 0
    )
    requests, spend = db.execute(
        select(func.count(), func.coalesce(func.sum(RequestLog.cost_usd), 0.0)).where(
            RequestLog.user_id == user.id
        )
    ).one()
    return {"keys": keys, "requests": int(requests), "spend_usd": round(float(spend), 6)}


def _profile_out(db: Session, user: User) -> dict[str, Any]:
    out = user_out(user, accounts.linked_providers(db, user.id))
    out["stats"] = _profile_stats(db, user)
    return out


@router.get("/me")
def get_me(ident: PortalIdentity = Depends(require_user_api), db: Session = Depends(get_db)):
    user = active_user(db, ident)
    return _profile_out(db, user)


@router.put("/me")
def update_me(
    payload: ProfileIn,
    request: Request,
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    user = active_user(db, ident)
    user.name = payload.name
    user.bio = payload.bio
    if payload.avatar is not None:
        user.avatar = payload.avatar
    db.commit()
    request.session["portal_name"] = user.name
    return _profile_out(db, user)


@router.post("/password")
def change_password(
    payload: PasswordIn,
    request: Request,
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    user = active_user(db, ident)
    if user.password_hash:
        if not verify_password(payload.current, user.password_hash):
            raise HTTPException(status_code=403, detail="Current password is wrong.")
    elif payload.current:
        raise HTTPException(status_code=403, detail="Current password is wrong.")
    user.password_hash = hash_password(payload.new)
    new_version = int(user.session_version or 0) + 1
    user.session_version = new_version
    db.commit()
    # Keep this session signed in; every other portal session for the user is now stale.
    request.session["portal_sv"] = new_version
    return {"ok": True, "has_password": True}


# ---------------------------------------------------------------- overview


@router.get("/overview")
def overview(ident: PortalIdentity = Depends(require_user_api), db: Session = Depends(get_db)):
    user = active_user(db, ident)
    keys = db.scalars(select(ApiToken).where(ApiToken.user_id == user.id)).all()
    day_conds = [RequestLog.user_id == user.id, RequestLog.ts >= _since(24)]
    week_conds = [RequestLog.user_id == user.id, RequestLog.ts >= _since(24 * 7)]
    month_conds = [RequestLog.user_id == user.id, RequestLog.ts >= _since(24 * 30)]
    day = _window_totals(db, day_conds)
    week = _window_totals(db, week_conds)
    month = _window_totals(db, month_conds)
    buckets, daily = _buckets(db, week_conds, 24 * 7)
    recent = db.scalars(
        select(RequestLog).where(RequestLog.user_id == user.id).order_by(RequestLog.id.desc()).limit(8)
    ).all()
    top = db.execute(
        select(
            RequestLog.model,
            func.count(),
            func.coalesce(func.sum(RequestLog.total_tokens), 0),
            func.coalesce(func.sum(RequestLog.cost_usd), 0.0),
        )
        .where(*month_conds, RequestLog.model != "")
        .group_by(RequestLog.model)
        .order_by(func.count().desc())
        .limit(5)
    ).all()
    return {
        "user": user_out(user),
        "keys": {
            "total": len(keys),
            "active": sum(1 for k in keys if k.enabled and not (k.expires_at and k.expires_at < utcnow())),
        },
        "today": day,
        "week": week,
        "month": month,
        "buckets": buckets,
        "daily": daily,
        "recent": [log_out(r) for r in recent],
        "top_models": [{"model": m, "requests": int(n), "tokens": int(t), "cost_usd": float(c)} for m, n, t, c in top],
    }


# ---------------------------------------------------------------- api keys


@router.get("/keys")
def list_keys(ident: PortalIdentity = Depends(require_user_api), db: Session = Depends(get_db)):
    user = active_user(db, ident)
    rows = db.scalars(select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.id.desc())).all()
    return [key_out(t) for t in rows]


@router.post("/keys", status_code=201)
def create_key(payload: KeyIn, ident: PortalIdentity = Depends(require_user_api), db: Session = Depends(get_db)):
    user = active_user(db, ident)
    with _key_create_lock:
        count = db.scalar(select(func.count()).select_from(ApiToken).where(ApiToken.user_id == user.id)) or 0
        if count >= MAX_KEYS_PER_USER:
            raise HTTPException(status_code=400, detail=f"You can keep up to {MAX_KEYS_PER_USER} API keys.")
        key = generate_api_key()
        token = ApiToken(
            name=payload.name,
            user_id=user.id,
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
    return {**key_out(token), "key": key}


@router.put("/keys/{key_id}")
def update_key(
    key_id: int,
    payload: KeyIn,
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    user = active_user(db, ident)
    token = _own_token(db, user, key_id)
    token.name = payload.name
    token.enabled = payload.enabled
    token.quota_usd = payload.quota_usd
    token.rpm_limit = payload.rpm_limit
    token.allowed_models = payload.allowed_models
    token.expires_at = _parse_expiry(payload.expires_at)
    db.commit()
    return key_out(token)


@router.post("/keys/{key_id}/toggle")
def toggle_key(key_id: int, ident: PortalIdentity = Depends(require_user_api), db: Session = Depends(get_db)):
    user = active_user(db, ident)
    token = _own_token(db, user, key_id)
    token.enabled = not token.enabled
    db.commit()
    return key_out(token)


@router.delete("/keys/{key_id}")
def delete_key(key_id: int, ident: PortalIdentity = Depends(require_user_api), db: Session = Depends(get_db)):
    user = active_user(db, ident)
    token = _own_token(db, user, key_id)
    db.delete(token)
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- models, providers, status


@router.get("/models")
def portal_models(
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    active_user(db, ident)
    return {"models": _public_catalog()}


def _provider_rows(db: Session) -> list[dict[str, Any]]:
    channels = db.scalars(select(Channel).where(Channel.enabled.is_(True))).all()
    prices = {p.model: p for p in db.scalars(select(ModelPrice)).all()}
    since = _since(24)
    stats_rows = db.execute(
        select(
            RequestLog.channel_id,
            func.count(),
            func.coalesce(func.sum(case((RequestLog.success.is_(True), 1), else_=0)), 0),
            func.coalesce(func.avg(RequestLog.latency_ms), 0.0),
        )
        .where(RequestLog.ts >= since)
        .group_by(RequestLog.channel_id)
    ).all()
    by_channel = {row[0]: (int(row[1]), int(row[2]), float(row[3])) for row in stats_rows if row[0] is not None}

    providers: dict[str, dict[str, Any]] = {}
    for channel in channels:
        label = _provider_label(channel.provider)
        bucket = providers.setdefault(
            label,
            {"name": label, "models": set(), "requests": 0, "ok": 0, "latency_weighted": 0.0},
        )
        for model in channel.models or []:
            if not routing.is_pattern(model):
                bucket["models"].add(model)
        reqs, ok, avg_ms = by_channel.get(channel.id, (0, 0, 0.0))
        bucket["requests"] += reqs
        bucket["ok"] += ok
        bucket["latency_weighted"] += avg_ms * reqs

    rows = []
    for label in sorted(providers, key=lambda x: x.lower()):
        b = providers[label]
        models = sorted(b["models"])
        free = 0
        inputs: list[float] = []
        outputs: list[float] = []
        for m in models:
            price = prices.get(m)
            inp = price.input_per_mtok if price and not price.free else 0.0
            out = price.output_per_mtok if price and not price.free else 0.0
            inputs.append(inp)
            outputs.append(out)
            if (price and price.free) or (inp == 0 and out == 0):
                free += 1
        code, status = _rate_label(b["requests"], b["ok"])
        rows.append(
            {
                "name": label,
                "models": models,
                "model_count": len(models),
                "free_count": free,
                "min_input": min(inputs) if inputs else 0.0,
                "min_output": min(outputs) if outputs else 0.0,
                "requests_24h": b["requests"],
                "success_rate_24h": (b["ok"] / b["requests"]) if b["requests"] else None,
                "avg_latency_ms": int(b["latency_weighted"] / b["requests"]) if b["requests"] else 0,
                "status": code,
                "status_label": status,
            }
        )
    return rows


@router.get("/providers")
def portal_providers(
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    active_user(db, ident)
    rows = _provider_rows(db)
    return {"providers": rows, "total": len(rows)}


@router.get("/status")
def portal_status(
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    active_user(db, ident)
    since = _since(24)
    # Reliability covers requests that were actually routed to a channel (or
    # failed at the gateway with a 5xx), not client mistakes such as an unknown
    # model or an unauthenticated call.
    serving = or_(RequestLog.channel_id.isnot(None), RequestLog.status_code >= 500)
    totals_all = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(case((RequestLog.success.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(RequestLog.total_tokens), 0),
            func.coalesce(func.avg(RequestLog.latency_ms), 0.0),
        ).where(RequestLog.ts >= since, serving)
    ).one()
    requests, ok, tokens, latency = (int(totals_all[0]), int(totals_all[1]), int(totals_all[2]), float(totals_all[3]))
    code, label = _rate_label(requests, ok)

    per_model = db.execute(
        select(
            RequestLog.model,
            func.count(),
            func.coalesce(func.sum(case((RequestLog.success.is_(True), 1), else_=0)), 0),
            func.coalesce(func.avg(RequestLog.latency_ms), 0.0),
        )
        .where(RequestLog.ts >= since, RequestLog.model != "", serving)
        .group_by(RequestLog.model)
        .order_by(func.count().desc())
        .limit(30)
    ).all()
    models = []
    for model, n, m_ok, m_lat in per_model:
        m_code, m_label = _rate_label(int(n), int(m_ok))
        models.append(
            {
                "model": model,
                "requests": int(n),
                "success_rate": (int(m_ok) / int(n)) if n else None,
                "avg_latency_ms": int(m_lat) if n else 0,
                "status": m_code,
                "status_label": m_label,
            }
        )

    channels_total = db.scalar(select(func.count()).select_from(Channel)) or 0
    channels_enabled = db.scalar(select(func.count()).select_from(Channel).where(Channel.enabled.is_(True))) or 0
    providers = _provider_rows(db)
    degraded = [p["name"] for p in providers if p["status"] != "operational"]

    buckets, _ = _buckets(db, [serving], 24)
    recent_error_rows = db.execute(
        select(
            RequestLog.ts,
            RequestLog.model,
            RequestLog.status_code,
            RequestLog.latency_ms,
        )
        .where(RequestLog.ts >= since, serving, RequestLog.success.is_(False))
        .order_by(RequestLog.id.desc())
        .limit(6)
    ).all()
    recent_errors = [
        {
            "ts": iso(ts),
            "model": model or "—",
            "status_code": int(code or 0),
            "latency_ms": int(lat or 0),
        }
        for ts, model, code, lat in recent_error_rows
    ]

    return {
        "window_hours": 24,
        "overall": code,
        "status_label": label,
        "updated_at": iso(utcnow()),
        "totals": {
            "requests": requests,
            "ok": ok,
            "errors": requests - ok,
            "success_rate": (ok / requests) if requests else None,
            "tokens": tokens,
            "avg_latency_ms": int(latency) if requests else 0,
        },
        "buckets": buckets,
        "models": models,
        "providers_total": len(providers),
        "providers_degraded": degraded,
        "providers": [
            {
                "name": p["name"],
                "status": p["status"],
                "status_label": p["status_label"],
                "model_count": p["model_count"],
                "requests_24h": p["requests_24h"],
                "success_rate_24h": p["success_rate_24h"],
                "avg_latency_ms": p["avg_latency_ms"],
            }
            for p in providers
        ],
        "recent_errors": recent_errors,
        "capacity": {
            "models_available": len(routing.list_models(None)),
            "providers_available": len(providers),
            "channels_enabled": int(channels_enabled),
            "channels_total": int(channels_total),
        },
    }


# ---------------------------------------------------------------- usage


@router.get("/usage")
def portal_usage(
    hours: int = Query(24, ge=1, le=720),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=5, le=100),
    model: str = "",
    status: str = "",
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    user = active_user(db, ident)
    since = _since(hours)
    base = [RequestLog.user_id == user.id]
    conds = base + [RequestLog.ts >= since]
    if model:
        conds.append(RequestLog.model == model)
    if status == "ok":
        conds.append(RequestLog.success.is_(True))
    elif status == "error":
        conds.append(RequestLog.success.is_(False))

    totals = _window_totals(db, conds)
    buckets, daily = _buckets(db, base, hours)
    top = db.execute(
        select(
            RequestLog.model,
            func.count(),
            func.coalesce(func.sum(RequestLog.total_tokens), 0),
            func.coalesce(func.sum(RequestLog.cost_usd), 0.0),
        )
        .where(*base, RequestLog.ts >= since, RequestLog.model != "")
        .group_by(RequestLog.model)
        .order_by(func.count().desc())
        .limit(10)
    ).all()
    model_names = [
        m for (m,) in db.execute(
            select(RequestLog.model).where(RequestLog.user_id == user.id, RequestLog.model != "").distinct().order_by(RequestLog.model)
        ).all()
    ]

    total_logs = db.scalar(select(func.count()).select_from(RequestLog).where(*conds)) or 0
    rows = db.scalars(
        select(RequestLog).where(*conds).order_by(RequestLog.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()

    return {
        "hours": hours,
        "daily": daily,
        "totals": totals,
        "buckets": buckets,
        "top_models": [{"model": m, "requests": int(n), "tokens": int(t), "cost_usd": float(c)} for m, n, t, c in top],
        "models": model_names,
        "logs": {
            "total": int(total_logs),
            "page": page,
            "page_size": page_size,
            "items": [log_out(r) for r in rows],
        },
    }


# ---------------------------------------------------------------- billing


@router.get("/billing")
def portal_billing(ident: PortalIdentity = Depends(require_user_api), db: Session = Depends(get_db)):
    user = active_user(db, ident)
    keys = db.scalars(select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.id)).all()
    txns = db.scalars(
        select(WalletTransaction)
        .where(WalletTransaction.user_id == user.id)
        .order_by(WalletTransaction.id.desc())
        .limit(100)
    ).all()
    month_start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    all_time = _window_totals(db, [RequestLog.user_id == user.id])
    this_month = _window_totals(db, [RequestLog.user_id == user.id, RequestLog.ts >= month_start])
    credited = db.scalar(
        select(func.coalesce(func.sum(WalletTransaction.amount_usd), 0.0)).where(
            WalletTransaction.user_id == user.id, WalletTransaction.amount_usd > 0
        )
    ) or 0.0
    return {
        "user": user_out(user),
        "balance_usd": round(float(user.balance_usd or 0.0), 6),
        "totals": {
            "all_time": all_time,
            "this_month": this_month,
            "credited_usd": float(credited),
        },
        "keys": [
            {
                "id": k.id,
                "name": k.name,
                "used_usd": k.used_usd,
                "quota_usd": k.quota_usd,
                "enabled": k.enabled,
            }
            for k in keys
        ],
        "transactions": [txn_out(t) for t in txns],
        "low_balance": float(user.balance_usd or 0.0) <= 0.1,
    }


@router.post("/billing/redeem")
def redeem_voucher(
    payload: RedeemIn,
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    user = active_user(db, ident)
    code = payload.code.strip().upper()
    if not code:
        raise HTTPException(status_code=422, detail="Enter a voucher code.")
    voucher = db.scalar(select(Voucher).where(func.upper(Voucher.code) == code))
    if voucher is None:
        raise HTTPException(status_code=404, detail="Voucher code not found.")
    if voucher.expires_at is not None and voucher.expires_at < utcnow():
        raise HTTPException(status_code=400, detail="This voucher has expired.")
    already = db.scalar(
        select(VoucherRedemption).where(
            VoucherRedemption.voucher_id == voucher.id, VoucherRedemption.user_id == user.id
        )
    )
    if already is not None:
        raise HTTPException(status_code=400, detail="You have already redeemed this code.")
    description = f"Voucher {voucher.code}" + (f" · {voucher.note}" if voucher.note else "")
    try:
        claimed = db.execute(
            update(Voucher)
            .where(
                Voucher.id == voucher.id,
                Voucher.uses < Voucher.max_uses,
                or_(Voucher.expires_at.is_(None), Voucher.expires_at >= utcnow()),
            )
            .values(uses=Voucher.uses + 1)
        )
        if not claimed.rowcount:
            db.rollback()
            raise HTTPException(status_code=400, detail="This voucher has no uses left.")
        accounting.apply_wallet(db, user, float(voucher.amount_usd), "voucher", description, ref_id=voucher.id)
        db.add(VoucherRedemption(voucher_id=voucher.id, user_id=user.id, amount_usd=voucher.amount_usd))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="You have already redeemed this code.") from None
    return {
        "ok": True,
        "amount_usd": float(voucher.amount_usd),
        "balance_usd": round(float(user.balance_usd or 0.0), 6),
        "message": f"Added {voucher.amount_usd:.2f} USD to your balance.",
    }


# ---------------------------------------------------------------- affiliate


@router.get("/affiliate")
def portal_affiliate(ident: PortalIdentity = Depends(require_user_api), db: Session = Depends(get_db)):
    user = active_user(db, ident)
    code = referrals.ensure_code(db, user)
    db.commit()
    rate = referrals.commission_rate(db)
    enabled = bool(runtime_settings.get(db, "affiliate_enabled")) and rate > 0

    referred = db.scalars(
        select(User).where(User.referred_by_id == user.id).order_by(User.id.desc())
    ).all()
    ids = [u.id for u in referred]
    since = _since(24 * 30)

    spend: dict[int, tuple[int, float]] = {}
    earned: dict[int, float] = {}
    if ids:
        for uid, count, cost in db.execute(
            select(
                RequestLog.user_id,
                func.count(),
                func.coalesce(func.sum(RequestLog.cost_usd), 0.0),
            )
            .where(RequestLog.user_id.in_(ids), RequestLog.ts >= since)
            .group_by(RequestLog.user_id)
        ).all():
            spend[uid] = (int(count), float(cost))
        for uid, amount in db.execute(
            select(RequestLog.user_id, func.coalesce(func.sum(WalletTransaction.amount_usd), 0.0))
            .select_from(WalletTransaction)
            .join(RequestLog, RequestLog.id == WalletTransaction.ref_id)
            .where(
                WalletTransaction.user_id == user.id,
                WalletTransaction.kind == "affiliate",
                RequestLog.user_id.in_(ids),
            )
            .group_by(RequestLog.user_id)
        ).all():
            earned[uid] = float(amount)

    earned_total = float(
        db.scalar(
            select(func.coalesce(func.sum(WalletTransaction.amount_usd), 0.0)).where(
                WalletTransaction.user_id == user.id, WalletTransaction.kind == "affiliate"
            )
        )
        or 0.0
    )
    earned_30d = float(
        db.scalar(
            select(func.coalesce(func.sum(WalletTransaction.amount_usd), 0.0)).where(
                WalletTransaction.user_id == user.id,
                WalletTransaction.kind == "affiliate",
                WalletTransaction.ts >= since,
            )
        )
        or 0.0
    )
    commissions = db.scalars(
        select(WalletTransaction)
        .where(WalletTransaction.user_id == user.id, WalletTransaction.kind == "affiliate")
        .order_by(WalletTransaction.id.desc())
        .limit(20)
    ).all()

    return {
        "enabled": enabled,
        "rate_pct": rate,
        "code": code,
        "link_path": f"/signup?ref={code}",
        "stats": {
            "referrals": len(referred),
            "active": sum(1 for u in referred if u.status == "active"),
            "new_30d": sum(1 for u in referred if u.created_at and u.created_at >= since),
            "earned_usd": round(earned_total, 6),
            "earned_30d": round(earned_30d, 6),
            "referred_spend_30d": round(sum(v[1] for v in spend.values()), 6),
        },
        "referrals": [
            {
                "username": u.username,
                "joined_at": iso(u.created_at),
                "status": u.status,
                "requests_30d": spend.get(u.id, (0, 0.0))[0],
                "spend_30d": round(spend.get(u.id, (0, 0.0))[1], 6),
                "earned_usd": round(earned.get(u.id, 0.0), 6),
            }
            for u in referred
        ],
        "commissions": [txn_out(t) for t in commissions],
    }


# ---------------------------------------------------------------- playground


@router.get("/playground/models")
def playground_models(
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    active_user(db, ident)
    return {"models": routing.list_models(None)}


@router.get("/playground/catalog")
def playground_catalog(
    ident: PortalIdentity = Depends(require_user_api),
    db: Session = Depends(get_db),
):
    active_user(db, ident)
    return {"models": routing.playground_catalog(None)}


@router.post("/playground/chat")
async def playground_chat(request: Request, ident: PortalIdentity = Depends(require_user_api)):
    with session_scope() as db:
        user = active_user(db, ident)
        username = user.username
        balance = float(user.balance_usd or 0.0)
    caller = Caller(
        token_id=None,
        token_name=f"playground · {username}",
        client_ip=client_ip(request),
        user_id=ident.id,
        balance_usd=balance,
    )
    channel, upstream = playground_serving(request)
    return await relay(
        request,
        "chat/completions",
        caller,
        None,
        force_channel=channel,
        force_upstream=upstream,
    )
