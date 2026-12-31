"""Home lists (ALFRED 3.0 features built in 2.0; owner 2026-12-31): small household records that share one shape.

Each list in LISTS names its fields, what can be recorded on an entry, what it says about itself and what falls due. They live in
the encrypted household list, so nothing here is sent anywhere or read by a model. `private` lists (health, children, staff) never put
a name or a detail in a reminder, because reminders can reach a phone. A list is shown to the linked family only while its owner has
switched that on for that one list; they can read its entries and change nothing. Next dates and balances are worked out from the record, never stored.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from django.utils import timezone

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE, money_text

from .bills import UPI
from .chat_reminders import ReminderError, _day_in
from .household import _amount, _day, _text, editing, load
from .tax_policy import INCOME_TAX_ACT_2025_SOURCE

URL = "/household/lists/"
FORM = "Use the list's own form."
ROWS, LOG, SIZE = 200, 400, 4_000_000  # entries per list, records per entry, and bytes for all of them: the vault keeps one record per person
ZERO = Decimal("0")


# ---- fields ----
def field(name, label, kind="text", *, limit=80, required=False, options=None, start="", hint=""):
    return {"name": name, "label": label, "kind": kind, "limit": limit, "required": required, "options": list(options.items()) if options else [], "start": start, "hint": hint}


def _whole(low, high):
    return {"kind": "whole", "low": low, "high": high}


CURRENCY = field("currency", "Currency", "choice", options=dict(CURRENCY_CHOICES), start=RUPEE)
NOTE = field("note", "Note", limit=300)
UPI_ID = field("upi", "UPI ID", "upi", limit=100, hint="name@bank")
UNITS = {"days": "days", "weeks": "weeks", "months": "months", "years": "years"}
KNOWN = {"unknown": "Not checked", "yes": "Yes", "no": "No"}


def _every(start="1", unit="months"):
    return (field("next_on", "First or next time", "day", required=True), {**field("every", "Repeats every", start=start, required=True), **_whole(1, 999)},
            field("unit", "Days, weeks or months", "choice", options=UNITS, start=unit))


def _clean(spec, value):
    label, kind = spec["label"], spec["kind"]
    if not isinstance(value, str):
        raise ReminderError(FORM)
    if kind == "choice":
        if value not in dict(spec["options"]):
            raise ReminderError(f"{label}: choose one from the list.")
        return value
    if kind == "day":
        return _day(value, label, required=spec["required"])
    if not value.strip() and not spec["required"]:
        return ""
    if kind == "long":
        lines = [" ".join(line.split()) for line in value.splitlines()]
        if len(text := "\n".join(line for line in lines if line)) > spec["limit"]:
            raise ReminderError(f"{label}: write up to {spec['limit']} characters.")
        return text
    if kind == "money":
        return _amount(value)
    if kind in ("whole", "number"):
        try:
            number = Decimal(value.strip())
            places = "1" if kind == "whole" else "0.001"
            if number.is_finite() and Decimal(spec.get("low", 0)) <= number <= Decimal(spec.get("high", 100000)) and number == number.quantize(Decimal(places)) and (number or "low" in spec):
                return f"{number.normalize():f}"
        except ArithmeticError:
            pass
        raise ReminderError(f"{label}: write a {'whole ' if kind == 'whole' else ''}number{' from %s to %s' % (spec['low'], spec['high']) if 'low' in spec else ' above zero'}.")
    if kind == "upi" and not UPI.fullmatch(value.strip()):
        raise ReminderError("UPI ID: it looks like name@bank.")
    return _text(value, spec["limit"], label, required=spec["required"])


# ---- working things out ----
def step(day, number, unit):
    if unit in ("days", "weeks"):
        return day + timedelta(days=number * (7 if unit == "weeks" else 1))
    months = day.year * 12 + day.month - 1 + number * (12 if unit == "years" else 1)
    return _day_in(months // 12, months % 12 + 1, day.day)


def on(row, name):
    return date.fromisoformat(row[name]) if row.get(name) else None


def said(day):
    return f"{day.day} {day:%b %Y}"


def logged(row, *kinds):
    return [entry for entry in row["log"] if entry["kind"] in kinds]


def total(entries, name="amount"):
    return sum((Decimal(entry[name]) for entry in entries if entry.get(name)), ZERO)


def money(value, row):
    return money_text(value, row["currency"])


def by_currency(rows, value):
    """"₹1,200.00 and $30.00": amounts of different currencies are never added up."""
    sums = {}
    for row in rows:
        if amount := value(row):
            sums[row["currency"]] = sums.get(row["currency"], ZERO) + amount
    return " and ".join(money_text(amount, code) for code, amount in sorted(sums.items()))


def tax_year(day):
    start = day.year - (day.month < 4)
    return start, f"{start}-{(start + 1) % 100:02d}"


def next_time(row, today=None, kind="done"):
    """The last time plus the interval, or the date the person set when that is later."""
    planned, done = on(row, "next_on"), logged(row, kind)
    return max(planned, step(date.fromisoformat(max(entry["on"] for entry in done)), int(row["every"]), row["unit"])) if done else planned


def _repeats(row):
    return f"Every {row['every']} {row['unit']}" if row["every"] != "1" else f"Every {row['unit'][:-1]}"


def _last(row, kind="done"):
    done = logged(row, kind)
    return f"Last done {said(date.fromisoformat(max(entry['on'] for entry in done)))}" if done else "Not done yet"


def repeating(lead=0, text="{name} is due", extra=lambda row, today: []):
    return {"say": lambda row, today, rows: [f"Next {said(next_time(row))}", _repeats(row), _last(row), *extra(row, today)],
            "due": lambda row, today: [(next_time(row), text.format(**row))], "lead": lead}


DONE = {"done": {"label": "Done", "fields": (field("on", "Done on", "day", required=True), NOTE)}}
DONE_COST = {"done": {"label": "Done", "fields": (field("on", "Done on", "day", required=True), field("amount", "What it cost", "money"), NOTE)}}


def _turn(row, today):
    people = [name.strip() for name in row["people"].split(",") if name.strip()]
    return [f"{people[len(logged(row, 'done')) % len(people)]}'s turn"] if people else []


def _spent(row, today):
    spent = total(entry for entry in logged(row, "done") if entry["on"][:4] == str(today.year))
    return [f"{money(spent, row)} this year"] if spent else []


def _month(row, today, back=0):
    first = step(today.replace(day=1), -back, "months")
    ticks = [entry for entry in logged(row, "came") if entry["on"][:7] == first.isoformat()[:7]]
    amount = sum((Decimal(entry["quantity"]) * Decimal(entry["price"]) for entry in ticks), ZERO).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return first, ticks, amount


def _deliveries(row, today, rows):
    lines = []
    for back in (0, 1):
        first, ticks, amount = _month(row, today, back)
        if ticks or not back:
            quantity = f"{total(ticks, 'quantity').normalize():f}"
            lines.append(f"{first:%B}: {len(ticks)} day{'' if len(ticks) == 1 else 's'}, {quantity} in all, {money(amount, row)}")
    if row["paused_from"] and (not row["paused_to"] or on(row, "paused_to") >= today):
        lines.append(f"Paused from {said(on(row, 'paused_from'))}" + (f" to {said(on(row, 'paused_to'))}" if row["paused_to"] else ""))
    for bill in logged(row, "bill")[-1:]:
        day = date.fromisoformat(bill["on"])
        ticked = _month(row, day)[2]
        gap = Decimal(bill["amount"]) - ticked
        lines.append(f"{day:%B} bill {money(bill['amount'], row)}: " + ("the same as your ticks" if not gap else f"{money(abs(gap), row)} {'more' if gap > 0 else 'less'} than your ticks ({money(ticked, row)})"))
    return lines


def _tick(row, entry):
    if any(old["on"] == entry["on"] for old in logged(row, "came")):
        raise ReminderError("That day is already ticked. Undo it first to change it.")
    if row["paused_from"] and row["paused_from"] <= entry["on"] <= (row["paused_to"] or "9999"):
        raise ReminderError("Deliveries are paused on that day.")
    entry["quantity"], entry["price"] = entry["quantity"] or row["quantity"], row["price"]  # the price of that day, so a later price change leaves it alone


def _refill(row):
    days = sorted({date.fromisoformat(entry["on"]) for entry in logged(row, "came")})
    gaps = [(after - before).days for before, after in zip(days, days[1:])][-6:]
    return (days[-1] + timedelta(days=round(sum(gaps) / len(gaps))), round(sum(gaps) / len(gaps)), len(gaps)) if gaps else None


def _gas(row, today, rows):
    guess = _refill(row)
    return [f"Lasts about {guess[1]} days (from {guess[2]} earlier refill{'' if guess[2] == 1 else 's'}); next around {said(guess[0])}"] if guess else ["ALFRED can guess the next refill after two deliveries are recorded"]


def _festival(row, today, rows):
    years, year = {}, on(row, "on").year
    for entry in logged(row, "spent"):
        # spending belongs to the nearest festival, so sweets bought in December count for Pongal in January
        years.setdefault(year - round((on(row, "on") - date.fromisoformat(entry["on"])).days / 365.25), []).append(entry)
    spent = total(years.pop(year, []))
    lines = [said(on(row, "on"))]
    if row["budget"]:
        left = Decimal(row["budget"]) - spent
        lines.append(f"{money(spent, row)} spent of {money(row['budget'], row)}; {money(abs(left), row)} {'left' if left >= 0 else 'over'}")
    elif spent:
        lines.append(f"{money(spent, row)} spent")
    return lines + [f"{old}: {money(total(entries), row)}" for old, entries in sorted(years.items(), reverse=True)][:2]


def _birthday(row, today):
    first = on(row, "on")
    return next(day for year in (today.year, today.year + 1) if (day := _day_in(year, first.month, first.day)) >= today)


def _birthday_lines(row, today, rows):
    day = _birthday(row, today)
    age = f"turns {day.year - on(row, 'on').year}" if row["what"] == "birthday" else f"{day.year - on(row, 'on').year} years"
    return [said(day), *([age] if row["year_known"] == "yes" and day.year > on(row, "on").year else []), row["relation"], f"Gift budget {money(row['budget'], row)}" if row["budget"] else ""]


def staff_balance(row, entries=None):
    entries = row["log"] if entries is None else entries
    pick = lambda *kinds: total(entry for entry in entries if entry["kind"] in kinds)
    return pick("month", "bonus") - pick("leave", "advance", "pay")


def _staff(row, today, rows):
    balance, off = staff_balance(row), total((entry for entry in logged(row, "leave") if entry["on"][:7] == today.isoformat()[:7]), "days")
    return [row["job"], f"{money(row['amount'], row)} a month", "Nothing to pay" if not balance else f"Still to pay {money(balance, row)}" if balance > 0 else f"Paid ahead {money(-balance, row)}",
            f"{off.normalize():f} days off this month" if off else ""]


def _month_once(row, entry):
    if any(old["on"][:7] == entry["on"][:7] for old in logged(row, "month")):
        raise ReminderError("That month's pay is already added.")


def runs_out(row):
    """The day the medicine at home is used up at the written daily amount, or None when the count, its day or that amount is not known."""
    if not row["per_day"] or not row["stock_on"] or not row["stock"]:
        return None
    stock = Decimal(row["stock"]) + total((entry for entry in logged(row, "bought") if entry["on"] >= row["stock_on"]), "quantity")
    return on(row, "stock_on") + timedelta(days=int(stock / Decimal(row["per_day"])))


def _medicine(row, today, rows):
    end = runs_out(row)
    return [row["who"], row["dose"], row["times"], ("Used up" if end <= today else "Lasts until") + f" {said(end)}" if end else "How long it lasts is not known: add the count, its date and the daily amount"]


READINGS = {"sugar_fasting": "Blood sugar, before food", "sugar_after": "Blood sugar, after food", "hba1c": "HbA1c", "pressure": "Blood pressure", "cholesterol": "Cholesterol", "weight": "Weight", "other": "Other"}


def _reading(row, today, rows):
    seen = sorted(logged(row, "reading"), key=lambda entry: entry["on"])
    show = lambda entry: f"{entry['value']}{'/' + entry['lower'] if entry['lower'] else ''} {row['unit']}".strip()
    if not seen:
        return [row["who"], "No readings yet"]
    values = [Decimal(entry["value"]) for entry in seen]
    return [row["who"], f"Last {show(seen[-1])} on {said(date.fromisoformat(seen[-1]['on']))}", f"Before that {show(seen[-2])}" if len(seen) > 1 else "",
            f"Between {min(values)} and {max(values)} over {len(seen)} readings" if len(seen) > 2 else ""]


def certificate_window(row, today):
    """Pensioners file from 1 October at 80 and over, others from 1 November; both until 30 November."""
    year = today.year
    while True:
        old = year - on(row, "born_on").year >= 80 and _day_in(year, on(row, "born_on").month, on(row, "born_on").day) <= date(year, 10, 1)
        first = date(year, 10 if old else 11, 1)
        if not any(first.isoformat() <= entry["on"] <= f"{year}-12-31" for entry in logged(row, "done")) and today <= date(year, 12, 31):
            return first, date(year, 11, 30)
        year += 1


def _certificate(row, today, rows):
    first, last = certificate_window(row, today)
    return [row["office"], f"Next: {said(first)} to {said(last)}", "The last day has passed; ask the pension office what to do" if today > last else ""]


# The National Health Mission's schedule, file dated 29 May 2020: key -> (when, vaccines, from, until). "Until" is the oldest age that file gives for
# the visit's vaccines; it gives none at 10 and 16 years, so a reminder stops after a year there. Newer doses may exist, and the page says so.
VACCINES = {
    "birth": ("At birth", "BCG, OPV-0, hepatitis B", (0, "days"), (12, "months")),
    "w6": ("6 weeks", "OPV-1, pentavalent-1, rotavirus-1, fIPV-1, PCV-1 in some states", (6, "weeks"), (12, "months")),
    "w10": ("10 weeks", "OPV-2, pentavalent-2, rotavirus-2", (10, "weeks"), (12, "months")),
    "w14": ("14 weeks", "OPV-3, pentavalent-3, fIPV-2, rotavirus-3, PCV-2 in some states", (14, "weeks"), (12, "months")),
    "m9": ("9 to 12 months", "MR-1, vitamin A, PCV booster in some states, JE-1 in some districts", (9, "months"), (12, "months")),
    "m16": ("16 to 24 months", "MR-2, DPT booster-1, OPV booster, vitamin A, JE-2 in some districts", (16, "months"), (24, "months")),
    "y5": ("5 to 6 years", "DPT booster-2", (5, "years"), (6, "years")),
    "y10": ("10 years", "Td", (10, "years"), (11, "years")),
    "y16": ("16 years", "Td", (16, "years"), (17, "years"))}


def vaccine_visits(row, today):
    """(the first visit not ticked and still in its time, or None; the visits not ticked whose time has passed)"""
    born, given = on(row, "born_on"), {entry["visit"] for entry in logged(row, "given")}
    left = [(step(born, *first), step(born, *last), label, what) for key, (label, what, first, last) in VACCINES.items() if key not in given]
    return next((visit for visit in left if visit[1] >= today), None), [visit for visit in left if visit[1] < today]


def _vaccine_once(row, entry):
    if entry["on"] < row["born_on"]:
        raise ReminderError("That day is before the date of birth.")
    if any(old["visit"] == entry["visit"] for old in logged(row, "given")):
        raise ReminderError("That visit is already ticked.")


def _vaccines(row, today, rows):
    coming, missed = vaccine_visits(row, today)
    return [f"Next: {coming[2]}, from {said(coming[0])}: {coming[3]}" if coming else "No visit left on this schedule",
            f"Not ticked, and later than the schedule: {', '.join(visit[2].lower() for visit in missed)}. Check the vaccination card, or ask the health centre" if missed else ""]


def _pocket(row, today, rows):
    balance = total(logged(row, "in")) - total(logged(row, "out"))
    goal = Decimal(row["goal_amount"]) if row["goal_amount"] else None
    return [f"Has {money(balance, row)}", f"Gets {money(row['amount'], row)} {_repeats(row).lower()}",
            f"{row['goal'] or 'Goal'}: {'reached' if balance >= goal else money(goal - balance, row) + ' to go'}" if goal else ""]


def in_a_row(row, today):
    """How many times in a row, ending now: a gap longer than two intervals ends the row, so one late day does not."""
    days = sorted({date.fromisoformat(entry["on"]) for entry in logged(row, "done")}, reverse=True)
    count, after = 0, today
    for day in days:
        if step(step(day, int(row["every"]), row["unit"]), int(row["every"]), row["unit"]) < after:
            break
        count, after = count + 1, day
    return count


def _habit(row, today, rows):
    done = logged(row, "done")
    if row["paused"] == "yes":
        return ["Paused", f"Done {len(done)} times"]
    count = in_a_row(row, today)
    return [_repeats(row), _last(row), f"{count} in a row" if count > 1 else ""]


def _rent(row, today, rows):
    paid, (start, label) = logged(row, "paid"), tax_year(today)
    year = total(entry for entry in paid if tax_year(date.fromisoformat(entry["for_month"]))[0] == start)
    now = any(entry["for_month"][:7] == today.isoformat()[:7] for entry in paid)
    return [f"{money(row['amount'], row)} a month", f"{today:%B}: {'recorded' if now else 'not recorded yet'}", f"{money(year, row)} in {label}" if year else "",
            f"Agreement ends {said(on(row, 'ends_on'))}" if row["ends_on"] else "Agreement end not known", f"Deposit {money(row['deposit'], row)}" if row["deposit"] else ""]


def _rent_once(row, entry):
    if any(old["for_month"][:7] == entry["for_month"][:7] for old in logged(row, "paid")):
        raise ReminderError("Rent for that month is already recorded. Undo it first to change it.")


def _rent_owed(row):
    """This month's rent while it is not recorded as paid. Only a tenant pays it."""
    from django.utils import timezone
    month = timezone.localdate().isoformat()[:7]
    return ZERO if row["role"] != "tenant" or any(entry["for_month"][:7] == month for entry in logged(row, "paid")) else Decimal(row["amount"])


