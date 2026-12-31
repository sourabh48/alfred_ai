"""Kitchen (ALFRED 3.0: L3-PANTRY, L3-CHEF, first release): what is in the kitchen, and the person's own recipes.

Kept in the encrypted household vault and never sent anywhere. A quantity changes only through a movement (bought, used,
wasted, corrected) and never goes below zero. No model reads this or does the arithmetic: scaling and matching are fixed rules.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from uuid import uuid4

from django.utils import timezone

from . import household
from .chat_reminders import ReminderError
from .household import WORD, _day, _text, editing, load
from .preferences import food_conflicts

URL = "/household/kitchen/"
LIMITS = {"pantry": 300, "recipes": 150}
HISTORY = 10
SOON = timedelta(days=3)
UNITS = {"g": ("g", "g"), "kg": ("kg", "kg"), "ml": ("ml", "ml"), "l": ("litre", "litres"), "piece": ("piece", "pieces"), "packet": ("packet", "packets"),
         "bottle": ("bottle", "bottles"), "tin": ("tin", "tins"), "cup": ("cup", "cups"), "tbsp": ("tbsp", "tbsp"), "tsp": ("tsp", "tsp"), "pinch": ("pinch", "pinches")}
SAME = {"g": ("weight", 1), "kg": ("weight", 1000), "ml": ("volume", 1), "l": ("volume", 1000)}  # only these convert, and exactly
COUNTED = ("piece", "packet", "bottle", "tin")
KINDS = ("bought", "used", "wasted", "corrected")
CAUSES = ("went bad", "bought too much", "cooked too much", "stored badly", "not liked", "forgotten", "damaged", "other")
FORM = "Use the kitchen form's own fields."

_UNIT = {"g": r"g|gms?|grams?", "kg": r"kgs?|kilos?|kilograms?", "ml": r"ml|millilit(?:re|er)s?", "l": r"l|lit(?:re|er)s?", "packet": r"packets?|packs?",
         "bottle": r"bottles?", "tin": r"tins?|cans?", "dozen": r"dozen", "piece": r"pieces?"}
BOUGHT = re.compile(r"^(?:i|we)(?:'ve|\s+have)?\s+(?:just\s+)?(?:bought|purchased)\s+(?P<list>.+?)(?:\s+(?:today|just\s+now))?$", re.I)
_AT_HOME = r"(?:(?P<home>\s+in\s+(?:the|my|our)\s+(?:kitchen|pantry|fridge|freezer))|\s+at\s+home)"
HAVE = re.compile(r"^(?:(?:do|have)\s+(?:we|i)\s+(?:have|got)|(?:is|are)\s+there|are\s+we\s+out\s+of|how\s+(?:much|many))\s+(?:(?:any|some|enough|more|an?|the)\s+){0,2}(?P<what>[^?!.,]{2,60}?)"
                  rf"(?:\s+(?:do\s+(?:we|i)\s+have|have\s+(?:we|i)\s+got|is\s+there|are\s+there|is\s+left|are\s+left))?(?:\s+(?:left|now))?{_AT_HOME}?(?:\s+now)?$", re.I)
LOW = re.compile(rf"^(?:what(?:'s|\s+is|\s+are\s+we|\s+am\s+i)|are\s+we|is\s+anything)\s+(?:running\s+(?:low|out)|out\s+of)(?:\s+(?:on|of))?(?:\s+anything)?(?:{_AT_HOME}|\s+(?:now|today|right\s+now))?$", re.I)
NOT_BOUGHT = re.compile(r"\b(?:for|at|from|on|in|to|with|worth|yesterday|last|rs|rupees?|inr|shares?|units?|stocks?|gold|silver|petrol|diesel|cng|fuel|paint|cement|fabric|cloth|land)\b", re.I)


def _plain(number):
    text = format(number, "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


def _said(number, unit):
    return f"{_plain(number)} {UNITS[unit][number != 1]}"


def _quantity(value, name, *, zero=False, places="0.001"):
    try:
        number = Decimal(str(value).strip())
        if number.is_finite() and (number > 0 or (zero and number == 0)) and number < 1000000 and number == number.quantize(Decimal(places)):
            return number + 0  # never "-0"
    except InvalidOperation:
        pass
    raise ReminderError(f"{name}: write a number {'from' if zero else 'above'} zero, like 2 or 0.5.")


def _unit(value):
    if value not in UNITS:
        raise ReminderError("Choose a unit from the list.")
    return value


def convert(number, unit, to):
    """The same amount in another unit, or None: grams and kilograms, millilitres and litres; nothing else is guessed."""
    if unit == to:
        return number
    if unit not in SAME or to not in SAME or SAME[unit][0] != SAME[to][0]:
        return None
    return number * SAME[unit][1] / SAME[to][1]


@lru_cache(8192)  # every ingredient is compared with every food, so full lists ask for the same words a million times
def _stem(word):
    return re.sub(r"y$", "i", re.sub(r"(?:es|s|e)$", "", word))  # tomato and tomatoes, chilli and chillies, berry and berries


@lru_cache(8192)
def _stems(text):
    return frozenset(_stem(word) for word in WORD.findall(text.lower()))


def _find(pantry, name):
    """The one entry with the same name. Never "milk" for "coconut milk"."""
    wanted = _stems(name)
    return next(((key, row) for key, row in pantry.items() if wanted and _stems(row["name"]) == wanted), (None, None))


def _move(row, kind, amount, unit, note=""):
    """The only way a quantity changes."""
    change, before = convert(amount, unit, row["unit"]), Decimal(row["quantity"])
    if change is None:
        raise ReminderError(f"{row['name']} is kept in {UNITS[row['unit']][1]}. Give the amount in {UNITS[row['unit']][1]}.")
    after = change if kind == "corrected" else before + change if kind == "bought" else before - change
    if after < 0:
        raise ReminderError(f"Only {_said(before, row['unit'])} of {row['name']} is in your list. Correct the amount first if there is more.")
    if after >= 1000000:
        raise ReminderError("That is more than this list can hold.")
    row["quantity"] = _plain(after)
    if not after:
        row["best_before"] = row["opened_on"] = ""  # those dates were about what is now gone
    row["history"] = [{"on": timezone.localdate().isoformat(), "kind": kind, "amount": _plain(amount), "unit": unit, "note": note}, *row["history"]][:HISTORY]


def _new(pantry, name, unit):
    if len(pantry) >= LIMITS["pantry"]:
        raise ReminderError(f"This list holds up to {LIMITS['pantry']} entries. Remove one first.")
    row = pantry[uuid4().hex[:12]] = {"name": name, "quantity": "0", "unit": unit, "place": "", "best_before": "", "opened_on": "", "low_at": "", "history": []}
    return row


def _save_item(pantry, identity, fields):
    details = {"name", "place", "best_before", "opened_on", "low_at"}
    if set(fields) != (details if identity else details | {"quantity", "unit"}):
        raise ReminderError(FORM)
    name = _text(fields["name"], 60, "Name", required=True)
    values = {"name": name, "place": _text(fields["place"], 80, "Where it is"), "best_before": _day(fields["best_before"], "Best before"), "opened_on": _day(fields["opened_on"], "Opened on"),
              "low_at": _plain(_quantity(fields["low_at"], "Tell me when below")) if fields["low_at"] not in ("", None) else ""}
    same, _ = _find(pantry, name)
    if same and same != identity:
        raise ReminderError(f"{pantry[same]['name']} is already in your list. Use Update there to add to it.")
    if identity is None:
        unit, quantity = _unit(fields["unit"]), _quantity(fields["quantity"], "Amount", zero=True)
        row = _new(pantry, name, unit)
        _move(row, "corrected", quantity, unit, "first entry")
    else:
        row = pantry[identity]
    row.update(values)


def _move_item(row, fields):
    if set(fields) != {"kind", "amount", "unit", "cause", "best_before"} or fields["kind"] not in KINDS:
        raise ReminderError(FORM)
    kind, cause, dated = fields["kind"], fields["cause"], _day(fields["best_before"], "Best before")
    if kind == "wasted" and cause not in CAUSES:
        raise ReminderError("Choose why it was wasted.")
    _move(row, kind, _quantity(fields["amount"], "Amount", zero=kind == "corrected"), _unit(fields["unit"]), cause if kind == "wasted" else "")
    if kind == "bought" and dated:
        row["best_before"] = min(dated, row["best_before"] or dated)  # old and new stock together: the earlier date counts


def _whole(value, low, high, name):
    if value in ("", None):
        return ""
    if not re.fullmatch(r"[0-9]{1,4}", str(value)) or not low <= int(value) <= high:
        raise ReminderError(f"{name}: write a whole number from {low} to {high}.")
    return int(value)


def _recipe(fields):
    if set(fields) != {"name", "servings", "ingredients", "steps", "prep_minutes", "cook_minutes", "allergens", "notes", "taste"} \
            or not all(isinstance(fields[part], list) for part in ("ingredients", "steps")):
        raise ReminderError(FORM)
    if not 1 <= len(fields["ingredients"]) <= 40 or len(fields["steps"]) > 30:
        raise ReminderError("A recipe holds 1 to 40 ingredients and up to 30 steps.")
    rows = []
    for item in fields["ingredients"]:
        if not isinstance(item, dict) or set(item) != {"name", "quantity", "unit", "spice"} or type(item["spice"]) is not bool:
            raise ReminderError(FORM)
        rows.append({"name": _text(item["name"], 60, "Ingredient", required=True), "unit": _unit(item["unit"]), "spice": item["spice"],
                     "quantity": _plain(_quantity(item["quantity"], "Amount")) if item["quantity"] not in ("", None) else ""})  # blank: as much as needed
    servings = _whole(fields["servings"], 1, 100, "Servings")
    if not servings:
        raise ReminderError("Servings: write a whole number from 1 to 100.")
    return {"name": _text(fields["name"], 80, "Name", required=True), "servings": servings, "ingredients": rows,
            "steps": [_text(step, 300, "Step", required=True) for step in fields["steps"]],
            "prep_minutes": _whole(fields["prep_minutes"], 0, 2880, "Preparation"), "cook_minutes": _whole(fields["cook_minutes"], 0, 2880, "Cooking"),
            "allergens": _text(fields["allergens"], 200, "Allergens"), "notes": _text(fields["notes"], 500, "Notes"), "taste": _whole(fields["taste"], 1, 5, "Taste")}


def _cook(data, fields):
    """Take out exactly the amounts the person confirmed: all of them, or none. With `meal`, that planned meal is done too."""
    from . import meals
    if set(fields) - {"meal"} != {"recipe", "take"} or not isinstance(fields["take"], list) or not isinstance(fields["recipe"], str) or fields["recipe"] not in data["recipes"]:
        raise ReminderError("That recipe is no longer in your list.")
    if "meal" in fields:
        meals.cooked(data, fields["meal"], fields["recipe"])
    elif not fields["take"]:
        raise ReminderError("Nothing is chosen to take out of the pantry.")
    for item in fields["take"]:
        if not isinstance(item, dict) or set(item) != {"id", "amount"} or not isinstance(item["id"], str) or item["id"] not in data["pantry"]:
            raise ReminderError("Something on that list is no longer in your pantry.")
        row = data["pantry"][item["id"]]
        amount = _quantity(item["amount"], row["name"], places="0.000001")  # grams out of a kilogram bag stay exact
        _move(row, "used", amount, row["unit"], data["recipes"][fields["recipe"]]["name"])


def change(user, action, fields, revision):
    """One change from the page, checked against the list the person was looking at."""
    if not isinstance(fields, dict) or type(revision) is not int:
        raise ReminderError(FORM)
    from . import meals
    fields, today = dict(fields), timezone.localdate()
    if action == "shop_plan":
        return meals.shop(user, fields, today)
    if action == "shop":
        from .everyday import add_to_list
        names = fields.get("names")
        if set(fields) != {"names"} or not isinstance(names, list) or not 1 <= len(names) <= 40:
            raise ReminderError(FORM)
        add_to_list(user, "shopping", [_text(name, 60, "Name", required=True) for name in names])
        return
    if action not in ("save_item", "move_item", "remove_item", "save_recipe", "remove_recipe", "cooked", *meals.ACTIONS):
        raise ReminderError("This change is not supported.")
    with editing(user, revision) as data:
        if action == "cooked":
            return _cook(data, fields)
        if action in meals.ACTIONS:
            return meals.change(data, action, fields, today)
        part = "recipes" if action.endswith("recipe") else "pantry"
        identity, rows = fields.pop("id", None), data[part]
        if (identity is not None or not action.startswith("save")) and (not isinstance(identity, str) or identity not in rows):
            raise ReminderError("That entry is no longer in your list.")
        if action == "save_item":
            _save_item(rows, identity, fields)
        elif action == "move_item":
            _move_item(rows[identity], fields)
        elif action == "save_recipe":
            if identity is None and len(rows) >= LIMITS[part]:
                raise ReminderError(f"This list holds up to {LIMITS[part]} entries. Remove one first.")
            rows[identity or uuid4().hex[:12]] = _recipe(fields)
        elif fields:
            raise ReminderError(FORM)
        else:
            del rows[identity]
            if part == "recipes":
                meals.dropped(data, identity)


def scale(number, unit, spice, base, servings):
    """The amount for another number of servings. Spices move by three quarters of the change; the result rounds to something you can measure."""
    if servings == base:
        return number
    value = number * (base + 3 * servings) / (4 * base) if spice else number * servings / base  # divided last, so halves stay exact
    if unit in COUNTED:
        step = Decimal("0.5") if value < 3 else Decimal(1)
    elif unit in ("g", "ml"):
        step = Decimal("0.1") if value < 10 else Decimal(1)
    else:
        step = Decimal("0.001") if unit in SAME else Decimal("0.25")
    return max((value / step).quantize(Decimal(1), ROUND_HALF_UP) * step, step)


# The card is free text: "No known allergies" names nothing. A wrong warning is better than a missed one, so nothing else is dropped.
_FILLER = _stems("and or to the of with all any no not none nil na known allergic allergy allergies severe mild food foods from products a an i am is in are my")


def _foods(recipe):
    return [row["name"] for row in recipe["ingredients"]] + ([recipe["allergens"]] if recipe["allergens"] else [])


def _choices(data, recipe):
    """What the recipe holds that the person's own food choices in Settings exclude. Words only, and never as strong as an allergy."""
    stated = {name: row["value"] for name, row in data["preferences"].items()}
    return ", ".join(dict.fromkeys(f"{food} ({rule})" for food, rule in food_conflicts(stated, _foods(recipe))))


