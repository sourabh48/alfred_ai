"""Bills (ALFRED 3.0: L3-BILLS; owner 2026-12-29): what is due, how much, the late fee, and what was paid.

Bills live in the person's encrypted household list; no outside AI gets them. ALFRED never pays: it shows a UPI code the
person scans and approves in their own app. Marking a bill as paid changes no money record; the bank statement brings that.
The units on an electricity bill, and its slabs as the person typed them from it, give the cost of each unit (L3-ENERGY).
Reading a bill's photo, PDF or text uses fixed rules on this PC and only fills in the form.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote, urlencode
from uuid import uuid4

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE, counts_in_rupees, money_text

from .chat_reminders import ReminderError, _day_in, _when
from .household import AMOUNT, _about, _amount, _day, _text, _words, editing, load

logger = logging.getLogger(__name__)
URL = "/bills/"
LIMIT, KEPT = 100, 36  # bills, and payments remembered for each
KINDS = {"electricity": "Electricity", "water": "Water", "gas": "Gas", "broadband": "Broadband", "mobile": "Mobile", "dth": "TV and DTH", "other": "Other"}
REPEATS = {"0": "Once", "1": "Every month", "2": "Every 2 months", "3": "Every 3 months", "6": "Every 6 months", "12": "Every year"}
FIELDS = {"name", "kind", "amount", "currency", "due_on", "repeat", "late_fee", "upi", "reference", "note"}
UPI = re.compile(r"[A-Za-z0-9._-]{2,64}@[A-Za-z][A-Za-z0-9]{1,30}")
KIND_WORDS = (("electricity", r"electric\w*|\bkwh\b|units?\s+consumed|power\s+(?:bill|supply|distribution)"), ("broadband", r"broadband|fib(?:er|re)|internet"),
              ("dth", r"\bdth\b|set[\s-]?top|satellite\s+tv|tata\s+play|dish\s+tv|sun\s+direct|\btv\b"), ("gas", r"\bgas\b|\bpng\b|\blpg\b|\bscm\b"),
              ("water", r"\bwater\b|kilolit|sewerage"), ("mobile", r"\bmobile\b|postpaid|prepaid|\bsim\b|\bphone\b"))
_WHAT = r"(?P<what>[^?!.,\d]{2,60}?)"
PAID = re.compile(rf"^(?:i\s+(?:have\s+|just\s+)*|i'?ve\s+(?:just\s+)?)?paid\s+(?:my\s+|the\s+|our\s+)?{_WHAT}\s+bill(?:\s+(?P<when>today|yesterday))?$", re.I)
DUE = re.compile(rf"^(?:when(?:'s|\s+is)\s+(?:my\s+|the\s+|our\s+)?{_WHAT}\s+bill(?:\s+payment)?\s+due|how\s+much\s+is\s+(?:my|the|our)\s+{_WHAT.replace('what', 'what2')}\s+bill)$", re.I)
ADD = re.compile(rf"^(?P<do>add|update)\s+(?:(?:an?\s+|my\s+|the\s+|our\s+)?(?P<new>another|separate|second)\s+|an?\s+|my\s+|the\s+|our\s+)?{_WHAT}\s+bill\s+(?:of|for|to)\s+(?:₹|rs\.?|inr)?\s*(?P<amount>\d[\d,]*(?:\.\d{{1,2}})?)(?:\s*rupees)?\s+due\s+(?P<when>.+)$", re.I)


def kind_of(text):
    """The one kind of bill the words name most, or "other"."""
    counts = {kind: len(re.findall(words, text, re.I)) for kind, words in KIND_WORDS}
    best = max(counts.values())
    return next(kind for kind, count in counts.items() if count == best) if best else "other"


def _number(value, name, places):
    text = str(value).strip().replace(",", "") if AMOUNT.fullmatch(str(value).strip()) else ""
    if not re.fullmatch(rf"\d{{1,7}}(?:\.\d{{1,{places}}})?", text):
        raise ReminderError(f"{name}: write a number with up to {places} decimals.")
    return f"{Decimal(text).normalize():f}"


def _slabs(fields):
    """Units up to each step and the price of one unit in it, as the person's own bill prints them; the last step may be open."""
    if set(fields) != {"on", "rows"} or not isinstance(fields["rows"], list) or len(fields["rows"]) > 8 or not all(isinstance(row, dict) and set(row) == {"upto", "rate"} for row in fields["rows"]):
        raise ReminderError("Use the slab form's own fields.")
    rows = [{"upto": _number(row["upto"], "Up to units", 3) if row["upto"] != "" else "", "rate": _number(row["rate"], "Price of a unit", 4)} for row in fields["rows"]]
    steps = [Decimal(row["upto"]) for row in rows if row["upto"]]
    if any(not row["upto"] for row in rows[:-1]) or any(high <= low for low, high in zip([Decimal("0"), *steps], steps)):
        raise ReminderError("Write the slabs from the lowest to the highest. Only the last one may have no upper limit.")
    return {"on": _day(fields["on"], "Date of the bill", required=True), "rows": rows} if rows else {}


