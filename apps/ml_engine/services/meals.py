"""Week plan and guests (ALFRED 3.0: L3-PLAN, L3-GUESTS): which of the person's own recipes on which day, and what to buy for them.

Part of the kitchen page and its encrypted list. Every sum is a fixed rule over the pantry; no model takes part. Planning
changes no stock: only "cooked it" does. What guests eat is about other people, so it is never sent, logged or put in a
notice, and it is deleted the day after the event.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from uuid import uuid4

from alfred_ai.services.currency import CURRENCY_CHOICES, money_text

from . import kitchen
from .chat_reminders import ReminderError
from .household import _amount, _day, _text, editing, load
from .kitchen import FORM, SAME, _find, _said, _stems, _whole, convert, scale
from .preferences import CHOICES, food_conflicts

AHEAD = timedelta(days=13)  # two weeks: food bought for later than that would not keep
KEPT = timedelta(days=14)
WEEK = timedelta(days=7)
LIMITS = {"meals": 60, "parties": 5, "guests": 20, "menu": 15, "costs": 20}
SPARE = ("0", "10", "20")
IDEAS = 8


def _meals(data):
    return data["plan"].setdefault("meals", {})


def _spare(data):
    return data["plan"].get("spare", "0")


def blocked(data, recipe, guests=None):
    """Why this dish may not be planned, or "". For the person: their allergies and food choices. With guests: everybody's
    allergies and every guest's diet; the host's own food choices do not decide what guests eat."""
    found = kitchen._allergies(data["card"], recipe)
    why = [f"your emergency card names {found}"] if found else []
    if guests is None and (choice := kitchen._choices(data, recipe)):
        why.append(f"your food choices exclude {choice}")
    guests = guests or []
    # Everybody's words and each diet once: thirty guests against every recipe one by one took half a minute.
    allergic = guests if kitchen._allergies({"allergies": " ".join(guest["allergies"] for guest in guests)}, recipe) else []
    against = {diet: ", ".join(dict.fromkeys(f"{food} ({rule})" for food, rule in food_conflicts({"diet": diet}, kitchen._foods(recipe)))) for diet in {guest["diet"] for guest in guests} - {""}}
    why += [f"{guest['name']} must not have {found}" for guest in allergic if (found := kitchen._allergies(guest, recipe))]
    why += [f"for {guest['name']}: {against[guest['diet']]}" for guest in guests if against.get(guest["diet"])]
    return "; ".join(why)


def _dishes(data, today):
    """Everything still to be cooked from today on, the earliest first: (day, what for, label, recipe, servings). A dish that is
    not safe for the people eating it is left out, so nobody is told to buy for it."""
    dishes = []
    for key, meal in _meals(data).items():
        recipe = data["recipes"].get(meal["recipe"])
        if recipe and not meal["cooked"] and meal["on"] >= today.isoformat() and not blocked(data, recipe):
            dishes.append((meal["on"], "week", recipe["name"], recipe, meal["servings"]))
    for key, party in data["parties"].items():
        for identity in party["menu"]:
            recipe = data["recipes"].get(identity)
            if recipe and party["on"] >= today.isoformat() and not blocked(data, recipe, party["guests"]):
                dishes.append((party["on"], key, party["name"], recipe, party["people"]))
    return sorted(dishes, key=lambda dish: dish[0])


def _needs(data, dishes):
    """(what each dish needs that the pantry does not have, what is left of each food). Stock goes to the earliest dish first
    and only while it is within its date; an amount in a unit that cannot be compared is a question, never a guess."""
    left = {key: Decimal(row["quantity"]) for key, row in data["pantry"].items()}
    extra, rows = 1 + Decimal(_spare(data)) / 100, []
    for on, source, label, recipe, servings in dishes:
        for item in recipe["ingredients"]:
            key, row = _find(data["pantry"], item["name"])
            measure, factor = SAME.get(item["unit"], (item["unit"], 1))
            line = {"on": on, "source": source, "label": label, "name": row["name"] if row else item["name"], "food": key or _stems(item["name"]) or item["name"], "measure": measure,
                    "need": None, "have": Decimal(0), "ask": ""}
            rows.append(line)
            there = row is not None and left[key] > 0
            if there and row["best_before"] and row["best_before"] < on:
                line["ask"], there = f"the {_said(left[key], row['unit'])} you have is past its date by {date.fromisoformat(on):%d %b}", False
            if not item["quantity"]:
                line["buy"] = not there
                continue
            need = scale(Decimal(item["quantity"]), item["unit"], item["spice"], recipe["servings"], servings) * extra
            line["need"] = need * factor
            if there and (inside := convert(need, item["unit"], row["unit"])) is None:
                line.update(measure=f"? {measure}", ask=f"you have {_said(left[key], row['unit'])}; ALFRED cannot compare that")
            elif there:
                taken = min(inside, left[key])
                left[key] -= taken
                line["have"] = line["need"] if taken == inside else convert(taken, row["unit"], item["unit"]) * factor
    return rows, left


def _amount_text(amount, measure):
    """Rounded up to what can be bought or measured: whole pieces, whole grams, quarter cups."""
    measure = measure.removeprefix("? ")
    unit, large = {"weight": ("g", "kg"), "volume": ("ml", "l")}.get(measure, (measure, None))
    step = Decimal(1) if large or unit in kitchen.COUNTED else Decimal("0.25")
    amount = (amount / step).to_integral_value(ROUND_CEILING) * step
    return _said(amount / 1000, large) if large and amount >= 1000 else _said(amount, unit)


def _to_buy(rows, listed=frozenset()):
    """These needs added up per food. Amounts that cannot be converted into each other stay side by side."""
    foods = {}
    for row in rows:
        food = foods.setdefault((row["food"], row["measure"].startswith("?")), {"name": row["name"], "sums": {}, "bare": False, "for": {}, "ask": []})
        if row["need"] is None:
            food["bare"] |= row["buy"]
        else:
            need, have = food["sums"].get(row["measure"], (Decimal(0), Decimal(0)))
            food["sums"][row["measure"]] = need + row["need"], have + row["have"]
        if row["need"] is None and row["buy"] or row["need"] is not None and row["need"] > row["have"]:
            food["for"][f"{row['label']}, {date.fromisoformat(row['on']):%d %b}"] = True
            food["ask"] += [row["ask"]] if row["ask"] and row["ask"] not in food["ask"] else []
    buy, check = [], []
    for (_, unsure), food in foods.items():
        short = {measure: need - have for measure, (need, have) in food["sums"].items() if need > have}
        if not short and not food["bare"]:
            continue
        have = [_amount_text_down(have, measure) for measure, (_, have) in food["sums"].items() if have]
        text = " + ".join(_amount_text(amount, measure) for measure, amount in short.items())
        (check if unsure else buy).append({"name": food["name"], "amount": text or "as needed", "shop": f"{food['name']} ({text})" if text else food["name"], "for": list(food["for"]),
            "why": "; ".join([f"planned {' + '.join(_amount_text(need, measure) for measure, (need, _) in food['sums'].items())}, {' + '.join(have)} of it from your pantry"] * bool(have) + food["ask"]),
            "listed": food["name"].lower() in listed})
    return sorted(buy, key=lambda row: row["name"].lower()), sorted(check, key=lambda row: row["name"].lower())


def _amount_text_down(amount, measure):
    unit, large = {"weight": ("g", "kg"), "volume": ("ml", "l")}.get(measure, (measure, None))
    return _said(amount / 1000, large) if large and amount >= 1000 else _said(amount, unit)


def _score(recipe, row, ending, near):
    """A dish out of 100, with each part and its reason, so the person sees why it is first."""
    count, taste, minutes = len(recipe["ingredients"]), recipe["taste"], [recipe[part] for part in ("prep_minutes", "cook_minutes")]
    ready = count - len(row["missing"]) - len(row["check"])
    uses = [f"{food['name']} by {date.fromisoformat(food['best_before']):%d %b}" for food in ending if any(_stems(item["name"]) == _stems(food["name"]) for item in recipe["ingredients"])]
    total = None if "" in minutes else sum(minutes)
    share = lambda part, of, most: int((Decimal(part * most) / of).quantize(Decimal(1), ROUND_HALF_UP))
    parts = [("Taste", 15 if taste == "" else share(taste, 5, 30), 30, f"you gave it {taste} of 5" if taste else "not rated yet, so half"),
             ("Uses food that ends within a week", 25 if uses else 0, 25, ", ".join(uses) or "nothing in it ends soon"),
             ("Already in your pantry", share(ready, count, 25), 25, f"{ready} of {count} ingredients"),
             ("Quick", 0 if total is None or total > 60 else 5 if total > 30 else 10, 10, "time not written" if total is None else f"{total} minutes"),
             ("Something different", 0 if near else 10, 10, "already planned or cooked this week" if near else "not planned or cooked this week")]
    return {"id": row["id"], "name": recipe["name"], "score": sum(part[1] for part in parts), "parts": [dict(zip(("name", "points", "of", "why"), part)) for part in parts]}


def _timeline(party, recipes):
    """Worked back from serving. Dishes cook side by side and are all ready then; one person prepares them one after another,
    each before its own cooking starts."""
    serve = datetime.fromisoformat(f"{party['on']}T{party['at']}")
    timed = sorted((recipe for recipe in recipes if "" not in (recipe["prep_minutes"], recipe["cook_minutes"])), key=lambda recipe: recipe["cook_minutes"])
    steps, free = [(serve, 2, "Serve", 0)], serve
    for recipe in timed:
        start = serve - timedelta(minutes=recipe["cook_minutes"])
        if recipe["cook_minutes"]:
            steps.append((start, 1, f"Start cooking {recipe['name']}", recipe["cook_minutes"]))
        if recipe["prep_minutes"]:
            free = min(start, free) - timedelta(minutes=recipe["prep_minutes"])
            steps.append((free, 0, f"Prepare {recipe['name']}", recipe["prep_minutes"]))
    return ([{"on": at.date().isoformat(), "at": f"{at:%H:%M}", "text": text, "minutes": minutes} for at, _, text, minutes in sorted(steps, key=lambda step: step[:2])],
            [recipe["name"] for recipe in recipes if recipe not in timed])


def _party(data, key, party, rows, listed):
    spent = sum((Decimal(cost["amount"]) for cost in party["costs"]), Decimal(0))
    over = spent - Decimal(party["budget"]) if party["budget"] else None
    menu, cannot, choices = [], [], []
    for identity, recipe in data["recipes"].items():
        why = blocked(data, recipe, party["guests"])
        if identity in party["menu"]:
            menu.append({"id": identity, "name": recipe["name"], "why": why, "lines": [
                {"name": item["name"], "text": _said(scale(Decimal(item["quantity"]), item["unit"], item["spice"], recipe["servings"], party["people"]), item["unit"]) if item["quantity"] else "as needed"}
                for item in recipe["ingredients"]]})
        (cannot if why else choices).append({"id": identity, "name": recipe["name"], "why": why})
    steps, untimed = _timeline(party, [data["recipes"][dish["id"]] for dish in menu if not dish["why"]])
    buy, check = _to_buy([row for row in rows if row["source"] == key], listed)
    money = lambda amount: money_text(amount, party["currency"])
    return {"id": key, **party, "costs": [{**cost, "text": money(cost["amount"])} for cost in party["costs"]], "dishes": menu, "choices": choices, "cannot": cannot, "steps": steps if menu else [],
            "untimed": untimed, "buy": buy, "check": check, "spent_text": money(spent) if party["costs"] else "", "budget_text": money(party["budget"]) if party["budget"] else "",
            "left_text": "" if over is None else f"{money(over)} over the budget" if over > 0 else f"{money(-over)} left", "over": over is not None and over > 0}


def page(data, today, recipes, listed):
    """The week plan and the guest events for the kitchen page. `recipes` are the page's own rows, already matched to the pantry."""
    rows, left = _needs(data, _dishes(data, today))
    until, days, late, near = (today + AHEAD).isoformat(), {}, [], set()
    for key, meal in sorted(_meals(data).items(), key=lambda pair: (pair[1]["on"], pair[0])):
        recipe = data["recipes"].get(meal["recipe"])
        if recipe is None:
            continue
        if abs(date.fromisoformat(meal["on"]) - today) <= WEEK:
            near.add(meal["recipe"])
        shown = {"id": key, **meal, "name": recipe["name"], "why": "" if meal["cooked"] else blocked(data, recipe)}
        if meal["on"] >= today.isoformat():
            days.setdefault(meal["on"], []).append(shown)
        elif not meal["cooked"]:
            late.append(shown)
    ending = sorted((row for key, row in data["pantry"].items() if left[key] > 0 and row["best_before"] and today.isoformat() <= row["best_before"] <= (today + WEEK).isoformat()),
                    key=lambda row: row["best_before"])
    ideas = [_score(data["recipes"][row["id"]], row, ending, row["id"] in near) for row in recipes if not row["allergy"] and not row["choice"]]
    buy, check = _to_buy([row for row in rows if row["on"] <= until], listed)
    return {"today": today.isoformat(), "until": until, "days": [{"on": on, "meals": meals} for on, meals in days.items()], "late": late, "spare": _spare(data), "buy": buy, "check": check,
            "ideas": sorted(ideas, key=lambda idea: (-idea["score"], idea["name"].lower()))[:IDEAS],
            "left_out": [{"name": row["name"], "why": row["allergy"] or row["choice"]} for row in recipes if row["allergy"] or row["choice"]],
            "parties": [_party(data, key, party, rows, listed) for key, party in sorted(data["parties"].items(), key=lambda pair: (pair[1]["on"], pair[1]["at"]))]}


