"""The owner's own application records: added by hand, imported from another tracker's CSV, downloaded, corrected, and found again
before the same job is saved twice.

Adapted from career-ops (https://github.com/career-ops-hq/career-ops, commit bbbdcc62, MIT License, Copyright (c) 2026
Santiago Fernández de Valderrama): import-tracker.mjs (column names, stage words, date reading, one posting is one row),
url-key.mjs and precheck-duplicate.mjs. Independently written; no upstream code is copied. An uploaded file is read, never kept.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit

from django.utils import timezone

from alfred_ai.services.public_http import normalized_link

from ..models import CareerJobAnalysis
from .application_tracker import STAGES, _clean, apply_change
from .job_intelligence import JobPostingSnapshot, job_intelligence
from .posting_checks import _key

OWN_ENTRY = "own_record"  # source_document_name of a record with no posting behind it; never "the latest job analysis"
MAX_ROWS, MAX_CHARS, NOTES_LIMIT = 500, 2_000_000, 4000

COLUMNS = {
    "company": ("company", "company name", "employer", "organization", "organisation"),
    "title": ("role", "job title", "title", "position", "job position", "position title", "job"),
    "stage": ("status", "stage", "list", "application status", "job status"),
    "on": ("date applied", "applied date", "applied on", "application date", "applied", "date", "created at", "date added", "date saved"),
    "url": ("url", "job url", "job link", "posting link", "posting url", "link", "apply url"),
    "location": ("location", "job location"),
    "notes": ("notes", "note", "comments"),
}
NOT_APPLIED = {"bookmarked", "wishlist", "saved", "interested", "applying", "to apply", "not applied"}
STAGE_WORDS = {**{stage: stage for stage in STAGES}, "": "applied", "submitted": "applied", "screen": "responded", "phone screen": "responded",
               "recruiter screen": "responded", "interviewing": "interview", "final round": "interview", "negotiating": "offer",
               "offer received": "offer", "accepted": "hired", "not selected": "rejected", "declined": "rejected", "no response": "discarded",
               "ghosted": "discarded", "withdrawn": "discarded", "archived": "discarded"}
TRACKING = re.compile(r"^(?:utm_\w+|gh_src|trackingid|refid|trk|lever-source(?:\[\])?|lever-origin)$", re.I)
SLASH_DATE = re.compile(r"(\d{1,2})([/.])(\d{1,2})[/.](\d{4})(?:[ T,].*)?")


def url_key(url) -> str:
    """One posting's link without the parts that only say where it was clicked."""
    parts = urlsplit(normalized_link(str(url or "")))
    if not parts.hostname:
        return ""
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING.match(k)))
    return f"{parts.hostname.removeprefix('www.')}{parts.path.rstrip('/')}?{query}#{parts.fragment}"


def saved_urls(user) -> set:
    return {url_key(url) for url in CareerJobAnalysis.objects.filter(user=user).values_list("job_url", flat=True)} - {""}


def saved_job(user, url) -> CareerJobAnalysis | None:
    key = url_key(url)
    return next((job for job in CareerJobAnalysis.objects.filter(user=user).exclude(job_url="").order_by("-created_at", "-id")
                 .only("id", "job_url", "company", "job_title", "created_at") if url_key(job.job_url) == key), None) if key else None


def _text(value, limit: int, label: str, *, required=False) -> str:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    text = " ".join(str(value or "").split()) if limit < NOTES_LIMIT else str(value or "").strip()
    if required and not text:
        raise ValueError(f"{label} is needed.")
    if len(text) > limit:
        raise ValueError(f"{label} can have at most {limit:,} characters.")
    return text


def _link(value) -> str:
    text = _text(value, 2000, "The job link")
    if text and not normalized_link(text):
        raise ValueError("The job link must start with https://")
    return text


def _create(user, fields: dict, *, today: date, resume_payload: dict, resume_source: dict) -> CareerJobAnalysis:
    # A later stage means the job was applied for; the file or the form gives one date, so both steps carry it.
    steps = [fields["stage"]] if fields["stage"] in ("evaluated", "applied") else ["applied", fields["stage"]]
    application = None
    for stage in steps:
        application = apply_change(application, {"stage": stage, "on": fields["on"]}, today=today)
    snapshot = JobPostingSnapshot(source_name="Added by you", job_url=fields["url"], apply_url="", company=fields["company"], title=fields["title"],
                                  location=fields["location"], description="", required_skills=[], experience_years=0.0, source_kind=OWN_ENTRY)
    fit = job_intelligence.compare_resume_to_job(resume_payload, snapshot, resume_source=resume_source)  # says "unavailable": no posting
    return CareerJobAnalysis.objects.create(
        user=user, source_name=snapshot.source_name, source_document_name=OWN_ENTRY, job_url=fields["url"], company=fields["company"],
        job_title=fields["title"], location=fields["location"], parser_status="parsed", parse_confidence=1, fit_score=0,
        summary="Added by you, with no job description. Its fit was not checked.",
        extracted_payload={"source_kind": OWN_ENTRY, "resume_payload": resume_payload, "fit": fit, "application": application,
                           "owner_notes": fields["notes"],
                           "job_snapshot": {"title": fields["title"], "company": fields["company"], "location": fields["location"],
                                            "required_skills": [], "experience_years": 0.0, "source_kind": OWN_ENTRY}})


