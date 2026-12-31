"""A person's own list of things from a CSV file (ALFRED 3.0: L3-INV). Read on this PC; nothing is saved until the person
approves the rows, and a cell that starts like a spreadsheet formula refuses its row."""
from __future__ import annotations

import csv
import io
import re

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE

from .chat_reminders import ReminderError
from .household import LIMITS, _thing, load

MAX_BYTES = 200_000
COLUMNS = {"name": ("name", "item", "thing", "product"), "place": ("place", "where", "where it is", "location", "room"), "brand": ("brand", "make", "company"), "model": ("model", "model number", "model no"),
           "serial": ("serial", "serial number", "serial no", "serial no.", "s/n"), "price": ("price", "cost", "amount", "purchase price"), "currency": ("currency",),
           "bought_on": ("bought on", "bought", "purchase date", "purchased on", "date of purchase"), "warranty": ("warranty ends", "warranty until", "warranty end", "warranty"),
           "expiry": ("expires on", "expires", "expiry", "expiry date", "valid until"), "note": ("note", "notes", "remarks")}


def _decoded(raw):
    if len(raw) > MAX_BYTES:
        raise ReminderError("That file is too large. Keep it under 200 KB.")
    for encoding in ("utf-8-sig", "cp1252"):  # Excel on Windows still saves plain CSV in the second one
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\0" not in text:
            return text
    raise ReminderError("That file is not a CSV file. In your spreadsheet choose Save as, then CSV UTF-8.")


def _same(one, other):
    """The same thing: equal serial numbers, or the same name with no brand or model that says otherwise."""
    if one.get("serial") and other.get("serial"):
        return one["serial"].casefold() == other["serial"].casefold()
    alike = lambda name: not one.get(name) or not other.get(name) or one[name].casefold() == other[name].casefold()
    return one["name"].casefold() == other["name"].casefold() and alike("brand") and alike("model")


def _fields(cells, day_first, currency):
    from apps.career.services.application_book import read_date
    if any(cell[:1] in ("=", "+", "-", "@") for cell in cells.values()):
        raise ReminderError("A cell starts with =, +, - or @, like a formula. Remove that sign in the file.")
    if cells["warranty"] and cells["expiry"]:
        raise ReminderError("It has both a warranty and an expiry date. Keep one, and add the other as its own row.")
    days = {}
    for name in ("bought_on", "warranty", "expiry"):
        days[name] = read_date(cells[name], day_first)
        if cells[name] and not days[name]:
            raise ReminderError(f"The date \"{cells[name][:30]}\" could not be read. Write it like 2027-03-31.")
    price = re.sub(r"^(?:₹|rs\.?|inr)\s*", "", cells["price"], flags=re.I)
    code = (cells["currency"] or currency).upper() if price else ""
    if price and code not in dict(CURRENCY_CHOICES):
        raise ReminderError(f"The currency \"{code[:10]}\" is not known. Use a code such as INR or USD.")
    return _thing({**{name: cells[name] for name in ("name", "place", "brand", "model", "serial", "note")}, "price": price, "currency": code, "document": "", "bought_on": days["bought_on"],
                   "ends_on": days["warranty"] or days["expiry"], "ending": "expiry" if days["expiry"] else "warranty"})


def plan(user, raw):
    """What the file holds, row by row: new, already there, twice in the file, or why it cannot be used. Nothing is saved."""
    from alfred_ai.services.exchange_rates import record_currency
    from apps.career.services.application_book import SLASH_DATE, _day_first
    text = _decoded(raw)
    first = next((line for line in text.splitlines() if line.strip()), "")
    try:
        table = [(number, [" ".join(cell.split()) for cell in row]) for number, row in enumerate(csv.reader(io.StringIO(text, newline=""), delimiter=max(",;\t", key=first.count)), 1)]
    except csv.Error:
        raise ReminderError("That file could not be read as a CSV file.") from None
    table = [(number, row) for number, row in table if any(row)]
    if len(table) < 2:
        raise ReminderError("The file has no things in it. The first row must be the column names.")
    if len(table) - 1 > LIMITS["things"]:
        raise ReminderError(f"Import at most {LIMITS['things']} things at a time.")
    header = [cell.casefold() for cell in table[0][1]]
    at = {field: next((header.index(name) for name in names if name in header), None) for field, names in COLUMNS.items()}
    if at["name"] is None:
        raise ReminderError("The file needs a column called Name.")
    cells = [(number, {field: row[place] if place is not None and place < len(row) else "" for field, place in at.items()}) for number, row in table[1:]]
    for _, row in cells:
        for name in ("bought_on", "warranty", "expiry"):
            row[name] = re.sub(r"^(\d{1,2})-(\d{1,2})-(\d{4})$", r"\1/\2/\3", row[name])
    dates = [row[name] for _, row in cells for name in ("bought_on", "warranty", "expiry")]
    try:  # 03/04/2026 is 3 April here unless another date in the file can only be month first
        day_first = _day_first(dates) or not any(int(match[3]) > 12 for match in map(SLASH_DATE.fullmatch, dates) if match)
    except ValueError as error:
        raise ReminderError(str(error)) from None
    data, currency, seen, rows = load(user), record_currency(user) or RUPEE, [], []
    for number, row in cells:
        entry = {"row": number, "name": row["name"][:80], "fields": None, "state": "bad", "why": ""}
        try:
            entry["fields"] = fields = _fields(row, day_first, currency)
        except ReminderError as error:
            entry["why"] = str(error)
        else:
            entry["state"] = "there" if any(_same(fields, old) for old in data["things"].values()) else "twice" if any(_same(fields, old) for old in seen) else "new"
            if entry["state"] == "new":  # one that is already saved must not make another brand look like a repeat
                seen.append(fields)
        rows.append(entry)
    return {"revision": data["revision"], "rows": rows, "counts": {state: sum(row["state"] == state for row in rows) for state in ("new", "there", "twice", "bad")}}
