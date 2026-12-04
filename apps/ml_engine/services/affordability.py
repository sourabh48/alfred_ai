"""'Can I afford X?' answered from the canonical baseline every page uses, with no model arithmetic.

The local model's money sums are not reliable, so this question gets a fixed, checkable answer instead.
Cash counts rupee accounts only (the FIN-15 rule baseline_source applies, with the owner's home currency for
unlabelled rows); accounts in other currencies are named, not added. Otherwise the owner is told what to record. Nothing is bought, moved or saved.
"""
import re
from decimal import Decimal, ROUND_HALF_UP

from alfred_ai.services.currency import rupee_text

ASK = re.compile(r"\bafford\b|\bcan i (?:buy|spend|pay for)\b|\bshould i (?:buy|spend)\b", re.I)
AMOUNT = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|lakhs?|lacs?|lpa|crores?|cr)?\b", re.I)
SCALE = {"k": 1000, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "lac": 100000, "lacs": 100000, "lpa": 100000,
         "crore": 10000000, "crores": 10000000, "cr": 10000000}  # "1 crore" read as 1 would be a wrong sum
RESERVE_MONTHS = 6
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
WHEN = re.compile(r"\b(?:in|by|for|this|next)\s+(?:(?P<n>\d{1,2})\s+months?|(?P<month>"
                  + "|".join(m[:3] + r"[a-z]*" for m in MONTHS) + r")|(?P<next>month))\b", re.I)


def months_ahead(query, today):
    """APP2-013: (whole months from now, label) for "in March", "in 3 months", "next month"; (None, None) when no time is named."""
    found = WHEN.search(query)
    if not found:
        return None, None
    if found["n"]:
        ahead = int(found["n"])
        return ahead, f"in {ahead} month{'s' if ahead != 1 else ''}"
    if found["next"]:
        return (1, "next month") if found.group(0).lower().startswith("next") else (0, "this month")
    month = next(i for i, name in enumerate(MONTHS, 1) if name.startswith(found["month"][:3].lower()))
    ahead = (month - today.month) % 12
    return ahead, f"in {MONTHS[month - 1].title()}" + (f" {today.year + (month < today.month)}" if ahead else "")


def asked_amount(query):
    """The price in an affordability question, or None when it is not one."""
    if not ASK.search(query):
        return None
    for number, unit in AMOUNT.findall(WHEN.sub(" ", query)):  # "in 3 months" is a time, not the price
        amount = Decimal(number.replace(",", "")) * SCALE.get(unit.lower(), 1)
        if amount > 0:
            return amount
    return None


def _later(user, source, amount, cash, essentials, known, ahead, when, today):
    """Cash projected to that month from income, essential costs (rent, EMIs, day-to-day) and savings goals; yes, tight or no."""
    from apps.budgets.models import SavingsGoal
    from apps.budgets.money import goal_progress
    income = source["data"]["amounts"]["monthly_income"]["amount"]
    if income is None or not known or essentials <= 0:  # unknown is not zero: no projection without both figures
        return [f"To say whether it fits {when}, ALFRED needs your monthly income and a month of spending in rupees. "
                "Add your income in Settings and your spending in Spending, then ask again. Nothing is saved."]
    goals = Decimal("0")
    for goal in SavingsGoal.objects.filter(user=user):
        if goal.currency in (None, "", "INR"):  # other currencies are not converted
            progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, today)
            if progress["status"] == "open" and progress["monthly_needed"]:
                goals += progress["monthly_needed"]
    income = Decimal(str(income))
    spare = income - essentials - goals
    then = cash + spare * ahead
    left, cushion = then - amount, essentials * RESERVE_MONTHS
    verdict = "Yes" if left >= cushion else "Tight" if left >= 0 else "No"
    return [f"{when[0].upper() + when[1:]} is {ahead} month{'s' if ahead != 1 else ''} away.",
            f"Each month: income {rupee_text(income)} minus essential costs {rupee_text(essentials)} (rent, EMIs and day-to-day) "
            f"minus savings goals {rupee_text(goals)} leaves {rupee_text(spare)}.",
            f"By then you would hold about {rupee_text(cash)} + {ahead} × {rupee_text(spare)} = {rupee_text(then)}.",
            f"After paying {rupee_text(amount)} you would have {rupee_text(left)}; a safe cushion is {RESERVE_MONTHS} months "
            f"({rupee_text(cushion)}).",
            f"{verdict}: " + {"Yes": "it fits and the cushion stays.", "Tight": "you could pay it, but you would be below the cushion.",
                              "No": "you would not have enough by then without a loan or card debt."}[verdict],
            "This is a scenario on today's figures (income, costs and EMIs as they are now); nothing is saved or changed, "
            "and ALFRED buys nothing."]


