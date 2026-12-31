"""Decision cards (ALFRED 3.0: L3-DECIDE): a money question answered as options side by side, "do nothing" always among them.

One set of fixed rules over the services that already own each figure: affordability.facts for cash, card debt, costs and
goals, and the loans' prepayment sums for interest. No model takes part. A figure ALFRED does not have is named under
"missing" and never filled in, and without it there is no recommendation. Nothing here pays, books or changes a record. What
was asked, what the person chose and how it turned out stay in their encrypted local vault.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from uuid import uuid4

from alfred_ai.services.currency import money_text

from . import affordability
from .affordability import RESERVE_MONTHS, price_in
from .chat_reminders import ReminderError
from .household import _amount, _text, editing, load

KINDS = {"afford": {"kind", "what", "amount", "months"}, "prepay": {"kind", "loan", "amount", "expected"}, "debts": {"kind", "amount"}, "split": {"kind", "amount"}}
LIMIT = 100
MAX_WAIT = 600  # months; past this a saving plan is no plan
NOT_ENOUGH = "Not enough information to recommend anything yet."
CUSHION = f"{RESERVE_MONTHS}-month cushion"


def _plural(count):
    return f"{count} month{'' if count == 1 else 's'}"


def _known(value):
    return "Not known" if value is None else money_text(value)


def _left_risk(facts, left):
    """What a choice does to the safety cushion, or what must be known to say it."""
    if left is None:
        return "Not known until the missing figures are added"
    if left < 0:
        return "Your free money does not cover this"
    if facts["need"] is None:
        return "Not known: ALFRED does not know your monthly costs"
    kept = f"{(left / facts['need']).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)} months of your monthly need stay free"
    return kept if left >= facts["cushion"] else f"Only {kept}; the safe level is {RESERVE_MONTHS}"


def _start(facts):
    """(inputs, what is missing, first steps) that every card opens with."""
    rows = [("Money in the bank", facts["cash"], "Your rupee bank balances", "/expenses/"),
            ("Owed on cards and overdrawn accounts", None if facts["unknown_cards"] else facts["owed"], "The same balances your liabilities count", "/expenses/"),
            ("Essential costs a month", facts["essentials"], "Rent, EMIs and day-to-day spending", "/budgets/"),
            ("Money you keep free each month", facts["reserve"] or None, "You say it in Settings", "/settings/#settingsPreferences")]
    due = facts["bills"]
    if due["total"]:
        rows.insert(2, ("Unpaid bills", due["total"], due["text"], "/bills/"))
    inputs = [{"name": name, "value": None if value is None else money_text(value), "from": source, "url": url} for name, value, source, url in rows]
    missing = [text for text, absent in (
        (facts["cash_fix"], facts["cash"] is None),
        (f"What you owe on {', '.join(facts['unknown_cards'])}. Add the balance on Spending, under Bank accounts.", facts["unknown_cards"]),
        ("A month of your spending in rupees. Add it on Spending.", facts["need"] is None)) if absent]
    steps = [f"Free money: {money_text(facts['cash'])} in the bank" + (f" - {money_text(facts['owed'])} owed {facts['owed_on']}" if facts["owed"] else "")
             + (f" - {money_text(due['total'])} of unpaid bills" if due["total"] else "") + f" = {money_text(facts['free'])}."] if (facts["owed"] or due["total"]) and facts["free"] is not None else []
    steps += [due["text"]] if due["text"] else []
    return inputs, missing, steps


def _cushion_line(facts):
    parts = f"essential costs {money_text(facts['essentials'])}" + (f" + {money_text(facts['reserve'])} you keep free" if facts["reserve"] else "")
    return f"Safe level: {RESERVE_MONTHS} × ({parts}) = {money_text(facts['cushion'])}."


def afford(facts, amount, ahead=0):
    """Pay now, save up first, or leave it. `ahead` is the month the person named, 0 for now."""
    free, cushion, spare = facts["free"], facts["cushion"], facts["spare"]
    inputs, missing, steps = _start(facts)
    inputs += [{"name": "Income a month", "value": None if facts["income"] is None else money_text(facts["income"]), **dict(zip(("from", "url"), affordability.INCOME_FROM.get(facts["income_from"], ("Your details in Settings", "/settings/"))))},
               {"name": "Savings goals a month", "value": money_text(facts["goals"]), "from": "Your open goals", "url": "/budgets/"}]
    if facts["income"] is None:
        missing.append("Your monthly income in rupees. Check the amount and its currency in Settings.")
    left = None if free is None else free - amount
    if left is not None:
        steps.append(f"Pay now: {money_text(free)} - {money_text(amount)} = {money_text(left)} left.")
    if cushion is not None:
        steps.append(_cushion_line(facts))
    options = [{"key": "nothing", "title": "Do nothing for now", "cost": "Nothing", "time": "You can decide any day", "risk": "None from your own records", "left": _known(free),
                "undo": "Nothing to undo"},
               {"key": "now", "title": "Pay now from your bank balance", "cost": money_text(amount), "time": "Today", "risk": _left_risk(facts, left), "left": _known(left),
                "undo": "Hard to undo; check the return rules before you pay"}]
    wait = then = None
    if spare is not None and free is not None:
        steps.append(f"Spare each month: income {money_text(facts['income'])} - essential costs {money_text(facts['essentials'])}"
                     + f" - goals {money_text(facts['goals'])} = {money_text(spare)}.")
        short = cushion + amount - free
        wait = 0 if short <= 0 else int((short / spare).to_integral_value(rounding=ROUND_CEILING)) if spare > 0 else None
        wait = None if wait is not None and wait > MAX_WAIT else wait
        if months := ahead or wait:
            then = free + spare * months - amount
            steps.append(f"After {_plural(months)}: {money_text(free)} + {months} × {money_text(spare)} - {money_text(amount)} = {money_text(then)} left.")
            options.append({"key": "later", "title": "Save up first, then pay", "cost": f"{money_text(amount)}, if the price stays the same", "time": _plural(months),
                            "risk": _left_risk(facts, then), "left": money_text(then), "undo": "Easy: you can stop saving any month"})
    if not ahead and facts["most"] is not None and amount > facts["most"] and not wait:
        key, text = "nothing", "Not now. It costs more than the money you have free, so it would need a loan or card debt."
    elif free is None or cushion is None or (ahead and spare is None):
        key, text = None, NOT_ENOUGH
    elif ahead and then >= cushion:
        key, text = "later", f"Pay in {_plural(ahead)}. You would still have your {CUSHION}."
    elif not ahead and left >= cushion:
        key, text = "now", f"You can pay this now and still keep your {CUSHION}."
    elif not ahead and wait:
        key, text = "later", f"Save up first. In about {_plural(wait)} you could pay it and keep your {CUSHION}."
    else:
        key, text = "nothing", f"Leave it for now. Paying would take you below your {CUSHION}" + (
            f"; keeping it needs about {_plural(wait)} of saving." if wait else ", and today's figures leave nothing to save for it." if spare is not None else
            ". With your monthly income ALFRED can say how long saving would take.")
    return {"recommended": key, "recommendation": text, "options": options, "inputs": inputs, "calculation": steps, "missing": missing,
            "assumptions": ["Your income, costs and goals stay as they are today.", *facts["notes"]],
            "verify": ["The final price, with delivery, tax and running costs.", "Any big bill you know is coming that ALFRED does not."]}


def _loans(user):
    from apps.loans.models import Loan
    return [loan for loan in Loan.objects.confirmed().filter(user=user).in_rupee_totals().order_by("-interest_rate", "id") if loan.current_status == "active"]


def _name(loan):
    from apps.loans.services.loan_intelligence import full_lender_name
    kind = "loan" if loan.loan_type == "other" else loan.get_loan_type_display().lower()
    return f"{kind} from {full_lender_name(loan.lender)}" if loan.lender else kind


def prepay(facts, loan, amount=None, expected=None, closing=None, *, today):
    """Prepay a loan, invest the money at a return the person entered, or keep the cash. `closing` is the foreclosure
    planner's closing_facts: the charge, the lock-in and the dearer loans decide here exactly as they do on Loans."""
    from apps.loans.services.foreclosure_planner import _fee, dearest
    from apps.loans.services.prepayment import CENT, simulate
    free, cushion = facts["free"], facts["cushion"]
    inputs, missing, steps = _start(facts)
    inputs.append({"name": "How careful you are with money", "value": facts["caution"], "from": "You say it in Settings", "url": "/settings/#settingsPreferences"})
    keep = {"key": "nothing", "title": "Do nothing: keep the cash", "cost": "Not known", "time": "Not known", "risk": "You go on paying the full interest", "left": _known(free),
            "undo": "You can prepay in any later month"}
    options, verify = [keep], []
    assumptions = ["Interest is charged each month on what is left; your lender may count it daily.", "Prepaying keeps the EMI and ends the loan sooner.",
                   "Tax effects are left out.", *facts["notes"]]
    card = lambda key, text: {"recommended": key, "recommendation": text, "options": options, "inputs": inputs, "calculation": steps, "missing": missing,
                              "assumptions": assumptions, "verify": verify}
    if loan is None:
        missing.append("A confirmed rupee loan that is still running. Add or confirm it on Loans.")
        return card(None, NOT_ENOUGH)
    terms = [("Loan balance", None if loan.remaining_balance is None else money_text(loan.remaining_balance)), ("EMI", money_text(loan.emi) if loan.emi else None),
             ("Interest rate", None if loan.interest_rate is None else f"{loan.interest_rate:g}% a year")]
    inputs += [{"name": name, "value": value, "from": f"Your {_name(loan)}", "url": "/loans/"} for name, value in terms]
    if absent := [name for name, value in terms if value is None]:
        missing.append(f"{' and '.join(absent)} of your {_name(loan)}. Add it on Loans.")
        return card(None, NOT_ENOUGH)
    if cushion is not None:
        steps.append(_cushion_line(facts))
    if amount is None:
        if free is None or cushion is None:
            return card(None, NOT_ENOUGH)
        over = max(free - cushion, Decimal("0"))  # the amount and its charge must both fit in this
        amount = min((over / (1 + closing["terms"]["percent"] / 100 * (1 + closing["terms"]["gst_percent"] / 100))).quantize(CENT, rounding=ROUND_DOWN), loan.remaining_balance)
        while amount > 0 and amount + _fee(amount, closing["terms"]) > over:  # each part of the charge is rounded to a paisa
            amount -= CENT
        steps.append(f"Above the safe level: {money_text(max(free - cushion, Decimal('0')))}.")
        if amount <= 0:
            return card("nothing", f"Keep the cash. Nothing is free above your {CUSHION} to prepay with.")
    terms, amount = closing["terms"], min(amount, loan.remaining_balance)
    fee, verified, waived = _fee(amount, terms), terms["basis"] == "verified", terms["basis"] == "rule"
    try:
        result = simulate(balance=loan.remaining_balance, emi=loan.emi, annual_rate=loan.interest_rate, amount=amount, expected_return=expected, fee=fee)
    except ValueError as error:
        missing.append(str(error))
        return card(None, NOT_ENOUGH)
    amount, before, after, saved = result["prepayment"], result["baseline"], result["after"], result["interest_saved"]
    left, net, dearer = None if free is None else free - amount - fee, saved - fee, dearest(loan.interest_rate, closing["others"])
    keep.update(cost=f"{money_text(before['total_interest'])} interest still to pay", time=f"{_plural(before['months'])} until the loan ends")
    options.append({"key": "prepay", "title": f"Prepay {money_text(amount)}", "cost": f"{money_text(after['total_interest'])} interest still to pay, " + ("and no charge for prepaying" if waived else f"plus a charge of {'' if verified else 'about '}{money_text(fee)}"),
                    "time": f"{_plural(after['months'])} until the loan ends" if after["months"] else "The loan ends now", "risk": _left_risk(facts, left), "left": _known(left),
                    "undo": "Cannot be undone: the lender keeps the money"})
    steps.append(f"Interest saved: {money_text(before['total_interest'])} - {money_text(after['total_interest'])} = {money_text(saved)}, and {_plural(result['months_saved'])} fewer.")
    inputs.append({"name": "Charge for prepaying", "value": "None (RBI rules)" if waived else f"{terms['percent'].normalize():f}% + {terms['gst_percent'].normalize():f}% tax on it" + ("" if verified else " (assumed)"),
                   "from": terms["source"], "url": "/loans/"})
    if not waived:
        steps.append(f"After the {'' if verified else 'assumed '}charge: {money_text(saved)} - {money_text(fee)} = {money_text(net)}.")
    versus = result.get("versus_investing")
    if versus:
        rate, gap, horizon = f"{expected.normalize():f}%", money_text(versus["difference"]), _plural(versus["horizon_months"])
        options.append({"key": "invest", "title": f"Invest {money_text(amount + fee)} at {rate} a year", "cost": keep["cost"], "time": keep["time"],
                        "risk": "The return is your assumption: it can be lower, or a loss", "left": _known(left), "undo": "Usually can be sold, perhaps at a loss or with tax and charges"})
        steps.append(f"The {money_text(amount + fee)} is what prepaying takes, charge included. After {horizon}, with freed EMIs invested too: prepaying comes to {money_text(versus['prepay_path_value'])}, investing to {money_text(versus['invest_path_value'])}.")
        assumptions.append(f"Investments earn a steady {rate} a year, the figure you entered. Nobody can promise that.")
    rules = " ".join((loan.prepayment_restrictions or "").split())
    verify.append(f"Your lender's charge for prepaying{' today' if verified else ''}. It is worth it only if the charge is below {money_text(saved)}." + (f" Your loan terms say: {rules[:200]}" if rules else ""))
    verify.append("That the lender takes it off the principal, not the next EMIs.")
    if closing["ask_rate"] and not verified:
        missing.append("Whether this home loan's rate is fixed or floating. A floating one normally has no charge. Add the rate type on Loans.")
    if not verified and not waived:
        missing.append("Your lender's prepayment charge and rules. Ask them for a foreclosure statement and add it on Loans.")
    invest_ahead = versus and versus["better"] == "invest"
    if facts["most"] is not None and amount > facts["most"]:
        return card("nothing", "Keep the cash. Your free money does not cover this amount.")
    if left is not None and cushion is not None and left < cushion:
        return card("nothing", f"Keep the cash. Paying this{' and its charge' if fee else ''} would take you below your {CUSHION}.")
    if closing["lock_in_ends"] and f"{today:%Y-%m}" < closing["lock_in_ends"]:
        return card("nothing", f"Do not prepay yet. The lock-in in your loan terms ends in {date.fromisoformat(closing['lock_in_ends'] + '-01'):%B %Y}.")
    if dearer:
        return card("nothing", f"Not this loan first. Your loan from {dearer['name']} charges {dearer['rate']:g}% a year against {loan.interest_rate:g}% here, so clear that one first.")
    if net <= 0:
        return card("nothing", f"Keep the cash. The {'' if verified else 'assumed '}charge of {money_text(fee)} would cost more than the {money_text(saved)} of interest it saves."
                    if saved > 0 else "Keep the cash. Prepaying saves no interest on this loan.")
    if free is None or cushion is None:
        return card(None, NOT_ENOUGH)
    if invest_ahead and facts["caution"] != "careful":
        text = f"On the return you entered, investing ends {gap} ahead after {horizon}. That return is not certain; the interest you save by prepaying is."
        if facts["caution"] is None:
            missing.append("How careful you are with money. Say it in Settings, under What ALFRED should know about you.")
            return card(None, f"{NOT_ENOUGH} {text}")
        return card("invest", text)
    charged = " with no charge, under the RBI rules for floating-rate loans" if waived else " after your lender's charge" if verified else " after an assumed charge; your lender's charge may differ"
    return card("prepay", f"Prepay {money_text(amount)}. It saves {money_text(net)}{charged}, and keeps your {CUSHION}."
                + (f" Investing could end {gap} ahead, but only if your assumed return holds, and you said you are careful with money." if invest_ahead else ""))


