"""ASSIST2-010: reminders and watches the owner asks for in chat (OpenJarvis gap, written independently).

Parsing is deterministic, like AI-17's savings-goal actions: no model reads the request. Every reminder or watch is a
proposal the owner confirms first. Reminders and index watches are kept in the owner's encrypted local vault; a watch on
one of the owner's own holdings becomes an INV-07 value alert. The existing task bots show what is due: reminders on
Home, in the briefing and its Telegram push; index watches once a day from Yahoo's daily chart (the source ALFRED
already uses for the NIFTY 50), and each watch tells the owner once, then stops. Nothing is bought, sold or sent.
"""
from __future__ import annotations

import calendar
import re
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from django.utils import timezone

KEY = "chat_reminders"
LIMIT = 50
INDICES = {"nifty": ("NIFTY 50", "%5ENSEI"), "nifty 50": ("NIFTY 50", "%5ENSEI"), "nifty50": ("NIFTY 50", "%5ENSEI"),
           "sensex": ("BSE SENSEX", "%5EBSESN")}
ORDINAL = r"(?P<day>\d{1,2})(?:st|nd|rd|th)?"
REMIND = re.compile(r"^(?:please\s+)?remind\s+me\s+(?:to\s+)?(?P<rest>.+?)\s*[.!]?$", re.I)
WHEN_START = re.compile(r"\s(?=(?:on|every|each|in|by|this|next\s+(?:week|(?:mon|tues|wednes|thurs|fri|satur|sun)day)|today|tomorrow)\b)", re.I)
DAY_FIRST = re.compile(r"\s+(?:to|that|about)\s+", re.I)  # "remind me tomorrow to call dad"
ASKS = re.compile(r"^(?:please\s+)?remind\s+me\s+(?:what|where|who|whose|why|how|which|of)\b", re.I)  # a question, unless it names a day
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# "tomorrow morning" is a part of the day, not a time; "night cream" is neither.
PART = re.compile(rf"\b(?:(?:in\s+the|this|at|tomorrow|every|each|{'|'.join(WEEKDAYS)})\s+(?=\w)|(?=tonight))(?P<part>morning|afternoon|evening|night|tonight)\b", re.I)
ONLY_WHEN = re.compile(rf"(?:(?:on|by|this|next|in|the|at|today|tomorrow|tonight|days?|week|morning|afternoon|evening|night|\d+(?:st|nd|rd|th)?|{'|'.join(WEEKDAYS)})\b\s*)+", re.I)
ON_WEEKDAY = re.compile(rf"^(?:(?:on|by)\s+)?(?:(?:this|(?P<next>next))\s+)?(?P<weekday>{'|'.join(WEEKDAYS)})$", re.I)
MONTHLY = re.compile(rf"^(?:(?:every|each)\s+month\s+on\s+the\s+{ORDINAL}|on\s+the\s+{ORDINAL.replace('day', 'day2')}\s+of\s+(?:every|each)\s+month)$", re.I)
NEXT_DAY = re.compile(rf"^on\s+the\s+{ORDINAL}$", re.I)
IN_DAYS = re.compile(r"^in\s+(?P<count>\d{1,3})\s+days?$", re.I)
WATCH = re.compile(r"^(?:please\s+)?(?:tell|alert|warn|notify)\s+me\s+(?:if|when)\s+(?:the\s+|my\s+)?(?P<name>.+?)\s+"
                   r"(?:(?P<down>falls|drops|goes|is|gets)\s+below|(?P<up>rises|goes|is|gets|climbs)\s+above)\s+(?P<amount>.+?)\s*[.!]?$", re.I)


class ReminderError(ValueError):
    pass


def _day_in(year, month, day):
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def next_monthly(day, today):
    due = _day_in(today.year, today.month, day)
    if due < today:
        year, month = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
        due = _day_in(year, month, day)
    return due


