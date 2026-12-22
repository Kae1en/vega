from __future__ import annotations

import fnmatch
import random
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy import select

from .. import config
from ..db import session_scope
from ..models import ApiToken, Channel, ModelPool, ModelPrice
from ..presets import PROVIDER_PRESETS
from . import runtime_settings

STRATEGIES = ("failover", "random")
POOL_PROVIDER = "Model pool"


@dataclass(frozen=True)
class ChannelView:
    id: int
    name: str
    base_url: str
    api_key: str
    upstream_model: str
    headers: dict
    timeout: float
    priority: int
    provider: str = ""
    protocol: str = "openai"
    # Model whose price & limits apply (pool members bill as themselves).
    price_model: str = ""
    context_length: int = 0
    max_output_tokens: int = 0


@dataclass
class RoutePlan:
    channels: list[ChannelView] = field(default_factory=list)
    inject_usage: bool = True
    free: bool = False
    pool: str = ""
    # 0 means: use GATEWAY_MAX_ATTEMPTS in the relay. Pools set this to cover every member.
    max_attempts: int = 0


def is_pattern(value: str) -> bool:
    return "*" in value or "?" in value


def matches(patterns: list[str], model: str) -> bool:
    for pattern in patterns or []:
        if pattern == model:
            return True
        if is_pattern(pattern) and fnmatch.fnmatchcase(model, pattern):
            return True
    return False


def token_allows(allowed: Optional[list[str]], model: str) -> bool:
    if not allowed:
        return True
    return matches(allowed, model)


def normalize_members(raw: Any) -> list[dict]:
    """Normalise a pool member list to [{"model": str, "weight": int}], preserving order."""
    members: list[dict] = []
    seen: set[str] = set()
    for item in raw or []:
        if isinstance(item, str):
            model, weight = item.strip(), 1
        elif isinstance(item, dict):
            model = str(item.get("model") or "").strip()
            try:
                weight = int(item.get("weight") or 1)
            except (TypeError, ValueError):
                weight = 1
        else:
            continue
        if not model or model in seen:
            continue
        seen.add(model)
        members.append({"model": model[:200], "weight": max(1, min(weight, 1000))})
    return members


def _model_config(price: Optional[ModelPrice]) -> dict:
    endpoint = (price.endpoint_url or "").strip().rstrip("/") if price is not None else ""
    if endpoint and not endpoint.startswith(("http://", "https://")):
        endpoint = ""
    inputs = float(price.input_per_mtok or 0.0) if price is not None else 0.0
    outputs = float(price.output_per_mtok or 0.0) if price is not None else 0.0
    free_flag = bool(price.free) if price is not None else False
    return {
        "context_length": int(price.context_length or 0) if price is not None else 0,
        "max_output_tokens": int(price.max_output_tokens or 0) if price is not None else 0,
        "free": free_flag,
        "effective_free": free_flag or (inputs == 0.0 and outputs == 0.0),
        "input": inputs,
        "output": outputs,
        "endpoint_url": endpoint,
        "endpoint_api_key": (price.endpoint_api_key or "") if price is not None else "",
        "note": (price.note or "") if price is not None else "",
    }


def _weighted_order(channels: list[Channel]) -> list[Channel]:
    """Weighted random order (Efraimidis-Spirakis): higher weight tends to sort first."""
    keyed = [(random.random() ** (1.0 / max(c.weight, 1)), c) for c in channels]
    keyed.sort(key=lambda pair: pair[0], reverse=True)
    return [c for _, c in keyed]


def _weighted_members(members: list[dict]) -> list[dict]:
    """Weighted random order for load-balanced pools; the rest stay as failover."""
    keyed = [(random.random() ** (1.0 / max(int(m.get("weight") or 1), 1)), m) for m in members]
    keyed.sort(key=lambda pair: pair[0], reverse=True)
    return [m for _, m in keyed]


