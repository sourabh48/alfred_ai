"""Consumer help for India (ALFRED 3.0: L3-LAW). Information, not legal advice.

A complaint about something bought: its record and warranty from the household list, the evidence to collect, a draft letter
the person edits and prints, and a follow-up date. Kept in the "complaints" part of the encrypted lists; ALFRED files and sends
nothing, and no model reads any of it. The only statute text on this PC is the Bharatiya Nyaya Sanhita, which has no consumer
rights, so no right is quoted here: the page links to India Code. The one date limit carries its official source and reading date.
"""
from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

from alfred_ai.services.currency import money_text

from . import household
from .chat_reminders import ReminderError

URL = "/rights/"
LIMIT = 30
FIELDS = {"thing", "item", "seller", "problem", "happened_on", "wish", "follow_on", "evidence", "letter", "closed"}
WISHES = {"repair": "repair it free of charge", "replace": "replace it", "refund": "refund what I paid", "finish": "provide the service as agreed"}
EVIDENCE = {"bill": "Bill, invoice or order confirmation", "payment": "Proof of payment", "warranty": "Warranty card or terms", "photos": "Photos or a video of the problem", "messages": "Messages and emails with the seller",
            "jobs": "Service reports or job sheets", "calls": "Dates of calls, with names and complaint numbers", "advert": "The advertisement or listing you relied on"}
READ = "2026-12-31"
LINKS = (
    {"name": "National Consumer Helpline", "about": "Call 1915, 8 am to 8 pm, or register a complaint on its site. Free, before any case.", "url": "https://consumerhelpline.gov.in/public/"},
    {"name": "e-Jagriti", "about": "The government's site for filing a case with a consumer commission.", "url": "https://e-jagriti.gov.in/"},
    {"name": "India Code", "about": "The Consumer Protection Act, 2019 and other central laws in their official text. ALFRED holds no copy of this Act, so it quotes none of it.", "url": "https://www.indiacode.nic.in/"})
TIME_LIMIT = {"text": "Section 69 of the Consumer Protection Act, 2019 gives two years from the date the cause of action arose to file with a consumer commission. A later case needs a reason the commission accepts.",
              "source": "Consumer Protection Act, 2019, Department of Consumer Affairs", "url": "https://consumeraffairs.gov.in/public/upload/files/CP%20Act%202019_1732700731.pdf", "read": READ}


def two_years(day):
    try:
        return day.replace(year=day.year + 2)
    except ValueError:  # 29 February
        return day.replace(year=day.year + 2, day=28)


def _long(day):
    return f"{day.day} {day:%B %Y}"


def _lines(text, limit, name, required=False):
    if not isinstance(text, str) or len(text := "\n".join(line.rstrip() for line in text.strip().splitlines())) > limit or required and not text:
        raise ReminderError(f"{name}: write {'1' if required else '0'} to {limit} characters.")
    return text


def _clean(fields, things, old):
    if set(fields) != FIELDS or not isinstance(fields["wish"], str) or fields["wish"] not in WISHES or type(fields["closed"]) is not bool \
            or not isinstance(fields["evidence"], list) or not all(isinstance(key, str) and key in EVIDENCE for key in fields["evidence"]):
        raise ReminderError("Use the complaint form's own fields.")
    if not isinstance(fields["thing"], str) or fields["thing"] and fields["thing"] not in things and fields["thing"] != (old or {}).get("thing"):
        raise ReminderError("Choose something from your household list, or leave it empty.")
    return {"thing": fields["thing"], "item": household._text(fields["item"], 120, "What you bought", required=True), "seller": household._text(fields["seller"], 120, "Seller or company", required=True),
            "problem": _lines(fields["problem"], 1000, "What went wrong", required=True), "happened_on": household._day(fields["happened_on"], "When it went wrong"), "wish": fields["wish"],
            "follow_on": household._day(fields["follow_on"], "Follow up on"), "evidence": [key for key in EVIDENCE if key in fields["evidence"]], "letter": _lines(fields["letter"], 3000, "Letter"), "closed": fields["closed"]}


def _record(thing, today):
    """What the household list knows about the purchase, in one sentence each; what is missing is said."""
    if not thing:
        return []
    ends = thing["ends_on"] if thing["ending"] == "warranty" else ""
    return [f"Bought on {_long(date.fromisoformat(thing['bought_on']))}." if thing["bought_on"] else "The day it was bought is not in your list.",
            f"Price: {money_text(thing['price'], thing['currency'])}." if thing.get("price") else "The price is not in your list.",
            (f"Your list says the warranty {'ended' if ends < today.isoformat() else 'runs until'} {'on ' if ends < today.isoformat() else ''}{_long(date.fromisoformat(ends))}." if ends else "No warranty date is in your list. Look at the warranty card.")]