def _rent_due(row, today):
    due = [(on(row, "ends_on"), f"The rent agreement for {row['name']} ends"), (on(row, "tax_on"), f"Property tax for {row['name']} is due")]
    if row["rent_day"] and not any(entry["for_month"][:7] == today.isoformat()[:7] for entry in logged(row, "paid")):
        due.append((_day_in(today.year, today.month, int(row["rent_day"])), f"Rent for {row['name']} is due", 3))
    return due


def _cash_limit(row):
    """Read on 31 Dec 2026: section 133(5) in the gazetted Act of 2025, and section 80G(5D) in the tax department's own questions and answers."""
    if row["how"] != "cash" or row["currency"] != RUPEE or Decimal(row["amount"]) <= 2000:
        return ""
    return f"Cash above ₹2,000 does not count for 80G (section {'133(5) of the Income-tax Act, 2025' if row['on'] >= '2026-04-01' else '80G(5D) of the Income-tax Act, 1961'}; read on 31 Dec 2026)"


def _donation_totals(rows, today):
    years = {}
    for row in rows:
        years.setdefault(tax_year(on(row, "on")), []).append(row)
    lines = []
    for (_, label), found in sorted(years.items(), reverse=True)[:3]:
        parts = [f"{len(found)} receipt{'' if len(found) == 1 else 's'}" if all(row["receipt"] for row in found) else f"{sum(not row['receipt'] for row in found)} without a receipt number"]
        parts += [f"{words} {amount}" for share, words in SHARES.items() if (amount := by_currency([row for row in found if row["share"] == share], lambda row: Decimal(row["amount"])))]
        lines.append(f"{label}: {by_currency(found, lambda row: Decimal(row['amount']))} given ({'; '.join(parts)})")
    return lines