def _model_views(model: str, channels: list[Channel], prices: dict[str, ModelPrice]) -> list[ChannelView]:
    """Resolve one model name into ordered upstream attempts (custom endpoint, else channels)."""
    cfg = _model_config(prices.get(model))
    if cfg["endpoint_url"]:
        return [
            ChannelView(
                id=0,
                name="Custom endpoint",
                base_url=cfg["endpoint_url"],
                api_key=cfg["endpoint_api_key"],
                upstream_model=model,
                headers={},
                timeout=120.0,
                priority=0,
                provider="custom",
                protocol="openai",
                price_model=model,
                context_length=cfg["context_length"],
                max_output_tokens=cfg["max_output_tokens"],
            )
        ]

    groups: dict[int, list[Channel]] = defaultdict(list)
    for channel in channels:
        if matches(channel.models or [], model):
            groups[channel.priority].append(channel)

    ordered: list[Channel] = []
    for priority in sorted(groups, reverse=True):
        ordered.extend(_weighted_order(groups[priority]))

    return [
        ChannelView(
            id=c.id,
            name=c.name,
            base_url=c.base_url.rstrip("/"),
            api_key=c.api_key or "",
            upstream_model=(c.model_mapping or {}).get(model, model),
            headers=dict(c.extra_headers or {}),
            timeout=float(c.timeout or 120.0),
            priority=c.priority,
            provider=(c.provider or "custom"),
            protocol=(getattr(c, "protocol", None) or "openai"),
            price_model=model,
            context_length=cfg["context_length"],
            max_output_tokens=cfg["max_output_tokens"],
        )
        for c in ordered
    ]


def plan_route(model: str) -> RoutePlan:
    with session_scope() as db:
        rows = db.scalars(select(Channel).where(Channel.enabled.is_(True))).all()
        prices = {p.model: p for p in db.scalars(select(ModelPrice)).all()}
        pool = db.scalar(select(ModelPool).where(ModelPool.name == model, ModelPool.enabled.is_(True)))
        inject = bool(runtime_settings.get(db, "inject_stream_usage"))

        if pool is not None:
            members = normalize_members(pool.members)
            ordered_members = _weighted_members(members) if (pool.strategy or "failover") == "random" else members
            effective_free = bool(pool.free) or (
                bool(members) and all(_model_config(prices.get(m["model"]))["effective_free"] for m in members)
            )
            views: list[ChannelView] = []
            # Failover across models: try channels of each model in order, but reserve
            # at least one attempt for every member. GATEWAY_MAX_ATTEMPTS is the floor.
            members = ordered_members
            cap = max(config.MAX_ATTEMPTS, len(members))
            for index, member in enumerate(members):
                remaining_members = len(members) - index - 1
                room = cap - len(views) - remaining_members
                if room <= 0:
                    break
                allowed = max(1, min(room, config.MAX_ATTEMPTS))
                views.extend(_model_views(member["model"], rows, prices)[:allowed])
            return RoutePlan(
                channels=views,
                inject_usage=inject,
                free=effective_free,
                pool=pool.name,
                max_attempts=len(views),
            )

        cfg = _model_config(prices.get(model))
        views = _model_views(model, rows, prices)
        return RoutePlan(
            channels=views,
            inject_usage=inject,
            free=cfg["effective_free"],
        )


def list_models(token: Optional[ApiToken]) -> list[str]:
    with session_scope() as db:
        rows = db.scalars(select(Channel).where(Channel.enabled.is_(True))).all()
        prices = db.scalars(select(ModelPrice)).all()
        pools = db.scalars(select(ModelPool).where(ModelPool.enabled.is_(True))).all()
    direct = {
        p.model
        for p in prices
        if (p.endpoint_url or "").strip().startswith(("http://", "https://"))
    }
    names = (
        {m for c in rows for m in (c.models or []) if not is_pattern(m)}
        | direct
        | {p.name for p in pools}
    )
    allowed = token.allowed_models if token is not None else []
    return sorted(m for m in names if token_allows(allowed, m))


_PROVIDER_LABELS = {p["id"]: p["name"] for p in PROVIDER_PRESETS}


def provider_label(slug: str) -> str:
    slug = (slug or "").strip() or "custom"
    return _PROVIDER_LABELS.get(slug, slug.replace("-", " ").replace("_", " ").title())


