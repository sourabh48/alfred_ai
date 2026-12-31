"""ALFRED's own search over the sites a person lists (owner 2026-12-23: unlimited and free).

Pages are opened with the research page reader (HTTPS, public addresses only, robots.txt obeyed) and kept as text in one
SQLite full-text file on this PC, so a search sends nothing anywhere. Each person has their own list of sites. The file
holds public pages, which can be read again, and each person's list of sites, which cannot: so it is in the backups.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import sqlite3
from time import monotonic, sleep
from urllib.parse import urlsplit

from django.conf import settings

from alfred_ai.services import public_http
from . import pages

MAX_SITES = 40
MAX_PAGES = 300  # per site
REFRESH = timedelta(days=30)
RESULTS = 6
PAUSE = 1.0  # seconds between two pages of the same site
# shortcut: pages are found by following links from the address given, so a page no link leads to is missed.
# Read each site's sitemap too if that happens in practice.
NOT_PAGES = re.compile(r"\.(pdf|zip|exe|msi|apk|png|jpe?g|gif|svg|webp|ico|mp3|mp4|css|js|json|xml|rss|docx?|xlsx?|pptx?)$", re.I)
COMMON = frozenset("the and for with what which how are was were from that this can you your does into about when where who why".split())
# Tried live 2026-12-23. Left out: government sites that refuse automated readers or show no text without scripts.
STARTER = (
    "https://parivahan.gov.in/",
    "https://docs.python.org/3/",
    "https://docs.djangoproject.com/en/stable/",
    "https://docs.spring.io/spring-boot/",
    "https://developer.mozilla.org/en-US/docs/Web/",
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS site(id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL, url TEXT NOT NULL, moved TEXT NOT NULL DEFAULT '', UNIQUE(owner, url));
CREATE TABLE IF NOT EXISTS page(id INTEGER PRIMARY KEY, site INTEGER NOT NULL, url TEXT NOT NULL, final TEXT NOT NULL DEFAULT '',
    read_at TEXT, published TEXT, error TEXT NOT NULL DEFAULT '', UNIQUE(site, url));
CREATE VIRTUAL TABLE IF NOT EXISTS doc USING fts5(title, body, tokenize='porter unicode61');
"""


def _path() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "research-index" / "index.sqlite3"


def _open():
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15, isolation_level=None)  # each statement commits; no lock is held over the network
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return closing(db)


def add(owner: int, url: str) -> None:
    text = str(url or "").strip()
    safe = public_http.normalized_link((text if "://" in text else f"https://{text}").split("#", 1)[0].split("?", 1)[0])
    if not text or not safe:
        raise ValueError("Enter a public https:// address.")
    if not urlsplit(safe).path:
        safe += "/"
    with _open() as db:
        if db.execute("SELECT 1 FROM site WHERE owner=? AND url=?", (owner, safe)).fetchone():
            return
        if db.execute("SELECT count(*) FROM site WHERE owner=?", (owner,)).fetchone()[0] >= MAX_SITES:
            raise ValueError(f"You can list up to {MAX_SITES} sites. Remove one first.")
        site = db.execute("INSERT INTO site(owner, url) VALUES(?, ?)", (owner, safe)).lastrowid
        db.execute("INSERT INTO page(site, url) VALUES(?, ?)", (site, safe))


def remove(owner: int, site: int) -> bool:
    with _open() as db:
        if not db.execute("DELETE FROM site WHERE id=? AND owner=?", (site, owner)).rowcount:
            return False
        db.execute("DELETE FROM doc WHERE rowid IN (SELECT id FROM page WHERE site=?)", (site,))
        db.execute("DELETE FROM page WHERE site=?", (site,))
    return True


def sites(owner: int) -> list:
    if not _path().exists():
        return []
    with _open() as db:
        rows = db.execute("SELECT site.id, site.url, count(doc.rowid), count(CASE WHEN page.read_at IS NULL THEN 1 END), max(page.error) "
                          "FROM site LEFT JOIN page ON page.site=site.id LEFT JOIN doc ON doc.rowid=page.id "
                          "WHERE site.owner=? GROUP BY site.id ORDER BY site.url", (owner,)).fetchall()
    return [{"id": i, "url": url, "pages": read, "waiting": waiting, "problem": "" if read else problem or ""}
            for i, url, read, waiting, problem in rows]


