"""Subscriptions, memberships and agreements in the expiry list (ALFRED 3.0: L3-EXPIRY; owner 2026-12-29).

Kept in the encrypted household list. Steady monthly charges ALFRED already finds are only suggested: the person saves each
one. ALFRED never cancels anything, and shows where to cancel only when the person wrote it down.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE, money_text

from .bills import REPEATS
from .chat_reminders import ReminderError, _day_in
from .household import LEAD, URL, _amount, _day, _text

KINDS = {"subscription": "Subscription", "membership": "Membership", "domain": "Domain or website", "agreement": "Agreement, such as rent or staff", "other": "Other"}
EVERY = {key: f"Renews {label.lower()}" if key != "0" else "Ends on that day" for key, label in REPEATS.items()}
FIELDS = {"name", "kind", "ends_on", "every", "cost", "currency", "cancel_at", "note", "charge"}
USED = {"": "Not asked yet", "yes": "Still used", "no": "Not used any more"}  # added 2026-12-31: an older row has none, which means not asked
MONTHLY_LEAD = timedelta(days=3)  # a month's notice for a monthly charge would never stop


def clean(fields):
    fields = {"used": "", **fields}
    if set(fields) != FIELDS | {"used"} or not all(isinstance(value, str) for value in fields.values()) or fields["kind"] not in KINDS or fields["every"] not in EVERY or fields["used"] not in USED or (fields["cost"] and fields["currency"] not in dict(CURRENCY_CHOICES)):
        raise ReminderError("Use the subscription form's own fields.")
    return {"name": _text(fields["name"], 80, "Name", required=True), "kind": fields["kind"], "ends_on": _day(fields["ends_on"], "Ends or renews on"), "every": fields["every"],
            "cost": _amount(fields["cost"]) if fields["cost"] else "", "currency": fields["currency"] if fields["cost"] else "",
            "cancel_at": _text(fields["cancel_at"], 200, "Where to cancel"), "note": _text(fields["note"], 300, "Note"), "charge": _text(fields["charge"], 130, "Charge"), "used": fields["used"]}


def next_on(row, today):
    """The day it ends, or for one that renews by itself the next renewal from today; None when no date is known."""
    if not row["ends_on"]:
        return None
    first, step = date.fromisoformat(row["ends_on"]), int(row["every"])
    day, months = first, first.year * 12 + first.month - 1
    while step and day < today:
        months += step
        day = _day_in(months // 12, months % 12 + 1, first.day)  # the 31st stays the 31st after a short month
    return day


def endings(rows, today):
    return [{"name": row["name"], "what": "Renews" if row["every"] != "0" else "Ends", "on": day.isoformat(), "url": ""} for row in rows.values() if (day := next_on(row, today))]


def listed(rows, today):
    out = [{"id": key, "used": "", **row, "next_on": day.isoformat() if (day := next_on(row, today)) else "", "kind_text": KINDS[row["kind"]], "every_text": EVERY[row["every"]],
            "cost_text": money_text(row["cost"], row["currency"]) if row["cost"] else ""} for key, row in rows.items()]
    return sorted(out, key=lambda row: (row["next_on"] or "9999", row["name"].lower()))


def yearly(rows):
    """What the renewing ones cost a year, as {currency: (all, those marked as not used)}. One without a cost is not counted; yearly_text says so."""
    sums = {}
    for row in rows.values():
        if row["cost"] and int(row["every"]):
            cost, (every, unused) = Decimal(row["cost"]) * 12 / int(row["every"]), sums.get(row["currency"], (Decimal("0"), Decimal("0")))
            sums[row["currency"]] = every + cost, unused + (cost if row.get("used") == "no" else 0)
    return sums


def yearly_text(rows):
    sums = sorted(yearly(rows).items())
    both = [" and ".join(money_text(pair[side], currency) for currency, pair in sums if pair[side]) for side in (0, 1)]
    if unknown := sum(not row["cost"] and row["every"] != "0" for row in rows.values()):
        said = f"{unknown} {'has' if unknown == 1 else 'have'} no cost written."
        both[0] = both[0] and f"At least {both[0]}"
    return ((f"{both[0]} a year in all" + (f", {both[1]} of it for ones you no longer use." if both[1] else ".") if both[0] else "") + (f" {said}" if unknown else "")).strip()


def due(rows, today):
    from .task_bots import _item
    items = []
    for key, row in rows.items():
        day, renews = next_on(row, today), row["every"] != "0"
        if not day or not today <= day <= today + (MONTHLY_LEAD if row["every"] == "1" else LEAD):
            continue
        cost = f"{money_text(row['cost'], row['currency'])}. " if row["cost"] else ""
        items.append(_item(f"member:{key}:{day.isoformat()}", f"{row['name']} {'renews' if renews else 'ends'} {day:%d %b %Y}",
                           cost + ("If you no longer use it, cancel with the provider before that day; ALFRED never cancels for you." if renews else "Renew it with the provider if you still need it."), URL))
    return items


def suggestions(user, rows, today):
    """Steady monthly charges that are not in the list yet, ready for the person to check and save."""
    from .task_bots import steady_charges
    known, names, found = {row["charge"] for row in rows.values()}, {row["name"].casefold() for row in rows.values()}, []
    for merchant, currency, last, months in steady_charges(user, today):
        charge, name = f"{' '.join(merchant.split())[:120]}:{currency or ''}", " ".join(last["merchant"].split())[:80]
        if charge in known or name.casefold() in names:
            continue
        cost = str(last["amount"])
        found.append({"charge": charge, "name": name, "cost": cost, "currency": currency or RUPEE, "every": "1", "kind": "subscription",
                      "ends_on": next_on({"ends_on": last["transaction_date"].isoformat(), "every": "1"}, today + timedelta(days=1)).isoformat(),
                      "text": f"About {money_text(cost, currency or RUPEE)}, charged in {months} different months, last on {last['transaction_date']:%d %b %Y}"})
    return found[:20]