def _duplicate(fields: dict, by_url: dict, by_role: dict):
    """The same link, or the same company and role unless both have a different link."""
    key = url_key(fields["url"])
    if key and key in by_url:
        return by_url[key]
    return next((found for other, found in by_role.get((_key(fields["company"]), _key(fields["title"])), []) if not (key and other)), None)


def _index(rows) -> tuple[dict, dict]:
    by_url, by_role = {}, {}
    for found, company, title, url in rows:
        _remember(by_url, by_role, found, company, title, url)
    return by_url, by_role


def _remember(by_url, by_role, found, company, title, url):
    key = url_key(url)
    if key:
        by_url[key] = found
    by_role.setdefault((_key(company), _key(title)), []).append((key, found))


def _existing(user) -> tuple[dict, dict]:
    return _index(CareerJobAnalysis.objects.filter(user=user).values_list("id", "company", "job_title", "job_url"))


def add(user, data: dict, *, today: date, **resume) -> CareerJobAnalysis:
    stage = str(data.get("stage") or "applied")
    if stage not in STAGES:
        raise ValueError("Choose a stage from the list.")
    fields = {"company": _text(data.get("company"), 180, "The company", required=True), "title": _text(data.get("job_title"), 180, "The role", required=True),
              "location": _text(data.get("location"), 180, "The place"), "url": _link(data.get("job_url")), "stage": stage,
              "on": str(data.get("on") or today.isoformat()), "notes": _text(data.get("notes"), NOTES_LIMIT, "Your notes")}
    if _duplicate(fields, *_existing(user)):
        raise ValueError(f"You already have {fields['title']} at {fields['company']} in your applications.")
    return _create(user, fields, today=today, **resume)


def edit(analysis, data: dict) -> dict:
    """The model fields to save after the owner corrects a record or writes notes. The posting's own text is never changed."""
    payload = dict(analysis.extracted_payload)
    changes = {}
    for name, label in (("company", "The company"), ("job_title", "The role"), ("location", "The place")):
        if name in data:
            changes[name] = _text(data[name], 180, label, required=name != "location")
    if "job_url" in data:
        changes["job_url"] = _link(data["job_url"])
    if "notes" in data:
        payload["owner_notes"] = _text(data["notes"], NOTES_LIMIT, "Your notes")
    elif not changes:
        raise ValueError("Send something to change.")
    if isinstance(payload.get("job_snapshot"), dict):  # drafts and a re-check read the corrected names
        renamed = {"job_title": "title", "company": "company", "location": "location"}
        payload["job_snapshot"] = {**payload["job_snapshot"], **{renamed[k]: v for k, v in changes.items() if k in renamed}}
    return {**changes, "extracted_payload": payload}


# ---- import ---------------------------------------------------------------------------------------------------------------

def read_date(raw, day_first: bool) -> str:
    text = " ".join(str(raw or "").split())
    if found := re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T]|$)", text):
        numbers = (found[1], found[2], found[3])
    elif found := SLASH_DATE.fullmatch(text):
        numbers = (found[4], found[3], found[1]) if day_first else (found[4], found[1], found[3])
    else:
        named = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b", r"\1", re.sub(r"^[A-Za-z]{3,9}day,?\s+|^(?:mon|tue|wed|thu|fri|sat|sun),?\s+", "", text, flags=re.I))
        for shape in ("%d %b %Y", "%d %B %Y", "%d-%b-%Y", "%b %d %Y", "%B %d %Y"):
            try:
                return datetime.strptime(named.replace(",", ""), shape).date().isoformat()
            except ValueError:
                continue
        return ""
    try:
        return date(*map(int, numbers)).isoformat()
    except ValueError:
        return ""


def _day_first(values) -> bool:
    found = [m for m in (SLASH_DATE.fullmatch(" ".join(str(v or "").split())) for v in values) if m]
    day, month = any(int(m[1]) > 12 or m[2] == "." for m in found), any(int(m[3]) > 12 for m in found)
    if day and month:
        raise ValueError("The date column mixes day/month/year and month/day/year. Make them one format and choose the file again.")
    return day