def playground_catalog(token: Optional[ApiToken] = None) -> list[dict]:
    """Every model with its price metadata and the upstream APIs that can serve it."""
    names = list_models(token)
    with session_scope() as db:
        prices = {p.model: p for p in db.scalars(select(ModelPrice)).all()}
        pools = {p.name: p for p in db.scalars(select(ModelPool).where(ModelPool.enabled.is_(True))).all()}
    out: list[dict] = []
    for name in names:
        plan = plan_route(name)
        cfg = _model_config(prices.get(name))
        pool = pools.get(name) if plan.pool else None
        if pool is not None:
            members = normalize_members(pool.members)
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
            pool_ctx = 0 if not contexts or 0 in contexts else max(contexts)
            pool_maxout = 0 if not maxouts or 0 in maxouts else max(maxouts)
            cfg = {
                **cfg,
                "free": pool_free,
                "input": min(inputs) if inputs else 0.0,
                "output": min(outputs) if outputs else 0.0,
                "context_length": pool_ctx,
                "max_output_tokens": pool_maxout,
                "endpoint_url": "",
            }
        serving: list[dict] = []
        seen: set[tuple[int, str]] = set()
        for view in plan.channels:
            key = (view.id, view.upstream_model)
            if key in seen:
                continue
            seen.add(key)
            serving.append(
                {
                    "id": view.id,
                    "name": view.name,
                    "provider": view.provider,
                    "provider_label": provider_label(view.provider),
                    "upstream_model": view.upstream_model,
                    "priority": view.priority,
                    "custom": view.id == 0,
                }
            )
        out.append(
            {
                "model": name,
                "free": plan.free,
                "input_per_mtok": 0.0 if plan.free else cfg["input"],
                "output_per_mtok": 0.0 if plan.free else cfg["output"],
                "context_length": cfg["context_length"],
                "max_output_tokens": cfg["max_output_tokens"],
                "pool": plan.pool,
                "direct_endpoint": bool(cfg["endpoint_url"]),
                "serving": serving,
            }
        )
    return out


def all_model_names() -> set[str]:
    """Every concrete model name known to the gateway (channels, price rows, direct endpoints).

    Used to keep routing pool names from colliding with real models.
    """
    with session_scope() as db:
        channels = db.scalars(select(Channel)).all()
        prices = db.scalars(select(ModelPrice)).all()
    names = {m for c in channels for m in (c.models or []) if not is_pattern(m)}
    names |= {p.model for p in prices}
    return names


def describe_models(names: list[str]) -> dict[str, dict]:
    """Describe how each model currently routes, for the admin pool editor."""
    wanted = sorted({n for n in names if n})
    with session_scope() as db:
        rows = db.scalars(select(Channel).where(Channel.enabled.is_(True))).all()
        prices = {p.model: p for p in db.scalars(select(ModelPrice)).all()}
        out: dict[str, dict] = {}
        for name in wanted:
            cfg = _model_config(prices.get(name))
            views = _model_views(name, rows, prices)
            routes: list[str] = []
            for view in views:
                if view.name not in routes:
                    routes.append(view.name)
            out[name] = {
                "model": name,
                "available": bool(views),
                "routes": routes,
                "free": cfg["effective_free"],
                "free_flag": cfg["free"],
                "input_per_mtok": cfg["input"],
                "output_per_mtok": cfg["output"],
                "context_length": cfg["context_length"],
                "max_output_tokens": cfg["max_output_tokens"],
                "direct_endpoint": bool(cfg["endpoint_url"]),
            }
        return out


def pool_candidates() -> list[dict]:
    """Concrete models the admin can pick as pool members, with route details."""
    with session_scope() as db:
        rows = db.scalars(select(Channel).where(Channel.enabled.is_(True))).all()
        prices = db.scalars(select(ModelPrice)).all()
    names = {m for c in rows for m in (c.models or []) if not is_pattern(m)}
    names |= {p.model for p in prices if not is_pattern(p.model)}
    info = describe_models(sorted(names))
    return [info[n] for n in sorted(info)]
