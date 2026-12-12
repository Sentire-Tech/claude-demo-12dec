"""The backend's only route to Tavily: its remote MCP server (project rule: Tavily via MCP only)."""

import json
import os
import time

import anyio
from dotenv import find_dotenv, load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

load_dotenv(find_dotenv())

URL = "https://mcp.tavily.com/mcp/"
_cache: dict[str, tuple[float, dict]] = {}
calls = 0  # real MCP tool calls this process made (cache hits excluded); each one can cost credits


async def _call(tool: str, args: dict) -> dict:
    key = os.environ.get("TAVILY_API_KEY")
    if not key:
        raise RuntimeError("TAVILY_API_KEY is not set")
    async with create_mcp_http_client(headers={"Authorization": f"Bearer {key}"}) as http:
        async with streamable_http_client(URL, http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                res = await session.call_tool(tool, args)
    text = "".join(getattr(c, "text", "") for c in res.content)
    if res.is_error:
        raise RuntimeError(f"{tool} failed: {text[:200]}")
    if res.structured_content is not None:
        return res.structured_content
    try:
        return json.loads(text)
    except ValueError:
        return {"text": text}  # some tools answer in plain text


def call(tool: str, args: dict, ttl: float = 900) -> dict:
    """Sync call with an in-memory TTL cache keyed by (tool, args)."""
    global calls
    k = tool + json.dumps(args, sort_keys=True)
    hit = _cache.get(k)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    out = anyio.run(_call, tool, args)  # sync routes run in FastAPI's threadpool, so a fresh loop is safe
    calls += 1
    print(f"tavily {tool} #{calls}", args.get("query") or args.get("urls"))  # credit audit trail
    _cache[k] = (time.time(), out)
    return out


def search(query: str, ttl: float = 900, **opts) -> dict:
    return call("tavily_search", {"query": query, **opts}, ttl)


def extract(urls: list[str], extract_depth: str = "basic", fmt: str = "text", ttl: float = 900) -> dict:
    return call("tavily_extract", {"urls": urls, "extract_depth": extract_depth, "format": fmt}, ttl)
