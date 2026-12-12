"""Resident Q&A on the Claude API: answers from the incidents in view and turns the question into map actions."""

import json
import os
from typing import Literal

import anthropic
from dotenv import find_dotenv, load_dotenv
from fastapi import HTTPException
from pydantic import BaseModel, Field

from backend import geo, news, pollers, store
from backend.models import IncidentOut, IncidentType, Location

load_dotenv(find_dotenv())

HOTLINES = ("911 (danger to life); 211 (local help, shelter, food); FEMA 1-800-621-3362; "
            "Red Cross 1-800-733-2767; Disaster Distress Helpline 1-800-985-5990; 511 (road conditions)")
DEFAULT_SUGGESTIONS = ["Nearest open shelter?", "Do I need to evacuate?", "Who do I call for help?"]
MAX_INCIDENTS = 40  # shortcut: nearest 40 only to bound prompt size; page through if areas get busier

SYSTEM = """You help residents during emergencies, using the incidents and hotlines given in the user turn, and live web results from your Tavily tools.

When to search the web (tavily_search, then tavily_extract on the best page only if the snippet lacks the detail):
- The incidents don't answer the question: alternative routes and detours, reopening times, evacuation orders and levels, smoke or air quality, road and highway conditions, shelter details, anything happening "now" that isn't in the data.
- Search with the place and the hazard by name, e.g. "Aspen Acres fire road closures detour Colorado", time_range "day" or "week". Prefer official pages: the state DOT and 511, county sheriff and emergency management, the NWS, the utility, then local news.
- Skip searching when the incidents fully answer it. At most 2 searches and 1 extract: residents are waiting, so answer from snippets when you can.

Answer:
- Plain language, at most 5 short sentences and under 90 words. Lead with what to do.
- Never invent incidents, numbers, roads, places or times. Say what came from the web and when it was published. If nothing reliable turns up, say so and suggest 511 for roads, 211 for local help, or 911 if anyone is in danger.
- Mention distances and the source when they help. Put every web page you relied on in sources (URL only); map_search results are not sources.

Map lookup (map_search tool, our own data, fast and free):
- Use it whenever the question is about a place other than the map centre ("shelters in Pueblo", "anything near Cañon City?"), a wider area, or asks to list or show things. Give the place's coordinates (you know US towns well enough) and a radius that covers it.
- It returns live official hazards and FEMA open shelters there, as JSON. Prefer it over the web for anything it covers; use the web for what it doesn't.

Showing things on the map — judge this for every question:
- If the answer names places the resident should see (shelters, closures, centres, fires), make them visible. Incidents from map_search or the data appear by themselves once the map shows their area, so use view and types for those.
- Use the "Latest local news (Tavily)" items when they answer the question and cite their URLs in sources. Any news item with a known location (a named shelter, closed road, fire) goes into places with its coordinates so the map pins it.
- Things you found only on the web (a cooling centre, a Red Cross shelter in a news story, a detour) go in places, each with its best coordinates, a type, one line of detail, a phone if published, and the source URL. Only places the source actually names; never guess an address you didn't read.
- Pure questions ("how do I stay safe?") change nothing on the map.

Actions (they change the map page):
- view: set when the answer is about another place: its lat, lon, a radius_mi that covers what you list, and a short label ("Pueblo, CO"). The map moves there.
- radius_mi: set when the question asks about a distance, e.g. "any fires within 25 miles?" -> 25. Also set it when the incident your answer is about lies outside the radius shown, so the resident can see it: use 25 or 60, whichever first covers its distance_mi.
- types: set only when the question is about certain hazards. Allowed: storm_heat, fire_smoke, outage, road_closure, help (shelters and aid). "any fires within 25 miles?" -> ["fire_smoke"]; "where can I sleep tonight?" -> ["help"].
- select_id: set only when the question is about one specific incident, e.g. "tell me about the crash". It must be an id from the data.
Leave every action null unless the question asks for it.

suggestions: exactly 3 short follow-up questions a resident here would ask next, specific to the incidents in view (e.g. "Is US 24 open again?", "Nearest open shelter?", "Do I need to evacuate?")."""


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    lat: float
    lon: float
    radius_mi: float = 5
    incident_id: str | None = None
    history: list[Turn] = []


