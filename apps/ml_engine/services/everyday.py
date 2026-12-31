"""ASSIST2-025: everyday tasks asked for by text or voice (owner 2026-12-23): alarms, timers, reminders at a time, and lists.

"Set an alarm for 5 am tomorrow", "10 minute pasta timer", "remind me to call the bank at 6 pm", "add milk to my shopping
list". Parsing is deterministic (no model). Unlike money and record changes these run at once, with no Confirm: each is the
person's own exact words, harmless and removable, and a spoken alarm that waits for a click never rings. Items are kept in
the person's encrypted local vault beside their chat reminders; alarm_clock.py rings them on this PC.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone as utc_timezone
from uuid import uuid4

from django.utils import timezone

from .chat_reminders import saved_already, LIMIT, ReminderError, editing, listing, listing_raw, next_monthly
from .instant_answers import DATE, _match_date

LIST_LIMIT = 200
MAX_TIMER = timedelta(hours=24)
SNOOZE = timedelta(minutes=10)
URL = "/ai/insights/#chatReminders"
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
         "twelve": 12, "fifteen": 15, "twenty": 20, "twenty five": 25, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60}
_N = r"(?:\d+(?:\.\d+)?|half(?:\s+an?)?|an?|" + "|".join(sorted((w.replace(" ", r"[\s-]") for w in WORDS), key=len, reverse=True)) + ")"
_DUR = rf"{_N}[\s-]*(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b(?:\s+and\s+a\s+half\b)?"
DURATION = re.compile(rf"\b(?:in\s+|for\s+|of\s+)?(?P<all>{_DUR}(?:\s*(?:,|and)?\s*{_DUR})*)", re.I)
IN_DURATION = re.compile(rf"\b(?:in|after)\s+(?P<all>{_DUR}(?:\s*(?:,|and)?\s*{_DUR})*)", re.I)
ONE_DURATION = re.compile(rf"(?P<n>{_N})[\s-]*(?P<unit>h|m|s)\w*(?P<half>\s+and\s+a\s+half)?", re.I)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WD = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
CLOCK = re.compile(r"\b(?:(?P<pre>at|by|for|around)\s+)?(?:(?P<h>\d{1,2})(?:[:.](?P<m>[0-5]\d))?\s*(?P<ap>[ap]\.?\s?m\b\.?)?(?P<oc>\s*o'?\s?clock\b)?"
                   r"|(?P<w>noon|midnight)\b)(?![\d%:]|(?:st|nd|rd|th)\b)", re.I)
AFTER_TIME = re.compile(r"^\s*(?:$|[.,!]|(?:today|tomorrow|tonight|on|every|each|daily|everyday|in\s+the|this|next|to|for|weekdays?|weekends?|day\s+after)\b)", re.I)
PART = re.compile(r"\b(?:in\s+the\s+|this\s+|at\s+)?(?P<part>morning|afternoon|evening|night)\b", re.I)
REPEAT = re.compile(rf"\b(?:(?P<daily>every\s*day|each\s+day|daily)|(?:every\s+|each\s+|on\s+)?(?P<group>weekdays?|weekends?)"
                    rf"|(?:every|each)(?:\s+week\s+on)?\s+(?P<names>{_WD}s?(?:(?:\s*,\s*and\s+|\s*,\s*|\s+and\s+){_WD}s?)*)|on\s+(?P<plural>(?:mon|tues|wednes|thurs|fri|satur|sun)days))\b", re.I)
OTHER_REPEAT = re.compile(r"\b(?:every|each)\s+(?:month|year|week|fortnight|other|hour|\d+|few)\b|\b(?:monthly|yearly|weekly|hourly)\b", re.I)
WEEKDAY = re.compile(rf"\b(?:(?:on|this|next|coming)\s+)+(?P<name>{_WD})\b", re.I)
AND_THEN = re.compile(r"\s*(?:,|&|\band\b|\bor\b)\s*", re.I)
TWO_TIMES = re.compile(r"\b\d{1,2}(?:[:.][0-5]\d)?\s*(?:[ap]\.?\s?m\.?)?\s*(?:&|\band|\bor)\s*$", re.I)
MORE_DAYS = re.compile(rf"^\s*(?:,|and|&|,\s*and)\s*(?:on\s+)?{_WD}\b", re.I)
BARE_WEEKDAY = re.compile(rf"\b(?P<name>{_WD})\b", re.I)
ON_THE = re.compile(r"\bon\s+the\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?\b", re.I)
DAY = re.compile(r"\b(?P<day>(?:the\s+)?day\s+after\s+tomorrow|tomorrow|today|tonight)\b", re.I)

SET_ALARM = re.compile(r"^(?:(?:set|create|make|start|schedule|give)\s+(?:[\w:.]+\s+){0,4}alarm\b|add\s+an\s+alarm\b|alarm\s+(?:for|at|in|on|\d)|wake\s+me\b)", re.I)
SET_TIMER = re.compile(rf"^(?:(?:set|create|make|start|give)\s+(?:[\w:.-]+\s+){{0,7}}timer\b|add\s+a\s+timer\b|timer\s+(?:for|of|\d)|(?:an?\s+)?{_DUR}.{{0,40}}\btimer$)", re.I)
REMIND = re.compile(r"^remind\s+me\s+(?P<rest>.+)$", re.I)
SNOOZE_IT = re.compile(r"^snooze\b", re.I)
STOP_IT = re.compile(r"^(?:stop|dismiss|silence|end|turn\s+off|switch\s+off|shut\s+(?:off|up)|i'?m\s+(?:awake|up))"
                     r"(?:\s+(?:it|the|my|that|this|alarm|timer|reminder|ringing|sound|now))*$", re.I)
# "change my alarm to 7", "add 5 minutes to my timer": answered plainly in _cancel, so no model pretends to have done it.
CANCEL = re.compile(r"^(?:cancel|delete|remove|clear|turn\s+off|switch\s+off|stop|(?P<change>change|move|shift|reschedule|edit|update|extend|postpone|add(?=.{1,40}\sto\s+(?:my|the)\s+(?:alarm|timer|reminder)$)))"
                    r"\s+(?P<rest>.*\b(?P<kind>alarm|timer|reminder)s?\b(?(change)(?:\s+(?:to|by|from|for|at|on)\b.*)?|.*))$", re.I)
SHOW = re.compile(r"^(?!what(?:'s| is)\s+an?\b|.*\bhow\s+to\b)(?:(?:what|which|show|list|tell\s+me|read|do\s+i\s+have|are\s+there|when(?:'s| is)|how\s+(?:much|long|many)|(?:is|are)\s+(?:my|the|any))\b.*"
                  r"\b(?P<kind>alarm|timer|reminder)s?\b(?:\s+(?:for|do\s+i\s+have|are\s+set|is\s+set|set|left|now|today|tomorrow|have\s+i\s+set))*)$", re.I)
_LIST = r"(?P<list>shopping|grocery|groceries|to[\s-]?do|task)s?(?:\s+list)?"
ADD_TO = re.compile(rf"^(?:add|put|write)\s+(?P<what>.+?)\s+(?:to|on|in|into|onto)\s+(?:my\s+|the\s+|our\s+)?{_LIST}$", re.I)
TAKE_OFF = re.compile(rf"^(?:remove|delete|take|tick|cross|check|strike)\s+(?:off\s+)?(?P<what>.+?)\s+(?:from|off(?:\s+of)?|on|in)\s+(?:my\s+|the\s+|our\s+)?{_LIST}$", re.I)
CLEAR = re.compile(rf"^(?:clear|empty|delete)\s+(?:everything\s+(?:on|in|from)\s+)?(?:my\s+|the\s+|our\s+)?{_LIST}$", re.I)
READ = re.compile(rf"^(?:what(?:'s| is| do i have)|show(?:\s+me)?|read(?:\s+me)?|tell\s+me|open|list)\s+(?:what(?:'s| is)\s+)?(?:on\s+|in\s+)?(?:my\s+|the\s+|our\s+)?{_LIST}$", re.I)


def spoken(moment):
    """5:00 am"""
    return f"{moment.hour % 12 or 12}:{moment:%M} {'am' if moment.hour < 12 else 'pm'}"


def _day_name(moment, now):
    gap = (moment.date() - now.date()).days
    dated = f"{moment:%A} {moment.day} {moment:%B}"
    return {0: "today", 1: f"tomorrow, {dated}"}.get(gap, f"on {dated}")


def _days_text(days):
    return {(0, 1, 2, 3, 4, 5, 6): "every day", (0, 1, 2, 3, 4): "every weekday", (5, 6): "at weekends"}.get(
        tuple(days), "every " + ", ".join(WEEKDAYS[d].capitalize() for d in days))


def _span(duration):
    seconds = int(duration.total_seconds())
    parts = [(seconds // 3600, "hour"), (seconds % 3600 // 60, "minute"), (seconds % 60, "second")]
    return " ".join(f"{n} {unit}{'s' if n != 1 else ''}" for n, unit in parts if n) or "0 seconds"


def _duration(text):
    total = timedelta()
    for match in ONE_DURATION.finditer(text):
        raw = " ".join(match["n"].lower().replace("-", " ").split())
        count = 0.5 if raw.startswith("half") else 1 if raw in ("a", "an") else WORDS.get(raw) or float(raw)
        unit = {"h": 3600, "m": 60, "s": 1}[match["unit"].lower()]
        total += timedelta(seconds=round((count + (0.5 if match["half"] else 0)) * unit))
    return total


def _plain_hours(text, *, loose):
    """Spoken clock wordings in figures: "half past five" is 5:30, "at six" is at 6."""
    hour = "|".join(list(WORDS)[:12])
    text = re.sub(rf"\b(past|to|at{'|for' if loose else ''})\s+({hour})\b(?!\s*(?:hours?|min|sec|hrs?))",
                  lambda m: f"{m[1]} {WORDS[m[2].lower()]}", text, flags=re.I)
    text = re.sub(r"\bhalf\s+past\s+(\d{1,2})\b", r"\1:30", text, flags=re.I)
    text = re.sub(r"\b(?:a\s+)?quarter\s+past\s+(\d{1,2})\b", r"\1:15", text, flags=re.I)
    return re.sub(r"\b(?:a\s+)?quarter\s+to\s+(\d{1,2})\b", lambda m: f"{(int(m[1]) - 2) % 12 + 1}:45", text, flags=re.I)


def _clock(text, *, loose):
    """The clock time written in the text. "at 5 star hotel" is not one: a bare hour counts only where a time can stand.
    A time said first wins ("at 5 pm to book the 7 pm show"), then one after at, by or around: the first for an alarm
    ("at 5 am for the 7 am flight"), the last for a reminder ("to be at the 7 pm show at 5 pm")."""
    strong = weak = None
    said = lambda match: (match["pre"] or "").lower() in ("at", "by", "around")
    for match in CLOCK.finditer(text):
        if match["h"] and int(match["h"]) > 23:
            continue
        if match["w"] or match["ap"] or match["oc"] or (match["m"] and (loose or match["pre"])):
            if strong is None or said(match) > said(strong) or (not loose and said(match) == said(strong)):
                strong = match
            if not text[:match.start()].strip():
                return match
        elif (loose or said(match)) and (AFTER_TIME.match(text[match.end():]) or PART.match(text[match.end():].lstrip())):
            weak = match
    return strong or weak


def _weekday(name):
    return next(i for i, day in enumerate(WEEKDAYS) if day.startswith(name.lower()[:3]))


def next_at(clock, days, after):
    """The next time a repeating alarm rings, as an aware local time."""
    for ahead in range(8):
        day = after.date() + timedelta(days=ahead)
        moment = timezone.make_aware(datetime.combine(day, clock))
        if moment > after and day.weekday() in days:
            return moment
    raise ReminderError("Choose at least one day.")


def _hours(match, part, *, alarm, dated):
    """The hours a written time can mean: one, or morning and evening when nothing says which."""
    if match["w"]:
        return [12 if match["w"].lower() == "noon" else 0]
    hour, marker = int(match["h"]), (match["ap"] or " ")[0].lower()
    if hour == 0 or hour > 12:
        return [hour]
    morning, evening = hour % 12, hour % 12 + 12
    if marker in "ap":
        return [morning if marker == "a" else evening]
    if part:
        return [morning if part == "morning" or (part == "night" and (hour == 12 or hour < 5)) else evening]
    if not dated:
        return [morning, evening]
    return [morning if alarm or 7 <= hour <= 11 else evening]


def _when(text, now, *, alarm):
    """(moment, repeating weekdays, the text without its time words), or None when no time is written."""
    text = _plain_hours(text, loose=alarm)
    text = re.sub(r"\b(?:every|each)\s+(morning|afternoon|evening|night)\b", r"every day in the \1", text, flags=re.I)
    if match := IN_DURATION.search(text):
        length = _duration(match["all"])
        if not timedelta(0) < length <= MAX_TIMER:
            raise ReminderError("Choose up to 24 hours ahead, or give a day and a time.")
        return now + length, [], text[:match.start()] + " " + text[match.end():]
    found = _clock(text, loose=alarm)
    if not found:
        return None
    if TWO_TIMES.search(text[:found.start()]) or (after := AND_THEN.match(text[found.end():])) and CLOCK.match(text, found.end() + after.end()):
        raise ReminderError("Ask for one time at a time, like \"set an alarm for 7 am\".")
    text = text[:found.start()] + " " + text[found.end():]

    def take(pattern):
        nonlocal text
        match = pattern.search(text)
        if match:
            text = text[:match.start()] + " " + text[match.end():]
        return match

    part = take(PART)
    part = part["part"].lower() if part else None
    days, day, today, tonight = [], None, now.date(), False
    if match := take(REPEAT):
        if match["daily"]:
            days = list(range(7))
        elif match["group"]:
            days = [0, 1, 2, 3, 4] if match["group"].lower().startswith("weekday") else [5, 6]
        else:
            names = match["names"] or match["plural"]
            days = sorted({_weekday(name) for name in re.findall(_WD, names, re.I)})
    elif OTHER_REPEAT.search(text):
        raise ReminderError("ALFRED can ring once, every day, or on the weekdays you name, like \"every Monday at 7 am\".")
    elif match := take(DAY):
        word = match["day"].lower()
        tonight = word == "tonight"
        part = part or ("night" if tonight else None)
        day = today + timedelta(days=2 if "after" in word else 1 if word == "tomorrow" else 0)
    elif match := take(DATE):
        day = _match_date(match, today)
        if day is None:
            raise ReminderError("That date does not exist.")
        text = re.sub(r"\bon\s*$", "", text.strip())
    elif match := take(ON_THE):
        if not 1 <= int(match["day"]) <= 31:
            raise ReminderError("Choose a day of the month from 1 to 31.")
        day = next_monthly(int(match["day"]), today)
    elif match := take(WEEKDAY) or (take(BARE_WEEKDAY) if alarm else None):
        day = today + timedelta(days=(_weekday(match["name"]) - today.weekday()) % 7 or 7)
        if MORE_DAYS.match(text[match.start():]):
            raise ReminderError("For more than one day say \"every\", like \"every Monday and Thursday at 7 am\", or ask for one day at a time.")
    minute = int(found["m"] or 0)
    clocks = [time(hour, minute) for hour in _hours(found, part, alarm=alarm, dated=bool(days) or (day is not None and day != today))]
    if days:
        return next_at(clocks[0], days, now), days, text
    options = [timezone.make_aware(datetime.combine(day or today, clock)) for clock in clocks]
    later = [moment for moment in options if moment > now]
    if later:
        return min(later), [], text
    if day is not None and not (tonight and options[0].hour < 12):  # "1 am tonight" is after midnight; "8 tonight" has gone
        raise ReminderError("That time has already passed.")
    if not alarm:  # tomorrow's hour is read as any other day's: "the meeting at 3" is not at night
        clocks = [time(hour, minute) for hour in _hours(found, part, alarm=False, dated=True)]
    return timezone.make_aware(datetime.combine(today + timedelta(days=1), clocks[0])), [], text


def _label(text, *noise):
    text = re.sub(r"\b(?:" + "|".join(noise) + r")\b", " ", text, flags=re.I) if noise else text
    text = " ".join(text.split()).strip(" .,!\"'")
    text = re.sub(r"^(?:(?:to|that|for|about|the|a|an|on|at|by)\s+)+", "", text, flags=re.I)
    text = re.sub(r"(?:\s+|^)(?:to|that|for|the|a|an|on|at|by|and)$", "", text, flags=re.I).strip(" .,!\"'")
    if len(text) > 200:
        raise ReminderError("Keep it under 200 characters.")
    return text


def _save(user, item):
    from . import alarm_clock
    with editing(user) as items:
        if saved_already(items, item):
            return
        if sum(row["kind"] != "list" for row in items.values()) >= LIMIT:
            raise ReminderError(f"You can keep up to {LIMIT} alarms, reminders and watches. Remove one first.")
        items[uuid4().hex[:12]] = {**item, "created": timezone.now().isoformat(timespec="seconds")}
    alarm_clock.changed(user)


def _utc(moment):
    return moment.astimezone(utc_timezone.utc).replace(microsecond=0).isoformat()


RINGS_HERE = "It rings on this PC, so leave it on with the sound up."


def _set_alarm(user, text, now, *, reminder):
    when = _when(text, now, alarm=not reminder)
    if when is None:
        if reminder:
            return None  # "remind me to pay rent on the 5th": a reminder for the day, confirmed as before
        raise ReminderError("Say when, like \"set an alarm for 5 am tomorrow\" or \"wake me at 6:30 every weekday\".")
    moment, days, rest = when
    label = _label(rest) if reminder else _label(rest, *"set create add make put start schedule i need want give me an? the my new alarm alarms wake up called named please".split())
    if reminder and not label:
        raise ReminderError("Say what to remind you about, like \"remind me to call the bank at 6 pm\".")
    local = timezone.localtime(moment)
    _save(user, {"kind": "alarm", "text": label, "at": _utc(moment), "time": f"{local:%H:%M}" if days else None, "days": days, "reminder": reminder})
    at = f"{spoken(local)} {_days_text(days)}, first {_day_name(local, now)}" if days else f"{spoken(local)} {_day_name(local, now)}"
    if reminder:
        link = re.match(r"\s*(about|that)\b", rest, re.I)
        return f"I will remind you {link[1].lower() if link else 'to'} {label} at {at}. {RINGS_HERE}"
    return f"Alarm set for {at}{f' ({label})' if label else ''}. {RINGS_HERE}"


def _set_timer(user, text, now):
    match = DURATION.search(text)
    if not match:
        raise ReminderError("Say how long, like \"set a timer for 10 minutes\".")
    length = _duration(match["all"])
    if not timedelta(0) < length <= MAX_TIMER:
        raise ReminderError("Choose a timer of up to 24 hours.")
    label = _label(text[:match.start()] + " " + text[match.end():],
                   *"set create add make put start give me an? the my new timer timers called named please".split())
    ends = timezone.localtime(now + length)
    _save(user, {"kind": "timer", "text": label, "at": _utc(now + length), "time": None, "days": [], "reminder": False})
    return f"{label.capitalize() + ' timer' if label else 'Timer'} set for {_span(length)}, until {spoken(ends)}. {RINGS_HERE}"


def _matching(user, kind):
    rows = listing_raw(user)
    if kind == "reminder":
        return {key: row for key, row in rows.items() if row["kind"] == "reminder" or (row["kind"] == "alarm" and row["reminder"])}
    return {key: row for key, row in rows.items() if row["kind"] == kind and not (kind == "alarm" and row["reminder"])}


def describe(row, now=None, *, words=True):
    """(name, when) of an alarm, timer or timed reminder, for the list and for answers. words=False leaves out what the
    person called it, for a screen a guest can read."""
    now = now or timezone.localtime()
    at = timezone.localtime(datetime.fromisoformat(row["at"]))
    name = words and row["text"] or ("Timer" if row["kind"] == "timer" else "Reminder" if row["reminder"] else "Alarm")
    if row.get("missed"):
        return name, f"Missed at {spoken(at)} on {at.day} {at:%B}: ALFRED was off, or nobody stopped it"
    if row["kind"] == "timer":
        return name, f"Rings at {spoken(at)}" + (f", {_span(at - now)} left" if at > now else "")
    return name, f"{spoken(at)} " + (f"{_days_text(row['days'])}, next {_day_name(at, now)}" if row["days"] else _day_name(at, now))


def _show(user, kind, now):
    rows = _matching(user, kind)
    if not rows:
        return f"You have no {kind}s set."
    parts = []
    for row in sorted(rows.values(), key=lambda r: r.get("at") or r.get("due")):
        if "at" in row:
            name, when = describe(row, now)
            parts.append(when if name in ("Alarm", "Timer") else f"{name}: {when}")
        else:
            parts.append(f"{row['text']}: " + (f"every month on day {row['monthly_day']}" if row["monthly_day"] else f"on {datetime.fromisoformat(row['due']):%d %B %Y}"))
    return f"You have {len(parts)} {kind}{'s' if len(parts) != 1 else ''}: " + "; ".join(parts) + "."


def _cancel(user, match, now):
    from . import alarm_clock
    kind, rest = match["kind"].lower(), _plain_hours(match["rest"], loose=True)
    if match["change"]:
        return f"ALFRED cannot change a saved {kind}. Cancel it and set a new one. {_show(user, kind, now)}"
    if re.search(r"\b(?:except|but|apart\s+from|other\s+than)\b", rest, re.I):  # "all but the 6 am one" must not cancel the 6 am one
        return f"Say which to cancel, one at a time. {_show(user, kind, now)}"
    rows = _matching(user, kind)
    if not rows:
        return f"You have no {kind}s set."
    chosen, clock = rows, _clock(rest, loose=True)
    if clock:
        minute, hours = int(clock["m"] or 0), _hours(clock, None, alarm=True, dated=False)
        chosen = {key: row for key, row in rows.items() if "at" in row
                  and (at := timezone.localtime(datetime.fromisoformat(row["at"]))).minute == minute and at.hour in hours}
        rest = rest[:clock.start()] + rest[clock.end():]
    everything = re.search(r"\b(?:all|every|both)\b", rest, re.I)
    label = _label(rest, *"all every both of my the alarms? timers? reminders? for to called named set tomorrow today tonight".split()).lower()
    if label and not everything:
        chosen = {key: row for key, row in chosen.items() if label in row["text"].lower()}
    if not chosen:
        return f"I found no {kind} like that. {_show(user, kind, now)}"
    if len(chosen) > 1 and not everything:
        return f"Which one? {_show(user, kind, now)} Say its time, or \"cancel all my {kind}s\"."
    with editing(user) as items:
        for key in chosen:
            items.pop(key, None)
    alarm_clock.changed(user)
    return f"Cancelled {len(chosen)} {kind}{'s' if len(chosen) != 1 else ''}."


def _list_name(match):
    return "shopping" if match["list"].lower().startswith(("shop", "groc")) else "to-do"


def _split(name, what):
    parts = re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", what) if name == "shopping" else [what]
    return [part for part in (_label(p) for p in parts) if part]


def plain(text):
    """The thing on a list without the amount the week plan wrote after it: "Onion (3 pieces)" is still onion."""
    return re.sub(r" \(\d[^()]*\)$", "", text).lower()


def add_to_list(user, name, new):
    with editing(user) as items:
        have = {plain(row["text"]): row for row in items.values() if row["kind"] == "list" and row["list"] == name}
        fresh = [item for item in dict.fromkeys(new) if plain(item) not in have]
        for item in new:
            if plain(item) in have and plain(item) != item.lower():
                have[plain(item)]["text"] = item  # the same thing with a newer amount is one entry, not two
        if sum(row["kind"] == "list" for row in items.values()) + len(fresh) > LIST_LIMIT:
            raise ReminderError(f"Your lists hold up to {LIST_LIMIT} things. Remove some first.")
        for place, item in enumerate(fresh):  # kept in the order said
            items[uuid4().hex[:12]] = {"kind": "list", "list": name, "text": item, "created": (timezone.now() + timedelta(microseconds=place)).isoformat(timespec="microseconds")}
    if not fresh:
        return f"Already on your {name} list: {', '.join(new)}." if new else None
    return f"Added to your {name} list: {', '.join(fresh)}."


def _lists(user, text):
    if match := ADD_TO.match(text):
        name = _list_name(match)
        return add_to_list(user, name, _split(name, match["what"]))
    if match := READ.match(text):
        name = _list_name(match)
        rows = [row["text"] for row in sorted(listing_raw(user).values(), key=lambda r: r.get("created", "")) if row["kind"] == "list" and row["list"] == name]
        return f"Your {name} list: {', '.join(rows)}." if rows else f"Your {name} list is empty."
    clear, take = CLEAR.match(text), TAKE_OFF.match(text)
    if not clear and not take:
        return None
    name = _list_name(clear or take)
    wanted = None if clear else {item.lower() for item in _split(name, take["what"])}
    with editing(user) as items:
        gone = {key: row["text"] for key, row in items.items() if row["kind"] == "list" and row["list"] == name and (clear or row["text"].lower() in wanted or plain(row["text"]) in wanted)}
        for key in gone:
            del items[key]
    if clear:
        return f"Cleared {len(gone)} thing{'s' if len(gone) != 1 else ''} from your {name} list."
    return f"Taken off your {name} list: {', '.join(gone.values())}." if gone else f"That is not on your {name} list."


LOCKED = "Your private lists cannot be opened on this PC right now. Nothing was changed."


def run(user, text, now=None):
    """The person's own words: a saved routine or one everyday task. What it changed goes into their activity log."""
    from alfred_ai.services.live_version import bump_data_version
    from . import activity_log, household, routines
    saved = lambda: (listing(user)["revision"], household.load(user)["revision"])  # the lists here, and the home's bills and pantry
    before = saved()
    said = routines.run(user, _command(text), now) if isinstance(text, str) and len(text) <= 400 else None
    said = said or do(user, text, now)
    if said and saved() != before:
        activity_log.add(user, said, "you asked")
        bump_data_version(user.pk)  # an open page (the wall's shopping list) reads again now
    return said


LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay)\s+)?(?:alfred\b[\s,.!]*)?(?:(?:please|pls|can you|could you|will you)\s+)*", re.I)


def _command(text):
    text = LEAD.sub("", " ".join(text.split()))
    return re.sub(r"(?:[\s,]+please)?[\s.!?]*$", "", text, flags=re.I)


def do(user, text, now=None):
    """Do the everyday task the text asks for and return what to say, or None when it asks for something else."""
    from . import alarm_clock, announcements, bills, day_ahead, home_lists, household, kitchen, scam_check, voice_notes
    if said := scam_check.asked(text) or voice_notes.run(user, text):  # a pasted message or a note can be longer than any command
        return said
    if not isinstance(text, str) or len(text) > 400:
        return None
    now = timezone.localtime(now)
    text = _command(text)
    if said := day_ahead.run(user, text, now) or announcements.run(user, text):
        return said
    if said := household.run(user, text) or bills.run(user, text, now.date()) or kitchen.run(user, text) or home_lists.run(user, text):
        return said
    ringing = alarm_clock.ringing(user)
    if SNOOZE_IT.match(text):
        length = _duration(match["all"]) if (match := DURATION.search(text)) else SNOOZE
        if not timedelta(0) < length <= MAX_TIMER:
            raise ReminderError("Snooze for up to 24 hours.")
        return f"Snoozed for {_span(length)}." if alarm_clock.snooze(user, length) else "Nothing is ringing."
    if ringing and STOP_IT.match(text):
        alarm_clock.stop(user)
        return "Stopped."
    if match := CANCEL.match(text):
        return _cancel(user, match, now)
    if SET_TIMER.match(text) and not SHOW.match(text):
        return _set_timer(user, text, now)
    if SET_ALARM.match(text):
        return _set_alarm(user, text, now, reminder=False)
    if match := SHOW.match(text):
        return _show(user, match["kind"].lower(), now)
    if match := REMIND.match(text):
        return _set_alarm(user, match["rest"], now, reminder=True)
    if said := _lists(user, text):
        return said
    from . import standing_questions
    return standing_questions.run(user, text, now)
