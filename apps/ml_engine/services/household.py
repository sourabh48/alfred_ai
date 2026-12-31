"""Household (ALFRED 3.0: L3-WHERE, L3-EXPIRY, L3-INV, L3-IOU, L3-SOS, L3-LEGACY; owner 2026-12-28).

Where things are kept, when warranties and papers end, money lent and borrowed, and the emergency card. All of it is
private household data, so it lives in the person's encrypted local vault beside their reminders and is never sent anywhere.
The lent-money ledger is a private note: it never enters spending, balances or net worth. No model reads or writes any of it.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE, money_text

from .chat_reminders import ReminderError, _store

KEY = "household"
URL = "/household/"
PARTS = ("things", "money", "card", "bills", "pantry", "recipes", "voice", "preferences", "decisions", "memberships", "lists", "sharing", "plan", "parties", "buys", "commutes", "events", "frame", "calendar", "leave", "outages", "publish", "complaints", "tax", "policies", "rewards")  # one list and one revision; each part belongs to one module
LIMITS = {"things": 300, "money": 200, "memberships": 100}
LIMITS = {"things": 300, "money": 200, "memberships": 100, "policies": 60}
DETAILS = {"brand": 60, "model": 60, "serial": 60, "price": 20, "currency": 3, "document": 40}  # added 2026-12-29: an older row has none of them, which means not known
DOCUMENTS = {"vehicle": "mobility.BikeDocument", "statement": "expenses.StatementUpload", "loan": "loans.LoanImportDocument", "investment": "investments.InvestmentImportDocument"}
PAID = 120  # repayments per entry: every list at its limit has to fit in the one record the vault keeps per person
CARD = {"blood_group": 10, "allergies": 300, "conditions": 300, "medicines": 500, "contacts": 500, "notes": 300}
LEAD = timedelta(days=30)
PASSPORT_LEAD = timedelta(days=180)  # many countries refuse a passport with under six months left

_WHAT = r"(?P<what>[^?!.,]{2,60}?)"
KEEP = re.compile(rf"^(?:(?:remember|note)\s+(?:that\s+)?)?(?:i\s+(?:have\s+|'?ve\s+)?|i'?ve\s+)(?P<verb>kept|keep|put|stored)\s+(?:my|the|our)\s+{_WHAT}\s+"
                  r"(?P<where>(?:in|on|under|behind|inside|at|with|near|next\s+to|above|below|on\s+top\s+of)\s+.{2,100})$", re.I)
WHERE = re.compile(rf"^(?:(?:tell|remind)\s+me\s+)?where(?:'s|\s+is|\s+are|\s+(?P<asked>(?:(?:did|do|have)\s+)?i)\s+(?:keep|kept|put|store|stored|leave|left))\s+(?:my\s+|the\s+|our\s+)?{_WHAT}$", re.I)
OWES_ME = re.compile(r"^(?:who\s+owes\s+me(?:\s+money)?|how\s+much\s+(?:money\s+)?(?:does|do|did)\s+(?P<who>.{1,60}?)\s+owe\s+me|(?:does|do)\s+(?P<who2>.{1,60}?)\s+owe\s+me(?:\s+(?:any\s+)?money)?)$", re.I)
I_OWE = re.compile(r"^(?:how\s+much|what)\s+(?:money\s+)?do\s+i\s+owe\s+(?P<who>.{1,60})$", re.I)
NOT_THINGS = re.compile(r"\b(?:money|salary|savings?|income|funds?|investments?|trust|faith|promise|word|effort|career|job|name|eye|mind|hopes?)\b", re.I)

# "On silent", "on charge", "at 24 degrees": how a thing is set or used, not where it is.
NOT_PLACES = re.compile(r"^(?:in|on|at)\s+(?:silent|mute|vibrat\w+|loud|charge|charging|hold|standby|rent|lease|loan|sale|time|order|check|shape|touch|sync|use|do\s+not\s+disturb|(?:\w+\s+){1,2}mode|\d+\s*(?:°|degrees?|percent|%))(?!\w)", re.I)


class Stale(ReminderError):
    """The page showed an older list: nothing is changed until it is read again."""


def _read(state):
    data = deepcopy(state.get(KEY) or {"revision": 0})
    if not isinstance(data, dict) or type(data.get("revision")) is not int or not all(isinstance(data.setdefault(part, {}), dict) for part in PARTS):
        raise RuntimeError("Your household list could not be verified.")
    return data


def load(user):
    from .persistent_memory import _owner
    store = _store()
    with store._transaction() as db:
        return _read(store._sync_state(db, _owner(user)))


@contextmanager
def editing(user, revision=None):
    from .persistent_memory import _owner
    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        state = store._sync_state(db, owner)
        data = _read(state)
        if revision is not None and revision != data["revision"]:
            raise Stale("This changed somewhere else. It has been read again; check it and retry.")
        yield data
        data["revision"] += 1
        state[KEY] = data
        try:
            store._write_sync_state(db, owner, state)
        except ValueError:  # one encrypted record holds every list of this person
            raise ReminderError("Your private lists are full. Remove something you no longer need, then try again.") from None


def _text(value, limit, name, *, required=False):
    if not isinstance(value, str) or len(value := " ".join(value.split())) > limit or (required and not value):
        raise ReminderError(f"{name}: write {'1' if required else '0'} to {limit} characters.")
    return value


def _day(value, name, *, required=False):
    if value in ("", None) and not required:
        return ""
    try:
        day = date.fromisoformat(value)
        if 1900 <= day.year < 2200:  # "26" typed as the year of a date box is the year 26
            return day.isoformat()
    except (TypeError, ValueError):
        pass
    raise ReminderError(f"{name}: choose a date, with all four digits of the year.")


# A comma only groups digits, the Indian or the Western way: "12,50" is not 1250.
AMOUNT = re.compile(r"(?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})?(?:\.\d*)?")


def _amount(value):
    text = str(value).strip()
    try:
        amount = Decimal(text.replace(",", "") if AMOUNT.fullmatch(text) else "nan")
        if amount.is_finite() and 0 < amount < Decimal("1000000000000") and amount == amount.quantize(Decimal("0.01")):
            return str(amount.quantize(Decimal("0.01")))
    except InvalidOperation:
        pass
    raise ReminderError("Amount: write a number above zero with up to two decimals.")


def _thing(fields):
    given = set(fields) & set(DETAILS)
    if set(fields) - given != {"name", "place", "bought_on", "ends_on", "ending", "note"} or given not in (set(), set(DETAILS)) or fields["ending"] not in ("warranty", "expiry"):
        raise ReminderError("Use the household form's own fields.")
    thing = {"name": _text(fields["name"], 80, "Name", required=True), "place": _text(fields["place"], 120, "Where it is"),
             "bought_on": _day(fields["bought_on"], "Bought on"), "ends_on": _day(fields["ends_on"], "Ends on"),
             "ending": fields["ending"], "note": _text(fields["note"], 300, "Note")}
    if thing["bought_on"] and thing["ends_on"] and thing["ends_on"] < thing["bought_on"]:
        raise ReminderError("The end date is before the day it was bought.")
    if given:
        thing.update({name: _text(fields[name], DETAILS[name], name.capitalize()) for name in DETAILS})
        thing["price"] = _amount(thing["price"]) if thing["price"] else ""
        if not thing["price"]:
            thing["currency"] = ""
        elif thing["currency"] not in dict(CURRENCY_CHOICES):
            raise ReminderError("Choose the currency of the price.")
    return thing


def documents(user):
    """The person's own stored documents a thing can point to, newest first, as {"vehicle:12": name}."""
    from django.apps import apps
    found = {}
    for kind, model in DOCUMENTS.items():
        names = ("document_title", "bike_name", "document_type") if kind == "vehicle" else ("file_name",)
        for doc in apps.get_model(model).objects.filter(user=user).order_by("-id").only(*names):
            found[f"{kind}:{doc.pk}"] = (doc.document_title or f"{doc.bike_name} {paper_name(doc)}") if kind == "vehicle" else doc.file_name or f"{kind.capitalize()} document"
    return found