def affordability_answer(user, query):
    amount = asked_amount(query)
    if amount is None:
        return None
    from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
    from .canonical_evidence import baseline_source

    source = baseline_source(user) | {"ref": "canonical-finance", "classification": "canonical_financial_baseline"}
    cash = source["data"]["amounts"]["liquid_cash"]["amount"]
    reply = dict(provider="local_evidence", classification="owner_recorded_fact", financial_authority=False,
                 grounding="canonical_affordability", sources=[source], narrative_withheld=False, context_omitted=0,
                 memory_retrieval_available=None)
    if cash is None:
        from alfred_ai.services.exchange_rates import home_currency
        fix = ("Set your country in Settings so ALFRED knows which currency an unlabelled balance is in, "
               "or open Spending, go to Bank accounts and set each account's currency" if home_currency(user)[0] is None else
               "Open Spending, go to Bank accounts, check each balance and set its currency to INR")
        return reply | {"answer": "ALFRED cannot answer this yet, because it does not know your bank balance in rupees. "
                        f"{fix}, then ask again."}
    cash = Decimal(str(cash))
    base = resolve_canonical_financial_baseline(user)
    essentials = Decimal(str(base["decimal_amounts"].get("essential_monthly_outflow") or 0))
    known = (base["metric_states"].get("essential_monthly_outflow") or {}).get("status", "unavailable") != "unavailable"
    lines = [f"You hold {rupee_text(cash)} in your bank accounts [canonical-finance]."]
    abroad = source["data"].get("other_currencies", {}).get("cash") or []
    if abroad:
        lines.append(f"You also hold {', '.join(row['currency'] + ' ' + row['amount'] for row in abroad)} in other currencies; "
                     "that is not counted here, because exchange rates change and ALFRED does not convert your records.")
    from django.utils import timezone
    today = timezone.localdate()
    ahead, when = months_ahead(query, today)
    if ahead:  # APP2-013: a later month is a scenario on today's figures, never saved
        return reply | {"grounding": "canonical_affordability_later", "scenario": True,
                        "answer": " ".join(lines + _later(user, source, amount, cash, essentials, known, ahead, when, today))}
    if amount > cash:
        lines.append(f"{rupee_text(amount)} is more than that, so paying it now would need a loan or card debt.")
    elif known and essentials > 0:
        months = lambda value: (value / essentials).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        left = cash - amount
        lines.append(f"Your usual essential costs (rent, EMIs and day-to-day spending) are about {rupee_text(essentials)} a month, "
                     f"so that covers about {months(cash)} months.")
        lines.append(f"After paying {rupee_text(amount)} you would have {rupee_text(left)}, about {months(left)} months.")
        cushion = essentials * RESERVE_MONTHS
        lines.append(f"A safe cushion is {RESERVE_MONTHS} months ({rupee_text(cushion)}). " + (
            "You would still have that, so this fits." if left >= cushion else
            "You would be below it, so it is safer to wait or save up for it first."))
    else:
        lines.append(f"After paying {rupee_text(amount)} you would have {rupee_text(cash - amount)}. "
                     "Add a month of spending so ALFRED can tell how long that lasts.")
    lines.append("This is a guide from your own records; the choice is yours, and ALFRED buys nothing.")
    return reply | {"answer": " ".join(lines)}
