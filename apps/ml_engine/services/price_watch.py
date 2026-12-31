"""Shopping decisions and price watch (ALFRED 3.0: L3-SHOP): what the person thinks of buying, the prices they saw, and what each choice costs.

There is no live price source: every price is one the person typed or took from their own records, with its date and where it
is from. Kept in the encrypted household vault and never sent anywhere. Fixed rules only; ALFRED buys nothing.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import reduce
from uuid import uuid4

from django.db.models import Q

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE, money_text

from . import affordability, decisions
from .chat_reminders import ReminderError
from .household import WORD, _about, _amount, _day, _text, _words, editing, load
from .kitchen import _whole

URL = "/household/shopping/"
WHY = {"need": "A need", "replacement": "Replaces something I have", "want": "A want"}
LIMITS = {"buys": 40, "options": 6, "prices": 60}
ENOUGH = 5  # prices of one choice before "lowest so far" means anything
STALE = timedelta(days=30)
FORM = "Use the shopping form's own fields."
TRUST = {"typed": "You typed it", "record": "From your own records"}


def _charge(value):
    """An extra cost: "" is not known, 0 is free."""
    return "" if value in ("", None) else "0.00" if re.fullmatch(r"0+(?:\.0*)?", str(value).strip()) else _amount(value)


def _item(fields, old):
    if set(fields) != {"name", "why", "target", "currency"} or fields["why"] not in list(WHY) or fields["currency"] not in [code for code, _ in CURRENCY_CHOICES]:
        raise ReminderError(FORM)
    if old and old["prices"] and fields["currency"] != old["currency"]:
        raise ReminderError("The prices here are in another currency. Remove them first, or add this as a new thing.")
    return {"name": _text(fields["name"], 60, "What", required=True), "why": fields["why"], "target": _amount(fields["target"]) if fields["target"] not in ("", None) else "",
            "currency": fields["currency"], "options": old["options"] if old else {}, "prices": old["prices"] if old else {}}


def _now():
    """The vault does not keep the order things were added in, so each row says it."""
    from django.utils import timezone
    return timezone.now().isoformat(timespec="microseconds")


def _in_order(rows):
    return dict(sorted(rows.items(), key=lambda pair: pair[1]["added"]))


def _option(fields, old):
    if set(fields) != {"name", "delivery", "warranty", "warranty_months", "life_years"}:
        raise ReminderError(FORM)
    return {"name": _text(fields["name"], 80, "Model or shop", required=True), "delivery": _charge(fields["delivery"]), "warranty": _charge(fields["warranty"]),
            "warranty_months": _whole(fields["warranty_months"], 0, 600, "Warranty in months"), "life_years": _whole(fields["life_years"], 1, 100, "Years it should last"), "added": old["added"] if old else _now()}


def _add_price(item, option, on, price, source, trust, today, ref=""):
    if on > today.isoformat():
        raise ReminderError("The price has a later date than today.")
    row = {"option": option, "on": on, "price": price, "source": source, "trust": trust, "ref": ref}
    if any(row == {name: old[name] for name in row} for old in item["prices"].values()):
        raise ReminderError("This price is already recorded.")
    if len(item["prices"]) >= LIMITS["prices"]:
        raise ReminderError(f"One thing holds up to {LIMITS['prices']} prices. Remove an old one first.")
    item["prices"][uuid4().hex[:12]] = {**row, "added": _now()}


def records(user, item, data):
    """The person's own payments and things that name this item, newest first, not used here yet."""
    from apps.expenses.models import Expense
    used, currency, found = {row["ref"] for row in item["prices"].values()}, item["currency"], []
    for key, row in data["things"].items():
        if row.get("price") and row["bought_on"] and row["currency"] == currency and _about(_words(item["name"]), row["name"]):
            found.append({"ref": f"thing:{key}", "on": row["bought_on"], "price": row["price"], "source": f"Household list: {row['name']}"[:100]})
    for key, row in data["bills"].items():
        if row["currency"] == currency and _about(_words(item["name"]), row["name"]):
            found += [{"ref": f"bill:{key}:{paid['on']}", "on": paid["on"], "price": paid["amount"], "source": f"Bill you paid: {row['name']}"[:100]} for paid in row["paid"]]
    if words := [word for word in WORD.findall(item["name"]) if len(word) > 2]:
        named = reduce(lambda query, word: query & (Q(merchant__icontains=word) | Q(description__icontains=word)), words, Q())
        money = Q(currency=currency) | (Q(currency__isnull=True) | Q(currency="") if currency == RUPEE else Q(pk__in=[]))
        for row in Expense.objects.filter(named & money, user=user, direction="debit", classification="expense").order_by("-transaction_date", "-id")[:5]:
            found.append({"ref": f"spend:{row.pk}", "on": row.transaction_date.isoformat(), "price": str(row.amount), "source": f"Payment: {row.merchant or row.description}"[:100]})
    return sorted((row for row in found if row["ref"] not in used), key=lambda row: row["on"], reverse=True)[:5]