def letter(row, thing, today):
    """The draft, from the person's own entries only. Square brackets mark what is missing."""
    thing = thing or {}
    named = " ".join(filter(None, [row["item"], *(thing.get(name, "") for name in ("brand", "model") if thing.get(name, "").casefold() not in row["item"].casefold())]))
    bought = _long(date.fromisoformat(thing["bought_on"])) if thing.get("bought_on") else "[date]"
    paid = money_text(thing["price"], thing["currency"]) if thing.get("price") else "[amount]"
    ends = thing.get("ends_on") if thing.get("ending") == "warranty" else ""
    reply = _long(date.fromisoformat(row["follow_on"])) if row["follow_on"] else "[date]"
    return "\n\n".join(filter(None, [
        f"To\nThe customer care or grievance officer\n{row['seller']}", f"Date: {_long(today)}", f"Subject: Complaint about {named}",
        f"I bought {named} from you on {bought} for {paid}. My bill or order number is [number]." + (f" The serial number is {thing['serial']}." if thing.get("serial") else ""),
        f"{'On ' + _long(date.fromisoformat(row['happened_on'])) + ', this went wrong' if row['happened_on'] else 'This went wrong'}: {row['problem']}",
        f"{'At that time the warranty was' if row['happened_on'] else 'The warranty is'} valid until {_long(date.fromisoformat(ends))}." if ends and ends >= (row["happened_on"] or today.isoformat()) else "",
        f"Please {WISHES[row['wish']]} and reply in writing by {reply}. If this is not settled, I will consider the National Consumer Helpline (1915) and the consumer commission.",
        "Copies enclosed:\n" + "\n".join(f"- {EVIDENCE[key]}" for key in row["evidence"]) if row["evidence"] else "",
        "Yours sincerely,\n\n[Your name]\n[Your address and phone number]"]))[:3000]


def change(user, action, fields, revision):
    from django.utils import timezone
    if not isinstance(fields, dict) or type(revision) is not int:
        raise ReminderError("Use the complaint form's own fields.")
    fields = dict(fields)
    with household.editing(user, revision) as data:
        rows, identity = data["complaints"], fields.pop("id", None)
        if identity is not None and (not isinstance(identity, str) or identity not in rows):
            raise ReminderError("That complaint is no longer in your list.")
        if action == "remove" and identity and not fields:
            del rows[identity]
        elif action == "write_letter" and identity and not fields:
            rows[identity]["letter"] = letter(rows[identity], data["things"].get(rows[identity]["thing"]), timezone.localdate())
        elif action == "save":
            row = _clean(fields, data["things"], rows.get(identity))
            if identity is None and len(rows) >= LIMIT:
                raise ReminderError(f"This list holds up to {LIMIT} complaints. Remove one first.")
            rows[identity or uuid4().hex[:12]] = row
        else:
            raise ReminderError("This change is not supported.")


def page(user, today):
    data = household.load(user)
    rows = []
    for key, row in data["complaints"].items():
        until = two_years(date.fromisoformat(row["happened_on"])).isoformat() if row["happened_on"] else ""
        rows.append({"id": key, **row, "record": _record(data["things"].get(row["thing"]), today), "until": until, "late": bool(until) and until < today.isoformat(), "missing": [label for name, label in EVIDENCE.items() if name not in row["evidence"]]})
    return {"revision": data["revision"], "complaints": sorted(rows, key=lambda row: (row["closed"], row["follow_on"] or "9999", row["item"].casefold())),
            "things": [{"id": key, "name": row["name"], "brand": row.get("brand", ""), "model": row.get("model", "")} for key, row in sorted(data["things"].items(), key=lambda pair: pair[1]["name"].casefold())]}


def one(user, identity):
    row = household.load(user)["complaints"].get(identity)
    return row if row and row["letter"] else None


def due_items(user, today):
    from .task_bots import _item
    items = []
    for key, row in household.load(user)["complaints"].items():
        if row["closed"]:
            continue
        if row["follow_on"] and row["follow_on"] <= today.isoformat():
            items.append(_item(f"complaint:{key}:{row['follow_on']}", f"Follow up on your complaint about {row['item']}", "The day you chose to follow up is here. The helpline is 1915. ALFRED contacts nobody.", URL))
        until = row["happened_on"] and two_years(date.fromisoformat(row["happened_on"]))
        if until and today <= until <= today + timedelta(days=60):
            items.append(_item(f"complaint-limit:{key}:{until.isoformat()}", f"Two years since {row['item']} went wrong end on {until:%d %b %Y}", "Section 69 of the Consumer Protection Act, 2019 sets this limit for a consumer case. Information, not legal advice: check with a lawyer.", URL))
    return items
