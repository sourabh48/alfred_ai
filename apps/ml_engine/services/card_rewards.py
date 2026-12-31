"""Card points and the best card for a planned purchase (ALFRED 3.0: L3-REWARDS).

Every rule and value is what the person typed from their own card's terms, with its date; ALFRED looks nothing up. A card that
carries a balance is left out, because interest on new spending costs far more than any reward. Kept in the encrypted
household list by card; the cards themselves stay the Credit Card accounts.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from alfred_ai.services.currency import money_text

from .bills import _number
from .chat_reminders import ReminderError
from .household import LEAD, _amount, _day, editing, load

URL = "/loans/#creditCardSection"
SPENDS = {"groceries": "Groceries", "dining": "Eating out", "fuel": "Fuel", "travel": "Travel", "online": "Online shopping", "utilities": "Bills and utilities", "other": "Everything else"}
POINTS = {"points", "value", "points_on", "expires_on"}
RULE = {"spend", "back", "per", "cap", "on"}
CENT = Decimal("0.01")


def _cards(user):
    from apps.expenses.models import BankAccount
    return {str(card.pk): card for card in BankAccount.objects.filter(user=user, account_type="credit", is_active=True).in_rupee_totals().order_by("bank_name", "id")}


def _plain(value):
    return f"{Decimal(value).normalize():,f}"


def _worth(row):
    return (Decimal(row["points"]) * Decimal(row["value"])).quantize(CENT, rounding=ROUND_HALF_UP) if row.get("points") and row.get("value") else None


def page(user, today):
    data = load(user)
    out = []
    for key, card in _cards(user).items():
        row = data["rewards"].get(key, {})
        worth = _worth(row)
        rules = [{**rule, "spend_text": SPENDS[rule["spend"]], "text": f"{_plain(rule['back'])} points for every ₹{_plain(rule['per'])}" + (f", up to {_plain(rule['cap'])} points a month" if rule["cap"] else "")}
                 for rule in sorted(row.get("rules", []), key=lambda rule: list(SPENDS).index(rule["spend"]))]
        out.append({"id": key, "name": card.display_name, **{name: row.get(name, "") for name in POINTS}, "worth_text": "" if worth is None else money_text(worth),
                    "days": (date.fromisoformat(row["expires_on"]) - today).days if row.get("expires_on") else None, "rules": rules})
    return {"revision": data["revision"], "cards": out, "spends": [{"id": key, "name": name} for key, name in SPENDS.items()]}


def change(user, action, fields, revision):
    if not isinstance(fields, dict) or type(revision) is not int or not all(isinstance(value, str) for value in fields.values()):
        raise ReminderError("Use the points form's own fields.")
    fields, cards = dict(fields), _cards(user)
    if (key := fields.pop("card", None)) not in cards:
        raise ReminderError("Choose one of your own cards.")
    with editing(user, revision) as data:
        rewards = data["rewards"]
        for gone in set(rewards) - set(cards):
            del rewards[gone]  # the card is closed or no longer in ALFRED
        row = rewards.setdefault(key, {"rules": []})
        if action == "save_points" and set(fields) == POINTS:
            row.update(points=_number(fields["points"], "Points", 2), value=_number(fields["value"], "Worth of one point", 4) if fields["value"] else "",
                       points_on=_day(fields["points_on"], "Balance as of", required=True), expires_on=_day(fields["expires_on"], "Points expire on"))
        elif action == "save_rule" and set(fields) == RULE and fields["spend"] in SPENDS:
            rule = {"spend": fields["spend"], "back": _number(fields["back"], "Points", 2), "per": _amount(fields["per"]), "cap": _number(fields["cap"], "Most points a month", 2) if fields["cap"] else "",
                    "on": _day(fields["on"], "Date of these terms", required=True)}
            row["rules"] = [old for old in row["rules"] if old["spend"] != rule["spend"]] + [rule]
        elif action == "remove_rule" and set(fields) == {"spend"} and any(old["spend"] == fields["spend"] for old in row["rules"]):
            row["rules"] = [old for old in row["rules"] if old["spend"] != fields["spend"]]
        else:
            raise ReminderError("Use the points form's own fields.")


def compare(user, amount, spend, today):
    """What each card gives back on one rupee purchase, best first, with the sums; what cannot be ranked comes last with the reason."""
    from apps.loans.models import CreditCardStatement
    from apps.loans.services.credit_cards import age_note, assess
    if spend not in SPENDS:
        raise ReminderError("Choose what the purchase is.")
    amount, rewards, out = Decimal(_amount(amount)), load(user)["rewards"], []
    for key, card in _cards(user).items():
        row, notes = rewards.get(key, {}), []
        rules = {rule["spend"]: rule for rule in row.get("rules", [])}
        rule, value = rules.get(spend) or rules.get("other"), None
        latest = CreditCardStatement.objects.filter(user=user, card=card).order_by("-statement_date", "-id").first()
        line = {"id": key, "name": card.display_name, "value": None, "steps": "", "notes": notes}
        out.append(line)
        if latest and (old := age_note(latest, today=today)):
            notes.append(old)
        if latest and assess(latest, today=today)["status"] in ("revolving", "missed"):
            notes.append("Left out: this card carries an unpaid balance, so a new purchase is charged interest from the first day. Clear it first.")
            continue
        if rule is None:
            notes.append(f"No rule typed for {SPENDS[spend].lower()}.")
            continue
        parts = (amount / Decimal(rule["per"])).to_integral_value(rounding=ROUND_DOWN)
        points = parts * Decimal(rule["back"])
        steps = f"{money_text(amount)} ÷ {money_text(rule['per'])} = {parts:f} full parts × {_plain(rule['back'])} = {_plain(points)} points"
        if rule["cap"]:
            if points > Decimal(rule["cap"]):
                points = Decimal(rule["cap"])
                steps += f", held at {_plain(points)} by the monthly limit"
            notes.append("ALFRED does not know how much of the monthly limit you have used already.")
        if row.get("value"):
            value = (points * Decimal(row["value"])).quantize(CENT, rounding=ROUND_HALF_UP)
            steps += f" × ₹{_plain(row['value'])} = {money_text(value)}"
        else:
            notes.append("Not ranked: type what one point is worth.")
        if latest is None:
            notes.append("No statement is recorded, so ALFRED cannot tell whether this card carries a balance.")
        notes.append(f"{'Rule' if rule['spend'] == spend else 'Rule for everything else'} from the terms of {date.fromisoformat(rule['on']):%d %b %Y}; check that it still holds.")
        line.update(value=value, steps=steps + ".")
    out.sort(key=lambda line: (line["value"] is None, -(line["value"] or 0), line["name"]))
    best = [line["name"] for line in out if line["value"] and line["value"] == out[0]["value"]]
    text = f"{' and '.join(best)} {'give' if len(best) > 1 else 'gives'} most back: {money_text(out[0]['value'])}." if best else "No card can be named: " + (
        "none gives anything back on this." if any(line["value"] is not None for line in out) else "add its rule and what a point is worth." if out else "you have no rupee credit card in ALFRED.")
    return {"text": text, "reminder": "This only picks the card. It is money back only on something you were buying anyway, and only if you pay the full bill on time.",
            "cards": [{**line, "value": None if line["value"] is None else str(line["value"]), "value_text": "" if line["value"] is None else money_text(line["value"]), "best": bool(line["value"]) and line["value"] == out[0]["value"]} for line in out]}


def _expiring(user, rewards):
    cards = _cards(user) if any(row.get("expires_on") for row in rewards.values()) else {}
    return [(key, cards[key].display_name, row) for key, row in rewards.items() if key in cards and row.get("expires_on") and Decimal(row["points"])]


def endings(user, rewards):
    return [{"name": f"{name}: {_plain(row['points'])} points", "what": "Expires", "on": row["expires_on"], "url": URL} for _, name, row in _expiring(user, rewards)]


def due_items(user, today):
    from .task_bots import _item
    items = []
    for key, name, row in _expiring(user, load(user)["rewards"]):
        day, worth = date.fromisoformat(row["expires_on"]), _worth(row)
        if today <= day <= today + LEAD:
            items.append(_item(f"points:{key}:{row['expires_on']}", f"{_plain(row['points'])} points on {name} expire {day:%d %b %Y}",
                               (f"Worth about {money_text(worth)} at the value you typed. " if worth else "") + "Use them for something you need anyway; they are no reason to buy more.", URL))
    return items