def _latest(item, option):
    """(key, row) of the newest price of this choice; of two on one day, the one added last."""
    rows = [(row["on"], row["added"], key) for key, row in item["prices"].items() if row["option"] == option]
    return (max(rows)[2], item["prices"][max(rows)[2]]) if rows else (None, None)


def _history(item, option, money):
    """What the recorded prices of one choice say, and nothing about any other price in the world."""
    rows = [row for row in item["prices"].values() if row["option"] == option]
    if len(rows) < ENOUGH:
        return f"{len(rows)} of the {ENOUGH} prices ALFRED needs before it can say what is low." if rows else ""
    low, since = min(rows, key=lambda row: (Decimal(row["price"]), row["on"])), min(row["on"] for row in rows)
    among = f"of the {len(rows)} prices you recorded since {date.fromisoformat(since):%d %b %Y}"
    if Decimal(_latest(item, option)[1]["price"]) == Decimal(low["price"]):
        return f"Lowest so far, {among}."
    return f"Lowest so far was {money(low['price'])} on {date.fromisoformat(low['on']):%d %b %Y}, {among}."


def compare(item, today):
    """Each choice's total cost and cost for each year of use, and which is lowest on what is known. A missing figure is named, never filled in."""
    money, rows = lambda amount: money_text(amount, item["currency"]), []
    for key, option in _in_order(item["options"]).items():
        _, price = _latest(item, key)
        extra = sum((Decimal(option[part]) for part in ("delivery", "warranty") if option[part]), Decimal(0))
        total = None if price is None else Decimal(price["price"]) + extra
        yearly = None if total is None or not option["life_years"] else total / option["life_years"]
        rows.append({"id": key, **option, "total": total, "yearly": yearly, "price_text": money(price["price"]) if price else "", "on": price["on"] if price else "", "source": price["source"] if price else "",
                     "trust": TRUST[price["trust"]] if price else "", "stale": bool(price) and date.fromisoformat(price["on"]) < today - STALE,
                     "total_text": "" if total is None else ("" if option["delivery"] else "at least ") + money(total),
                     "yearly_text": "" if yearly is None else ("" if option["delivery"] else "at least ") + money(yearly.quantize(Decimal("0.01"), ROUND_HALF_UP)), "history": _history(item, key, money)})
    missing = [f"{row['name']}: " + ", ".join(names) for row in rows if (names := [name for name, absent in (("price", row["total"] is None), ("delivery cost", not row["delivery"]), ("years it should last", not row["life_years"])) if absent])]
    best, verdict = None, ""
    if len(rows) > 1 and all(row["total"] is not None and row["delivery"] for row in rows):
        part = "yearly" if all(row["yearly"] is not None for row in rows) else "total"
        low = min(row[part] for row in rows)
        lowest = [row for row in rows if row[part] == low]
        if len(lowest) == 1:
            best = lowest[0]["id"]
            verdict = f"{lowest[0]['name']} costs the least " + ("for each year you would use it." if part == "yearly" else "in total. How long each one lasts is not known, so that is not counted.")
            verdict += "" if lowest[0]["total"] == min(row["total"] for row in rows) else " It is not the cheapest to buy."
        else:
            verdict = f"{' and '.join(row['name'] for row in lowest)} cost the same {'for each year of use' if part == 'yearly' else 'in total'}."
    return rows, best, verdict, missing


def _affordable(item, rows, best, facts):
    """The same card Recommendations shows, for the total cost of the lowest choice with a price."""
    priced = [row for row in rows if row["total"] is not None]
    if not priced:
        return None
    if item["currency"] != RUPEE:
        return {"text": "ALFRED works out what you can afford in rupees only.", "missing": []}
    row = next((row for row in priced if row["id"] == best), None) or min(priced, key=lambda row: row["total"])
    card = decisions.afford(facts, row["total"])
    return {"text": f"For {row['name']} at {row['total_text']}: {card['recommendation']}", "missing": card["missing"]}