def _when(text, today):
    """(first due date, monthly day or None) for the supported wordings."""
    from .assistant_actions import ActionError, _target_date

    text = " ".join(text.split()).rstrip(".!")
    if match := MONTHLY.match(text):
        day = int(match.group("day") or match.group("day2"))
        if not 1 <= day <= 31:
            raise ReminderError("Choose a day of the month from 1 to 31.")
        return next_monthly(day, today), day
    lower = text.lower()
    if (day := lower.removeprefix("on ").removeprefix("by ")) in ("today", "tomorrow"):
        return today + timedelta(days=day == "tomorrow"), None
    if lower == "next week":
        return today + timedelta(days=7), None
    if match := ON_WEEKDAY.match(text):  # said on a Wednesday, "Wednesday" is the next one
        if match["next"]:  # next week's; the card shows the date
            return today + timedelta(days=7 - today.weekday() + WEEKDAYS.index(match["weekday"].lower())), None
        return today + timedelta(days=(WEEKDAYS.index(match["weekday"].lower()) - today.weekday()) % 7 or 7), None
    if match := IN_DAYS.match(text):
        count = int(match.group("count"))
        if not 1 <= count <= 366:
            raise ReminderError("Choose from 1 to 366 days ahead.")
        return today + timedelta(days=count), None
    if match := NEXT_DAY.match(text):
        day = int(match.group("day"))
        if not 1 <= day <= 31:
            raise ReminderError("Choose a day of the month from 1 to 31.")
        return next_monthly(day, today), None
    if lower.startswith(("on ", "by ")):
        try:
            due = _target_date(text[3:], today)
        except ActionError as error:
            raise ReminderError(str(error)) from None
        if due < today:
            raise ReminderError("That date has already passed.")
        return due, None
    raise ReminderError("Say when, like \"on the 5th\", \"every month on the 5th\", \"tomorrow\" or \"on 31 March 2027\".")


def propose(user, text, today):
    """A proposal dict for a reminder or watch, or None when the text asks for neither."""
    from apps.investments.models import Investment
    from .assistant_actions import AMOUNT, ActionError, _amount

    if match := REMIND.match(text):
        rest, found, problem = match.group("rest"), None, None
        if split := DAY_FIRST.search(rest):
            try:
                found = (rest[split.end():], _when(rest[:split.start()], today))
            except ReminderError as error:
                problem = error if "passed" in str(error) else None
        for split in () if found else WHEN_START.finditer(rest):  # leftmost wording that reads as a time wins: "check in on mom tomorrow"
            try:
                found = (rest[:split.start()], _when(rest[split.end():], today))
                break
            except ReminderError as error:
                problem = problem or (error if "passed" in str(error) else None)
        if found is None:
            if ASKS.match(text) and not problem:
                return None
            if not problem and ONLY_WHEN.fullmatch(rest):
                raise ReminderError("Say what to remind you about, and when, like \"remind me to call the bank at 8 am tomorrow\".")
            if not problem and (part := PART.search(rest)):  # ask for the time, never pick one
                part = part["part"].lower().removeprefix("to")
                example = {"morning": "8 am", "afternoon": "3 pm"}.get(part, "8 pm")
                raise ReminderError(f"What time {'at night' if part == 'night' else f'in the {part}'}? Say it with the time, like \"remind me to call the bank at {example} tomorrow\".")
            raise problem or ReminderError("Say when, like \"on the 5th\", \"every month on the 5th\", \"tomorrow\" or \"on 31 March 2027\".")
        task, (due, monthly) = " ".join(found[0].split()).strip(" ."), found[1]
        if not 1 <= len(task) <= 200:
            raise ReminderError("Keep the reminder under 200 characters.")
        when = f"every month on day {monthly} (next {due:%d %b %Y})" if monthly else f"on {due:%a %d %b %Y}"
        fields = {"text": task, "due": due.isoformat(), "monthly_day": monthly}
        return {"action": "add_reminder", "fields": fields, "summary": f"Remind you to {task} {when}.",
                "depends_on": ["Fewer than 50 reminders and watches saved"]}
    if match := WATCH.match(text):
        name = " ".join(match.group("name").split())
        amount_match = re.fullmatch(AMOUNT.format("limit") + r"(?:\s*points)?", match.group("amount").strip(), re.I)
        if not amount_match:
            raise ReminderError("Give the level as a number, like 22000.")
        try:
            limit = _amount(amount_match, "limit")
        except ActionError as error:
            raise ReminderError(str(error)) from None
        if limit <= 0:
            raise ReminderError("Give a level above zero.")
        side = "below" if match.group("down") else "above"
        if name.lower() in INDICES:
            label, _ = INDICES[name.lower()]
            fields = {"index": name.lower(), side: str(limit)}
            return {"action": "add_watch", "fields": fields,
                    "summary": f"Tell you once when the {label} closes {side} {limit:,.2f} (checked daily from Yahoo's daily close).",
                    "depends_on": ["Fewer than 50 reminders and watches saved"]}
        holdings = list(Investment.objects.filter(user=user, asset_name__iexact=name)[:2])
        if not holdings:
            return None  # "tell me if my rent is above 20000" is a question for the chat, not a watch
        if len(holdings) > 1:
            raise ReminderError(f"You have more than one holding named \"{name}\". Set its alert on Investments.")
        row = holdings[0]
        return {"action": "set_value_alert", "fields": {"id": row.pk, side: str(limit)},
                "summary": f"Set a value alert: tell you when {row.asset_name} is {side} {limit:,.2f} {row.currency or 'INR'} "
                           "(the holding's whole value; any other limit you set stays).",
                "depends_on": [f"\"{row.asset_name}\" is still one of your holdings"]}
    return None