def forget(user, today):
    """Guests' names, diets and allergies go the day after the event, with the event itself."""
    if any(party["on"] < today.isoformat() for party in load(user)["parties"].values()):
        with editing(user) as data:
            data["parties"] = {key: party for key, party in data["parties"].items() if party["on"] >= today.isoformat()}


def _rows(value, names, limit, name):
    if not isinstance(value, list) or not all(isinstance(row, dict) and set(row) == set(names) for row in value):
        raise ReminderError(FORM)
    if len(value) > limit:
        raise ReminderError(f"{name}: up to {limit}.")
    return value


def _event(fields, today):
    if set(fields) != {"name", "on", "at", "people", "guests", "budget", "currency", "costs"}:
        raise ReminderError(FORM)
    guests = [{"name": _text(row["name"], 40, "Guest", required=True), "diet": row["diet"], "allergies": _text(row["allergies"], 200, "Allergies")} for row in _rows(fields["guests"], ("name", "diet", "allergies"), LIMITS["guests"], "Guests")]
    if any(guest["diet"] not in ("", *CHOICES["diet"]) for guest in guests) or fields["currency"] not in [code for code, _ in CURRENCY_CHOICES]:
        raise ReminderError(FORM)
    on, people = _day(fields["on"], "Day", required=True), _whole(fields["people"], 1, 100, "People eating")
    if on < today.isoformat():
        raise ReminderError("Choose today or a later day.")
    if not isinstance(fields["at"], str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", fields["at"]):
        raise ReminderError("Serve at: choose a time.")
    if not people or people < len(guests):
        raise ReminderError("People eating: count everybody, yourself and the guests named here included.")
    return {"name": _text(fields["name"], 60, "Name", required=True), "on": on, "at": fields["at"], "people": people, "guests": guests, "currency": fields["currency"],
            "budget": _amount(fields["budget"]) if fields["budget"] not in ("", None) else "",
            "costs": [{"name": _text(row["name"], 60, "Cost", required=True), "amount": _amount(row["amount"])} for row in _rows(fields["costs"], ("name", "amount"), LIMITS["costs"], "Costs")]}


ACTIONS = ("plan_meal", "drop_meal", "spare", "save_party", "party_menu", "remove_party")


def change(data, action, fields, today):
    """One planning change on the list the kitchen page has open."""
    meals, parties = _meals(data), data["parties"]
    identity = fields.pop("id", None)
    rows = parties if "party" in action else meals
    if identity is None and action in ("drop_meal", "party_menu", "remove_party") or identity is not None and (not isinstance(identity, str) or identity not in rows):
        raise ReminderError("That entry is no longer in your list.")
    if action == "spare":
        if set(fields) != {"percent"} or fields["percent"] not in SPARE:
            raise ReminderError(FORM)
        data["plan"]["spare"] = fields["percent"]
    elif action == "plan_meal":
        if identity is not None or set(fields) != {"on", "recipe", "servings"}:
            raise ReminderError(FORM)
        recipe = data["recipes"].get(fields["recipe"]) if isinstance(fields["recipe"], str) else None
        if recipe is None:
            raise ReminderError("Choose one of your recipes.")
        on = _day(fields["on"], "Day", required=True)
        if not today.isoformat() <= on <= (today + AHEAD).isoformat():
            raise ReminderError(f"Choose a day from today to {today + AHEAD:%d %b}.")
        if why := blocked(data, recipe):
            raise ReminderError(f"{recipe['name']} was not planned: {why}.")
        for key in [key for key, meal in meals.items() if meal["on"] < (today - KEPT).isoformat()]:
            del meals[key]
        if len(meals) >= LIMITS["meals"]:
            raise ReminderError(f"The plan holds up to {LIMITS['meals']} meals. Remove one first.")
        meals[uuid4().hex[:12]] = {"on": on, "recipe": fields["recipe"], "servings": _whole(fields["servings"], 1, 100, "Servings") or recipe["servings"], "cooked": False}
    elif action == "save_party":
        event = _event(fields, today)
        if identity is None and len(parties) >= LIMITS["parties"]:
            raise ReminderError(f"This list holds up to {LIMITS['parties']} events. Remove one first.")
        parties[identity or uuid4().hex[:12]] = {**event, "menu": parties[identity]["menu"] if identity else []}
    elif action == "party_menu":
        menu, party = fields.get("menu"), parties[identity]
        if set(fields) != {"menu"} or not isinstance(menu, list) or not all(isinstance(key, str) and key in data["recipes"] for key in menu):
            raise ReminderError("Choose dishes from your recipes.")
        if len(menu := list(dict.fromkeys(menu))) > LIMITS["menu"]:
            raise ReminderError(f"A menu holds up to {LIMITS['menu']} dishes.")
        for key in menu:
            if why := blocked(data, data["recipes"][key], party["guests"]):
                raise ReminderError(f"{data['recipes'][key]['name']} cannot be on this menu: {why}.")
        party["menu"] = menu
    elif fields:
        raise ReminderError(FORM)
    else:
        del rows[identity]


def cooked(data, identity, recipe):
    meal = _meals(data).get(identity) if isinstance(identity, str) else None
    if meal is None or meal["cooked"] or meal["recipe"] != recipe:
        raise ReminderError("That meal is no longer in your plan.")
    meal["cooked"] = True


def dropped(data, recipe):
    """A removed recipe leaves the plan and every menu."""
    data["plan"]["meals"] = {key: meal for key, meal in _meals(data).items() if meal["recipe"] != recipe}
    for party in data["parties"].values():
        party["menu"] = [key for key in party["menu"] if key != recipe]


def shop(user, fields, today):
    """Put everything missing for the dishes planned up to that day on the shopping list, with the amounts."""
    from .everyday import add_to_list
    if set(fields) != {"until"}:
        raise ReminderError(FORM)
    until, data = _day(fields["until"], "Day", required=True), load(user)
    buy, _ = _to_buy([row for row in _needs(data, _dishes(data, today))[0] if row["on"] <= until])
    if not buy:
        raise ReminderError("Nothing is missing for what you planned.")
    add_to_list(user, "shopping", [row["shop"] for row in buy])
