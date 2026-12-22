from __future__ import annotations

import secrets
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from . import config

_is_sqlite = config.DATABASE_URL.startswith("sqlite")

engine = create_engine(
    config.DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 15} if _is_sqlite else {},
    pool_pre_ping=True,
)

if _is_sqlite:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _new_referral_code() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def migrate_schema() -> None:
    """Additive migrations for databases created before newer portal features."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    additions = {
        "api_tokens": [("user_id", "INTEGER")],
        "channels": [("protocol", "VARCHAR(20) DEFAULT 'openai'")],
        "request_logs": [("user_id", "INTEGER")],
        "model_prices": [
            ("context_length", "INTEGER DEFAULT 0"),
            ("max_output_tokens", "INTEGER DEFAULT 0"),
            ("free", "BOOLEAN DEFAULT 0"),
            ("endpoint_url", "VARCHAR(500) DEFAULT ''"),
            ("endpoint_api_key", "VARCHAR(500) DEFAULT ''"),
        ],
        "admin_users": [
            ("session_version", "INTEGER DEFAULT 0"),
        ],
        "users": [
            ("referral_code", "VARCHAR(16)"),
            ("referred_by_id", "INTEGER"),
            ("bio", "VARCHAR(280) DEFAULT ''"),
            ("avatar", "TEXT DEFAULT ''"),
            ("session_version", "INTEGER DEFAULT 0"),
        ],
    }
    for table, columns_to_add in additions.items():
        if table not in tables:
            continue
        columns = {c["name"] for c in inspector.get_columns(table)}
        for column, ddl in columns_to_add:
            if column in columns:
                continue
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
                conn.execute(
                    text(f"CREATE INDEX IF NOT EXISTS ix_{table}_{column} ON {table} ({column})")
                )

    if "users" in tables:
        with engine.begin() as conn:
            rows = conn.execute(
                text("SELECT id FROM users WHERE referral_code IS NULL OR referral_code = ''")
            ).fetchall()
            for (user_id,) in rows:
                for _ in range(50):
                    code = _new_referral_code()
                    taken = conn.execute(
                        text("SELECT 1 FROM users WHERE referral_code = :code"), {"code": code}
                    ).first()
                    if taken is None:
                        break
                else:
                    raise RuntimeError("Could not allocate a unique referral code")
                conn.execute(
                    text("UPDATE users SET referral_code = :code WHERE id = :id"),
                    {"code": code, "id": user_id},
                )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_referral_code "
                    "ON users (referral_code)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_users_referred_by_id "
                    "ON users (referred_by_id)"
                )
            )


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
