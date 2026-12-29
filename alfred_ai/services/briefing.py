"""ASSIST2-003: today's briefing (OpenJarvis gap, written independently). Read only.

Lines come from the services the bots and Home already use, each with a link to its page. No model writes them: every
amount is copied from ALFRED's own services, never generated. A part that cannot be read says so instead of vanishing.
"""
from __future__ import annotations

import logging

PARTS = (  # (heading, task bot); the daily review comes first and the bots' own items that repeat it are left out
    ("Review", "daily_review"),
    ("Calendar", "google_calendar"),
    ("Since yesterday", "since_yesterday"),
    ("Due this week", "bills_due"),
    ("Reminder", "chat_reminders"),
    ("Household", "household"),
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


def _since_yesterday(user, today):
    """APP2-005: what was recorded for yesterday, spends and credits apart, each currency on its own. Nothing recorded
    gives no line: an empty day is unknown, not zero."""
    from datetime import timedelta
    from django.db.models import Count, Sum
    from alfred_ai.services.currency import money_text
    from apps.expenses.models import Expense
    yesterday = today - timedelta(days=1)
    rows = (Expense.objects.filter(user=user, transaction_date=yesterday).values("direction", "currency")
            .annotate(rows=Count("id"), total=Sum("amount")).order_by("direction", "currency"))
    parts = [f"{row['rows']} {'spend' if row['direction'] == 'debit' else 'credit'}{'s' if row['rows'] > 1 else ''} "
             f"{money_text(row['total'], row['currency'])}" for row in rows]
    return [{"id": f"yesterday:{yesterday.isoformat()}", "title": f"Recorded for {yesterday:%d %b}", "detail": "; ".join(parts) + ".",
             "url": "/expenses/"}] if parts else []


def _google_calendar(user, today):
    from alfred_ai.services.google_sync import today_in_calendar
    return today_in_calendar(user, today)


OWN = {"trip_outlook": ("Trip weather and permits", _trip_outlook),  # briefing-only parts, not task bots
       "google_calendar": ("Your Google Calendar", _google_calendar),
       "since_yesterday": ("Yesterday's records", _since_yesterday)}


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


WEEK = (("Money", ("money_review",)), ("Due in the next 7 days", ("bills_due",)), ("Papers, warranties, kitchen and money due back", ("paperwork", "household")),
        ("Trips", ("travel_prep",)), ("Career", ("career_follow_ups",)), ("Goals and subscriptions", ("goal_check", "subscriptions")))


def week(user, today=None) -> list[dict]:
    """L3-REVIEW: the week in one look, from the same checks. A part with nothing to say is left out; one that failed says so."""
    from django.utils import timezone
    from apps.ml_engine.services import task_bots

    today, parts = today or timezone.localdate(), []
    for title, bots in WEEK:
        rows = []
        for bot in bots:
            try:
                rows += task_bots.BOTS[bot][2](user, today)
            except Exception:
                logging.getLogger(__name__).exception("Weekly review part %s could not be read", bot)
                rows.append({"title": f"{task_bots.BOTS[bot][0]} could not be read just now.", "detail": "", "url": "/settings/diagnostics/"})
        if rows:
            parts.append({"title": title, "rows": rows[:6], "more": max(len(rows) - 6, 0)})
    return parts


def as_text(lines) -> str:
    return "\n".join(f"{line['section']}: {line['text']}" for line in lines)
