"""More Career Ops application workflows for one saved job: ATS check, LinkedIn note, negotiation points, all-in pay, interview
prep plan and calendar files. All deterministic: no AI, nothing sent, nothing stored.

Adapted from career-ops (https://github.com/career-ops-hq/career-ops, commit 7e3cf45b, MIT License, Copyright (c) 2026
Santiago Fernández de Valderrama): modes/ats.md and verify-ats.mjs, modes/contacto.md, negotiation-roi.mjs and the negotiation
scripts, all-in-comp.mjs, modes/interview/plan, plan-ics.mjs and ics-interview.mjs. No upstream code is copied.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from textwrap import shorten
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .application_kit import _evidence, _facts, _years, ats_text, ranked_achievements

# ---- ATS check (verify-ats.mjs): what can be judged from the CV's own text -----------------------------------------------

HEADINGS = {
    "experience": re.compile(r"^\s*(?:professional\s+|work\s+)?(?:experience|employment(?:\s+history)?|work\s+history)\s*:?\s*$", re.I | re.M),
    "education": re.compile(r"^\s*(?:education|academic\s+(?:background|qualifications))\s*:?\s*$", re.I | re.M),
    "skills": re.compile(r"^\s*(?:(?:technical|key|core)\s+)?(?:skills|competencies|technologies)\s*:?\s*$", re.I | re.M),
}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
GLYPHS = re.compile(r"[☎✉✆📞📧📱🏠✆☏]")
DATE_STYLES = (("Mon YYYY", re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}\b", re.I)),
               ("MM/YYYY", re.compile(r"\b(?:0?[1-9]|1[0-2])/\d{4}\b")), ("YYYY-MM", re.compile(r"\b\d{4}-(?:0[1-9]|1[0-2])\b")))
RANGE = re.compile(r"(?:\b[a-z]{3,9}\.?\s+)?\b(?:19|20)\d{2}\s*(?:-|–|—|to)\s*(?:(?:[a-z]{3,9}\.?\s+)?(?:19|20)\d{2}|present|current|now)\b", re.I)


def ats_check(analysis, resume, profile) -> dict:
    """Score the checks an ATS parser cares about that the CV's extracted text can show, plus this job's keyword coverage."""
    payload, text, source = _evidence(resume, profile)
    if payload is None or not (text or "").strip():
        return {"available": False, "reason": "Upload your CV first; this check reads its text."}
    facts = _facts(analysis, payload)
    checks = [
        ("text", 15, len(text.strip()) >= 300, "The CV has real, selectable text.",
         "Very little text came out of your CV. An image-only or scanned CV cannot be read by an ATS."),
        ("headings", 20, all(p.search(text) for p in HEADINGS.values()), "Standard Experience, Education and Skills headings.",
         "Missing a standard heading: " + ", ".join(k.title() for k, p in HEADINGS.items() if not p.search(text))
         + ". ATS parsers split a CV by these words."),
        ("email", 15, bool(EMAIL.search(text)), "Your email is in the text.",
         "No email address in the text. Put it in the body, not a header, footer or image."),
    ]
    issues = []
    styles = [name for name, pattern in DATE_STYLES if pattern.search(text)]
    if len(styles) > 1:
        issues.append(f"Dates are written in more than one way ({', '.join(styles)}). Pick one, such as Jan 2020 – Mar 2023.")
    if GLYPHS.search(text):
        issues.append("Contact icons (☎, ✉ and similar) sit next to your details. Use plain words so an ATS can read them.")
    doubled = [line.strip() for line in text.splitlines() if len(RANGE.findall(line)) > 1][:3]
    if doubled:
        issues.append(f'Two date ranges on one line ("{doubled[0][:80]}"): two stints may read as one. Decide which bullets go under each.')
    score = sum(weight for _, weight, ok, _, _ in checks if ok)
    total = sum(weight for _, weight, _, _, _ in checks)
    words = text.casefold()
    wanted = list(dict.fromkeys(facts["terms"]))[:25]
    covered = [term for term in wanted if re.search(rf"(?<![a-z0-9]){re.escape(term.casefold())}(?![a-z0-9])", words)]
    return {"available": True, "score": round(100 * score / total), "checks": [
        {"key": key, "ok": ok, "detail": good if ok else bad} for key, _, ok, good, bad in checks], "issues": issues,
        "keywords": {"covered": covered, "missing": [t for t in wanted if t not in covered]},
        "not_checked": "Layout (columns, tables, text in images, fonts) cannot be judged from extracted text. ALFRED's own tailored "
                       "CV and printable page are single-column plain text, so they pass those.",
        "basis": "Career Ops ATS check, on your uploaded CV's text. Advisory only: nothing was changed. Keyword coverage is for "
                 "this job and never changes the score."}


# ---- LinkedIn note (contacto.md): three sentences per contact type, within LinkedIn's limit --------------------------------

NOTE_KINDS = {"recruiter": "Recruiter", "hiring_manager": "Hiring manager", "peer": "Someone on the team", "interviewer": "Your interviewer",
              "former_colleague": "A former colleague"}


def linkedin_note(analysis, resume, profile, *, kind: str, name: str = "", premium: bool = False) -> dict:
    if kind not in NOTE_KINDS:
        raise ValueError("Choose who the note is for.")
    payload, text, _ = _evidence(resume, profile)
    if payload is None:
        return {"available": False, "reason": "Upload your CV or save a career profile first."}
    facts = _facts(analysis, payload)
    first = " ".join(str(name or "").split())[:40] or "[name]"
    role, at = facts["title"], f" at {facts['company']}" if facts["company"] else ""
    skills = ", ".join(facts["matched"][:2]) or "[the main skill it asks for]"
    win = next(iter(ranked_achievements(text, facts["terms"], 1)), "")
    proof = shorten(win.rstrip("."), 110, placeholder="") if win else f"{_years(facts)} with {skills}"
    sentences = {
        "recruiter": [f"Hi {first}, I'm interested in the {role} role{at}.", f"I bring {_years(facts)} with {skills}.",
                      "Happy to share my CV if this fits what you need."],
        "hiring_manager": [f"Hi {first}, I saw your team is hiring a {role}.", f"One result of mine: {proof}.",
                           "Would love to hear how your team is approaching [a challenge from the posting]."],
        "peer": [f"Hi {first}, I liked [their post, talk or project].", f"I work on similar things with {skills}.",
                 "Would love to hear your take on [topic]."],
        "interviewer": [f"Hi {first}, I enjoyed reading about [something from their work].", f"I've worked on similar problems with {skills}.",
                        "Looking forward to our conversation on [date]."],
        "former_colleague": [f"Hi {first}, it's been a while since [where you worked together]!", f"I'm applying for the {role} role{at}; it fits my {skills} work.",
                             "Would you be willing to pass my name on, or tell me who to ask?"],
    }[kind]
    limit = 300 if premium else 200
    note = " ".join(sentences)
    if len(note) > limit:  # drop the middle sentence before cutting anything the person must fill in
        note = " ".join([sentences[0], sentences[2]])
    return {"available": True, "kind": kind, "label": NOTE_KINDS[kind], "text": note, "length": len(note), "limit": limit,
            "fits": len(note) <= limit, "notes": [
                f"{len(note)} of {limit} characters{'' if len(note) <= limit else ': too long, shorten it'}.",
                "Career Ops outreach note: fit, proof, then one ask. Fill in the brackets, then send it yourself on LinkedIn. "
                     "LinkedIn allows 200 characters on a free account and 300 on Premium. ALFRED never looks people up or sends anything."]}


# ---- Negotiation points (negotiation scripts, negotiation-roi.mjs) -------------------------------------------------------

def negotiation_points(analysis, resume, profile, brief: dict) -> dict:
    payload, text, _ = _evidence(resume, profile)
    if payload is None:
        return {"available": False, "reason": "Upload your CV or save a career profile first."}
    facts, brief = _facts(analysis, payload), brief or {}  # no triage brief saved yet
    proof = [line for line in ranked_achievements(text, facts["terms"], 6) if re.search(r"\d", line)][:3]
    floor = f"{brief.get('pay_currency')} {brief.get('pay_floor')}" if brief.get("pay_floor") else "[your target]"
    points = [
        {"when": "They ask for your number first", "say": f"I'm looking for a total package around {floor} for this scope. "
                                                          "Where does your range sit for it?"},
        {"when": "The offer is lower because of where you live",
         "say": "I'd like the pay to reflect the role and what I deliver in it, not my postcode. Can we look at the role's band instead?"},
        {"when": "You have another offer",
         "say": "I have another offer at [amount]. I'd rather join you; can you come closer to it?"},
        {"when": "Base pay cannot move",
         "say": "If base is fixed, can we look at a joining bonus, an earlier review date, more leave or learning budget?"},
    ]
    points += [{"when": "Showing your value", "say": f"One result from my work: {line.rstrip('.')}. I'd aim for the same impact here."} for line in proof]
    return {"available": True, "points": points,
            "basis": "Career Ops negotiation scripts. Value lines are copied from your CV and only those with a number are used. "
                     "Your target comes from your triage brief's pay floor. Nothing here is a salary estimate."}


# ---- All-in pay (all-in-comp.mjs): the same basis for an offer and the current job ---------------------------------------

PAY_PARTS = (("base", "Base pay"), ("bonus", "Bonus"), ("retirement", "Employer retirement contribution"), ("health", "Employer health cover"),
             ("equity", "Equity per year"), ("other", "Other cash benefits"), ("commute", "Yearly commuting cost"))


def _money(value, label) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        amount = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError(f"{label} must be a number.") from None
    if not amount.is_finite() or amount < 0 or amount >= Decimal("1e12"):
        raise ValueError(f"{label} must be zero or a positive yearly amount.")
    return amount.quantize(Decimal("0.01"))


def all_in_pay(offer: dict, current: dict, currency: str) -> dict:
    """Sum each package's yearly parts (commuting is subtracted). Same currency only: ALFRED converts nothing."""
    currency = str(currency or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Choose a three-letter currency, such as INR.")
    sides = {}
    for side, raw in (("offer", offer), ("current", current)):
        raw = raw if isinstance(raw, dict) else {}
        parts = {key: _money(raw.get(key), f"{label} ({side})") for key, label in PAY_PARTS}
        total = sum((v for k, v in parts.items() if k != "commute"), Decimal("0")) - parts["commute"]
        sides[side] = {"parts": {k: str(v) for k, v in parts.items()}, "total": str(total)}
    if Decimal(sides["offer"]["parts"]["base"]) <= 0:
        raise ValueError("Enter the offer's base pay.")
    gap = Decimal(sides["offer"]["total"]) - Decimal(sides["current"]["total"])
    current = Decimal(sides["current"]["total"])
    return {"currency": currency, **sides, "gap": str(gap),
            "gap_percent": str((gap * 100 / current).quantize(Decimal("0.1"))) if current > 0 else None,
            "labels": dict(PAY_PARTS),
            "basis": "Yearly amounts you typed, added up; commuting cost is taken away. Both sides in one currency; ALFRED converts nothing. "
                     "Equity is counted at the value you gave, which may never be paid out."}


# ---- Interview prep plan and calendar files (interview/plan, plan-ics.mjs, ics-interview.mjs) ----------------------------

PLAN_STEPS = (
    ("Research the company", "Use the research checklist in Interview notes: what they build, recent news, who interviews."),
    ("Review the job's requirements", "Read the evaluation's block B and prepare one example for each critical requirement."),
    ("Write your STAR stories", "Draft or refresh Situation, Task, Action, Result stories in the story bank, each with a number."),
    ("Practise out loud", "Run a mock interview in Interview notes and save the round."),
    ("Prepare your questions", "Write three questions for them, including the role-clarity points the posting left out."),
)


def prep_plan(interview_at: datetime, now: datetime) -> dict:
    """Time blocks from now until the interview: one study block a day at 19:00, logistics the evening before, a warm-up an hour before."""
    if interview_at <= now:
        raise ValueError("Choose an interview time in the future.")
    if interview_at - now > timedelta(days=60):
        raise ValueError("Choose an interview within the next 60 days.")
    zone = interview_at.tzinfo
    evenings = [datetime.combine(now.date() + timedelta(days=n), time(19), zone) for n in range((interview_at.date() - now.date()).days)]
    slots = [e for e in evenings if e > now + timedelta(minutes=30) and e + timedelta(hours=2) < interview_at][-len(PLAN_STEPS):]
    blocks = []
    for n, slot in enumerate(slots):  # the five steps, split in order across the evenings that are left
        chunk = PLAN_STEPS[n * len(PLAN_STEPS) // len(slots):(n + 1) * len(PLAN_STEPS) // len(slots)]
        blocks.append({"title": " + ".join(t for t, _ in chunk), "detail": " ".join(d for _, d in chunk), "start": slot,
                       "minutes": 60 if len(chunk) == 1 else 90})
    evening = datetime.combine(interview_at.date() - timedelta(days=1), time(21), zone)
    if evening > now:
        blocks.append({"title": "Logistics", "detail": "Check the link or route, your CV copy, and the names of your interviewers.",
                       "start": evening, "minutes": 30})
    warm = interview_at - timedelta(hours=1)
    if warm > now:
        blocks.append({"title": "Warm-up", "detail": "Read your three best stories and your questions. Nothing new now.", "start": warm, "minutes": 30})
    return {"blocks": [{**b, "start": b["start"].isoformat()} for b in sorted(blocks, key=lambda b: b["start"])],
            "interview_at": interview_at.isoformat()}


def _ics_text(value: str) -> str:
    return re.sub(r"([,;\\])", r"\\\1", str(value)).replace("\n", "\\n")


def plan_ics(plan: dict, job_title: str, company: str, stamp: datetime) -> str:
    """RFC 5545 calendar text for the plan's blocks; times in UTC so every calendar reads them the same."""
    z = lambda moment: moment.astimezone(dt_timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ALFRED//Career prep plan//EN", "CALSCALE:GREGORIAN"]
    for n, block in enumerate(plan["blocks"]):
        start = datetime.fromisoformat(block["start"])
        lines += ["BEGIN:VEVENT", f"UID:alfred-prep-{z(start)}-{n}@alfred.local", f"DTSTAMP:{z(stamp)}", f"DTSTART:{z(start)}",
                  f"DTEND:{z(start + timedelta(minutes=block['minutes']))}",
                  f"SUMMARY:{_ics_text(ats_text(block['title'] + ': ' + job_title + (' at ' + company if company else '')))}",
                  f"DESCRIPTION:{_ics_text(ats_text(block['detail']))}", "END:VEVENT"]
    return "\r\n".join(lines + ["END:VCALENDAR"]) + "\r\n"


def _unfold(text: str) -> list[str]:
    return re.sub(r"\r?\n[ \t]", "", str(text or "")).splitlines()


def _when(name_params: str, value: str, default_zone) -> datetime | None:
    zone = re.search(r";TZID=([^;:]+)", name_params)
    try:
        if re.fullmatch(r"\d{8}T\d{6}Z", value):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt_timezone.utc)
        if re.fullmatch(r"\d{8}T\d{6}", value):
            return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=ZoneInfo(zone[1].strip('"')) if zone else default_zone)
    except (ValueError, ZoneInfoNotFoundError):
        return None
    return None


# panelist-roles.mjs: what each kind of interviewer usually asks about. The first match wins.
PANEL = (("Recruiter or HR", "fit, pay, notice period and logistics", re.compile(r"\b(?:recruit\w*|talent|hr|human resources|people (?:partner|operations))\b", re.I)),
         ("Privacy, legal or security", "how you protect data and follow rules", re.compile(r"\b(?:privacy|legal|counsel|compliance|risk|security)\b", re.I)),
         ("Manager", "what you delivered, priorities and how you work with people",
          re.compile(r"\b(?:head|director|manager|lead|vp|vice president|chief|founder|c[efpt]o)\b", re.I)),
         ("Peer", "depth in the craft: trade-offs, failures and how you decide",
          re.compile(r"\b(?:engineer|developer|analyst|scientist|designer|architect|specialist|consultant)\b", re.I)))
NAMED = re.compile(r"\b([A-Z][\w'’.-]+(?:[ \t]+[A-Z][\w'’.-]+){1,3})[ \t]*(?:[-–—|(]|,)[ \t]*([^\n,;|()]{2,60})")


def panel(text: str) -> list:
    """People an invite names with a job title, and what that kind of interviewer usually asks. No lookup of anyone."""
    found = {}
    for name, title in NAMED.findall(str(text or "")):
        role = next(((label, asks) for label, asks, pattern in PANEL if pattern.search(title)), None)
        if role and name not in found and not any(pattern.search(name) for _, _, pattern in PANEL):
            found[name] = {"name": name[:80], "title": " ".join(title.split()), "role": role[0], "asks": role[1]}
    return list(found.values())[:8]


def read_invite(ics: str, default_zone) -> dict:
    """The first event in a pasted .ics invite: start, end, title, place, meeting link and who is invited. Nothing is stored."""
    if len(str(ics or "")) > 200_000 or "BEGIN:VEVENT" not in str(ics or ""):
        raise ValueError("Paste the text of an .ics calendar invite.")
    lines = _unfold(ics)
    start_at = lines.index(next(line for line in lines if line.strip() == "BEGIN:VEVENT"))
    event, attendees = {}, []
    for line in lines[start_at + 1:]:
        if line.strip() == "END:VEVENT":
            break
        head, _, value = line.partition(":")
        name = head.split(";", 1)[0].upper()
        if name == "ATTENDEE":
            cn = re.search(r";CN=\"?([^\";:]+)", head)
            role = re.search(r";ROLE=([A-Z-]+)", head)
            attendees.append({"name": " ".join((cn[1] if cn else value.replace("mailto:", "")).split())[:80],
                              "optional": bool(role and role[1] == "OPT-PARTICIPANT")})
        elif name in {"DTSTART", "DTEND"}:
            event[name] = _when(head, value.strip(), default_zone)
        elif name in {"SUMMARY", "LOCATION", "URL", "DESCRIPTION"} and name not in event:
            event[name] = value.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";")
    start = event.get("DTSTART")
    if start is None:
        raise ValueError("The invite has no start time ALFRED can read.")
    link = event.get("URL") or next(iter(re.findall(r"https://[^\s<>\"]+", event.get("DESCRIPTION", "") + " " + event.get("LOCATION", ""))), "")
    end = event.get("DTEND")
    return {"start": start.isoformat(), "end": end.isoformat() if end else "", "minutes": int((end - start).total_seconds() // 60) if end else None,
            "title": ats_text(event.get("SUMMARY", ""))[:200], "location": ats_text(event.get("LOCATION", ""))[:200],
            "link": link[:500], "attendees": attendees[:20],
            "panel": panel("\n".join([event.get("SUMMARY", ""), event.get("DESCRIPTION", ""), *(a["name"] for a in attendees)]))}
