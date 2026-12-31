"""Before a trip (ALFRED 3.0: L3-LIFE): food that ends while the person is away, what not to buy, and packing things already at home.

Read only, from the person's own trip, kitchen, shopping list and household list. Shown on the Travel page of the person who owns them
and nowhere else: it says when a home is empty and where things are kept, so it never goes to a notice, a phone push or an export.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from . import kitchen, meals
from .household import _about, _words, load

IDEAS = 5


def _meals_away(data, start, end):
    """(planned meals during the trip, the shopping words only those meals need)."""
    away, words, other = [], set(), set()
    for row in data["plan"].get("meals", {}).values():
        recipe = data["recipes"].get(row["recipe"])
        if recipe is None or row["cooked"]:
            continue
        inside = start <= row["on"] <= end
        (words if inside else other).update(kitchen._stems(part["name"]) for part in recipe["ingredients"])
        if inside:
            away.append({"on": row["on"], "name": recipe["name"]})
    return sorted(away, key=lambda row: (row["on"], row["name"])), words - other


def page(user, plan, today):
    """What to do at home before this trip; {"show": False} once it has begun, or without both dates."""
    from apps.mobility.services.travel.packing import _checklist
    from apps.mobility.services.travel.proactive import ACTIVE
    from .chat_reminders import listing_raw
    from .everyday import plain
    if plan.status not in ACTIVE or not plan.start_date or not plan.end_date or plan.start_date < today:
        return {"show": False}
    data, start, end = load(user), plan.start_date.isoformat(), plan.end_date.isoformat()
    stock = [row for row in data["pantry"].values() if Decimal(row["quantity"])]
    ending = sorted((row for row in stock if row["best_before"] and row["best_before"] <= end), key=lambda row: (row["best_before"], row["name"].lower()))
    said = lambda row: f"{kitchen._said(Decimal(row['quantity']), row['unit'])}, best before {date.fromisoformat(row['best_before']):%d %b %Y}"
    usable = {kitchen._stems(row["name"]): row["name"] for row in ending if row["best_before"] >= today.isoformat()}
    ideas = []
    for recipe in data["recipes"].values():
        uses = [usable[words] for words in dict.fromkeys(kitchen._stems(part["name"]) for part in recipe["ingredients"]) if words in usable]
        if uses and not meals.blocked(data, recipe):
            ideas.append({"name": recipe["name"], "uses": uses})
    away, only_away = _meals_away(data, start, end)
    skip = []
    for row in listing_raw(user).values():
        if row["kind"] != "list" or row["list"] != "shopping":
            continue
        words = kitchen._stems(plain(row["text"]))
        have = next((food for food in ending if kitchen._stems(food["name"]) == words), None)
        if have:
            skip.append({"name": row["text"], "why": f"you still have {said(have)}"})
        elif words in only_away:
            skip.append({"name": row["text"], "why": "only for a meal planned while you are away"})
    pack = [{"name": item["label"], "things": [{"name": thing["name"], "place": thing["place"]} for thing in data["things"].values() if _about(_words(item["label"]), thing["name"])]}
            for item in _checklist(plan)["items"] if not item["packed"]]
    return {"show": True, "start": start, "end": end, "undated": sum(not row["best_before"] for row in stock), "meals": away,
            "food": [{"name": row["name"], "text": said(row), "when": "past" if row["best_before"] < today.isoformat() else "before" if row["best_before"] < start else "away"} for row in ending],
            "ideas": sorted(ideas, key=lambda row: (-len(row["uses"]), row["name"].lower()))[:IDEAS], "skip": sorted(skip, key=lambda row: row["name"].lower()), "pack": [row for row in pack if row["things"]]}
