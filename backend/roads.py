"""Road closures for an on-demand area poll: TomTom traffic incidents (needs TOMTOM_API_KEY) and USDOT WZDx work zones."""

import hashlib
import os
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from backend import fetch, geo
from backend.models import Incident, Location

TOMTOM = "https://api.tomtom.com/traffic/services/5/incidentDetails"
TOMTOM_FIELDS = ("{incidents{type,geometry{type,coordinates},properties{id,iconCategory,magnitudeOfDelay,"
                 "events{description,code},startTime,endTime,from,to,length,delay,roadNumbers,lastReportTime}}}")
ICONS = {8: "Road closed", 7: "Lane closed", 9: "Road works", 1: "Accident"}  # skip jams, weather, etc.
REGISTRY = "https://data.transportation.gov/resource/69qe-yiui.json"
STATES = {"AL": "alabama", "AK": "alaska", "AZ": "arizona", "AR": "arkansas", "CA": "california", "CO": "colorado",
          "CT": "connecticut", "DE": "delaware", "DC": "district of columbia", "FL": "florida", "GA": "georgia",
          "HI": "hawaii", "ID": "idaho", "IL": "illinois", "IN": "indiana", "IA": "iowa", "KS": "kansas",
          "KY": "kentucky", "LA": "louisiana", "ME": "maine", "MD": "maryland", "MA": "massachusetts",
          "MI": "michigan", "MN": "minnesota", "MS": "mississippi", "MO": "missouri", "MT": "montana",
          "NE": "nebraska", "NV": "nevada", "NH": "new hampshire", "NJ": "new jersey", "NM": "new mexico",
          "NY": "new york", "NC": "north carolina", "ND": "north dakota", "OH": "ohio", "OK": "oklahoma",
          "OR": "oregon", "PA": "pennsylvania", "RI": "rhode island", "SC": "south carolina", "SD": "south dakota",
          "TN": "tennessee", "TX": "texas", "UT": "utah", "VT": "vermont", "VA": "virginia", "WA": "washington",
          "WV": "west virginia", "WI": "wisconsin", "WY": "wyoming"}
_cache: dict[str, tuple[float, object]] = {}
tomtom_calls = 0  # free tier is ~2,500 incident calls; watch this


def _cached(key: str, ttl: float, load):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = load()
    _cache[key] = (time.time(), val)
    return val


def _mid(coords):
    return coords[len(coords) // 2][:2] if coords else None


def tomtom_incidents(loc: Location) -> list[Incident]:
    global tomtom_calls
    key = os.environ.get("TOMTOM_API_KEY")
    if not key:
        return []
    # TomTom caps the bbox at 10,000 km2; 31 mi tested over the limit, 30 mi (~9,300 km2) passes
    bbox = ",".join(f"{v:.2f}" for v in geo.envelope(loc.lat, loc.lon, min(loc.radius_mi, 30)))

    def load():
        global tomtom_calls
        q = urlencode({"key": key, "bbox": bbox, "fields": TOMTOM_FIELDS, "language": "en-US",
                       "timeValidityFilter": "present"})
        tomtom_calls += 1
        try:
            return fetch.fetch_json(f"{TOMTOM}?{q}")
        except Exception as e:  # the url carries the key, so never let it reach a log
            raise RuntimeError(f"TomTom request failed ({type(e).__name__})") from None

    out = []
    for f in _cached(f"tomtom:{bbox}", 300, load).get("incidents", []):
        p, g = f.get("properties", {}), f.get("geometry") or {}
        label = ICONS.get(p.get("iconCategory"))
        if not label or g.get("type") != "LineString":
            continue
        road = ", ".join(p.get("roadNumbers") or [])
        frm, to = p.get("from"), p.get("to")
        where = f"from {frm} to {to}" if frm and to and frm != to else f"near {frm or to}" if frm or to else ""
        title = f"{label}: {' '.join(x for x in (road, where) if x)}".rstrip(": ") if road or where else label
        desc = "; ".join(e["description"] for e in p.get("events") or [] if e.get("description"))
        bits = [f"{desc}." if desc else ""]
        if p.get("delay"):
            bits.append(f"Delay {round(p['delay'] / 60)} min.")
        if p.get("length"):
            bits.append(f"{p['length'] / 1609.34:.1f} mi affected.")
        if p.get("endTime"):
            bits.append(f"Expected to end {p['endTime']}.")
        out.append(Incident(
            id=f"tomtom:{p.get('id')}", type="road_closure", title=title, geometry=g, point=_mid(g.get("coordinates")),
            summary=" ".join(b for b in bits if b), source_url="https://plan.tomtom.com/",  # no public per-incident page
            updated_at=p.get("lastReportTime") or p.get("startTime") or datetime.now(timezone.utc),
        ))
    return out


def wzdx_incidents(loc: Location) -> list[Incident]:
    abbr = loc.state
    if not abbr:  # on-demand polls pass a bare point
        pts = fetch.fetch_json(f"https://api.weather.gov/points/{loc.lat:.4f},{loc.lon:.4f}")
        abbr = pts["properties"]["relativeLocation"]["properties"]["state"]
    state = STATES.get(abbr.upper())
    if not state:
        return []
    feeds = [f["url"]["url"] for f in _cached("registry", 86400, lambda: fetch.fetch_json(REGISTRY))
             if f.get("state", "").lower() == state and f.get("active") in (True, "true")
             and f.get("needapikey") in (False, "false") and f.get("url", {}).get("url")]
    out, today = [], datetime.now(timezone.utc).isoformat()[:10]
    for url in feeds:
        try:
            data = _cached(f"wzdx:{url}", 900, lambda: fetch.fetch_json(url))
        except Exception as e:  # dead or oversized feed: skip it
            print("wzdx feed skipped:", url, type(e).__name__)
            continue
        for f in data.get("features", []):
            p, g = f.get("properties", {}), f.get("geometry") or {}
            core = p.get("core_details", p)  # v4 nests the common fields; v3 keeps them flat
            if g.get("type") not in ("LineString", "MultiLineString"):
                continue
            if not (str(p.get("start_date") or "")[:10] <= today <= str(p.get("end_date") or "9999")[:10]):
                continue  # planned or finished, not happening today
            closed = (p.get("vehicle_impact") or core.get("vehicle_impact")) == "all-lanes-closed"
            roads_ = core.get("road_names") or ([core["road_name"]] if core.get("road_name") else [])
            title = f"{'Road closed' if closed else 'Lanes closed'}: {', '.join(roads_) or 'work zone'}"
            if core.get("direction") and core["direction"] != "unknown":
                title += f" ({core['direction']})"
            inc = Incident(
                id=f"wzdx:{f.get('id') or p.get('road_event_id') or hashlib.sha1(str(g).encode()).hexdigest()[:12]}",
                type="road_closure", title=title, geometry=g,
                summary=f"Work zone {p.get('start_date', '?')[:10]} to {p.get('end_date', '?')[:10]}.",
                source_url=url, updated_at=p.get("start_date") or datetime.now(timezone.utc),
            )
            d = geo.distance_mi(inc, loc.lat, loc.lon)
            if d <= loc.radius_mi:
                out.append((d, inc))
    # shortcut: city feeds list thousands of small permits; keep the nearest 100 (closures first) so the map stays readable
    out.sort(key=lambda x: (not x[1].title.startswith("Road closed"), x[0]))
    return [i for _, i in out[:100]]


def road_incidents(loc: Location) -> list[Incident]:
    out = []
    for source in (tomtom_incidents, wzdx_incidents):
        try:
            out += source(loc)
        except Exception as e:
            print(f"{source.__name__} failed:", e)
    return out
