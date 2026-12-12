import json
from types import SimpleNamespace as NS

import pytest

from backend import chat, store
from backend.chat import Actions, ChatOut, Place, View

LAT, LON = 34.0522, -118.2437
Q = {"question": "Any fires near me?", "lat": LAT, "lon": LON}
FIRE = {"id": "wfigs:1", "type": "fire_smoke", "title": "Test Fire", "point": [LON, LAT],
        "source_url": "https://example.com/fire", "updated_at": "2026-12-12T18:00:00Z"}


class Usage:
    def model_dump(self, **kw):
        return {"input_tokens": 1, "output_tokens": 1}


@pytest.fixture
def fake_claude(monkeypatch):
    """Set .out / .stop for the final reply. Push earlier replies onto .before as a stop reason (content is an
    mcp_tool_use block) or a (stop_reason, content) tuple. .calls records each beta.messages.parse() kwargs."""
    fake = NS(out=None, stop="end_turn", before=[], calls=[])

    def parse(**kw):
        fake.calls.append({**kw, "messages": list(kw["messages"])})
        if fake.before:
            nxt = fake.before.pop(0)
            stop, content = nxt if isinstance(nxt, tuple) else (nxt, [NS(type="mcp_tool_use", name="tavily_search")])
            return NS(parsed_output=None, stop_reason=stop, usage=Usage(), content=content)
        return NS(parsed_output=fake.out, stop_reason=fake.stop, usage=Usage(), content=[NS(type="text")])

    monkeypatch.setattr(chat, "client", lambda: NS(beta=NS(messages=NS(parse=parse))))
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    return fake


def test_happy_path(client, fake_claude):
    client.post("/api/incidents", json=FIRE)
    fake_claude.out = ChatOut(answer="One fire nearby.", actions=Actions(radius_mi=25, types=["fire_smoke"], select_id="wfigs:1"),
                              suggestions=["Is it spreading?"])
    r = client.post("/api/chat", json=Q)
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "One fire nearby."
    assert body["actions"] == {"view": None, "radius_mi": 25, "types": ["fire_smoke"], "select_id": "wfigs:1"}
    assert len(body["suggestions"]) == 3 and body["suggestions"][0] == "Is it spreading?"
    assert "Test Fire" in fake_claude.calls[0]["messages"][-1]["content"]  # incidents reach the prompt


def test_unknown_select_id_dropped(client, fake_claude):
    fake_claude.out = ChatOut(answer="a", actions=Actions(select_id="made-up"), suggestions=["x", "y", "z"])
    assert client.post("/api/chat", json=Q).json()["actions"]["select_id"] is None


def test_refusal_returns_safe_answer(client, fake_claude):
    fake_claude.stop = "refusal"
    r = client.post("/api/chat", json=Q)
    assert r.status_code == 200
    assert r.json()["actions"] == {"view": None, "radius_mi": None, "types": None, "select_id": None}
    assert r.json()["places"] == []
    assert "911" in r.json()["answer"] and len(r.json()["suggestions"]) == 3