def _checked(user, fields):
    """The form's own fields as plain values, ready to store; the loan must be the person's own."""
    if not isinstance(fields, dict) or set(fields) != KINDS.get(fields.get("kind") if isinstance(fields.get("kind"), str) else None):
        raise ReminderError("Use the question form's own fields.")
    if fields["kind"] == "afford":
        months = str(fields["months"] or "0")
        if not months.isascii() or not months.isdigit() or len(months) > 3 or int(months) > 120:
            raise ReminderError("Months from now: write a whole number up to 120.")
        return {"kind": "afford", "what": _text(fields["what"], 60, "What"), "amount": _amount(fields["amount"]), "months": int(months)}
    if fields["kind"] in ("debts", "split"):
        return {"kind": fields["kind"], "amount": _amount(fields["amount"]) if fields["amount"] not in ("", None) else ""}
    loan = str(fields["loan"] or "")
    if loan and loan not in {str(row.pk) for row in _loans(user)}:
        raise ReminderError("Choose one of your confirmed loans that is still running.")
    try:
        expected = Decimal(str(fields["expected"])) if fields["expected"] not in ("", None) else None
        if expected is not None and not (expected.is_finite() and 0 <= expected <= 30):
            raise InvalidOperation
    except InvalidOperation:
        raise ReminderError("Yearly return: write a number from 0 to 30.") from None
    return {"kind": "prepay", "loan": loan, "amount": _amount(fields["amount"]) if fields["amount"] not in ("", None) else "", "expected": "" if expected is None else str(expected)}