def _load(store, db, owner):
    state = store._sync_state(db, owner)
    policy = deepcopy(state.get(KEY) or {"revision": 0, "items": {}})
    if not isinstance(policy, dict) or type(policy.get("revision")) is not int or not isinstance(policy.get("items"), dict):
        raise RuntimeError("Saved reminders could not be verified.")
    return state, policy


def _store():
    from apps.ml_engine.api.memory import memory_store
    return memory_store()


@contextmanager
def editing(user):
    """The owner's saved items, open for one change; saved together at the end, or not at all."""
    from apps.ml_engine.services.persistent_memory import _owner

    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        state, policy = _load(store, db, owner)
        yield policy["items"]
        policy["revision"] += 1
        state[KEY] = policy
        store._write_sync_state(db, owner, state)


def saved_already(items, item):
    """True when the same thing is there: a button pressed twice saves one."""
    return any({name: value for name, value in row.items() if name != "created"} == item for row in items.values())


def _validated(fields, keys):
    if not isinstance(fields, dict) or set(fields) != keys:
        raise ReminderError("Use the reviewed reminder fields.")


def apply(user, action, fields, today):
    """Save one confirmed reminder or watch. Returns a receipt; raises ReminderError before writing anything invalid."""
    from apps.ml_engine.services.persistent_memory import _owner

    if action == "set_value_alert":
        return _set_value_alert(user, fields)
    if action == "save_routine":
        from .routines import apply as save
        return save(user, fields)
    if action == "add_reminder":
        _validated(fields, {"text", "due", "monthly_day"})
        due = date.fromisoformat(fields["due"]) if isinstance(fields["due"], str) else None
        if not isinstance(fields["text"], str) or not 1 <= len(fields["text"]) <= 200 or due is None:
            raise ReminderError("Use the reviewed reminder fields.")
        monthly = fields["monthly_day"]
        if monthly is not None and (type(monthly) is not int or not 1 <= monthly <= 31):
            raise ReminderError("Use the reviewed reminder fields.")
        item = {"kind": "reminder", "text": fields["text"], "due": due.isoformat(), "monthly_day": monthly}
    elif action == "add_watch":
        side = ({"below", "above"} & set(fields or {}))
        _validated(fields, {"index"} | side)
        if len(side) != 1 or fields["index"] not in INDICES:
            raise ReminderError("Use the reviewed watch fields.")
        side = side.pop()
        limit = Decimal(str(fields[side]))
        if not limit.is_finite() or limit <= 0:
            raise ReminderError("Use the reviewed watch fields.")
        item = {"kind": "watch", "index": fields["index"], "side": side, "limit": str(limit), "fired": None}
    else:
        raise ReminderError("This action is not supported.")
    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        state, policy = _load(store, db, owner)
        if not saved_already(policy["items"], item):
            if sum(row["kind"] != "list" for row in policy["items"].values()) >= LIMIT:
                raise ReminderError(f"You can keep up to {LIMIT} reminders and watches. Remove one first.")
            identity = uuid4().hex[:12]
            policy["items"][identity] = {**item, "created": timezone.now().isoformat(timespec="seconds")}
            policy["revision"] += 1
            state[KEY] = policy
            store._write_sync_state(db, owner, state)
    return {"message": "Saved. It shows on Home and in your briefing when it is due." if item["kind"] == "reminder"
            else "Saved. ALFRED checks it once a day and tells you once.", "url": "/ai/insights/#chatReminders", "link_text": "See your reminders"}


def _set_value_alert(user, fields):
    from apps.investments.services.value_alerts import ValueAlerts

    if not isinstance(fields, dict) or type(fields.get("id")) is not int or len(set(fields) & {"below", "above"}) != 1 or len(fields) != 2:
        raise ReminderError("Use the reviewed watch fields.")
    alerts = ValueAlerts(_store())
    current = alerts.run(user)
    existing = next((item for item in current["items"] if item["id"] == fields["id"]), {})
    limits = {"below": existing.get("below"), "above": existing.get("above"), **{k: v for k, v in fields.items() if k != "id"}}
    alerts.run(user, {"action": "set", "revision": current["revision"], "id": fields["id"], **limits})
    return {"message": "Value alert saved. Open Investments to see it.", "url": "/investments/#investmentValueAlerts", "link_text": "Open Investments"}


def listing(user):
    from apps.ml_engine.services.persistent_memory import _owner

    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        _, policy = _load(store, db, owner)
    return {"revision": policy["revision"], "items": [{"id": key, **_public(item)} for key, item in
                                                       sorted(policy["items"].items(), key=lambda pair: pair[1].get("created", ""))]}


