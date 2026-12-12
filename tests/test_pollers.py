import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend import fetch, pollers, store
from backend.models import Incident, Location

LA = Location(lat=34.0522, lon=-118.2437)
TYPES = {"storm_heat", "fire_smoke", "outage", "road_closure", "help"}


def test_poll_location_parses_all_feeds(tmp_data, fake_fetch):
    got = pollers.poll_location(LA)
    assert {i.id.split(":")[0] for i in got} == {"nws", "wfigs", "fema"}
    assert len(got) == 3 + 2 + 2  # fixture feature counts
    for i in got:
        assert i.type in TYPES
        assert i.source_url.startswith("https://")
    assert all(i.source_url == pollers.WFIGS_PAGE for i in got if i.id.startswith("wfigs:"))
    assert all(i.type == "help" and i.point for i in got if i.id.startswith("fema:"))


def test_nws_null_geometry_gets_approx_point_radius(tmp_data, fake_fetch):
    nws = [i for i in pollers.poll_location(LA) if i.id.startswith("nws:")]
    bare = [i for i in nws if i.geometry is None]
    shaped = [i for i in nws if i.geometry is not None]
    assert bare and shaped
    for i in bare:
        assert i.point == [LA.lon, LA.lat]
        assert i.radius_km == pytest.approx(8.05) and i.radius_approx
    assert all(i.point is None and not i.radius_approx for i in shaped)


def test_include_slow_false_fetches_nws_only(tmp_data, fake_fetch):
    pollers.poll_location(LA, include_slow=False)
    assert len(fake_fetch) == 1 and "api.weather.gov/alerts/active" in fake_fetch[0]


def test_poll_all_saves_incidents(tmp_data, fake_fetch):
    store.add_location(LA)
    assert pollers.poll_all() == 7
    assert len(store.load_incidents()) == 7


def _old_alert():
    return Incident(id="nws:old", type="storm_heat", title="gone", point=[LA.lon, LA.lat], radius_km=8.05,
                    source_url="https://api.weather.gov/alerts/old",
                    updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc))


def test_alert_missing_from_feed_is_cleared(tmp_data, monkeypatch):
    store.upsert_incidents([_old_alert()])
    monkeypatch.setattr(fetch, "fetch_many", lambda urls: {u: {"type": "FeatureCollection", "features": []} for u in urls})
    got = {i.id: i for i in pollers.poll_location(LA)}
    assert got["nws:old"].status == "cleared"


def test_alert_untouched_when_fetch_fails(tmp_data, monkeypatch):
    store.upsert_incidents([_old_alert()])
    monkeypatch.setattr(fetch, "fetch_many", lambda urls: {})
    assert pollers.poll_location(LA) == []
    store.upsert_incidents(pollers.poll_location(LA))
    assert store.load_incidents()[0].status == "active"


ZONE_FIX = Path(__file__).parent / "fixtures" / "nws_zone_CAZ368.json"


def _one_zone_alert():
    data = json.loads((Path(__file__).parent / "fixtures" / "nws_alerts.json").read_text())
    alert = data["features"][1]  # null geometry, one affectedZones URL
    assert alert["geometry"] is None and len(alert["properties"]["affectedZones"]) == 1
    return {"type": "FeatureCollection", "features": [alert]}


def test_null_geometry_alert_gets_zone_multipolygon(tmp_data, fake_fetch, monkeypatch):
    serve = fetch.fetch_json  # fake_fetch's version
    monkeypatch.setattr(fetch, "fetch_json", lambda u: json.loads(ZONE_FIX.read_text()) if "/zones/" in u else serve(u))
    (i,) = pollers.parse_nws(_one_zone_alert(), LA)
    assert i.geometry["type"] == "MultiPolygon" and i.geometry["coordinates"]
    assert i.point is None and i.radius_km is None and i.radius_approx is False
    from backend.geo import distance_mi
    assert distance_mi(i, 34.0522, -118.2437) == 0  # CAZ368 covers downtown LA


def test_zone_fetch_failure_falls_back_to_point_radius(tmp_data, fake_fetch):
    (i,) = pollers.parse_nws(_one_zone_alert(), LA)  # fake_fetch raises on /zones/ urls
    assert i.geometry is None and i.point == [LA.lon, LA.lat]
    assert i.radius_km == pytest.approx(8.05) and i.radius_approx


def test_fast_poll_uses_zone_cache_only(tmp_data, fake_fetch):
    (i,) = pollers.parse_nws(_one_zone_alert(), LA, fetch_zones=False)
    assert i.radius_approx and not [u for u in fake_fetch if "/zones/" in u]