class View(BaseModel):
    lat: float
    lon: float
    radius_mi: float = 10
    label: str | None = None


class Place(BaseModel):
    """Something the chat found on the web and wants pinned on the map."""
    name: str
    type: IncidentType
    lat: float
    lon: float
    detail: str = ""
    phone: str | None = None
    source_url: str


class Actions(BaseModel):
    view: View | None = None
    radius_mi: float | None = None
    types: list[IncidentType] | None = None
    select_id: str | None = None


class ChatOut(BaseModel):
    answer: str
    actions: Actions = Actions()
    suggestions: list[str]
    sources: list[str] = []  # web pages the answer used (Tavily results)
    places: list[Place] = []  # web-only finds to pin on the map


MAP_SEARCH = {
    "name": "map_search",
    "description": "Live official hazards (NWS alerts, wildfire perimeters) and FEMA open shelters around a US point, "
                   "plus incidents already on the map. Returns JSON, nearest first.",
    "input_schema": {
        "type": "object",
        "properties": {
            "lat": {"type": "number"}, "lon": {"type": "number"},
            "radius_mi": {"type": "number", "description": "1 to 100"},
            "types": {"type": "array", "items": {"type": "string", "enum": ["storm_heat", "fire_smoke", "outage", "road_closure", "help"]}},
        },
        "required": ["lat", "lon", "radius_mi"],
    },
}


def map_search(lat: float, lon: float, radius_mi: float, types: list[str] | None = None) -> list[dict]:
    """Poll the official feeds for that point now, save what they return (so the map can show it), and list matches."""
    radius_mi = max(1.0, min(float(radius_mi), 100.0))
    live = [i for i in pollers.poll_location(Location(lat=lat, lon=lon, radius_mi=radius_mi), on_demand=True) if i.status != "cleared"]
    store.upsert_incidents(live)
    rows = []
    for i in store.load_incidents():
        d = geo.distance_mi(i, lat, lon)
        if i.status == "cleared" or d > radius_mi or (types and i.type not in types):
            continue
        rows.append({"id": i.id, "type": i.type, "title": i.title, "summary": i.summary[:200],
                     "distance_mi": round(d, 1), "point": i.point, "source_url": i.source_url})
    return sorted(rows, key=lambda r: r["distance_mi"])[:30]


def _tools():
    """map_search always; the Tavily MCP server too when there's a key, via the Claude API's MCP connector."""
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        return {"tools": [MAP_SEARCH]}
    return {
        "betas": ["mcp-client-2025-11-20"],
        "mcp_servers": [{"type": "url", "url": "https://mcp.tavily.com/mcp/", "name": "tavily", "authorization_token": key}],
        "tools": [MAP_SEARCH, {"type": "mcp_toolset", "mcp_server_name": "tavily", "default_config": {"enabled": False},
                               "configs": {"tavily_search": {"enabled": True}, "tavily_extract": {"enabled": True}}}],
    }


def _run_tools(content) -> list[dict]:
    """Answer each map_search call; a bad call goes back as an error so Claude can retry or move on."""
    out = []
    for b in content:
        if getattr(b, "type", "") != "tool_use" or b.name != "map_search":
            continue
        try:
            res = {"tool_use_id": b.id, "content": json.dumps(map_search(**b.input), separators=(",", ":"))}
        except Exception as e:
            res = {"tool_use_id": b.id, "content": f"map_search failed: {e}", "is_error": True}
        out.append({"type": "tool_result", **res})
    return out


