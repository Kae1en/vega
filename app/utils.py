from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional

from fastapi import Request

from . import config


def utcnow() -> datetime:
    """Naive UTC timestamp. Every datetime in the DB is naive UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.isoformat(timespec="seconds") + "Z"


def estimate_tokens(chars: int) -> int:
    """Rough chars/4 estimate, used only when the upstream reports no usage."""
    if chars <= 0:
        return 0
    return max(1, math.ceil(chars / 4))


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def client_ip(request: Request) -> str:
    if config.TRUST_PROXY:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            # The closest trusted proxy appends the address it saw last; the leftmost
            # entries are client-controlled and must not be trusted for throttling.
            parts = [part.strip() for part in forwarded.split(",") if part.strip()]
            if parts:
                return parts[-1][:64]
    return request.client.host if request.client else ""
