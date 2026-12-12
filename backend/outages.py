"""County power outages from PowerOutage.us pages, read through Tavily (direct GET is blocked by Cloudflare).

shortcut: PowerOutage.us sells a REST API; scraping its public pages is fine for a hackathon demo,
check their terms before production.
"""

import re
import time
from datetime import datetime, timezone

from backend import fetch, tavily
from backend.models import Incident, Location

_county: dict[str, dict] = {}  # NWS county zone url -> feature (name, state, geometry)
_page: dict[str, str | None] = {}  # "Name|ST" -> poweroutage.us county page url, kept for the process
FOREVER = 10**9

UTILITY = re.compile(r"([^\n#]+?) Updated (\S+ ago) ([\d,]+) Customers Out ([\d,]+) Customers Tracked ([\d.]+)% Outage Percent")


def _n(s: str) -> int:
    return int(s.replace(",", ""))


def county_for(lat: float, lon: float) -> tuple[str, dict]:
    """(zone url, zone feature) of the county the point is in, via NWS."""
    # fetch_many, not fetch_json: tests that fake only fetch_many then stay offline (and never reach Tavily)
    pts = f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}"
    url = fetch.fetch_many([pts])[pts]["properties"]["county"]
    if url not in _county:
        _county[url] = fetch.fetch_many([url])[url]
    return url, _county[url]


def page_for(name: str, state: str) -> str | None:
    k = f"{name}|{state}"
    if k not in _page:
        res = tavily.search(f"poweroutage.us {name} County {state} power outages",
                            include_domains=["poweroutage.us"], ttl=FOREVER)
        _page[k] = next((r["url"] for r in res.get("results", [])
                         if re.search(r"/area/county/\d+", r["url"]) and name.lower() in r.get("title", "").lower()), None)
    return _page[k]


def parse(text: str) -> dict | None:
    m = re.search(r"Customers Out ([\d,]+)\s*\n\s*Customers Tracked ([\d,]+)", text)
    if not m:  # big counties use a sentence layout instead of the stat block
        return _parse_sentence(text)
    out, tracked = _n(m.group(1)), _n(m.group(2))
    upd = re.search(r"updated (\S+ ago)", text, re.I)
    utils = [{"name": u[0].strip(), "updated": u[1], "out": _n(u[2]), "tracked": _n(u[3]), "percent": float(u[4])}
             for u in UTILITY.findall(text)]
    return {"customers_out": out, "tracked": tracked, "percent": round(100 * out / tracked, 2) if tracked else 0.0,
            "updated": upd.group(1) if upd else None, "utilities": sorted(utils, key=lambda u: -u["out"])}


def county_incident(loc: Location) -> tuple[str, str, list[Incident]]:
    """The centre county from its own PowerOutage.us page (most exact). Returns (county name, state, incidents)."""
    from backend import pollers  # here, not at the top: pollers imports this module

    zone_url, zone = county_for(loc.lat, loc.lon)
    name, state = zone["properties"]["name"], zone["properties"]["state"]
    pollers._zones.setdefault(zone_url, zone.get("geometry"))  # reuse the shape we already fetched
    url = page_for(name, state)
    if not url:
        return name, state, []
    res = tavily.extract([url], extract_depth="advanced", ttl=1800)
    data = parse((res.get("results") or [{}])[0].get("raw_content", ""))
    if not data or data["customers_out"] <= 0:
        return name, state, []
    top = data["utilities"][0] if data["utilities"] else None
    summary = f"{data['percent']}% of {data['tracked']:,} customers."
    if top:
        summary += f" {top['name']}: {top['out']:,} out."
    summary += f" Updated {data['updated'] or 'recently'} (PowerOutage.us)."
    return name, state, [Incident(
        id=f"outage:{url.rstrip('/').split('/')[-1]}", type="outage",
        title=f"{data['customers_out']:,} customers without power in {name} County, {state}",
        geometry=pollers.zone_shape([zone_url]), summary=summary, source_url=url, updated_at=datetime.now(timezone.utc),
    )]


COUNTY = r"[A-Z][\w .'-]*? (?:County|Parish|Borough|Census Area|Municipality)"
TOP_LIST = re.compile(rf"^\s*({COUNTY}) ([\d,]+)\s*$", re.M)


def parse_state(text: str) -> dict[str, dict]:
    """County name -> {out, tracked, percent, updated}. Detailed blocks win over the top list.
    shortcut: the state page lists only the top counties (~8 + 5 detailed); a quiet county elsewhere won't show."""
    out = {m[0].strip(): {"out": _n(m[1])} for m in TOP_LIST.findall(text)}
    for u in UTILITY.findall(text):
        name = u[0].strip()
        if re.fullmatch(COUNTY, name):
            out[name] = {"out": _n(u[2]), "tracked": _n(u[3]), "percent": float(u[4]), "updated": u[1]}
    return {k: v for k, v in out.items() if v["out"] > 0}


