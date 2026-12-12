@AGENTS.md
@AGENT.md

# Project: Emergency Ops Map (Build Day track 3, Ready for Anything)

A resident enters their ZIP on a US map and sees every active hazard near them: where it is, how far it reaches, the latest update, and where to get help. Plan doc: https://claude.ai/artifact/VBUJLwNMReKyyBqgVGiiLC

## MVP

- Any US location: the browser's geolocation, falling back to a ZIP. Default radius 5 miles around that point. No fixed demo state.
- Five hazard types: storms and heat, wildfire and smoke, outages, road closures, where to get help.
- Out of MVP: SMS or push alerts, user reports, translations, HMS smoke plumes.
- Plan doc is shared with Deep: edit it only with targeted find/replace, read changes since your last rev first, never overwrite whole sections.

## Sources (checked live 2026-12-12)

| Hazard | Source | Notes |
|---|---|---|
| Storms, heat, air quality | `https://api.weather.gov/alerts/active?point=<lat>,<lon>` | Send a `User-Agent`. Many alerts have no polygon: fetch `affectedZones` shapes. |
| Wildfire | WFIGS current perimeters, `services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/WFIGS_Interagency_Perimeters_Current/FeatureServer/0/query` | `f=geojson`, filter by a 5-mile envelope around the point |
| Where to get help | FEMA shelters, `gis.fema.gov/arcgis/rest/services/NSS/FEMA_NSS/FeatureServer` | Open shelters as points |
| Outages | Tavily search + extract | No free national feed |
| Road closures | Tavily | DOT / 511 feeds differ by state; Tavily only in MVP |

## Tavily

All web searches use the Tavily MCP tools (`tavily_search`, then `tavily_extract` when needed), in Claude Code now and through the Claude API MCP connector later. No `tvly` CLI or `tavily-python` for searches.

## Architecture

Pollers (NWS 2 min; fires, shelters 15 min) and the scout agent (`AGENT.md`, 15 to 30 min) write Incidents to `data/incidents.json`. FastAPI serves `/incidents?zip=` and pushes changes over SSE. `web/index.html` draws a d3 US map (us-atlas, Albers USA) with polygons, radius circles, shelter pins and a 5-mile ring around the resident, plus a "what affects me" panel (incidents in the ring, nearest first). Watched points live in `data/locations.json`.

## Build order (finish each before the next)

1. `check_sources.py`: call every feed, print status, count, one sample.
2. View on saved fixtures in `data/fixtures/`.
3. Pollers, merge, SSE.
4. Scout agent in Claude Code with Tavily MCP; then move it to the Claude API.
5. Demo walk-through from one location with a live hazard.

## Conventions

- Python with `uv`; FastAPI; no database, one JSON file.
- Frontend: one `index.html`, d3 v7 + topojson from cdnjs or jsdelivr, pinned versions.
- One colour per hazard type, with a legend; severity by outline weight, never colour alone.
- Every update shown to a resident carries its source link and "updated X min ago".

## Backend

- Run: `uv run uvicorn backend.app:app --port 8000` (add `OPS_DISABLE_POLLERS=1` to skip the background pollers).
- Docs: http://localhost:8000/api/docs (spec at `/api/openapi.json`; regenerate `backend/openapi.json` with `uv run python -m backend.export_openapi`).
- Data: `data/incidents.json`, `data/locations.json` (override the folder with `OPS_DATA_DIR`).
- Tests: `uv run pytest` (offline only: `uv run pytest -q -m "not live"`).
