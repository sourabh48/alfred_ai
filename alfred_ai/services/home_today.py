"""Home's one list, "For you today" (owner 2026-12-23): what needs an OK, what is overdue, due today, worth checking and
coming up, each item once and each with the reason it is there. Fixed rules over the same services ALFRED's checks use;
no model orders it, and reading it changes nothing.

An item is the same item when its own identity matches (a loan and its due date, a reminder, a document), never because
its words look alike.
"""
import logging
from datetime import date

from django.utils import timezone

LOGGER = logging.getLogger(__name__)
ORDER = ("ok", "overdue", "today", "check", "soon")
TONES = ("danger", "warning", "info", "")
VISIBLE = 7  # the rest open with one click, so Home stays about two screens


def identity(key: str) -> str:
    """The budget check stamps each day's date on the same budget; every other id is already the item itself."""
    parts = key.split(":")
    return ":".join(parts[:2]) if parts[0] == "budget" else key


def due_day(key: str):
    try:
        return date.fromisoformat(key.rsplit(":", 1)[-1])
    except ValueError:
        return None  # no date in the id: never a guessed day


def when(day, today) -> tuple[str, str]:
    """(group, reason) for a dated item."""
    days = (day - today).days
    if days < 0:
        return "overdue", f"Overdue since {day.day} {day:%b}"
    if days == 0:
        return "today", "Due today"
    return "soon", "Tomorrow" if days == 1 else f"In {days} days, {day.day} {day:%b}"


def _vault_reminders(user, today):
    import sqlite3
    from apps.ml_engine.services import task_bots
    try:
        return task_bots.chat_reminders(user, today)
    except (RuntimeError, OSError, sqlite3.Error):  # the private vault is unavailable (Linux, damaged key): Home says so
        LOGGER.warning("Chat reminders could not be read for Home")
        return [{"id": "reminder:unreadable", "title": "Your chat reminders could not be read",
                 "detail": "The private memory vault on this PC is not available, so any reminders and household dates due today are not shown.",
                 "url": "/ai/insights/#chatReminders"}]


def _household(user, today):
    import sqlite3
    from apps.ml_engine.services import task_bots
    try:
        return task_bots.household(user, today)
    except (RuntimeError, OSError, sqlite3.Error):  # the same private vault: the reminders' row already says it cannot be read
        LOGGER.warning("The household list could not be read for Home")
        return []


def next_trip(user, today):
    from apps.mobility.models import TravelPlan
    return TravelPlan.objects.filter(user=user, start_date__gte=today).exclude(status__in=("cancelled", "completed")).order_by("start_date").first()


def _leave(user, today):
    from apps.ml_engine.services.leave_now import items
    return items(user)


def _next_trip(user, today):
    trip = next_trip(user, today)
    return [{"id": f"trip:{trip.pk}:{trip.start_date.isoformat()}", "title": f"Trip: {trip.destination or trip.title}",
             "detail": "Your next trip starts. Open it for the plan and what is left to do.", "url": "/mobility/"}] if trip else []


def _sources():
    from apps.ml_engine.services import task_bots
    return (("Reminders", _vault_reminders), ("When to leave", _leave), ("Instalments, cards and bills", lambda user, today: task_bots.bills_due(user, today, days=30)),
            ("Vehicle papers and service", task_bots.paperwork), ("Household", _household), ("Trip steps", task_bots.travel_prep),
            ("Job follow-ups", task_bots.career_follow_ups), ("Value alerts", task_bots.value_alerts), ("Your next trip", _next_trip))


def _reviews(pending, listed):
    """Waiting reviews as rows. One with steps to approve comes first and keeps its own Confirm; a notice whose items are
    all in the list already adds nothing. The daily review only repeats the others' first items."""
    rows, seen = [], set(listed)
    own = lambda review, item: identity(item["id"].split(":", 1)[-1] if review["bot"] == "daily_review" else item["id"])
    for review in sorted(pending, key=lambda review: review["bot"] == "daily_review"):
        keys = [own(review, item) for item in review["items"]]
        steps, fresh = [item for item in review["items"] if item["action"]], [item for item, key in zip(review["items"], keys) if key not in seen]
        if not steps and not fresh:
            continue
        seen.update(keys)
        first = (steps or fresh)[0]
        more = len(review["items"]) - 1
        rows.append(dict(key=f"review:{review['proposal_id']}", group="ok" if steps else "check", tone="warning" if steps else "info",
                         why="Needs your OK" if steps else "Worth checking", title=f"{review['label']}: {first['title']}",
                         detail=f"and {more} more" if more else "", url=first["url"], review=review, day=None))
    return rows, {key for review in pending if any(item["action"] for item in review["items"]) for key in (own(review, item) for item in review["items"])}


def for_you_today(user, attention, pending, today=None) -> dict:
    today = today or timezone.localdate()
    dated = []
    for name, reader in _sources():
        try:
            dated += reader(user, today)
        except Exception:  # one unreadable part is named; the others still show
            LOGGER.exception("%s could not be read for Home", name)
            dated.append({"id": f"unread:{name}", "title": f"{name} could not be read just now", "detail": "Your records are unchanged.",
                          "url": "/settings/diagnostics/"})
    listed = {identity(item["id"]) for item in dated} | {identity(item["key"]) for item in attention}
    reviews, waiting = _reviews(pending, listed)
    rows = {row["key"]: row for row in reviews}
    for item in dated:
        key = identity(item["id"])
        if key in waiting or key in rows:
            continue
        day, alert = due_day(item["id"]), item["id"].startswith(("value:", "unread:")) or item["id"] == "reminder:unreadable"
        group, why = when(day, today) if day else ("check", "Worth checking") if alert else ("soon", "Coming up")
        rows[key] = dict(key=key, group=group, why=why, title=item["title"], detail=item["detail"], url=item["url"], day=day,
                         tone="danger" if group == "overdue" else "warning" if group == "today" or alert else "")
    papers = [row for key, row in rows.items() if key.startswith("doc:")]
    counted = {"vehicle:expired": sum(row["group"] == "overdue" for row in papers), "vehicle:expiring": sum(row["group"] != "overdue" for row in papers)}
    for item in attention:
        key = identity(item["key"])
        if key in waiting or key in rows or counted.get(key, 0) >= item.get("count", 1):
            continue  # those papers are listed one by one
        rows[key] = dict(key=key, group="check", why=item["area"], title=item["text"], detail="", url=item["url"], action=item["action"],
                         tone=item["tone"], day=None, spent=item.get("spent"), limit=item.get("limit"))
    ordered = sorted(rows.values(), key=lambda row: (ORDER.index(row["group"]), TONES.index(row["tone"]), row["day"] or date.max, row["title"]))
    return {"rows": ordered[:VISIBLE], "more": ordered[VISIBLE:], "now": sum(row["group"] != "soon" for row in ordered)}
