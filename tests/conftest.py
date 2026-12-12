import json
import re
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures"
ROUTES = {  # url substring -> fixture file
    "alerts/active": "nws_alerts.json",
    "/points/": "nws_points.json",
    "WFIGS": "wfigs.json",
    "FEMA_NSS": "fema_nss.json",
    "zippopotam": "zippopotam_90012.json",
}


def redact(url: str) -> str:
    """Drop api keys from a URL before it can reach an error message, a repr or a log."""
    return re.sub(r"(?i)((?:api)?key|token)=[^&]*", r"\1=***", url)


def fixture_for(url: str) -> dict:
    for key, name in ROUTES.items():
        if key in url:
            return json.loads((FIX / name).read_text())
    raise RuntimeError(f"test made an unexpected network call: {redact(url)}")


@pytest.fixture(autouse=True)
def no_tavily(monkeypatch):
    """Every test: Tavily MCP calls fail unless the test swaps in its own fake, so no test can spend credits."""
    import backend.tavily

    def call(tool, args, ttl=900):
        raise RuntimeError(f"test tried a real Tavily call: {tool}")

    monkeypatch.setattr(backend.tavily, "call", call)
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)  # TomTom quota too, and its key rides in the URL; roads tests set a fake one


@pytest.fixture
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPS_DISABLE_POLLERS", "1")
    return tmp_path


@pytest.fixture
def fake_fetch(monkeypatch):
    """Serve fixtures by URL substring; records every URL asked for."""
    import backend.fetch
    import backend.pollers

    monkeypatch.setattr(backend.pollers, "_zones", {})  # zone cache is process-wide; start each test empty
    calls: list[str] = []

    def fetch_json(url):
        calls.append(redact(url))
        return fixture_for(url)

    def fetch_many(urls):
        return {u: fetch_json(u) for u in urls}

    monkeypatch.setattr(backend.fetch, "fetch_json", fetch_json)
    monkeypatch.setattr(backend.fetch, "fetch_many", fetch_many)
    return calls


@pytest.fixture
def client(tmp_data, fake_fetch):
    from fastapi.testclient import TestClient

    from backend.app import app

    with TestClient(app) as c:
        yield c
