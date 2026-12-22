from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from .db import session_scope
from .models import AdminUser, User


class LoginRequired(Exception):
    """Raised by admin page routes; main.py turns it into a redirect to /login."""


class UserLoginRequired(Exception):
    """Raised by portal page routes; main.py turns it into a redirect to /signin."""


def _valid_admin_uid(request: Request) -> int | None:
    raw = request.session.get("uid")
    if not raw:
        return None
    try:
        uid = int(raw)
    except (TypeError, ValueError):
        uid = 0
    if uid <= 0:
        request.session.pop("uid", None)
        request.session.pop("user", None)
        return None
    try:
        version = int(request.session.get("admin_sv", 0) or 0)
    except (TypeError, ValueError):
        version = -1
    with session_scope() as db:
        admin = db.get(AdminUser, uid)
        exists = admin is not None and int(admin.session_version or 0) == version
    if not exists:
        request.session.pop("uid", None)
        request.session.pop("user", None)
        request.session.pop("admin_sv", None)
        return None
    return uid


def require_admin_api(request: Request) -> int:
    uid = _valid_admin_uid(request)
    if uid is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return uid


def require_admin_page(request: Request) -> int:
    uid = _valid_admin_uid(request)
    if uid is None:
        raise LoginRequired()
    return uid


# ------------------------------------------------------------------ portal users


@dataclass
class PortalIdentity:
    id: int
    username: str
    email: str
    name: str
    session_version: int = 0


def portal_identity(request: Request) -> PortalIdentity | None:
    """Return the signed-in portal user from the session, or None. Never checks the admin session."""
    uid = request.session.get("portal_uid")
    if not uid:
        return None
    try:
        uid_int = int(uid)
        version = int(request.session.get("portal_sv", 0) or 0)
    except (TypeError, ValueError):
        return None
    if uid_int <= 0:
        return None
    return PortalIdentity(
        id=uid_int,
        username=request.session.get("portal_username", ""),
        email=request.session.get("portal_email", ""),
        name=request.session.get("portal_name", ""),
        session_version=version,
    )


def require_user_page(request: Request) -> PortalIdentity:
    ident = portal_identity(request)
    if ident is None:
        raise UserLoginRequired()
    return ident


def require_user_api(request: Request) -> PortalIdentity:
    ident = portal_identity(request)
    if ident is None:
        raise HTTPException(status_code=401, detail="Please sign in to continue.")
    return ident


def active_user(db: Session, ident: PortalIdentity) -> User:
    user = db.get(User, ident.id)
    if user is None:
        raise HTTPException(status_code=401, detail="Account not found. Please sign in again.")
    if int(user.session_version or 0) != int(ident.session_version or 0):
        raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")
    if user.status != "active":
        raise HTTPException(status_code=401, detail="This account is suspended. Contact support.")
    return user
