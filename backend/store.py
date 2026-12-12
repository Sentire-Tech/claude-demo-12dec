"""JSON file store: data/incidents.json and data/locations.json."""

import json
import os
from pathlib import Path

from backend.models import Incident, Location


def _path(name: str) -> Path:
    d = Path(os.environ.get("OPS_DATA_DIR", "data"))  # read at call time so tests can point elsewhere
    d.mkdir(parents=True, exist_ok=True)
    return d / name


def _read(name: str) -> list[dict]:
    p = _path(name)
    return json.loads(p.read_text()) if p.exists() and p.read_text().strip() else []


def _write(name: str, rows: list) -> None:
    p = _path(name)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps([r.model_dump(mode="json") for r in rows], indent=2))
    tmp.replace(p)  # atomic swap so a crash never leaves half a file


def load_incidents() -> list[Incident]:
    return [Incident(**r) for r in _read("incidents.json")]


def upsert_incidents(items: list[Incident]) -> int:
    # shortcut: read-modify-write with no lock, fine for one process; add a lock if writers multiply
    by_id = {i.id: i for i in load_incidents()}
    by_id.update({i.id: i for i in items})
    _write("incidents.json", list(by_id.values()))
    return len(items)


def load_locations() -> list[Location]:
    return [Location(**r) for r in _read("locations.json")]


def add_location(loc: Location) -> Location:
    _write("locations.json", load_locations() + [loc])
    return loc
