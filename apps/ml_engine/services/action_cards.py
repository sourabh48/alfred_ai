"""APP2-007: "Do it for me, safely". Chat requests that become action cards through assistant_actions' propose and confirm
flow: nothing is written until the owner approves the exact card, money needs a fresh passkey on the phone, and nothing
is ever sent from the chat (a recruiter reply stays a draft for Career's own per-item Send, owner rule 2026-11-12).

Parsing is plain rules, no model.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from alfred_ai.services.currency import money_text

from .affordability import SCALE
from .chat_reminders import ReminderError

# "add an expense of 250 rupees for coffee today", "log ₹250 spent on coffee" (audit V13, 2026-12-09): the words are "coffee".
EXPENSE = re.compile(r"^(?:please\s+)?(?P<verb>add|log|record|spent|paid)\s+(?:(?:an?\s+)?(?:expense|spend|spending|payment)\s+of\s+)?"
                     r"(?P<rupees>₹|rs\.?\s*|inr\s*)?(?P<amount>\d[\d,]*(?:\.\d{1,2})?)(?:\s*(?P<scale>k|thousand|lakhs?|lacs?|crores?|cr)\b)?"
                     r"(?:\s*(?P<rupees2>rupees|rs))?(?:\s*(?P<abroad>\$|€|£|(?:us\s+)?dollars?|euros?|pounds?|usd|eur|gbp|aed|sgd|aud|cad)(?!\w))?\s+(?:(?:spent|paid)\s+)?(?:for\s+|on\s+|at\s+)?(?P<what>[^\d\s].{0,79}?)(?:\s+(?P<when>today|yesterday))?\s*[.!]?$", re.I)
# "log 5 km run" and "add 10 push ups to my routine" are not money, unless the person says rupees or "paid".
NOT_MONEY = re.compile(r"^(?:(?:hours?|hrs?|minutes|mins?|days|nights|weeks|months|years|kms?|kilomet\w*|met(?:re|er)s|miles|steps|kgs?|kilos?|g|gms?|grams?|l|lit(?:re|er)s?|ml|cups|glasses|reps|laps|pages|points|"
                       r"people|pieces|packets|bottles|dozen|degrees|percent|(?:push|pull|sit)[\s-]*ups?|squats|more|(?:and|to|or|x|plus|minus)\s+\d+)\b(?!['’])|[%+*/-])", re.I)
NOT_A_SPEND = re.compile(r"\b(?:to|into)\s+(?:my|the|our)\s+(?:\S+\s+){0,3}(?:goals?|savings?|lists?|routines?|timer|alarm|budget|pantry|kitchen)\b", re.I)
_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
ON_DAY = re.compile(rf"\s+(?:(?:on|last)\s+(?P<weekday>{'|'.join(WEEKDAYS)})|on\s+(?P<date>\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTHS})[a-z]*(?:,?\s+\d{{4}})?"
                    rf"|(?:{_MONTHS})[a-z]*\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?))$", re.I)
CODES = {"$": "USD", "d": "USD", "us": "USD", "€": "EUR", "eu": "EUR", "£": "GBP", "p": "GBP", "g": "GBP"}
# "I lent Rahul 500", "I borrowed 2k from Priya for rent", "Rahul owes me 500": a private note in the household list, never a spend.
_SUM = (r"(?P<rupees>₹|rs\.?\s*|inr\s*)?(?P<amount>\d[\d,]*(?:\.\d{1,2})?)(?:\s*(?P<scale>k|thousand|lakhs?|lacs?|crores?|cr)\b)?(?:\s*(?P<rupees2>rupees|rs)\b)?"
        r"(?:\s*(?P<abroad>\$|€|£|(?:us\s+)?dollars?|euros?|pounds?|usd|eur|gbp|aed|sgd|aud|cad)(?!\w))?")
_WHO = r"(?P<person>[^\d?,]{1,60}?)"
LOANS = [(direction, re.compile(rf"^(?:please\s+)?(?:(?:note|remember|record|add|log)\s+(?:that\s+)?)?{words}(?P<tail>(?:\s+(?:for|on|last|today|yesterday)\b[^?]*?)?)\s*[.!]?$", re.I)) for direction, words in (
    ("lent", rf"(?:i(?:\s+have|'ve)?\s+)?(?:lent|loaned)\s+{_SUM}\s+to\s+{_WHO}"), ("lent", rf"(?:i(?:\s+have|'ve)?\s+)?(?:lent|loaned)\s+{_WHO}\s+{_SUM}"),
    ("lent", rf"{_WHO}\s+(?:has\s+)?borrowed\s+{_SUM}\s+from\s+me"), ("lent", rf"{_WHO}\s+owes\s+me\s+{_SUM}"),
    ("borrowed", rf"(?:i(?:\s+have|'ve)?\s+)?borrowed\s+{_SUM}\s+from\s+{_WHO}"), ("borrowed", rf"{_WHO}\s+(?:has\s+)?(?:lent|loaned)\s+me\s+{_SUM}"),
    ("borrowed", rf"i\s+owe\s+{_WHO}\s+{_SUM}"))]
NO_NAME = re.compile(r"^(?:him|her|them|he|she|they|it|someone|somebody|everyone|who|a\s+friend|my\s+friend|some\s+.*)$", re.I)
WEEKEND = re.compile(r"^(?:please\s+)?plan\s+(?:me\s+)?(?:a\s+)?weekend(?:\s+trip|\s+ride|\s+getaway)?\s+(?:in|to|at)\s+(?P<place>[^\d\s].{1,79}?)\s*[.!?]?$", re.I)
RECRUITER = re.compile(r"^(?:please\s+)?draft\s+(?:a\s+|my\s+)?reply\s+to\s+(?:the\s+)?recruiter(?:\s+(?:at|from)\s+(?P<company>.{2,80}?))?\s*[.!?]?$", re.I)
ACTIONS = ("add_expense", "note_loan", "plan_weekend", "draft_recruiter_reply")
LIMIT = Decimal("1000000")  # shortcut: one card is for everyday spends; larger amounts go through Expenses


class CardError(ValueError):
    pass


def _weekend(today: date) -> tuple[date, date]:
    saturday = today + timedelta(days=(5 - today.weekday()) % 7 or 7)  # on a Saturday or Sunday, the next weekend
    return saturday, saturday + timedelta(days=1)


def _home(user):
    from alfred_ai.services.exchange_rates import home_currency
    return home_currency(user)[0] or None


def _spent_on(what, today):
    """(what it was for, the day) from "rent on 1 March" or "lunch on Monday": the latest such day that has come."""
    found = ON_DAY.search(what)
    if not found:
        return what, None
    if found["weekday"]:
        return what[:found.start()], today - timedelta(days=(today.weekday() - WEEKDAYS.index(found["weekday"].lower())) % 7 or 7)
    from .assistant_actions import ActionError, _target_date
    try:
        day = _target_date(found["date"], today - timedelta(days=364))  # without a year it is the last one, not the next
    except ActionError:
        raise CardError("Write the day like 5 March or 5 March 2027.") from None
    if day > today:
        raise CardError(f"{day:%d %b %Y} has not come yet. Add it once it has happened.")
    return what[:found.start()], day


def _code(match):
    """The currency said with an amount, or None."""
    if not match["abroad"]:
        return "INR" if match["rupees"] or match["rupees2"] else None
    said = match["abroad"].lower()
    return next((name for start, name in CODES.items() if said.startswith(start)), said.upper()[:3])


def _loan(user, text, today):
    """A card for money lent or borrowed between people, or None."""
    direction, match = next(((direction, match) for direction, words in LOANS if (match := words.match(text))), (None, None))
    if not match:
        return None
    from .household import _money
    tail, day = match["tail"], today
    if said := re.search(r"\s+(today|yesterday)$", tail, re.I):
        tail, day = tail[:said.start()], today - timedelta(days=said[1].lower() == "yesterday")
    else:
        tail, dated = _spent_on(tail, today)
        day = dated or today
    note = re.fullmatch(r"\s+(for\s+\S.*)", tail, re.I)
    if tail.strip() and not note:
        return None  # "I lent Rahul 500 on interest": more than this list can hold
    person = " ".join(match["person"].split())
    if NO_NAME.match(person):
        raise CardError("Say who, by name, like \"I lent Rahul 500\".")
    if re.search(r"\bbank\b", person, re.I):
        raise CardError("Add money borrowed from a bank on Loans. This list is for money between people.")
    try:
        amount = str(Decimal(match["amount"].replace(",", "")) * SCALE.get((match["scale"] or "").lower(), 1))
        row = _money({"person": person, "direction": direction, "amount": amount, "currency": _code(match) or _home(user) or "INR", "given_on": day.isoformat(),
                      "due_on": "", "note": note[1][4:] if note else ""})
    except ReminderError as error:
        raise CardError(str(error)) from None
    money = money_text(Decimal(row["amount"]), row["currency"])
    what = f"you lent {row['person']} {money}" if direction == "lent" else f"you borrowed {money} from {row['person']}"
    return {"action": "note_loan", "fields": row, "summary": f"Note in your household list that {what} on {day:%d %b %Y}{f' ({note[1]})' if note else ''}. "
            "It is a private note: it changes no balance, spending or net worth.", "depends_on": ["Your approval of these exact values"]}


def propose(user, text: str, today: date):
    """A proposal for one of the cards, or None when the text is none of them."""
    if found := _loan(user, text, today):
        return found
    if (match := EXPENSE.match(text)) and not NOT_A_SPEND.search(match["what"]) and (
            match["verb"].lower() == "paid" or any(match[name] for name in ("rupees", "rupees2", "abroad", "scale")) or not NOT_MONEY.match(text[match.end("amount"):].strip())):
        currency, code = _home(user), _code(match)
        if code and code != (currency or "INR"):
            raise CardError("Add spends in other currencies on Expenses.")
        try:
            amount = (Decimal(match.group("amount").replace(",", "")) * SCALE.get((match["scale"] or "").lower(), 1)).quantize(Decimal("0.01"))
        except InvalidOperation:
            raise CardError("Write the amount as a number, like add 250 lunch.") from None
        if not Decimal("0") < amount < LIMIT:
            raise CardError("Add amounts from ₹0.01 to under ₹10,00,000 here; use Expenses for anything larger.")
        from apps.expenses.services.statement_import import classify_transaction_text
        what, day = _spent_on(" ".join(match.group("what").split()), today)
        category = classify_transaction_text(what, "debit")["category"] or "other"
        if category == "other":  # "groceries" and "rent" name their own category
            category = next((name for name in SPEND_CATEGORIES if re.search(rf"\b{name}\b", what, re.I)), "other")
        day = day or (today - timedelta(days=1) if (match.group("when") or "").lower() == "yesterday" else today)
        fields = {"amount": str(amount), "description": what, "category": category, "date": day.isoformat(), "currency": currency}
        return {"action": "add_expense", "fields": fields,
                "summary": f"Add a spend of {money_text(amount, currency)} for \"{what}\" on {day:%d %b %Y}, category {category}.",
                "depends_on": ["Your approval of these exact values"]}
    if match := WEEKEND.match(text):
        place = " ".join(match.group("place").split())
        start, end = _weekend(today)
        return {"action": "plan_weekend", "fields": {"destination": place, "start_date": start.isoformat(), "end_date": end.isoformat()},
                "summary": f"Start a trip plan \"Weekend in {place}\" for {start:%a %d %b} to {end:%a %d %b}. Nothing is booked; "
                           "open Travel to plan the route, stays and stops.",
                "depends_on": [f"No trip named \"Weekend in {place}\" on {start:%d %b} yet"]}
    if match := RECRUITER.match(text):
        analysis = _recruiter_job(user, match.group("company"))
        draft = _reply(user, analysis)
        return {"action": "draft_recruiter_reply", "fields": {"job": analysis.pk},
                "summary": f"Draft reply for {draft['company']}:\nSubject: {draft['subject']}\n\n{draft['body']}\n\n" + " ".join(draft["notes"]),
                "depends_on": ["Nothing is sent from the chat: approving opens Career, where you review it and press Send"]}
    return None


RECEIPT_REVIEW = 0.75  # below this the card asks the owner to check every value against the photo


def receipt(user, reading: dict, today: date) -> dict:
    """APP2-003: a spend card from a photo's reading. Confidence is how much was read cleanly (shop, total, date) and the
    model's own legibility rating; it is not a measured accuracy. Unread values never become zero. The model calls even an
    unreadable photo "high", so a total that this PC's OCR did not also find on the photo always asks the owner."""
    import re as _re
    total = _re.sub(r"[^\d.]", "", reading.get("total", "").replace(",", ""))
    try:
        amount = Decimal(total).quantize(Decimal("0.01")) if total.count(".") <= 1 and total.strip(".") else None
    except InvalidOperation:
        amount = None
    if amount is None or not Decimal("0") < amount < LIMIT:
        raise CardError("ALFRED could not read a total on this photo. Type it instead, like add 250 lunch.")
    try:
        day = date.fromisoformat(reading.get("date", ""))
    except ValueError:
        day = None
    if day and not today - timedelta(days=366) <= day <= today:
        day = None  # a date in the future or over a year old is more likely misread than real
    merchant = " ".join(reading.get("merchant", "").split())[:80]
    printed = reading.get("currency", "").strip().upper()
    currency = _home(user)
    if printed in ("₹", "RS", "RS.", "INR"):
        printed = "INR"
    if printed and printed != (currency or "INR"):
        raise CardError(f"This photo is in {printed[:8]}. Add spends in other currencies on Expenses.")
    found = {number.replace(",", "") for number in _re.findall(r"\d[\d,]*(?:\.\d+)?", reading.get("printed", ""))}
    confirmed = any(Decimal(number) == amount for number in found)
    score = (bool(merchant) + confirmed + bool(day)) / 3 * {"high": 1.0, "medium": 0.8, "low": 0.5}.get(reading.get("legible"), 0.5)
    from apps.expenses.services.statement_import import classify_transaction_text
    what = merchant or "Receipt"
    category = classify_transaction_text(what, "debit")["category"] or "other"
    picked = _decide_category(merchant) if category == "other" and merchant else None
    picked = picked if picked and not picked["review"] else None  # unsure: the rules' "other" stands
    category = picked["answer"] if picked else category
    day = day or today
    fields = {"amount": str(amount), "description": what, "category": category, "date": day.isoformat(), "currency": currency,
              "merchant": merchant}
    check = ("" if confirmed else "This PC's text reader did not find this total on the photo. ") + (
             f"Low confidence ({score:.2f}): check the amount, date and shop against the photo before you confirm."
             if score < RECEIPT_REVIEW else f"Confidence {score:.2f}. Check the figures against the photo.")
    return {"action": "add_expense", "fields": fields, "confidence": round(score, 2), "needs_review": score < RECEIPT_REVIEW,
            "summary": f"Add a spend of {money_text(amount, currency)} at \"{what}\" on {day:%d %b %Y}, category {category}"
                       + (f" (suggested by this PC's AI, confidence {picked['confidence']:.2f})" if picked else "")
                       + f". Read from your photo by this PC's own AI ({reading.get('model', 'local model')}). {check}",
            "depends_on": ["Your check of these values against the photo"]}


