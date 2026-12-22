"""Web search used by the public search endpoint and the /v1/search API.

Uses Bing's RSS output: plain XML, no API key, direct result links.
"""

from __future__ import annotations

import html
import re
import urllib.parse

import httpx

_ITEM_RE = re.compile(r"<item>(.*?)</item>", re.S | re.I)
_TAG_RE = re.compile(r"<(title|link|description)>(.*?)</\1>", re.S | re.I)
_STRIP_RE = re.compile(r"<[^>]+>")

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)


def _clean(value: str) -> str:
    value = value or ""
    if value.startswith("<![CDATA[") and value.endswith("]]>"):
        value = value[9:-3]
    value = html.unescape(value)
    value = _STRIP_RE.sub("", value)
    return re.sub(r"\s+", " ", value).strip()


async def search(http: httpx.AsyncClient, query: str, limit: int = 8) -> list[dict[str, str]]:
    """Return [{title, url, snippet}] for a query. Raises on network/HTTP errors."""
    query = (query or "").strip()
    if not query:
        return []
    limit = max(1, min(int(limit), 20))
    url = "https://www.bing.com/search?format=rss&mkt=en-US&setlang=en-US&count=%d&q=%s" % (
        limit,
        urllib.parse.quote_plus(query),
    )
    resp = await http.get(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml, */*"},
        timeout=httpx.Timeout(15.0, connect=8.0),
        follow_redirects=True,
    )
    resp.raise_for_status()
    results: list[dict[str, str]] = []
    for item in _ITEM_RE.findall(resp.text)[:limit]:
        fields = {m.group(1).lower(): m.group(2).strip() for m in _TAG_RE.finditer(item)}
        title = _clean(fields.get("title", ""))
        link = html.unescape(fields.get("link", "")).strip()
        if not title or not link.startswith(("http://", "https://")):
            continue
        results.append(
            {
                "title": title,
                "url": link,
                "snippet": _clean(fields.get("description", ""))[:300],
            }
        )
    return results