def build(user, asked, facts=None, today=None):
    """The card for one checked question, from today's records."""
    from django.utils import timezone
    today = today or timezone.localdate()
    if facts is None or asked.get("months"):  # more bills fall due before a later month
        facts = affordability.facts(user, today, asked.get("months") or 0)
    amount = Decimal(asked["amount"]) if asked["amount"] else None
    if asked["kind"] == "afford":
        return {"question": f"Can I afford {asked['what'] or 'this'} for {money_text(amount)}" + (f" in {_plural(asked['months'])}?" if asked["months"] else "?"),
                **afford(facts, amount, asked["months"])}
    if asked["kind"] in ("debts", "split"):
        from . import debt_decisions
        said = money_text(amount) if amount else "what is left"
        return ({"question": f"How should I pay off all my debts with {said} a month?", **debt_decisions.all_debts(user, facts, amount, today)} if asked["kind"] == "debts" else
                {"question": f"How should I share {said} a month between debts and goals?", **debt_decisions.share(user, facts, amount, today)})
    loans = _loans(user)
    loan = next((row for row in loans if str(row.pk) == asked["loan"]), None) if asked["loan"] else next(iter(loans), None)
    from apps.loans.services.foreclosure_planner import closing_facts
    return {"question": f"Should I prepay my {_name(loan)}?" if loan else "Should I prepay my loan?", "loan": str(loan.pk) if loan else asked["loan"],
            **prepay(facts, loan, amount, Decimal(asked["expected"]) if asked["expected"] else None, closing_facts(user, loan) if loan else None, today=today)}


