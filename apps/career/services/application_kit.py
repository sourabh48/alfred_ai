"""Career Ops application workflows, rewritten in Python for ALFRED.

Adapted from career-ops (https://github.com/career-ops-hq/career-ops, commit 775861b, MIT License,
Copyright (c) 2026 Santiago Fernandez de Valderrama): modes triage, text/ats, cover, email, offer-prep
and patterns. No upstream code is copied. Everything here is deterministic and read-only apart from the
saved triage result: no model, no network, and nothing is sent, submitted or applied for here
(sending after the owner's review of each email lives in application_send.py).
Every CV, letter and email line comes from the owner's own CV and the saved job match; gaps stay placeholders.
"""
import re
import unicodedata
from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import quote_plus, urlsplit

SALARY_ANNUAL_MULTIPLIERS = {"year": 1, "month": 12, "week": 52, "day": 260, "hour": 2080}

# triage.md: role (archetype) 35 %, pay 25 %, location 25 %, CV match 15 %; unknown terms drop out and the
# rest are rescaled; -0.5 per soft red flag; a hard disqualifier caps the score at 2.5.
TRIAGE_WEIGHTS = {"role": Decimal("0.35"), "pay": Decimal("0.25"), "location": Decimal("0.25"), "cv_match": Decimal("0.15")}
TRIAGE_PASS_MIN, TRIAGE_MAYBE_FLOOR, HARD_DQ_CAP, RED_FLAG_PENALTY = Decimal("3.5"), Decimal("3.0"), Decimal("2.5"), Decimal("0.5")
ROLE_FILLER = {"senior", "junior", "lead", "staff", "principal", "sr", "jr", "head", "of", "and", "the", "i", "ii", "iii", "iv", "-", "/", "&"}
BRIEF_LISTS = ("target_roles", "locations", "hard_dq", "red_flags", "priority_companies")


def _text(value, limit=80) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, str) else ""


def clean_brief(raw) -> dict:
    """Validate the owner's triage brief (career-ops _brief.md): short phrase lists, a pay floor and remote choice."""
    if not isinstance(raw, dict):
        raise ValueError("Send a triage brief.")
    brief = {}
    for key in BRIEF_LISTS:
        items = raw.get(key) or []
        if isinstance(items, str):
            items = items.split(",")
        if not isinstance(items, list) or len(items) > 20:
            raise ValueError(f"{key.replace('_', ' ').capitalize()} must be a list of up to 20 phrases.")
        brief[key] = list(dict.fromkeys(item for item in (_text(entry) for entry in items) if item))
    floor = raw.get("pay_floor")
    brief["pay_floor"], brief["pay_currency"] = "", ""
    if floor not in (None, ""):
        try:
            amount = Decimal(str(floor).replace(",", ""))
        except InvalidOperation:
            raise ValueError("Pay floor must be a number.")
        if not amount.is_finite() or amount <= 0 or amount >= Decimal("1e12"):
            raise ValueError("Pay floor must be a positive yearly amount.")
        currency = _text(raw.get("pay_currency"), 3).upper()
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ValueError("Choose the pay floor's three-letter currency, such as INR.")
        brief["pay_floor"], brief["pay_currency"] = str(amount.quantize(Decimal("0.01"))), currency
    if not isinstance(raw.get("remote_ok", False), bool):
        raise ValueError("Remote choice must be true or false.")
    brief["remote_ok"] = raw.get("remote_ok", False)
    return brief


def _payload(analysis) -> dict:
    return analysis.extracted_payload if isinstance(analysis.extracted_payload, dict) else {}


def _role_tokens(value: str) -> set[str]:
    return {token for token in re.split(r"[^a-z0-9+#]+", value.casefold()) if token and token not in ROLE_FILLER}


def _band(percent) -> int:
    return 5 if percent >= 80 else 4 if percent >= 65 else 3 if percent >= 50 else 2 if percent >= 35 else 1


def annual_posted_pay(snapshot: dict):
    """Posted range as yearly Decimals, or None when the posting states no pay."""
    try:
        low, high = Decimal(str(snapshot.get("salary_min") or 0)), Decimal(str(snapshot.get("salary_max") or 0))
    except InvalidOperation:
        return None
    if not (low.is_finite() and high.is_finite()) or (low <= 0 and high <= 0):
        return None
    multiplier = SALARY_ANNUAL_MULTIPLIERS.get((snapshot.get("salary_period") or "year").lower(), 1)
    low, high = (low or high) * multiplier, (high or low) * multiplier
    return {"min": low, "max": high, "currency": (snapshot.get("salary_currency") or "").upper(),
            "period_stated": bool(snapshot.get("salary_period"))}


REMOTE_REFUSED_BEFORE = re.compile(r"\b(?:not(?! only)|no|non|never|without|cannot|isn['’]t)\W+(?:(?:a|an|any|fully|currently|be|offer|offering|support|allow|provide)\s+){0,3}$", re.I)
REMOTE_REFUSED_AFTER = re.compile(r"(?:\s+\w+){0,2}?\s+(?:(?:is|are)\s+unavailable|(?:(?:is\s+|are\s+)?not|isn['’]t|aren['’]t)\s+(?:currently\s+)?"
                                  r"(?:available|possible|allowed|offered|supported|permitted|provided|an\s+option))\b", re.I)
REMOTE_ANSWERED_NO = re.compile(r"\bremote(?:\s+\w+)?\s*[:?]\s*no\s*(?=$|[.,;|)\n])", re.I)


def offers_remote(text: str) -> bool:
    """Whether a posting offers remote work; "not a remote role" and "remote work is not available" do not."""
    parts = re.split(r"[.!?,;:|(\n•–—]|\s-\s", REMOTE_ANSWERED_NO.sub(" ", text))
    return any(not REMOTE_REFUSED_BEFORE.search(part[:found.start()]) and not REMOTE_REFUSED_AFTER.match(part[found.end():])
               for part in parts for found in re.finditer(r"\bremote\b", part, re.I))


def has_phrase(text: str, phrase: str) -> bool:
    """Whole words, a plural too: "intern" is not in "international"."""
    return bool(re.search(rf"(?<!\w){re.escape(phrase.casefold())}s?(?!\w)", text.casefold()))


