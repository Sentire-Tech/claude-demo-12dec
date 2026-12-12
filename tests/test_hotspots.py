from backend import fetch, hotspots

CSV = """latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,confidence,version,bright_ti5,frp,daynight
38.05,-104.99,330,0.5,0.5,2026-12-12,0841,N20,nominal,2.0NRT,280,12.4,N
44.35,-120.49,330,0.5,0.5,2026-12-12,0912,N20,high,2.0NRT,280,,D
bad,row
"""


def test_hotspots_near_filters_by_radius_and_skips_bad_rows(client, monkeypatch):
    monkeypatch.setattr(fetch, "fetch_text", lambda url: CSV)
    monkeypatch.setattr(hotspots, "_cache", {"at": 0.0, "rows": []})
    r = client.get("/api/hotspots", params={"lat": 38.0, "lon": -105.0, "radius_mi": 25})
    assert r.status_code == 200
    assert r.json() == [{"lat": 38.05, "lon": -104.99, "frp": 12.4, "confidence": "nominal", "time": "2026-12-12T08:41:00Z"}]
    assert len(hotspots._all()) == 2  # the malformed line is skipped, a blank frp counts as 0
