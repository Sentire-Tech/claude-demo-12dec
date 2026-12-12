# Ops Map: what affects you right now

A live US hazard map for residents. Enter a ZIP or share your location and see storms, wildfires and smoke, power outages, road closures and open shelters around you, with the latest local news and a chat that answers in plain language. Built for the Claude Community x Tavily Build Day (track: Ready for Anything).

**Tavily is the web layer:** local news per hazard, outage pages, chat answers and the scout agent all go through the Tavily MCP. **Claude** answers questions, moves and filters the map, and pins places it finds on the web.

![Houston: county outages, road closures and live radar](docs/screenshots/houston-outages-roads-radar.jpg)

## Install

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/).

1. `git clone https://github.com/Sentire-Tech/claude-demo-12dec.git && cd claude-demo-12dec`
2. `uv sync`
3. `cp .env.example .env` and fill in `TAVILY_API_KEY`, `ANTHROPIC_API_KEY`, and optionally `TOMTOM_API_KEY` (free, for road closures).
4. `uv run uvicorn backend.app:app --port 8765`
5. Open http://localhost:8765 (API docs: http://localhost:8765/api/docs)

Tests: `uv run pytest` (offline, 72 tests). `uv run pytest -m live` hits the real feeds.

## What to expect

- **First load** asks for your location; decline and type a ZIP instead. Official feeds take 10 to 20 seconds on a new area.
- **Tabs** (All, Storms, Fires, Outages, Roads, Shelters) focus the list and the map on one hazard and load its latest local news through Tavily.
- **Map:** satellite imagery, NWS radar, SPC severe-storm outlook, NASA FIRMS fire heat, icon markers. Drag the radius slider, or draw your own area (polygon, rectangle, circle). Tap any marker or the heat to call, see the source, or ask about it.
- **Chat:** type or tap the mic. Ask "Are roads closed near me?" or "List shelters around Pueblo" and the map moves, filters and pins what the answer mentions, with web sources.
- **Quiet places show little.** Try Houston (`?lat=29.76&lon=-95.37&r=60`) or central Oregon (`?lat=44.35&lon=-120.49&r=60`).

![Central Oregon: fire perimeters, satellite heat and a county outage](docs/screenshots/oregon-fires-outage.jpg)

![Tap a marker: who to call and questions to ask](docs/screenshots/fire-popover.jpg)

## Use it from Claude (MCP)

- **Claude Code plugin:** `claude --plugin-dir ./ops-map-plugin`, then `/mcp` to sign in to Tavily, and ask "What's happening near 80910?". See [ops-map-plugin/README.md](ops-map-plugin/README.md).
- **Claude Desktop:** add `ops-map-plugin/server.py` as a local server in Settings → Developer → Edit Config (command: `uv`, args: `run --quiet --script <path>/ops-map-plugin/server.py`). Add Tavily under Settings → Connectors.

The backend must be running for either.

## Data sources

| Hazard | Source |
| --- | --- |
| Storms, heat | NWS alerts with zone outlines, NWS radar, SPC convective outlook |
| Wildfire, smoke | WFIGS fire perimeters, NASA FIRMS VIIRS detections |
| Power outages | PowerOutage.us county and state pages, read with Tavily extract |
| Road closures | TomTom Traffic Incidents, USDOT WZDx work-zone feeds |
| Shelters | FEMA National Shelter System (open shelters) |
| Local news, chat grounding | Tavily search and extract via MCP |

## Limits

- An MVP: one JSON file store, no accounts, US only.
- PowerOutage.us pages are read for a demo; check their terms (they sell an API) before production. Its state page lists only the top counties.
- TomTom's free tier is small, so roads and outages are checked only for the area being viewed.

Built on the [Tavily hackathon starter](docs/STARTER-README.md). Project notes for coding agents: [CLAUDE.md](CLAUDE.md), [AGENT.md](AGENT.md).