def client() -> anthropic.Anthropic:
    """Lazily built so tests can monkeypatch it."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(503, "Chat is not configured: set ANTHROPIC_API_KEY")
    return anthropic.Anthropic()


def _context(body: ChatIn, incidents: list[IncidentOut], place: str | None) -> str:
    keep = ("id", "type", "title", "status", "summary", "distance_mi", "updated_at", "source_url")
    rows = [i.model_dump(mode="json", include=set(keep)) for i in incidents[:MAX_INCIDENTS]]
    parts = [
        f"Place: {place or 'unknown'} ({body.lat:.4f}, {body.lon:.4f})",
        f"Radius shown on the map: {body.radius_mi} miles",
        f"Incidents within {max(body.radius_mi, 60):g} miles, nearest first:\n{json.dumps(rows, separators=(',', ':'))}",
    ]
    focus = next((r for r in rows if r["id"] == body.incident_id), None)
    if focus:
        parts.append(f"The resident is looking at this incident:\n{json.dumps(focus, separators=(',', ':'))}")
    # cached only: the news tab fills it via /api/news, so chat adds no Tavily searches of its own here
    stories = {i["url"]: i for t in {"all", focus["type"] if focus else "all"}
               for i in (news.cached(body.lat, body.lon, t) or {}).get("items", [])}
    if stories:
        parts.append(f"Latest local news (Tavily):\n{json.dumps(list(stories.values()), separators=(',', ':'))}")
    parts += [f"Hotlines: {HOTLINES}", f"Question: {body.question}"]
    return "\n\n".join(parts)


def answer(body: ChatIn, incidents: list[IncidentOut], place: str | None) -> ChatOut:
    history = [t.model_dump() for t in body.history[-6:]]
    while history and history[0]["role"] != "user":  # the API wants the first message from the user
        history.pop(0)
    messages = history + [{"role": "user", "content": _context(body, incidents, place)}]
    searches = 0
    try:
        for _ in range(5):  # map_search runs here; Tavily runs server-side and may pause; both resume the turn
            resp = client().beta.messages.parse(
                model=os.environ.get("OPS_CHAT_MODEL", "claude-sonnet-5-5"),
                max_tokens=8000,
                system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
                messages=messages,
                output_config={"effort": "low"},
                output_format=ChatOut,
                **_tools(),
            )
            searches += sum(getattr(b, "type", "") == "mcp_tool_use" for b in resp.content)
            if resp.stop_reason == "pause_turn":
                messages = messages + [{"role": "assistant", "content": resp.content}]
            elif resp.stop_reason == "tool_use":
                messages = messages + [{"role": "assistant", "content": resp.content},
                                       {"role": "user", "content": _run_tools(resp.content)}]
            else:
                break
    except anthropic.AuthenticationError:
        raise HTTPException(502, "Claude API rejected ANTHROPIC_API_KEY")
    except anthropic.RateLimitError:
        raise HTTPException(502, "Claude API is rate limited, try again shortly")
    except anthropic.APIStatusError as e:
        raise HTTPException(502, f"Claude API error {e.status_code}")
    except anthropic.APIConnectionError:
        raise HTTPException(502, "Could not reach the Claude API")
    print("chat usage:", resp.usage.model_dump(exclude_none=True), "tavily calls:", searches)
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return ChatOut(answer="Sorry, I can't help with that here. If anyone is in danger call 911; "
                       "for local help call 211.", suggestions=DEFAULT_SUGGESTIONS)
    out = resp.parsed_output
    if out.actions.select_id not in {i.id for i in incidents} | {i.id for i in store.load_incidents()}:
        out.actions.select_id = None  # only ids from the data
    # Pin only web finds with real coordinates and a source the resident can open.
    out.places = [p for p in out.places if -90 <= p.lat <= 90 and -180 <= p.lon <= 180
                  and p.source_url.startswith("http")][:15]
    out.suggestions = (out.suggestions + DEFAULT_SUGGESTIONS)[:3]
    return out
