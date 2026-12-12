from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from backend import store
from backend.models import Incident, Location, LocationIn

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)


def make(id="x1", **kw):
    return Incident(**{"id": id, "type": "fire_smoke", "title": "t", "source_url": "https://e.x", "updated_at": NOW, **kw})


def test_incident_defaults_and_bad_type():
    i = make()
    assert i.status == "active" and i.radius_approx is False and i.geometry is None
    with pytest.raises(ValidationError):
        make(type="earthquake")


@pytest.mark.parametrize("body", [{}, {"lat": 34.0}, {"lat": 34.0, "lon": -118.0, "zip": "90012"}])
def test_location_in_rejects_bad_bodies(body):
    with pytest.raises(ValidationError):
        LocationIn(**body)


@pytest.mark.parametrize("body", [{"zip": "90012"}, {"lat": 34.0, "lon": -118.0}])
def test_location_in_accepts_point_or_zip(body):
    LocationIn(**body)


def test_store_round_trip_and_upsert_by_id(tmp_data):
    assert store.load_incidents() == []
    store.upsert_incidents([make("a", title="old"), make("b")])
    store.upsert_incidents([make("a", title="new", status="contained")])
    got = {i.id: i for i in store.load_incidents()}
    assert set(got) == {"a", "b"}
    assert got["a"].title == "new" and got["a"].status == "contained"
    assert got["a"].updated_at == NOW
    assert (tmp_data / "incidents.json").exists()


def test_locations_append(tmp_data):
    a = store.add_location(Location(lat=34.06, lon=-118.24, zip="90012"))
    store.add_location(Location(lat=1, lon=2))
    locs = store.load_locations()
    assert [l.id for l in locs][0] == a.id and len(locs) == 2 and locs[0].radius_mi == 5