SHARES = {"unknown": "Share not known:", "100": "100% on the receipt:", "50": "50% on the receipt:", "limit": "With an income limit:"}
PURITY = {"999": "24 carat (999)", "916": "22 carat (916)", "750": "18 carat (750)", "585": "14 carat (585)", "silver": "Silver (999)", "sterling": "Sterling silver (925)", "platinum": "Platinum (950)"}


def _stamp(row, entry):
    entry["at"] = timezone.now().isoformat()  # of two rates for one day the one added last counts


def gold_value(row, rows):
    """Weight times the newest rate the person recorded for that purity, as (value, day), or None. An estimate of the metal only."""
    rates = [(entry["on"], entry.get("at", ""), entry["amount"]) for other in rows if other["purity"] == row["purity"] and other["currency"] == row["currency"] for entry in logged(other, "rate")]
    if not rates:
        return None
    day, _, rate = max(reversed(rates), key=lambda rate: rate[:2])  # without a time, the later one in the list
    return (Decimal(row["grams"]) * Decimal(rate)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), date.fromisoformat(day)


def _gold(row, today, rows):
    worth = gold_value(row, rows)
    return [f"{row['grams']} g, {PURITY[row['purity']]}", f"HUID {row['huid']}" if row["huid"] else "HUID not recorded",
            f"Metal worth about {money(worth[0], row)} at your rate of {said(worth[1])}" if worth else "Value not known: add a rate for this purity"]


def _gold_totals(rows, today):
    known = [(row, worth) for row in rows if (worth := gold_value(row, rows))]
    amount = by_currency([row for row, _ in known], lambda row: gold_value(row, rows)[0])
    return [f"About {amount} for {len(known)} of {len(rows)}. Metal only: stones and making charges are not counted, and this is not part of your net worth."] if known else []