def triage(analysis, brief: dict, *, profile_role: str = "", today: date) -> dict:
    payload = _payload(analysis)
    snapshot = payload.get("job_snapshot") if isinstance(payload.get("job_snapshot"), dict) else {}
    fit = payload.get("fit") if isinstance(payload.get("fit"), dict) else {}
    jd = " ".join(str(analysis.extracted_text or "").split()).casefold()
    title = (analysis.job_title or snapshot.get("title") or "").strip()
    dims = []

    targets = brief["target_roles"] or ([profile_role] if profile_role and profile_role.casefold() != "profile pending" else [])
    if not targets or not title:
        dims.append(("role", None, "No target role or job title to compare."))
    elif any(target.casefold() in title.casefold() for target in targets):
        dims.append(("role", 5, f"Title matches a target role ({title})."))
    elif any(_role_tokens(target) & _role_tokens(title) for target in targets):
        dims.append(("role", 3, f"Title is adjacent to a target role ({title})."))
    else:
        dims.append(("role", 1, f"Title does not match a target role ({title})."))

    posted = annual_posted_pay(snapshot)
    if not brief["pay_floor"]:
        dims.append(("pay", None, "No pay floor set, so pay is left out."))
    elif posted is None:
        dims.append(("pay", None, "The posting states no pay, so pay is left out; nothing was estimated."))
    elif not posted["period_stated"]:
        dims.append(("pay", None, "The posting does not say whether its pay is monthly or yearly, so pay is left out."))
    elif posted["currency"] != brief["pay_currency"]:
        dims.append(("pay", None, f"Posted pay is in {posted['currency'] or 'an unstated currency'}, not {brief['pay_currency']}; no conversion is used, so pay is left out."))
    else:
        floor = Decimal(brief["pay_floor"])
        score = 5 if posted["min"] >= floor else 3 if posted["max"] >= floor else 1
        dims.append(("pay", score, f"Posted {posted['currency']} {posted['min']:,.0f}-{posted['max']:,.0f} a year against your floor {floor:,.0f}."))

    location = (analysis.location or snapshot.get("location") or "").strip()
    remote = offers_remote(f"{location}\n{analysis.extracted_text or ''}")  # each line is its own statement
    if not location and not remote:
        dims.append(("location", None, "The posting states no location, so location is left out."))
    elif any(place.casefold() in location.casefold() for place in brief["locations"]):
        dims.append(("location", 5, f"Location {location} is one you accept."))
    elif remote and brief["remote_ok"]:
        dims.append(("location", 4, "Remote is mentioned; check that your country is eligible before applying."))
    elif not brief["locations"] and not brief["remote_ok"]:
        dims.append(("location", None, "No accepted locations set, so location is left out."))
    else:
        dims.append(("location", 1, f"Location {location or 'remote'} is not one you accept."))

    matched, missing = fit.get("matched_skills") or [], fit.get("missing_skills") or []
    if isinstance(fit.get("fit_score"), (int, float)):
        dims.append(("cv_match", _band(fit["fit_score"]), f"Saved job match fit {fit['fit_score']:.0f}%."))
    elif matched or missing:
        share = 100 * len(matched) / (len(matched) + len(missing))
        dims.append(("cv_match", _band(share), f"{len(matched)} of {len(matched) + len(missing)} listed terms are on your CV (overall fit unavailable)."))
    else:
        dims.append(("cv_match", None, "No saved job match terms, so CV match is left out."))

    hard = [phrase for phrase in brief["hard_dq"] if has_phrase(jd, phrase)]
    flags = [phrase for phrase in brief["red_flags"] if has_phrase(jd, phrase)]
    priority = bool(analysis.company) and any(name.casefold() == analysis.company.casefold() for name in brief["priority_companies"])
    known = [(key, Decimal(score)) for key, score, _ in dims if score is not None]
    result = {
        "dimensions": [{"key": key, "score": score, "weight": float(TRIAGE_WEIGHTS[key]), "reason": reason} for key, score, reason in dims],
        "hard_dq": hard, "red_flags": flags, "priority": priority, "brief": brief, "scored_on": today.isoformat(),
        "basis": "Triage formula on your brief and the saved job match. A filter for your time, not a hiring prediction.",
    }
    if not known:
        return {**result, "score": None, "verdict": "UNAVAILABLE", "reason": "No dimension could be scored; set a brief and run a job match."}
    weight = sum(TRIAGE_WEIGHTS[key] for key, _ in known)
    score = sum(TRIAGE_WEIGHTS[key] * value for key, value in known) / weight - RED_FLAG_PENALTY * len(flags)
    score = max(Decimal(0), min(Decimal(5), score))
    if hard:
        score = min(score, HARD_DQ_CAP)
    score = score.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    verdict = "PASS" if priority or score >= TRIAGE_PASS_MIN else "MARGINAL" if score >= TRIAGE_MAYBE_FLOOR else "FAIL"
    reason = ("Priority company." if priority else "") + (f" Hard disqualifier: {', '.join(hard)}." if hard else "") + \
        (f" Red flags: {', '.join(flags)}." if flags else "")
    return {**result, "score": float(score), "verdict": verdict, "reason": reason.strip() or "Scored from the dimensions below."}


# ---------- CV-grounded writing ----------
ACTION_VERBS = ("led", "built", "designed", "delivered", "launched", "reduced", "increased", "improved", "managed",
                "created", "developed", "automated", "migrated", "owned", "shipped", "implemented", "scaled", "cut",
                "grew", "drove", "mentored", "negotiated", "established", "optimised", "optimized", "saved")
SECTION_HEADINGS = {
    "experience": ("experience", "work experience", "professional experience", "employment", "employment history", "work history"),
    "projects": ("projects", "key projects", "selected projects"),
    "education": ("education", "academic background", "qualifications"),
    "certifications": ("certifications", "certificates", "licenses", "licences"),
}
ATS_REPLACEMENTS = {"—": "-", "–": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "•": "-",
                    "▪": "-", "●": "-", " ": " ", "…": "..."}
BULLET_RE = re.compile(r"^[\-\*•▪●‣⁃>·]+\s*")


def ats_text(value: str) -> str:
    for old, new in ATS_REPLACEMENTS.items():
        value = value.replace(old, new)
    return value


def _cv_lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in (text or "").splitlines() if line.strip()]


def achievement_lines(text: str) -> list[str]:
    """Verbatim CV lines that state a result: a number, or an action verb at the start."""
    found = []
    for line in _cv_lines(text):
        body = BULLET_RE.sub("", line)
        if not 25 <= len(body) <= 300 or "@" in body:
            continue
        first = body.split(" ", 1)[0].casefold().rstrip(",.")
        # Years and month/year dates mark role headers, not results.
        numbers = re.sub(r"\b(?:19|20)\d{2}\b|\b\d{1,2}/\d{2,4}\b", "", body)
        if re.search(r"\d", numbers) or first in ACTION_VERBS:
            found.append(ats_text(body))
    return list(dict.fromkeys(found))


def _relevance(line: str, terms: list[str]) -> int:
    lowered = line.casefold()
    return sum(1 for term in terms if term and re.search(rf"(?<![a-z0-9]){re.escape(term.casefold())}(?![a-z0-9])", lowered))


def ranked_achievements(text: str, terms: list[str], limit: int) -> list[str]:
    lines = achievement_lines(text)
    ranked = sorted(enumerate(lines), key=lambda pair: (-_relevance(pair[1], terms), pair[0]))
    return [line for _, line in ranked[:limit]]


def cv_sections(text: str) -> dict:
    """Standard sections copied verbatim from the CV text, keyed by heading family."""
    sections, current = {}, None
    for line in _cv_lines(text):
        heading = line.casefold().rstrip(":").strip()
        family = next((key for key, names in SECTION_HEADINGS.items() if heading in names), None)
        if family:
            current = family
            sections.setdefault(current, [])
            continue
        if current and re.fullmatch(r"[A-Za-z &/]{3,40}:?", line) and line.isupper():
            current = None  # an unrecognised upper-case heading ends the copied section
            continue
        if current:
            sections[current].append(ats_text(line))
    return {key: lines for key, lines in sections.items() if lines}


