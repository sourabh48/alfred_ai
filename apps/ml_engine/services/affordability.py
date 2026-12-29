"""'Can I afford X?' answered from the canonical baseline every page uses, with no model arithmetic.

The local model's money sums are not reliable, so this question gets a fixed, checkable answer instead.
Cash counts rupee accounts only (the FIN-15 rule baseline_source applies, with the owner's home currency for
unlabelled rows); accounts in other currencies are named, not added. What is owed on cards and overdrawn accounts comes
off first, from the balances the liabilities count. Otherwise the owner is told what to record. Nothing is bought, moved or saved.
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


def _owed(user):
    """(owed on cards and overdrawn accounts in rupees, where, cards with no known balance, card debt in other currencies): the
    accounts and sizes the balance sheet counts as liabilities. An unknown balance is named, never zero."""
    from apps.expenses.models import BankAccount
    from apps.expenses.services.balance_roll_forward import balance_check
    accounts = BankAccount.objects.filter(user=user, is_active=True)
    cards, overdrawn, unknown = Decimal("0"), Decimal("0"), []
    for account in accounts.in_rupee_totals():
        if account.account_type != "credit":
            overdrawn += max(-(account.current_balance or Decimal("0")), Decimal("0"))
        elif account.current_balance is None or balance_check(account):  # a 0 left by an old import is not a balance
            unknown.append(account.display_name)
        else:
            cards += abs(account.current_balance)
    abroad = {}
    for account in accounts.in_other_currencies().filter(account_type="credit"):
        abroad[account.currency] = abroad.get(account.currency, Decimal("0")) + abs(account.current_balance or Decimal("0"))
    where = " and ".join(text for text, there in (("on cards", cards), ("on overdrawn accounts", overdrawn)) if there)
    return cards + overdrawn, where, unknown, [f"{code} {amount:.2f}" for code, amount in sorted(abroad.items()) if amount]


def facts(user, today=None):
    """The figures every money decision starts from, in Decimal rupees. None is unknown and never becomes zero."""
    from django.utils import timezone
    from alfred_ai.services.exchange_rates import home_currency
    from apps.budgets.models import SavingsGoal
    from apps.budgets.money import goal_progress
    from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
    from . import preferences
    from .canonical_evidence import baseline_source
    today = today or timezone.localdate()
    source = baseline_source(user) | {"ref": "canonical-finance", "classification": "canonical_financial_baseline"}
    amounts = source["data"]["amounts"]
    cash, income = (None if amounts[key]["amount"] is None else Decimal(str(amounts[key]["amount"])) for key in ("liquid_cash", "monthly_income"))
    base = resolve_canonical_financial_baseline(user)
    essentials = Decimal(str(base["decimal_amounts"].get("essential_monthly_outflow") or 0))
    if essentials <= 0 or (base["metric_states"].get("essential_monthly_outflow") or {}).get("status", "unavailable") == "unavailable":
        essentials = None
    goals, elsewhere = Decimal("0"), 0
    for goal in SavingsGoal.objects.filter(user=user):
        progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, today)
        if progress["status"] == "open" and progress["monthly_needed"]:
            if goal.currency in (None, "", "INR"):
                goals += progress["monthly_needed"]
            else:
                elsewhere += 1  # other currencies are not converted
    owed, owed_on, unknown_cards, owed_abroad = _owed(user)
    abroad = [f"{row['currency']} {row['amount']}" for row in source["data"].get("other_currencies", {}).get("cash") or []]
    stated = preferences.known(user)
    reserve = stated.get("reserve") or Decimal("0")
    most = None if cash is None else cash - owed  # an unknown card can only lower this
    need = None if essentials is None else essentials + reserve
    return {"source": source, "cash": cash, "owed": owed, "owed_on": owed_on, "unknown_cards": unknown_cards, "most": most, "free": None if unknown_cards else most,
            "essentials": essentials, "income": income, "goals": goals, "reserve": reserve, "caution": stated.get("caution"),
            "need": need, "cushion": None if need is None else need * RESERVE_MONTHS, "spare": None if need is None or income is None else income - need - goals,
            "abroad": abroad, "owed_abroad": owed_abroad,
            "cash_fix": "Your bank balance in rupees. " + (
                "Set your country in Settings so ALFRED knows which currency an unlabelled balance is in, "
                "or open Spending, go to Bank accounts and set each account's currency." if home_currency(user)[0] is None else
                "Open Spending, go to Bank accounts, check each balance and set its currency to INR."),
            "notes": [text for text, there in (
                (f"Money in other currencies is not counted: {', '.join(abroad)}.", abroad), (f"Card debt in other currencies is not counted: {', '.join(owed_abroad)}.", owed_abroad),
                (f"{elsewhere} savings goal{'s' if elsewhere != 1 else ''} in other currencies not counted.", elsewhere)) if there]}


def reply(found):
    """The chat's answer envelope for a sum ALFRED worked out from these figures."""
    return dict(provider="local_evidence", classification="owner_recorded_fact", financial_authority=False, grounding="canonical_affordability",
                sources=[found["source"]], narrative_withheld=False, context_omitted=0, memory_retrieval_available=None)


