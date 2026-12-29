"""What a person told ALFRED once, for every module to read (ALFRED 3.0: L3-CTX).

Only what they said: nothing here is worked out from their records, and what they did not say stays unset. It is kept in
their encrypted local vault. Quiet hours already had a home in Phone notifications, so they are read and saved there.
"""
from __future__ import annotations

import logging
import re
import sqlite3
from decimal import Decimal

from alfred_ai.services import web_push

from .chat_reminders import ReminderError
from .household import _amount, _text, editing, load

logger = logging.getLogger(__name__)
CHOICES = {
    "suggestions": {"answers": "Only answer me", "suggestions": "Suggest things", "proposals": "Suggest things and prepare the steps for my OK"},
    "diet": {"vegetarian": "Vegetarian (no meat, fish or eggs)", "eggetarian": "Vegetarian, eggs are fine", "vegan": "Vegan", "jain": "Jain",
             "halal": "Halal"},
    "caution": {"careful": "Careful: a sure result matters more than a bigger one", "balanced": "Balanced",
                "bold": "Bold: I accept ups and downs for a bigger result"},
}
NAMES = ("suggestions", "diet", "avoid", "reserve", "caution")
_FOODS = {
    "meat": "meat chicken mutton lamb goat beef pork bacon ham sausage salami turkey duck keema gelatin lard",
    "fish": "fish prawn shrimp crab lobster squid tuna salmon sardine anchovy mackerel hilsa rohu",
    "egg": "egg omelette mayonnaise", "dairy": "milk butter ghee curd yogurt yoghurt paneer cheese cream khoya whey buttermilk", "honey": "honey",
    "root": "onion garlic potato carrot radish beetroot ginger turnip", "pork or alcohol": "pork bacon ham lard gelatin wine beer rum brandy whisky vodka",
}
_NEVER = {"vegetarian": ("meat", "fish", "egg"), "eggetarian": ("meat", "fish"), "vegan": ("meat", "fish", "egg", "dairy", "honey"),
          "jain": ("meat", "fish", "egg", "honey", "root"), "halal": ("pork or alcohol",)}
_PLANT = re.compile(r"\b(?:coconut|almond|soya?|oat|rice|cashew|peanut|cocoa)\s+(?:milk|butter|cream|curd|yogurt|yoghurt|cheese)\b", re.I)


def known(user):
    """Only what the person stated, as {name: value}. An unreadable vault reads as nothing stated, and is logged."""
    try:
        stated = {name: row["value"] for name, row in load(user)["preferences"].items()}
    except (RuntimeError, OSError, sqlite3.Error) as error:
        logger.warning("Stated preferences could not be read (%s)", type(error).__name__)
        return {}
    if "reserve" in stated:
        stated["reserve"] = Decimal(stated["reserve"])
    return stated


def page(user, today):
    data = load(user)
    quiet, quiet_on = web_push.quiet_hours(user)
    stated = {name: data["preferences"].get(name) for name in NAMES}
    return {"revision": data["revision"], "choices": CHOICES,
            "preferences": {**stated, "quiet": {"value": quiet, "on": quiet_on} if quiet else None}}


def _checked(fields):
    if not isinstance(fields, dict) or set(fields) != {*NAMES, "quiet"}:
        raise ReminderError("Use the preferences form's own fields.")
    values = {}
    for name, choices in CHOICES.items():
        if fields[name] not in ("", *choices):
            raise ReminderError("Choose one of the listed answers.")
        values[name] = fields[name]
    avoid = [_text(food, 40, "Foods to avoid") for food in _text(fields["avoid"], 500, "Foods to avoid").split(",")]
    values["avoid"] = list(dict.fromkeys(food.lower() for food in avoid if food))
    values["reserve"] = _amount(fields["reserve"]) if fields["reserve"] not in ("", None) else ""
    return values


def change(user, action, fields, revision):
    if action != "save" or type(revision) is not int:
        raise ReminderError("This change is not supported.")
    from django.utils import timezone
    values, today = _checked(fields), timezone.localdate().isoformat()
    with editing(user, revision) as data:
        stated = data["preferences"]
        for name, value in values.items():
            if not value:
                stated.pop(name, None)
            elif (stated.get(name) or {}).get("value") != value:  # an answer left as it was keeps the day it was given
                stated[name] = {"value": value, "on": today}
        try:
            web_push.set_quiet(user, fields["quiet"])  # inside, so a refused value saves nothing
        except web_push.PushError as error:
            raise ReminderError(str(error)) from None


def food_conflicts(stated, foods):
    """[(food, rule)] for each food name the person's own rules exclude. It matches words only, so a "vegetable stock cube"
    with meat in it is not seen: say so wherever this is shown."""
    from .kitchen import _stems  # here, because the kitchen reads this module; it knows anchovy and anchovies are one food
    rules = [(_stems(words), f"not {CHOICES['diet'][stated['diet']].split(' (')[0]}") for words in
             (_FOODS[group] for group in _NEVER.get(stated.get("diet"), ()))]
    avoided, found = [(avoid, _stems(avoid)) for avoid in stated.get("avoid", ())], []
    for food in foods:
        said = _stems(food)
        own = next((avoid for avoid, words in avoided if words and words <= said), None)
        plain = _stems(_PLANT.sub(" ", food))
        rule = f"you avoid {own}" if own else next((text for words, text in rules if words & plain), None)
        if rule:
            found.append((food, rule))
    return found
