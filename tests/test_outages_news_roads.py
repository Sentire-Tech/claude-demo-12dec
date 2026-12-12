import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from backend import fetch, news, outages, pollers, roads, tavily
from backend.models import Location

FIX = Path(__file__).parent / "fixtures"
LA = Location(lat=34.0522, lon=-118.2437)
PAGE = "https://poweroutage.us/area/county/229"
SAMPLE = ("updated 17m ago\nCustomers Out 36\nCustomers Tracked 1,671\nOutages by Utility\n"
          "Rio Grande Electric Coop Updated 17m ago 36 Customers Out 595 Customers Tracked 6.05% Outage Percent")


@pytest.fixture
def fake_tavily(monkeypatch):
    """Answers tavily.call from .search / .extract dicts and records (tool, args)."""
    fake = type("T", (), {})()
    fake.calls, fake.search, fake.extract = [], {"results": []}, {"results": []}

    def call(tool, args, ttl=900):
        fake.calls.append((tool, args))
        return fake.search if tool == "tavily_search" else fake.extract

    monkeypatch.setattr(tavily, "call", call)
    return fake


@pytest.fixture
def county(monkeypatch, fake_fetch):
    """fake_fetch plus the LA county zone (nws_points.json points at CAC037); empty module caches."""
    monkeypatch.setattr(outages, "_county", {})
    monkeypatch.setattr(outages, "_page", {})
    serve = fetch.fetch_many
    zone = json.loads((FIX / "nws_county_CAC037.json").read_text())
    monkeypatch.setattr(fetch, "fetch_many", lambda urls: {u: zone if "/zones/county/" in u else serve([u])[u] for u in urls})


def test_outage_parsed_into_county_incident(tmp_data, county, fake_tavily):
    fake_tavily.search = {"results": [{"url": PAGE, "title": "Los Angeles County, California Power Outages"}]}
    fake_tavily.extract = {"results": [{"url": PAGE, "raw_content": SAMPLE}]}
    (i,) = outages.outage_incidents(LA)
    assert i.type == "outage" and i.id == "outage:229" and i.source_url == PAGE
    assert i.title == "36 customers without power in Los Angeles County, CA"
    assert "Rio Grande Electric Coop: 36 out" in i.summary and "17m ago" in i.summary
    assert i.geometry["type"] == "MultiPolygon" and i.geometry["coordinates"]
    from backend.geo import distance_mi
    assert distance_mi(i, LA.lat, LA.lon) == 0  # downtown LA is inside the county shape


def test_zero_customers_out_is_no_incident(tmp_data, county, fake_tavily):
    fake_tavily.search = {"results": [{"url": PAGE, "title": "Los Angeles County, California Power Outages"}]}
    fake_tavily.extract = {"results": [{"url": PAGE, "raw_content": SAMPLE.replace("Customers Out 36\n", "Customers Out 0\n")}]}
    assert outages.outage_incidents(LA) == []


def test_outages_only_on_demand(tmp_data, county, fake_tavily):
    pollers.poll_location(LA)  # background-style poll
    assert fake_tavily.calls == []


def test_news_items_and_cache(client, fake_tavily, monkeypatch):
    monkeypatch.setattr(news, "_cache", {})
    monkeypatch.setattr(outages, "_county", {})
    fake_tavily.search = {"results": [
        {"title": "Crash closes US 101 in Los Angeles, CA", "url": "https://news.example/a",
         "content": "x" * 500, "published_date": "Sat, 12 Dec 2026 17:05:00 GMT"},
        {"title": "Record flooding in Burke County, NC", "url": "https://news.example/b", "content": "elsewhere"},  # not local: dropped
    ]}
    params = {"lat": 34.0522, "lon": -118.2437, "type": "road_closure"}
    r = client.get("/api/news", params=params)
    assert r.status_code == 200
    body = r.json()
    assert body["place"] == "Los Angeles, CA"  # from the NWS points fixture
    (item,) = body["items"]
    assert item == {"title": "Crash closes US 101 in Los Angeles, CA", "url": "https://news.example/a", "snippet": "x" * 300,
                    "published": "Sat, 12 Dec 2026 17:05:00 GMT"}
    (tool, args), = fake_tavily.calls
    assert tool == "tavily_search" and args["topic"] == "news" and "road closures" in args["query"]
    assert client.get("/api/news", params=params).json() == body
    assert len(fake_tavily.calls) == 1  # second call served from cache