def _own_document(user, reference):
    from django.apps import apps
    kind, _, number = reference.partition(":")
    if reference and (kind not in DOCUMENTS or not re.fullmatch(r"[0-9]{1,15}", number) or not apps.get_model(DOCUMENTS[kind]).objects.filter(user=user, pk=int(number)).exists()):
        raise ReminderError("That document is not in your ALFRED any more. Choose another one.")


def _money(fields):
    if set(fields) != {"person", "direction", "amount", "currency", "given_on", "due_on", "note"} or fields["direction"] not in ("lent", "borrowed") \
            or fields["currency"] not in dict(CURRENCY_CHOICES):
        raise ReminderError("Use the household form's own fields.")
    row = {"person": _text(fields["person"], 60, "Person", required=True), "direction": fields["direction"], "amount": _amount(fields["amount"]),
           "currency": fields["currency"], "given_on": _day(fields["given_on"], "Date", required=True), "due_on": _day(fields["due_on"], "Return by"),
           "note": _text(fields["note"], 300, "Note")}
    if row["due_on"] and row["due_on"] < row["given_on"]:
        raise ReminderError("The return date is before the day the money was given.")
    return row


def left(row):
    return Decimal(row["amount"]) - sum((Decimal(paid["amount"]) for paid in row["paid"]), Decimal("0"))