def _evidence(resume, profile):
    """The CV a draft is built from: latest upload, else the manual profile (no CV text then)."""
    if resume is not None:
        payload = resume.extracted_payload if isinstance(resume.extracted_payload, dict) else {}
        return payload, resume.extracted_text or "", {"kind": "resume_upload", "record_id": resume.pk, "label": resume.file_name,
                                                      "parser_status": resume.parser_status}
    if profile is not None:
        payload = {"role": profile.role, "experience_years": profile.experience_years,
                   "skills": [item.strip() for item in (profile.skills or "").split(",") if item.strip()]}
        return payload, "", {"kind": "manual_profile", "record_id": profile.pk, "label": "Manual career profile", "parser_status": "user_declared"}
    return None, "", None


def _facts(analysis, payload: dict) -> dict:
    snapshot = _payload(analysis).get("job_snapshot") or {}
    fit = _payload(analysis).get("fit") or {}
    skills = [item for item in payload.get("skills") or [] if isinstance(item, str) and item.strip()]
    wanted = [item for item in snapshot.get("required_skills") or [] if isinstance(item, str)]
    have = {skill.casefold() for skill in skills}
    matched = [term for term in wanted if term.casefold() in have] or [item for item in fit.get("matched_skills") or [] if isinstance(item, str)]
    missing = [term for term in wanted if term.casefold() not in have] or [item for item in fit.get("missing_skills") or [] if isinstance(item, str)]
    try:
        years = float(payload.get("experience_years"))
        years = years if years > 0 else None
    except (TypeError, ValueError):
        years = None
    role = (payload.get("role") or "").strip()
    return {
        "title": analysis.job_title or snapshot.get("title") or "this role",
        "company": analysis.company or snapshot.get("company") or "",
        "location": analysis.location or snapshot.get("location") or "",
        "role": "" if role.casefold() == "profile pending" else role,
        "years": years, "current_company": (payload.get("current_company") or "").strip(),
        "skills": skills, "matched": matched, "missing": missing,
        "contact": " | ".join(item for item in [payload.get("email") or "", payload.get("phone") or "", *(payload.get("links") or [])[:3]] if item),
        "terms": list(dict.fromkeys([*wanted, *matched, *_role_tokens(analysis.job_title or "")])),
    }


def _years(facts) -> str:
    return f"{facts['years']:g} years" if facts["years"] else "[years of experience]"


def tailored_cv(analysis, resume, profile) -> dict:
    payload, text, source = _evidence(resume, profile)
    if payload is None:
        return {"available": False, "reason": "Upload your CV or save a career profile first."}
    facts = _facts(analysis, payload)
    ordered = [skill for skill in facts["skills"] if skill.casefold() in {term.casefold() for term in facts["matched"]}]
    ordered += [skill for skill in facts["skills"] if skill not in ordered]
    lines = ["[Your name]"] + ([facts["contact"]] if facts["contact"] else ["[email | phone | city]"])
    summary = f"{facts['role'] or '[Your current role]'} with {_years(facts)} of experience"
    summary += f", most recently at {facts['current_company']}." if facts["current_company"] else "."
    if facts["matched"]:
        summary += f" Skills relevant to this role: {', '.join(facts['matched'][:5])}."
    lines += ["", "PROFESSIONAL SUMMARY", summary, "", "SKILLS", ", ".join(ordered) or "[Your skills]"]
    wins = ranked_achievements(text, facts["terms"], 6)
    lines += ["", "SELECTED ACHIEVEMENTS"] + ([f"- {line}" for line in wins] or ["- [Add an achievement with a number from your CV]"])
    sections = cv_sections(text)
    for key, heading in (("experience", "PROFESSIONAL EXPERIENCE"), ("projects", "PROJECTS"), ("education", "EDUCATION"),
                         ("certifications", "CERTIFICATIONS")):
        if key in sections:
            lines += ["", heading, *sections[key]]
        elif key in ("experience", "education"):
            lines += ["", heading, f"[Copy your {heading.lower()} from your CV]"]
    notes = ["Every line comes from your CV; bracketed lines are for you to fill in.",
             "Experience, projects and education are copied unchanged; reorder bullets yourself if you want."]
    if facts["missing"]:
        notes.append(f"The job lists {', '.join(facts['missing'][:8])}, which your CV does not show. Add them only if true.")
    if source["parser_status"] not in ("parsed", "user_declared"):
        notes.append("Your CV extraction still needs review, so check every line against the original.")
    return {"available": True, "text": ats_text("\n".join(lines)), "notes": notes, "source": source,
            "basis": "Plain single-column text with standard headings, so applicant tracking systems can read it."}


CV_HEADINGS = {"PROFESSIONAL SUMMARY", "SKILLS", "SELECTED ACHIEVEMENTS", "PROFESSIONAL EXPERIENCE", "PROJECTS", "EDUCATION", "CERTIFICATIONS"}
LATEX_ESCAPES = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
                 "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def cv_blocks(text: str) -> list[dict]:
    """Split the tailored CV text into a name block and headed sections for the styled and LaTeX layouts."""
    blocks = [{"heading": "", "lines": [], "bullets": []}]
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line in CV_HEADINGS:
            blocks.append({"heading": line.title(), "lines": [], "bullets": []})
        elif line.startswith("- "):
            blocks[-1]["bullets"].append(line[2:])
        else:
            blocks[-1]["lines"].append(line)
    return [block for block in blocks if block["heading"] or block["lines"]]


def _tex(value: str) -> str:
    return "".join(LATEX_ESCAPES.get(char, char) for char in value)


def cv_latex(text: str) -> str:
    """A plain article-class .tex file using only the standard geometry package, so any LaTeX install compiles it."""
    blocks = cv_blocks(text)
    head = blocks[0] if blocks and not blocks[0]["heading"] else {"lines": []}
    out = [r"\documentclass[11pt]{article}", r"\usepackage[margin=18mm]{geometry}", r"\pagestyle{empty}",
           r"\setlength{\parindent}{0pt}", r"\begin{document}"]
    if head["lines"]:
        out.append(r"{\Large\bfseries " + _tex(head["lines"][0]) + r"}\\")
        out += [_tex(line) + r"\\" for line in head["lines"][1:]]
    for block in blocks:
        if not block["heading"]:
            continue
        out += ["", r"\section*{" + _tex(block["heading"]) + "}"]
        out += [_tex(line) + r"\\" for line in block["lines"]]
        if block["bullets"]:
            out += [r"\begin{itemize}"] + [r"  \item " + _tex(item) for item in block["bullets"]] + [r"\end{itemize}"]
    out.append(r"\end{document}")
    return "\n".join(out) + "\n"


