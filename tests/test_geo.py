from types import SimpleNamespace as NS

import pytest

from backend.geo import distance_mi, envelope, haversine_mi

SQUARE = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}


def inc(geometry=None, point=None, radius_km=None):
    return NS(geometry=geometry, point=point, radius_km=radius_km)


def test_haversine_la_to_sf():
    assert haversine_mi(34.0522, -118.2437, 37.7749, -122.4194) == pytest.approx(347, abs=5)


def test_point_inside_polygon_is_zero():
    assert distance_mi(inc(geometry=SQUARE), 0.5, 0.5) == 0


def test_outside_polygon_uses_nearest_vertex():
    assert 68 < distance_mi(inc(geometry=SQUARE), 2, 0) < 70  # nearest vertex (0,1) is 1 deg of lat away


def test_point_radius_subtracted_and_floored():
    assert distance_mi(inc(point=[0, 0], radius_km=10), 0, 0.05) == 0  # ~3.5 mi < 6.2 mi radius
    d = distance_mi(inc(point=[0, 0], radius_km=1.609344), 0, 0.1)  # ~6.9 mi minus 1 mi
    assert d == pytest.approx(haversine_mi(0, 0, 0, 0.1) - 1, abs=0.01)


def test_envelope_is_about_5_miles_each_way():
    xmin, ymin, xmax, ymax = envelope(34.0522, -118.2437, 5)
    assert xmin < -118.2437 < xmax and ymin < 34.0522 < ymax
    assert haversine_mi(34.0522, xmin, 34.0522, -118.2437) == pytest.approx(5, abs=0.2)
    assert haversine_mi(ymax, -118.2437, 34.0522, -118.2437) == pytest.approx(5, abs=0.2)


def test_distance_to_linestring_uses_its_vertices():
    line = {"type": "LineString", "coordinates": [[0, 0], [0, 1]]}
    assert distance_mi(inc(geometry=line), 1, 0) == 0  # on a vertex
    assert distance_mi(inc(geometry=line), 1, 0.1) == pytest.approx(haversine_mi(1, 0, 1, 0.1))
    multi = {"type": "MultiLineString", "coordinates": [[[5, 5], [5, 6]], [[0, 0], [0, 1]]]}
    assert distance_mi(inc(geometry=multi), 0, 0) == 0