def change(user, action, fields, revision):
    """One change from the page, checked against the list the person was looking at."""
    from . import insurance, memberships
    if not isinstance(fields, dict) or type(revision) is not int:
        raise ReminderError("Use the household form's own fields.")
    fields = dict(fields)
    with editing(user, revision) as data:
        if action == "save_card":
            if set(fields) != set(CARD):
                raise ReminderError("Use the emergency card's own fields.")
            data["card"] = {name: _text(fields[name], limit, name.replace("_", " ").capitalize()) for name, limit in CARD.items()}
            return
        if action == "import_things":  # exactly the rows the person ticked in the preview: all of them, or none
            if set(fields) != {"rows"} or not isinstance(fields["rows"], list) or not fields["rows"] or not all(isinstance(row, dict) for row in fields["rows"]):
                raise ReminderError("Tick at least one row to add.")
            if len(data["things"]) + len(fields["rows"]) > LIMITS["things"]:
                raise ReminderError(f"This list holds up to {LIMITS['things']} entries. Tick fewer rows, or remove some first.")
            for row in fields["rows"]:
                _own_document(user, (row := _thing(row)).get("document", ""))
                data["things"][uuid4().hex[:12]] = row
            return
        part = {"money": "money", "membership": "memberships", "policy": "policies"}.get(action.rpartition("_")[2], "things")
        if action not in ("save_thing", "remove_thing", "save_money", "repay_money", "remove_money", "save_membership", "remove_membership", "save_policy", "remove_policy"):
            raise ReminderError("This change is not supported.")
        identity, rows = fields.pop("id", None), data[part]
        if identity is not None and (not isinstance(identity, str) or identity not in rows):
            raise ReminderError("That entry is no longer in your list.")
        if action.startswith("remove"):
            if identity is None or fields:
                raise ReminderError("Choose what to remove.")
            del rows[identity]
        elif action == "repay_money":
            if identity is None or set(fields) != {"amount", "on"}:
                raise ReminderError("Give the amount and the day.")
            amount, open_amount = _amount(fields["amount"]), left(rows[identity])
            if Decimal(amount) > open_amount:
                raise ReminderError(f"Only {money_text(open_amount, rows[identity]['currency'])} is still open.")
            if len(rows[identity]["paid"]) >= PAID:
                raise ReminderError(f"One entry holds up to {PAID} repayments. Remove it and add what is still open as a new one.")
            rows[identity]["paid"].append({"amount": amount, "on": _day(fields["on"], "Paid on", required=True)})
        else:
            row = _thing(fields) if part == "things" else _money(fields) if part == "money" else insurance.clean(user, fields) if part == "policies" else memberships.clean(fields)
            _own_document(user, row.get("document", ""))
            if identity is None and len(rows) >= LIMITS[part]:
                raise ReminderError(f"This list holds up to {LIMITS[part]} entries. Remove one first.")
            if part == "money":
                row["paid"] = rows[identity]["paid"] if identity else []
                if left(row) < 0:
                    raise ReminderError("More than this amount has already been paid back.")
            rows[identity or uuid4().hex[:12]] = {**rows.get(identity, {}), **row}