def _bill(fields, old=None):
    if set(fields) - {"units"} != FIELDS or fields["kind"] not in KINDS or fields["repeat"] not in REPEATS or fields["currency"] not in dict(CURRENCY_CHOICES):
        raise ReminderError("Use the bill form's own fields.")
    if old and (old["paid"] or old.get("slabs")) and fields["currency"] != old["currency"]:
        raise ReminderError("The payments or slabs here are in another currency. Undo them first, or add this as a new bill.")
    upi = _text(fields["upi"], 100, "UPI ID")
    if upi and not UPI.fullmatch(upi):
        raise ReminderError("UPI ID: write it like name@bank, or leave it empty.")
    row = {"name": _text(fields["name"], 80, "Biller", required=True), "kind": fields["kind"], "amount": _amount(fields["amount"]) if fields["amount"] else "",
           "currency": fields["currency"], "due_on": _day(fields["due_on"], "Due on", required=True), "repeat": fields["repeat"],
           "late_fee": _amount(fields["late_fee"]) if fields["late_fee"] else "", "upi": upi, "reference": _text(fields["reference"], 60, "Customer number"),
           "note": _text(fields["note"], 300, "Note"), "units": _number(fields["units"], "Units", 3) if fields["kind"] == "electricity" and fields.get("units") else "",
           "slabs": old.get("slabs", {}) if old else {}, "paid": old["paid"] if old else []}
    # A bill of the 31st falls on 28 February and must go back to the 31st in March.
    row["day"] = old["day"] if old and old["due_on"] == row["due_on"] else date.fromisoformat(row["due_on"]).day
    if row["repeat"] != "0" and _is_paid(row):
        _move_on(row)
    return row


def _is_paid(row):
    return bool(row["paid"]) and row["paid"][-1]["due"] == row["due_on"]


def _move_on(row):
    row["due_on"], row["amount"], row["units"] = _next(row), "", ""  # the next bill's amount and units are not known until it comes