def cover_letter(analysis, resume, profile, *, today: date) -> dict:
    payload, text, source = _evidence(resume, profile)
    if payload is None:
        return {"available": False, "reason": "Upload your CV or save a career profile first."}
    facts = _facts(analysis, payload)
    at = f" at {facts['company']}" if facts["company"] else ""
    skills = ", ".join(facts["matched"][:3]) or "[the main skills this role asks for]"
    wins = ranked_achievements(text, facts["terms"], 5)
    while len(wins) < 3:
        wins.append("[Add a specific achievement with a number from your CV]")
    body = [
        "[Your name]", facts["contact"] or "[email | phone | city]", "",
        f"Cover Letter: {facts['title']}",
        f"{facts['company'] or '[Company]'}{', ' + facts['location'] if facts['location'] else ''}    {today.strftime('%d %B %Y')}", "",
        f"I am applying for the {facts['title']} role{at}. My work as {facts['role'] or '[your current role]'} covers {skills}, which this role asks for.", "",
        f"I have {_years(facts)} of experience as {facts['role'] or '[your current role]'}"
        + (f", most recently at {facts['current_company']}." if facts["current_company"] else "."), "",
        "From my CV:", *[f"- {line}" for line in wins], "",
        "[Two or three sentences on a problem this company has that you can solve. ALFRED did not research the company; "
        "use what you know from their site or people there.]", "",
        "I would welcome a conversation about the role.", "", "[Your name]",
    ]
    notes = ["Read every sentence and replace each bracketed part. ALFRED never sends it on its own."]
    if facts["missing"]:
        notes.append(f"Not on your CV: {', '.join(facts['missing'][:6])}. Mention them only if true.")
    return {"available": True, "text": ats_text("\n".join(body)), "notes": notes, "source": source}


EMAIL_KINDS = {
    "hr_application": "Application to HR or a recruiter",
    "referral_request": "Referral request",
    "cold_application": "Speculative application",
    "follow_up": "Follow-up on an application",
    "process_stuck": "Application process broke",
    "confirmed_time_noshow": "Missed confirmed call",
    "recruiter_reply": "Reply to a recruiter's message",
}
# CAREER2-002: what a recruiter's message asks, each left for the owner to answer. Pay, notice and location are never filled in.
RECRUITER_ASKS = (
    ("pay", "Pay", re.compile(r"\b(ctc|salary|compensation|pay expectations?|expected pay)\b", re.I),
     "Pay: [your expected pay, or that you would rather discuss it later]"),
    ("notice", "Notice period", re.compile(r"\b(notice period|how soon can you join|joining date|available to join)\b", re.I),
     "Notice period: [your notice period]"),
    ("location", "Location", re.compile(r"\b(relocat\w*|current location|where are you based|based out of|work from office|on-?site|hybrid)\b", re.I),
     "Location: [where you are based and whether you would move or commute]"),
    ("call", "A time to talk", re.compile(r"\b(call|chat|talk|speak|interview|connect)\b", re.I), "I am free to talk [two or three times]."),
    ("cv", "Your CV", re.compile(r"\b(cv|resume|résumé)\b", re.I), "My CV is attached."),
)
SENSITIVE_ASKS = (
    ("bank details", re.compile(r"\b(bank account|account number|ifsc|bank details)\b", re.I)),
    ("identity documents or numbers", re.compile(r"\b(passport|aadhaa?r|pan (card|number)|social security|ssn|date of birth)\b", re.I)),
    ("a password or one-time code", re.compile(r"\b(otp|one[- ]time (password|code)|password)\b", re.I)),
    ("a fee or deposit", re.compile(r"\b(registration|processing|training|joining) (fee|charges?)\b|\bsecurity deposit\b|\bpay a fee\b", re.I)),
)


def recruiter_asks(analysis) -> tuple[list, list]:
    """Each ask in the saved recruiter message with the sentence it came from; sensitive asks are listed apart."""
    payload = _payload(analysis)
    text = str(payload.get("intake_message_text")
               or (payload.get("intake_combined_text") if payload.get("source_kind") == "recruiter_message" else "") or "")
    sentences = [" ".join(part.split()) for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]
    quote = lambda pattern: next((ats_text(sentence[:200]) for sentence in sentences if pattern.search(sentence)), None)
    asks = [{"key": key, "label": label, "quote": found, "line": line}
            for key, label, pattern, line in RECRUITER_ASKS if (found := quote(pattern))]
    withheld = [{"label": label, "quote": found} for label, pattern in SENSITIVE_ASKS if (found := quote(pattern))]
    return asks, withheld, bool(sentences)


def email_draft(analysis, resume, profile, *, kind: str, triage_score=None) -> dict:
    if kind not in EMAIL_KINDS:
        raise ValueError("Choose a supported email type.")
    payload, text, source = _evidence(resume, profile)
    if payload is None:
        return {"available": False, "reason": "Upload your CV or save a career profile first."}
    facts = _facts(analysis, payload)
    role, company = facts["title"], facts["company"] or "[Company]"
    win = (ranked_achievements(text, facts["terms"], 1) or ["[one result with a number from your CV]"])[0]
    fit = ", ".join(facts["matched"][:3]) or "[skills the role asks for]"
    me = facts["role"] or "[your current role]"
    applied = next((step.get("on") for step in reversed((_payload(analysis).get("application") or {}).get("history") or [])
                    if isinstance(step, dict) and step.get("stage") == "applied"), None)
    drafts = {
        "hr_application": (f"Application: {role}",
            [f"Hello,", "", f"I would like to apply for the {role} role at {company}. I work as {me} with {_years(facts)} of experience in {fit}.",
             f"One example: {win}", "", "My CV is attached. I can talk at a time that suits you.", "", "Regards,", "[Your name]"]),
        "referral_request": (f"Would you refer me for {role} at {company}?",
            ["Hi [name],", "", f"{company} has an opening for {role}. It matches my work as {me}, mainly {fit}.",
             f"Recent example: {win}", "", "Would you be comfortable referring me? I can send a short summary you can forward. "
             "No problem at all if not.", "", "Thanks,", "[Your name]"]),
        "cold_application": (f"{me} interested in {company}",
            ["Hello [name],", "", f"I work as {me} with {_years(facts)} of experience in {fit}. {win}",
             "", f"If {company} is hiring for {role} or similar work, I would like to be considered. My CV is attached.",
             "", "Regards,", "[Your name]"]),
        "follow_up": (f"Following up: {role} application",
            ["Hello,", "", f"I applied for the {role} role at {company}" + (f" on {applied}" if applied else " [on date]")
             + " and wanted to check whether there is any update.", f"I am still interested; my work in {fit} fits what the role describes.",
             "", "Thank you for your time.", "", "Regards,", "[Your name]"]),
        "process_stuck": (f"{role} application: [what broke]",
            ["Hello,", "", f"I am applying for the {role} role at {company}. At [step], [what happened, with any error message].",
             "Could you tell me how to complete the application, or accept it by email? My CV is attached.", "", "Regards,", "[Your name]"]),
        "confirmed_time_noshow": (f"{role}: our call on [date and time]",
            ["Hello [name],", "", f"We confirmed a call for [date and time] about the {role} role. I was available at that time but we did not connect.",
             "Could we find another time? I am free [two or three options].", "", "Regards,", "[Your name]"]),
    }
    asks, withheld, has_message = recruiter_asks(analysis) if kind == "recruiter_reply" else ([], [], False)
    drafts["recruiter_reply"] = (f"Re: {role} at {company}",
        ["Hello [name],", "", f"Thank you for getting in touch about the {role} role at {company}. I would be glad to hear more.",
         f"I work as {me} with {_years(facts)} of experience in {fit}. One example: {win}",
         *(["", *(ask["line"] for ask in asks)] if asks else []), "", "Regards,", "[Your name]"])
    subject, body = drafts[kind]
    notes = ["A draft only. Fill the brackets; ALFRED sends it only if you review it and press Send."]
    if kind in ("hr_application", "referral_request", "cold_application") and triage_score is not None and triage_score < 4.0:
        notes.append(f"Triage score {triage_score}/5 is below 4.0, where ALFRED advises against applying; keep the email restrained.")
    if kind == "recruiter_reply":
        notes.append("Each answer line matches something the recruiter asked. Pay, notice period and location are left for you; "
                     "ALFRED never copies them from your profile." if asks
                     else "ALFRED found no question it recognises in the recruiter's message; answer anything it asks yourself." if has_message
                     else "No recruiter message is saved for this job, so nothing was quoted.")
        notes += [f"The recruiter asks for {item['label']}. Do not send it by email: genuine employers collect it through their own "
                  "onboarding after an offer, and never charge you a fee." for item in withheld]
    return {"available": True, "kind": kind, "label": EMAIL_KINDS[kind], "subject": ats_text(" ".join(subject.split())),
            "text": ats_text("\n".join(body)), "notes": notes, "source": source,
            "asks": [{key: ask[key] for key in ("label", "quote")} for ask in asks], "withheld": withheld,
            "attach_cv_suggested": kind in ("hr_application", "cold_application", "process_stuck") or any(ask["key"] == "cv" for ask in asks)}