PREPAY = re.compile(r"\b(?:prepay|pre-pay|part[\s-]pay(?:ment)?|pay\s+off|foreclose|close\s+(?:my|our|the|this))\b", re.I)
SHOULD = re.compile(r"\b(?:should|shall|better|worth|good idea|wise)\b", re.I)
PERCENT = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*(?:%|per\s?cent)", re.I)
INVEST = re.compile(r"\b(?:invest\w*|earn\w*|returns?|fds?|deposits?|funds?|sips?|shares?|stocks?|ppf|nps)\b", re.I)


def _return_said(query):
    """The yearly return the person named for investing. A rate said nearer to the loan is the loan's own, which is on record."""
    near = lambda rate, words: min((abs(word.start() - rate.start()) for word in words), default=1000)
    invest, loans = list(INVEST.finditer(query)), list(re.finditer(r"\bloans?\b", query, re.I))
    return next((rate[1] for rate in PERCENT.finditer(query) if near(rate, invest) < near(rate, loans)), None)


def prepay_answer(user, query):
    """"Should I prepay my loan or invest at 10%?" in chat: the Recommendations page's card, in words. Nothing is saved."""
    if not (isinstance(query, str) and len(query) <= 300 and SHOULD.search(query) and PREPAY.search(query) and re.search(r"\bloans?\b", query, re.I)
            and re.search(r"\b(?:i|my|our|we)\b", query, re.I)):
        return None
    amount, unsure = price_in(PERCENT.sub(" ", query))
    if unsure:
        return affordability.reply(affordability.facts(user)) | {"grounding": "canonical_prepay", "answer": unsure}
    named = next((loan for loan in _loans(user) if re.search(rf"\b{re.escape(loan.loan_type)}\b", query, re.I)
                  or (loan.lender and re.search(rf"\b{re.escape(loan.lender.split()[0])}\b", query, re.I))), None)
    if named is None and (kind := re.search(r"\b(home|car|personal|education|business)\s+loan\b", query, re.I)):
        return dict(provider="local_evidence", classification="owner_recorded_fact", financial_authority=False, grounding="canonical_prepay", sources=[], narrative_withheld=False, context_omitted=0,
                    memory_retrieval_available=None, answer=f"You have no confirmed rupee {kind[1].lower()} loan that is still running. Add or confirm it on Loans, then ask again.")
    try:
        asked = _checked(user, {"kind": "prepay", "loan": named and str(named.pk), "amount": amount, "expected": _return_said(query)})
    except ReminderError:
        return None
    facts = affordability.facts(user)
    card = build(user, asked, facts)
    lines = [card["question"], card["recommendation"], *card["calculation"], *(["Still missing: " + " ".join(card["missing"])] if card["missing"] else []),
             *(["Check first: " + " ".join(card["verify"])] if card["verify"] else []),
             "From your own records [canonical-finance]. It is a guide, not advice, and ALFRED pays nothing. The options are side by side on Recommendations."]
    return affordability.reply(facts) | {"grounding": "canonical_prepay", "answer": " ".join(lines)}