def _public(item):
    if item["kind"] == "reminder":
        when = f"Every month on day {item['monthly_day']}" if item["monthly_day"] else f"On {date.fromisoformat(item['due']):%d %b %Y}"
        return {"kind": "reminder", "text": item["text"], "when": when}
    if item["kind"] == "list":
        return {"kind": "list", "text": item["text"], "when": f"On your {item['list']} list"}
    if item["kind"] in ("alarm", "timer"):
        from .everyday import describe
        text, when = describe(item)
        return {"kind": "reminder" if item["reminder"] else item["kind"], "text": text, "when": when}
    if item["kind"] == "routine":
        return {"kind": "routine", "text": item["text"], "when": f"Say it to: {'; '.join(item['steps'])}"}
    if item["kind"] in ("question", "topic", "page"):
        from .standing_questions import public
        return public(item)
    label = INDICES[item["index"]][0]
    fired = f" Told you on {item['fired']}." if item.get("fired") else ""
    return {"kind": "watch", "text": f"{label} {item['side']} {Decimal(item['limit']):,.2f}", "when": f"Checked daily.{fired}"}


def remove(user, identity, revision):
    from apps.ml_engine.services.persistent_memory import _owner

    if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{12}", identity) or type(revision) is not int:
        raise ReminderError("Choose a reminder to remove.")
    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        state, policy = _load(store, db, owner)
        if policy["revision"] != revision:
            raise ReminderError("Your reminders changed. Reload and try again.")
        if policy["items"].pop(identity, None) is None:
            raise ReminderError("That reminder is already gone.")
        policy["revision"] += 1
        state[KEY] = policy
        store._write_sync_state(db, owner, state)
    from .alarm_clock import changed
    changed(user)  # an alarm removed while it rings goes quiet
    return listing(user)


def due_items(user, today):
    """Task-bot items for reminders due today (monthly ones for three days, one-off ones until removed). Reads only."""
    from .standing_questions import fresh_items
    rows = listing_raw(user)
    items = fresh_items(rows)
    for key, item in rows.items():
        if item["kind"] != "reminder":
            continue
        if item["monthly_day"]:
            due = next_monthly(item["monthly_day"], today - timedelta(days=2))
            if not due <= today <= due + timedelta(days=2):
                continue
        else:
            due = date.fromisoformat(item["due"])
            if due > today:
                continue
        late = "" if due == today else f" (due {due:%d %b})"
        items.append({"id": f"reminder:{key}:{due.isoformat()}", "title": f"Reminder: {item['text']}{late}",
                      "detail": "You asked ALFRED to remind you. Remove it on Ask ALFRED when it is done." if not item["monthly_day"]
                      else "Your monthly reminder.", "url": "/ai/insights/#chatReminders"})
    return items


def listing_raw(user):
    from apps.ml_engine.services.persistent_memory import _owner

    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        _, policy = _load(store, db, owner)
    return policy["items"]


def latest_close(index):
    from apps.integrations.services.verified_intelligence import VerifiedIntelligenceService

    chart = VerifiedIntelligenceService()._fetch_yahoo_chart(INDICES[index][1], range_value="5d", interval="1d", max_points=10)
    stamp = datetime.fromtimestamp(chart["timestamp"][-1], timezone.get_current_timezone())
    return chart["close"][-1], stamp.date()


def watch_items(user, today):
    """Index watches whose latest daily close crossed the level; each is reported once and then marked told."""
    from apps.ml_engine.services.persistent_memory import _owner

    watches = {key: item for key, item in listing_raw(user).items() if item["kind"] == "watch" and not item.get("fired")}
    closes, crossed = {}, {}
    for key, item in watches.items():
        if item["index"] not in closes:
            closes[item["index"]] = latest_close(item["index"])  # a failed fetch raises; the bot reports it and tries tomorrow
        close, day = closes[item["index"]]
        limit = Decimal(item["limit"])
        if (close < limit) if item["side"] == "below" else (close > limit):
            crossed[key] = (close, day)
    if not crossed:
        return []
    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        state, policy = _load(store, db, owner)
        for key in crossed:
            if key in policy["items"]:
                policy["items"][key]["fired"] = today.isoformat()
        policy["revision"] += 1
        state[KEY] = policy
        store._write_sync_state(db, owner, state)
    return [{"id": f"watch:{key}:{day.isoformat()}", "title": f"{INDICES[watches[key]['index']][0]} closed {watches[key]['side']} "
             f"{Decimal(watches[key]['limit']):,.2f}", "detail": f"Close of {day:%d %b %Y}: {close:,.2f} (Yahoo daily close). "
             "This watch has now told you once. Not a trading signal; ALFRED never buys or sells.", "url": "/ai/insights/#chatReminders"}
            for key, (close, day) in crossed.items()]