def _next(row):
    due = date.fromisoformat(row["due_on"])
    months = due.year * 12 + due.month - 1 + int(row["repeat"])
    return _day_in(months // 12, months % 12 + 1, row["day"]).isoformat()


def is_open(row):
    return row["repeat"] != "0" or not _is_paid(row)


def _pay(row, amount, on):
    row["paid"] = [*row["paid"], {"amount": amount, "on": on, "due": row["due_on"], "asked": row["amount"], "units": row.get("units", "")}][-KEPT:]
    if row["repeat"] != "0":
        _move_on(row)


def change(user, action, fields, revision):
    """One change from the page, checked against the list the person was looking at."""
    if not isinstance(fields, dict) or type(revision) is not int:
        raise ReminderError("Use the bill form's own fields.")
    fields = dict(fields)
    identity = fields.pop("id", None)
    with editing(user, revision) as data:
        rows = data["bills"]
        if identity is not None and (not isinstance(identity, str) or identity not in rows):
            raise ReminderError("That bill is no longer in your list.")
        if action == "save_bill":
            if identity is None and len(rows) >= LIMIT:
                raise ReminderError(f"This list holds up to {LIMIT} bills. Remove one first.")
            rows[identity or uuid4().hex[:12]] = _bill(fields, rows.get(identity))
        elif identity is None or action not in ("pay_bill", "unpay_bill", "remove_bill", "set_units", "save_slabs"):
            raise ReminderError("This change is not supported.")
        elif action == "pay_bill":
            if set(fields) != {"amount", "on"} or not is_open(rows[identity]):
                raise ReminderError("Give the amount and the day you paid.")
            _pay(rows[identity], _amount(fields["amount"]), _day(fields["on"], "Paid on", required=True))
        elif action in ("set_units", "save_slabs"):
            row = rows[identity]
            if row["kind"] != "electricity":
                raise ReminderError("Only an electricity bill has units.")
            if action == "save_slabs":
                row["slabs"] = _slabs(fields)
                return
            entry = next((paid for paid in row["paid"] if paid["due"] == fields.get("due")), None)
            if set(fields) != {"due", "units"} or entry is None:
                raise ReminderError("Choose one of the bills you paid.")
            entry["units"] = _number(fields["units"], "Units", 3)
        elif fields:
            raise ReminderError("Use the bill form's own fields.")
        elif action == "unpay_bill":
            row = rows[identity]
            if not row["paid"]:
                raise ReminderError("This bill has no payment to undo.")
            last = row["paid"][-1]
            due = date.fromisoformat(last["due"])
            row.update(paid=row["paid"][:-1], due_on=last["due"], amount=last["asked"], units=last.get("units", ""), day=row["day"] if _day_in(due.year, due.month, row["day"]) == due else due.day)
        else:
            del rows[identity]


def upi_link(row):
    """The payment the person's own UPI app opens and asks them to approve, or "" when it cannot be made."""
    if not row["upi"] or not row["amount"] or row["currency"] != RUPEE or not is_open(row):
        return ""
    return "upi://pay?" + urlencode({"pa": row["upi"], "pn": row["name"][:20], "am": row["amount"], "cu": "INR"}, quote_via=quote, safe="@")


def code(user, identity):
    from alfred_ai.services import qr
    row = load(user)["bills"].get(identity)
    link = upi_link(row) if row else ""
    if not link:
        raise ReminderError("A payment code needs the bill's amount in rupees and its UPI ID.")
    try:
        return qr.svg(link, label="UPI code that pays this bill")
    except ValueError:
        raise ReminderError("The UPI ID is too long for a code. Pay from your UPI app instead.") from None


def _seen_paid(user, rows, today):
    """A payment of exactly this amount near the due date, for the person to confirm. It is a hint, never a decision."""
    from apps.expenses.models import Expense
    waiting = {key: row for key, row in rows.items() if row["amount"] and is_open(row)}
    if not waiting:
        return {}
    amounts = {Decimal(row["amount"]) for row in waiting.values()}
    spent = list(Expense.objects.filter(user=user, direction="debit", amount__in=amounts, transaction_date__gte=min(date.fromisoformat(row["due_on"]) for row in waiting.values()) - timedelta(days=25),
                                        transaction_date__lte=today).order_by("transaction_date", "id").values("amount", "currency", "transaction_date", "merchant"))
    found = {}
    for key, row in waiting.items():
        due, last = date.fromisoformat(row["due_on"]), row["paid"][-1]["on"] if row["paid"] else ""
        for entry in spent:
            same = counts_in_rupees(entry["currency"]) if row["currency"] == RUPEE else entry["currency"] == row["currency"]
            day = entry["transaction_date"]
            if same and entry["amount"] == Decimal(row["amount"]) and day >= due - timedelta(days=25) and day.isoformat() > last:
                found[key] = {"on": day.isoformat(), "to": entry["merchant"] or "an unnamed payee"}
                break
    return found


_FILLER = _words("credit card emi loan rent bill payment due monthly my the for to of bank ltd limited")
_HOMES = _words("house home flat room")


def card_words(account):
    return "card", _words(f"{account.bank_name or ''} {account.nickname or ''} {(account.account_number or '')[-4:]}") - _FILLER


def loan_words(loan):
    from apps.loans.services.loan_intelligence import full_lender_name
    return "loan", _words(f"{loan.lender} {full_lender_name(loan.lender) or ''} {loan.get_loan_type_display()}") - _FILLER


def _already(name, counted):
    """True when a bill's name says a card, loan or rent that is in the sum already, by its bank or as the only one there is;
    None when it may be one; False when its name says none of these."""
    words = _words(name)
    kind = "card" if "card" in words else "loan" if words & {"emi", "loan"} else "rent" if "rent" in words else ""
    known, rest = [theirs for what, theirs in counted if what == kind], words - _FILLER - (_HOMES if kind == "rent" else set())
    if not known:
        return False
    return True if (any(rest <= theirs for theirs in known) if rest else len(known) == 1) else None


def _in_costs(rows, user, month):
    """{bill: who was paid} for the repeating bills the person's monthly costs already hold, from the full months those costs come
    from. By the bill's own name or an earlier payment of it; otherwise by a similar amount near the due day, once when the
    payment's words say the same kind of bill, in two months when only its category says it is a household bill."""
    from apps.expenses.models import Expense
    spent = [{**row, "text": f"{row['merchant']} {row['raw_description']} {row['description']}"} for row in
             Expense.objects.filter(user=user, direction="debit", transaction_date__gte=month - timedelta(days=92), transaction_date__lt=month)
             .in_rupee_totals().order_by("transaction_date", "id").values("id", "transaction_date", "amount", "category", "merchant", "raw_description", "description")]
    held, used = {}, set()
    repeating = {key: row for key, row in rows.items() if row["repeat"] != "0"}
    for key, row in repeating.items():
        name, before = _words(row["name"]), [(date.fromisoformat(entry["on"]), Decimal(entry["amount"])) for entry in row["paid"]]
        same = [entry for entry in spent if (name and name <= _words(entry["text"])) or any(entry["amount"] == was and abs((entry["transaction_date"] - on).days) <= 10 for on, was in before)]
        if same:
            held[key] = same[-1]["merchant"]
            used |= {entry["id"] for entry in same}
    for key, row in repeating.items():
        if key in held or not row["amount"] or row["currency"] != RUPEE or row["kind"] == "other":
            continue
        amount, months = Decimal(row["amount"]), {}
        for entry in spent:  # one payment holds one bill
            apart, kind = abs(entry["transaction_date"].day - row["day"]), kind_of(entry["text"])
            if entry["id"] in used or min(apart, 31 - apart) > 10 or abs(entry["amount"] - amount) > amount * 2 / 5 or not (
                    kind == row["kind"] or (kind == "other" and entry["category"] in ("utilities", "bills"))):
                continue
            best = months.get(entry["transaction_date"].month)
            if best is None or abs(entry["amount"] - amount) < abs(best["amount"] - amount):
                months[entry["transaction_date"].month] = entry
        if len(months) > 1 or any(kind_of(entry["text"]) == row["kind"] for entry in months.values()):
            held[key] = list(months.values())[-1]["merchant"]
            used |= {entry["id"] for entry in months.values()}
    return held


def unpaid(user, today, until, *, counted=(), usual=False):
    """The rupee bills still to pay by that day, overdue ones too: {"total", "ids", "text": them by name, "notes": what is not
    counted and why}. So that nothing counts twice, a bill for something in `counted` (card_words, loan_words) is left out, and
    with `usual` also one the person's monthly costs already hold. When that is not sure the bill counts, and the note says so."""
    found = {"total": Decimal("0"), "ids": [], "text": "", "notes": []}
    try:
        rows = {key: row for key, row in load(user)["bills"].items() if is_open(row) and row["due_on"] <= until.isoformat()}
    except (RuntimeError, OSError, sqlite3.Error):
        logger.warning("The saved bills could not be read for a money answer")
        return {**found, "notes": ["Your saved bills could not be opened just now, so none is counted."]}
    if not rows:
        return found
    paid, held = _seen_paid(user, rows, today), _in_costs(rows, user, today.replace(day=1)) if usual else {}
    named = []
    for key, row in sorted(rows.items(), key=lambda pair: pair[1]["due_on"]):
        name, dates = row["name"], [row["due_on"]]
        while row["repeat"] != "0" and (following := _next({**row, "due_on": dates[-1]})) <= until.isoformat():
            dates.append(following)
        if row["currency"] != RUPEE:
            found["notes"].append(f"The {name} bill is in {row['currency']} and is not counted.")
        elif (already := _already(name, counted)):
            found["notes"].append(f"The {name} bill is not counted again: your rent, EMIs and cards are already in the sum.")
        elif key in held:
            found["notes"].append(f"The {name} bill is not counted again: your monthly costs already hold it{f', paid to {held[key]}' if held[key] else ''}.")
        elif key in paid and len(dates) == 1:
            found["notes"].append(f"The {name} bill looks paid on {date.fromisoformat(paid[key]['on']):%d %b}, so it is not counted.")
        elif not row["amount"]:
            found["notes"].append(f"No amount is entered for the {name} bill due {date.fromisoformat(row['due_on']):%d %b}, so it is not counted; add it on Bills.")
        else:
            times = len(dates) - (key in paid)
            found["total"] += Decimal(row["amount"]) * times
            found["ids"].append(f"bill:{key}:{row['due_on']}")
            if already is None:
                found["notes"].append(f"The {name} bill is counted. If it is a card, loan or rent already in the sum, it is counted twice; give it the same bank name.")
            named.append(f"{name} {money_text(row['amount'])}" + (f" × {times}" if times > 1 else f" due {date.fromisoformat(dates[-1]):%d %b}"))
    if named:
        found["text"] = f"Unpaid bills by {until:%d %b}: {', '.join(named)}."
    return found


def _slab_text(row, units, amount):
    """What the typed slabs make of one bill's units, in words, with what the last unit cost."""
    show, slabs = lambda value: money_text(value, row["currency"]), row.get("slabs") or {}
    if not slabs or not units:
        return ""
    total, low, parts, last = Decimal("0"), Decimal("0"), [], None
    for slab in slabs["rows"]:
        high, rate = Decimal(slab["upto"]) if slab["upto"] else units, Decimal(slab["rate"])
        used = min(units, high) - low
        if used <= 0:
            break
        parts.append(f"{used.normalize():f} × {rate:f}")
        total, low, last = total + used * rate, min(units, high), (low, rate)
    if low < units:
        return f"Your slabs stop at {low.normalize():f} units, so this bill cannot be split into them."
    total = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if total > amount:
        return f"Your slabs give {show(total)}, more than the bill. Check them against the bill."
    ten = min(Decimal("10"), units - last[0])
    return (f"By your slabs: {' + '.join(parts)} = {show(total)}; the other {show(amount - total)} is fixed charges, tax and anything else on the bill. "
            f"The last units cost {show(last[1])} each, so {ten.normalize():f} fewer would have saved about {show((ten * last[1]).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))} before tax.")


def _energy(row):
    """Units and cost of each electricity bill, newest first, each beside the bill before it that has its units."""
    bills = [{"due": paid["due"], "amount": paid["asked"] or paid["amount"], "units": paid.get("units", ""), "paid": True} for paid in row["paid"]]
    if is_open(row) and (row["amount"] or row.get("units")):
        bills.append({"due": row["due_on"], "amount": row["amount"], "units": row.get("units", ""), "paid": False})
    out, before = [], None
    for bill in sorted(bills, key=lambda bill: bill["due"]):
        units, amount = Decimal(bill["units"] or 0), Decimal(bill["amount"] or 0)
        line = {**bill, "amount_text": money_text(amount, row["currency"]) if amount else "", "per_unit": money_text((amount / units).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), row["currency"]) if units and amount else "",
                "change": "", "slabs": _slab_text(row, units, amount) if amount else ""}
        if bill["units"]:
            if before:
                gap, was = units - before[1], date.fromisoformat(before[0])
                share = f" ({abs(gap / before[1] * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%)" if before[1] else ""
                line["change"] = f"{abs(gap).normalize():f} units {'more' if gap > 0 else 'less'}{share} than the bill due {was:%d %b %Y}" if gap else f"The same units as the bill due {was:%d %b %Y}"
            before = (bill["due"], units)
        out.append(line)
    return out[::-1]


