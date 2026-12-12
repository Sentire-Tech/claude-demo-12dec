import pytest
from fastapi.testclient import TestClient


@pytest.mark.live
def test_sources_check_all_ok(tmp_data):
    from backend.app import app

    with TestClient(app) as c:
        r = c.get("/api/sources/check", params={"lat": 44.3487, "lon": -120.4899})
    assert r.status_code == 200
    bad = [s for s in r.json() if not s["ok"]]
    assert not bad, bad
