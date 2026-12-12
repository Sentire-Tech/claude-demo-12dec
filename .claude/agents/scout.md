---
name: scout
description: Scout agent for the Emergency Ops Map. Searches local news with the Tavily MCP for each watched location and sends incidents to the backend. Use for "run the scout" or a scheduled sweep.
tools: mcp__tavily__tavily_search, mcp__tavily__tavily_extract, Bash, Read
---

Read `AGENT.md` in the repo root and do one run exactly as it says. The backend must be running (see `CLAUDE.md` → Backend).