def _allergies(card, recipe):
    """Each allergy word on the emergency card with the recipe's words that contain it: "nut" also finds peanut and coconut."""
    foods, found = [(food, [(other, _stem(other)) for other in WORD.findall(food.lower())]) for food in _foods(recipe)], []
    for word in dict.fromkeys(WORD.findall(card.get("allergies", "").lower())):
        stem, single = _stem(word), word.removesuffix("s")
        if stem in _FILLER:
            continue
        inside, inside_stem = len(single) >= 3, len(stem) >= 4
        for food, others in foods:
            if any(other_stem == stem or (inside and single in other) or (inside_stem and stem in other_stem) for other, other_stem in others):
                found.append(f"{word} (in {food})")
    return ", ".join(dict.fromkeys(found))


def _lines(recipe, servings, pantry, today):
    """Each ingredient for this many servings against the pantry. "check" means ALFRED cannot tell, and says why."""
    left, lines = {key: Decimal(row["quantity"]) for key, row in pantry.items()}, []
    for item in recipe["ingredients"]:
        need = scale(Decimal(item["quantity"]), item["unit"], item["spice"], recipe["servings"], servings) if item["quantity"] else None
        key, row = _find(pantry, item["name"])
        line = {"name": item["name"], "text": _said(need, item["unit"]) if need else "as needed", "state": "have", "why": "", "id": key, "take": None}
        inside = convert(need, item["unit"], row["unit"]) if row and need else None
        if row is None or not left[key]:
            line.update(state="missing", why="not in your pantry" if row is None else "none left")
        elif need and inside is None:
            line.update(state="check", why=f"you have {_said(left[key], row['unit'])}; ALFRED cannot compare that")
        elif need and inside > left[key]:
            line.update(state="missing", why=f"you have only {_said(left[key], row['unit'])}")
        elif row["best_before"] and row["best_before"] < today.isoformat():
            line.update(state="check", why="past its best-before date")
        elif not need:
            line.update(why="amount not written")
        if inside is not None and left[key]:
            line["take"] = min(inside, left[key])
            left[key] -= line["take"]
        lines.append(line)
    return lines