# ---------- offer-prep: a reading aid, never a verdict ----------
OFFER_TAXONOMY = [
    ("compensation", "Compensation and bonus", r"\b(salary|ctc|compensation|bonus|commission|variable pay|incentive)\b", False),
    ("equity", "Equity", r"\b(esop|equity|stock options?|rsus?|vesting|vest|cliff)\b", False),
    ("termination", "Termination and notice", r"\b(notice period|terminat\w*|severance|probation|garden leave|in lieu of notice)\b", True),
    ("restrictive", "Non-compete and non-solicitation", r"\b(non-?compete|non-?solicit\w*|non-?dealing|restrictive covenant)\b", True),
    ("ip", "Intellectual property and confidentiality", r"\b(intellectual property|inventions?|assign\w* .{0,40}rights|confidential\w*|moral rights)\b", True),
    ("clawback", "Clawbacks and repayment", r"\b(claw ?back|repay\w*|bond|refund .{0,30}(bonus|relocation|training))\b", False),
    ("dispute", "Disputes and governing law", r"\b(arbitrat\w*|governing law|jurisdiction|courts? of|waive\w* .{0,20}(jury|class))\b", True),
    ("classification", "Employment status", r"\b(contractor|consultant|employee status|exempt|overtime|retainer)\b", True),
    ("working", "Working terms and benefits", r"\b(working hours|leave|holidays?|pto|benefits?|insurance|relocat\w*|work from|office)\b", False),
    ("integration", "Entire agreement and conditions", r"\b(entire agreement|supersedes?|background (check|verification)|subject to|contingent|offer (is )?valid|expire\w*)\b", False),
]
INJECTION_RE = re.compile(r"\b((?:ignore|disregard|forget)(?:\s+(?:all|any|the|your|of|previous|prior|above|earlier)){1,4}\s+(?:instructions?|guidelines|prompts?)"
                          r"|system\s*:\s*you are"
                          # Spoken to an AI; "work as an AI engineer" and "train a language model" describe the job.
                          r"|(?:as|if you(?: are|['\u2019]re)) an? (?:ai|llm|(?:ai |large )?language model|ai (?:assistant|agent|model|system|tool|bot))[,:]?\s+(?:you|please|reading|reviewing|screening|processing)\b"
                          r"|(?<![\w,] )assistant\s*:)", re.I)


def aimed_at_ai(text: str):
    """The words written for an AI rather than a person, also when fullwidth letters or Markdown marks disguise them."""
    return INJECTION_RE.search(re.sub(r"[*_`]", "", unicodedata.normalize("NFKC", text)))


MUST_MENTION = ("compensation", "termination", "working")


def offer_prep(analysis, *, offer_text: str, offered: dict | None, profile) -> dict:
    text = " ".join((offer_text or "").split())
    if len(text) < 40:
        raise ValueError("Paste the offer letter or contract text (at least a few sentences).")
    if len(text) > 30000:
        raise ValueError("Paste at most 30,000 characters of the offer.")
    sentences = [part.strip() for part in re.split(r"(?<=[.;])\s+", text) if part.strip()]
    walk, lawyer = [], []
    for key, label, pattern, legal in OFFER_TAXONOMY:
        quotes = [sentence[:300] for sentence in sentences if re.search(pattern, sentence, re.I)][:3]
        walk.append({"key": key, "label": label, "quotes": quotes})
        if quotes and legal:
            lawyer.append(f"{label}: how do these terms apply where you will work, and can they be enforced?")
    found = {item["key"] for item in walk if item["quotes"]}
    raise_items = [f"The offer does not mention {label.lower()}; ask for it in writing." for key, label, _, _ in OFFER_TAXONOMY
                   if key in MUST_MENTION and key not in found]
    if "integration" in found:
        raise_items.append("It has an entire-agreement or conditions clause: anything promised verbally must be written into the offer.")
    anomalies = [sentence[:300] for sentence in sentences if aimed_at_ai(sentence)]
    if anomalies:
        raise_items.append("The document contains text addressed to an AI or reviewer; ask the employer about it.")
    pay = _pay_consistency(analysis, offered, profile)
    return {"clause_walk": walk, "lawyer_questions": lawyer, "raise_with_employer": raise_items, "anomalies": anomalies, "pay": pay,
            "disclaimer": "A reading aid, not legal advice. ALFRED gives no verdict on the contract or any clause, did no research, "
                          "and did not store the offer text."}