def has_pages(owner) -> bool:
    return bool(owner) and any(site["pages"] for site in sites(owner))


def _inside(url: str, base: str) -> bool:
    """Same host, under the folder of the address the person gave."""
    a, b = urlsplit(url), urlsplit(base)
    return a.hostname == b.hostname and a.path.startswith(b.path.rsplit("/", 1)[0] + "/") and not NOT_PAGES.search(a.path)


def _read(db, site: int, base: str, page_id: int, url: str, robots: dict) -> None:
    now = datetime.now(timezone.utc).isoformat()
    try:
        page = pages.read_page(url, deadline=monotonic() + 20, links=True, robots=robots)
        if urlsplit(page.url).hostname != urlsplit(base).hostname:
            raise pages.PageError("moved_to_another_site")
    except pages.PageError as exc:
        db.execute("DELETE FROM doc WHERE rowid=?", (page_id,))
        db.execute("UPDATE page SET read_at=?, error=? WHERE id=?", (now, exc.code, page_id))
        return
    if not db.execute("UPDATE page SET read_at=?, error='', final=?, published=? WHERE id=?",
                      (now, page.url, page.published_at.isoformat() if page.published_at else None, page_id)).rowcount:
        return  # the site was removed while the page was being read
    db.execute("DELETE FROM doc WHERE rowid=?", (page_id,))
    db.execute("INSERT INTO doc(rowid, title, body) VALUES(?, ?, ?)", (page_id, page.title, page.text))
    if url == base and page.url != base:  # docs often send /stable/ to /6.1/: follow links under where it went
        db.execute("UPDATE site SET moved=? WHERE id=?", (page.url, site))
    moved = db.execute("SELECT moved FROM site WHERE id=?", (site,)).fetchone()[0]
    room = MAX_PAGES - db.execute("SELECT count(*) FROM page WHERE site=?", (site,)).fetchone()[0]
    for link in dict.fromkeys(public_http.normalized_link(raw.split("#", 1)[0]) for raw in page.links):
        if room <= 0:
            break
        if link and "?" not in link and _inside(link, moved or base):  # query strings breed endless calendars and filters
            room -= db.execute("INSERT OR IGNORE INTO page(site, url) VALUES(?, ?)", (site, link)).rowcount


def crawl(seconds: float = 45) -> int:
    """Read waiting and month-old pages for about this long, one page per site in turn; the number of pages tried."""
    if not _path().exists():
        return 0
    ends, done, robots = monotonic() + seconds, 0, {}
    with _open() as db:
        while monotonic() < ends:
            cutoff = (datetime.now(timezone.utc) - REFRESH).isoformat()
            due = [(site, base, row) for site, base in db.execute("SELECT id, url FROM site").fetchall()
                   if (row := db.execute("SELECT id, url FROM page WHERE site=? AND (read_at IS NULL OR read_at<?) "
                                         "ORDER BY read_at, id LIMIT 1", (site, cutoff)).fetchone())]
            if not due:
                break
            for site, base, (page_id, url) in due:
                if monotonic() >= ends:
                    break
                _read(db, site, base, page_id, url, robots)
                done += 1
            sleep(PAUSE)
    return done


def search(owner, question: str, limit: int = RESULTS) -> list:
    """The person's indexed pages that share at least half the question's words, best first."""
    words = [w for w in dict.fromkeys(re.findall(r"\w{3,}", question.casefold())) if w not in COMMON]
    if not words or not owner or not _path().exists():
        return []
    with _open() as db:
        rows = db.execute("SELECT page.final, doc.title, doc.body, page.published, page.read_at FROM doc "
                          "JOIN page ON page.id=doc.rowid JOIN site ON site.id=page.site "
                          "WHERE doc MATCH ? AND site.owner=? ORDER BY bm25(doc, 5.0, 1.0) LIMIT 40",
                          (" OR ".join(f'"{w}"' for w in words), owner)).fetchall()
    found, seen = [], set()
    for url, title, body, published, read_at in rows:
        text = f"{title} {body}".casefold()
        share = sum(w[:max(4, len(w) - 2)] in text for w in words) / len(words)
        if share >= 0.5 and url not in seen:
            seen.add(url)
            found.append({"url": url, "title": title, "body": body, "published": published, "read_at": read_at, "share": share})
    found.sort(key=lambda item: -item["share"])  # stable: the full-text rank decides between equals
    return found[:limit]
