"""APP2-001 (owner 2026-12-03): common personal questions answered straight from ALFRED's services, with no model.

"How much did I spend this month?", "my balance", "next EMI", "bills due", "net worth", "goal progress", "next trip"…
Each figure is read from the same service its page uses (the canonical baseline, Budgets' month spend, the task bots), so
the answer equals the page and comes back in well under a second. Anything that asks for reasoning (why, should,
compare, forecast…) or matches nothing returns None and goes to the model as before. Read only; nothing is saved.
"""
import re
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from alfred_ai.services.currency import money_text

REASONING = re.compile(r"\b(?:why|should|would|could|compare|versus|vs|predict|forecast|reduce|cut|tips?|advice|if|"
                       r"afford|last|previous|average|next month|next year|explain|help me|"
                       r"statements?|periods?|transactions?|records?|documents?|save|saved|remember|told|said|notes?)\b", re.I)
MONTH_SPEND = re.compile(r"\b(?:spen[dt]|spending|expenses?)\b", re.I)
INTENTS = (  # first match wins: specific before general
    ("briefing", re.compile(r"\bbriefing\b|\bwhat changed since yesterday\b", re.I)),
    ("next_emi", re.compile(r"\b(?:next|upcoming) emi\b|\bemi due\b|\bwhen is my (?:next )?emi\b", re.I)),
    ("emi_total", re.compile(r"\bemis?\b", re.I)),
    ("bills_due", re.compile(r"\bbills?\b.*\bdue\b|\bdue this week\b|\bwhat(?:'s| is) due\b", re.I)),
    ("budget", re.compile(r"\bbudget\b", re.I)),
    ("month_spend", MONTH_SPEND),
    ("net_worth", re.compile(r"\bnet ?worth\b", re.I)),
    ("owed", re.compile(r"\bhow much do i owe\b|\bdebts?\b|\bloans? (?:outstanding|left|balance)\b|\boutstanding loans?\b|\bliabilit", re.I)),
    ("cash", re.compile(r"\b(?:bank )?balances?\b|\bcash\b|\bmoney (?:do i have|in (?:my )?bank)\b", re.I)),
    ("income", re.compile(r"\b(?:my )?(?:monthly )?(?:income|salary)\b", re.I)),
    ("goals", re.compile(r"\b(?:savings? )?goals?\b", re.I)),
    ("trip", re.compile(r"\b(?:next|upcoming) trip\b|\btrip (?:status|plan)\b", re.I)),
)
BASELINE = {"cash": ("liquid_cash", "You hold {} in your bank accounts", "your bank balances in rupees", "/expenses/", "Spending"),
            "net_worth": ("net_worth", "Your net worth is {}", "your net worth", "/", "Home"),
            "owed": ("total_liabilities", "You owe {} in total", "your total debt", "/loans/", "Loans"),
            "income": ("monthly_income", "Your monthly income is {}", "your monthly income", "/settings/", "Settings"),
            "emi_total": ("recurring_emi_burden", "Your EMIs come to {} a month", "your monthly EMIs", "/loans/", "Loans")}


def intent(query):
    """The instant-answer kind for a short, plain personal question, or None (the model answers)."""
    if not isinstance(query, str) or len(query) > 120 or REASONING.search(query):
        return None
    if MONTH_SPEND.search(query) and not re.search(r"\bthis month\b|\bso far\b|\bmonth\b|\btoday\b|\bthis week\b", query, re.I) \
            and not re.search(r"\bbudget\b", query, re.I):
        return None  # "spend" with no period is ambiguous: the model asks
    return next((name for name, pattern in INTENTS if pattern.search(query)), None)


def _reply(answer, sources, kind):
    return dict(answer=answer, provider="local_evidence", classification="owner_recorded_fact", financial_authority=False,
                grounding=f"instant_{kind}", sources=sources, narrative_withheld=False, context_omitted=0,
                memory_retrieval_available=None)


def _source(ref, url, data):
    return dict(ref=ref, classification="canonical_record", url=url, available=True, verified_at=None, data=data)


def _baseline(user, kind):
    from .canonical_evidence import baseline_source
    key, sentence, missing, url, page = BASELINE[kind]
    source = baseline_source(user) | {"ref": "canonical-finance"}
    value = source["data"]["amounts"][key]["amount"]
    if value is None:
        return _reply(f"ALFRED does not know {missing} yet: the records it needs are missing or in another currency. "
                      f"Open {page} to add them [canonical-finance].", [source], kind)
    text = sentence.format(money_text(Decimal(str(value)), "INR")) + " [canonical-finance]."
    if key == "net_worth":
        text += " It is your recorded assets minus your recorded debts; prices may be out of date."
    return _reply(text, [source], kind)


