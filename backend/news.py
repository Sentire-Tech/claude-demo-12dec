"""Latest local news per hazard type, from Tavily search (via MCP). Used by /api/news and chat grounding."""

import re
import time

from backend import fetch, geo, outages, store, tavily

STATES = dict(zip(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC "
    "SD TN TX UT VT VA WA WV WI WY DC".split(),
    ["Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware", "Florida", "Georgia",
     "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts",
     "Michigan", "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire", "New Jersey",
     "New Mexico", "New York", "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island",
     "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington", "West Virginia",
     "Wisconsin", "Wyoming", "District of Columbia"]))

QUERIES = {
    "storm_heat": "severe weather warning {city} {state}",
    "fire_smoke": "wildfire smoke {county} {state}",
    "outage": "power outage {city} {state}",
    "road_closure": "road closures {city} {state} 511 DOT",
    "help": "shelter evacuation center {city} {state}",
    "all": "{city} {state} emergency news",
}
# A result must also be about the hazard, not just mention the town (drops lifestyle and sports stories).
_HAZARD = ["warning", "watch", "advisory", "emergency", "evacuat", "shelter", "fire", "smoke", "storm", "flood", "snow",
           "ice", "wind", "heat", "outage", "power", "closure", "closed", "closes", "crash", "detour", "disaster"]
TOPIC_WORDS = {
    "storm_heat": ["warning", "watch", "advisory", "storm", "flood", "snow", "ice", "wind", "heat", "tornado", "hail", "cold"],
    "fire_smoke": ["fire", "smoke", "evacuat", "air quality", "burn"],
    "outage": ["outage", "power", "electric", "utility"],
    "road_closure": ["closure", "closed", "closes", "crash", "detour", "lane", "traffic", "road", "highway"],
    "help": ["shelter", "evacuat", "warming", "cooling", "relief", "red cross", "center"],
    "all": _HAZARD,
}
_cache: dict[tuple, tuple[float, dict]] = {}  # (lat, lon rounded, type) -> (time, result), kept 15 min


def place_of(lat: float, lon: float) -> dict:
    """city/state from the nearest watched location within 60 mi, else NWS; county name from NWS if it answers."""
    near = min((l for l in store.load_locations() if geo.haversine_mi(lat, lon, l.lat, l.lon) <= 60),
               key=lambda l: geo.haversine_mi(lat, lon, l.lat, l.lon), default=None)
    p = {"city": near.city if near else None, "state": near.state if near else None, "county": None}
    try:
        _, zone = outages.county_for(lat, lon)
        p["county"] = f"{zone['properties']['name']} County"
        p["state"] = p["state"] or zone["properties"]["state"]
    except Exception:
        pass
    if not p["city"]:
        try:
            rel = fetch.fetch_json(f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}")["properties"]["relativeLocation"]
            p["city"], p["state"] = rel["properties"]["city"], rel["properties"]["state"]
        except Exception:
            pass
    p["city"] = p["city"] or p["county"] or f"{lat:.2f},{lon:.2f}"
    p["county"] = p["county"] or p["city"]
    p["state"] = p["state"] or ""
    return p


def cached(lat: float, lon: float, type: str = "all") -> dict | None:
    """The fresh cached result, or None. Never searches (chat uses this, so it costs no credits)."""
    hit = _cache.get((round(lat, 2), round(lon, 2), type))
    return hit[1] if hit and time.time() - hit[0] < 900 else None


def get(lat: float, lon: float, type: str = "all") -> dict:
    if hit := cached(lat, lon, type):
        return hit
    p = place_of(lat, lon)
    # News search drifts to unrelated stories for small towns, so keep only results that name the place AND its
    # state ("Van Horn" is also a surname; El Paso is a Texas city and a Colorado county).
    names = {n.lower() for n in (p["city"], p["county"].removesuffix(" County")) if n and "," not in n}
    st = p["state"].upper()
    states = {st.lower(), STATES.get(st, "").lower()} - {""}

    hazard = re.compile(r"\b(" + "|".join(map(re.escape, TOPIC_WORDS[type])) + ")")  # word starts: "ice" not "prices"

    def local(r):
        title, text = f" {r.get('title', '')} ".lower(), f" {r.get('title', '')} {r.get('content', '')} ".lower()
        in_state = any(re.search(rf"\b{re.escape(s)}\b", text) for s in states) if states else True
        # The headline itself must name the place or the hazard; long pages mention everything somewhere.
        return (in_state and any(n in text for n in names) and hazard.search(text)
                and (any(n in title for n in names) or hazard.search(title)))
    hits = []
    for query in dict.fromkeys([QUERIES[type].format(**p), QUERIES[type].format(**{**p, "city": p["county"]})]):
        for window in ("day", "week"):  # widen when today is quiet
            hits = [r for r in tavily.search(query, topic="news", time_range=window, max_results=8).get("results", []) if local(r)]
            if hits:
                break
        if hits:
            break
    items = [{"title": r.get("title", ""), "url": r["url"], "snippet": (r.get("content") or "")[:300],
              "published": r.get("published_date")} for r in hits[:6]]
    out = {"place": f"{p['city']}, {p['state']}".strip(", "), "items": items}
    _cache[(round(lat, 2), round(lon, 2), type)] = (time.time(), out)
    return out