def page(user, today):
    data, items = load(user), []
    facts = affordability.facts(user, today) if any(item["prices"] and item["currency"] == RUPEE for item in data["buys"].values()) else None
    for key, item in data["buys"].items():
        rows, best, verdict, missing = compare(item, today)
        items.append({"id": key, **{name: item[name] for name in ("name", "why", "target", "currency")}, "why_text": WHY[item["why"]], "target_text": money_text(item["target"], item["currency"]) if item["target"] else "",
                      "hit": _hit(item, today) is not None, "options": [{**row, "total": None, "yearly": None} for row in rows], "best": best, "verdict": verdict, "missing": missing, "afford": _affordable(item, rows, best, facts),
                      "prices": sorted(({"id": price, "option": item["options"][row["option"]]["name"], "on": row["on"], "text": money_text(row["price"], item["currency"]), "source": row["source"], "trust": TRUST[row["trust"]]}
                                        for price, row in item["prices"].items()), key=lambda row: (row["on"], item["prices"][row["id"]]["added"]), reverse=True),
                      "records": [{**row, "text": money_text(row["price"], item["currency"])} for row in records(user, item, data)]})
    return {"revision": data["revision"], "today": today.isoformat(), "items": sorted(items, key=lambda item: item["name"].lower())}


def _hit(item, today):
    """(price key, row) when the newest price of some choice, not older than a month, is at or below the target."""
    if not item["target"]:
        return None
    found = [(key, row) for option in item["options"] for key, row in [_latest(item, option)] if row and date.fromisoformat(row["on"]) >= today - STALE and Decimal(row["price"]) <= Decimal(item["target"])]
    return min(found, key=lambda pair: Decimal(pair[1]["price"])) if found else None


def due_items(user, today):
    from .task_bots import _item as notice
    items = []
    for key, item in load(user)["buys"].items():
        if hit := _hit(item, today):
            price, row = hit
            items.append(notice(f"price:{key}:{price}", f"{item['name']}: {money_text(row['price'], item['currency'])}, within your target of {money_text(item['target'], item['currency'])}",
                                f"The price you recorded on {date.fromisoformat(row['on']):%d %b %Y}, from {row['source']}. ALFRED does not check shops, so look again before you buy.", URL))
    return items


ACTIONS = {"save_buy", "remove_buy", "save_option", "remove_option", "add_price", "take_price", "remove_price"}


def change(user, action, fields, revision):
    from django.utils import timezone
    if not isinstance(fields, dict) or type(revision) is not int or action not in ACTIONS:
        raise ReminderError(FORM)
    fields, today = dict(fields), timezone.localdate()
    with editing(user, revision) as data:
        buys, identity = data["buys"], fields.pop("id", None)
        if (identity is not None or action != "save_buy") and (not isinstance(identity, str) or identity not in buys):
            raise ReminderError("That entry is no longer in your list.")
        item = buys.get(identity)
        if action == "save_buy":
            if item is None and len(buys) >= LIMITS["buys"]:
                raise ReminderError(f"This list holds up to {LIMITS['buys']} things. Remove one first.")
            buys[identity or uuid4().hex[:12]] = _item(fields, item)
            return
        option = fields.pop("option", None) if "option" in action or action in ("add_price", "take_price") else None
        if (option is not None or action in ("remove_option", "add_price", "take_price")) and (not isinstance(option, str) or option not in item["options"]):
            raise ReminderError("Choose one of the models or shops here.")
        if action == "save_option":
            if option is None and len(item["options"]) >= LIMITS["options"]:
                raise ReminderError(f"Compare up to {LIMITS['options']} at a time. Remove one first.")
            item["options"][option or uuid4().hex[:12]] = _option(fields, item["options"].get(option))
        elif action == "add_price":
            if set(fields) != {"on", "price", "source"}:
                raise ReminderError(FORM)
            _add_price(item, option, _day(fields["on"], "Seen on", required=True), _amount(fields["price"]), _text(fields["source"], 100, "Where you saw it", required=True), "typed", today)
        elif action == "take_price":
            found = next((row for row in records(user, item, data) if row["ref"] == fields.get("ref")), None) if set(fields) == {"ref"} else None
            if found is None:
                raise ReminderError("That record is no longer there.")
            _add_price(item, option, found["on"], found["price"], found["source"], "record", today, found["ref"])
        elif action == "remove_price":
            if set(fields) != {"price"} or not isinstance(fields["price"], str) or fields["price"] not in item["prices"]:
                raise ReminderError("That price is no longer in your list.")
            del item["prices"][fields["price"]]
        elif fields:
            raise ReminderError(FORM)
        elif action == "remove_option":
            del item["options"][option]
            item["prices"] = {key: row for key, row in item["prices"].items() if row["option"] != option}
        else:
            del buys[identity]
