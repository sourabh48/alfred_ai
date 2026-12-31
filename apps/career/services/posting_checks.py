"""Checks on one job posting's text and on the owner's own saved jobs: role clarity, closing date, visa sponsorship, reposts and
"have I already applied here?". All are observations for the evaluation's block G, never verdicts.

Adapted from career-ops (https://github.com/career-ops-hq/career-ops, commit 7e3cf45b, MIT License, Copyright (c) 2026
Santiago Fernández de Valderrama): role-clarity.mjs (six points), closing-soon.mjs (closing markers), detect-reposts.mjs
(same company and role, another link, another day, 90 days) and precheck-duplicate.mjs. No upstream code is copied; the
patterns are a smaller independent set. Posting text is data: it is only matched, never followed.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from django.utils import timezone

# role-clarity.mjs: six facts a candidate needs before spending an interview on a posting.
CLARITY = (
    ("supervisor", "Who you report to",
     re.compile(r"\b(report(?:s|ing)?\s+(?:directly\s+)?to|line\s+manager|your\s+manager\s+(?:is|will\s+be))\b", re.I)),
    ("scope", "What you own",
     re.compile(r"\b(responsible\s+for|accountable\s+for|you\s+will\s+(?:own|lead|manage|run|build|design|develop|deliver|drive|oversee)|"
                r"you(?:'|’)ll\s+(?:own|lead|manage|run|build|design|develop|deliver|drive|oversee))\b", re.I)),
    ("deliverables", "What you deliver",
     re.compile(r"\b(deliverables?|you\s+will\s+(?:produce|deliver|publish|ship|launch|write|prepare))\b.{0,80}\b(reports?|dashboards?|"
                r"documents?|documentation|plans?|roadmaps?|releases?|pipelines?|models?|features?|services?|apis?|designs?)\b", re.I)),
    ("success", "How success is measured early on",
     re.compile(r"\b(success\s+(?:is|will\s+be|looks\s+like|means)|measured\s+(?:by|on|against)|kpis?|okrs?|"
                r"(?:first|initial)\s+(?:30|60|90|three|six|3|6)\s+(?:days|months)|within\s+(?:the\s+first\s+)?(?:\d+|three|six)\s+months)\b", re.I)),
    ("coordination", "Who you work with",
     re.compile(r"\b(work(?:s|ing)?\s+(?:closely\s+|cross-functionally\s+)?with|partner(?:s|ing)?\s+with|collaborat(?:e|es|ing)\s+with|"
                r"cross-functional)\b", re.I)),
    ("cadence", "How often work ships",
     re.compile(r"\b(daily|weekly|bi-?weekly|fortnightly|monthly|quarterly|sprints?|release\s+cycles?)\b.{0,60}\b(releases?|deliver\w*|"
                r"ship\w*|reports?|reviews?|check-?ins?|stand-?ups?|demos?|updates?)\b|\b(releases?|deliver\w*|ship\w*|reports?|reviews?|"
                r"stand-?ups?|demos?)\b.{0,60}\b(daily|weekly|bi-?weekly|fortnightly|monthly|quarterly|every\s+sprint)\b", re.I)),
)


def role_clarity(jd: str) -> dict:
    """Which of the six facts the posting states, each with the words it states it in."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", str(jd or "")) if s.strip()]
    points = []
    for key, label, pattern in CLARITY:
        quote = next((s for s in sentences if pattern.search(s)), "")
        points.append({"key": key, "label": label, "stated": bool(quote), "quote": quote[:200]})
    return {"stated": sum(p["stated"] for p in points), "of": len(points), "points": points}


MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
CLOSING_MARKER = re.compile(r"\b(closing\s+date|closes|closing|deadline|apply\s+(?:before|by)|last\s+date(?:\s+to\s+apply)?|open\s+until|"
                            r"applications?\s+(?:close|due))\b[^0-9A-Za-z]{0,12}(?:(?:has|been|extended|is|now|on|by|to|until|till)\b[^0-9A-Za-z]{1,3}){0,5}"
                            r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\b[^0-9A-Za-z]{1,3})?", re.I)