def vehicle_papers(user):
    """The latest dated copy of each vehicle paper, one per vehicle and kind."""
    from apps.mobility.models import BikeDocument
    latest = {}
    for doc in (BikeDocument.objects.filter(user=user, expiry_date__isnull=False).exclude(document_type="invoice").order_by("-expiry_date", "-id")
                .only("id", "bike_profile_id", "bike_name", "document_type", "document_title", "expiry_date")):
        kind = doc.document_title if doc.document_type == "other" else doc.document_type
        latest.setdefault((doc.bike_profile_id or doc.bike_name, kind), doc)
    return list(latest.values())


def paper_name(doc):
    return doc.document_title or "paper" if doc.document_type == "other" else {"registration": "RC", "puc": "PUC"}.get(doc.document_type, doc.document_type)


def page(user, today):
    from . import card_rewards, insurance, memberships
    data, papers = load(user), documents(user)
    endings = [{"name": row["name"], "what": "Warranty" if row["ending"] == "warranty" else "Expires", "on": row["ends_on"], "url": ""}
               for row in data["things"].values() if row["ends_on"]]
    endings += [{"name": f"{doc.bike_name} {paper_name(doc)}", "what": "Expires", "on": doc.expiry_date.isoformat(), "url": "/bike-service/"} for doc in vehicle_papers(user)]
    endings += memberships.endings(data["memberships"], today) + insurance.endings(data["policies"]) + card_rewards.endings(user, data["rewards"])
    for row in endings:
        row["days"] = (date.fromisoformat(row["on"]) - today).days
    money = [{"id": key, **row, "left": str(left(row)), "amount_text": money_text(row["amount"], row["currency"]), "left_text": money_text(left(row), row["currency"])}
             for key, row in data["money"].items()]
    totals = {}
    for row in money:
        if Decimal(row["left"]):
            side = totals.setdefault((row["direction"], row["currency"]), Decimal("0"))
            totals[row["direction"], row["currency"]] = side + Decimal(row["left"])
    return {"revision": data["revision"], "things": sorted(({"id": key, **dict.fromkeys(DETAILS, ""), **row, "price_text": money_text(row["price"], row["currency"]) if row.get("price") else "",
                                                                 "document_text": papers.get(row.get("document"), "a document that is no longer in ALFRED") if row.get("document") else ""}
                                                                for key, row in data["things"].items()), key=lambda row: row["name"].lower()),
            "documents": [{"id": key, "name": name} for key, name in papers.items()], "memberships": memberships.listed(data["memberships"], today), "memberships_yearly": memberships.yearly_text(data["memberships"]),
            "policies": insurance.listed(user, data["policies"], today), "people": insurance.people(user), "checkup": insurance.checkup(user, data["policies"], today), "rule": insurance.RULE,
            "suggestions": memberships.suggestions(user, data["memberships"], today),
            "money": sorted(money, key=lambda row: (not Decimal(row["left"]), row["due_on"] or "9999", row["person"].lower())),
            "totals": [{"direction": side, "text": money_text(total, currency)} for (side, currency), total in sorted(totals.items())],
            "card": {name: data["card"].get(name, "") for name in CARD}, "endings": sorted(endings, key=lambda row: row["on"])}


def due_items(user, today):
    """What the daily check, Home and the briefing show. Never says where a thing is kept: these texts can reach a phone."""
    from . import insurance, memberships
    from .task_bots import _item
    data = load(user)
    items = memberships.due(data["memberships"], today) + insurance.due(data["policies"], today)
    for key, row in data["things"].items():
        if not row["ends_on"]:
            continue
        ends = date.fromisoformat(row["ends_on"])
        if ends > today + (PASSPORT_LEAD if "passport" in row["name"].lower() else LEAD) or (row["ending"] == "warranty" and ends < today):
            continue  # an ended warranty leaves nothing to do; an expired paper still does
        warranty = row["ending"] == "warranty"
        word = "warranty ends" if warranty else "expired" if ends < today else "expires"
        items.append(_item(f"thing:{key}:{ends.isoformat()}", f"{row['name']} {word} {ends:%d %b %Y}",
                           "Check it now, while a repair is still covered." if warranty else "Renew it, then save the new date.", URL))
    for key, row in data["money"].items():
        due, still = row["due_on"] and date.fromisoformat(row["due_on"]), left(row)
        if not due or not still or due > today + timedelta(days=3):
            continue
        amount = money_text(still, row["currency"])
        items.append(_item(f"iou:{key}:{due.isoformat()}", f"{row['person']} owes you {amount}" if row["direction"] == "lent" else f"You owe {row['person']} {amount}",
                           f"{'It was due' if due < today else 'Due'} {due:%d %b %Y}. ALFRED messages nobody about it.", URL))
    return items


