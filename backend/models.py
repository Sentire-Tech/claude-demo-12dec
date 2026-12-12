"""Pydantic models shared by the API, the store and the pollers."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

IncidentType = Literal["storm_heat", "fire_smoke", "outage", "road_closure", "help"]

INCIDENT_EXAMPLE = {
    "id": "nws:https://api.weather.gov/alerts/urn:oid:2.49.0.1.840.0.abc",
    "type": "storm_heat",
    "title": "Red Flag Warning issued December 12 by NWS Los Angeles",
    "status": "active",
    "geometry": None,
    "point": [-118.24, 34.06],
    "radius_km": 8.05,
    "radius_approx": True,
    "summary": "Gusty Santa Ana winds and low humidity. Avoid outdoor burning.",
    "source_url": "https://api.weather.gov/alerts/urn:oid:2.49.0.1.840.0.abc",
    "updated_at": "2026-12-12T18:40:00Z",
}


class Incident(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [INCIDENT_EXAMPLE]})

    id: str = Field(description="Stable id: 'nws:<url>', 'wfigs:<id>', 'fema:<id>' or 'news:<sha1 of url>'. Upsert key.")
    type: IncidentType
    title: str
    status: Literal["active", "contained", "cleared"] = "active"
    geometry: dict | None = Field(None, description="GeoJSON geometry (Polygon/MultiPolygon) if the source has one.")
    point: list[float] | None = Field(None, description="[lon, lat] used when there is no polygon.")
    radius_km: float | None = Field(None, description="Impact radius around `point`.")
    radius_approx: bool = Field(False, description="True when the radius is a type default, not from the source.")
    summary: str = ""
    source_url: str = Field(description="Page the resident can open. No source, no incident.")
    updated_at: datetime


class IncidentOut(Incident):
    distance_mi: float = Field(description="Miles from the query center; 0 when the center is inside the polygon.")


class Location(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{
        "id": "a1b2c3d4", "lat": 34.0614, "lon": -118.2385, "zip": "90012",
        "city": "Los Angeles", "county": None, "state": "CA", "radius_mi": 5.0,
    }]})

    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    lat: float
    lon: float
    zip: str | None = None
    city: str | None = None
    county: str | None = None
    state: str | None = None
    radius_mi: float = 5


class LocationIn(BaseModel):
    """Either {lat, lon} or {zip}, not both."""

    model_config = ConfigDict(json_schema_extra={"examples": [{"zip": "90012"}, {"lat": 34.06, "lon": -118.24}]})

    lat: float | None = None
    lon: float | None = None
    zip: str | None = None
    radius_mi: float = 5

    @model_validator(mode="after")
    def one_of(self):
        has_point = self.lat is not None and self.lon is not None
        if has_point == bool(self.zip) or (not has_point and (self.lat is not None or self.lon is not None)):
            raise ValueError("send either {lat, lon} or {zip}")
        return self
