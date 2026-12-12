# Tests

- Offline suite (fixtures in `tests/fixtures/`, no network): `uv run pytest -m "not live"`
- Live feed check (hits NWS, WFIGS, FEMA, zippopotam): `uv run pytest -m live`
- `conftest.py` fixtures: `tmp_data` (temp OPS_DATA_DIR, pollers off), `fake_fetch` (serves fixtures by URL), `client` (TestClient using both).
- Refresh a fixture by curling the feed URL again and keeping a few features.