SPEND_CATEGORIES = ("food", "groceries", "shopping", "bills", "utilities", "travel", "fuel", "health", "subscription",
                    "entertainment", "rent", "other")


def _decide_category(merchant: str) -> dict | None:
    """SPEED2-005: a shop the rules do not know gets a category from Decide's fixed list; None when the model cannot."""
    from .decide import decide
    try:
        return decide(merchant, [{"id": "category", "question": "Which spending category fits this shop name?",
                                  "choices": list(SPEND_CATEGORIES)}])["category"]
    except Exception:
        return None  # no model or an unusable answer: the rules' "other" stands


def _recruiter_job(user, company):
    from apps.career.models import CareerJobAnalysis
    jobs = [job for job in CareerJobAnalysis.objects.filter(user=user).order_by("-updated_at", "-id")[:200]
            if isinstance(job.extracted_payload, dict) and (job.extracted_payload.get("intake_message_text")
                                                             or job.extracted_payload.get("source_kind") == "recruiter_message")]
    if company:
        wanted = company.casefold().strip()
        jobs = [job for job in jobs if wanted in str(job.company or "").casefold()]
    if not jobs:
        raise CardError("No saved recruiter message" + (f" from {company}" if company else "")
                        + " was found. Paste the recruiter's message into Career first.")
    return jobs[0]


