"""Distance math. Points are [lon, lat] like GeoJSON."""

import math

KM_TO_MI = 0.621371


def haversine_mi(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(a))


def _polygons(geometry) -> list[list]:
    """List of polygons, each a list of rings."""
    if not geometry:
        return []
    if geometry.get("type") == "Polygon":
        return [geometry["coordinates"]]
    if geometry.get("type") == "MultiPolygon":
        return geometry["coordinates"]
    if geometry.get("type") == "GeometryCollection":  # some NWS county zones (e.g. Harris TX) come this way
        return [p for g in geometry.get("geometries", []) for p in _polygons(g)]
    return []


def _inside(rings, lat, lon) -> bool:
    # even-odd ray casting over all rings, so holes count as outside
    inside = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                inside = not inside
    return inside


def distance_mi(incident, lat, lon) -> float:
    polys = _polygons(incident.geometry)
    if any(_inside(rings, lat, lon) for rings in polys):
        return 0.0
    best = math.inf
    if incident.point:
        d = haversine_mi(lat, lon, incident.point[1], incident.point[0])
        best = max(0.0, d - (incident.radius_km or 0) * KM_TO_MI)
    g = incident.geometry or {}
    lines = {"LineString": [g.get("coordinates")], "MultiLineString": g.get("coordinates")}.get(g.get("type"), [])
    for ring in [r for rings in polys for r in rings] + (lines or []):
        for x, y, *_ in ring:
            best = min(best, haversine_mi(lat, lon, y, x))
    return best


def envelope(lat, lon, miles):
    dlat = miles / 69.0
    dlon = miles / (69.0 * max(math.cos(math.radians(lat)), 0.01))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


if __name__ == "__main__":
    from types import SimpleNamespace as NS

    sq = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}
    assert distance_mi(NS(geometry=sq, point=None, radius_km=None), 0.5, 0.5) == 0
    assert 68 < distance_mi(NS(geometry=sq, point=None, radius_km=None), 2, 0) < 70
    assert distance_mi(NS(geometry=None, point=[0, 0], radius_km=10), 0, 0.05) == 0
    line = {"type": "LineString", "coordinates": [[0, 0], [0, 1]]}
    assert distance_mi(NS(geometry=line, point=None, radius_km=None), 1, 0) == 0
    gc = {"type": "GeometryCollection", "geometries": [sq]}
    assert distance_mi(NS(geometry=gc, point=None, radius_km=None), 0.5, 0.5) == 0
    print("geo ok")
