from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from sqlalchemy import delete, select, update
from sqlalchemy.exc import OperationalError

from ..db import session_scope
from ..models import ApiToken, Channel, RequestLog, User, WalletTransaction
from ..utils import utcnow
from . import runtime_settings
from .pricing import compute_cost
from . import referrals

log = logging.getLogger("gateway.accounting")


@dataclass
class RequestRecord:
    token_id: Optional[int]
    token_name: str
    channel_id: Optional[int]
    channel_name: str
    endpoint: str
    model: str
    upstream_model: str
    stream: bool
    status_code: int
    success: bool
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated: bool = False
    latency_ms: int = 0
    ttfb_ms: Optional[int] = None
    attempts: int = 1
    error: Optional[str] = None
    client_ip: str = ""
    user_id: Optional[int] = None
    # Model whose price applies (pool members bill as themselves), and pool-level free override.
    pricing_model: str = ""
    free: bool = False


def apply_wallet(
    db,
    user: User,
    amount: float,
    kind: str,
    description: str,
    ref_id: Optional[int] = None,
    nonnegative: bool = False,
) -> WalletTransaction:
    """Atomically adjust a portal user's balance and write a ledger row. Caller commits."""
    amount = round(float(amount), 8)
    stmt = update(User).where(User.id == user.id).values(balance_usd=User.balance_usd + amount)
    if nonnegative and amount < 0:
        stmt = stmt.where(User.balance_usd + amount >= 0)
    result = db.execute(stmt)
    if not result.rowcount:
        raise ValueError("Adjustment would make the balance negative.")
    new_balance = db.scalar(select(User.balance_usd).where(User.id == user.id))
    new_balance = round(float(new_balance or 0.0), 8)
    user.balance_usd = new_balance
    txn = WalletTransaction(
        user_id=user.id,
        amount_usd=amount,
        balance_after=new_balance,
        kind=kind,
        description=description[:255],
        ref_id=ref_id,
    )
    db.add(txn)
    db.flush()
    return txn


def channel_result(channel_id: int, ok: bool, count_failure: bool, error: Optional[str] = None) -> None:
    """Update a channel's counters after one upstream attempt and auto-disable on a failure streak."""
    if channel_id <= 0:
        return  # per-model direct endpoints are not database channels
    with session_scope() as db:
        values: dict = {"total_requests": Channel.total_requests + 1}
        if ok:
            values["consecutive_failures"] = 0
        elif count_failure:
            values["total_failures"] = Channel.total_failures + 1
            values["consecutive_failures"] = Channel.consecutive_failures + 1
            values["last_error"] = (error or "")[:500]
        db.execute(update(Channel).where(Channel.id == channel_id).values(**values))

        if not ok and count_failure:
            threshold = int(runtime_settings.get(db, "auto_disable_after") or 0)
            if threshold > 0:
                result = db.execute(
                    update(Channel)
                    .where(
                        Channel.id == channel_id,
                        Channel.enabled.is_(True),
                        Channel.consecutive_failures >= threshold,
                    )
                    .values(enabled=False)
                )
                if result.rowcount:
                    log.warning("channel %s auto-disabled after %s consecutive failures", channel_id, threshold)


def _record_request_once(rec: RequestRecord) -> float:
    total = rec.prompt_tokens + rec.completion_tokens
    billed_model = rec.pricing_model or rec.model
    if billed_model != rec.model:
        label = f"{rec.model} → {billed_model}"
    else:
        label = rec.model
    with session_scope() as db:
        if rec.success and not rec.free:
            cost = compute_cost(db, billed_model, rec.prompt_tokens, rec.completion_tokens)
        else:
            cost = 0.0
        log_row = RequestLog(
            ts=utcnow(),
            token_id=rec.token_id,
            token_name=rec.token_name,
            user_id=rec.user_id,
            channel_id=rec.channel_id,
            channel_name=rec.channel_name,
            endpoint=rec.endpoint,
            model=rec.model[:200],
            upstream_model=rec.upstream_model[:200],
            stream=rec.stream,
            status_code=rec.status_code,
            success=rec.success,
            prompt_tokens=rec.prompt_tokens,
            completion_tokens=rec.completion_tokens,
            total_tokens=total,
            cost_usd=cost,
            estimated=rec.estimated,
            latency_ms=rec.latency_ms,
            ttfb_ms=rec.ttfb_ms,
            attempts=rec.attempts,
            error=(rec.error or None) and rec.error[:1000],
            client_ip=rec.client_ip,
        )
        db.add(log_row)
        db.flush()
        if rec.token_id is not None:
            db.execute(
                update(ApiToken)
                .where(ApiToken.id == rec.token_id)
                .values(
                    used_usd=ApiToken.used_usd + cost,
                    used_tokens=ApiToken.used_tokens + total,
                    request_count=ApiToken.request_count + 1,
                    last_used_at=utcnow(),
                )
            )
        if rec.user_id is not None and cost > 0:
            user = db.get(User, rec.user_id)
            if user is not None:
                apply_wallet(
                    db,
                    user,
                    -cost,
                    "usage",
                    f"{label} · {total} tokens · {rec.endpoint}",
                    ref_id=log_row.id,
                )
                rate = referrals.commission_rate(db)
                if rate > 0 and user.referred_by_id and user.referred_by_id != user.id:
                    referrer = db.get(User, user.referred_by_id)
                    if referrer is not None and referrer.status == "active":
                        commission = round(cost * rate / 100.0, 8)
                        if commission > 0:
                            apply_wallet(
                                db,
                                referrer,
                                commission,
                                "affiliate",
                                f"Referral · {user.username} · {rec.model}",
                                ref_id=log_row.id,
                            )
    return cost


def record_request(rec: RequestRecord) -> float:
    """Write the request log row and bill the token. Returns the cost in USD."""
    for attempt in range(4):
        try:
            return _record_request_once(rec)
        except OperationalError as exc:
            text = str(exc).lower()
            if attempt == 3 or ("locked" not in text and "busy" not in text):
                raise
            time.sleep(0.1 * (attempt + 1))
    return 0.0


def purge_logs(older_than_days: int) -> int:
    if older_than_days <= 0:
        return 0
    cutoff = utcnow() - timedelta(days=older_than_days)
    with session_scope() as db:
        result = db.execute(delete(RequestLog).where(RequestLog.ts < cutoff))
        return int(result.rowcount or 0)
