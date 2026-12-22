"""Small unauthenticated JSON helpers used by the public pages."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Query, Request

from ..services import websearch
from ..utils import client_ip

router = APIRouter(prefix="/public/api")

_hits: dict[str, deque] = defaultdict(deque)
_hits_lock = threading.Lock()
_LIMIT = 30
_WINDOW = 60.0


def _allow(ip: str) -> bool:
    """Simple in-memory per-IP throttle for the unauthenticated search endpoint."""
    now = time.monotonic()
    cutoff = now - _WINDOW
    with _hits_lock:
        window = _hits.get(ip)
        if window is None:
            window = deque()
            _hits[ip] = window
        while window and window[0] <= cutoff:
            window.popleft()
        if len(window) >= _LIMIT:
            return False
        window.append(now)
        if len(_hits) > 2048:
            for key, dq in list(_hits.items()):
                while dq and dq[0] <= cutoff:
                    dq.popleft()
                if not dq:
                    _hits.pop(key, None)
        return True


@router.get("/search")
async def public_search(
    request: Request,
    q: str = Query("", max_length=500),
    limit: int = Query(8, ge=1, le=20),
):
    query = q.strip()
    if not query:
        return {"query": "", "results": []}
    if not _allow(client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many searches. Try again in a minute.")
    try:
        results = await websearch.search(request.app.state.http, query, limit)
    except Exception:
        raise HTTPException(status_code=502, detail="Web search is unavailable right now.")
    return {"query": query, "results": results}