def _turnover(rows, today):
    start, label = tax_year(today)
    year = [row for row in rows if tax_year(on(row, "on"))[0] == start]
    rupees = sum((Decimal(row["amount"]) for row in year if row["currency"] == RUPEE), ZERO)
    lines = [f"Invoiced in {label}: {by_currency(year, lambda row: Decimal(row['amount']))}"] if year else []
    if waiting := by_currency([row for row in rows if not row["paid_on"]], lambda row: Decimal(row["amount"])):
        lines.append(f"Not paid yet: {waiting}")
    for limit, words in ((Decimal(2000000), "services in most states"), (Decimal(1000000), "services in Manipur, Mizoram, Nagaland and Tripura")) if year else ():
        share = int(rupees * 100 / limit)
        lines.append(f"{share}% of {money_text(limit)} ({words})" + (": over the limit, ask a tax adviser about registering" if rupees > limit else ": close to the limit" if share >= 80 else ""))
    if any(row["currency"] != RUPEE for row in year):
        lines.append("Invoices in other currencies count too, but are not in these percentages")
    return lines


CLAIMS = {"health": "Health", "vehicle": "Vehicle", "home": "Home", "phone": "Phone or device", "life": "Life", "travel": "Travel", "other": "Other"}
CLAIM_PAPERS = {"health": "discharge summary, bills and receipts, prescriptions, test reports, the doctor's note, identity proof", "vehicle": "RC, licence, photos of the damage, repair estimate, police report if there was theft or injury",
                "home": "photos, a list of what was lost, bills, police or fire report", "phone": "purchase bill, IMEI number, photos, police report if stolen", "life": "death certificate, policy paper, nominee's identity and bank proof",
                "travel": "tickets, bills, the airline's or hospital's letter", "other": "policy paper, bills, photos, any official report"}
CLAIM_STATE = {"preparing": "Preparing", "sent": "Sent", "asked": "More papers asked", "approved": "Approved", "paid": "Paid", "refused": "Refused"}


def _listing(row):
    parts = [row["name"], f"Condition: {row['condition']}" if row["condition"] else "", row["about"], f"Price: {money(row['amount'], row)}" if row["amount"] else ""]
    return "\n".join(part for part in parts if part)


def _nominees(rows, today):
    count = lambda value: sum(row["nominee"] == value for row in rows)
    return [text for number, text in ((count("no"), f"{count('no')} without a nominee"), (count("unknown"), f"{count('unknown')} not checked yet")) if number]