DAY_MONTH = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([A-Za-z]{3,9})\.?,?(?:\s+(\d{4}))?")
MONTH_DAY = re.compile(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?(?:\s+(\d{4}))?")
ISO_DAY = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _date(year, month, day_, today: date) -> date | None:
    """`today` is the day the posting was read: a date without a year is the nearest one to that day."""
    try:
        found = date(int(year), month, int(day_)) if year else date(today.year, month, int(day_))
    except ValueError:
        return None
    if not year and found < today - timedelta(days=31):  # "deadline Jan 4" read in December means next January
        try:
            found = found.replace(year=found.year + 1)
        except ValueError:
            return None
    return found


def closing_date(jd: str, *, today: date, read_on: date | None = None) -> dict | None:
    """The date the posting says applications close, with its words; None when it names none.

    A date without a year is counted from `read_on`, the day the posting was saved. Only a date right after a closing
    marker counts; a slash date (10/11) is left out because its order is ambiguous."""
    read_on = read_on or today
    for marker in CLOSING_MARKER.finditer(str(jd or "")):
        tail = jd[marker.end():marker.end() + 40]
        found = None
        if iso := ISO_DAY.match(tail):
            found = _date(iso[1], int(iso[2]), iso[3], read_on) if 1 <= int(iso[2]) <= 12 else None
        elif (dm := DAY_MONTH.match(tail)) and dm[2][:3].casefold() in MONTHS:
            found = _date(dm[3], MONTHS[dm[2][:3].casefold()], dm[1], read_on)
        elif (md := MONTH_DAY.match(tail)) and md[1][:3].casefold() in MONTHS:
            found = _date(md[3], MONTHS[md[1][:3].casefold()], md[2], read_on)
        if found:
            quote = " ".join(jd[max(0, marker.start() - 30):marker.end() + 25].split())
            return {"on": found.isoformat(), "days_left": (found - today).days, "quote": quote}
    return None


def closes(analysis, *, today: date) -> dict | None:
    """When a saved job stops taking applications: the date in its own page data, else the one its words give."""
    payload = analysis.extracted_payload if isinstance(analysis.extracted_payload, dict) else {}
    snapshot = payload.get("job_snapshot") if isinstance(payload.get("job_snapshot"), dict) else {}
    try:
        on = date.fromisoformat(str(snapshot.get("closes_on") or ""))
    except ValueError:
        saved = getattr(analysis, "created_at", None)
        return closing_date(analysis.extracted_text, today=today, read_on=timezone.localdate(saved) if saved else None)
    return {"on": on.isoformat(), "days_left": (on - today).days, "quote": ""}


NO_SPONSOR = re.compile(r"\b(?:(?:not|unable\s+to|cannot|can(?:'|’)t|won(?:'|’)t|will\s+not|do(?:es)?\s+not|don(?:'|’)t)\s+(?:offer\s+|provide\s+)?"
                        r"(?:visa\s+)?sponsor(?:ship)?|no\s+(?:visa\s+)?sponsorship|sponsorship\s+(?:is\s+)?not\s+(?:available|offered|provided)|"
                        r"without\s+(?:the\s+need\s+for\s+)?(?:visa\s+)?sponsorship)\b", re.I)


def no_sponsorship(jd: str) -> str:
    """The posting's own words when it says it will not sponsor a work visa (career-ops' work-authorisation blocker), else ""."""
    found = NO_SPONSOR.search(str(jd or ""))
    return " ".join(jd[max(0, found.start() - 40):found.end() + 30].split()) if found else ""


def _key(text) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", str(text or "").casefold()).split())


APPLIED = {"applied", "responded", "assessment", "interview", "offer", "hired"}


def earlier_matches(analysis, others) -> dict:
    """Earlier saved jobs at the same company: the same role under another link (a possible repost, detect-reposts.mjs: 90 days)
    and any role there already applied for (precheck-duplicate.mjs)."""
    company, title = _key(analysis.company), _key(analysis.job_title)
    reposts, applied = [], []
    if not company:
        return {"reposts": reposts, "applied": applied}
    saved_on = analysis.created_at.date() if getattr(analysis, "created_at", None) else None
    for other in others:
        if other.pk == analysis.pk or _key(other.company) != company:
            continue
        other_on = other.created_at.date() if getattr(other, "created_at", None) else None
        payload = other.extracted_payload if isinstance(other.extracted_payload, dict) else {}
        stage = ((payload.get("application") or {}).get("stage") if isinstance(payload.get("application"), dict) else "") or ""
        same_role = title and _key(other.job_title) == title
        if (same_role and other.job_url and other.job_url != analysis.job_url and other_on and saved_on and other_on != saved_on
                and abs((saved_on - other_on).days) <= 90):
            reposts.append({"id": other.pk, "on": other_on.isoformat(), "url": other.job_url})
        if stage in APPLIED:
            applied.append({"id": other.pk, "title": other.job_title or "Role", "stage": stage})
    return {"reposts": reposts, "applied": applied}


def company_record(analysis, others) -> str:
    """What happened before at this company (company-history.mjs): facts from the owner's own tracker, never a verdict."""
    company, sent, answered = _key(analysis.company), 0, 0
    for other in others:
        payload = other.extracted_payload if isinstance(other.extracted_payload, dict) else {}
        application = payload.get("application") if isinstance(payload.get("application"), dict) else {}
        history = application.get("history") if isinstance(application.get("history"), list) else []
        stages = {step.get("stage") for step in history if isinstance(step, dict)}
        if company and other.pk != analysis.pk and _key(other.company) == company and "applied" in stages:
            sent += 1
            answered += bool(stages & {"responded", "assessment", "interview", "offer", "rejected", "hired"})
    return f"Your record with this company: {sent} earlier application{'' if sent == 1 else 's'}, {answered} answered (a rejection counts as an answer)." if sent else ""
