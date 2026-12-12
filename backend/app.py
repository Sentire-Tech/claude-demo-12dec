"""Emergency Ops Map API. Run: OPS_DISABLE_POLLERS=1 uv run uvicorn backend.app:app --port 8000"""

import asyncio
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend import chat, fetch, geo, hotspots, news, pollers, store
from backend.models import INCIDENT_EXAMPLE, Incident, IncidentOut, Location, LocationIn


async def _poll_loop():
    tick = 0
    while True:
        try:  # NWS every 2 min, WFIGS + FEMA every 15 min (every 8th tick ~ 16 min)
            await asyncio.to_thread(pollers.poll_all, tick % 8 == 0)
        except Exception as e:
            print("poll failed:", e)
        tick += 1
        await asyncio.sleep(120)


@asynccontextmanager
async def lifespan(app):
    task = None if os.environ.get("OPS_DISABLE_POLLERS") == "1" else asyncio.create_task(_poll_loop())
    yield
    if task:
        task.cancel()


app = FastAPI(
    title="Emergency Ops Map API",
    description=(
        "Incidents near watched US locations (5-mile radius by default). The **map** reads "
        "`/api/incidents` and listens on `/api/stream`. Official feeds (NWS, WFIGS, FEMA) are polled "
        "in the background; the **scout agent** adds news-based incidents through `POST /api/incidents`."
    ),
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)


class Center(BaseModel):
    lat: float
    lon: float


class IncidentsResponse(BaseModel):
    center: Center
    radius_mi: float
    incidents: list[IncidentOut]


class SourceCheck(BaseModel):
    source: Literal["nws", "wfigs", "fema", "zippopotam"]
    ok: bool
    count: int
    sample: str | None = None
    error: str | None = None


def geocode_zip(zip: str) -> Location:
    try:
        place = fetch.fetch_json(f"https://api.zippopotam.us/us/{zip}")["places"][0]
    except Exception:
        raise HTTPException(404, f"ZIP {zip} not found")
    return Location(lat=float(place["latitude"]), lon=float(place["longitude"]), zip=zip,
                    city=place["place name"], state=place["state abbreviation"])


def describe_point(lat: float, lon: float) -> Location:
    loc = Location(lat=lat, lon=lon)
    try:
        p = fetch.fetch_json(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}")["properties"]
        rel = p["relativeLocation"]["properties"]
        loc.city, loc.state = rel.get("city"), rel.get("state")
        loc.county = (p.get("county") or "").rstrip("/").split("/")[-1] or None  # NWS zone code, e.g. CAC037
    except Exception:
        pass  # outside NWS coverage: keep the bare point
    return loc


def nearby(lat: float, lon: float, radius_mi: float) -> list[IncidentOut]:
    out = []
    for i in store.load_incidents():
        if i.status == "cleared":
            continue
        d = geo.distance_mi(i, lat, lon)
        if d <= radius_mi:
            out.append(IncidentOut(**i.model_dump(), distance_mi=round(d, 2)))
    return sorted(out, key=lambda i: i.distance_mi)


def center_of(lat, lon, zip) -> tuple[float, float]:
    if lat is not None and lon is not None:
        return lat, lon
    if zip:
        saved = next((l for l in store.load_locations() if l.zip == zip), None)  # skip a lookup if watched
        loc = saved or geocode_zip(zip)
        return loc.lat, loc.lon
    raise HTTPException(422, "send lat and lon, or zip")


@app.get("/api/health", summary="Health check", description="Returns `{\"status\": \"ok\"}` when the API is up.")
def health():
    return {"status": "ok"}


@app.post(
    "/api/locations", status_code=201, response_model=Location, summary="Watch a location",
    description="Add a watched point from `{lat, lon}` (browser location) or `{zip}`. The API resolves "
    "city/state and saves it; the pollers and the scout agent cover every watched location. "
    "Unknown ZIP returns 404.",
)
def create_location(body: LocationIn):
    loc = geocode_zip(body.zip) if body.zip else describe_point(body.lat, body.lon)
    loc.radius_mi = body.radius_mi
    return store.add_location(loc)


@app.get("/api/locations", response_model=list[Location], summary="List watched locations",
         description="All watched locations. The scout agent reads this to know where to search.")
def list_locations():
    return store.load_locations()


@app.get(
    "/api/incidents", response_model=IncidentsResponse, summary="Incidents near a point",
    description="What the map draws. Pass `lat`+`lon` or `zip`. Returns non-cleared incidents within "
    "`radius_mi`, nearest first. `distance_mi` is 0 when the point is inside an incident's polygon.",
)
def get_incidents(lat: float | None = Query(None, examples=[34.0522]), lon: float | None = Query(None, examples=[-118.2437]),
                  zip: str | None = Query(None, examples=["90012"]), radius_mi: float = 5):
    clat, clon = center_of(lat, lon, zip)
    return {"center": {"lat": clat, "lon": clon}, "radius_mi": radius_mi, "incidents": nearby(clat, clon, radius_mi)}