# ---- the lists ----
HOME, PEOPLE, PAPERS = "Home", "People", "Money and papers"
LISTS = {
    "chores": {"title": "Chores", "group": HOME, "icon": "broom", "copy": "Who does what, taking turns.", "add": "Add a chore",
               "fields": (field("name", "Chore", required=True), field("people", "Who takes turns", limit=200, hint="Names with commas, in order"), *_every("1", "weeks"), NOTE),
               "logs": {"done": {"label": "Done", "fields": (field("on", "Done on", "day", required=True),)}}, **repeating(0, extra=_turn),
               "due": lambda row, today: [(next_time(row), ": ".join([f"{row['name']} is due", *_turn(row, today)]))]},
    "upkeep": {"title": "Home upkeep", "group": HOME, "icon": "screwdriver-wrench", "copy": "AC service, water filter, tank cleaning, society dues.", "add": "Add upkeep",
               "fields": (field("name", "What", required=True), field("contact", "Who to call", limit=120), *_every("6", "months"), CURRENCY, NOTE), "logs": DONE_COST, **repeating(7, extra=_spent)},
    "deliveries": {"title": "Daily deliveries", "group": HOME, "icon": "bottle-droplet", "copy": "Tick milk, newspaper or water each day, then check the seller's bill against your ticks.", "add": "Add a delivery",
                   "fields": (field("name", "What comes", required=True), field("vendor", "Seller"), field("price", "Price each", "money", required=True), CURRENCY, field("quantity", "Usual number", "number", required=True, start="1"),
                              field("paused_from", "Paused from", "day"), field("paused_to", "Paused to", "day"), NOTE),
                   "logs": {"came": {"label": "Came", "quick": True, "check": _tick, "fields": (field("on", "Day", "day", required=True), field("quantity", "Number, if different", "number"))},
                            "bill": {"label": "Check a bill", "fields": (field("on", "A day in the bill's month", "day", required=True), field("amount", "Bill amount", "money", required=True))}}, "say": _deliveries},
    "gas": {"title": "Gas cylinder", "group": HOME, "icon": "fire-flame-simple", "copy": "ALFRED learns how long a cylinder lasts and reminds you to book. Booking stays with your provider.", "add": "Add a connection",
            "fields": (field("name", "Provider", required=True), field("contact", "How to book", limit=120), NOTE),
            "logs": {"came": {"label": "Cylinder came", "fields": (field("on", "Delivered on", "day", required=True), field("booking", "Booking number", limit=40))}},
            "say": _gas, "due": lambda row, today: [(guess[0], "Time to book the next gas cylinder")] if (guess := _refill(row)) else [], "lead": 5},
    "plants": {"title": "Plants", "group": HOME, "icon": "seedling", "copy": "Watering and feeding.", "add": "Add a plant",
               "fields": (field("name", "Plant and care", required=True, hint="Money plant: water"), field("place", "Where it stands"), *_every("3", "days"), NOTE), "logs": DONE, **repeating(0, extra=lambda row, today: [row["place"]])},
    "pets": {"title": "Pets", "group": HOME, "icon": "paw", "copy": "Vet visits, vaccinations, deworming and food.", "add": "Add care for a pet",
             "fields": (field("name", "Pet and care", required=True, hint="Bruno: rabies vaccine"), field("contact", "Vet", limit=120), *_every("12", "months"), CURRENCY, NOTE), "logs": DONE_COST, **repeating(7, extra=_spent)},
    "festivals": {"title": "Festivals", "group": HOME, "icon": "champagne-glasses", "copy": "Budget and list for the festivals you keep. Last year's spending stays to compare with.", "add": "Add a festival",
                  "fields": (field("name", "Festival", required=True), field("on", "Date", "day", required=True), field("budget", "Budget", "money"), CURRENCY, field("items", "Gifts, sweets, travel: one per line", "long", limit=2000)),
                  "logs": {"spent": {"label": "Add spending", "fields": (field("on", "On", "day", required=True), field("amount", "Amount", "money", required=True), field("note", "What for", limit=120))}},
                  "say": _festival, "due": lambda row, today: [(on(row, "on"), f"{row['name']} is coming")], "lead": 21},
    "selling": {"title": "Things to sell", "group": HOME, "icon": "tag", "copy": "A listing you can copy into any marketplace. You post it yourself.", "add": "Add a thing to sell",
                "fields": (field("name", "What", required=True), field("condition", "Condition", limit=120), field("about", "Description", "long", limit=1500), field("amount", "Price you ask", "money"), CURRENCY,
                           field("where", "Where it is listed", limit=120), field("state", "Now", "choice", options={"draft": "Not listed yet", "listed": "Listed", "sold": "Sold"}, start="draft")),
                "logs": {}, "say": lambda row, today, rows: [dict(draft="Not listed yet", listed="Listed", sold="Sold")[row["state"]], row["where"], money(row["amount"], row) if row["amount"] else "Price not set"], "copy_text": _listing},
    "birthdays": {"title": "Birthdays", "group": PEOPLE, "icon": "cake-candles", "copy": "Birthdays and anniversaries, with a week's notice.", "add": "Add a birthday",
                  "fields": (field("name", "Whose", required=True), field("what", "What", "choice", options={"birthday": "Birthday", "anniversary": "Anniversary"}, start="birthday"), field("on", "Date", "day", required=True),
                             field("year_known", "Is the year right?", "choice", options={"yes": "Yes", "no": "No, only the day"}, start="yes"), field("relation", "Relation"), field("budget", "Gift budget", "money"), CURRENCY, field("ideas", "Gift ideas", "long", limit=1000)),
                  "logs": {"gave": {"label": "Add a gift", "fields": (field("on", "Given on", "day", required=True), field("note", "What you gave", limit=120, required=True), field("amount", "Price", "money"))}},
                  "say": _birthday_lines, "due": lambda row, today: [(_birthday(row, today), f"{row['name']}: {row['what']}")], "lead": 7},
    "staff": {"title": "Home staff", "group": PEOPLE, "icon": "people-carry-box", "copy": "Pay, days off, advances and a slip to print. Never write identity numbers here.", "add": "Add a worker", "private": "Home staff", "print": "Pay slip",
              "fields": (field("name", "Name", required=True), field("job", "Work"), field("amount", "Pay each month", "money", required=True), CURRENCY, UPI_ID, NOTE),
              "logs": {"month": {"label": "Add a month's pay", "check": _month_once, "fields": (field("on", "A day in that month", "day", required=True), {**field("amount", "Pay for the month", "money", required=True), "from": "amount"})},
                       "pay": {"label": "Paid", "fields": (field("on", "Paid on", "day", required=True), field("amount", "Amount", "money", required=True), NOTE)},
                       "advance": {"label": "Advance", "fields": (field("on", "Given on", "day", required=True), field("amount", "Amount", "money", required=True), NOTE)},
                       "bonus": {"label": "Bonus", "fields": (field("on", "On", "day", required=True), field("amount", "Amount", "money", required=True), NOTE)},
                       "leave": {"label": "Days off", "fields": (field("on", "From", "day", required=True), field("days", "Number of days", "number", required=True, start="1"), field("amount", "Pay cut, if any", "money"), NOTE)}},
              "say": _staff, "owed": staff_balance},
    "medicines": {"title": "Medicines", "group": PEOPLE, "icon": "pills", "copy": "Written as on the prescription. ALFRED counts what is left and gives no medical advice; ask your doctor about any change.", "add": "Add a medicine", "private": "Medicines",
                  "fields": (field("name", "Medicine", required=True), field("who", "For whom", required=True), field("dose", "Dose, as prescribed", limit=120), field("times", "When it is taken", limit=120),
                             field("per_day", "How many a day", "number"), {**field("stock", "How many are left", "number"), "low": 0, "high": 100000}, field("stock_on", "Counted on", "day"), field("doctor", "Doctor", limit=120), NOTE),
                  "logs": {"bought": {"label": "Bought more", "fields": (field("on", "On", "day", required=True), field("quantity", "How many", "number", required=True))}},
                  "say": _medicine, "due": lambda row, today: [(runs_out(row), "A medicine runs out")], "lead": 7},
    "readings": {"title": "Health readings", "group": PEOPLE, "icon": "heart-pulse", "copy": "Your own numbers over time. ALFRED does not say what is normal; show them to your doctor.", "add": "Add a reading to follow", "private": "Health readings",
                 "fields": (field("name", "What", "choice", options=READINGS, start="sugar_fasting"), field("who", "For whom", required=True), field("unit", "Unit on the report", limit=20, hint="mg/dL, mmHg, kg"), NOTE),
                 "logs": {"reading": {"label": "Add a reading", "fields": (field("on", "On", "day", required=True), field("value", "Value", "number", required=True), field("lower", "Lower number, for blood pressure", "number"))}}, "say": _reading},
    "visits": {"title": "Doctor and vaccines", "group": PEOPLE, "icon": "user-doctor", "copy": "Check-ups, tests and vaccinations, for you and your family.", "add": "Add a visit or vaccine", "private": "Doctor and vaccines",
               "fields": (field("name", "What", required=True, hint="Dental check, flu vaccine"), field("who", "For whom", required=True), field("contact", "Doctor or clinic", limit=120), *_every("12", "months"), NOTE), "logs": DONE,
               **repeating(7, extra=lambda row, today: [row["who"], row["contact"]])},
    "vaccines": {"title": "Children's vaccines", "group": PEOPLE, "icon": "syringe", "copy": "India's national schedule, from the National Health Mission's file of 29 May 2020. Doses may have been added since, and some are only for some states: the vaccination card and your health centre decide.",
                 "add": "Add a child", "private": "Children's vaccines", "links": (("The schedule (NHM, PDF)", "https://nhm.gov.in/New_Updates_2018/NHM_Components/Immunization/report/National_%20Immunization_Schedule.pdf"),),
                 "fields": (field("name", "Child", required=True), field("born_on", "Date of birth", "day", required=True), field("contact", "Health centre", limit=120), NOTE),
                 "logs": {"given": {"label": "Given", "check": _vaccine_once, "fields": (field("visit", "Visit", "choice", options={key: visit[0] for key, visit in VACCINES.items()}, start="birth"), field("on", "Given on", "day", required=True), NOTE)}},
                 "say": _vaccines, "due": lambda row, today: [(coming[0], "A child's vaccines are due")] if (coming := vaccine_visits(row, today)[0]) else [], "lead": 7},
    "pension": {"title": "Pension life certificate", "group": PEOPLE, "icon": "person-cane", "copy": "Pensioners send it each year from 1 November to 30 November, and from 1 October at age 80 and over. Check this year's dates with the pension office.",
                "add": "Add a pensioner", "private": "Pension life certificate", "links": (("Jeevan Pramaan", "https://jeevanpramaan.gov.in/"),),
                "fields": (field("name", "Pensioner", required=True), field("born_on", "Date of birth", "day", required=True), field("office", "Bank or pension office", limit=120), NOTE),
                "logs": {"done": {"label": "Sent", "fields": (field("on", "Sent on", "day", required=True),)}}, "say": _certificate, "due": lambda row, today: [(certificate_window(row, today)[1], "A pension life certificate is due")], "lead": 30},
    "school": {"title": "School", "group": PEOPLE, "icon": "school", "copy": "Exams, fees, meetings and notices.", "add": "Add a school date", "private": "School",
               "fields": (field("name", "What", required=True, hint="Term 2 fee, maths exam"), field("child", "Child", required=True), field("what", "Kind", "choice", options={"exam": "Exam", "fee": "Fee", "meeting": "Meeting", "holiday": "Holiday", "notice": "Notice"}, start="exam"),
                          field("on", "Date", "day", required=True), field("amount", "Amount", "money"), CURRENCY, NOTE), "logs": {"done": {"label": "Done", "fields": (field("on", "Done on", "day", required=True),)}},
               "say": lambda row, today, rows: [row["child"], row["what"].capitalize(), said(on(row, "on")), money(row["amount"], row) if row["amount"] else "", "Done" if row["log"] else ""],
               "due": lambda row, today: [] if row["log"] else [(on(row, "on"), "A school date is coming")], "lead": 7},
    "pocket": {"title": "Pocket money", "group": PEOPLE, "icon": "piggy-bank", "copy": "A small ledger to learn with.", "add": "Add a child", "private": "Pocket money",
               "fields": (field("name", "Child", required=True), field("amount", "Pocket money", "money", required=True), CURRENCY, {**field("every", "Given every", start="1", required=True), **_whole(1, 999)}, field("unit", "Days, weeks or months", "choice", options=UNITS, start="weeks"),
                          field("goal", "Saving for"), field("goal_amount", "Goal amount", "money")),
               "logs": {"in": {"label": "Money in", "fields": (field("on", "On", "day", required=True), {**field("amount", "Amount", "money", required=True), "from": "amount"}, NOTE)}, "out": {"label": "Money out", "fields": (field("on", "On", "day", required=True), field("amount", "Amount", "money", required=True), NOTE)}},
               "say": _pocket},
    "habits": {"title": "Habits and learning", "group": PEOPLE, "icon": "book-open", "copy": "Reading, practice and small goals. Pause one any time; ALFRED does not chase you.", "add": "Add a habit",
               "fields": (field("name", "What", required=True), {**field("every", "Every", start="1", required=True), **_whole(1, 999)}, field("unit", "Days, weeks or months", "choice", options=UNITS, start="days"),
                          field("paused", "Paused", "choice", options={"no": "No", "yes": "Yes"}, start="no"), field("note", "Goal or note", limit=300)), "logs": {"done": {"label": "Did it", "quick": True, "fields": (field("on", "On", "day", required=True), NOTE)}}, "say": _habit},
    "rent": {"title": "Rent and property", "group": PAPERS, "icon": "house-user", "copy": "Agreement dates, deposit, and rent receipts for HRA. The landlord signs a receipt; ALFRED only prints it.", "add": "Add a home", "print": "Rent receipts",
             "fields": (field("name", "Home", required=True), field("role", "You are the", "choice", options={"tenant": "Tenant", "landlord": "Landlord"}, start="tenant"), field("other", "Landlord or tenant", limit=120), field("contact", "Their phone", limit=60), UPI_ID,
                        field("amount", "Rent each month", "money", required=True), CURRENCY, {**field("rent_day", "Rent day of the month"), **_whole(1, 31)}, field("deposit", "Deposit", "money"), field("ends_on", "Agreement ends", "day"), field("tax_on", "Property tax due", "day"), NOTE),
             "logs": {"paid": {"label": "Rent paid", "check": _rent_once, "fields": (field("for_month", "A day in that month", "day", required=True), field("on", "Paid on", "day", required=True), {**field("amount", "Amount", "money", required=True), "from": "amount"})}},
             "say": _rent, "due": _rent_due, "lead": 60, "owed": _rent_owed},
    "donations": {"title": "Donations (80G)", "group": PAPERS, "icon": "hand-holding-heart", "copy": "What each receipt says, by financial year. Whether it lowers your tax depends on the regime and the receipt; check the Taxes page.", "add": "Add a donation",
                  "links": (("The Act of 2025, section 133 (Gazette, PDF)", INCOME_TAX_ACT_2025_SOURCE), ("80G questions (income tax portal, PDF)", "https://www.incometax.gov.in/iec/foportal/sites/default/files/2026-03/FAQs_80G%20Section%20mentioned%20(final)%20to%20upload.pdf")),
                  "fields": (field("name", "Given to", required=True), field("on", "Date", "day", required=True), field("amount", "Amount", "money", required=True), CURRENCY, field("receipt", "Receipt number", limit=60),
                             field("how", "Paid by", "choice", options={"bank": "Bank, card or UPI", "cash": "Cash"}, start="bank"), field("share", "What the receipt allows", "choice", options={key: words.rstrip(":") for key, words in SHARES.items()}, start="unknown"), NOTE),
                  "logs": {}, "say": lambda row, today, rows: [money(row["amount"], row), said(on(row, "on")), f"Receipt {row['receipt']}" if row["receipt"] else "No receipt number", _cash_limit(row)],
                  "total": _donation_totals},
    "nominees": {"title": "Nominees and KYC", "group": PAPERS, "icon": "user-shield", "copy": "Which accounts have no nominee or need KYC again. ALFRED cannot look inside an account: you check and tick.", "add": "Add an account",
                 "links": (("PAN and Aadhaar link status", "https://www.incometax.gov.in/iec/foportal/"),),
                 "fields": (field("name", "Account or policy", limit=120, required=True), field("nominee", "Has a nominee", "choice", options=KNOWN, start="unknown"), field("kyc_on", "KYC needed by", "day"), field("contact", "Where to change it", limit=200), NOTE),
                 "logs": {}, "say": lambda row, today, rows: [{"yes": "Nominee recorded", "no": "No nominee", "unknown": "Nominee not checked"}[row["nominee"]], f"KYC by {said(on(row, 'kyc_on'))}" if row["kyc_on"] else "", row["contact"]],
                 "due": lambda row, today: [(on(row, "kyc_on"), f"KYC is due for {row['name']}")], "lead": 30, "total": _nominees},
    "gold": {"title": "Gold and jewellery", "group": PAPERS, "icon": "gem", "copy": "Weight, purity and the 6-character HUID mark, valued at a rate you type.", "add": "Add an item", "links": (("Check a HUID (BIS)", "https://www.bis.gov.in/"),),
             "fields": (field("name", "Item", required=True), field("purity", "Metal", "choice", options=PURITY, start="916"), field("grams", "Weight in grams, without stones", "number", required=True), CURRENCY, field("huid", "HUID", limit=6), NOTE),
             "logs": {"rate": {"label": "Add today's rate", "check": _stamp, "fields": (field("on", "Rate of", "day", required=True), field("amount", "Price of one gram of this purity", "money", required=True))}}, "say": _gold, "total": _gold_totals},
    "invoices": {"title": "Freelance invoices", "group": PAPERS, "icon": "file-signature", "copy": "Side income, and how near you are to the GST registration limit. The limits are from the GST Council's leaflet of 27 July 2019, read on 31 Dec 2026: ₹20 lakh for services, ₹10 lakh in Manipur, Mizoram, Nagaland and Tripura. For goods alone ₹40 lakh, or ₹20 lakh in Arunachal Pradesh, Manipur, Meghalaya, Mizoram, Nagaland, Puducherry, Sikkim, Telangana, Tripura and Uttarakhand. Check the GST portal for a later change. ALFRED never registers or files.", "add": "Add an invoice",
                 "links": (("GST portal", "https://www.gst.gov.in/"), ("The limits (GST Council, PDF)", "https://www.gstcouncil.gov.in/sites/default/files/e-version-gst-flyers/Registration_under_GST_Law_new.pdf")),
                 "fields": (field("name", "Client", required=True), field("number", "Invoice number", limit=40), field("on", "Invoice date", "day", required=True), field("amount", "Amount", "money", required=True), CURRENCY, field("due_on", "Pay by", "day"), field("paid_on", "Paid on", "day"), NOTE),
                 "logs": {}, "say": lambda row, today, rows: [money(row["amount"], row), said(on(row, "on")), f"Paid {said(on(row, 'paid_on'))}" if row["paid_on"] else "Not paid yet"],
                 "due": lambda row, today: [] if row["paid_on"] else [(on(row, "due_on"), f"Payment is due from {row['name']}")], "lead": 0, "total": _turnover},
    "claims": {"title": "Insurance claims", "group": PAPERS, "icon": "file-shield", "copy": "Papers, dates and what happened. Ask your insurer for its own list and time limit; ALFRED never sends a claim.", "add": "Add a claim",
               "fields": (field("name", "Policy", required=True), field("what", "Kind", "choice", options=CLAIMS, start="health"), field("event_on", "What happened, on", "day"), field("deadline", "Insurer's last date", "day"), field("number", "Claim number", limit=60),
                          field("contact", "Who to call", limit=120), field("state", "Now", "choice", options=CLAIM_STATE, start="preparing"), NOTE),
               "logs": {"update": {"label": "Add an update", "fields": (field("on", "On", "day", required=True), field("note", "What happened", limit=300, required=True))}},
               "say": lambda row, today, rows: [CLAIM_STATE[row["state"]], f"Last date {said(on(row, 'deadline'))}" if row["deadline"] else "Last date not known", f"Papers often asked for: {CLAIM_PAPERS[row['what']]}" if row["state"] in ("preparing", "asked") else ""],
               "due": lambda row, today: [(on(row, "deadline"), f"The claim on {row['name']} has to be sent")] if row["state"] in ("preparing", "asked") else [], "lead": 14},
}


