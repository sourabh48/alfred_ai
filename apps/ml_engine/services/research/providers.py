"""Research sources behind one interface (Research Intelligence R2): every result becomes an evidence.Source.

Thin adapters over what ALFRED already reads; no source is fetched a second way. Travel providers keep their own
cache, budgets, backoff and request log (travel/cache.query). Free text leaves this PC only after web_lookup's privacy
gate (check_public), the same rule Ask ALFRED uses. A source that needs a key or an owner decision says so with a
stable reason and is reported BLOCKED: nothing is faked in its place.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
from typing import Callable

from alfred_ai.services.public_http import PublicHTTPError
from .evidence import Source
from .pages import EXCERPT_CHARS, parse_when


class ProviderBlocked(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class ProviderFailed(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Adapter:
    name: str
    title: str
    attribution: str
    blocked: Callable[[], str]  # "" when usable, else a stable reason
    fetch: Callable[[dict, float | None], list]
    sends_text: bool = False  # the "query" parameter leaves this PC


def _now():
    return datetime.now(timezone.utc)


def _usable():
    return ""


def _rfc822(value):
    try:
        parsed = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _web(params, deadline):
    from ..web_lookup import search
    sources, now = [], _now()
    for item in search(params["query"], deadline=deadline):
        data = item["data"]
        wiki = data.get("source") == "Wikipedia"
        sources.append(Source(title=data["title"], url=item["url"], category="reference" if wiki else "news", retrieved_at=now,
                              published_at=_rfc822(data["published"]) if data.get("published") else None,
                              excerpt=(data.get("text") or data.get("snippet") or "")[:EXCERPT_CHARS],
                              organisation="Wikimedia" if wiki else data.get("source", ""), provider="wikipedia_news"))
    return sources


def _law(params, deadline):
    from ..law import sections
    now = _now()
    return [Source(title=f"BNS section {item['data']['section']}: {item['data']['heading']}", url=item["url"], category="official",
                   retrieved_at=now, published_at=parse_when(item["data"]["in_force_from"]), excerpt=item["data"]["text"][:EXCERPT_CHARS],
                   organisation="Government of India", provider="law_bns")
            for item in sections(params["query"])]


def _jobs(params, deadline):
    from apps.career.services.job_scanners import search
    now = _now()
    return [Source(title=job["title"], url=job["url"], category="listing", retrieved_at=now, published_at=parse_when(job.get("posted")),
                   excerpt=" · ".join(filter(None, (job.get("title"), job.get("company"), job.get("location"))))[:EXCERPT_CHARS],
                   organisation=job["source"], provider="job_sites")
            for job in search([], params["query"])["roles"]]


FILED = re.compile(r"filed (\d{4}-\d{2}-\d{2})")


def _sec(params, deadline):
    from apps.investments.services.research_sources import sec_filings
    now = _now()
    return [Source(title=line["text"], url=line["url"], category="official", retrieved_at=now,
                   published_at=parse_when(match.group(1)) if (match := FILED.search(line["text"])) else None,
                   excerpt=line["text"], organisation="U.S. SEC", provider="sec_filings")
            for line in sec_filings(params["symbol"], params.get("contact", ""))]


def _travel(provider_class):
    """A travel provider through its existing cache, budget and request log; each place or route is one source."""
    def fetch(params, deadline):
        from apps.mobility.services.travel.cache import query
        provider = provider_class()
        result = query(provider, params)
        if not result.success and not result.cached:
            raise ProviderFailed(result.error or result.status)
        when = parse_when(result.retrieved_at) or _now()
        common = dict(category="listing" if provider.category == "places" else "platform", retrieved_at=when,
                      organisation="Google" if provider.name.startswith("google") else provider.name, provider=provider.name)
        items = []
        for place in result.payload.get("places", []):
            items.append(Source(title=place["name"], url=place["source_url"], excerpt=f"{place['name']}, {place['address']} ({place['category']}; opening hours not checked)", **common))
        for route in result.payload.get("routes", []):
            items.append(Source(title=f"Route via {route['via'] or 'the main road'}", url=provider.source_url,
                                excerpt=f"{route['distance_km']} km, about {route['duration_hours']} hours ({route['profile']}).", **common))
        return items
    return fetch


def _travel_blocked(provider_class):
    return lambda: provider_class().unavailable_reason()


def _registry():
    from apps.mobility.services.travel.providers.places import GooglePlacesNearby
    from apps.mobility.services.travel.providers.routing import GoogleRoutes
    return {adapter.name: adapter for adapter in (
        # Owner decision pending (REPOSITORY_AUDIT section 6): no general web search until a provider is chosen.
        Adapter("web_search", "General web search", "", lambda: "search_provider_not_chosen", lambda p, d: [], sends_text=True),
        Adapter("wikipedia_news", "Wikipedia and Google News", "Wikipedia (CC BY-SA); Google News", _usable, _web, sends_text=True),
        Adapter("law_bns", "Bharatiya Nyaya Sanhita, 2023 (on this PC)", "NCRB official compilation", _usable, _law),
        Adapter("job_sites", "Public job sites", "Each job site's own listing", _usable, _jobs, sends_text=True),
        Adapter("sec_filings", "SEC EDGAR filings", "U.S. Securities and Exchange Commission", _usable, _sec),
        Adapter("google_places_nearby", "Google Places nearby", GooglePlacesNearby.attribution,
                _travel_blocked(GooglePlacesNearby), _travel(GooglePlacesNearby)),
        Adapter("google_routes", "Google Routes", "Powered by Google", _travel_blocked(GoogleRoutes), _travel(GoogleRoutes)),
    )}


def status() -> dict:
    """Each source's name: "available" or the reason it is BLOCKED."""
    return {name: adapter.blocked() or "available" for name, adapter in _registry().items()}


def blocked(name: str) -> str:
    """"" when the source can be used now, else why it is BLOCKED."""
    adapter = _registry().get(name)
    return "unknown_provider" if adapter is None else adapter.blocked()


def run(name: str, params: dict, *, deadline=None) -> list:
    adapter = _registry().get(name)
    if adapter is None:
        raise ProviderBlocked("unknown_provider")
    if reason := adapter.blocked():
        raise ProviderBlocked(reason)
    if adapter.sends_text:
        from ..web_lookup import PrivateQuestion, check_public
        try:
            params = {**params, "query": check_public(params.get("query"))}
        except PrivateQuestion:
            raise ProviderBlocked("private_question") from None
    try:
        return adapter.fetch(params, deadline)
    except (PublicHTTPError, ProviderFailed) as exc:
        raise ProviderFailed(getattr(exc, "code", "failed")) from None
    except (KeyError, ValueError, TypeError, AttributeError, OSError):
        raise ProviderFailed("malformed_response") from None
