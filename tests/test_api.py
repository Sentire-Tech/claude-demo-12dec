LAT, LON = 34.0522, -118.2437
DEG_PER_MI = 1 / 69.0


def incident(id, miles_north, status="active"):
    return {"id": id, "type": "road_closure", "title": id, "status": status, "point": [LON, LAT + miles_north * DEG_PER_MI],
            "source_url": "https://example.com/" + id, "updated_at": "2026-12-12T18:00:00Z"}


def near(client, **params):
    r = client.get("/api/incidents", params={"lat": LAT, "lon": LON, **params})
    assert r.status_code == 200
    return r.json()


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_docs_and_openapi(client):
    assert client.get("/api/docs").status_code == 200
    paths = set(client.get("/api/openapi.json").json()["paths"])
    assert {"/api/health", "/api/locations", "/api/incidents", "/api/poll", "/api/stream", "/api/sources/check"} <= paths


def test_location_from_zip(client):
    r = client.post("/api/locations", json={"zip": "90012"})
    assert r.status_code == 201
    assert (r.json()["city"], r.json()["state"]) == ("Los Angeles", "CA")
    assert [l["zip"] for l in client.get("/api/locations").json()] == ["90012"]


def test_422_cases(client):
    assert client.post("/api/locations", json={}).status_code == 422
    assert client.get("/api/incidents").status_code == 422


def test_radius_filter_and_cleared_hidden(client):
    body = [incident("in", 1), incident("out", 20), incident("gone", 0.5, status="cleared")]
    assert client.post("/api/incidents", json=body).json() == {"upserted": 3}
    res = near(client)
    assert res["radius_mi"] == 5.0 and res["center"] == {"lat": LAT, "lon": LON}
    assert [i["id"] for i in res["incidents"]] == ["in"]
    assert 0.9 < res["incidents"][0]["distance_mi"] < 1.1


def test_nearest_first_and_custom_radius(client):
    client.post("/api/incidents", json=[incident("far", 3), incident("close", 1), incident("out", 20)])
    assert [i["id"] for i in near(client)["incidents"]] == ["close", "far"]
    assert [i["id"] for i in near(client, radius_mi=25)["incidents"]] == ["close", "far", "out"]


def test_upsert_same_id_keeps_one(client):
    client.post("/api/incidents", json=incident("dup", 1))
    client.post("/api/incidents", json={**incident("dup", 1), "title": "updated"})
    got = near(client)["incidents"]
    assert [(i["id"], i["title"]) for i in got] == [("dup", "updated")]


def test_poll_then_incidents(client):
    client.post("/api/locations", json={"zip": "90012"})
    assert client.post("/api/poll").json()["incidents"] > 0
    assert near(client)["incidents"]  # NWS alerts with no geometry sit on the location itself


def test_web_root_served_and_api_not_shadowed(client):
    r = client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "Ops Map" in r.text
    assert client.get("/api/health").json() == {"status": "ok"}


SPC = {"type": "FeatureCollection", "features": [{
    "type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[-97, 35], [-95, 35], [-95, 37], [-97, 35]]]},
    "properties": {"DN": 4, "LABEL": "SLGT", "LABEL2": "Slight Risk", "stroke": "#DDAA00", "fill": "#FFE066",
                   "VALID": "202612121630", "VALID_ISO": "2026-12-12T16:30:00+00:00", "EXPIRE_ISO": "2026-12-13T12:00:00+00:00"}}]}


def test_outlook_trims_properties(client, monkeypatch):
    import backend.app
    from backend import fetch

    asked = []
    monkeypatch.setattr(backend.app, "_outlook", {})
    monkeypatch.setattr(fetch, "fetch_json", lambda u: asked.append(u) or SPC)
    r = client.get("/api/outlook", params={"day": 2})
    assert r.status_code == 200 and "day2otlk" in asked[0]
    (f,) = r.json()["features"]
    assert f["geometry"]["type"] == "Polygon"
    assert f["properties"] == {"label": "SLGT", "label2": "Slight Risk", "stroke": "#DDAA00", "fill": "#FFE066",
                               "valid": "2026-12-12T16:30:00+00:00", "expire": "2026-12-13T12:00:00+00:00"}


def test_outlook_day_out_of_range(client):
    assert client.get("/api/outlook", params={"day": 4}).status_code == 422