@app.post(
    "/api/incidents", summary="Upsert incidents (scout agent)",
    description="The scout agent's write path. Send one Incident or a list; each replaces any stored "
    "incident with the same `id`. Set `status: cleared` to take one off the map.",
    responses={200: {"content": {"application/json": {"example": {"upserted": 1}}}}},
)
def post_incidents(body: Incident | list[Incident] = Body(..., examples=[INCIDENT_EXAMPLE, [INCIDENT_EXAMPLE]])):
    return {"upserted": store.upsert_incidents(body if isinstance(body, list) else [body])}


@app.post("/api/poll", summary="Poll official feeds now",
          description="Without lat/lon: runs NWS, WFIGS and FEMA for every watched location (as the background loop "
          "does unless OPS_DISABLE_POLLERS=1). With lat/lon: polls just that area, the one being viewed, and also "
          "checks PowerOutage.us county outages via Tavily and road closures from TomTom and USDOT WZDx work-zone feeds (quota and credits, so only on demand). Returns how many "
          "incidents were written.",
          responses={200: {"content": {"application/json": {"example": {"incidents": 3}}}}})
def poll_now(lat: float | None = None, lon: float | None = None, radius_mi: float = Query(5, le=100)):
    # With a point, poll just that area: polling every watched location made the map wait on all of them.
    if lat is None or lon is None:
        return {"incidents": pollers.poll_all()}
    got = pollers.poll_location(Location(lat=lat, lon=lon, radius_mi=radius_mi), on_demand=True)
    store.upsert_incidents(got)
    return {"incidents": len(got)}


@app.get(
    "/api/stream", summary="Live incident updates (SSE)",
    description="Server-sent events for the map. Sends `event: incident` with an IncidentOut as `data` "
    "for each incident in radius that is new or changed since the stream opened (checked every 5 s), "
    "and a `: ping` comment every 15 s. Open it with `new EventSource('/api/stream?lat=..&lon=..')`.",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"example": "event: incident\ndata: {\"id\": \"nws:...\", \"distance_mi\": 0.0}\n\n"}}}},
)
async def stream(request: Request, lat: float, lon: float, radius_mi: float = 5):
    async def events():
        seen = {i.id: i.model_dump_json() for i in nearby(lat, lon, radius_mi)}
        tick = 0
        while not await request.is_disconnected():
            for i in nearby(lat, lon, radius_mi):
                body = i.model_dump_json()
                if seen.get(i.id) != body:
                    seen[i.id] = body
                    yield f"event: incident\ndata: {body}\n\n"
            tick += 1
            if tick % 3 == 0:
                yield ": ping\n\n"
            await asyncio.sleep(5)

    return StreamingResponse(events(), media_type="text/event-stream")


@app.get("/api/hotspots", summary="Satellite fire detections (heat map)",
         description="NASA FIRMS VIIRS (NOAA-20) fire detections from the last 24 hours within `radius_mi` of the point. "
         "`frp` is fire radiative power in MW: the map weights its heat layer by it. Cached for 15 minutes.",
         responses={200: {"content": {"application/json": {"example": [
             {"lat": 38.05, "lon": -104.99, "frp": 12.4, "confidence": "nominal", "time": "2026-12-12T08:41:00Z"}]}}}})
def get_hotspots(lat: float = Query(..., examples=[38.844]), lon: float = Query(..., examples=[-104.7657]),
                 radius_mi: float = Query(60, le=300)):
    try:
        return hotspots.near(lat, lon, radius_mi)
    except Exception as e:
        raise HTTPException(502, f"FIRMS feed unavailable: {e}")


@app.get("/api/sources/check", response_model=list[SourceCheck], summary="Check live feeds",
         description="Calls each feed once for this point and reports whether it answered, how many features "
         "it returned and one sample title. Use it to debug an empty map.")
def sources_check(lat: float = Query(..., examples=[34.0522]), lon: float = Query(..., examples=[-118.2437])):
    loc = Location(lat=lat, lon=lon)
    urls = {"nws": pollers.nws_url(loc), "wfigs": pollers.arcgis_url(pollers.WFIGS, loc),
            "fema": pollers.arcgis_url(pollers.FEMA, loc)}
    got = fetch.fetch_many(list(urls.values()))
    title = {"nws": "headline", "wfigs": "poly_IncidentName", "fema": "shelter_name"}
    out = []
    for name, url in urls.items():
        if url not in got:
            out.append(SourceCheck(source=name, ok=False, count=0, error="fetch failed"))
            continue
        feats = got[url].get("features", [])
        sample = feats[0].get("properties", {}).get(title[name]) if feats else None
        out.append(SourceCheck(source=name, ok=True, count=len(feats), sample=sample))
    try:  # shortcut: checks a fixed ZIP, the feed does not depend on lat/lon
        places = fetch.fetch_json("https://api.zippopotam.us/us/90012")["places"]
        out.append(SourceCheck(source="zippopotam", ok=True, count=len(places), sample=places[0]["place name"]))
    except Exception as e:
        out.append(SourceCheck(source="zippopotam", ok=False, count=0, error=str(e)))
    return out




CHAT_EXAMPLE = {"question": "Is there anywhere safe to stay near me?", "lat": 38.844, "lon": -104.7657,
                "radius_mi": 5, "incident_id": None, "history": []}


