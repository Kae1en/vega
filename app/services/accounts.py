"""Shared portal account lookup and provisioning for social/email sign-in."""

from __future__ import annotations

import re
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import OAuthAccount, User
from ..utils import utcnow
from . import accounting, referrals, runtime_settings

_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,31}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def valid_email(value: str) -> bool:
    return bool(value) and len(value) <= 255 and bool(_EMAIL_RE.match(value))


def username_from_seed(seed: str) -> str:
    s = (seed or "").strip().lower()
    s = re.sub(r"[^a-z0-9._-]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("._-")
    if not s or not s[0].isalnum():
        s = "user-" + s if s else "user"
    s = re.sub(r"[^a-z0-9._-]+", "-", s)
    if len(s) < 3:
        s = (s + "-user")[:32].rstrip("._-") or "user"
    s = s[:32].rstrip("._-") or "user"
    if not _USERNAME_RE.match(s):
        s = "user"
    return s


def unique_username(db: Session, seed: str) -> str:
    base = username_from_seed(seed)
    candidate = base
    n = 2
    while db.scalar(select(User.id).where(User.username == candidate)) is not None:
        suffix = f"-{n}"
        candidate = base[: 32 - len(suffix)].rstrip("._-") + suffix
        n += 1
        if n > 1000:
            candidate = f"user-{n}"
    return candidate


def find_by_email(db: Session, email: str) -> Optional[User]:
    email = (email or "").strip().lower()
    if not email:
        return None
    return db.scalar(select(User).where(func.lower(User.email) == email))


def provision_user(
    db: Session,
    *,
    email: str,
    name: str = "",
    username_seed: str = "",
    ref: str = "",
    password_hash: str = "",
    avatar: str = "",
) -> User:
    """Create a portal account, applying referral attribution and the welcome bonus.

    Caller must have already checked ``allow_signups`` and that the email is free.
    """
    email = (email or "").strip().lower()
    display = (name or "").strip()[:80] or username_seed or email.split("@", 1)[0]
    username = unique_username(db, username_seed or email.split("@", 1)[0])
    referrer = referrals.find_by_code(db, ref) if ref else None
    bonus = float(runtime_settings.get(db, "signup_bonus_usd") or 0.0)
    user = User(
        username=username,
        email=email,
        name=display[:80],
        password_hash=password_hash or "",
        status="active",
        balance_usd=0.0,
        bio="",
        avatar=(avatar or "").strip(),
        referral_code=referrals.new_code(db),
        referred_by_id=referrer.id if referrer is not None else None,
    )
    db.add(user)
    db.flush()
    if bonus > 0:
        accounting.apply_wallet(db, user, bonus, "bonus", "Welcome credit")
    return user


def _apply_provider_avatar(user: User, avatar: str) -> None:
    """Use the provider's picture only when the account has no avatar yet."""
    avatar = (avatar or "").strip()
    if avatar and not (user.avatar or "").strip():
        user.avatar = avatar


def oauth_login(
    db: Session,
    *,
    provider: str,
    provider_user_id: str,
    email: str,
    name: str = "",
    username_seed: str = "",
    ref: str = "",
    avatar: str = "",
) -> tuple[Optional[User], Optional[str]]:
    """Sign in by provider identity, link by verified email, or create a new account.

    Returns (user, error_code) where error_code is None, "suspended", "signups_paused"
    or "invalid_profile".
    """
    email = (email or "").strip().lower()
    provider = provider.strip().lower()
    ident = str(provider_user_id or "").strip()[:255]
    if not ident or not valid_email(email):
        return None, "invalid_profile"

    link = db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == provider,
            OAuthAccount.provider_user_id == ident,
        )
    )
    if link is not None:
        user = db.get(User, link.user_id)
        if user is None:
            return None, "invalid_profile"
        if link.email != email:
            link.email = email
        if user.status != "active":
            return None, "suspended"
        _apply_provider_avatar(user, avatar)
        user.last_login_at = utcnow()
        return user, None

    user = find_by_email(db, email)
    if user is not None:
        if user.status != "active":
            return None, "suspended"
        # One identity per provider is enough. If this account already has a GitHub/Google
        # link, keep it and sign in via the verified email instead of adding a second row.
        already = db.scalar(
            select(OAuthAccount.id).where(
                OAuthAccount.user_id == user.id,
                OAuthAccount.provider == provider,
            )
        )
        if already is None:
            db.add(
                OAuthAccount(
                    user_id=user.id,
                    provider=provider,
                    provider_user_id=ident,
                    email=email,
                )
            )
        _apply_provider_avatar(user, avatar)
        user.last_login_at = utcnow()
        return user, None

    if not bool(runtime_settings.get(db, "allow_signups")):
        return None, "signups_paused"

    user = provision_user(
        db,
        email=email,
        name=name,
        username_seed=username_seed or email.split("@", 1)[0],
        ref=ref,
        password_hash="",
        avatar=avatar,
    )
    db.add(
        OAuthAccount(
            user_id=user.id,
            provider=provider,
            provider_user_id=ident,
            email=email,
        )
    )
    user.last_login_at = utcnow()
    return user, None