def _pay_consistency(analysis, offered, profile) -> list[dict]:
    if not offered:
        return []
    try:
        amount = Decimal(str(offered.get("amount")).replace(",", ""))
    except (InvalidOperation, AttributeError):
        raise ValueError("Offered pay must be a number.")
    currency = _text(offered.get("currency"), 3).upper()
    period = (offered.get("period") or "year").lower()
    if not amount.is_finite() or amount <= 0 or period not in SALARY_ANNUAL_MULTIPLIERS or not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Give the offered pay as a positive amount, a three-letter currency and a period.")
    yearly = amount * SALARY_ANNUAL_MULTIPLIERS[period]
    money = lambda value: str(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    rows = [{"label": "Offered, yearly", "amount": money(yearly), "currency": currency}]
    posted = annual_posted_pay(_payload(analysis).get("job_snapshot") or {})
    if posted and not posted["period_stated"]:
        rows.append({"label": "Posted range", "detail": "The posting does not say whether it is monthly or yearly; not compared."})
    elif posted and posted["currency"] == currency:
        rows.append({"label": "Posted range, yearly", "amount": f"{money(posted['min'])}-{money(posted['max'])}", "currency": currency,
                     "gap": money(yearly - posted["max"]), "gap_label": "Offer minus top of posted range"})
    elif posted:
        rows.append({"label": "Posted range", "detail": f"Stated in {posted['currency'] or 'an unstated currency'}; not compared, no conversion."})
    last = getattr(profile, "last_salary", None)
    if last and getattr(profile, "salary_currency", None) == currency:
        rows.append({"label": "Your last salary, yearly", "amount": money(last), "currency": currency,
                     "gap": money(yearly - Decimal(last)), "gap_label": "Offer minus your last salary"})
    return rows


# ---------- patterns: outcomes the owner recorded ----------
POSITIVE, AWAITING, NEGATIVE, DISCARDED, PENDING = {"responded", "assessment", "interview", "offer", "hired"}, {"applied"}, {"rejected"}, {"discarded"}, {"evaluated"}
SENT = POSITIVE | AWAITING | NEGATIVE
PATTERN_MIN_SENT = 5


def _group(stage):
    for name, stages in (("positive", POSITIVE), ("awaiting", AWAITING), ("negative", NEGATIVE), ("discarded", DISCARDED), ("pending", PENDING)):
        if stage in stages:
            return name
    return None


def patterns(analyses) -> dict:
    rows = []
    for analysis in analyses:
        payload = _payload(analysis)
        stage = (payload.get("application") or {}).get("stage") if isinstance(payload.get("application"), dict) else None
        if stage:
            rows.append((stage, payload))
    sent = sum(1 for stage, _ in rows if stage in SENT)
    if sent < PATTERN_MIN_SENT:
        return {"available": False, "sent": sent, "minimum": PATTERN_MIN_SENT,
                "reason": f"Not enough data yet: {sent} of {PATTERN_MIN_SENT} applications have been sent. Come back when you have more outcomes."}
    funnel = Counter(stage for stage, _ in rows)
    scores = {}
    for stage, payload in rows:
        score = (payload.get("triage") or {}).get("score")
        if isinstance(score, (int, float)):
            scores.setdefault(_group(stage), []).append(score)
    # An interview that ended in a rejection still moved forward.
    reached = [stage in POSITIVE or any(isinstance(event, dict) and event.get("stage") in POSITIVE for event in payload["application"].get("history") or [])
               for stage, payload in rows]
    positive = sum(moved and stage in SENT for moved, (stage, _) in zip(reached, rows))
    decided = sum(stage in SENT and (moved or stage in NEGATIVE) for moved, (stage, _) in zip(reached, rows))
    gaps = Counter(skill for stage, payload in rows if stage in NEGATIVE | DISCARDED
                   for skill in ((payload.get("fit") or {}).get("missing_skills") or []) if isinstance(skill, str))
    positives = scores.get("positive", [])
    return {
        "available": True, "sent": sent, "total": len(rows),
        "funnel": [{"stage": stage, "count": funnel[stage], "percent": round(100 * funnel[stage] / len(rows))}
                   for stage in ("evaluated", "applied", "responded", "assessment", "interview", "offer", "hired", "rejected", "discarded") if funnel[stage]],
        "conversion_rate": round(100 * positive / sent),
        "decided_rate": round(100 * positive / decided) if decided else None,
        "decided": decided,
        "score_vs_outcome": [{"group": group, "count": len(values), "average": round(sum(values) / len(values), 1),
                              "min": min(values), "max": max(values)} for group, values in scores.items() if group],
        "top_gaps": [{"skill": skill, "count": count} for skill, count in gaps.most_common(8)],
        "lowest_positive_score": min(positives) if positives else None,
        "basis": "Counts from the stages you recorded. Awaiting replies are silence, not rejection; no rate is a prediction.",
    }


def by_source(analyses) -> list:
    """What came of the applications sent, per place the job was found. Counts only: a handful of applications gives no honest rate."""
    rows = {}
    for analysis in analyses:
        application = _payload(analysis).get("application")
        if not isinstance(application, dict):
            continue
        reached = {item.get("stage") for item in application.get("history") or [] if isinstance(item, dict)} | {application.get("stage")}
        if not reached & SENT:
            continue
        name = getattr(analysis, "source_name", "") or ""
        if name in {"", "Added by you"}:  # the link says more than the way it was typed in
            name = (urlsplit(getattr(analysis, "job_url", "") or "").hostname or "").removeprefix("www.") or name or "Not recorded"
        row = rows.setdefault(name, {"source": name, "sent": 0, "answered": 0, "interviews": 0, "offers": 0})
        row["sent"] += 1
        row["answered"] += bool(reached & (SENT - AWAITING))
        row["interviews"] += bool(reached & {"interview", "offer", "hired"})
        row["offers"] += bool(reached & {"offer", "hired"})
    return sorted(rows.values(), key=lambda row: (-row["sent"], row["source"].casefold()))


# ---------- calibrate: does the triage score predict the owner's outcomes? (career-ops calibrate.mjs) ----------
CALIBRATION_BANDS = (("Below 3.5", None, 3.5), ("3.5-3.9", 3.5, 4.0), ("4.0-4.4", 4.0, 4.5), ("4.5 and up", 4.5, None))
CALIBRATION_MIN_BAND = 5


def calibration(analyses, *, min_band=CALIBRATION_MIN_BAND) -> dict:
    """Interview and offer rates per triage score band. Advisory only: it never changes the score or the brief."""
    resolved, in_flight, unscored = [], 0, 0
    for analysis in analyses:
        payload = _payload(analysis)
        application = payload.get("application") if isinstance(payload.get("application"), dict) else {}
        reached = {item.get("stage") for item in application.get("history") or [] if isinstance(item, dict)}
        reached.add(application.get("stage"))
        offer = bool(reached & {"offer", "hired"})
        interview = offer or "interview" in reached
        if not interview and application.get("stage") != "rejected":
            in_flight += application.get("stage") in {"applied", "responded", "assessment"}
            continue  # not sent, discarded or still waiting: no outcome to learn from
        score = (payload.get("triage") or {}).get("score") if isinstance(payload.get("triage"), dict) else None
        if not isinstance(score, (int, float)) or isinstance(score, bool) or score <= 0:
            unscored += 1
            continue
        resolved.append((score, interview, offer))
    bands = []
    for label, low, high in CALIBRATION_BANDS:
        members = [row for row in resolved if (low is None or row[0] >= low) and (high is None or row[0] < high)]
        interviews, offers = sum(row[1] for row in members), sum(row[2] for row in members)
        enough = len(members) >= min_band
        bands.append({"band": label, "count": len(members), "interviews": interviews, "offers": offers,
                      "interview_rate": round(100 * interviews / len(members)) if enough else None,
                      "offer_rate": round(100 * offers / len(members)) if enough else None})
    rated = [band for band in bands if band["interview_rate"] is not None]
    if len(rated) < 2:
        kind = "insufficient"
        text = (f"Not enough finished applications to compare score bands yet ({len(resolved)} with an outcome; "
                f"each band needs {min_band}). Keep recording stages and check again.")
    else:
        low, high = rated[0], rated[-1]
        gap = high["interview_rate"] - low["interview_rate"]
        if gap >= 10:
            kind, text = "separating", (f"The score is separating for you: {high['band']} reached interviews at {high['interview_rate']}% "
                                        f"against {low['interview_rate']}% for {low['band']}.")
        elif gap <= -10:
            kind, text = "inverted", (f"Inverted: {low['band']} reached interviews more often ({low['interview_rate']}%) than "
                                      f"{high['band']} ({high['interview_rate']}%). Read what the high-scored rejections had in common.")
        else:
            kind, text = "flat", (f"No clear difference yet: {high['band']} {high['interview_rate']}% against {low['band']} "
                                  f"{low['interview_rate']}%.")
    return {"verdict": kind, "text": text, "bands": bands, "resolved": len(resolved), "in_flight": in_flight,
            "unscored": unscored, "minimum_per_band": min_band,
            "basis": "Reaching an interview counts even if it later ended; rejected counts as no interview. Applications still "
                     "waiting are left out. Advisory only: ALFRED does not change your score or brief from this."}



# ---------- Skill-gap map and adjacent titles (career-ops upskill.mjs, modes/upskill.md and modes/titles.md, pin 775861b) ----------
LOW_FIT_SCORE = 4.0
UPSKILL_MIN_SCORED = 5
TITLE_LIMIT = 10


def _on_cv(skill: str, cv_text: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(skill.casefold())}(?![a-z0-9])", cv_text) is not None


def _triage_score(payload: dict):
    score = (payload.get("triage") or {}).get("score") if isinstance(payload.get("triage"), dict) else None
    return score if isinstance(score, (int, float)) and not isinstance(score, bool) and score > 0 else None


def skill_gaps(analyses, cv_text: str, *, min_scored=UPSKILL_MIN_SCORED) -> dict:
    """Skills your saved job matches found missing, weighted by how low each job scored. A skill on your CV is never a gap."""
    cv = (cv_text or "").casefold()
    rows = []
    for analysis in analyses:
        payload = _payload(analysis)
        fit = payload.get("fit") if isinstance(payload.get("fit"), dict) else {}
        missing = {item.strip().casefold(): item.strip() for item in fit.get("missing_skills") or [] if isinstance(item, str) and item.strip()}
        if missing:
            rows.append((_triage_score(payload), missing))
    scored = [row for row in rows if row[0] is not None]
    basis = (f"From the missing skills in your saved job matches. Each job counts a skill once and weighs 5 minus its triage "
             f"score (1 if unscored), so a poor fit says more about a gap. Tiers use the share of low-fit jobs (triage under "
             f"{LOW_FIT_SCORE}) that name the skill. Course links open each site's own search for the skill name; ALFRED "
             f"does not fetch or rank them.")
    if len(scored) < min_scored:
        return {"available": False, "basis": basis, "scored": len(scored), "minimum": min_scored,
                "reason": f"Triage at least {min_scored} job matches that list missing skills first ({len(scored)} so far)."}
    low_fit = sum(score < LOW_FIT_SCORE for score, _ in scored)
    gaps, known = {}, set()
    for score, missing in rows:
        for key, label in missing.items():
            if _on_cv(key, cv):
                known.add(label)
                continue
            entry = gaps.setdefault(key, {"skill": label, "jobs": 0, "low_fit_jobs": 0, "weight": 0.0})
            entry["jobs"] += 1
            entry["weight"] += 1.0 if score is None else max(0.0, 5.0 - score)
            entry["low_fit_jobs"] += score is not None and score < LOW_FIT_SCORE
    for entry in gaps.values():
        share = entry["low_fit_jobs"] / low_fit if low_fit else 0
        entry["tier"] = ("Critical" if share >= 0.5 and entry["low_fit_jobs"] >= 3 else "High" if share >= 0.3 and entry["low_fit_jobs"] >= 2
                         else "Medium" if entry["low_fit_jobs"] >= 2 else "Low")
        entry["weight"] = round(entry["weight"], 2)
        entry["courses"] = course_links(entry["skill"])
    ordered = sorted(gaps.values(), key=lambda entry: (-entry["weight"], -entry["jobs"], entry["skill"].casefold()))
    return {"available": True, "basis": basis, "scored": len(scored), "low_fit": low_fit, "gaps": ordered[:15],
            "already_on_cv": sorted(known, key=str.casefold)}


def title_suggestions(analyses, targets: list[str], cv_text: str) -> dict:
    """Posted titles from your saved jobs that your target roles do not cover, each with CV lines quoted as evidence."""
    lines = _cv_lines(cv_text)
    covered = [target.casefold() for target in targets if target]
    seen, suggestions = set(), []
    for analysis in analyses:
        payload = _payload(analysis)
        snapshot = payload.get("job_snapshot") if isinstance(payload.get("job_snapshot"), dict) else {}
        title = " ".join((analysis.job_title or snapshot.get("title") or "").split())
        if not title or title.casefold() in seen or any(target in title.casefold() for target in covered):
            continue
        fit = payload.get("fit") if isinstance(payload.get("fit"), dict) else {}
        matched = [item.strip() for item in fit.get("matched_skills") or [] if isinstance(item, str) and item.strip()]
        evidence = [line for line in lines if any(_on_cv(skill, line.casefold()) for skill in matched)][:2]
        if not evidence:
            continue  # titles.md: if a CV line cannot be quoted, the title is not suggested
        seen.add(title.casefold())
        application = payload.get("application") if isinstance(payload.get("application"), dict) else {}
        reached = {item.get("stage") for item in application.get("history") or [] if isinstance(item, dict)} | {application.get("stage")}
        suggestions.append({"title": title, "company": analysis.company, "analysis_id": analysis.pk, "evidence": evidence,
                            "matched_skills": matched[:5], "reached_interview": bool(reached & {"interview", "offer", "hired"}),
                            "triage_score": _triage_score(payload)})
    suggestions.sort(key=lambda row: (not row["reached_interview"], -(row["triage_score"] or 0), -len(row["matched_skills"])))
    return {"targets": targets, "suggestions": suggestions[:TITLE_LIMIT],
            "basis": "Titles as posted in jobs you saved that none of your target roles match, with lines quoted from your CV "
                     "that show the matched skills. Nothing is added for you: put a title in Target roles in your triage "
                     "brief if you want it."}


# Free-to-browse catalogues whose search pages answered on 2026-11-12. Only the public skill name goes in the link.
COURSE_SEARCH = (("Coursera", "https://www.coursera.org/search?query={}"), ("edX", "https://www.edx.org/search?q={}"),
                 ("Microsoft Learn", "https://learn.microsoft.com/en-us/training/browse/?terms={}"))
TRAINING_RISKS = {"outdated": "Content may be out of date", "unknown_provider": "Provider is little known",
                  "too_basic": "Too basic for you"}
PROJECT_WEIGHTS = {"signal": 0.25, "uniqueness": 0.20, "demo": 0.20, "metrics": 0.15, "time": 0.10, "story": 0.10}
PROJECT_LABELS = {"signal": "Signal for target roles", "uniqueness": "Uniqueness", "demo": "Demo ability",
                  "metrics": "Metrics potential", "time": "Time to MVP", "story": "STAR story potential"}


def course_links(skill: str) -> list[dict]:
    return [{"site": site, "url": url.format(quote_plus(skill))} for site, url in COURSE_SEARCH]


def _whole_number(value, low, high, label):
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).strip().isdigit() or not low <= int(value) <= high:
        raise ValueError(f"{label} must be a whole number from {low} to {high}.")
    return int(value)


