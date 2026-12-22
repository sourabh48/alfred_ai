"""Open a public source page and keep its readable text (Research Intelligence R2). The page is data, never instructions.

Every request goes through the pinned public HTTPS boundary (public_http): HTTPS on port 443, public addresses only,
no cookies, keys or proxies, a byte cap and one deadline. Redirects are followed at most MAX_HOPS times, and each new
address is checked again exactly like the first, robots.txt included. Script, style, forms, frames and hidden text are
dropped before the text is kept (hidden text is the usual home of an attack on the model), and any line that reads like
an instruction to an AI is removed and counted.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from django.utils.dateparse import parse_date, parse_datetime

from alfred_ai.services import public_http
from ..prompt_injection import finding
from .evidence import Source

AGENT = "ALFRED-research"
MAX_HOPS = 3
MAX_BYTES = 2_000_000
TEXT_CHARS = 20_000
EXCERPT_CHARS = 600  # document_knowledge.PASSAGE_CHARS: what one model step can read
PAGE_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
REDIRECTS = (301, 302, 303, 307, 308)
DROP = ("script", "style", "noscript", "iframe", "frame", "object", "embed", "form", "template", "svg", "canvas", "nav",
        "button", "input", "select", "textarea", "head")
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])", re.I)
DATE_META = (("property", "article:modified_time"), ("property", "og:updated_time"), ("itemprop", "dateModified"),
             ("property", "article:published_time"), ("itemprop", "datePublished"), ("name", "last-modified"),
             ("name", "date"), ("name", "dc.date"))


class PageError(Exception):
    """A stable code only; never the page, the URL's private parts or an exception text."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Page:
    url: str
    title: str
    text: str
    retrieved_at: datetime
    published_at: datetime | None
    response_hash: str
    redirects: tuple = ()
    injection_lines_removed: int = 0
    links: tuple = ()  # only when asked for: the own-site search follows them

    def source(self, excerpt="", *, category="unknown", organisation="", provider="page_reader"):
        return Source(title=self.title or self.url, url=self.url, category=category, retrieved_at=self.retrieved_at,
                      published_at=self.published_at, excerpt=(excerpt or self.text)[:EXCERPT_CHARS],
                      organisation=organisation, provider=provider)


def parse_when(value):
    value = str(value or "").strip()[:40]
    try:
        parsed = parse_datetime(value)
        if parsed is None and (day := parse_date(value[:10])):
            parsed = datetime(day.year, day.month, day.day)
    except ValueError:
        return None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _hidden(tag):
    attrs = getattr(tag, "attrs", None) or {}
    return ("hidden" in attrs or str(attrs.get("aria-hidden", "")).lower() == "true"
            or bool(HIDDEN_STYLE.search(str(attrs.get("style", "")))))


BLOCKS = ("address", "article", "aside", "blockquote", "br", "caption", "dd", "div", "dl", "dt", "figcaption", "figure", "footer",
          "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "ol", "p", "pre", "section", "table", "tbody", "td",
          "th", "thead", "title", "tr", "ul")


def page_text(content: bytes, content_type: str):
    """(title, published or None, text lines kept, lines removed as instructions to an AI)."""
    title, published = "", None
    if content_type == "text/plain":
        text = content.decode("utf-8", errors="replace")
    else:
        soup = BeautifulSoup(content, "lxml")
        title = " ".join((soup.title.get_text() if soup.title else "").split())[:300]
        for attr, value in DATE_META:
            tag = soup.find("meta", attrs={attr: value})
            if tag and (published := parse_when(tag.get("content"))):
                break
        if published is None and (stamp := soup.find("time", attrs={"datetime": True})):
            published = parse_when(stamp["datetime"])
        for tag in soup.find_all(DROP):
            tag.decompose()
        for tag in [t for t in soup.find_all(True) if _hidden(t)]:
            if not tag.decomposed:
                tag.decompose()
        # Lines end where blocks end, not where bold or a link starts, so a sentence on a page stays one sentence.
        for node in [n for n in soup.find_all(string=True) if n.find_parent("pre") is None]:
            node.replace_with(type(node)(re.sub(r"\s+", " ", node)))
        for tag in soup.find_all(BLOCKS):
            tag.insert_before("\n")
            tag.append("\n")
        text = soup.get_text()
    lines, removed, size = [], 0, 0
    for line in text.splitlines():
        line = " ".join(line.split())
        if not line:
            continue
        if finding(line):
            removed += 1
            continue
        if size >= TEXT_CHARS:
            break
        lines.append(line[:TEXT_CHARS - size])
        size += len(lines[-1]) + 1
    if finding(title):
        title, removed = "", removed + 1
    return title, published, "\n".join(lines), removed


def _get(url, deadline, content_types, *, accepted=(200,), max_bytes=MAX_BYTES, check=None):
    """(final URL, response, earlier hops). A redirect is followed only after its target passes the same checks as the first."""
    hops = []
    for _ in range(MAX_HOPS + 1):
        safe = public_http.normalized_link(str(url or "").split("#", 1)[0])
        if not safe:
            raise PageError("unsafe_url")
        if check is not None:
            check(safe)
        try:
            response = public_http.request("GET", safe, headers={"User-Agent": AGENT}, content_types=content_types,
                                           accepted_statuses=accepted, max_bytes=max_bytes, deadline=deadline, redirect_response=True)
        except public_http.PublicHTTPError as exc:
            raise PageError(exc.code) from None
        if response.status not in REDIRECTS:
            return safe, response, tuple(hops)
        hops.append(safe)
        url = urljoin(safe, response.headers.get("Location", ""))
    raise PageError("too_many_redirects")


def robots_allow(url, deadline=None, cache=None) -> bool:
    """RFC 9309 through the same checked hops; an unreadable robots.txt counts as a refusal. A crawl passes a cache."""
    def fetch(robots_url):
        if cache is not None and robots_url in cache:
            return cache[robots_url]
        _, response, _ = _get(robots_url, deadline, ("text/plain", "text/html"), accepted=(200, 404, 410), max_bytes=500_000)
        found = response.status, public_http.robots_text(response)
        if cache is not None:
            cache[robots_url] = found
        return found
    try:
        return public_http.robots_allows(url, fetch, AGENT)
    except (public_http.PublicHTTPError, PageError):
        return False


def read_page(url: str, *, deadline=None, links=False, robots=None) -> Page:
    """The page's readable text, or PageError with a stable code."""
    def allowed(safe):
        if not robots_allow(safe, deadline, robots):
            raise PageError("robots_refused")
    safe, response, hops = _get(url, deadline, PAGE_TYPES, check=allowed)
    title, published, text, removed = page_text(response.content, response.content_type)
    if not text:
        raise PageError("no_readable_text")
    found = () if not links or response.content_type == "text/plain" else tuple(
        urljoin(safe, a["href"]) for a in BeautifulSoup(response.content, "lxml").find_all("a", href=True))
    return Page(safe, title, text, datetime.now(timezone.utc), published, response.response_hash, hops, removed, found)
