from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, i18n
from ..models import Setting

DEFAULTS: dict[str, Any] = {
    "site_name": "Vega",
    "ui_language": i18n.normalize(config.DEFAULT_LANGUAGE),
    "admin_language": i18n.normalize(config.ADMIN_LANGUAGE),
    "inject_stream_usage": True,
    "auto_disable_after": 5,
    "log_retention_days": 30,
    "allow_signups": True,
    "signup_bonus_usd": 1.0,
    "affiliate_enabled": True,
    "affiliate_rate_pct": 10.0,
}


def get_all(db: Session) -> dict[str, Any]:
    values = dict(DEFAULTS)
    for row in db.scalars(select(Setting)).all():
        if row.key in DEFAULTS:
            try:
                values[row.key] = json.loads(row.value)
            except ValueError:
                pass
    return values


def get(db: Session, key: str) -> Any:
    row = db.get(Setting, key)
    if row is not None:
        try:
            return json.loads(row.value)
        except ValueError:
            pass
    return DEFAULTS[key]


def update(db: Session, values: dict[str, Any]) -> None:
    for key, value in values.items():
        if key not in DEFAULTS:
            continue
        row = db.get(Setting, key)
        encoded = json.dumps(value)
        if row is None:
            db.add(Setting(key=key, value=encoded))
        else:
            row.value = encoded