def email_login(db: Session, *, email: str, ref: str = "") -> tuple[Optional[User], Optional[str]]:
    """Sign in an existing email or create a passwordless account for a verified address."""
    email = (email or "").strip().lower()
    if not valid_email(email):
        return None, "invalid_email"
    user = find_by_email(db, email)
    if user is not None:
        if user.status != "active":
            return None, "suspended"
        user.last_login_at = utcnow()
        return user, None
    if not bool(runtime_settings.get(db, "allow_signups")):
        return None, "signups_paused"
    user = provision_user(
        db,
        email=email,
        name=email.split("@", 1)[0],
        username_seed=email.split("@", 1)[0],
        ref=ref,
        password_hash="",
    )
    user.last_login_at = utcnow()
    return user, None


def linked_providers(db: Session, user_id: int) -> list[dict[str, Any]]:
    """OAuth identities connected to a portal account, oldest first."""
    rows = db.scalars(
        select(OAuthAccount).where(OAuthAccount.user_id == user_id).order_by(OAuthAccount.id)
    ).all()
    return [
        {"provider": row.provider, "email": row.email, "created_at": row.created_at}
        for row in rows
    ]


def link_oauth(
    db: Session,
    user_id: int,
    provider: str,
    provider_user_id: str,
    email: str,
    avatar: str = "",
) -> str:
    """Attach a provider identity to an already signed-in account.

    Returns "ok", "already_linked" (identity belongs to another user) or "invalid".
    """
    provider = (provider or "").strip().lower()
    ident = str(provider_user_id or "").strip()[:255]
    email = (email or "").strip().lower()
    if not provider or not ident:
        return "invalid"
    existing = db.scalar(
        select(OAuthAccount).where(
            OAuthAccount.provider == provider,
            OAuthAccount.provider_user_id == ident,
        )
    )
    if existing is not None:
        if existing.user_id != user_id:
            return "already_linked"
        if existing.email != email:
            existing.email = email
        user = db.get(User, user_id)
        if user is not None:
            _apply_provider_avatar(user, avatar)
        return "ok"
    owned = db.scalar(
        select(OAuthAccount.id).where(
            OAuthAccount.user_id == user_id,
            OAuthAccount.provider == provider,
        )
    )
    if owned is not None:
        return "provider_linked"
    db.add(
        OAuthAccount(
            user_id=user_id,
            provider=provider,
            provider_user_id=ident,
            email=email,
        )
    )
    user = db.get(User, user_id)
    if user is not None:
        _apply_provider_avatar(user, avatar)
    return "ok"


def unlink_oauth(db: Session, user: User, provider: str) -> str:
    """Remove a linked provider unless it is the account's only way in.

    Returns "ok", "missing" or "last_method".
    """
    rows = db.scalars(select(OAuthAccount).where(OAuthAccount.user_id == user.id)).all()
    matches = [row for row in rows if row.provider == provider]
    if not matches:
        return "missing"
    if not user.password_hash and len(rows) <= 1:
        return "last_method"
    for row in matches:
        db.delete(row)
    return "ok"
