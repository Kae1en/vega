"""Referral codes and affiliate attribution helpers."""

from __future__ import annotations

import secrets

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import User

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_code(db: Session) -> str:
    """Return an unused, human-friendly referral code."""
    for _ in range(50):
        code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        if db.scalar(select(User.id).where(User.referral_code == code)) is None:
            return code
    raise RuntimeError("Could not allocate a unique referral code")


def ensure_code(db: Session, user: User) -> str:
    if not user.referral_code:
        user.referral_code = new_code(db)
        db.flush()
    return user.referral_code


def find_by_code(db: Session, code: str) -> User | None:
    code = (code or "").strip().upper()
    if not code:
        return None
    return db.scalar(select(User).where(func.upper(User.referral_code) == code))


def commission_rate(db: Session) -> float:
    from . import runtime_settings

    if not bool(runtime_settings.get(db, "affiliate_enabled")):
        return 0.0
    try:
        rate = float(runtime_settings.get(db, "affiliate_rate_pct") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(100.0, rate))
