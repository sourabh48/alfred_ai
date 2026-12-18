"""Search job sites for the owner's target roles (owner 2026-12-18: "Other job scanners (Hacker News, Seek and others)").

Adapted from career-ops (https://github.com/career-ops-hq/career-ops, commit fc4f62aa, MIT License, Copyright (c) 2026
Santiago Fernández de Valderrama): the endpoints and fields of providers/hackernews.mjs, himalayas.mjs, jobicy.mjs,
workingnomads.mjs, weworkremotely.mjs, 4dayweek.mjs, mycareersfuture.mjs and pythonorg.mjs. No upstream code is
copied. Only free public APIs and feeds are read, and only the role words are sent. SEEK, Jobstreet and The Muse refuse
automated readers and Instahyre's list API is gone (all checked 2026-12-18), so they and Naukri are search links the owner
opens. Remotive, Arbeitnow and Remote OK are already read by "Suggest openings" (job_intelligence.JOB_FEED_ADAPTERS) and
are not repeated here.
"""
from __future__ import annotations

import html
import re
from datetime import timedelta
from urllib.parse import quote, urlencode

from django.utils import timezone

from alfred_ai.services import public_http

from .application_kit import _role_tokens
from .job_sources import BoardUnavailable, child, day, get_json, get_xml, local, place, places, remote, row, text

LIMIT = 80


def _hn(query):
    found = get_json("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=5")
    story = next((h for h in found.get("hits") or [] if isinstance(h, dict) and re.match(r"Ask HN: Who is hiring", str(h.get("title") or ""))), None)
    if not story or not re.fullmatch(r"\d{1,12}", str(story.get("objectID") or "")):
        raise BoardUnavailable("api_error")
    # The whole thread is ~450 KB and slow; Algolia's comment search returns only the comments naming the role.
    found = get_json(f"https://hn.algolia.com/api/v1/search?" + urlencode(
        {"tags": f"comment,story_{story['objectID']}", "query": query, "hitsPerPage": 200}))
    out = []
    for comment in (c for c in found.get("hits") or [] if isinstance(c, dict) and c.get("comment_text")
                    and str(c.get("parent_id")) == str(story["objectID"]) and re.fullmatch(r"\d{1,12}", str(c.get("objectID") or ""))):
        comment = {**comment, "text": comment["comment_text"], "id": comment["objectID"]}
        first = text(re.split(r"<p>|\n", str(comment["text"]), maxsplit=1)[0])
        parts = [p.strip() for p in first.split("|") if p.strip()]
        if len(parts) < 2:
            continue
        link = re.search(r'href="(https?://[^"]+)"', html.unescape(str(comment["text"])))  # HN writes "/" as &#x2F;
        job = row(parts[1], link[1] if link else f"https://news.ycombinator.com/item?id={comment['id']}",
                  parts[2] if len(parts) > 2 else "", day(comment.get("created_at")), remote("", first))
        if job:
            out.append({**job, "company": parts[0][:80], "discussion": f"https://news.ycombinator.com/item?id={comment['id']}"})
    return out


def _himalayas(query):
    found = get_json("https://himalayas.app/jobs/api/search?" + urlencode({"q": query}))
    return [{**job, "company": text(j.get("companyName"))} for j in found.get("jobs") or [] if isinstance(j, dict)
            for job in [row(j.get("title"), j.get("guid") or j.get("applicationLink"),
                            ", ".join(map(str, j.get("locationRestrictions") or [])) or "Anywhere",
                            day(j["pubDate"] * 1000) if isinstance(j.get("pubDate"), (int, float)) else day(j.get("pubDate")), True)] if job]


def _jobicy(query):
    found = get_json("https://jobicy.com/api/v2/remote-jobs?" + urlencode({"count": 50, "tag": query}))
    return [{**job, "company": text(j.get("companyName"))} for j in found.get("jobs") or [] if isinstance(j, dict)
            for job in [row(j.get("jobTitle"), j.get("url"), j.get("jobGeo") or "Anywhere", day(j.get("pubDate")), True)] if job]


def _working_nomads(query):
    found = get_json("https://www.workingnomads.com/api/exposed_jobs/")
    return [{**job, "company": text(j.get("company_name"))} for j in found if isinstance(j, dict)
            for job in [row(j.get("title"), j.get("url"), j.get("location") or "Anywhere", day(j.get("pub_date")), True)] if job] \
        if isinstance(found, list) else []


def _we_work_remotely(query):
    out = []
    for item in (n for n in get_xml("https://weworkremotely.com/remote-jobs.rss").iter() if local(n.tag) == "item"):
        company, _, title = child(item, "title").partition(": ")
        job = row(title or company, child(item, "link"), child(item, "region") or "Anywhere", day(child(item, "pubDate")), True)
        if job:
            out.append({**job, "company": text(company) if title else ""})
    return out


