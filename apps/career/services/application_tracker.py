"""Owner-set application stages, follow-up timing and stale-match checks for saved job analyses.

Stage names and follow-up timing follow career-ops (MIT, pin 4df3d052: templates/states.yml, modes/followup.md),
independently written here. ALFRED never sends anything: a follow-up counts only when the owner says it was sent.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from django.utils import timezone

from .resume_intelligence import skill_label

STAGES = ("evaluated", "applied", "responded", "assessment", "interview", "offer", "rejected", "discarded", "hired")
CLOSED_STAGES = {"offer", "rejected", "discarded", "hired"}
# stage: (days after entering the stage, days between follow-ups, most follow-ups before the lead goes cold)
FOLLOW_UP_CADENCE = {"applied": (7, 7, 2), "responded": (1, 3, None), "assessment": (1, 3, None), "interview": (1, 3, None)}
# Why the owner closed one (career-ops templates/discard-reasons.yml, the ids an owner would choose).
CLOSE_REASONS = {"salary_too_low": "Pay too low", "hybrid_required": "Office days required", "tech_stack_mismatch": "Skills do not match",
                 "seniority_mismatch": "Level too high or too low", "geo_restriction": "Place or work permit", "company_culture": "Company not for me",
                 "posting_closed": "Posting closed", "no_answer": "No answer", "better_offer": "Took another offer"}
MAX_HISTORY = 60
MAX_SUPERSEDED = 5
HISTORY_REVIEW = 'Unavailable: review missing, malformed or conflicting application history. Saved records have not been changed.'


def _day(value, *, today: date, floor: date | None = None) -> date:
    if value in (None, ""):
        chosen = today
    else:
        try:
            chosen = date.fromisoformat(str(value))
        except ValueError:
            raise ValueError("Use a date in YYYY-MM-DD form.") from None
    if chosen > today:
        raise ValueError("The date cannot be in the future.")
    if floor and chosen < floor:
        raise ValueError(f"The date cannot be before the last recorded step ({floor.isoformat()}).")
    return chosen


def _clean(application) -> dict:
    application = application if isinstance(application, dict) else {}
    def steps(key):
        items = application.get(key)
        if not isinstance(items, list):
            return []
        return [{**item, 'stage': item.get('stage') if item.get('stage') in STAGES else '',
                 'on': item.get('on') if isinstance(item.get('on'), str) else ''}
                for item in items[-MAX_HISTORY:] if isinstance(item, dict)]
    return {"stage": application.get("stage") if application.get("stage") in STAGES else "",
            "history": steps('history'), "follow_ups": steps('follow_ups')}


def _validated(application, *, today):
    application = {} if application is None else application
    try:
        if not isinstance(application, dict) or application.get('stage') not in (None, '', *STAGES):
            raise ValueError()
        for key in ('history', 'follow_ups'):
            items = application.get(key, [])
            if not isinstance(items, list) or len(items) > MAX_HISTORY:
                raise ValueError()
            days = []
            for item in items:
                if (not isinstance(item, dict) or item.get('stage') not in STAGES
                        or not isinstance(item.get('on'), str)):
                    raise ValueError()
                day = date.fromisoformat(item['on'])
                if day > today:
                    raise ValueError()
                days.append(day)
            if days != sorted(days):
                raise ValueError()
        record = _clean(application)
        if not record['stage'] and (record['history'] or record['follow_ups']):
            raise ValueError()
        if record['history'] and record['history'][-1]['stage'] != record['stage']:
            raise ValueError()
        if record['stage'] in FOLLOW_UP_CADENCE and not record['history']:
            raise ValueError()
        return record
    except (ValueError, TypeError, OverflowError):
        raise ValueError(HISTORY_REVIEW) from None


def _last_day(application) -> date | None:
    days = [item.get("on") for item in application["history"] + application["follow_ups"] if item.get("on")]
    return max(date.fromisoformat(value) for value in days) if days else None


def apply_change(application, payload: dict, *, today: date) -> dict:
    """Return a new application record after one owner change: a stage or a confirmed sent follow-up."""
    if not isinstance(payload, dict):
        raise ValueError("Send a stage or a sent follow-up.")
    original = application if isinstance(application, dict) else {}
    application = _validated(application, today=today)
    wants_stage, wants_follow_up = "stage" in payload, payload.get("follow_up_sent") is True
    if wants_stage == wants_follow_up:
        raise ValueError("Send either a new stage or follow_up_sent: true, not both.")
    on = _day(payload.get("on"), today=today, floor=_last_day(application))
    if wants_stage:
        stage = str(payload.get("stage") or "").strip().lower()
        if stage not in STAGES:
            raise ValueError("Choose a stage: " + ", ".join(STAGES) + ".")
        if stage == application["stage"]:
            raise ValueError("The opportunity is already at that stage.")
        reason = payload.get("reason") or ""
        if reason and (reason not in CLOSE_REASONS if isinstance(reason, str) else True):
            raise ValueError("Choose a reason from the list.")
        if reason and stage not in ("rejected", "discarded"):
            raise ValueError("A reason is kept only when an application is closed.")
        application["stage"] = stage
        application["history"] = (application["history"] + [{"stage": stage, "on": on.isoformat(), **({"reason": reason} if reason else {})}])[-MAX_HISTORY:]
    else:
        if application["stage"] not in FOLLOW_UP_CADENCE:
            raise ValueError("Follow-ups are tracked only while applied, responded, in an assessment or interviewing.")
        application["follow_ups"] = (application["follow_ups"] + [{"stage": application["stage"], "on": on.isoformat()}])[-MAX_HISTORY:]
    return {**original, **application}


def follow_up_status(application, *, today: date) -> dict:
    """When the next follow-up is due for the current stage, or why none is."""
    unavailable = dict(status='unavailable', due_on=None, sent_in_stage=None, detail=HISTORY_REVIEW)
    try:
        application = _validated(application, today=today)
    except ValueError:
        return unavailable
    stage = application["stage"]
    if not stage:
        return {"status": "no_stage", "due_on": None, "sent_in_stage": 0, "detail": "Set a stage to track follow-ups."}
    if stage not in FOLLOW_UP_CADENCE:
        detail = "No follow-ups once the opportunity is closed." if stage in CLOSED_STAGES else "Follow-ups start once you apply."
        return {"status": "not_tracked", "due_on": None, "sent_in_stage": 0, "detail": detail}
    entered = max(date.fromisoformat(item["on"]) for item in application["history"] if item.get("stage") == stage)
    sent = sorted(date.fromisoformat(item["on"]) for item in application["follow_ups"]
                  if item.get("stage") == stage and item.get("on") and date.fromisoformat(item["on"]) >= entered)
    first, every, most = FOLLOW_UP_CADENCE[stage]
    if most is not None and len(sent) >= most:
        return {"status": "cold", "due_on": None, "sent_in_stage": len(sent),
                "detail": f"{len(sent)} follow-ups sent with no reply recorded; treat this lead as cold."}
    try:
        due = (sent[-1] + timedelta(days=every)) if sent else (entered + timedelta(days=first))
    except OverflowError:
        return unavailable
    return {"status": "due" if due <= today else "upcoming", "due_on": due.isoformat(), "sent_in_stage": len(sent),
            "detail": f"Next follow-up {'due' if due <= today else 'from'} {due.isoformat()}."}


# The tracker's plain stages; an analysed job with no stage yet waits for the owner's approval.
GROUPS = {"": "ready", "evaluated": "ready", "applied": "sent", "responded": "replied", "assessment": "replied", "interview": "interview",
          "offer": "offer", "rejected": "closed", "discarded": "closed", "hired": "closed"}
EVENTS = {"evaluated": "Checked against your CV", "applied": "You applied", "responded": "They replied", "assessment": "Assessment", "interview": "Interview stage",
          "offer": "Offer received", "rejected": "Not selected", "discarded": "You closed it", "hired": "You were hired"}


def _email_days(sent_messages) -> list[str]:
    days = []
    for item in sent_messages if isinstance(sent_messages, list) else []:
        try:
            if item["status"] == "sent":
                days.append(timezone.localtime(datetime.fromisoformat(item["sent_at"])).date().isoformat())
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(days)


def tracker_row(application, sent_messages, *, today: date) -> dict:
    """One tracker line: plain stage, when it was sent, the last thing that happened and the follow-up. Unknown dates stay None."""
    follow_up, record = follow_up_status(application, today=today), _clean(application)
    emails, group = _email_days(sent_messages), GROUPS[record["stage"]]
    known = follow_up["status"] != "unavailable"  # a damaged history gives no dates at all
    history, follow_ups = (record["history"], record["follow_ups"]) if known else ([], [])
    applied = next((step["on"] for step in history if step["stage"] == "applied"), None)
    events = ([(step["on"], EVENTS[step["stage"]]) for step in history] + [(step["on"], "Follow-up sent") for step in follow_ups]
              + [(day, "Email sent") for day in emails])
    last = max(events, key=lambda event: event[0], default=None)
    contact = _last_day({"history": history, "follow_ups": follow_ups})
    return {"stage": record["stage"], "group": group, "sent_on": applied or (emails[0] if emails and group != "ready" else None),
            "last": {"on": last[0], "what": last[1]} if last else None, "quiet_days": (today - contact).days if contact else None,
            "follow_up": {key: follow_up[key] for key in ("status", "due_on", "sent_in_stage")}}


def resume_evidence(payload: dict, *, kind: str, record_id) -> dict:
    """The comparable resume evidence a match uses, normalized the same way compare_resume_to_job saves it."""
    skills = sorted({item.strip().casefold() for item in (payload.get("skills") or []) if isinstance(item, str) and item.strip()})
    try:
        years = float(payload.get("experience_years"))
        years = years if math.isfinite(years) and years > 0 else None  # 0 is what was saved when nothing was found
    except (TypeError, ValueError, OverflowError):
        years = None
    return {"kind": kind, "record_id": record_id, "skills": skills,
            "role": str(payload.get("role") or "").strip().lower(), "experience_years": years}


def match_freshness(analysis_payload, current: dict | None) -> dict:
    """Whether the resume evidence behind a saved match still matches the current resume, with the exact change."""
    fit = (analysis_payload or {}).get("fit") if isinstance(analysis_payload, dict) else None
    sources = fit.get("sources") if isinstance(fit, dict) else None
    used = sources[0] if isinstance(sources, list) and sources and isinstance(sources[0], dict) else None
    snapshot = analysis_payload.get("job_snapshot") if isinstance(analysis_payload, dict) else None
    triage = analysis_payload.get("triage") if isinstance(analysis_payload, dict) else None
    citation = {"used_label": str(used.get("label") or "Unnamed resume") if used else "",
                "current_label": (current or {}).get("label", ""),
                # Saved decisions computed from this match's fit; a re-check drops them so they are not reused silently.
                "affected": ([f"Triage score {triage['score']:g}/5" if isinstance(triage.get("score"), (int, float)) else "Triage result"]
                             if isinstance(triage, dict) else []),
                "can_recheck": isinstance(snapshot, dict)}
    own = isinstance(analysis_payload, dict) and analysis_payload.get("source_kind") == "own_record"  # added by hand: nothing was matched
    if used is None or current is None or own:
        return {"status": "unknown", "reasons": ["This application was added without a job description, so nothing was matched." if own
                                                 else "The resume evidence behind this match was not saved."],
                "added_skills": [], "removed_skills": [], **citation, "can_recheck": False}
    used = resume_evidence(used, kind=used.get("kind"), record_id=used.get("record_id"))
    reasons = []
    if (used["kind"], used["record_id"]) != (current["kind"], current["record_id"]):
        reasons.append("A different resume or profile is now your current one.")
    added = sorted(set(current["skills"]) - set(used["skills"]))
    removed = sorted(set(used["skills"]) - set(current["skills"]))
    if added or removed:
        reasons.append("Your listed skills changed.")
    if used["role"] != current["role"]:
        reasons.append("Your role changed.")
    if used["experience_years"] != current["experience_years"]:
        reasons.append("Your years of experience changed.")
    return {"status": "stale" if reasons else "current", "reasons": reasons,
            "added_skills": [skill_label(item) for item in added], "removed_skills": [skill_label(item) for item in removed], **citation}


def rechecked_payload(payload: dict, fit: dict, resume_payload: dict, *, today: date) -> dict:
    """The analysis payload after a re-check: the new fit, with the old fit and any triage built on it archived."""
    archived = {"fit": payload.get("fit"), "replaced_on": today.isoformat()}
    if "triage" in payload:
        archived["triage"] = payload["triage"]
    history = payload.get("superseded_matches") if isinstance(payload.get("superseded_matches"), list) else []
    rest = {key: value for key, value in payload.items() if key != "triage"}
    return {**rest, "resume_payload": resume_payload, "fit": fit, "superseded_matches": (history + [archived])[-MAX_SUPERSEDED:]}


def compare_resumes(older: dict, newer: dict) -> dict:
    a, b = resume_evidence(older, kind="", record_id=None), resume_evidence(newer, kind="", record_id=None)
    return {"added_skills": [skill_label(item) for item in sorted(set(b["skills"]) - set(a["skills"]))],
            "removed_skills": [skill_label(item) for item in sorted(set(a["skills"]) - set(b["skills"]))],
            "kept_skills": [skill_label(item) for item in sorted(set(a["skills"]) & set(b["skills"]))],
            "role": {"from": a["role"], "to": b["role"], "changed": a["role"] != b["role"]},
            "experience_years": {"from": a["experience_years"], "to": b["experience_years"],
                                 "changed": a["experience_years"] != b["experience_years"]}}


def current_resume_evidence(user) -> dict | None:
    """Evidence from the resume a new match would use now: the latest upload, else the manual profile."""
    from apps.career.models import CareerProfile, CareerResume

    latest = CareerResume.objects.filter(user=user).order_by("-created_at", "-id").first()
    if latest is not None:
        return {**resume_evidence(latest.extracted_payload or {}, kind="resume_upload", record_id=latest.pk),
                "label": f"{latest.file_name} (uploaded {timezone.localtime(latest.created_at).date().isoformat()})"}
    profile = CareerProfile.objects.filter(user=user).first()
    if profile is None:
        return None
    payload = {"role": profile.role, "experience_years": profile.experience_years,
               "skills": [item.strip() for item in (profile.skills or "").split(",") if item.strip()]}
    return {**resume_evidence(payload, kind="manual_profile", record_id=profile.pk), "label": "Manual career profile"}


# ---- pace, silence and stale applications (career-ops funnel-velocity.mjs, rejection-latency.mjs, close-stale.mjs) ----------
STALE_DAYS = 60       # close-stale.mjs default
COURTESY_DAYS = 30    # rejection-latency.mjs default
HOPS = (("applied", {"responded", "assessment", "interview", "offer", "rejected", "hired"}, "Applied to first reply"),
        ("responded", {"assessment", "interview", "offer", "rejected", "hired"}, "First reply to next step"),
        ("interview", {"offer", "rejected", "hired"}, "Interview to decision"))


def _median(values: list) -> float | None:
    values = sorted(values)
    if not values:
        return None
    middle = len(values) // 2
    return float(values[middle]) if len(values) % 2 else (values[middle - 1] + values[middle]) / 2


def pace(analyses, *, today: date) -> dict:
    """Median days per stage hop (still-waiting rows counted, never guessed), interviews gone quiet, and applications silent
    longer than STALE_DAYS. Advisory: nothing is changed here."""
    waits = {label: [] for _, _, label in HOPS}
    waiting = {label: 0 for _, _, label in HOPS}
    silent, stale, skipped, lacked, reasons = [], [], 0, {}, {}
    for analysis in analyses:
        payload = analysis.extracted_payload if isinstance(analysis.extracted_payload, dict) else {}
        fit, app = payload.get("fit"), payload.get("application")
        if skipped < 20 and isinstance(app, dict) and app.get("stage") == "discarded" and isinstance(fit, dict):  # skip-blockers.mjs: last 20
            skipped += 1
            for skill in {str(s).strip().casefold(): str(s).strip() for s in fit.get("missing_skills") or [] if str(s).strip()}.values():
                lacked[skill] = lacked.get(skill, 0) + 1
        try:
            app = _validated(payload.get("application"), today=today)
        except ValueError:
            continue
        history = [(item["stage"], date.fromisoformat(item["on"])) for item in app["history"] if item.get("on")]
        reason = CLOSE_REASONS.get(app["history"][-1].get("reason")) if app["history"] else None
        if reason:
            reasons[reason] = reasons.get(reason, 0) + 1
        for start, ends, label in HOPS:
            began = next((on for stage, on in history if stage == start), None)
            if began is None:
                continue
            done = next((on for stage, on in history if stage in ends and on >= began), None)
            if done is None and app["stage"] == start:
                waiting[label] += 1
            elif done is not None and done > began:  # same-day catch-up entries say nothing about pace
                waits[label].append((done - began).days)
        last = max((on for _, on in history), default=None)
        sent = max((date.fromisoformat(item["on"]) for item in app["follow_ups"] if item.get("on")), default=None)
        quiet = max(d for d in (last, sent) if d) if (last or sent) else None
        row = {"id": analysis.pk, "title": analysis.job_title or "Role", "company": analysis.company or "", "since": quiet.isoformat() if quiet else ""}
        if app["stage"] == "interview" and quiet and (today - quiet).days > COURTESY_DAYS:
            silent.append({**row, "days": (today - quiet).days})
        if app["stage"] == "applied" and quiet and (today - quiet).days > STALE_DAYS:
            stale.append({**row, "days": (today - quiet).days})
    return {"hops": [{"label": label, "median_days": _median(waits[label]), "count": len(waits[label]), "still_waiting": waiting[label]}
                     for _, _, label in HOPS],
            "silent_after_interview": sorted(silent, key=lambda r: -r["days"]), "stale": sorted(stale, key=lambda r: -r["days"]),
            "skipped": skipped, "skipped_for": [{"skill": s, "jobs": n} for s, n in sorted(lacked.items(), key=lambda kv: (-kv[1], kv[0].casefold())) if n > 1][:5],
            "closed_because": [{"reason": r, "jobs": n} for r, n in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))],
            "stale_days": STALE_DAYS, "courtesy_days": COURTESY_DAYS}