def plan(user, identity, servings, today):
    """One recipe for a number of servings: the amounts, what is missing, and what cooking it would take out of the pantry."""
    data = load(user)
    recipe = data["recipes"].get(identity)
    if recipe is None:
        raise ReminderError("That recipe is no longer in your list.")
    servings = _whole(servings, 1, 100, "Servings") or recipe["servings"]
    lines, take = _lines(recipe, servings, data["pantry"], today), {}
    for line in lines:
        if line["id"] and Decimal(data["pantry"][line["id"]]["quantity"]):
            take[line["id"]] = take.get(line["id"], 0) + (line["take"] or 0)
    return {"revision": data["revision"], "id": identity, "name": recipe["name"], "servings": servings, "own_servings": recipe["servings"], "allergy": _allergies(data["card"], recipe), "choice": _choices(data, recipe),
            "lines": [{name: line[name] for name in ("name", "text", "state", "why")} for line in lines],
            "take": [{"id": key, "name": data["pantry"][key]["name"], "amount": _plain(amount) if amount else "",
                      "unit": UNITS[data["pantry"][key]["unit"]][1], "left": _said(Decimal(data["pantry"][key]["quantity"]), data["pantry"][key]["unit"])} for key, amount in take.items()],
            **{name: recipe[name] for name in ("steps", "prep_minutes", "cook_minutes", "allergens", "notes", "taste")}}