def page(user, today):
    data = load(user)
    rows, seen = data["bills"], _seen_paid(user, data["bills"], today)
    show = lambda value, row: money_text(value, row["currency"]) if value else ""
    out, totals, unknown = [], {}, 0
    for key, row in rows.items():
        days, still = (date.fromisoformat(row["due_on"]) - today).days, is_open(row)
        out.append({"id": key, **{name: row[name] for name in FIELDS}, "open": still, "days": days, "units": row.get("units", ""), "slabs": row.get("slabs") or {}, "energy": _energy(row) if row["kind"] == "electricity" else [], "kind_text": KINDS[row["kind"]], "repeat_text": REPEATS[row["repeat"]],
                    "amount_text": show(row["amount"], row), "late_fee_text": show(row["late_fee"], row), "upi_link": upi_link(row), "seen_paid": seen.get(key),
                    "paid": [{"on": paid["on"], "text": show(paid["amount"], row)} for paid in reversed(row["paid"])]})
        if still and days <= 30:
            if row["amount"]:
                totals[row["currency"]] = totals.get(row["currency"], Decimal("0")) + Decimal(row["amount"])
            else:
                unknown += 1
    return {"revision": data["revision"], "bills": sorted(out, key=lambda row: (not row["open"], row["due_on"], row["name"].lower())),
            "totals": [money_text(total, currency) for currency, total in sorted(totals.items())], "unknown": unknown}


