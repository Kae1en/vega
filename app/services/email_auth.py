"""Passwordless email sign-in codes and SMTP delivery."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import smtplib
import ssl
from datetime import timedelta
from html import escape
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Optional

from sqlalchemy import delete, select, update

from .. import config
from ..db import session_scope
from ..models import EmailCode
from ..utils import utcnow

log = logging.getLogger("gateway.email_auth")

MAX_CODE_ATTEMPTS = 5


def enabled() -> bool:
    return bool(config.SMTP_HOST and config.SMTP_FROM)


def normalize_email(value: str) -> str:
    return (value or "").strip().lower()


def _code_hash(email: str, code: str) -> str:
    secret = config.load_secret_key().encode("utf-8")
    message = f"{email}:{code}".encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def _generate_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def issue_code(email: str) -> str:
    """Create a fresh one-time code for email, replacing any earlier code."""
    code = _generate_code()
    now = utcnow()
    with session_scope() as db:
        db.execute(delete(EmailCode).where(EmailCode.email == email))
        # Opportunistic cleanup of stale codes for other addresses.
        db.execute(delete(EmailCode).where(EmailCode.expires_at < now - timedelta(days=1)))
        db.add(
            EmailCode(
                email=email,
                code_hash=_code_hash(email, code),
                expires_at=now + timedelta(minutes=config.EMAIL_CODE_TTL_MINUTES),
            )
        )
    return code


def clear_codes(email: str) -> None:
    with session_scope() as db:
        db.execute(delete(EmailCode).where(EmailCode.email == email))


def verify_code(email: str, code: str) -> bool:
    """Check a code once. Wrong guesses count toward the attempt cap."""
    code = (code or "").strip().replace(" ", "")
    with session_scope() as db:
        row = db.scalar(
            select(EmailCode).where(EmailCode.email == email).order_by(EmailCode.id.desc()).limit(1)
        )
        if row is None:
            return False
        now = utcnow()
        if row.expires_at < now:
            db.execute(delete(EmailCode).where(EmailCode.id == row.id))
            return False
        if int(row.attempts or 0) >= MAX_CODE_ATTEMPTS:
            return False
        if not hmac.compare_digest(row.code_hash, _code_hash(email, code)):
            db.execute(
                update(EmailCode)
                .where(EmailCode.id == row.id, EmailCode.attempts < MAX_CODE_ATTEMPTS)
                .values(attempts=EmailCode.attempts + 1)
            )
            return False
        # Consume atomically: only one concurrent verification can delete the row.
        result = db.execute(
            delete(EmailCode).where(
                EmailCode.id == row.id,
                EmailCode.attempts < MAX_CODE_ATTEMPTS,
                EmailCode.expires_at >= now,
            )
        )
        return bool(result.rowcount)


def _sender_header() -> str:
    name, addr = parseaddr(config.SMTP_FROM)
    if not addr:
        return config.SMTP_FROM
    return formataddr((name, addr)) if name else addr


def send_code(email: str, code: str, site_name: str) -> None:
    """Deliver a sign-in code. Raises on SMTP failure so the route can report it."""
    site = (site_name or "Gateway").replace("\r", " ").replace("\n", " ").strip()
    minutes = config.EMAIL_CODE_TTL_MINUTES
    msg = EmailMessage()
    msg["Subject"] = f"{site} sign-in code: {code}"
    msg["From"] = _sender_header()
    msg["To"] = email
    msg.set_content(
        f"Your {site} sign-in code is {code}.\n\n"
        f"Enter it in the sign-in page. It expires in {minutes} minutes and can only be used once.\n\n"
        "If you did not ask for this code, you can ignore this email. Don't share the code with anyone.\n",
        subtype="plain",
    )
    html_site = escape(site)
    msg.add_alternative(
        f"<p>Your <strong>{html_site}</strong> sign-in code is:</p>"
        f'<p style="font-size:28px;font-weight:700;letter-spacing:6px;font-family:monospace">{code}</p>'
        f"<p>Enter it in the sign-in page. It expires in {minutes} minutes and can only be used once.</p>"
        "<p>If you did not ask for this code, you can ignore this email. Don't share the code with anyone.</p>",
        subtype="html",
    )

    context = ssl.create_default_context()
    timeout = config.SMTP_TIMEOUT
    if config.SMTP_SSL:
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(
            config.SMTP_HOST, config.SMTP_PORT, timeout=timeout, context=context
        )
    else:
        smtp = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=timeout)
    try:
        smtp.ehlo()
        if config.SMTP_TLS and not config.SMTP_SSL:
            smtp.starttls(context=context)
            smtp.ehlo()
        if config.SMTP_USER:
            smtp.login(config.SMTP_USER, config.SMTP_PASSWORD)
        smtp.send_message(msg)
    finally:
        try:
            smtp.quit()
        except Exception:  # noqa: BLE001 - closing a broken socket shouldn't mask send errors
            try:
                smtp.close()
            except Exception:
                pass