def _entry(rows, identity):
    if not isinstance(identity, str) or identity not in rows:
        raise ReminderError("That decision is no longer in your list.")
    return rows[identity]


def page(user, today):
    """Every kept card, newest first. One still in play is worked out again, to name the figures that changed since."""
    data, facts, cards = load(user), affordability.facts(user, today), []
    for key, row in data["decisions"].items():
        changed = []
        if row["state"] in ("open", "seen") and not row["replaced_by"]:
            before, now = ({item["name"]: item["value"] for item in card["inputs"]} for card in (row["card"], build(user, row["asked"], facts, today)))
            changed = [name for name in {**before, **now} if now.get(name) != before.get(name)]
        cards.append({"id": key, **row, "changed": changed})
    return {"revision": data["revision"], "cards": sorted(cards, key=lambda row: row["made_at"], reverse=True),
            "loans": [{"id": str(loan.pk), "name": _name(loan)} for loan in _loans(user)]}


def change(user, action, fields, revision):
    """One change from the page, checked against the list the person was looking at, so an older window or a slow
    recalculation can never write over a newer choice."""
    from django.utils import timezone
    if not isinstance(fields, dict) or type(revision) is not int:
        raise ReminderError("Use the page's own fields.")
    now, asked, old = timezone.localtime(), None, None
    if action == "ask":
        asked = _checked(user, fields)
    elif action == "recalculate":
        old = fields.get("id")
        asked = _entry(load(user)["decisions"], old)["asked"]
    if asked:  # worked out before the vault opens for the change, because the sums read the vault too
        card = build(user, asked)
        if asked["kind"] == "prepay":
            asked = {**asked, "loan": card.pop("loan")}  # stays about this loan, even if a dearer one is added later
    with editing(user, revision) as data:
        rows = data["decisions"]
        if asked:
            if old and _entry(rows, old)["replaced_by"]:
                raise ReminderError("This decision was already worked out again.")
            if len(rows) >= LIMIT:
                raise ReminderError(f"This list holds up to {LIMIT} decisions. Remove one first.")
            identity = uuid4().hex[:12]
            rows[identity] = {"asked": asked, "card": card, "made_at": now.isoformat(), "state": "open", "choice": "", "chosen_on": "", "outcome": "", "done_on": "", "replaced_by": ""}
            if old:
                rows[old]["replaced_by"] = identity  # the old advice, and any choice made on it, stay as they were
            return
        row, today = _entry(rows, fields.get("id")), now.date().isoformat()
        if action == "remove":
            del rows[fields["id"]]
        elif action in ("acknowledge", "dismiss") and row["state"] in ("open", "seen"):
            row["state"] = "seen" if action == "acknowledge" else "dismissed"
        elif action == "choose" and row["state"] in ("open", "seen") and fields.get("option") in [option["key"] for option in row["card"]["options"]]:
            row.update(choice=fields["option"], chosen_on=today, state="seen")
        elif action == "done" and row["choice"] and row["state"] != "dismissed":
            row.update(state="done", outcome=_text(fields.get("outcome", ""), 300, "How it turned out"), done_on=row["done_on"] or today)
        else:
            raise ReminderError("This change is not possible for that decision.")
