"""Two more decision cards (ALFRED 3.0: L3-FIN): every loan and unpaid card together, and one monthly amount shared between
debts and goals.

The sums are the loans' own debt_strategies run, with each loan's prepayment charge and lock-in from the foreclosure planner.
Every rate, charge, balance and the income are inputs of the card, so a change in any of them marks it out of date.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal

from alfred_ai.services.currency import money_text
from apps.loans.services.credit_cards import GST, age_note, assess
from apps.loans.services.debt_strategies import _avalanche, _simulate, _snowball
from apps.loans.services.prepayment import CENT, MAX_MONTHS

from . import affordability
from .decisions import CUSHION, NOT_ENOUGH, _cushion_line, _known, _loans, _name, _plural, _start

ZERO = Decimal("0")


def _percent(value):
    return f"{Decimal(value).normalize():f}%"


def debts(user, today):
    """(rupee debts for _simulate, input rows, what is missing, notes, the cards' minimum dues). A card is a debt only while it carries an unpaid balance."""
    from apps.expenses.models import BankAccount
    from apps.loans.models import CreditCardStatement
    from apps.loans.services.foreclosure_planner import closing_facts
    start, out, inputs, missing, notes, used = _start_month(today), [], [], [], [], {}
    minimums = ZERO

    def unique(name):
        used[name] = used.get(name, 0) + 1
        return name if used[name] == 1 else f"{name} ({used[name]})"

    for loan in _loans(user):
        name = unique(_name(loan))
        name = name[:1].upper() + name[1:]
        if absent := [label for label, gone in (("balance", loan.remaining_balance is None), ("EMI", not loan.emi), ("interest rate", loan.interest_rate is None)) if gone]:
            missing.append(f"The {' and '.join(absent)} of your {name}. Add it on Loans.")
            inputs.append({"name": name, "value": None, "from": "Your loans", "url": "/loans/"})
            continue
        if loan.remaining_balance <= 0:
            continue
        closing = closing_facts(user, loan)
        terms, opens = closing["terms"], 1
        charge = terms["percent"] / 100 * (1 + terms["gst_percent"] / 100)
        if closing["lock_in_ends"]:
            year, month = map(int, closing["lock_in_ends"].split("-"))
            opens = max(1, (year - start.year) * 12 + month - start.month + 1)
        rate = Decimal(str(loan.interest_rate))
        out.append({"name": name, "balance": loan.remaining_balance, "rate": rate, "emi": loan.emi, "charge": charge, "opens": opens, "card": False})
        said = "no charge for paying early" if not charge else f"{'' if terms['basis'] == 'verified' else 'assumed '}charge of {_percent((charge * 100).quantize(CENT))} for paying early"
        inputs.append({"name": name, "value": f"{money_text(loan.remaining_balance)} at {_percent(rate)} a year, EMI {money_text(loan.emi)}, {said}" + (f", none possible before {date(year, month, 1):%B %Y}" if opens > 1 else ""),
                       "from": "Your loans", "url": "/loans/"})
        if charge and terms["basis"] != "verified":
            notes.append(f"{name}: {terms['source']}")
    for card in BankAccount.objects.filter(user=user, account_type="credit", is_active=True).in_rupee_totals().order_by("bank_name", "id"):
        latest = CreditCardStatement.objects.filter(user=user, card=card).order_by("-statement_date", "-id").first()
        owed = None if card.current_balance is None else abs(card.current_balance)
        if not owed and not latest:
            continue  # an unknown balance is already named by _start
        if latest is None:
            missing.append(f"The latest statement of {card.display_name}, to know whether its {money_text(owed)} is charged interest. Record it on Loans, under Credit cards.")
            continue
        state = assess(latest, today=today)
        if old := age_note(latest, today=today):
            notes.append(f"{card.display_name}: {old}")
        if state["status"] not in ("revolving", "missed"):
            if state["left"]:
                notes.append(f"{card.display_name} is not counted as a debt: pay its {money_text(state['left'])} in full by {latest.due_date:%d %b %Y}.")
            continue
        name, balance = unique(card.display_name), state["left"] if owed is None else owed
        if not balance:
            missing.append(f"What you owe on {name}: its balance here is nothing, but its last statement shows {money_text(state['left'])} unpaid. Record the payment on that statement, or correct the balance.")
            inputs.append({"name": name, "value": None, "from": "Its latest statement", "url": "/loans/"})
            continue
        minimums += latest.minimum_due
        if latest.apr is None:
            missing.append(f"The interest rate (APR) of {name}. Add it to its statement on Loans.")
        inputs.append({"name": name, "value": None if latest.apr is None else f"{money_text(balance)} at {_percent(latest.apr)} a year plus tax, minimum due {money_text(latest.minimum_due)}", "from": "Its latest statement", "url": "/loans/"})
        if latest.apr is not None:
            out.append({"name": name, "balance": balance, "rate": latest.apr * (1 + GST / 100), "emi": latest.minimum_due, "charge": ZERO, "opens": 1, "card": True})
    if any(debt["card"] for debt in out):
        notes.append("On a card with an unpaid balance: 18% tax is added to its interest, you pay at least the minimum due every month, and you buy nothing new on it.")
    return out, inputs, missing, notes, minimums


def _minimums_left(facts, minimums):
    """The part of the cards' minimum dues that the usual spending does not already hold as card bills paid."""
    return max(minimums - facts["card_bills"], ZERO)


def _dues_words(dues):
    return f" - card minimum dues {money_text(dues)}" if dues else ""


def _start_month(today):
    return date(today.year + today.month // 12, today.month % 12 + 1, 1)


def _run(rows, extra, today, order=_avalanche):
    start = _start_month(today)
    return _simulate(rows, start, budget=sum((row["emi"] for row in rows), ZERO) + extra, order=order) if extra else _simulate(rows, start)


def _debt_words(run):
    """(cost, time) of one run."""
    if run["status"] != "ok":
        return "The debt never ends this way", "Never: the payments do not cover the interest" if run.get("loan") == "the budget" else f"Never: the EMI or minimum of {run['loan']} does not cover its interest"
    return f"{money_text(run['total_interest'])} interest still to pay" + (f" and {money_text(run['fees'])} of charges" if run["fees"] else ""), f"{_plural(run['months'])} until every debt is gone" if run["months"] else "No debt now"


def _net(before, after):
    """What a run saves against the plain EMIs, charges taken off; None when one of them never ends."""
    return before["total_interest"] - after["total_interest"] - after["fees"] if before["status"] == after["status"] == "ok" else None


def _income_row(facts):
    return {"name": "Income a month", "value": None if facts["income"] is None else money_text(facts["income"]),
            **dict(zip(("from", "url"), affordability.INCOME_FROM.get(facts["income_from"], ("Your details in Settings", "/settings/"))))}


def _order(run):
    return f"Paid off in this order: {', '.join(f'{item['name']} in {date.fromisoformat(item['month'] + '-01'):%B %Y}' for item in run['order'])}." if run["status"] == "ok" and run["order"] else ""


def all_debts(user, facts, extra, today):
    """An extra amount every month against every debt: none, dearest first, or smallest first."""
    rows, debt_inputs, debt_missing, notes, minimums = debts(user, today)
    inputs, missing, steps = _start(facts)
    inputs += [_income_row(facts), {"name": "Savings goals a month", "value": money_text(facts["goals"]), "from": "Your open goals", "url": "/budgets/"}, *debt_inputs]
    missing += debt_missing
    if facts["income"] is None:
        missing.append("Your monthly income in rupees. Check the amount and its currency in Settings.")
    dues = _minimums_left(facts, minimums)
    spare, options, verify = None if facts["spare"] is None else facts["spare"] - dues, [], ["That each lender takes extra money off the principal, not the next EMIs."]
    card = lambda key, text: {"recommended": key, "recommendation": text, "options": options, "inputs": inputs, "calculation": [step for step in steps if step], "missing": missing,
                              "assumptions": ["Every EMI is paid on time and no new debt is taken.", "When a debt ends, its EMI goes to the next one. Without an extra amount it does not.", *notes, *facts["notes"]], "verify": verify}
    before = _run(rows, ZERO, today)
    cost, time = _debt_words(before)
    options.append({"key": "nothing", "title": "Do nothing extra: pay each EMI", "cost": cost, "time": time, "risk": "You go on paying the full interest", "left": "Not known" if spare is None else f"{money_text(spare)} a month",
                    "undo": "You can start in any later month"})
    if not rows and not debt_missing:
        return card("nothing", "You have no loan or unpaid card debt in rupees here, so there is nothing to pay off early.")
    if spare is not None:
        steps.append(f"Left each month: income {money_text(facts['income'])} - essential costs {money_text(facts['essentials'])} - goals {money_text(facts['goals'])}{_dues_words(dues)} = {money_text(spare)}.")
        if extra is None:
            extra = max(spare, ZERO).quantize(CENT, rounding=ROUND_DOWN)
    if not extra:
        return card(None if spare is None or debt_missing else "nothing", NOT_ENOUGH if spare is None or debt_missing else "Pay only the EMIs for now. Nothing is left each month after your costs and goals.")
    risk = "Not known: ALFRED does not know what is left each month" if spare is None else f"Takes {money_text(extra - spare)} a month more than you have left" if extra > spare else "None from your own records, while your income stays"
    runs = {"avalanche": _run(rows, extra, today)}
    if len(rows) > 1 and (small := _run(rows, extra, today, _snowball)) != runs["avalanche"]:
        runs["snowball"] = small
    for key, run in runs.items():
        cost, time = _debt_words(run)
        title = f"Pay {money_text(extra)} more a month" + (", highest interest first" if key == "avalanche" and len(rows) > 1 else ", smallest debt first" if key == "snowball" else "")
        options.append({"key": key, "title": title, "cost": cost, "time": time, "risk": risk, "left": "Not known" if spare is None else f"{money_text(spare - extra)} a month", "undo": "You can stop any month; what is paid stays paid"})
        if (net := _net(before, run)) is not None:
            steps.append(f"{title}: {money_text(before['total_interest'])} - {money_text(run['total_interest'])}" + (f" - {money_text(run['fees'])} of charges" if run["fees"] else "") + f" = {money_text(net)} saved.")
        steps.append(_order(run))
    if facts["cushion"] is not None:
        steps.append(_cushion_line(facts))
    carried = [row["name"] for row in rows if row["card"]]
    if debt_missing or spare is None or (not carried and (facts["free"] is None or facts["cushion"] is None)):
        return card(None, NOT_ENOUGH)
    if extra > spare:
        return card("nothing", f"Not this much. Only {money_text(max(spare, ZERO))} is left each month after your costs and goals.")
    if not carried and facts["free"] < facts["cushion"]:
        return card("nothing", f"Build your {CUSHION} first. Pay the EMIs and keep the extra money in the bank until then.")
    ended = {key: run for key, run in runs.items() if run["status"] == "ok"}
    if not ended:
        return card(None, f"{money_text(extra)} more a month is not enough to end these debts. Ask your lenders about lower payments or a lower rate.")
    key = min(ended, key=lambda key: ended[key]["total_interest"] + ended[key]["fees"])  # a tie keeps the highest interest first
    net = _net(before, ended[key])
    if net is not None and net <= 0:
        return card("nothing", "Pay only the EMIs. The charges for paying early would cost more than the interest they save.")
    first = ended[key]["order"][0]["name"]
    order = "" if len(rows) == 1 else ", highest interest first" if key == "avalanche" else ", smallest debt first"
    return card(key, f"Pay {money_text(extra)} more a month{order}. " + (f"It saves {money_text(net)}" if net is not None else "Without it the debt never ends; with it every debt is gone") + (f", and {first} ends first." if len(rows) > 1 else ".")
                + (f" Once {' and '.join(carried)} {'is' if len(carried) == 1 else 'are'} clear, build your {CUSHION} before paying loans early." if carried and (facts["free"] is None or facts["cushion"] is None or facts["free"] < facts["cushion"]) else ""))


def _goals(user, today):
    from apps.budgets.models import SavingsGoal
    from apps.budgets.money import goal_progress
    rows = []
    for goal in SavingsGoal.objects.filter(user=user).order_by("id"):
        progress = goal_progress(goal.target_amount, goal.saved_amount, goal.target_date, today)
        if goal.currency in (None, "", "INR") and progress["remaining"]:
            rows.append({"name": goal.name, "remaining": progress["remaining"], "months": progress["months_left"], "need": progress["monthly_needed"] or ZERO, "by": goal.target_date, "late": progress["status"] == "overdue"})
    return sorted(rows, key=lambda row: (row["months"] is None, row["months"] or 0))


def _reach(goals, monthly, extra=ZERO, after=None):
    """{index: month reached} when the money goes to the earliest date first; `extra` joins it once the debts are gone after that many months."""
    left, reached = [goal["remaining"] for goal in goals], {}
    for month in range(1, MAX_MONTHS + 1):
        pot = monthly + (extra if after is not None and month > after else ZERO)
        for index, amount in enumerate(left):
            if amount and pot:
                paid = min(amount, pot)
                left[index], pot = amount - paid, pot - paid
                if not left[index]:
                    reached[index] = month
        if len(reached) == len(goals):
            break
    return reached


def share(user, facts, amount, today):
    """One monthly amount between extra debt payments and every goal."""
    rows, debt_inputs, debt_missing, notes, minimums = debts(user, today)
    goals, dues = _goals(user, today), _minimums_left(facts, minimums)
    inputs, missing, steps = _start(facts)
    goal_rows = [{"name": f"Goal: {goal['name']}", "value": f"{money_text(goal['remaining'])} to go" + (f" by {goal['by']:%d %b %Y}, {money_text(goal['need'])} a month" if goal["need"] else ", its date has passed" if goal["late"] else ", no date"),
                  "from": "Your goals", "url": "/budgets/"} for goal in goals]
    inputs += [_income_row(facts), *goal_rows, *debt_inputs]
    missing += debt_missing
    if facts["income"] is None:
        missing.append("Your monthly income in rupees. Check the amount and its currency in Settings.")
    room = None if facts["income"] is None or facts["essentials"] is None else facts["income"] - facts["essentials"] - dues
    options = []
    card = lambda key, text: {"recommended": key, "recommendation": text, "options": options, "inputs": inputs, "calculation": [step for step in steps if step], "missing": missing,
                              "assumptions": ["Your income, costs, rates and charges stay as they are today, and every EMI is paid on time.", "Goal money goes to the goal with the earliest date first and earns nothing.",
                                              "When every debt is gone, its share of the amount goes to the goals.", *notes, *facts["notes"]],
                              "verify": ["That each lender takes extra money off the principal, not the next EMIs."] if rows else ["The price of each goal today; it may have gone up."]}
    before, free, cushion = _run(rows, ZERO, today), facts["free"], facts["cushion"]
    if room is not None:
        steps.append(f"Left each month: income {money_text(facts['income'])} - essential costs {money_text(facts['essentials'])}{_dues_words(dues)} = {money_text(room)}.")
        amount = max(room, ZERO).quantize(CENT, rounding=ROUND_DOWN) if amount is None else amount
    wait = None if not amount or free is None or cushion is None or free >= cushion else int(((cushion - free) / amount).to_integral_value(rounding=ROUND_CEILING))
    cost, time = _debt_words(before)
    options.append({"key": "nothing", "title": "Do nothing: keep it in the bank", "cost": cost if rows else "Nothing", "time": f"{_plural(wait)} to reach your {CUSHION}" if wait else time if rows else "You can decide any month",
                    "risk": "Every goal waits" if goals else "You go on paying the full interest" if rows else "None from your own records", "left": _known(free), "undo": "You can start in any later month"})
    if not amount:
        return card(None if room is None else "nothing", NOT_ENOUGH if room is None else "Nothing is left each month after your essential costs, so there is nothing to share yet.")
    need = sum((goal["need"] for goal in goals), ZERO)
    half = (amount / 2).quantize(CENT, rounding=ROUND_DOWN)
    all_in = _run(rows, amount, today)
    saved = _net(before, all_in)
    early = bool(rows) and all_in["status"] == "ok" and (saved is None or saved > 0)  # a charge can eat all that paying early saves
    if rows and not early:
        steps.append("Paying these debts early saves nothing after the charges, so none of the amount goes to them." if saved is not None else "This amount is not enough to end these debts.")
    plans = [("debts", "Debts first", ZERO)] * early + [("goals", "Goals first" if early else "Put it all into your goals", min(amount, need) if need and early else amount)] * bool(goals) + [("half", "Half to each", half)] * (early and bool(goals))
    results = {}
    for key, title, to_goals in plans:
        to_debts = amount - to_goals
        run = _run(rows, to_debts, today)
        reached = _reach(goals, to_goals, to_debts, run["months"] if run["status"] == "ok" else None)
        late = [goal["name"] for index, goal in enumerate(goals) if goal["months"] and reached.get(index, MAX_MONTHS + 1) > goal["months"]]
        cost, time = _debt_words(run)
        results[key] = (run, late, to_goals)
        if early and goals:
            title += f": {money_text(to_debts)} to debts, {money_text(to_goals)} to goals"
        options.append({"key": key, "title": title, "cost": cost if rows else "Nothing", "time": "; ".join([time] * bool(rows) + ([f"every goal in {_plural(max(reached.values()))}"] if goals and len(reached) == len(goals) else [])) or "Not known",
                        "risk": f"Misses the date of {', '.join(late)}" if late else "Every goal with a date is on time" if need else "None from your own records, while your income stays",
                        "left": "Not known" if room is None else f"{money_text(room - amount)} a month", "undo": "You can change it any month; what a lender has got stays paid"})
        if early and (net := _net(before, run)) is not None:
            steps.append(f"{title}. Interest saved, charges taken off: {money_text(net)}.")
    if need:
        steps.append(f"Goals with a date need {' + '.join(money_text(goal['need']) for goal in goals if goal['need'])} = {money_text(need)} a month.")
    if cushion is not None:
        steps.append(_cushion_line(facts))
    if not rows and not goals and not debt_missing:
        return card("nothing", "You have no debt and no open goal in rupees to share it between. Add a goal on Budgets.")
    carried = [row["name"] for row in rows if row["card"]]
    if debt_missing or room is None or (not carried and (free is None or cushion is None)):
        return card(None, NOT_ENOUGH)
    if amount > room:
        return card("nothing", f"Not this much. Only {money_text(max(room, ZERO))} is left each month after your essential costs.")
    if carried and early:
        return card("debts", f"Debts first. {' and '.join(carried)} {'charges' if len(carried) == 1 else 'charge'} card interest, more than savings can safely earn. Work it out again once that is clear.")
    if free is None:
        return card(None, NOT_ENOUGH)
    if free < cushion:
        return card("nothing", f"Keep it in the bank first. {_plural(wait)} of it fills your {CUSHION}; share it after that.")
    if not results:
        return card("nothing" if saved is not None else None, "Keep it in the bank. Paying these debts early saves nothing after the charges." if saved is not None else "This amount is not enough to end these debts. Ask your lenders about lower payments or a lower rate.")
    if not early or (need and results["goals"][1] and results["debts"][1]):
        if late := results["goals"][1]:
            return card("goals", f"Goals first, but this amount cannot meet every date: {', '.join(late)} would be late. Move a date or add to the amount.")
        return card("goals", "Put it into your goals: " + ("every date is met." if need else "no goal has a date yet, so the oldest one fills first."))
    in_time = {key: run["total_interest"] + run["fees"] for key, (run, late, _) in results.items() if not late and run["status"] == "ok"}
    key = min(in_time, key=lambda key: (in_time[key], key != "goals")) if in_time else "goals"
    if key != "debts" and need:
        return card(key, f"{'Goals first' if key == 'goals' else 'Half to each'}: every date is met, and {money_text(amount - results[key][2])} a month still goes to your debts.")
    return card("debts", (f"Debts first: it saves {money_text(saved)}" if saved is not None else "Debts first: without it a debt never ends") + ("" if not goals else ", and every goal with a date is still on time, because the money moves to the goals when the debts are gone" if need else
                ". None of your goals has a date, so they can wait") + ".")
