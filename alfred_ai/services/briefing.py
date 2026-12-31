"""ASSIST2-003: today's briefing (OpenJarvis gap, written independently). Read only.

Lines come from the services the bots and Home already use, each with a link to its page. No model writes them: every
amount is copied from ALFRED's own services, never generated. A part that cannot be read says so instead of vanishing.
"""
from __future__ import annotations

import logging

PARTS = (  # (heading, task bot); money due comes first, then the daily review; the bots' own items that repeat it are left out
    ("Review", "daily_review"),
    ("Weather", "city_warnings"),
    ("Calendar", "google_calendar"),
    ("Since yesterday", "since_yesterday"),
    ("Due this week", "bills_due"),
    ("Papers and service", "paperwork"),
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
    """APP2-005: what was recorded for yesterday, spends and credits apart, each currency on its own. Spending means what it
    does in Budgets: own transfers, card and loan payments, investments and entries still to be checked are left out, and so
    is a transfer coming in. Nothing to show gives no line: an empty day is unknown, not zero."""
    from collections import defaultdict
    from datetime import timedelta
    from alfred_ai.services.currency import money_text
    from apps.expenses.models import Expense
    from apps.expenses.services.cashflow_treatment import cashflow_rows
    yesterday, amounts = today - timedelta(days=1), defaultdict(list)
    for row, treatment, amount in cashflow_rows(Expense.objects.filter(user=user, transaction_date=yesterday)):
        kind = {"expense": "spend", "other": "spend", "income": "credit", "other_credit": "credit"}.get(treatment.bucket)
        if kind and amount > 0:
            amounts[kind, row.currency or ""].append(amount)
    parts = [f"{len(found)} {kind}{'s' if len(found) > 1 else ''} {money_text(sum(found), currency or None)}"
             for (kind, currency), found in sorted(amounts.items())]
    return [{"id": f"yesterday:{yesterday.isoformat()}", "title": f"Recorded for {yesterday:%d %b}", "detail": "; ".join(parts) + ".",
             "url": "/expenses/"}] if parts else []


def _google_calendar(user, today):
    from alfred_ai.services.google_sync import today_in_calendar
    return today_in_calendar(user, today)


def _city_warnings(user, today):
    from alfred_ai.services.daily_digest import warnings
    care = "Older people, children and anyone with asthma need extra care; the advice is under Weather and news."
    return [{"id": f"city:{row['id']}", "title": row["title"], "detail": care if row["id"].startswith("weather:") else row["detail"], "url": "/briefing/#homeDigest"}
            for row in warnings(user, stored=True)["rows"]]


def _money_in(user, today):
    """What came in during the last 7 days, each currency on its own. Money moved between own accounts is not counted; money
    that was returned is named apart, because it is not income. A week with no such record says so and is never a zero."""
    from collections import defaultdict
    from datetime import timedelta
    from decimal import Decimal
    from alfred_ai.services.currency import counts_in_rupees, money_text
    from apps.expenses.models import Expense
    from apps.expenses.services.cashflow_treatment import cashflow_rows
    week, sums = today - timedelta(days=6), defaultdict(lambda: defaultdict(Decimal))
    for row, treatment, amount in cashflow_rows(Expense.objects.filter(user=user, transaction_date__range=(today - timedelta(days=13), today))):
        kind = {"income": "income", "other_credit": "other"}.get(treatment.bucket)
        if kind and amount > 0:
            sums["" if counts_in_rupees(row.currency) else row.currency]["before" if row.transaction_date < week else kind] += amount
    items = []
    for currency, found in sorted(sums.items()):
        text = lambda key: money_text(found[key], currency or None)
        now = found["income"] + found["other"]
        if now:
            items.append({"id": f"in:{currency}", "title": f"Came in: {money_text(now, currency or None)} in the last 7 days",
                          "detail": (f"Refunds and other money returned or not yet explained are {text('other')} of it. " if found["other"] else "")
                          + (f"The 7 days before: {text('before')}." if found["before"] else "Nothing is recorded for the 7 days before."), "url": "/expenses/"})
    if not items and Expense.objects.filter(user=user, transaction_date__range=(week, today)).exists():
        items.append({"id": "in:none", "title": "No money coming in is recorded for the last 7 days", "detail": "Import the newest statement if that looks wrong.", "url": "/expenses/"})
    return items


def _one_suggestion(user, today):
    from apps.ml_engine.services import task_bots
    found = task_bots.suggestion(user, ("budget_pace", "duplicates", "statements_due"), today)
    return [found] if found else []


def _scam_tip(user, today):
    from apps.ml_engine.services import scam_check, task_bots
    return [] if task_bots._level(user) == "answers" else [scam_check.tip(today)]


OWN = {"trip_outlook": ("Trip weather and permits", _trip_outlook),  # briefing-only parts, not task bots
       "city_warnings": ("Weather warnings for your city", _city_warnings),
       "google_calendar": ("Your Google Calendar", _google_calendar),
       "since_yesterday": ("Yesterday's records", _since_yesterday),
       "money_in": ("Money coming in", _money_in), "one_suggestion": ("The suggestion", _one_suggestion), "scam_tip": ("The scam tip", _scam_tip)}


def build(user, today=None, *, leaves_pc=False) -> list[dict]:
    """leaves_pc: for a channel whose servers can read the text. Items from the private vault become a count."""
    from collections import Counter
    from django.utils import timezone
    from apps.ml_engine.services import task_bots

    today = today or timezone.localdate()
    due, lines, seen, private = [], [], set(), 0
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
            if leaves_pc and task_bots._from_vault(bot, item["id"]):
                private += 1
                continue
            line = {"section": heading, "text": f"{item['title']}. {item['detail']}".strip(), "url": item["url"] or "/"}
            if bot == "bills_due" or item["id"].startswith("bills_due:"):
                due.append((key.rsplit(":", 1)[-1], line))  # these ids end in the due date
            else:
                lines.append(line)
    lines = [line for _, line in sorted(due, key=lambda pair: pair[0])] + lines
    room = LIMIT - bool(private)
    if len(lines) > room:
        left = lines[room - 1:]
        counts = ", ".join(f"{section} {count}" for section, count in Counter(line["section"] for line in left).items())
        lines = lines[:room - 1] + [{"section": "Not shown", "text": f"{len(left)} more: {counts}.", "url": left[0]["url"]}]
    if private:
        lines.append({"section": "Private", "text": f"{private} private item{'s' if private > 1 else ''}: open ALFRED to read.", "url": "/briefing/"})
    return lines


WEEK = (("Money", ("money_in", "money_review")), ("Due in the next 7 days", ("bills_due",)), ("Papers, warranties, kitchen and money due back", ("paperwork", "household")),
        ("Trips", ("travel_prep",)), ("Career", ("career_follow_ups",)), ("Goals and subscriptions", ("goal_check", "subscriptions")), ("One suggestion", ("one_suggestion",)), ("Scam of the week", ("scam_tip",)))


def week(user, today=None) -> list[dict]:
    """L3-REVIEW: the week in one look, from the same checks. A part with nothing to say is left out; one that failed says so."""
    from django.utils import timezone
    from apps.ml_engine.services import task_bots

    today, parts = today or timezone.localdate(), []
    for title, bots in WEEK:
        rows = []
        for bot in bots:
            name, reader = OWN[bot] if bot in OWN else (task_bots.BOTS[bot][0], task_bots.BOTS[bot][2])
            try:
                rows += reader(user, today)
            except Exception:
                logging.getLogger(__name__).exception("Weekly review part %s could not be read", bot)
                rows.append({"title": f"{name} could not be read just now.", "detail": "", "url": "/settings/diagnostics/"})
        if rows:
            parts.append({"title": title, "rows": rows[:6], "more": max(len(rows) - 6, 0)})
    return parts


def as_text(lines) -> str:
    return "\n".join(f"{line['section']}: {line['text']}" for line in lines)