def test_news_tavily_failure_is_502(client, monkeypatch):
    monkeypatch.setattr(news, "_cache", {})  # no_tavily makes every call raise
    assert client.get("/api/news", params={"lat": 1, "lon": 2}).status_code == 502


HARRIS = ("Right now, 1,465 homes and businesses are without power in Harris County, Texas. That's 0.06% of the "
          "2,398,843 customers we track in the county. Last updated: 9m ago.\nWe track 4 utilities in Harris County. "
          "CenterPoint Energy has the most customers out with 1,465 power outages.")
STATE_PAGE = ("Outages by County Outages by Utility\n   Harris County 774\n   Denton County 512\n   Quiet County 0\nView All\n"
              "Outages by County\nHarris County Updated 9m ago 774 Customers Out 2,398,843 Customers Tracked 0.03% Outage Percent"
              "### CenterPoint Energy Updated 11m ago 878 Customers Out 3,458,993 Customers Tracked 0.03% Outage Percent")


def test_county_page_sentence_form():
    d = outages.parse(HARRIS)
    assert (d["customers_out"], d["tracked"], d["percent"], d["updated"]) == (1465, 2398843, 0.06, "9m ago")
    assert d["utilities"] == [{"name": "CenterPoint Energy", "out": 1465}]


def test_state_page_list_and_detailed_forms():
    assert outages.parse_state(STATE_PAGE) == {
        "Harris County": {"out": 774, "tracked": 2398843, "percent": 0.03, "updated": "9m ago"},  # detailed block wins
        "Denton County": {"out": 512},  # list form only; utilities and 0-out counties dropped
    }


CA_PAGE = "https://poweroutage.us/area/state/california"
CA_STATE = "Outages by County\n   Los Angeles County 900\n   Orange County 50\n   Fresno County 70\nView All\n"


@pytest.fixture
def state_feeds(county, monkeypatch, fake_tavily):
    """County fixture plus the CA county zone list and Orange County's shape; Tavily extract answers per page."""
    monkeypatch.setattr(outages, "_zone_ids", {})
    zones = {"features": [{"properties": {"name": n, "id": i}}
                          for n, i in (("Los Angeles", "CAC037"), ("Orange", "CAC059"), ("Fresno", "CAC019"))]}
    orange = json.loads((FIX / "nws_county_CAC059.json").read_text())
    serve = fetch.fetch_json

    def fetch_json(u):
        if "zones?type=county&area=CA" in u:
            return zones
        if u.endswith("/zones/county/CAC059"):
            return orange
        return serve(u)  # Fresno's shape is never served: out of radius or not, it must not break the poll

    monkeypatch.setattr(fetch, "fetch_json", fetch_json)
    fake_tavily.search = {"results": [{"url": PAGE, "title": "Los Angeles County, California Power Outages"}]}
    pages = {PAGE: SAMPLE, CA_PAGE: CA_STATE}
    def call(tool, args, ttl=900):
        fake_tavily.calls.append((tool, args))
        if tool == "tavily_search":
            return fake_tavily.search
        return {"results": [{"url": u, "raw_content": pages[u]} for u in args["urls"]]}
    monkeypatch.setattr(tavily, "call", call)
    return pages


def test_state_counties_added_and_centre_county_deduped(tmp_data, state_feeds):
    got = {i.id: i for i in outages.outage_incidents(Location(lat=LA.lat, lon=LA.lon, radius_mi=40))}
    assert set(got) == {"outage:229", "outage:CA:orange"}  # LA comes from its own page, not the state list
    assert got["outage:CA:orange"].title == "50 customers without power in Orange County, CA"
    assert got["outage:CA:orange"].geometry["type"] == "MultiPolygon"
    assert got["outage:CA:orange"].source_url == CA_PAGE