# ---- the store ----
def _rows(data, key):
    return data["lists"].get(key, {})


def _fields(specs, values):
    if not isinstance(values, dict) or set(values) != {spec["name"] for spec in specs}:
        raise ReminderError(FORM)
    return {spec["name"]: _clean(spec, values[spec["name"]]) for spec in specs}


def change(user, action, fields, revision):
    """One change from the page: save, remove, log (record something on an entry) or unlog (take one record back)."""
    wanted = {"save": {"list", "values"}, "remove": {"list", "id"}, "log": {"list", "id", "kind", "values"}, "unlog": {"list", "id", "entry"}, "share": {"list", "on"}}.get(action)
    if wanted is None or type(revision) is not int or not isinstance(fields, dict) or set(fields) - ({"id"} if action == "save" else set()) != wanted or not isinstance(fields["list"], str) or fields["list"] not in LISTS:
        raise ReminderError(FORM)
    key, identity, spec = fields["list"], fields.get("id"), LISTS[fields["list"]]
    with editing(user, revision) as data:
        if action == "share":
            if type(fields["on"]) is not bool:
                raise ReminderError(FORM)
            data["sharing"].pop(key, None)
            if fields["on"]:
                data["sharing"][key] = True
            return
        rows = data["lists"].setdefault(key, {})
        if "id" in fields and (not isinstance(identity, str) or identity not in rows):
            raise ReminderError("That entry is no longer in your list.")
        if action == "save":
            row = _fields(spec["fields"], fields["values"])
            for first, last in (("paused_from", "paused_to"), ("on", "due_on")):
                if row.get(first) and row.get(last) and row[last] < row[first]:
                    raise ReminderError("The second date is before the first.")
            if identity and row.get("currency") != rows[identity].get("currency") and any(entry.get("amount") or entry.get("price") for entry in rows[identity]["log"]):
                raise ReminderError("The amounts recorded here are in another currency. Take them back first, or add this as a new entry.")
            if identity is None and len(rows) >= ROWS:
                raise ReminderError(f"This list holds up to {ROWS} entries. Remove one first.")
            rows[identity or uuid4().hex[:12]] = {**row, "log": rows[identity]["log"] if identity else []}
        elif action == "remove":
            del rows[identity]
        elif action == "log":
            log = spec["logs"].get(fields["kind"]) if isinstance(fields["kind"], str) else None
            if not log:
                raise ReminderError(FORM)
            entry = _fields(log["fields"], fields["values"])
            if len(rows[identity]["log"]) >= LOG:
                raise ReminderError(f"One entry holds up to {LOG} records. Take back an old one first.")
            if "check" in log:
                log["check"](rows[identity], entry)
            rows[identity]["log"].append({"id": uuid4().hex[:12], "kind": fields["kind"], **entry})
        else:
            left = [entry for entry in rows[identity]["log"] if entry["id"] != fields["entry"]]
            if len(left) == len(rows[identity]["log"]):
                raise ReminderError("That record is no longer there.")
            rows[identity]["log"] = left
        if len(json.dumps(data["lists"])) > SIZE:
            raise ReminderError("Your home lists are full. Remove something old first.")


