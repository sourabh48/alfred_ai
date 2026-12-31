"""Life events (ALFRED 3.0: L3-LIFE): a move, a wedding, a child, a course, repairs, retirement, with its costs, date and checklist.

Only the person creates one. ALFRED never infers one from age, sex, family or spending, and offers none. Kept in the encrypted household
vault, shown only on this page: no notice, phone push or online lookup. A linked savings goal is read, never changed.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from uuid import uuid4

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE, money_text

from .chat_reminders import ReminderError
from .household import _amount, _day, _text, editing, load

KINDS = {"moving": "Moving home", "wedding": "Wedding", "child": "A child", "study": "Study", "repairs": "Home repairs", "retirement": "Retirement", "other": "Something else"}
LIMITS = {"events": 20, "costs": 40, "steps": 40}
FORM = "Use the event form's own fields."


def _goals(user):
    from apps.budgets.models import SavingsGoal
    return {str(goal.pk): goal for goal in SavingsGoal.objects.filter(user=user)}


def _event(user, fields, rows, identity):
    old = rows.get(identity)
    if set(fields) != {"kind", "name", "on", "currency", "goal"} or fields["kind"] not in list(KINDS) or fields["currency"] not in [code for code, _ in CURRENCY_CHOICES] or not isinstance(fields["goal"], str):
        raise ReminderError(FORM)
    if old and fields["currency"] != old["currency"] and any(cost["amount"] for cost in old["costs"]):
        raise ReminderError("The costs here are in another currency. Remove them first.")
    if fields["goal"]:
        if fields["goal"] not in _goals(user):
            raise ReminderError("Choose one of your savings goals.")
        if taken := next((row["name"] for key, row in rows.items() if key != identity and row["goal"] == fields["goal"]), None):
            raise ReminderError(f"That goal already belongs to {taken}. One goal cannot pay for two events.")
    return {"kind": fields["kind"], "name": _text(fields["name"], 80, "Name", required=True), "on": _day(fields["on"], "Date"), "currency": fields["currency"], "goal": fields["goal"],
            "costs": old["costs"] if old else [], "steps": old["steps"] if old else []}


def _money(row, goal, today):
    """The costs added up, and what the linked goal still lacks for them. Two currencies are never compared."""
    from apps.budgets.money import goal_progress
    money = lambda amount: money_text(amount, row["currency"])
    total, open_costs = sum((Decimal(cost["amount"]) for cost in row["costs"] if cost["amount"]), Decimal(0)), [cost["name"] for cost in row["costs"] if not cost["amount"]]
    least = "at least " if open_costs else ""
    text = f"{least}{money(total)}" if total else ""
    if not row["goal"]:
        return text, open_costs, ""
    if goal is None:
        return text, open_costs, "The savings goal you linked is no longer there."
    if (goal.currency or RUPEE) != row["currency"]:
        return text, open_costs, f"Your goal {goal.name} is in another currency, so ALFRED does not compare them."
    if not total:
        return text, open_costs, f"Your goal {goal.name} has {money(goal.saved_amount)} saved. Add costs to compare."
    on = date.fromisoformat(row["on"]) if row["on"] else None
    found = goal_progress(total, goal.saved_amount, on, today)
    said = f"Your goal {goal.name} has {money(goal.saved_amount)} saved: " + (f"{least}{money(found['remaining'])} still to save" if found["remaining"] else "enough for the costs you know so far" if open_costs else "enough for these costs")
    if found["monthly_needed"]:
        said += f", {least}{money(found['monthly_needed'])} a month until {on:%d %b %Y}"
    if goal.target_amount != total:
        said += f". The goal itself is set to {money(goal.target_amount)}"
    return text, open_costs, said + "."


def page(user, today):
    data, goals, rows = load(user), _goals(user), []
    for key, row in data["events"].items():
        total, open_costs, saving = _money(row, goals.get(row["goal"]), today)
        rows.append({"id": key, **row, "kind_text": KINDS[row["kind"]], "days": (date.fromisoformat(row["on"]) - today).days if row["on"] else None, "total": total, "unknown": open_costs, "saving": saving,
                     "costs": [{**cost, "text": money_text(cost["amount"], row["currency"]) if cost["amount"] else "not known"} for cost in row["costs"]]})
    return {"revision": data["revision"], "events": sorted(rows, key=lambda row: (row["on"] or "9999", row["name"].lower())), "goals": [{"id": key, "name": goal.name} for key, goal in goals.items()]}


ACTIONS = {"save_event": None, "remove_event": set(), "add_cost": {"name", "amount"}, "remove_cost": {"cost"}, "add_step": {"text"}, "set_step": {"step", "done"}, "remove_step": {"step"}}


def change(user, action, fields, revision):
    if not isinstance(fields, dict) or type(revision) is not int or action not in ACTIONS:
        raise ReminderError(FORM)
    fields = dict(fields)
    with editing(user, revision) as data:
        rows, identity = data["events"], fields.pop("id", None)
        if (identity is not None or action != "save_event") and (not isinstance(identity, str) or identity not in rows):
            raise ReminderError("That event is no longer in your list.")
        if action == "save_event":
            if identity is None and len(rows) >= LIMITS["events"]:
                raise ReminderError(f"This list holds up to {LIMITS['events']} events. Remove one first.")
            rows[identity or uuid4().hex[:12]] = _event(user, fields, rows, identity)
            return
        if set(fields) != ACTIONS[action]:
            raise ReminderError(FORM)
        if action == "remove_event":
            del rows[identity]
            return
        part = "costs" if action.endswith("cost") else "steps"
        lines = rows[identity][part]
        if action.startswith("add"):
            if len(lines) >= LIMITS[part]:
                raise ReminderError(f"One event holds up to {LIMITS[part]} {'costs' if part == 'costs' else 'things to do'}. Remove one first.")
            lines.append({"id": uuid4().hex[:12], **({"name": _text(fields["name"], 80, "Cost", required=True), "amount": _amount(fields["amount"]) if fields["amount"] not in ("", None) else ""}
                                                     if part == "costs" else {"text": _text(fields["text"], 160, "Thing to do", required=True), "done": False})})
            return
        line = next((line for line in lines if line["id"] == fields[part[:-1]]), None)
        if line is None:
            raise ReminderError("That line is no longer in your list.")
        if action == "set_step":
            if type(fields["done"]) is not bool:
                raise ReminderError(FORM)
            line["done"] = fields["done"]
        else:
            lines.remove(line)
