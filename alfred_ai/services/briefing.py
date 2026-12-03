"""ASSIST2-003: today's briefing (OpenJarvis gap, written independently). Read only.

Lines come from the services the bots and Home already use, each with a link to its page. No model writes them: every
amount is copied from ALFRED's own services, never generated. A part that cannot be read says so instead of vanishing.
"""
from __future__ import annotations

import logging

PARTS = (  # (heading, task bot); the daily review comes first and the bots' own items that repeat it are left out
    ("Review", "daily_review"),
    ("Due this week", "bills_due"),
    ("Reminder", "chat_reminders"),
    ("Value alert", "value_alerts"),
    ("Career", "career_follow_ups"),
    ("Trip", "travel_prep"),
    ("Trip", "trip_outlook"),
)
LIMIT = 12


def _trip_outlook(user, today):
    from apps.mobility.services.travel.proactive import outlook
    return [{"id": f"outlook:{step['id']}", "title": f"{step['trip']}: {step['title']}", "detail": step["detail"],
             "url": "/mobility/" + (f"?session={step['session_id']}" if step["session_id"] else "")} for step in outlook(user, today)]


OWN = {"trip_outlook": ("Trip weather and permits", _trip_outlook)}  # briefing-only parts, not task bots


def build(user, today=None) -> list[dict]:
    from django.utils import timezone
    from apps.ml_engine.services import task_bots

    today = today or timezone.localdate()
    lines, seen = [], set()
    for heading, bot in PARTS:
        name, reader = OWN[bot] if bot in OWN else (task_bots.BOTS[bot][0], task_bots.BOTS[bot][2])
        try:
            items = reader(user, today)
        except Exception:
            logging.getLogger(__name__).exception("Briefing part %s could not be read", bot)
            lines.append({"section": heading, "text": f"{name} could not be read just now.", "url": "/settings/diagnostics/"})
            continue
        for item in items:
            key = item["id"].split(":", 1)[1] if bot == "daily_review" and ":" in item["id"] else item["id"]
            if key in seen:
                continue
            seen.add(key)
            lines.append({"section": heading, "text": f"{item['title']}. {item['detail']}".strip(), "url": item["url"] or "/"})
    return lines[:LIMIT]


def as_text(lines) -> str:
    return "\n".join(f"{line['section']}: {line['text']}" for line in lines)