def due_items(user, today, days=7):
    """Open bills due within these days, and overdue ones, for Home, the briefing, the weekly review and the daily check."""
    from .task_bots import _item
    items = []
    for key, row in sorted(load(user)["bills"].items(), key=lambda pair: pair[1]["due_on"]):
        due = date.fromisoformat(row["due_on"])
        if not is_open(row) or due > today + timedelta(days=days):
            continue
        late = f"A late fee of {money_text(row['late_fee'], row['currency'])} applies after that day." if row["late_fee"] else ""
        last = f"The last one was {money_text(row['paid'][-1]['amount'], row['currency'])}. " if row["paid"] else ""
        items.append(_item(f"bill:{key}:{row['due_on']}", f"{row['name']}: {money_text(row['amount'], row['currency']) if row['amount'] else 'amount not entered'}, {'was due' if due < today else 'due'} {due:%d %b}",
                           " ".join(part for part in (late, "" if row["amount"] else last + "Add the amount when the bill comes.", "Mark it as paid when it is; ALFRED never pays for you.") if part), URL))
    return items


def _named(rows, what):
    wanted = _words(what)
    return [(key, row) for key, row in rows.items() if _about(wanted, row["name"]) or (wanted and wanted <= _words(KINDS[row["kind"]]))]


def _say(row):
    amount = money_text(row["amount"], row["currency"]) if row["amount"] else "the amount is not entered yet"
    return f"{row['name']}: {amount}, due {date.fromisoformat(row['due_on']):%d %b %Y}." if is_open(row) else f"{row['name']}: already paid."