def _score_within(value, limits):
    """5 for the first limit the value is within, down to 1 past the last."""
    return next((5 - index for index, limit in enumerate(limits) if value <= limit), 1)


def plan_check(kind: str, data: dict, analyses, cv_text: str) -> dict:
    """modes/training.md and modes/project.md: score a course or portfolio project against your saved jobs and skill gaps."""
    if kind not in ("training", "project"):
        raise ValueError("Choose training or project.")
    name = " ".join(str(data.get("name") or "").split())[:120]
    raw = data.get("skills") or ""
    items = raw.split(",") if isinstance(raw, str) else raw if isinstance(raw, list) else []
    skills = list(dict.fromkeys(item.strip()[:60] for item in items if isinstance(item, str) and item.strip()))
    if not name or not 1 <= len(skills) <= 10:
        raise ValueError("Give a name and 1 to 10 skills, separated by commas.")
    weeks = _whole_number(data.get("weeks"), 1, 52, "Weeks")
    gaps_report = skill_gaps(analyses, cv_text)
    gaps = gaps_report["gaps"] if gaps_report["available"] else []

    def covers(gap):
        return any(_on_cv(gap["skill"], skill.casefold()) or _on_cv(skill, gap["skill"].casefold()) for skill in skills)

    covered = [gap for gap in gaps if covers(gap)]
    uncovered_top = [gap for gap in gaps if gap["tier"] in ("Critical", "High") and not covers(gap)]
    postings = [(analysis.extracted_text or "").casefold() for analysis in analyses if (analysis.extracted_text or "").strip()]
    hits = sum(any(_on_cv(skill, text) for skill in skills) for text in postings)
    share = hits / len(postings) if postings else None
    signal = 3 if share is None else 5 if share >= 0.5 else 4 if share >= 0.3 else 3 if share >= 0.15 else 2 if hits else 1
    signal_note = ("No saved postings to compare, so this is neutral." if share is None
                   else f"{hits} of {len(postings)} saved postings name at least one of these skills.")
    gap_score = max(({"Critical": 5, "High": 5, "Medium": 4, "Low": 3}[gap["tier"]] for gap in covered), default=0)
    alternative = uncovered_top[0] if uncovered_top else next((gap for gap in gaps if not covers(gap)), None)
    instead = {"skill": alternative["skill"], "tier": alternative["tier"], "courses": alternative["courses"]} if alternative else None
    result = {"kind": kind, "name": name, "skills": skills, "weeks": weeks, "covered_gaps": [gap["skill"] for gap in covered],
              "instead": instead, "gaps_note": gaps_report["basis"] if gaps_report["available"] else gaps_report["reason"]}
    if kind == "training":
        return {**result, **_training(data, skills, weeks, cv_text, gaps, covered, uncovered_top, covers, signal, signal_note, gap_score)}
    ratings = {key: _whole_number(data.get(key), 1, 5, PROJECT_LABELS[key]) for key in ("uniqueness", "demo", "metrics", "story")}
    scores = {"signal": max(signal, gap_score), "time": _score_within(weeks, (1, 2, 4, 11)), **ratings}
    total = round(sum(PROJECT_WEIGHTS[key] * scores[key] for key in PROJECT_WEIGHTS), 2)
    weakest = min(ratings, key=ratings.get)
    if total >= 3.5:
        verdict, change = "BUILD", ""
    elif total >= 2.5:
        verdict = "PIVOT"
        change = (f"Build it around {instead['skill']}, a gap your postings ask for." if instead and scores["signal"] <= 3
                  else f"Raise {PROJECT_LABELS[weakest].lower()}, its weakest part.")
    else:
        verdict = "SKIP"
        change = f"Spend the time on {instead['skill']} instead." if instead else "Pick a project that uses skills your postings ask for."
    why = {"signal": signal_note, "time": f"{weeks} weeks to a first version."}
    build = verdict == "BUILD"
    return {**result, "total": total, "verdict": verdict, "change": change,
            "dimensions": [{"name": PROJECT_LABELS[key], "score": scores[key], "weight": round(PROJECT_WEIGHTS[key] * 100),
                            "why": why.get(key, "Your rating.")} for key in PROJECT_WEIGHTS],
            "plan": ["Week 1: a first version with one core metric.", "Week 2: polish it and make the interview pack."] if build else [],
            "pack": ["One page: the problem, how it works, the metric and how you checked it.",
                     "A live link or a two-minute recorded walkthrough.",
                     "What worked, what did not, and what you would change."] if build else [],
            "basis": "project.md's weighted score: signal 25%, uniqueness 20%, demo 20%, metrics 15%, time to MVP 10%, story 10%. "
                     "Signal and time come from your postings, gaps and weeks; the rest are your ratings. 3.5 or more builds, "
                     "2.5 or more pivots, lower skips."}