def test_state_page_supplies_centre_county_when_its_page_is_quiet(tmp_data, state_feeds):
    state_feeds[PAGE] = SAMPLE.replace("Customers Out 36\n", "Customers Out 0\n")
    got = {i.id for i in outages.outage_incidents(Location(lat=LA.lat, lon=LA.lon, radius_mi=5))}
    assert got == {"outage:CA:los-angeles"}  # Orange is beyond 5 mi


# --- roads ---

def tt(id, icon, coords=((-118.25, 34.05), (-118.24, 34.06))):
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(c) for c in coords]},
            "properties": {"id": id, "iconCategory": icon, "roadNumbers": ["I-5"], "from": "A St", "to": "B St",
                           "events": [{"description": "Closed", "code": 401}], "delay": 600, "length": 1609.34,
                           "startTime": "2026-12-12T10:00:00Z"}}


@pytest.fixture
def roads_clean(monkeypatch):
    monkeypatch.setattr(roads, "_cache", {})


def test_tomtom_skipped_without_key(roads_clean, fake_fetch):
    assert roads.tomtom_incidents(LA) == []
    assert fake_fetch == []


def test_tomtom_closures_and_works_kept_jams_skipped(roads_clean, monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", "fake-tomtom-key")
    asked = []
    sample = {"incidents": [tt("c1", 8), tt("w1", 9), tt("j1", 6)]}
    monkeypatch.setattr(fetch, "fetch_json", lambda u: asked.append("api.tomtom.com" in u) or sample)
    got = {i.id: i for i in roads.tomtom_incidents(LA)}
    assert set(got) == {"tomtom:c1", "tomtom:w1"} and asked == [True]
    for i in got.values():
        assert i.type == "road_closure" and i.geometry["type"] == "LineString" and i.point
    assert got["tomtom:c1"].title == "Road closed: I-5 from A St to B St"
    assert got["tomtom:w1"].title.startswith("Road works")
    assert "Delay 10 min." in got["tomtom:c1"].summary


def test_tomtom_error_hides_key(roads_clean, monkeypatch):
    monkeypatch.setenv("TOMTOM_API_KEY", "fake-tomtom-key")
    def boom(u):
        raise RuntimeError(f"failed {u}")
    monkeypatch.setattr(fetch, "fetch_json", boom)
    with pytest.raises(RuntimeError) as e:
        roads.tomtom_incidents(LA)
    assert "fake-tomtom-key" not in str(e.value) and e.value.__cause__ is None


def test_wzdx_closed_event_in_range_only(roads_clean, monkeypatch):
    today = date.today()
    window = {"start_date": f"{today - timedelta(days=1)}T00:00:00Z", "end_date": f"{today + timedelta(days=1)}T00:00:00Z"}
    feed_url = "https://wzdx.example/ca"

    def event(id, coords):
        return {"type": "Feature", "id": id, "geometry": {"type": "LineString", "coordinates": coords},
                "properties": {"core_details": {"road_names": ["SR-110"], "direction": "northbound"},
                               "vehicle_impact": "all-lanes-closed", **window}}

    registry = [{"state": "California", "active": True, "needapikey": False, "url": {"url": feed_url}},
                {"state": "California", "active": True, "needapikey": True, "url": {"url": "https://keyed.example"}},
                {"state": "Texas", "active": True, "needapikey": False, "url": {"url": "https://tx.example"}}]
    feed = {"features": [event("near", [[-118.244, 34.052], [-118.243, 34.053]]),
                         event("far", [[-121.5, 38.5], [-121.49, 38.51]])]}
    served = {roads.REGISTRY: registry, feed_url: feed}
    monkeypatch.setattr(fetch, "fetch_json", lambda u: served[u])
    (i,) = roads.wzdx_incidents(Location(lat=LA.lat, lon=LA.lon, state="CA"))
    assert i.id == "wzdx:near" and i.type == "road_closure" and i.source_url == feed_url
    assert i.title == "Road closed: SR-110 (northbound)"
    assert i.geometry["type"] == "LineString"