def _later(found, amount, ahead, when):
    """Free money projected to that month from income, essential costs (rent, EMIs, day-to-day) and savings goals; yes, tight or no."""
    if found["spare"] is None:  # unknown is not zero: no projection without both figures
        return [f"To say whether it fits {when}, ALFRED needs your monthly income and a month of spending in rupees. "
                "Add your income in Settings and your spending in Spending, then ask again. Nothing is saved."]
    free, spare, cushion = found["free"], found["spare"], found["cushion"]
    then = free + spare * ahead
    left = then - amount
    verdict = "Yes" if left >= cushion else "Tight" if left >= 0 else "No"
    return [f"{when[0].upper() + when[1:]} is {ahead} month{'s' if ahead != 1 else ''} away.",
            f"Each month: income {rupee_text(found['income'])} minus essential costs {rupee_text(found['essentials'])} (rent, EMIs and day-to-day) "
            + (f"minus the {rupee_text(found['reserve'])} you keep free " if found["reserve"] else "")
            + f"minus savings goals {rupee_text(found['goals'])} leaves {rupee_text(spare)}.",
            f"By then you would hold about {rupee_text(free)} + {ahead} × {rupee_text(spare)} = {rupee_text(then)}.",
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
    from django.utils import timezone
    today = timezone.localdate()
    found = facts(user, today)
    cash, free, need = found["cash"], found["free"], found["need"]
    if cash is None:
        return reply(found) | {"answer": "ALFRED cannot answer this yet, because it does not know your bank balance in rupees. "
                               f"{found['cash_fix'].split('. ', 1)[1][:-1]}, then ask again."}
    lines = [f"You hold {rupee_text(cash)} in your bank accounts [canonical-finance]."]
    if found["owed"]:
        lines.append(f"You owe {rupee_text(found['owed'])} {found['owed_on']}, so " + (
            f"{rupee_text(found['most'])} is free to use." if found["most"] > 0 else "none of it is free to use."))
    if found["abroad"]:
        lines.append(f"You also hold {', '.join(found['abroad'])} in other currencies; "
                     "that is not counted here, because exchange rates change and ALFRED does not convert your records.")
    if found["owed_abroad"]:
        lines.append(f"You also owe {', '.join(found['owed_abroad'])} on cards in other currencies; that is not taken off here.")
    ahead, when = months_ahead(query, today)
    if free is None and (ahead or amount <= found["most"]):
        return reply(found) | {"answer": " ".join([*lines, f"ALFRED does not know what you owe on {', '.join(found['unknown_cards'])}, so it cannot say "
                                                   f"whether {rupee_text(amount)} is safe to spend. Add the card's balance on Spending, under Bank accounts, then ask again."])}
    if ahead:  # APP2-013: a later month is a scenario on today's figures, never saved
        return reply(found) | {"grounding": "canonical_affordability_later", "scenario": True,
                               "answer": " ".join(lines + _later(found, amount, ahead, when))}
    if amount > found["most"]:
        lines.append(f"{rupee_text(amount)} is more than that, so paying it now would need a loan or card debt.")
    elif need is not None:
        months = lambda value: (value / need).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        left = free - amount
        lines.append(f"Your usual essential costs (rent, EMIs and day-to-day spending) are about {rupee_text(found['essentials'])} a month, "
                     + (f"and you keep {rupee_text(found['reserve'])} free each month, " if found["reserve"] else "")
                     + f"so that covers about {months(free)} months.")
        lines.append(f"After paying {rupee_text(amount)} you would have {rupee_text(left)}, about {months(left)} months.")
        lines.append(f"A safe cushion is {RESERVE_MONTHS} months ({rupee_text(found['cushion'])}). " + (
            "You would still have that, so this fits." if left >= found["cushion"] else
            "You would be below it, so it is safer to wait or save up for it first."))
    else:
        lines.append(f"After paying {rupee_text(amount)} you would have {rupee_text(free - amount)}. "
                     "Add a month of spending so ALFRED can tell how long that lasts.")
    from .decisions import afford
    lines.append(afford(found, amount)["recommendation"])  # the same card Recommendations shows
    lines.append("This is a guide from your own records; the choice is yours, and ALFRED buys nothing. The options are side by side on Recommendations.")
    return reply(found) | {"answer": " ".join(lines)}
