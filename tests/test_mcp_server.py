import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

spec = importlib.util.spec_from_file_location("ops_map_server", Path(__file__).parent.parent / "ops-map-plugin" / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

SQUARE = {"type": "Polygon", "coordinates": [[[-100, 30], [-90, 30], [-90, 40], [-100, 40], [-100, 30]]]}
RESPONSES = {
    "/incidents": {"incidents": [
        {"id": "b", "type": "outage", "title": "B", "distance_mi": 3.0, "source_url": "https://b"},
        {"id": "a", "type": "help", "title": "A", "distance_mi": 1.0, "source_url": "https://a"}]},
    "/poll": {"incidents": 2},
    "/news": {"place": "X", "items": [{"title": "t", "url": "https://n"}]},
    "/hotspots": [{"lat": 38.9, "lon": -104.7, "frp": 1.0}, {"lat": 39.5, "lon": -105.2, "frp": 9.0}],
    "/outlook": {"features": [{"geometry": SQUARE, "properties": {"label2": "Marginal Risk", "valid": "v", "expire": "e"}}]},
    "/chat": {"answer": "Go to Zeal Church.", "sources": ["https://s"], "places": [], "suggestions": ["More?"]},
    "/locations": {"lat": 38.8, "lon": -104.7, "zip": "80910", "city": "Colorado Springs"},
}


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(method, url, **kw):
        path = url.removeprefix(server.API)
        seen.append((method, path, kw.get("params") or kw.get("json")))
        return httpx.Response(200, json=RESPONSES[path])

    monkeypatch.setattr(server.httpx, "request", fake)
    return seen


def test_incidents_refresh_sorted_and_filtered(calls):
    out = json.loads(server.incidents(38.8, -104.7, type="help", refresh=True))
    assert [c[:2] for c in calls] == [("POST", "/poll"), ("GET", "/incidents")]
    assert out == {"count": 1, "incidents": [{"id": "a", "type": "help", "title": "A", "status": None, "distance_mi": 1.0,
                                              "summary": None, "source_url": "https://a", "updated_at": None}]}
    assert [i["id"] for i in json.loads(server.incidents(38.8, -104.7))["incidents"]] == ["a", "b"]


def test_news_heat_outlook_ask_where(calls):
    assert json.loads(server.local_news(1, 2, "outage"))["items"][0]["url"] == "https://n"
    heat = json.loads(server.fire_heat(38.844, -104.7657))
    assert heat["count"] == 2 and heat["strongest"]["frp"] == 9.0 and heat["nearest"]["frp"] == 1.0
    assert json.loads(server.storm_outlook(1, 35, -95))["at_point"] == ["Marginal Risk"]
    assert json.loads(server.storm_outlook(1, 45, -95))["at_point"] == []
    ans = json.loads(server.ask("Where can I stay?", 38.8, -104.7))
    assert ans["answer"] and ans["sources"] == ["https://s"] and ans["suggestions"] == ["More?"]
    assert calls[-1] == ("POST", "/chat", {"question": "Where can I stay?", "lat": 38.8, "lon": -104.7, "radius_mi": 10})
    assert json.loads(server.where(zip="80910"))["city"] == "Colorado Springs"
    assert calls[-1] == ("POST", "/locations", {"zip": "80910", "radius_mi": 5})
    with pytest.raises(ToolError, match="ZIP"):
        server.where(place="Colorado Springs")


def test_map_link():
    assert server.map_link(38.8, -104.7, 5).endswith("/?lat=38.8&lon=-104.7&r=5")


def test_backend_down(monkeypatch):
    def refuse(*a, **kw):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(server.httpx, "request", refuse)
    with pytest.raises(ToolError, match="uv run uvicorn backend.app:app --port 8765"):
        server.incidents(1, 2)


def test_backend_error_status(monkeypatch):
    monkeypatch.setattr(server.httpx, "request", lambda *a, **kw: httpx.Response(422, text="bad zip"))
    with pytest.raises(ToolError, match="422"):
        server.where(zip="00000")