def _month_spend(user, query, today):
    from apps.budgets.services.budget_intelligence import plan_spend_by_category
    from apps.expenses.models import Expense
    if re.search(r"\bthis week\b", query, re.I):  # Monday to today; the dates are in the answer
        start, period, ref = today - timedelta(days=today.weekday()), "this week", "week-spend"
    else:
        start, period, ref = today.replace(day=1), "this month", "month-spend"
    kind = ref.replace("-", "_")
    spent = plan_spend_by_category(user, "INR", start, today)  # the Budgets page's spend (rupees; FIN-15)
    labels = dict(Expense.CATEGORY_CHOICES)
    asked = [key for key, label in labels.items() if re.search(rf"\b{re.escape(label.split()[0])}\b|\b{key}\b", query, re.I)]
    data = {"from": start.isoformat(), "to": today.isoformat(), "by_category": {k: format(v, "f") for k, v in spent.items()}}
    source = _source(ref, "/budgets/", data)
    if asked:
        parts = [f"{labels[key]} {money_text(spent.get(key, Decimal('0')), 'INR')}" for key in asked]
        return _reply(f"Spent {period} ({start:%d %b} to {today:%d %b}): {', '.join(parts)} [{ref}].", [source], kind)
    total = sum(spent.values(), Decimal("0"))
    top = sorted(spent.items(), key=lambda item: (-item[1], item[0]))[:3]
    text = f"You have spent {money_text(total, 'INR')} {period} ({start:%d %b} to {today:%d %b}) [{ref}]."
    if top:
        text += " Largest: " + ", ".join(f"{labels.get(key, key)} {money_text(amount, 'INR')}" for key, amount in top) + "."
    return _reply(text + " Rupee spends only, as on Budgets; rent is counted once a month.", [source], kind)


def _budget(user, today):
    from apps.budgets.services.budget_intelligence import budget_spent, current_budget_plan
    plan = current_budget_plan(user, today=today)
    if plan is None or not plan.inflation_adjusted:
        return _reply("You have no budget for this month yet. Open Budgets to set one.", [], "budget")
    spent = budget_spent(plan, today=today)
    currency = plan.currency or "INR"
    source = _source("budget", "/budgets/", {"budget": format(plan.inflation_adjusted, "f"),
                                              "spent": None if spent is None else format(spent, "f")})
    if spent is None:
        return _reply("ALFRED could not read this budget's month. Open Budgets to check it [budget].", [source], "budget")
    left = plan.inflation_adjusted - spent
    return _reply(f"Budget: {money_text(spent, currency)} of {money_text(plan.inflation_adjusted, currency)} spent; "
                  + (f"{money_text(left, currency)} left [budget]." if left >= 0 else f"{money_text(-left, currency)} over [budget]."),
                  [source], "budget")


def _bills(user, today, kind):
    from .task_bots import bills_due
    items = bills_due(user, today, days=31 if kind == "next_emi" else 7)
    source = _source("loans", "/loans/", {"items": [item["title"] for item in items]})
    if not items:
        return _reply("No EMI is due " + ("in the next month" if kind == "next_emi" else "in the next 7 days")
                      + " from your active loans [loans].", [source], kind)
    if kind == "next_emi":
        return _reply(f"{items[0]['title']} [loans]. {items[0]['detail']}", [source], kind)
    return _reply("Due in the next 7 days: " + "; ".join(item["title"] for item in items)
                  + " [loans]. Dates are estimated from your payments; check each lender's schedule.", [source], kind)


def _goals(user, today):
    from apps.budgets.models import SavingsGoal
    from apps.budgets.money import goal_progress
    rows = []
    for goal in SavingsGoal.objects.filter(user=user).order_by("target_date", "id")[:5]:
        progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, today)
        rows.append(f"{goal.name}: {money_text(goal.saved_amount, goal.currency)} of {money_text(goal.target_amount, goal.currency)} "
                    f"({progress['percent']}%)")
    source = _source("goals", "/budgets/", {"goals": rows})
    return _reply(("Your goals: " + "; ".join(rows) + " [goals].") if rows else
                  "You have no savings goals yet. Open Budgets to add one [goals].", [source], "goals")


def _trip(user, today):
    from apps.mobility.services.travel.proactive import upcoming_steps
    steps = upcoming_steps(user, today)
    source = _source("trips", "/mobility/", {"steps": [f"{step['trip']}: {step['title']}" for step in steps[:5]]})
    if not steps:
        return _reply("No saved trip is coming up. Open Travel to plan one [trips].", [source], "trip")
    trip = steps[0]["trip"]
    todo = [step["title"] for step in steps if step["trip"] == trip][:3]
    return _reply(f"Next trip: {trip}. Next steps: {'; '.join(todo)} [trips].", [source], "trip")


def _briefing(user, today):
    from alfred_ai.services.briefing import as_text, build
    lines = build(user, today)
    source = _source("briefing", "/", {"lines": [f"{line['section']}: {line['text']}" for line in lines]})
    if not lines:
        return _reply("Nothing needs you today: no review, bill, reminder, alert or trip step is due [briefing].", [source], "briefing")
    return _reply(f"Today's briefing [briefing]:\n{as_text(lines)}", [source], "briefing")


def instant_answer(user, query, today=None):
    """A cited answer from ALFRED's own figures, or None when the question needs the model."""
    kind = intent(query)
    if kind is None:
        return None
    today = today or timezone.localdate()
    if kind in BASELINE:
        return _baseline(user, kind)
    if kind == "briefing":
        return _briefing(user, today)
    if kind == "month_spend":
        return _month_spend(user, query, today)
    if kind == "budget":
        return _budget(user, today)
    if kind in ("next_emi", "bills_due"):
        return _bills(user, today, kind)
    return _goals(user, today) if kind == "goals" else _trip(user, today)