def _four_day_week(query):
    found = get_json("https://4dayweek.io/api/v2/jobs")
    out = []
    for j in (j for j in found.get("data") or [] if isinstance(j, dict)):
        locs = [loc for loc in j.get("locations") or [] if isinstance(loc, dict)]
        company = j.get("company") if isinstance(j.get("company"), dict) else {}
        job = row(j.get("title"), j.get("url"), " · ".join(place(loc.get("city"), loc.get("country")) for loc in locs[:3]),
                  day(j.get("posted_at") or j.get("published_at") or j.get("created_at")), remote(j.get("work_arrangement")))
        if job:
            out.append({**job, "company": text(company.get("name") or j.get("company_name"))})
    return out


def _mycareersfuture(query):
    found = get_json("https://api.mycareersfuture.gov.sg/v2/search?limit=50&page=0", method="POST",
                     json_body={"search": query, "sortBy": ["new_posting_date"]})
    out = []
    for j in (j for j in found.get("results") or [] if isinstance(j, dict)):
        meta = j.get("metadata") if isinstance(j.get("metadata"), dict) else {}
        company = j.get("hiringCompany") or j.get("postedCompany") or {}
        overseas = (j.get("address") or {}).get("overseasCountry") if isinstance(j.get("address"), dict) else None
        job = row(j.get("title"), meta.get("jobDetailsUrl"), overseas or "Singapore", day(meta.get("newPostingDate")), False)
        if job:
            out.append({**job, "company": text(company.get("name")) if isinstance(company, dict) else ""})
    return out


def _python_org(query):
    out = []
    for item in (n for n in get_xml("https://www.python.org/jobs/feed/rss/").iter() if local(n.tag) == "item"):
        title, _, company = child(item, "title").rpartition(", ")
        where = text(child(item, "description").split("\n", 1)[0])
        job = row(title or company, child(item, "link"), where, day(child(item, "pubDate")), remote("", where))
        if job:
            out.append({**job, "company": text(company) if title else ""})
    return out


SCANNERS = (
    ("Hacker News: Who is hiring", _hn), ("Himalayas", _himalayas), ("Jobicy", _jobicy), ("Working Nomads", _working_nomads),
    ("We Work Remotely", _we_work_remotely), ("4 Day Week", _four_day_week), ("MyCareersFuture (Singapore)", _mycareersfuture),
    ("Python.org jobs", _python_org),
)


def search_links(query: str) -> list:
    """Sites that refuse automated readers: the owner opens the search."""
    slug = quote(re.sub(r"\s+", "-", query.strip().casefold()))
    return [{"site": "Naukri (India)", "url": f"https://www.naukri.com/{slug}-jobs"},
            {"site": "Instahyre (India)", "url": "https://www.instahyre.com/search-jobs/"},
            {"site": "SEEK (Australia)", "url": f"https://www.seek.com.au/{slug}-jobs"},
            {"site": "Jobstreet (Southeast Asia)", "url": f"https://www.jobstreet.com/{slug}-jobs"},
            {"site": "The Muse", "url": "https://www.themuse.com/search?" + urlencode({"keyword": query})}]


def search(targets: list, typed: str = "", *, remote_only: bool = False, days: int = 0, scanners=SCANNERS) -> dict:
    """Jobs on the scanned sites whose title shares a word with the typed words or a target role."""
    query = " ".join(str(typed or "").split())[:80] or (str(targets[0]) if targets else "")
    if len(query) < 2:
        raise ValueError("Type a role to search for, or save your target roles first.")
    wanted = _role_tokens(query) | (set().union(*[_role_tokens(t) for t in targets]) if targets and not typed else set())
    since = (timezone.localdate() - timedelta(days=days)).isoformat() if days else ""
    roles, failed, seen = [], [], set()
    for name, scan in scanners:
        try:
            jobs = scan(query)
        except (public_http.PublicHTTPError, ValueError, AttributeError, TypeError):
            failed.append(name)
            continue
        for job in jobs:
            if job["url"] not in seen and _role_tokens(job["title"]) & wanted and (not remote_only or job["remote"]) \
                    and (not since or job["posted"] >= since):
                seen.add(job["url"])
                roles.append({**job, "source": name})
    roles.sort(key=lambda job: job["posted"], reverse=True)
    return {"query": query, "roles": roles[:LIMIT], "more": max(0, len(roles) - LIMIT), "failed": failed,
            "links": search_links(query), "filters": {"remote": remote_only, "days": days}, "places": places(roles),
            "basis": "Read now from each site's free public job API or feed. Only the role words are sent."}