def test_missing_key_is_503(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # client() reads env at call time
    assert client.post("/api/chat", json=Q).status_code == 503


def test_empty_question_is_422(client, fake_claude):
    assert client.post("/api/chat", json={**Q, "question": ""}).status_code == 422
    assert fake_claude.calls == []


def test_chat_not_shadowed_by_static_mount(client, fake_claude):
    fake_claude.out = ChatOut(answer="a", suggestions=["x", "y", "z"])
    r = client.post("/api/chat", json=Q)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")


def test_map_search_always_sent_tavily_mcp_only_with_key(client, fake_claude, monkeypatch):
    fake_claude.out = ChatOut(answer="a", suggestions=["x", "y", "z"])
    client.post("/api/chat", json=Q)
    kw = fake_claude.calls[0]
    assert [t["name"] for t in kw["tools"]] == ["map_search"]
    assert not {"betas", "mcp_servers"} & set(kw)

    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key")
    client.post("/api/chat", json=Q)
    kw = fake_claude.calls[1]
    assert "mcp-client-2025-11-20" in kw["betas"]
    (server,) = kw["mcp_servers"]
    assert server["url"] == "https://mcp.tavily.com/mcp/" and server["authorization_token"] == "tvly-test-key"
    map_tool, toolset = kw["tools"]
    assert map_tool["name"] == "map_search"
    assert toolset["type"] == "mcp_toolset" and toolset["default_config"] == {"enabled": False}
    assert {k for k, v in toolset["configs"].items() if v["enabled"]} == {"tavily_search", "tavily_extract"}
    # the key appears exactly once in the request: as the MCP authorization_token
    assert repr({k: v for k, v in kw.items() if k != "mcp_servers"}).count("tvly-test-key") == 0
    assert repr(kw["mcp_servers"]).count("tvly-test-key") == 1


def test_pause_turn_is_resumed(client, fake_claude):
    fake_claude.before = ["pause_turn"]
    fake_claude.out = ChatOut(answer="done", suggestions=["x", "y", "z"])
    r = client.post("/api/chat", json=Q)
    assert r.json()["answer"] == "done"
    assert len(fake_claude.calls) == 2
    first, second = fake_claude.calls
    assert second["messages"][:-1] == first["messages"]
    last = second["messages"][-1]
    assert last["role"] == "assistant" and last["content"][0].type == "mcp_tool_use"


def test_pause_turn_loop_is_capped(client, fake_claude):
    fake_claude.before = ["pause_turn"] * 9
    r = client.post("/api/chat", json=Q)
    assert r.status_code == 200 and len(fake_claude.calls) == 5


def test_sources_pass_through(client, fake_claude):
    fake_claude.out = ChatOut(answer="a", suggestions=["x", "y", "z"], sources=["https://news.example/fire"])
    assert client.post("/api/chat", json=Q).json()["sources"] == ["https://news.example/fire"]


def _map_call(id="tu1", **inp):
    return ("tool_use", [NS(type="text", text="checking"), NS(type="tool_use", id=id, name="map_search", input=inp)])


def test_map_search_tool_round_trip(client, fake_claude, fake_fetch):
    fake_claude.before = [_map_call(lat=LAT, lon=LON, radius_mi=5)]
    fake_claude.out = ChatOut(answer="done", suggestions=["x", "y", "z"])
    assert client.post("/api/chat", json=Q).json()["answer"] == "done"
    assert len(fake_claude.calls) == 2
    msgs = fake_claude.calls[1]["messages"]
    assert msgs[-2]["role"] == "assistant" and msgs[-2]["content"][1].name == "map_search"
    (result,) = msgs[-1]["content"]
    assert msgs[-1]["role"] == "user" and result["type"] == "tool_result" and result["tool_use_id"] == "tu1"
    assert not result.get("is_error")
    rows = json.loads(result["content"])
    assert rows and all(r["distance_mi"] <= 5 for r in rows)
    assert any(r["id"].startswith("nws:") for r in rows)  # fixture alerts with no geometry sit on the point
    assert [r["distance_mi"] for r in rows] == sorted(r["distance_mi"] for r in rows)
    stored = {i.id for i in store.load_incidents()}
    assert {r["id"] for r in rows} <= stored  # live results were saved for the map


def test_map_search_error_becomes_is_error(client, fake_claude, fake_fetch):
    fake_claude.before = [_map_call(lat=LAT)]  # missing lon and radius_mi
    fake_claude.out = ChatOut(answer="done", suggestions=["x", "y", "z"])
    assert client.post("/api/chat", json=Q).status_code == 200
    (result,) = fake_claude.calls[1]["messages"][-1]["content"]
    assert result["is_error"] is True and result["tool_use_id"] == "tu1"
    assert "map_search failed" in result["content"]


def test_places_filtered(client, fake_claude):
    good = Place(name="Shelter", type="help", lat=34.05, lon=-118.24, source_url="https://news.example/shelter")
    fake_claude.out = ChatOut(answer="a", suggestions=["x", "y", "z"], places=[
        good,
        Place(name="bad lat", type="help", lat=95, lon=-118.24, source_url="https://x.example"),
        Place(name="bad lon", type="help", lat=34, lon=-190, source_url="https://x.example"),
        Place(name="no source", type="help", lat=34, lon=-118, source_url="ftp://x.example"),
    ] + [good] * 20)
    places = client.post("/api/chat", json=Q).json()["places"]
    assert len(places) == 15 and {p["name"] for p in places} == {"Shelter"}


def test_view_passes_through(client, fake_claude):
    fake_claude.out = ChatOut(answer="a", suggestions=["x", "y", "z"],
                              actions=Actions(view=View(lat=38.84, lon=-104.77, radius_mi=10, label="Colorado Springs")))
    assert client.post("/api/chat", json=Q).json()["actions"]["view"] == {
        "lat": 38.84, "lon": -104.77, "radius_mi": 10, "label": "Colorado Springs"}


def test_select_id_from_store_outside_view_kept(client, fake_claude):
    far = {**FIRE, "id": "wfigs:far", "point": [-104.77, 38.84]}  # Colorado, outside the 60 mi chat reach
    client.post("/api/incidents", json=far)
    fake_claude.out = ChatOut(answer="a", suggestions=["x", "y", "z"], actions=Actions(select_id="wfigs:far"))
    assert client.post("/api/chat", json=Q).json()["actions"]["select_id"] == "wfigs:far"