def _is_low(row):
    return bool(row["low_at"]) and Decimal(row["quantity"]) < Decimal(row["low_at"])


def page(user, today):
    from . import meals
    from .chat_reminders import listing_raw
    from .everyday import plain
    meals.forget(user, today)
    data = load(user)
    listed = {plain(row["text"]) for row in listing_raw(user).values() if row["kind"] == "list" and row["list"] == "shopping"}
    pantry = [{"id": key, **{name: row[name] for name in ("name", "quantity", "unit", "place", "best_before", "opened_on", "low_at")}, "text": _said(Decimal(row["quantity"]), row["unit"]),
               "low": _is_low(row), "days": (date.fromisoformat(row["best_before"]) - today).days if row["best_before"] else None, "listed": row["name"].lower() in listed,
               "history": [{"on": move["on"], "text": f"{move['kind'].capitalize()}{' to' if move['kind'] == 'corrected' else ''} {_said(Decimal(move['amount']), move['unit'])}"
                            + (f" ({move['note']})" if move["note"] else "")} for move in row["history"]]} for key, row in data["pantry"].items()]
    recipes = []
    for key, recipe in data["recipes"].items():
        lines = _lines(recipe, recipe["servings"], data["pantry"], today)
        recipes.append({"id": key, **recipe, "allergy": _allergies(data["card"], recipe), "choice": _choices(data, recipe), "missing": [line["name"] for line in lines if line["state"] == "missing"],
                        "check": [line["name"] for line in lines if line["state"] == "check"]})
    return {"revision": data["revision"], "plan": meals.page(data, today, recipes, listed), "pantry": sorted(pantry, key=lambda row: row["name"].lower()), "allergies": data["card"].get("allergies", ""),
            "recipes": sorted(recipes, key=lambda row: (bool(row["allergy"]), bool(row["choice"]), len(row["missing"]), len(row["check"]), -(row["taste"] or 0), row["name"].lower()))}