def run(user, text, today):
    """A bill sentence in the person's own words, or None: "paid the electricity bill", "when is my water bill due"."""
    if match := ADD.match(text):
        due, _ = _when(re.sub(r"^(?=\d|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s)", "on ", match["when"], flags=re.I), today)
        if re.search(rf"\b(?:{_MONTHS})", match["when"], re.I) and not re.search(r"\d{4}", match["when"]) and due > today + timedelta(days=330):
            due = _day_in(due.year - 1, due.month, due.day)  # "due 5 January" said on the 20th is late, not a year away
        name = " ".join(match["what"].split())
        same = [] if match["new"] else [pair for pair in _named(load(user)["bills"], name) if is_open(pair[1])]
        update = match["do"].lower() == "update"
        if update and not same:
            return f"You have no saved {name} bill to update. Say \"add\" instead of \"update\" to save it."
        if update and len(same) > 1:
            return "Which one? " + " ".join(_say(old) for _, old in same[:5]) + " Say its full name, or change it on the Bills page."
        if update:
            key, old = same[0]
            if old["currency"] != RUPEE:
                return f"{old['name']} is not in rupees. Change it on the Bills page."
            with editing(user) as data:
                now = data["bills"].get(key)
                if now != old:
                    raise ReminderError("That bill just changed somewhere else. Say it again.")
                now.update(_bill({**{field: old[field] for field in FIELDS}, "amount": match["amount"], "due_on": due.isoformat()}, old))
            return f"Updated. {_say(now)}"
        if same:  # next month's copy of a saved bill: the person decides, never a silent second entry
            return ("Already in your list: " + " ".join(_say(old) for _, old in same[:5]) + f" Nothing was saved. To put the new amount and date on it, say \"update my {name} bill to {match['amount']} due {match['when']}\". "
                    f"For a second one, say \"add another {name} bill\" with its amount and date.")
        row = _bill({"name": name[:1].upper() + name[1:], "kind": kind_of(name), "amount": match["amount"], "currency": RUPEE, "due_on": due.isoformat(), "repeat": "0", "late_fee": "", "upi": "",
                     "reference": "", "note": ""})
        with editing(user) as data:
            if len(data["bills"]) >= LIMIT:
                raise ReminderError(f"This list holds up to {LIMIT} bills. Remove one first.")
            data["bills"][uuid4().hex[:12]] = row
        return f"Saved. {_say(row)} If it repeats, choose how often on the Bills page."
    if match := DUE.match(text):
        found = _named(load(user)["bills"], match["what"] or match["what2"])
        return " ".join(_say(row) for _, row in found[:5]) or None
    if match := PAID.match(text):
        found = [pair for pair in _named(load(user)["bills"], match["what"]) if is_open(pair[1])]
        if not found:
            return None  # not one of the saved bills: the spend card or the model answers as before
        if len(found) > 1:
            return "Which one? " + " ".join(_say(row) for _, row in found[:5]) + " Say its full name, or mark it on the Bills page."
        key, row = found[0]
        if not row["amount"]:
            return f"How much was {row['name']}? Its amount is not entered, so mark it as paid on the Bills page."
        on = today - timedelta(days=(match["when"] or "").lower() == "yesterday")
        with editing(user) as data:
            now = data["bills"].get(key)
            if now != row:
                raise ReminderError("That bill just changed somewhere else. Say it again.")
            _pay(now, row["amount"], on.isoformat())
        return f"Marked as paid: {row['name']}, {money_text(row['amount'], row['currency'])}. Your bank statement brings the spending itself." + (f" Next one is due {date.fromisoformat(now['due_on']):%d %b %Y}." if row["repeat"] != "0" else "")
    return None


