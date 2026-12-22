"""Claims and the evidence for them (Research Intelligence R1): one status per claim, with the reasons in words.

Pure Python, no network or database. A claim is VERIFIED only when independent, recent sources support it. Copies of
one source never count twice: sources on the same site, from the same organisation, or with near-identical text are
one source. How recent "recent" is depends on the kind of fact (opening hours go stale far faster than a law). The
reasons are the confidence: ALFRED never shows a confidence percentage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit

STATUSES = ("VERIFIED", "PARTIALLY_VERIFIED", "SINGLE_SOURCE", "CONFLICTING", "UNVERIFIED", "OUTDATED", "INFERRED")
CATEGORIES = ("official", "primary", "reference", "news", "listing", "platform", "community", "unknown")
AUTHORITY = {"official", "primary"}  # the government, regulator, maker or business itself, or the original data
STRENGTH = {"VERIFIED": "strong", "PARTIALLY_VERIFIED": "moderate", "SINGLE_SOURCE": "limited", "CONFLICTING": "disputed",
            "UNVERIFIED": "none", "OUTDATED": "none", "INFERRED": "reasoned"}


@dataclass(frozen=True)
class Rule:
    max_age: timedelta | None  # None: age alone never outdates it; it is rechecked against the official text instead
    needs_authority: bool = False  # VERIFIED also needs an official or primary source


RULES = {
    "opening_hours": Rule(timedelta(days=30)),
    "fuel_price": Rule(timedelta(days=2)),
    "stock_price": Rule(timedelta(days=3)),  # a weekend and a holiday between closes
    "price": Rule(timedelta(days=14)),
    "route": Rule(timedelta(days=30)),
    "emergency_contact": Rule(timedelta(days=180), needs_authority=True),
    "job_market": Rule(timedelta(days=30)),
    "company_financials": Rule(timedelta(days=550)),  # research_packet: statements older than this are stale
    "government_rule": Rule(timedelta(days=365), needs_authority=True),
    "software_compatibility": Rule(timedelta(days=365), needs_authority=True),
    "product_compatibility": Rule(timedelta(days=365), needs_authority=True),
    "law": Rule(None, needs_authority=True),
    "general": Rule(timedelta(days=730)),
}

# shortcut: a few country second-level labels, not the full Public Suffix List; two unrelated sites on one shared host
# (github.io, blogspot.com) count as one source, which only undercounts support. Upgrade if that hides real corroboration.
_SECOND_LEVEL = {"co", "com", "net", "org", "gov", "ac", "edu", "nic", "res", "gen", "firm", "ind", "mil"}
_WORD = re.compile(r"\w+")
SHINGLE = 5
NEAR_COPY = 0.5  # share of five-word runs two excerpts have in common before they count as one text


@dataclass(frozen=True)
class Source:
    title: str
    url: str
    category: str = "unknown"
    retrieved_at: datetime | None = None
    published_at: datetime | None = None
    excerpt: str = ""
    organisation: str = ""  # who stands behind it; every result from one provider shares it
    provider: str = ""
    data: dict = field(default_factory=dict)  # figures a workflow reads: coordinates, hours, route length

    @property
    def domain(self) -> str:
        return site(self.url)

    @property
    def as_of(self):
        return self.published_at or self.retrieved_at

    def as_dict(self) -> dict:
        data = {name: getattr(self, name) for name in self.__dataclass_fields__}
        for name in ("retrieved_at", "published_at"):
            data[name] = data[name].isoformat() if data[name] else None
        return {**data, "domain": self.domain}

    @classmethod
    def from_dict(cls, data: dict) -> "Source":
        values = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        for name in ("retrieved_at", "published_at"):
            values[name] = datetime.fromisoformat(values[name]) if values.get(name) else None
        return cls(**values)


@dataclass
class Claim:
    text: str
    kind: str = "general"
    supporting: list = field(default_factory=list)
    contradicting: list = field(default_factory=list)
    inferred: bool = False  # worked out from other findings; no source states it


@dataclass(frozen=True)
class Assessment:
    status: str
    strength: str
    reasons: tuple
    independent_sources: int


def site(url: str) -> str:
    host = (urlsplit(url or "").hostname or "").lower().rstrip(".").removeprefix("www.")
    labels = host.split(".")
    if len(labels) > 2 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _shingles(text):
    words = _WORD.findall((text or "").casefold())
    return {" ".join(words[i:i + SHINGLE]) for i in range(max(1, len(words) - SHINGLE + 1))} if words else set()


def _same_text(a, b):
    if not a or not b:
        return False
    union = a | b
    return len(a & b) / len(union) >= NEAR_COPY


def independent(sources) -> list[list[Source]]:
    """Sources grouped so that each group is one independent source: same site, same organisation or copied text."""
    sources = list(sources)
    parent = list(range(len(sources)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    texts = [_shingles(s.excerpt) for s in sources]
    for i, a in enumerate(sources):
        for j in range(i):
            b = sources[j]
            if ((a.domain and a.domain == b.domain) or (a.organisation and a.organisation.casefold() == b.organisation.casefold())
                    or _same_text(texts[i], texts[j])):
                parent[root(i)] = root(j)
    groups = {}
    for i, s in enumerate(sources):
        groups.setdefault(root(i), []).append(s)
    return list(groups.values())


def _day(value):
    return value.date().isoformat() if value else "an unknown date"


def assess(claim: Claim, now: datetime | None = None) -> Assessment:
    now = now or datetime.now(timezone.utc)
    rule = RULES.get(claim.kind, RULES["general"])

    def fresh(s):
        return s.as_of is not None and (rule.max_age is None or now - s.as_of <= rule.max_age)

    support = [s for s in claim.supporting if fresh(s)]
    against = [s for s in claim.contradicting if fresh(s)]
    groups = independent(support)
    reasons = []
    if any(s.published_at is None and s.retrieved_at for s in support):
        reasons.append("Some sources give no publication date, so they are dated by when ALFRED read them.")
    copies = len(support) - len(groups)
    if copies:
        reasons.append(f"{copies} more source{'s' if copies > 1 else ''} only repeated another (same site, same organisation "
                       "or copied text), so each repeat counts once.")
    stale = [s for s in claim.supporting if s.as_of is not None and not fresh(s)]
    if stale and rule.max_age is not None:
        reasons.append(f"{len(stale)} source{'s are' if len(stale) > 1 else ' is'} older than {rule.max_age.days} days, "
                       f"the limit for this kind of fact, and not counted.")

    def done(status):
        return Assessment(status, STRENGTH[status], tuple(reasons), len(groups))

    if against:
        others = len(independent(against))
        reasons.insert(0, f"{others} recent independent source{'s disagree' if others > 1 else ' disagrees'} with it; "
                          f"{len(groups)} support{'s' if len(groups) == 1 else ''} it.")
        return done("CONFLICTING")
    if claim.inferred:
        reasons.insert(0, "Worked out from other findings; no source states it directly.")
        return done("INFERRED")
    if not claim.supporting:
        reasons.insert(0, "No source was found for it.")
        return done("UNVERIFIED")
    if not support:
        if stale:
            newest = max(s.as_of for s in stale)
            reasons.insert(0, f"The newest source is from {_day(newest)}, too old for this kind of fact; it needs checking again.")
            return done("OUTDATED")
        reasons.insert(0, "No source gives a date, so ALFRED cannot tell whether it is current.")
        return done("UNVERIFIED")
    authority = any(s.category in AUTHORITY for s in support)
    if len(groups) >= 2:
        if rule.needs_authority and not authority:
            reasons.insert(0, f"{len(groups)} independent recent sources agree, but none is an official or primary source, "
                              "which this kind of fact needs.")
            return done("PARTIALLY_VERIFIED")
        reasons.insert(0, f"{len(groups)} independent recent sources agree" + (", including an official or primary one." if authority else "."))
        return done("VERIFIED")
    reasons.insert(0, "Only one independent source supports it" + (" (an official or primary one)." if authority else "."))
    return done("SINGLE_SOURCE")
