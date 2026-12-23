"""New jobs once a day: the open roles at the owner's watched companies, and one job-site search they asked to repeat.

After career-ops (MIT, commit bbbdcc62: modes/scan.md, a scan that reports only postings not seen before), written independently.
A source's first reading is its starting point, so its older jobs are never called new. Only role words are sent.
"""
from __future__ import annotations

import hashlib
from datetime import date, timedelta
from time import monotonic

from alfred_ai.services.public_http import total_deadline
from apps.reports.models import OperationalLog

from . import career_tools, job_scanners
from .application_book import saved_urls, url_key

WATCH, KEEP_DAYS, FORGET_DAYS, NEW_LIMIT = "daily_job_watch", 7, 60, 60


def _row(user):
    return career_tools._records(user, WATCH).order_by("-created_at", "-id").first()


def _store(user, payload):
    # One record is kept up to date: a new one every day would only pile up lists of links.
    row = _row(user)
    if row:
        OperationalLog.objects.filter(pk=row.pk).update(payload=payload)
    else:
        career_tools._save(user, WATCH, "Daily job check saved.", payload)


def _state(user) -> dict:
    row = _row(user)
    return {"seen": {}, "sources": [], "new": [], "checked_on": "", "search": None, "failed": [], **(row.payload if row else {})}


def set_search(user, data: dict) -> dict:
    """Repeat this job-site search every day, or stop."""
    state, search = _state(user), None
    if data.get("on") is True:
        area = data.get("area") if isinstance(data.get("area"), str) else ""
        if area not in job_scanners.AREAS:
            raise ValueError("Choose where to look from the list.")
        query = " ".join(str(data.get("query") or "").split())[:80]
        if len(query) < 2 and not career_tools.targets(user):
            raise ValueError("Type a role to search for, or save your job role first.")
        search = {"query": query, "area": area, "remote": data.get("remote") is True}
    _store(user, {**state, "search": search})
    return {"search": search}


def refresh(user, today: date, *, seconds: float = 45) -> None:
    """Read the sources and remember what is new. A source that could not be read is tried again tomorrow and never counted as empty."""
    state, targets, watched = _state(user), career_tools.targets(user), career_tools.watched(user)
    search = state["search"]
    if not targets and not (search and search["query"]):
        return  # with no role every job at every company would be "new"
    token = total_deadline.set(monotonic() + seconds)
    found, read, failed = [], set(), []  # (source, job)
    try:
        if search:
            source = f"sites|{search['query'] or targets}|{search['area']}|{search['remote']}"
            result = job_scanners.search(targets, search["query"], remote_only=search["remote"], area=search["area"])
            found += [(f"{source}|{job['source']}", job) for job in result["roles"]]
            read |= {f"{source}|{name}" for name, _ in job_scanners.AREAS[search["area"]] if name not in result["failed"]}
            failed += result["failed"]
        if watched and targets:
            result = career_tools.open_roles(user, targets, limit=2000)
            found += [(f"{job['company']}|{targets}", {**job, "source": f"{job['company']}'s own board"}) for job in result["roles"]]
            unread = {*result["failed"], *(link["company"] for link in result["links"])}
            read |= {f"{company['name']}|{targets}" for company in watched if company["name"] not in unread}
            failed += result["failed"]
    finally:
        total_deadline.reset(token)
    day, seen, known, new = today.isoformat(), dict(state["seen"]), set(state["sources"]), list(state["new"])
    for source, job in found:
        key = hashlib.sha1((url_key(job["url"]) or job["url"]).encode()).hexdigest()[:12]
        if key not in seen and source in known:
            new.append({"id": key, "found": day, **{name: job.get(name) or "" for name in ("title", "company", "location", "url", "posted", "remote", "source")}})
        seen[key] = day
    since, forget = (today - timedelta(days=KEEP_DAYS)).isoformat(), (today - timedelta(days=FORGET_DAYS)).isoformat()
    new = sorted((job for job in new if job["found"] > since), key=lambda job: (job["found"], job["posted"]), reverse=True)[:NEW_LIMIT]
    # Re-read the choice: the owner may have changed it on the page while the sites were being read.
    _store(user, {"seen": {key: on for key, on in seen.items() if on > forget}, "sources": sorted(known | read), "new": new, "checked_on": day,
                  "search": _state(user)["search"], "failed": sorted(set(failed))[:40]})


def status(user, today: date) -> dict:
    """What the last daily check found and the owner has not saved yet. Reads this PC only."""
    state, since = _state(user), (today - timedelta(days=KEEP_DAYS)).isoformat()
    new = [job for job in state["new"] if job["found"] > since]
    if new:
        saved = saved_urls(user)
        new = [job for job in new if url_key(job["url"]) not in saved]
    return {"new": new, "checked_on": state["checked_on"], "search": state["search"], "failed": state["failed"], "ready": bool(career_tools.targets(user))}