def state_incidents(state: str, loc: Location, skip: str | None = None) -> list[Incident]:
    """Counties with outages on the state page whose shape lies within loc's radius."""
    from backend import geo, pollers, roads

    full = roads.STATES.get(state.upper())
    if not full:
        return []
    url = f"https://poweroutage.us/area/state/{full.replace(' ', '-')}"
    res = tavily.extract([url], extract_depth="advanced", ttl=1800)
    counties = parse_state((res.get("results") or [{}])[0].get("raw_content", ""))
    if not counties:
        return []
    ids = _cached_zone_ids(state)
    out = []
    for cname, d in counties.items():
        short = re.sub(r" (County|Parish|Borough|Census Area|Municipality)$", "", cname)
        if short == skip or short.lower() not in ids:
            continue  # the centre county comes from its own page; unknown names can't be mapped
        shape = pollers.zone_shape([f"https://api.weather.gov/zones/county/{ids[short.lower()]}"])
        if not shape:
            continue
        inc = Incident(
            id=f"outage:{state.upper()}:{re.sub(r'[^a-z0-9]+', '-', short.lower()).strip('-')}", type="outage",
            title=f"{d['out']:,} customers without power in {cname}, {state.upper()}", geometry=shape,
            summary=(f"{d['percent']}% of {d['tracked']:,} customers. " if "tracked" in d else "")
                    + f"Updated {d.get('updated') or 'recently'} (PowerOutage.us state page).",
            source_url=url, updated_at=datetime.now(timezone.utc),
        )
        if geo.distance_mi(inc, loc.lat, loc.lon) <= loc.radius_mi:
            out.append(inc)
    return out


_zone_ids: dict[str, tuple[float, dict]] = {}  # ST -> (time, {county name lower: zone id}), kept 24 h


def _cached_zone_ids(state: str) -> dict[str, str]:
    hit = _zone_ids.get(state)
    if not hit or time.time() - hit[0] > 86400:
        data = fetch.fetch_json(f"https://api.weather.gov/zones?type=county&area={state.upper()}")
        hit = (time.time(), {f["properties"]["name"].lower(): f["properties"]["id"] for f in data.get("features", [])})
        _zone_ids[state] = hit
    return hit[1]


def _parse_sentence(text: str) -> dict | None:
    m = re.search(r"Right now, ([\d,]+) homes and businesses are without power.*?of the ([\d,]+) customers we track", text, re.S)
    if not m:
        return None
    out, tracked = _n(m.group(1)), _n(m.group(2))
    upd = re.search(r"Last updated: (\S+ ago)", text)
    top = re.search(r"([A-Z][^.\n]+?) has the most customers out with ([\d,]+)", text)
    return {"customers_out": out, "tracked": tracked, "percent": round(100 * out / tracked, 2) if tracked else 0.0,
            "updated": upd.group(1) if upd else None,
            "utilities": [{"name": top.group(1), "out": _n(top.group(2))}] if top else []}


def outage_incidents(loc: Location) -> list[Incident]:
    """Centre county from its own page, plus nearby counties from the state page (one extract per state)."""
    name, state, out = county_incident(loc)
    try:
        out += state_incidents(state, loc, skip=name if out else None)  # the county page wins when it has data
    except Exception as e:
        print("state outages failed:", e)
    return out


if __name__ == "__main__":
    sample = ("updated 17m ago\nCustomers Out 36\nCustomers Tracked 1,671\nOutages by Utility\n"
              "Rio Grande Electric Coop Updated 17m ago 36 Customers Out 595 Customers Tracked 6.05% Outage Percent"
              "### Oncor Updated 17m ago 0 Customers Out 186 Customers Tracked 0.00% Outage Percent")
    d = parse(sample)
    assert d["customers_out"] == 36 and d["tracked"] == 1671 and d["updated"] == "17m ago", d
    assert d["utilities"][0] == {"name": "Rio Grande Electric Coop", "updated": "17m ago", "out": 36, "tracked": 595, "percent": 6.05}
    assert d["utilities"][1]["name"] == "Oncor"
    st = ("Outages by County Outages by Utility\n   Harris County 774\n   Denton County 512\nView All\n"
          "Outages by County\nHarris County Updated 9m ago 774 Customers Out 2,398,843 Customers Tracked 0.03% Outage Percent"
          "### CenterPoint Energy Updated 11m ago 878 Customers Out 3,458,993 Customers Tracked 0.03% Outage Percent")
    h = parse("Right now, 1,465 homes and businesses are without power in Harris County, Texas. That's 0.06% of the "
              "2,398,843 customers we track in the county. Last updated: 9m ago.\nWe track 4 utilities in Harris County. "
              "CenterPoint Energy has the most customers out with 1,465 power outages.")
    assert h["customers_out"] == 1465 and h["tracked"] == 2398843 and h["updated"] == "9m ago", h
    assert h["utilities"] == [{"name": "CenterPoint Energy", "out": 1465}], h
    c = parse_state(st)
    assert c == {"Harris County": {"out": 774, "tracked": 2398843, "percent": 0.03, "updated": "9m ago"},
                 "Denton County": {"out": 512}}, c
    print("outages ok")