# Reading a bill. A value is filled in only when the bill prints one clear answer; anything else stays empty for the person.
_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
_DATE = rf"(?:\d{{1,2}}[-/.]\d{{1,2}}[-/.](?:\d{{4}}|\d{{2}})|\d{{1,2}}(?:st|nd|rd|th)?[\s-]+(?:{_MONTHS})[a-z]*\.?,?[\s-]+(?:\d{{4}}|\d{{2}})|(?:{_MONTHS})[a-z]*\.?\s+\d{{1,2}},?\s+\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})(?!\d)"
# Which currency a figure is in, by the mark that touches it. A bill in a currency ALFRED does not keep, or in two, has no clear amount.
_MARKS = ((RUPEE, r"₹|(?<![a-z])(?:rs\.?|inr)(?![a-z])"), ("USD", r"(?<![a-z])(?:us)?\$|(?<![a-z])usd(?![a-z])"), ("EUR", r"€|(?<![a-z])eur(?![a-z])"), ("GBP", r"£|(?<![a-z])gbp(?![a-z])"),
          ("", r"(?<![a-z])(?!us\$)[a-z]{1,3}\$|¥|(?<![a-z])(?:aed|sar|qar|kwd|bhd|sgd|aud|cad|nzd|hkd|chf|jpy|cny|thb|myr|lkr|npr|bdt)(?![a-z])"))
_CREDIT = re.compile(r"(?<![\w-])-(?:₹|rs\.?\s*|inr\s*|\$|€|£)?\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s*cr(?![a-z])", re.I)  # money the biller owes back
_MONEY = r"(?:(?:₹|rs\.?|inr|us\$|\$|usd|€|eur|£|gbp)\s*(\d[\d,]*(?:\.\d{1,2})?)|(\d[\d,]*\.\d{2})|(\d{1,3}(?:,\d{2,3})+))(?![\d%])"
_GAP = r"[^\d₹]{0,60}?"
AFTER = r"(?:amount|payable|pay)\s+(?:(?:payable|due)\s+)?after(?:\s+(?:the\s+)?due\s+date)?"  # or after the date itself, which is taken out first
DUE_LABELS = (r"(?:payment\s+)?due\s+(?:date|on|by|before)", r"(?:pay|payable|payment)\s+(?:on\s+or\s+)?before", r"pay\s+by", r"last\s+date")
AMOUNT_LABELS = (r"(?:amount|total)\s+payable", r"total\s+(?:amount\s+)?due", r"amount\s+due", r"net\s+(?:amount\s+)?payable", r"(?:total\s+)?bill\s+amount", r"payable\s+amount", r"please\s+pay")
UNITS = re.compile(r"\b(?:units?\s+(?:consumed|billed|used)|(?:billed|consumed)\s+units?|(?:total|net)\s+(?:units?|consumption)|energy\s+consumed|consumption)[\s:.=()|-]*(?:(?:in\s+)?(?:kwh|units?))?[\s:.=()|-]*(\d[\d,]*(?:\.\d{1,3})?)(?![\d,./-]*\d)(?!\s*%)", re.I)  # only right after its label: a meter reading is not the units used
REFERENCE = re.compile(r"(?:consumer|customer|account|\bca|\bcrn|\bk)\s*(?:number|no\.?|id)\s*[:.#-]?\s*([A-Z0-9][A-Z0-9/-]{4,24})\b", re.I)
BILLERS = ("Tata Power", "Adani Electricity", "Torrent Power", "BSES Rajdhani", "BSES Yamuna", "BESCOM", "MSEDCL", "Mahavitaran", "TANGEDCO", "KSEB", "WBSEDCL", "CESC", "UPPCL", "TSSPDCL", "APSPDCL", "PSPCL",
           "Airtel", "JioFiber", "Jio", "BSNL", "ACT Fibernet", "Hathway", "Tata Play", "Dish TV", "Sun Direct", "Indraprastha Gas", "Mahanagar Gas", "Gujarat Gas", "Adani Gas", "GAIL Gas", "Indane", "Bharatgas",
           "HP Gas", "BWSSB", "Delhi Jal Board", "Vodafone Idea")