def due_items(user, today):
    """Low stock and best-before dates for the daily Household check. Like the rest of it, never says where a thing is kept."""
    from . import meals
    from .task_bots import _item
    meals.forget(user, today)  # here too, so guests' details go even when nobody opens the page
    items = []
    for key, row in load(user)["pantry"].items():
        quantity = Decimal(row["quantity"])
        if _is_low(row):
            items.append(_item(f"low:{key}:{row['quantity']}", f"{'Running low' if quantity else 'Finished'}: {row['name']}",
                               f"{_said(quantity, row['unit'])} left; you asked to know below {_said(Decimal(row['low_at']), row['unit'])}. One tap in Kitchen puts it on your shopping list.", URL))
        if quantity and row["best_before"] and (best := date.fromisoformat(row["best_before"])) <= today + SOON:
            items.append(_item(f"best:{key}:{best.isoformat()}", f"Best before {best:%d %b %Y}: {row['name']}",
                               "Check it before you use it, or mark it wasted." if best < today else "Use it soon.", URL))
    return items


def _bought(user, said):
    """Every part must read as an amount of food, or the sentence is left to the rest of ALFRED (a spend, shares, a shirt)."""
    from .everyday import WORDS, _N
    part = re.compile(rf"^(?P<n>{_N})(?:(?<=\d)\s*|\s+)(?:(?P<unit>{'|'.join(_UNIT.values())})\b\.?\s+(?:of\s+)?)?(?P<what>[^\d₹$€£]{{2,60}})$", re.I)
    found = [part.match(text) for text in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", said)]
    if not all(match and not NOT_BOUGHT.search(match["what"]) for match in found):
        return None
    pantry, wanted = load(user)["pantry"], []
    for match in found:
        raw = " ".join(match["n"].lower().replace("-", " ").split())
        number = Decimal("0.5") if raw.startswith("half") else Decimal(1) if raw in ("a", "an") else Decimal(WORDS.get(raw) or raw)
        unit = next((key for key, words in _UNIT.items() if match["unit"] and re.fullmatch(words, match["unit"], re.I)), None)
        number, unit = (number * 12, "piece") if unit == "dozen" else (number, unit)
        name = _text(match["what"], 60, "Name", required=True)
        if _find(pantry, name)[0] is None and match["unit"] is None:
            return None  # "I bought 3 shirts": only a thing already in the pantry is known to be food
        wanted.append((name, _quantity(number, "Amount"), unit or "piece"))
    said = []
    with editing(user) as data:
        for name, number, unit in wanted:
            row = _find(data["pantry"], name)[1] or _new(data["pantry"], name[:1].upper() + name[1:], unit)
            _move(row, "bought", number, unit)
            said.append(f"{row['name']}: {_said(Decimal(row['quantity']), row['unit'])}")
    return f"Noted. In your kitchen now: {'; '.join(said)}."


def run(user, text):
    """A kitchen sentence in the person's own words, or None. "I bought 2 litres of milk", "do we have milk", "what is running low"."""
    if match := BOUGHT.match(text):
        return _bought(user, match["list"])
    if LOW.match(text):
        pantry = load(user)["pantry"].values()
        low = [f"{row['name']} ({_said(Decimal(row['quantity']), row['unit']) if Decimal(row['quantity']) else 'none left'})" for row in pantry if _is_low(row) or not Decimal(row["quantity"])]
        if not pantry:
            return "Your kitchen list is empty. Say \"I bought 2 litres of milk\" to start it."
        return f"Running low: {', '.join(low)}." if low else "Nothing in your kitchen list is below the amount you set."
    if match := HAVE.match(text):
        wanted = _stems(match["what"])
        found = [row for row in load(user)["pantry"].values() if wanted and wanted <= _stems(row["name"])]
        if found:
            return " ".join(f"{row['name']}: " + (_said(Decimal(row["quantity"]), row["unit"]) if Decimal(row["quantity"]) else "none left") + (f", kept in {row['place']}" if row["place"] else "")
                            + (f", best before {date.fromisoformat(row['best_before']):%d %b %Y}" if row["best_before"] else "") + "." for row in found[:5])
        return f"I do not see {match['what']} in your kitchen list." if match["home"] else None
    return None
