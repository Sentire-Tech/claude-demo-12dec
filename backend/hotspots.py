"""NASA FIRMS satellite fire detections (VIIRS NOAA-20, last 24 h, US), for the heat map layer."""

import csv
import io
import time

from backend import fetch, geo

FIRMS_URL = ("https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/"
             "J1_VIIRS_C2_USA_contiguous_and_Hawaii_24h.csv")
TTL = 15 * 60  # NASA refreshes the file a few times an hour; one download serves every request meanwhile

_cache = {"at": 0.0, "rows": []}


def _all() -> list[dict]:
    if time.time() - _cache["at"] > TTL:
        rows = []
        for r in csv.DictReader(io.StringIO(fetch.fetch_text(FIRMS_URL))):
            try:
                rows.append({"lat": float(r["latitude"]), "lon": float(r["longitude"]), "frp": float(r["frp"] or 0),
                             "confidence": r["confidence"], "time": f"{r['acq_date']}T{r['acq_time'][:2]}:{r['acq_time'][2:]}:00Z"})
            except (KeyError, ValueError):
                continue  # skip a malformed line rather than lose the whole layer
        _cache.update(at=time.time(), rows=rows)
    return _cache["rows"]


def near(lat: float, lon: float, radius_mi: float) -> list[dict]:
    xmin, ymin, xmax, ymax = geo.envelope(lat, lon, radius_mi)
    return [r for r in _all() if xmin <= r["lon"] <= xmax and ymin <= r["lat"] <= ymax
            and geo.haversine_mi(lat, lon, r["lat"], r["lon"]) <= radius_mi]