def _printed_date(text):
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|[.,]", lambda m: "" if m.group()[0].isalpha() else " ", re.sub(r"(?<=\d)[-/.](?=\d)", "/", text), flags=re.I)
    text = " ".join(re.sub(rf"\b({_MONTHS})[a-z]*", lambda m: m.group(1).title(), text.replace("-", " "), flags=re.I).split())
    for pattern in ("%d/%m/%Y", "%d/%m/%y", "%Y/%m/%d", "%d %b %Y", "%d %b %y", "%b %d %Y"):  # India prints the day first
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def _one(labels, text, value):
    """The value after the first label that has one, and only when the bill does not contradict itself there."""
    for label in labels:
        found = {read for match in re.finditer(rf"\b{label}\b{_GAP}{value}", text, re.I) if (read := next((group for group in match.groups() if group), None))}
        if found:
            return found
    return set()


def _prices(labels, text):
    """The amounts printed after these labels; one that is zero or cannot be an amount fills nothing in."""
    found = set()
    for raw in _one(labels, text, _MONEY):
        try:
            found.add(_amount(raw))
        except ReminderError:
            continue
    return found


def read(text, today):
    """The form's fields as far as a bill's text prints them clearly, what is still missing, and a scam warning."""
    from . import scam_check
    if not isinstance(text, str) or not text.strip():
        raise ReminderError("Nothing could be read. Type the bill in instead.")
    text = text[:20000]
    dates = {day for raw in _one(DUE_LABELS, text, rf"({_DATE})") if (day := _printed_date(raw)) and abs((day - today).days) <= 400}
    plain = _CREDIT.sub(" 0.00 ", re.sub(_DATE, " ", text, flags=re.I))  # a date between a label and its amount is not the amount
    marks = {code for code, mark in _MARKS if re.search(rf"(?:{mark})\s*\d|\d\s*(?:{mark})", plain, re.I)} or {RUPEE}
    late = _prices((AFTER,), plain)
    plain = re.sub(rf"\b{AFTER}\b{_GAP}{_MONEY}", " ", plain, flags=re.I)
    fee = _prices((r"late\s+(?:payment\s+)?(?:fee|charge|surcharge)s?", r"late\s+payment\s+surcharge"), plain)
    amounts = _prices(AMOUNT_LABELS, plain)
    currency = marks.pop() if len(marks) == 1 else ""
    if not currency:
        currency, fee, late, amounts = RUPEE, set(), set(), set()
    amount = amounts.pop() if len(amounts) == 1 else ""
    if not fee and len(late) == 1 and amount and Decimal(next(iter(late))) > Decimal(amount):
        fee = {str(Decimal(late.pop()) - Decimal(amount))}
    kind, reference = kind_of(text), REFERENCE.search(text)
    biller = next((name for name in BILLERS if re.search(rf"\b{re.escape(name)}\b", text, re.I)), "")
    fields = {"name": biller or (f"{KINDS[kind]} bill" if kind != "other" else ""), "kind": kind, "amount": amount, "currency": currency, "due_on": dates.pop().isoformat() if len(dates) == 1 else "",
              "repeat": "0", "late_fee": fee.pop() if len(fee) == 1 else "", "upi": "", "reference": reference[1] if reference and re.search(r"\d", reference[1]) else "", "note": ""}
    units = {found.replace(",", "") for found in UNITS.findall(re.sub(_DATE, " x ", text, flags=re.I))} if kind == "electricity" else set()
    fields["units"] = next(iter(units)) if len(units) == 1 and len(next(iter(units)).split(".")[0]) <= 7 else ""
    missing = [label for name, label in (("name", "biller"), ("amount", "amount"), ("due_on", "due date")) if not fields[name]]
    warning = scam_check.check(text)
    # A payment address is never copied from a message: that is how a fake bill gets paid.
    return {"fields": fields, "missing": missing, "warning": warning["summary"] if warning["level"] == "high" else ""}