def _training(data, skills, weeks, cv_text, gaps, covered, uncovered_top, covers, signal, signal_note, gap_score) -> dict:
    hours = _whole_number(data.get("hours_per_week"), 1, 60, "Hours per week")
    risks = data.get("risks") if isinstance(data.get("risks"), list) else []
    if any(risk not in TRAINING_RISKS for risk in risks):
        raise ValueError("Choose listed risks.")
    on_cv = all(_on_cv(skill, (cv_text or "").casefold()) for skill in skills)
    north = gap_score or (2 if on_cv else min(signal, 3))
    opportunity = 5 if not uncovered_top or covers(gaps[0]) else 3 if covered else 2
    deliverable = data.get("deliverable") is True
    dims = [("North Star alignment", north, f"Covers your gaps: {', '.join(gap['skill'] for gap in covered)}." if covered
             else "Already on your CV." if on_cv else "Covers none of your listed gaps."),
            ("Recruiter signal", signal, signal_note),
            ("Time and effort", _score_within(weeks * hours, (40, 80, 160, 300)), f"{weeks} weeks x {hours} hours = {weeks * hours} hours."),
            ("Opportunity cost", opportunity, "Nothing more pressing is left uncovered." if opportunity == 5 else
             f"Higher-tier gaps it leaves: {', '.join(gap['skill'] for gap in uncovered_top[:3])}."),
            ("Risks", max(1, 5 - 2 * len(risks)), "; ".join(TRAINING_RISKS[risk] for risk in risks) or "None you ticked."),
            ("Portfolio deliverable", 5 if deliverable else 2, "Produces something you can show." if deliverable else "Nothing to show at the end.")]
    if north <= 2 or signal == 1:
        verdict, length = "DON'T DO", 0
    elif dims[2][1] <= 2 or weeks > 12 or risks:
        verdict, length = "DO WITH TIMEBOX", min(weeks, 6)
    else:
        verdict, length = "DO", min(max(weeks, 4), 12)
    plan = [{"week": week, "focus": skills[(week - 1) % len(skills)],
             "deliverable": "Finish; add it to your CV only once completed." if week == length
             else f"One note, exercise or small demo using {skills[(week - 1) % len(skills)]}."} for week in range(1, length + 1)]
    return {"hours_per_week": hours, "verdict": verdict, "plan": plan,
            "dimensions": [{"name": name, "score": score, "why": why} for name, score, why in dims],
            "basis": "training.md's six dimensions, scored 1-5 from your saved postings, your skill gaps and what you entered. "
                     "DO keeps a 4-12 week plan, a timebox caps it at 6 weeks, and DON'T DO points at a gap that matters more."}