WORD = re.compile(r"(?:[^\W_]|[\u0900-\u0963\u0966-\u0dff])+")  # Indian vowel signs belong to the word: without them oil and sesame are one word


def _words(text):
    return {word.removesuffix("s") for word in WORD.findall(text.lower())}


def _about(wanted, name):
    """True when the words asked for are the name, or part of one another. A name without letters is about nothing."""
    have = _words(name)
    return bool(wanted and have) and (wanted <= have or have <= wanted)


def run(user, text):
    """A household sentence in the person's own words, or None. "I kept the spare key in the blue box", "where is my passport?" """
    if (match := KEEP.match(text)) and not NOT_THINGS.search(match["what"]) and not NOT_PLACES.match(match["where"]):
        if match["verb"].lower() == "put" and not text.lower().startswith(("remember", "note")):
            return None  # "I put my house on rent" is not a place
        name, place = " ".join(match["what"].split()), _text(match["where"], 120, "Where it is")
        with editing(user) as data:
            row = next((row for row in data["things"].values() if row["name"].lower() == name.lower()), None)
            if row is None:
                if len(data["things"]) >= LIMITS["things"]:
                    raise ReminderError(f"This list holds up to {LIMITS['things']} entries. Remove one first.")
                row = data["things"][uuid4().hex[:12]] = _thing({"name": name[:1].upper() + name[1:], "place": "", "bought_on": "", "ends_on": "", "ending": "expiry", "note": ""})
            row["place"] = place
        return f"Noted. {row['name']}: {place}."
    if match := WHERE.match(text):
        wanted = _words(match["what"])
        found = [row for row in load(user)["things"].values() if row["place"] and _about(wanted, row["name"])]
        if found:
            return " ".join(f"{row['name']}: {row['place']}." for row in found[:5])
        many = "are" if re.search(r"[^s]s$", match["what"], re.I) else "is"
        return f"You have not told me where your {match['what']} {many}. Say \"I kept my {match['what']} in the top drawer\" and I will remember." if match["asked"] else None
    if match := OWES_ME.match(text) or I_OWE.match(text):
        side = "borrowed" if match.re is I_OWE else "lent"
        said = match["who"] or match.groupdict().get("who2") or ""
        who = _words(said)
        rows = [row for row in load(user)["money"].values() if row["direction"] == side and left(row) and (not who or who <= _words(row["person"]))]
        if rows:
            return " ".join(f"{row['person']} owes you {money_text(left(row), row['currency'])}." if side == "lent"
                            else f"You owe {row['person']} {money_text(left(row), row['currency'])}." for row in rows[:10])
        if side == "borrowed":
            return None
        return f"Your household list has no open money lent to {said}." if said else "Your household list has nobody who owes you money."
    return None


def family_sheet(user):
    """What exists and where its papers are, for a printed sheet. No balances, account numbers, passwords or keys."""
    from apps.expenses.models import BankAccount
    from apps.investments.models import Investment
    from apps.loans.models import Loan
    accounts = [f"{row.bank_name or row.nickname or 'Bank'} ({row.get_account_type_display()})" for row in BankAccount.objects.filter(user=user, is_active=True)]
    holdings = [f"{row.institution or row.asset_name} ({row.get_asset_type_display()})" for row in Investment.objects.filter(user=user)]
    loans = [f"{row.lender or 'Lender not recorded'} ({row.get_loan_type_display()})" for row in Loan.objects.filter(user=user, status__in=("active", "foreclosure_pending"))]
    papers = [f"{doc.bike_name} {paper_name(doc)}" for doc in vehicle_papers(user)]
    parts = (("Bank accounts and cards", accounts), ("Investments", holdings), ("Loans", loans), ("Vehicle papers", papers))
    return {"parts": [(title, sorted(set(rows), key=str.lower)) for title, rows in parts],
            "places": sorted(((row["name"], row["place"]) for row in load(user)["things"].values() if row["place"]), key=lambda pair: pair[0].lower())}
