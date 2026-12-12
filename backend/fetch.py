"""The single fetch point for every feed: direct HTTP GET. (Tavily is used only via MCP, see tavily.py.)"""

import httpx

HEADERS = {"User-Agent": "emergency-ops-map (hackathon)", "Accept": "application/geo+json, application/json"}
MAX_BYTES = 20 * 1024 * 1024  # shortcut: checked after download; stream the body if feeds get much bigger


def _get(url: str) -> httpx.Response:
    r = httpx.get(url, headers=HEADERS, timeout=30, follow_redirects=True)
    r.raise_for_status()
    if len(r.content) > MAX_BYTES:
        raise ValueError("response over 20 MB")
    return r


def fetch_json(url: str) -> dict:
    """Fetch one JSON url. Raises on HTTP or parse errors, or bodies over 20 MB."""
    return _get(url).json()


def fetch_text(url: str) -> str:
    """Fetch one url as text (CSV feeds)."""
    return _get(url).text


def fetch_many(urls: list[str]) -> dict[str, dict]:
    """Fetch several urls. Urls that fail are left out."""
    out = {}
    for u in urls:
        try:
            out[u] = fetch_json(u)
        except Exception:
            pass
    return out
