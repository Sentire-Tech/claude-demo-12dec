# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp==2.3.0", "httpx"]
# ///
"""Ops Map MCP server: a thin stdio wrapper over the running backend's HTTP API.

Run: uv run --script ops-map-plugin/server.py   (backend must be up, see OPS_API)
"""
import json
import math
import os

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

API = os.environ.get("OPS_API", "http://localhost:8765/api").rstrip("/")
WEB = API.removesuffix("/api")
DOWN = f"The Ops Map backend is not running at {API}. Start it with: uv run uvicorn backend.app:app --port 8765"

mcp = MCPServer(
    "ops-map",
    instructions="Live US emergency map: incidents (NWS alerts, wildfires, FEMA shelters, outages, road closures, "
                 "news), Tavily local news, satellite fire heat, SPC storm outlook, and a grounded Q&A. "
                 "Always give the user the source links. In danger: 911; local help: 211.",
)


def _call(method: str, path: str, **kw):
    try:
        r = httpx.request(method, API + path, timeout=120, **kw)
    except httpx.TransportError as e:  # connection refused, DNS, timeout
        raise ToolError(DOWN) from e
    if r.status_code >= 400:
        raise ToolError(f"Backend error {r.status_code} on {path}: {r.text[:300]}")
    return r.json()


def _out(data) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _miles(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(a))


def _inside(geometry: dict, lat: float, lon: float) -> bool:
    """Ray-cast point-in-polygon on the outer ring of each (Multi)Polygon."""
    polys = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    for poly in polys:
        ring, hit = poly[0], False
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                hit = not hit
        if hit:
            return True
    return False


@mcp.tool()
def where(zip: str | None = None, lat: float | None = None, lon: float | None = None,
          place: str | None = None, radius_mi: float = 5) -> str:
    """Resolve a US location and add it to the watched list so the map polls it. Give a 5-digit ZIP, or lat+lon.
    Returns lat, lon, city, county, state."""
    if zip:
        body = {"zip": zip, "radius_mi": radius_mi}
    elif lat is not None and lon is not None:
        body = {"lat": lat, "lon": lon, "radius_mi": radius_mi}
    else:
        # shortcut: no geocoding of free text; ask for ZIP or coordinates. Add a geocoder if users need place names.
        raise ToolError(f"Can't resolve '{place or ''}' by name. Give a 5-digit US ZIP, or lat and lon.")
    return _out(_call("POST", "/locations", json=body))


@mcp.tool()
def incidents(lat: float, lon: float, radius_mi: float = 5, type: str | None = None, refresh: bool = False) -> str:
    """Current incidents within radius_mi of a point, nearest first: alerts, wildfires, open shelters, outages,
    road closures, news. type filters to one of: storm_heat, fire_smoke, outage, road_closure, help. refresh=True polls the live feeds first (slower).
    Each item has distance_mi and source_url."""
    if refresh:
        _call("POST", "/poll", params={"lat": lat, "lon": lon, "radius_mi": radius_mi})
    got = _call("GET", "/incidents", params={"lat": lat, "lon": lon, "radius_mi": radius_mi})["incidents"]
    rows = [{k: i.get(k) for k in ("id", "type", "title", "status", "distance_mi", "summary", "source_url", "updated_at")}
            for i in sorted(got, key=lambda i: i.get("distance_mi") or 0) if not type or i["type"] == type]
    return _out({"count": len(rows), "incidents": rows})


@mcp.tool()
def local_news(lat: float, lon: float, type: str = "all") -> str:
    """Latest local emergency news near a point, found with Tavily. type: all, storm_heat, fire_smoke, outage, road_closure or help.
    Items have title, url, snippet, published."""
    return _out(_call("GET", "/news", params={"lat": lat, "lon": lon, "type": type}))


@mcp.tool()
def fire_heat(lat: float, lon: float, radius_mi: float = 60) -> str:
    """Satellite fire heat detections (NASA FIRMS) around a point: count, strongest (by FRP) and nearest.
    A hotspot is heat, not a confirmed wildfire; check incidents or news before calling it a fire."""
    spots = _call("GET", "/hotspots", params={"lat": lat, "lon": lon, "radius_mi": radius_mi})
    for s in spots:
        s["distance_mi"] = round(_miles(lat, lon, s["lat"], s["lon"]), 1)
    return _out({
        "count": len(spots), "radius_mi": radius_mi,
        "strongest": max(spots, key=lambda s: s.get("frp") or 0, default=None),
        "nearest": min(spots, key=lambda s: s["distance_mi"], default=None),
        "source": "https://firms.modaps.eosdis.nasa.gov/map/",
    })


@mcp.tool()
def storm_outlook(day: int = 1, lat: float | None = None, lon: float | None = None) -> str:
    """NOAA SPC convective (severe storm) outlook for day 1, 2 or 3: the risk categories in effect.
    Give lat+lon to learn which categories cover that point."""
    feats = _call("GET", "/outlook", params={"day": day}).get("features", [])
    out = {"day": day, "categories": [f["properties"].get("label2") or f["properties"].get("label") for f in feats],
           "source": "https://www.spc.noaa.gov/products/outlook/"}
    if feats:
        out["valid"], out["expire"] = feats[0]["properties"].get("valid"), feats[0]["properties"].get("expire")
    if lat is not None and lon is not None:
        out["at_point"] = [f["properties"].get("label2") or f["properties"].get("label")
                           for f in feats if f.get("geometry") and _inside(f["geometry"], lat, lon)]
    return _out(out)


@mcp.tool()
def ask(question: str, lat: float, lon: float, radius_mi: float = 10) -> str:
    """Ask the Ops Map assistant a question about a place (shelters, closures, outages, fires, storms). It answers
    from the map data and Tavily web search. Returns answer, sources, places to pin and suggested follow-ups."""
    r = _call("POST", "/chat", json={"question": question, "lat": lat, "lon": lon, "radius_mi": radius_mi})
    return _out({"answer": r.get("answer"), "sources": r.get("sources", []), "places": r.get("places", []),
                 "suggestions": r.get("suggestions", []), "map": map_link(lat, lon, radius_mi)})


@mcp.tool()
def map_link(lat: float, lon: float, radius_mi: float = 5) -> str:
    """URL of the Ops Map web view centred on a point, to give the user."""
    return f"{WEB}/?lat={lat}&lon={lon}&r={radius_mi}"


if __name__ == "__main__":
    mcp.run()
