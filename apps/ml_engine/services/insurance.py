"""Insurance check-up (ALFRED 3.0: L3-COVER): the person's policies and what they leave uncovered.

Kept in the encrypted household list. The sums are fixed rules over their own income, loans and family; the rule of thumb is
named as one. ALFRED names no product and buys nothing. Vehicle insurance stays with the vehicle papers and is only read here.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from alfred_ai.services.currency import CURRENCY_CHOICES, money_text

from .bills import REPEATS
from .chat_reminders import ReminderError
from .household import LEAD, _amount, _day, _text, vehicle_papers

URL = "/household/#insurance"
KINDS = {"life": "Life", "health": "Health", "home": "Home", "accident": "Accident or disability", "other": "Other"}
EVERY = {key: "Paid once" if key == "0" else label for key, label in REPEATS.items()}
NOMINEE = {"unknown": "Not known", "yes": "Named", "no": "Nobody named"}
FIELDS = {"kind", "insurer", "cover", "premium", "every", "currency", "renews_on", "nominee", "covered"}
YEARS = 10
RULE = {"text": f"Life cover of {YEARS} times your yearly income plus your loans is a rule of thumb insurers use, not a rule for your family. Savings, a partner's income and children's costs can change it.",
        "source": "Bajaj Life Insurance", "url": "https://www.bajajlifeinsurance.com/term-insurance-plans/term-insurance-for-home-loan.html", "read_on": "2026-12-31"}


def _family(user):
    from apps.family.models import Dependent
    return {str(row.pk): row.name for row in Dependent.objects.filter(user=user).order_by("id")}


def people(user):
    return [{"id": "self", "name": "You"}, *({"id": key, "name": name} for key, name in _family(user).items())]


def clean(user, fields):
    if set(fields) != FIELDS or not all(isinstance(fields[name], str) for name in FIELDS - {"covered"}) or fields["kind"] not in KINDS or fields["every"] not in EVERY \
            or fields["nominee"] not in NOMINEE or fields["currency"] not in dict(CURRENCY_CHOICES):
        raise ReminderError("Use the policy form's own fields.")
    known = ["self", *_family(user)]
    if not isinstance(fields["covered"], list) or not all(isinstance(key, str) and key in known for key in fields["covered"]):
        raise ReminderError("Choose who is covered from the list.")
    return {"kind": fields["kind"], "insurer": _text(fields["insurer"], 80, "Insurer", required=True), "cover": _amount(fields["cover"]) if fields["cover"] else "",
            "premium": _amount(fields["premium"]) if fields["premium"] else "", "every": fields["every"], "currency": fields["currency"], "renews_on": _day(fields["renews_on"], "Renews on"),
            "nominee": fields["nominee"], "covered": [key for key in known if key in fields["covered"]]}


def _name(row):
    return f"{KINDS[row['kind']]} policy from {row['insurer']}"


def _ended(row, today):
    return bool(row["renews_on"]) and date.fromisoformat(row["renews_on"]) < today


def endings(rows):
    return [{"name": _name(row), "what": "Renews", "on": row["renews_on"], "url": ""} for row in rows.values() if row["renews_on"]]


def listed(user, rows, today):
    family = {"self": "You", **_family(user)}
    out = [{"id": key, **row, "name": _name(row), "ended": _ended(row, today), "covered": [who for who in row["covered"] if who in family],
            "cover_text": money_text(row["cover"], row["currency"]) if row["cover"] else "", "premium_text": f"{money_text(row['premium'], row['currency'])}, {EVERY[row['every']].lower()}" if row["premium"] else "",
            "covered_text": ", ".join(family[who] for who in row["covered"] if who in family), "nominee_text": NOMINEE[row["nominee"]]} for key, row in rows.items()]
    return sorted(out, key=lambda row: (row["name"].lower(), row["id"]))


def due(rows, today):
    from .task_bots import _item
    items = []
    for key, row in rows.items():
        if not row["renews_on"] or (day := date.fromisoformat(row["renews_on"])) > today + LEAD:
            continue
        items.append(_item(f"policy:{key}:{row['renews_on']}", f"{_name(row)} {'was due to renew' if day < today else 'renews'} {day:%d %b %Y}",
                           "Renew it with the insurer, then save the new date. ALFRED pays nothing for you.", URL))
    return items


def _life(user, rows, today, family):
    from apps.expenses.services.financial_intelligence import _loan_counts_toward_liabilities, _loan_reporting_balance, resolve_canonical_financial_baseline
    from apps.loans.models import Loan
    from .affordability import INCOME_FROM
    from .canonical_evidence import baseline_source
    monthly = baseline_source(user)["data"]["amounts"]["monthly_income"]["amount"]
    yearly = None if monthly is None else Decimal(str(monthly)) * 12
    loans, notes = Decimal("0"), []
    for loan in Loan.objects.confirmed().filter(user=user).in_rupee_totals():
        balance = _loan_reporting_balance(loan, today=today)
        if _loan_counts_toward_liabilities(loan, balance):
            loans += Decimal(str(balance))
            if loan.remaining_balance is None:
                notes.append("The balance of a loan is an estimate from its EMI.")
    abroad = {}
    for loan in Loan.objects.confirmed().filter(user=user).in_other_currencies():
        balance = _loan_reporting_balance(loan, today=today)
        if _loan_counts_toward_liabilities(loan, balance):
            abroad[loan.currency] = abroad.get(loan.currency, Decimal("0")) + Decimal(str(balance))
    if abroad:
        abroad = " and ".join(money_text(amount, code) for code, amount in sorted(abroad.items()))
        notes.append(f"Not counted: {abroad} of loans in another currency. ALFRED does not turn it into rupees here.")
    mine = [row for row in rows if row["kind"] == "life" and "self" in row["covered"]]
    counted = [row for row in mine if row["cover"] and row["currency"] == "INR" and not _ended(row, today)]
    cover = sum((Decimal(row["cover"]) for row in counted), Decimal("0"))
    if left_out := len(mine) - len(counted):
        notes.append(f"Not counted: {left_out} life polic{'y' if left_out == 1 else 'ies'} with a past renewal date, no cover amount or another currency.")
    title = "Life cover"
    if not family and not loans and abroad:
        return {"title": title, "state": "unknown", "text": f"Your loans in another currency ({abroad}) are not counted, so ALFRED cannot say whether there is a gap.", "steps": notes}
    if not family and not loans:
        return {"title": title, "state": "ok", "text": "No dependant and no loan is recorded, so ALFRED sees no gap. Add your family on the Family page if that is wrong.", "steps": notes}
    if family and not yearly:
        return {"title": title, "state": "unknown", "text": "ALFRED does not know your income, so it cannot say how much cover your family would need. Add it in Settings.", "steps": notes}
    need = loans + (yearly * YEARS if family else 0)
    steps = [f"Rule of thumb: {YEARS} × {money_text(yearly)} yearly income + {money_text(loans)} of loans = {money_text(need)}."
             if family else f"Nobody who depends on you is recorded, so only your loans count: {money_text(loans)}."]
    if family:
        source = INCOME_FROM.get(resolve_canonical_financial_baseline(user)["income_source"], ("Your details in Settings",))[0]
        steps.append(f"Yearly income: 12 × {money_text(monthly)} a month. From: {source}.")
    steps.append(f"Your life cover: {money_text(cover)}. {money_text(need)} - {money_text(cover)} = {money_text(max(need - cover, Decimal('0')))}.")
    gap = need - cover
    return {"title": title, "state": "gap" if gap > 0 else "unknown" if abroad else "ok", "steps": [*steps, *notes],
            "text": f"About {money_text(gap)} less than {'this rule of thumb gives' if family else 'your loans'}." if gap > 0 else f"Your cover reaches {'this rule of thumb' if family else 'your loans'}" + (f", but {abroad} of loans is not counted." if abroad else ".")}


def checkup(user, rows, today):
    """[{title, state gap|ok|unknown, text, steps}]: what the saved policies leave open. Unknown is said, never filled in."""
    from apps.loans.models import Loan
    from apps.mobility.models import BikeProfile
    rows, family = list(rows.values()), _family(user)
    checks = [_life(user, rows, today, family)]
    healthy = [row for row in rows if row["kind"] == "health" and not _ended(row, today)]
    without = [name for key, name in (("self", "you"), *family.items()) if not any(key in row["covered"] for row in healthy)]
    checks.append({"title": "Health cover", "state": "gap" if without else "ok",
                   "text": f"No running health policy is saved for {', '.join(without)}." if without else "Everybody on your family list is on a running health policy.",
                   "steps": ["Cover from an employer usually ends with the job. Save it here too, so ALFRED counts it."]})
    if any(loan.current_status == "active" for loan in Loan.objects.confirmed().filter(user=user, loan_type="home")) and not any(row["kind"] == "home" and not _ended(row, today) for row in rows):
        checks.append({"title": "Home cover", "state": "gap", "text": "You have a home loan and no running home policy is saved.", "steps": ["ALFRED does not know what rebuilding your home would cost, so it names no sum. Your lender may already have a policy on it: ask."]})
    papers = {doc.bike_profile_id or doc.bike_name: doc.expiry_date for doc in vehicle_papers(user) if doc.document_type == "insurance"}
    open_vehicles = [vehicle.display_name for vehicle in BikeProfile.objects.filter(user=user).order_by("id")
                     if max((papers[key] for key in (vehicle.pk, vehicle.display_name) if key in papers), default=date.min) < today]
    if open_vehicles:
        checks.append({"title": "Vehicle cover", "state": "gap", "text": f"ALFRED has no running insurance paper for {', '.join(open_vehicles)}. Add it on the Vehicles page.",
                       "steps": ["A vehicle on a public road must have at least third-party insurance: Motor Vehicles Act, 1988, section 146."]})
    unnamed = [_name(row) for row in rows if row["kind"] in ("life", "accident") and row["nominee"] != "yes"]
    if unnamed:
        checks.append({"title": "Nominee", "state": "gap", "text": f"No nominee is confirmed for {', '.join(unnamed)}.", "steps": ["Ask the insurer who is named. Without a nominee the family may wait longer for the money."]})
    return checks