@app.post(
    "/api/chat", response_model=chat.ChatOut, summary="Ask about incidents near you",
    description="The map's chat box. Claude answers from the incidents within max(radius_mi, 60) miles and "
    "national hotlines only, and returns page `actions` (widen `radius_mi`, filter `types`, select an "
    "incident by `select_id`; null means leave as is) plus 3 follow-up `suggestions`. Send the last few "
    "turns as `history`. 503 if ANTHROPIC_API_KEY is not set, 502 if the Claude API fails.",
    responses={200: {"content": {"application/json": {"example": {
        "answer": "Go to the open shelter at Example Elementary, 3.1 miles away. Call 211 for other options.",
        "actions": {"radius_mi": None, "types": ["help"], "select_id": "fema:367839"},
        "suggestions": ["Does the shelter take pets?", "Is the fire moving my way?", "Do I need to evacuate?"],
    }}}}, 502: {"description": "Claude API error"}, 503: {"description": "ANTHROPIC_API_KEY not set"}},
)
def post_chat(body: chat.ChatIn = Body(..., examples=[CHAT_EXAMPLE])):
    reach = max(body.radius_mi, 60)
    incidents = nearby(body.lat, body.lon, reach)
    near = min((l for l in store.load_locations() if geo.haversine_mi(body.lat, body.lon, l.lat, l.lon) <= reach),
               key=lambda l: geo.haversine_mi(body.lat, body.lon, l.lat, l.lon), default=None)
    place = ", ".join(x for x in (near.city, near.state) if x) if near else None
    return chat.answer(body, incidents, place)


_outlook: dict[int, tuple[float, dict]] = {}  # day -> (fetched at, FeatureCollection), kept 30 min
OUTLOOK_KEEP = ("LABEL", "LABEL2", "stroke", "fill", "VALID_ISO", "EXPIRE_ISO")


@app.get(
    "/api/outlook", summary="Severe-storm outlook (SPC)",
    description="Storm Prediction Center categorical convective outlook for day 1-3 as GeoJSON, for the map's "
    "storm overlay. Each feature has `label` (TSTM, MRGL, SLGT, ENH, MDT, HIGH), `label2` (plain description), "
    "`stroke`/`fill` colours from SPC, and `valid`/`expire` times. Cached 30 min; 502 if SPC is unreachable.",
    responses={200: {"content": {"application/json": {"example": {"type": "FeatureCollection", "features": [{
        "type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[-97.1, 35.2], [-95.0, 35.2], [-95.0, 37.0], [-97.1, 35.2]]]},
        "properties": {"label": "SLGT", "label2": "Slight Risk", "stroke": "#DDAA00", "fill": "#FFE066",
                       "valid": "2026-12-12T16:30:00+00:00", "expire": "2026-12-13T12:00:00+00:00"}}]}}}},
               502: {"description": "SPC feed unreachable"}},
)
def outlook(day: int = Query(1, ge=1, le=3)):
    hit = _outlook.get(day)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    try:
        data = fetch.fetch_json(f"https://www.spc.noaa.gov/products/outlook/day{day}otlk_cat.nolyr.geojson")
    except Exception:
        raise HTTPException(502, "SPC outlook unavailable")
    names = {"VALID_ISO": "valid", "EXPIRE_ISO": "expire"}
    feats = [{"type": "Feature", "geometry": f.get("geometry"),
              "properties": {names.get(k, k.lower()): f["properties"].get(k) for k in OUTLOOK_KEEP}}
             for f in data.get("features", [])]
    fc = {"type": "FeatureCollection", "features": feats}
    _outlook[day] = (time.time(), fc)
    return fc


class NewsItem(BaseModel):
    title: str
    url: str
    snippet: str
    published: str | None = None


class NewsOut(BaseModel):
    place: str
    items: list[NewsItem]


@app.get(
    "/api/news", response_model=NewsOut, summary="Latest local news (Tavily)",
    description="Up to 6 news stories from the last day (last week if the day is quiet) for the place at "
    "lat/lon, found with Tavily search. `type` picks the hazard (`all` for a general sweep). The map's news tab "
    "shows these and the chat grounds its answers on them. Cached 15 min per place and type; 502 if Tavily fails.",
    responses={200: {"content": {"application/json": {"example": {"place": "Colorado Springs, CO", "items": [{
        "title": "Crash closes lanes on US 24 at Powers Blvd", "url": "https://example.com/story",
        "snippet": "Eastbound lanes are closed while crews clear the scene...", "published": "Sat, 12 Dec 2026 17:05:00 GMT"}]}}}},
               502: {"description": "Tavily search failed"}},
)
def get_news(lat: float = Query(..., examples=[38.844]), lon: float = Query(..., examples=[-104.7657]),
             type: Literal["storm_heat", "fire_smoke", "outage", "road_closure", "help", "all"] = "all"):
    try:
        return news.get(lat, lon, type)
    except Exception as e:
        raise HTTPException(502, f"news search failed: {e}")


# The map page; mounted last so every /api route above wins.
app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "web", html=True), name="web")
