# ops-map plugin

Gives any Claude Code session the Emergency Ops Map: one local MCP server (`ops-map`) over the backend's HTTP API, plus the Tavily MCP, a `scout` agent and an `ops-map` skill.

## Prerequisites

- `uv` on your PATH. The server declares its own deps (`mcp==2.3.0`, `httpx`) inline, so `uv run --script` installs them.
- The backend running. From the repo root: `uv run uvicorn backend.app:app --port 8765`. To use another address, set `OPS_API` (default `http://localhost:8765/api`) before starting Claude.
- Tavily sign-in. The plugin's `tavily` server uses the same OAuth flow as the repo's `.mcp.json` (no API key). On first use, run `/mcp`, pick `plugin:ops-map:tavily` and authenticate.

## Install

For one session:

```bash
claude --plugin-dir ./ops-map-plugin
```

Run `/reload-plugins` after you edit it. To check the manifest: `claude plugin validate ./ops-map-plugin`.

## Use

- Ask in plain words: "What's happening near 80910?" or "Any outages or road closures near 38.844, -104.7657?". The `ops-map` skill picks the tools.
- Run the skill directly: `/ops-map:ops-map what's going on near 80910`.
- Sweep the watched locations: `@agent-ops-map:scout` (or "run the scout").

Tools (shown as `mcp__plugin_ops-map_ops-map__<tool>`): `where`, `incidents`, `local_news`, `fire_heat`, `storm_outlook`, `ask`, `map_link`.

Run the server on its own: `uv run --script ops-map-plugin/server.py` (stdio).