def plan(raw: str, user, *, today: date, day_first: bool | None = None) -> dict:
    """What an import would do, row by row. Nothing is saved here."""
    raw = str(raw or "").lstrip("\ufeff")
    if len(raw) > MAX_CHARS:
        raise ValueError("That file is too large. Export only your applications.")
    first = next((line for line in raw.splitlines() if line.strip()), "")
    try:
        table = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(raw), delimiter=max(",;\t", key=first.count))]
    except csv.Error:
        raise ValueError("That file could not be read as a CSV spreadsheet.") from None
    table = [(number, row) for number, row in enumerate(table, 1) if any(row)]
    if len(table) < 2:
        raise ValueError("The file has no applications in it.")
    if len(table) - 1 > MAX_ROWS:
        raise ValueError(f"Import at most {MAX_ROWS} applications at a time.")
    header = [" ".join(cell.casefold().split()) for cell in table[0][1]]
    at = {field: next((header.index(name) for name in names if name in header), None) for field, names in COLUMNS.items()}
    if at["company"] is None or at["title"] is None:
        raise ValueError("The file needs a Company column and a Role column. It has: " + ", ".join(c for c in table[0][1] if c)[:300] + ".")

    def cell(row, field):
        value = row[at[field]] if at[field] is not None and at[field] < len(row) else ""
        return value[1:] if re.match(r"'[=+\-@]", value) else value  # undo the guard a download adds
    slashes = any(SLASH_DATE.fullmatch(cell(row, "on")) for _, row in table[1:])
    guessed = _day_first([cell(row, "on") for _, row in table[1:]])
    day_first = guessed if day_first is None else day_first
    tracked, seen, rows = _existing(user), ({}, {}), []
    for number, row in table[1:]:
        word = " ".join(cell(row, "stage").casefold().split())
        when = read_date(cell(row, "on"), day_first)
        url = cell(row, "url") if normalized_link(cell(row, "url")) else ""
        fields = {"row": number, "company": " ".join(cell(row, "company").split())[:180], "title": " ".join(cell(row, "title").split())[:180],
                  "location": " ".join(cell(row, "location").split())[:180], "url": url, "stage": STAGE_WORDS.get(word, ""),
                  "undated": not when or when > today.isoformat(), "said": cell(row, "stage")[:60], "notes": cell(row, "notes")[:NOTES_LIMIT - 100]}
        fields["on"] = today.isoformat() if fields["undated"] else when
        fields["outcome"] = ("incomplete" if not fields["company"] or not fields["title"] else "not_applied" if word in NOT_APPLIED
                             else "unknown_stage" if not fields["stage"] else "tracked" if _duplicate(fields, *tracked)
                             else "repeat" if _duplicate(fields, *seen) else "import")
        if fields["outcome"] == "import":
            _remember(*seen, number, fields["company"], fields["title"], url)
        rows.append(fields)
    return {"rows": rows, "day_first": day_first, "slash_dates": slashes,
            "counts": {name: sum(r["outcome"] == name for r in rows) for name in ("import", "tracked", "repeat", "not_applied", "unknown_stage", "incomplete")}}


def import_rows(user, planned: dict, *, today: date, **resume) -> int:
    rows = [row for row in planned["rows"] if row["outcome"] == "import"]
    for row in rows:
        note = "Imported; the file gave no usable date, so today's was used." if row["undated"] else "Imported."
        _create(user, {**row, "notes": f"{row['notes']}\n{note}".strip()}, today=today, **resume)
    return len(rows)


# ---- download -------------------------------------------------------------------------------------------------------------

def to_csv(analyses) -> str:
    """Every application as a spreadsheet that this page can also import again."""
    # A cell that starts like a formula would run in a spreadsheet program; the company and role come from other people's pages.
    safe = lambda value: f"'{value}" if str(value)[:1] in ("=", "+", "-", "@", "\t", "\r") else str(value)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Company", "Role", "Location", "Status", "Date Applied", "Last Step", "URL", "Notes"])
    for analysis in analyses:
        payload = analysis.extracted_payload if isinstance(analysis.extracted_payload, dict) else {}
        record = _clean(payload.get("application"))
        applied = next((step["on"] for step in record["history"] if step["stage"] == "applied"), "")
        writer.writerow([safe(value) for value in (analysis.company, analysis.job_title, analysis.location, (record["stage"] or "evaluated").capitalize(),
                         applied, record["history"][-1]["on"] if record["history"] else "", analysis.job_url, payload.get("owner_notes") or "")])
    return "\ufeff" + out.getvalue()