def _reply(user, analysis):
    from apps.career.models import CareerProfile, CareerResume
    from apps.career.services.application_kit import email_draft
    resume = CareerResume.objects.filter(user=user).order_by("-created_at", "-id").first()
    draft = email_draft(analysis, resume, CareerProfile.objects.filter(user=user).first(), kind="recruiter_reply")
    if draft.get("available") is False:
        raise CardError(draft["reason"])
    return {"company": analysis.company or "this job", "subject": draft["subject"], "body": draft["text"], "notes": draft.get("notes", [])}


def apply(user, action: str, fields: dict) -> dict:
    """Write the approved card once; returns the receipt shown in the chat."""
    if action == "add_expense":
        from apps.expenses.models import Expense
        try:
            amount = Decimal(str(fields["amount"]))
            day = date.fromisoformat(fields["date"])
        except (KeyError, InvalidOperation, ValueError, TypeError):
            raise CardError("The card's values are not valid. Make a new request.") from None
        expense = Expense.objects.create(user=user, amount=amount, currency=fields.get("currency"), direction="debit",
                                         classification="expense", category=fields["category"], description=fields["description"],
                                         merchant=str(fields.get("merchant") or "")[:255], transaction_date=day, source="manual")
        return {"message": f"Added {money_text(amount, fields.get('currency'))} for \"{fields['description']}\". Open Expenses to change it.",
                "url": "/expenses/", "link_text": "Open Expenses", "expense_id": expense.pk}
    if action == "note_loan":
        from . import household
        try:
            household.change(user, "save_money", fields, household.load(user)["revision"])
        except ReminderError as error:
            raise CardError(str(error)) from None
        return {"message": "Saved in your household list, under money lent and borrowed.", "url": household.URL, "link_text": "Open Household"}  # no name: this is kept in the log
    if action == "plan_weekend":
        from apps.mobility.models import TravelPlan
        title = f"Weekend in {fields['destination']}"
        if TravelPlan.objects.filter(user=user, title=title, start_date=fields["start_date"]).exists():
            raise CardError(f"\"{title}\" on that weekend already exists. Open Travel.")
        plan = TravelPlan.objects.create(user=user, title=title, destination=fields["destination"], start_date=fields["start_date"],
                                         end_date=fields["end_date"], notes="Started from Ask ALFRED. Nothing is booked.")
        return {"message": f"Trip plan \"{title}\" started. Open Travel to plan it.", "url": "/mobility/", "link_text": "Open Travel", "trip_id": plan.pk}
    if action == "draft_recruiter_reply":  # writes nothing: the Send stays in Career, per item
        return {"message": "Open Career, check the draft for this job and press Send there if you want it sent.", "url": "/career/",
                "link_text": "Open Career"}
    raise CardError("This action is not supported.")