def _title(key, row):
    return READINGS[row["name"]] if key == "readings" else row["name"]


def _entry(log, entry, row):
    """One record in words: "Paid, 3 Jan 2027, ₹500.00, for December"."""
    words = []
    for spec in log["fields"]:
        value = entry.get(spec["name"])
        if value:
            words.append(said(date.fromisoformat(value)) if spec["kind"] == "day" else money_text(value, row.get("currency")) if spec["kind"] == "money" else dict(spec["options"])[value] if spec["kind"] == "choice" else value)
    return " · ".join(words)


def upi_link(key, row):
    from .bills import upi_link as link
    owed = LISTS[key].get("owed")
    amount = owed(row) if owed and row.get("upi") else ZERO
    return link({"upi": row["upi"], "amount": str(amount), "currency": row["currency"], "name": row.get("other") or row["name"], "repeat": "1", "paid": []}) if amount > 0 else ""


def _shown(key, row, today, rows, identity):
    spec = LISTS[key]
    log = [{"id": entry["id"], "kind": spec["logs"][entry["kind"]]["label"], "day": entry["on"], "text": _entry(spec["logs"][entry["kind"]], entry, row)} for entry in sorted(row["log"], key=lambda entry: entry.get("on", ""), reverse=True)]
    due = [item for item in _due(spec, row, today) if item[0]]
    return {"id": identity, "title": _title(key, row), "values": {name: value for name, value in row.items() if name != "log"}, "lines": [line for line in spec["say"](row, today, rows) if line], "log": log[:60], "older": max(0, len(log) - 60),
            "late": any(day < today for day, *_ in due), "soon": any(today <= day <= today + timedelta(days=7) for day, *_ in due), "first": min((day.isoformat() for day, *_ in due), default="9999"),
            "copy": spec["copy_text"](row) if "copy_text" in spec else "", "pay": bool(upi_link(key, row)), "print": spec.get("print", "")}


def _due(spec, row, today):
    return spec["due"](row, today) if "due" in spec else []


def _family(user, today):
    """{list: [{who, rows}]} of the lists linked people switched on for their family, read now: unlinking or switching off ends it at once."""
    from apps.family.services import linked_people
    people, found, unread = linked_people(user), {}, []
    for person, name in people:
        try:
            data = load(person)
        except (RuntimeError, OSError):
            unread.append(name)
            continue
        for key in data["sharing"]:
            rows = _rows(data, key) if key in LISTS else {}
            shown = sorted((_shown(key, row, today, list(rows.values()), "") for row in rows.values()), key=lambda row: (row["first"], row["title"].lower()))
            if shown:
                found.setdefault(key, []).append({"who": name, "rows": [{part: row[part] for part in ("title", "lines", "late", "soon")} for row in shown]})
    return len(people), found, unread


def _watering(user):
    """What today's forecast changes for plants outside; [] when there is no forecast. The reminder itself never moves."""
    from alfred_ai.services.daily_digest import weather
    day = weather(user)
    if not day["ok"]:
        return []
    if day["rain_mm"] >= 5:
        return [f"{day['rain_mm']:g} mm of rain is forecast in {day['city']} today: plants outside may not need water. Check the soil first."]
    return [f"Up to {day['high']:g} °C is forecast in {day['city']} today: plants outside may need water sooner."] if "heat" in day["risks"] else []


