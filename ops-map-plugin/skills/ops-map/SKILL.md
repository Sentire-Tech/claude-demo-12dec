---
description: Answer "what's happening near X" for any US place - power outages, road closures, shelters and local help, storms and severe weather, wildfires and smoke - from the live Emergency Ops Map plus Tavily web search. Use when someone asks about hazards, emergencies or safety near a location.
---

# Ops Map

1. **Place.** Need lat/lon. If the user gave a ZIP, call `where(zip=...)` (it also starts watching it). If they gave only a town name, ask for a ZIP, or use coordinates you are sure of.
2. **Ops Map tools first:**
   - `incidents(lat, lon, radius_mi)` — alerts, wildfires, open FEMA shelters, outages, closures, news. `refresh=True` if the data may be stale.
   - `local_news(lat, lon, type)` — Tavily-found local news.
   - `fire_heat(lat, lon)` — satellite heat; heat is not a confirmed fire.
   - `storm_outlook(day, lat, lon)` — SPC severe-storm risk at the point.
   - `ask(question, lat, lon)` — grounded answer for open questions ("where can I stay?").
   - `map_link(lat, lon, radius_mi)` — give the user the map.
3. **Tavily for gaps** (`tavily_search`, then `tavily_extract` to confirm) — e.g. a utility's outage page, a city detour notice, a shelter's hours.
4. **Answer:** nearest and most urgent first, with distance, and a source link for every fact. Say what you could not confirm. Never invent places, numbers or times.
5. **Always** end with: call **911** if anyone is in danger; **211** for local help (shelter, food, power-loss support); 511 for roads.

If a tool says the backend is not running, tell the user to start it: `uv run uvicorn backend.app:app --port 8765` in the repo.
