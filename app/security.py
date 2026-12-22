from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import defaultdict

from . import config

_PBKDF2_ITERATIONS = 600_000


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(
        _PBKDF2_ITERATIONS,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_b64, digest_b64 = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def generate_api_key() -> str:
    return config.KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class LoginThrottle:
    """In-memory, per-process failed-login limiter."""

    def __init__(self, limit: int = 10, window: float = 600.0) -> None:
        self.limit = limit
        self.window = window
        self._hits: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def _prune_unlocked(self, key: str, cutoff: float) -> list[float]:
        hits = [t for t in self._hits.get(key, []) if t > cutoff]
        if hits:
            self._hits[key] = hits
        else:
            self._hits.pop(key, None)
        return hits

    def _prune_all_unlocked(self, cutoff: float) -> None:
        for key in list(self._hits.keys()):
            self._prune_unlocked(key, cutoff)

    def blocked(self, ip: str) -> bool:
        cutoff = time.monotonic() - self.window
        with self._lock:
            return len(self._prune_unlocked(ip, cutoff)) >= self.limit

    def hit(self, ip: str) -> None:
        """Count one event for this address (used for send quotas as well as failures)."""
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            hits = self._prune_unlocked(ip, cutoff)
            hits.append(now)
            self._hits[ip] = hits
            if len(self._hits) > 4096:
                self._prune_all_unlocked(cutoff)

    def fail(self, ip: str) -> None:
        self.hit(ip)

    def clear(self, ip: str) -> None:
        with self._lock:
            self._hits.pop(ip, None)


login_throttle = LoginThrottle()
user_throttle = LoginThrottle(limit=12, window=600.0)