def page(user, today):
    data, out = load(user), []
    linked, family, unread = _family(user, today)
    for key, spec in LISTS.items():
        rows = _rows(data, key)
        shown = sorted((_shown(key, row, today, list(rows.values()), identity) for identity, row in rows.items()), key=lambda row: (row["first"], row["title"].lower()))
        out.append({"key": key, **{name: spec[name] for name in ("title", "group", "icon", "copy", "add", "fields")}, "links": [{"label": label, "url": url} for label, url in spec.get("links", ())],
                    "logs": [{"kind": kind, "label": log["label"], "quick": log.get("quick", False), "fields": log["fields"]} for kind, log in spec["logs"].items()],
                    "rows": shown, "totals": spec["total"](list(rows.values()), today) if "total" in spec else _watering(user) if key == "plants" and rows else [], "suggestions": _accounts(user, rows) if key == "nominees" else [], "shared": key in data["sharing"], "family": family.get(key, [])})
    return {"revision": data["revision"], "linked": linked, "unread": unread, "lists": out}


def _accounts(user, rows):
    """The person's own accounts and holdings that are not in the nominee list yet: only names, to tick one by one."""
    from .household import family_sheet
    have = {row["name"].casefold() for row in rows.values()}
    names = [name for title, found in family_sheet(user)["parts"] if title in ("Bank accounts and cards", "Investments") for name in found]
    return [name[:120] for name in names if name[:120].casefold() not in have][:30]


def due_items(user, today):
    """What the daily check, Home and the briefing show. A private list says only that something is due."""
    from .task_bots import _item
    items = []
    for key, rows in load(user)["lists"].items():
        spec = LISTS.get(key)
        for identity, row in rows.items() if spec else ():
            for day, text, *lead in _due(spec, row, today):
                if not day or day > today + timedelta(days=lead[0] if lead else spec["lead"]):
                    continue
                if key == "festivals" and day < today or key == "medicines" and day < today - timedelta(days=30):
                    continue  # nothing left to do about a festival that has passed, or a course that ended
                private = spec.get("private")
                when = f"{'It was due' if day < today else 'On'} {said(day)}."
                items.append(_item(f"list:{key}:{identity}:{day.isoformat()}", f"{private}: something is due" if private else text, when, f"{URL}#{key}"))
    return items


def code(user, key, identity):
    """The UPI code for what is owed on one entry, drawn on this PC. The person approves the payment in their own app."""
    from alfred_ai.services import qr
    row = _rows(load(user), key).get(identity) if key in LISTS else None
    link = upi_link(key, row) if row else ""
    if not link:
        raise ReminderError("A payment code needs an amount in rupees and a UPI ID.")
    try:
        return {"svg": qr.svg(link, label="UPI code for this payment"), "link": link, "upi": row["upi"], "amount": money_text(LISTS[key]["owed"](row), row["currency"])}
    except ValueError:
        raise ReminderError("The UPI ID is too long for a code. Pay from your UPI app instead.") from None


def sheet(user, key, identity, today):
    """What a pay slip or the rent receipts print, or None when there is no such entry."""
    row = _rows(load(user), key).get(identity) if key in ("staff", "rent") else None
    if row is None:
        return None
    if key == "rent":
        start, label = tax_year(today)
        paid = sorted((entry for entry in logged(row, "paid") if tax_year(date.fromisoformat(entry["for_month"]))[0] == start), key=lambda entry: entry["for_month"])
        tenant, landlord = (user.get_full_name() or user.username, row["other"]) if row["role"] == "tenant" else (row["other"], user.get_full_name() or user.username)
        return {"rent": row, "year": label, "tenant": tenant, "landlord": landlord, "receipts": [{"month": date.fromisoformat(entry["for_month"]), "on": date.fromisoformat(entry["on"]), "amount": money(entry["amount"], row)} for entry in paid]}
    months = sorted({entry["on"][:7] for entry in row["log"]}, reverse=True)[:12]
    return {"slip": row, "months": [{"month": date.fromisoformat(f"{month}-01"), "lines": [(LISTS["staff"]["logs"][entry["kind"]]["label"], _entry(LISTS["staff"]["logs"][entry["kind"]], entry, row)) for entry in sorted(row["log"], key=lambda entry: entry["on"]) if entry["on"][:7] == month],
                                     "left": money(staff_balance(row, [entry for entry in row["log"] if entry["on"][:7] <= month]), row)} for month in months]}


WHOSE = re.compile(r"^(?:whose|who's|who is|who) turn (?:is it )?(?:to|for|on|with)\s+(?:do(?:ing)?\s+|wash\s+|clean\s+)?(?:the\s+)?(?P<what>.+)$", re.I)
TICK = re.compile(r"^(?:(?:mark|tick)\s+(?:off\s+)?(?:the\s+)?(?P<a>.+?)(?:\s+(?:as\s+)?(?:done|off))?|i(?:'ve| have)?\s+(?:just\s+)?(?:did|done|finished|watered|cleaned)\s+(?:the\s+|my\s+)?(?P<b>.+?))(?:\s+today)?$", re.I)
WHAT_DUE = re.compile(r"^(?:what(?:'s| is)|is anything) due (?:at home|around the house|(?:in|on) my home lists?)$", re.I)
SHOW_LIST = re.compile(r"^(?:show|open|read)(?: me)?(?: my)?\s+(?P<what>.+?)(?: list)?$", re.I)


def run(user, text):
    """A sentence about the home lists in the person's own words, or None: "whose turn is it to do the dishes", "mark the dishes done",
    "I watered the money plant", "what is due at home", "show my plants". A private list is never read out; it is only opened."""
    from .kitchen import _stems
    today = timezone.localdate()
    if WHAT_DUE.match(text):
        titles = [item["title"] for item in due_items(user, today)]
        return f"Due at home: {'; '.join(titles)}." if titles else "Nothing in your home lists is due."
    if match := SHOW_LIST.match(text):
        key = next((key for key, spec in LISTS.items() if match["what"].casefold() in (key, spec["title"].casefold())), None)
        if key is None or not (rows := _rows(load(user), key)):
            return None  # a shopping or other chat list can have the same kind of name
        if "private" in LISTS[key]:
            return f"{LISTS[key]['title']} is a private list, so it is not read out here. Open Home lists to see it."
        return f"{LISTS[key]['title']}: " + "; ".join(f"{_title(key, row)}, {next(iter(_shown(key, row, today, list(rows.values()), identity)['lines']), '')}".rstrip(", ") for identity, row in list(rows.items())[:12]) + "."
    match = WHOSE.match(text) or TICK.match(text)
    if not match:
        return None
    whose, data = match.re is WHOSE, load(user)
    wanted = _stems(match["what"] if whose else match["a"] or match["b"])
    found = [(key, identity, row) for key in (("chores",) if whose else LISTS) if "done" in LISTS[key]["logs"] for identity, row in _rows(data, key).items() if wanted and wanted <= _stems(row["name"])]
    if not found:
        return None
    if len(found) > 1:
        return f"Which one: {', '.join(row['name'] for _, _, row in found[:5])}?"
    key, identity, row = found[0]
    if whose:
        return f"{row['name']}: {_turn(row, today)[0]}." if _turn(row, today) else f"{row['name']} has no people to take turns. Add them in Home lists."
    if any(entry["on"] == today.isoformat() for entry in logged(row, "done")):
        return f"{row['name']} is already ticked for today."
    change(user, "log", {"list": key, "id": identity, "kind": "done", "values": {spec["name"]: today.isoformat() if spec["kind"] == "day" else spec["start"] for spec in LISTS[key]["logs"]["done"]["fields"]}}, data["revision"])
    row = _rows(load(user), key)[identity]
    return f"Ticked: {row['name']}, done today. " + " ".join(f"{line}." for line in LISTS[key]["say"](row, today, [row])[:1] if line)
