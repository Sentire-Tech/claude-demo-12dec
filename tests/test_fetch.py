import httpx
import pytest

from backend import fetch

ROUTES = {  # url -> (status, body)
    "https://ok": (200, b'{"a": 1}'),
    "https://500": (500, b'{"err": true}'),
    "https://html": (200, b"<html>not json</html>"),
}


@pytest.fixture
def fake_http(monkeypatch):
    sent = []

    def get(url, headers=None, **kw):
        sent.append(headers or {})
        status, body = ROUTES[url]
        return httpx.Response(status, content=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(fetch.httpx, "get", get)
    return sent


def test_fetch_json_parses_and_sends_user_agent(fake_http):
    assert fetch.fetch_json("https://ok") == {"a": 1}
    assert fake_http[0]["User-Agent"] == "emergency-ops-map (hackathon)"


@pytest.mark.parametrize("url", ["https://500", "https://html"])
def test_fetch_json_raises_on_http_error_or_bad_json(fake_http, url):
    with pytest.raises(Exception):
        fetch.fetch_json(url)


def test_fetch_many_leaves_out_failures(fake_http):
    assert fetch.fetch_many(["https://ok", "https://500", "https://html"]) == {"https://ok": {"a": 1}}
