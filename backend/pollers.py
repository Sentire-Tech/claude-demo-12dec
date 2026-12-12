"""Poll official feeds around each watched location and turn them into Incidents."""

from datetime import datetime, timezone
from urllib.parse import urlencode

from backend import fetch, geo, outages, roads, store
from backend.models import Incident, Location

WFIGS = "https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/WFIGS_Interagency_Perimeters_Current/FeatureServer/0/query"
WFIGS_PAGE = "https://data-nifc.opendata.arcgis.com/datasets/nifc::wfigs-current-interagency-fire-perimeters/about"
FEMA = "https://gis.fema.gov/arcgis/rest/services/NSS/FEMA_NSS/MapServer/0/query"  # layer 0 = Open Shelters (MapServer serves geojson too)


def _now():
    return datetime.now(timezone.utc)


def _ms(v):
    return datetime.fromtimestamp(v / 1000, timezone.utc) if v else _now()


def nws_url(loc):
    return f"https://api.weather.gov/alerts/active?point={loc.lat:.4f},{loc.lon:.4f}"


def arcgis_url(base, loc):
    env = ",".join(f"{v:.5f}" for v in geo.envelope(loc.lat, loc.lon, loc.radius_mi))
    return base + "?" + urlencode({
        "where": "1=1", "geometry": env, "geometryType": "esriGeometryEnvelope", "inSR": 4326,
        "spatialRel": "esriSpatialRelIntersects", "outFields": "*", "f": "geojson",
        # ArcGIS simplifies shapes to ~100 m server-side: a big fire drops from ~1.8 MB to ~35 KB
        "maxAllowableOffset": 0.001, "geometryPrecision": 5,
    })


def _first_vertex(geometry):
    c = (geometry or {}).get("coordinates")
    while isinstance(c, list) and c and isinstance(c[0], list):
        c = c[0]
    return c[:2] if c else None


_zones: dict[str, dict] = {}  # zone url -> geometry; zone shapes rarely change, so keep them for the process
MAX_ZONES, MAX_VERTICES = 10, 8000  # ~20 bytes per rounded vertex keeps one alert under ~200 KB


def zone_shape(urls: list[str], fetch_new: bool = True) -> dict | None:
    """Merge the alert's forecast/county zones into one simplified MultiPolygon, or None if none load.
    fetch_new=False uses cached zones only (fast NWS polls stay one request)."""
    polys = []
    for url in urls[:MAX_ZONES]:
        if url not in _zones:
            if not fetch_new:
                continue
            try:
                _zones[url] = fetch.fetch_json(url)["geometry"]
            except Exception:
                continue  # not cached, so a later poll retries it
        g = _zones[url] or {}
        polys += geo._polygons(g)
    if not polys:
        return None
    step = max(1, -(-sum(len(r) for p in polys for r in p) // MAX_VERTICES))  # ceil division
    def thin(ring):
        kept = ring[::step]
        kept = kept + [kept[0]] if kept[-1] != kept[0] else kept
        return [[round(x, 4), round(y, 4)] for x, y, *_ in (kept if len(kept) >= 4 else ring)]
    return {"type": "MultiPolygon", "coordinates": [[thin(r) for r in p] for p in polys]}


def parse_nws(data, loc, fetch_zones: bool = True) -> list[Incident]:
    out = []
    for f in data.get("features", []):
        p = f.get("properties", {})
        event = p.get("event", "")
        smoky = any(w in event for w in ("Fire", "Smoke", "Air Quality"))
        geom = f.get("geometry") or zone_shape(p.get("affectedZones") or [], fetch_zones)
        out.append(Incident(
            id=f"nws:{f['id']}", type="fire_smoke" if smoky else "storm_heat",
            title=p.get("headline") or event, geometry=geom,
            point=None if geom else [loc.lon, loc.lat],
            radius_km=None if geom else 8.05, radius_approx=not geom,
            summary=(p.get("description") or "")[:300], source_url=f["id"],
            updated_at=p.get("sent") or p.get("effective") or _now(),
        ))
    return out


def parse_wfigs(data, url) -> list[Incident]:
    out = []
    for f in data.get("features", []):
        p = f.get("properties", {})
        out.append(Incident(
            id=f"wfigs:{p.get('OBJECTID') or p.get('poly_IrwinID') or f.get('id')}", type="fire_smoke",
            title=p.get("poly_IncidentName") or "Wildfire perimeter", geometry=f.get("geometry"),
            point=_first_vertex(f.get("geometry")), summary=f"{round(p['poly_GISAcres']):,} acres mapped" if p.get("poly_GISAcres") else "",
            source_url=url, updated_at=_ms(p.get("poly_DateCurrent")),
        ))
    return out


def parse_fema(data, url) -> list[Incident]:
    out = []
    for f in data.get("features", []):
        p = f.get("properties", {})
        addr = ", ".join(x for x in (p.get("address_1"), p.get("city")) if x)
        out.append(Incident(
            id=f"fema:{p.get('shelter_id') or p.get('objectid')}", type="help",
            title=p.get("shelter_name") or "Open shelter", point=_first_vertex(f.get("geometry")),
            summary=f"{addr}. Status: {p.get('shelter_status_code') or 'unknown'}",
            source_url=url, updated_at=_ms(p.get("shelter_open_date")),
        ))
    return out


def poll_location(loc: Location, include_slow: bool = True, on_demand: bool = False) -> list[Incident]:
    """Fresh incidents near loc, plus NWS alerts near loc that left the feed, marked cleared.
    on_demand adds outages (Tavily credits) and roads (TomTom quota, WZDx): only for a viewed area, never poll_all."""
    nws = nws_url(loc)
    wfigs, fema = arcgis_url(WFIGS, loc), arcgis_url(FEMA, loc)
    got = fetch.fetch_many([nws, wfigs, fema] if include_slow else [nws])
    out = []
    if nws in got:
        out = parse_nws(got[nws], loc, fetch_zones=include_slow)
        fresh = {i.id for i in out}
        for old in store.load_incidents():
            if (old.id.startswith("nws:") and old.status == "active" and old.id not in fresh
                    and geo.distance_mi(old, loc.lat, loc.lon) <= loc.radius_mi):
                out.append(old.model_copy(update={"status": "cleared", "updated_at": _now()}))
    if wfigs in got:
        out += parse_wfigs(got[wfigs], WFIGS_PAGE)
    if fema in got:
        out += parse_fema(got[fema], fema)
    extras = [outages.outage_incidents, roads.road_incidents] if on_demand else []
    if extras:  # failures ignored
        for extra in extras:
            try:
                out += extra(loc)
            except Exception as e:
                print(f"{extra.__name__} failed:", e)
    return out


def poll_all(include_slow: bool = True) -> int:
    items = [i for loc in store.load_locations() for i in poll_location(loc, include_slow)]
    return store.upsert_incidents(items)
