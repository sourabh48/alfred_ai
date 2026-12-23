"""ASSIST2-027: questions ALFRED asks itself on a schedule, and news topics it follows (owner 2026-12-23).

"Every Monday at 8 am, summarise my spending" or "tell me when there is news about the Bengaluru metro". Parsing is
deterministic. Like alarms they are saved at once: each is the person's own words, only reads, and can be paused or removed.
A due question goes through the answer paths Ask ALFRED uses, with the same privacy rules: records stay with this PC's model.
A topic sends only its own words to Google News. Items and answers live in the person's encrypted vault beside their reminders.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, time, timedelta
from hashlib import sha256
from uuid import uuid4

from django.core.cache import cache
from django.utils import timezone

from .chat_reminders import LIMIT, ReminderError, editing, listing, listing_raw, next_monthly
from .everyday import PART, _clock, _day_name, _days_text, _label, _utc, _when, next_at, spoken

logger = logging.getLogger(__name__)
KINDS = ("question", "topic")
FRESH = timedelta(hours=24)  # how long an answer stays on Home and in the briefing
TRIES, RETRY = 3, timedelta(minutes=15)
ANSWER_CHARS = 3000
DEFAULT = {None: "8 am", "morning": "8 am", "afternoon": "2 pm", "evening": "7 pm", "night": "9 pm"}
ORDERS = r"(?:summari[sz]e|tell\s+me|show\s+me|give\s+me|send\s+me|list|compare|check|report|brief\s+me|explain|review)"
ASK = re.compile(rf"\b(?:{ORDERS}|what|how|which|who|where|when|is|are|do|did|have|has|am\s+i|was|were)\b", re.I)
ORDER = re.compile(rf"^{ORDERS}\b", re.I)
START = re.compile(r"^(?:every|each|daily|weekly|monthly|on\s+\w+days\b)", re.I)
TAIL = re.compile(r"[\s,]+(?=(?:every|each)\b|daily\b|on\s+(?:mon|tues|wednes|thurs|fri|satur|sun|week)days\b)", re.I)
MONTH = re.compile(r"\b(?:(?:every|each)\s+month|monthly)(?:\s+on\s+the\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?)?\b", re.I)
EXACT = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)days?\b|\b(?:morning|afternoon|evening|night)\b", re.I)
_NEWS = r"(?:any\s+|some\s+|the\s+|new\s+|latest\s+)*(?:news|updates?|developments|headlines)\s+(?:on|about|of|for|regarding|from)\s+"
TOPIC = re.compile(rf"^(?:(?:keep\s+(?:an\s+eye|watch)\s+on|watch(?:\s+for)?|follow|track)\s+{_NEWS}"
                   rf"|(?:tell|alert|notify|warn)\s+me\s+(?:when|if)\s+there(?:'s|\s+is|\s+are)\s+{_NEWS}"
                   rf"|let\s+me\s+know\s+(?:when|if)\s+there(?:'s|\s+is|\s+are)\s+{_NEWS}"
                   r"|watch\s+the\s+(?:web|internet|news)\s+for\s+)(?P<topic>.+)$", re.I)
HOW_OFTEN = "ALFRED can do this every day, on the weekdays you name, or once a month, like \"every Monday at 8 am\"."


def _schedule(text, now):
    """{"at", "time", "days", "monthly_day"} when the text is nothing but a repeating time, else None."""
    text = re.sub(r"\b(?:every|each)\s+(morning|afternoon|evening|night)\b", r"every day in the \1", text, flags=re.I)
    text = re.sub(r"\b(?:(?:every|each)\s+week(?!\w)|weekly)", f"every {now:%A}", text, flags=re.I)
    month = MONTH.search(text)
    if month:
        text = text[:month.start()] + " " + text[month.end():]
    if not _clock(text, loose=True):
        part = PART.search(text)
        text += f" at {DEFAULT[part['part'].lower() if part else None]}"
    try:
        moment, days, rest = _when(text, now, alarm=True)
    except ReminderError:
        raise ReminderError(HOW_OFTEN) from None
    if _label(rest) or not (days or month):
        return None
    clock, monthly = timezone.localtime(moment).time(), None
    if month:
        monthly = int(month["day"] or now.day)
        if not 1 <= monthly <= 31:
            raise ReminderError("Choose a day of the month from 1 to 31.")
    item = {"time": f"{clock:%H:%M}", "days": [] if month else days, "monthly_day": monthly}
    return {**item, "at": _utc(_next(item, now))}


def _next(item, after):
    clock = time.fromisoformat(item["time"])
    if not item["monthly_day"]:
        return next_at(clock, item["days"], after)
    moment = timezone.make_aware(datetime.combine(next_monthly(item["monthly_day"], after.date()), clock))
    return moment if moment > after else timezone.make_aware(
        datetime.combine(next_monthly(item["monthly_day"], after.date() + timedelta(days=1)), clock))


def _parse(text, now):
    if match := TOPIC.match(text):
        topic, when = match["topic"], None
        for split in TAIL.finditer(topic):
            if when := _schedule(topic[split.end():], now):
                topic = topic[:split.start()]
                break
        return "topic", topic, when or _schedule("every day", now)
    if START.match(text):
        ask = ASK.search(text)
        when = _schedule(text[:ask.start()].replace(",", " "), now) if ask else None
        return ("question", text[ask.start():], when) if when else None
    if ORDER.match(text):  # "summarise my spending every Monday"; "show me what I spend every month" stays a question
        for split in TAIL.finditer(text):
            tail = text[split.end():]
            if (EXACT.search(tail) or _clock(tail, loose=False)) and (when := _schedule(tail, now)):
                return "question", text[:split.start()], when
    return None


def when_text(item, now=None):
    now = now or timezone.localtime()
    at = timezone.localtime(datetime.fromisoformat(item["at"]))
    often = f"every month on day {item['monthly_day']}" if item["monthly_day"] else _days_text(item["days"])
    return f"{often} at {spoken(time.fromisoformat(item['time']))}" + (", paused" if item.get("paused") else f", next {_day_name(at, now)}")


def run(user, text, now):
    """Save the standing question or topic the text asks for and return what to say, or None."""
    from . import web_lookup
    found = _parse(text, now)
    if found is None:
        return None
    kind, words, when = found
    words = " ".join(words.split()).strip(" .,!?")
    if not 3 <= len(words) <= 300:
        raise ReminderError("Keep it between 3 and 300 characters.")
    if kind == "topic":
        if web_lookup.PERSONAL.search(words):
            return None  # "news about my application" is about the person: the chat answers it
        try:
            web_lookup.check_public(words)
        except web_lookup.PrivateQuestion as error:
            raise ReminderError(str(error)) from None
        if web_lookup.about_someone(user, words):
            raise ReminderError("That names someone you saved, or asks for identity details, so ALFRED will not search the web for it.")
    with editing(user) as items:
        if sum(row["kind"] != "list" for row in items.values()) >= LIMIT:
            raise ReminderError(f"You can keep up to {LIMIT} alarms, reminders, questions and watches. Remove one first.")
        item = {"kind": kind, "text": words, **when, "paused": False, "tries": 0, "result": None, "created": timezone.now().isoformat(timespec="seconds")}
        if kind == "topic":
            item["seen"] = []
        items[uuid4().hex[:12]] = item
    if kind == "topic":
        return (f"I will look for news about {words} {when_text(item, now)}, and tell you only what is new. "
                "Only those words go to Google News.")
    return f"I will answer \"{words}\" {when_text(item, now)}. The answer shows on Home and here."


def public(item):
    """What the reminders panel shows."""
    return {"kind": item["kind"], "text": item["text"], "when": when_text(item)[:1].upper() + when_text(item)[1:],
            "paused": bool(item.get("paused")), "result": item.get("result")}


def set_paused(user, identity, revision, paused):
    current = listing(user)
    if current["revision"] != revision:
        raise ReminderError("Your reminders changed. Reload and try again.")
    with editing(user) as items:
        item = items.get(identity) if isinstance(identity, str) else None
        if item is None or item["kind"] not in KINDS:
            raise ReminderError("Choose a saved question or topic.")
        item["paused"] = paused
        if not paused:
            item.update(at=_utc(_next(item, timezone.localtime())), tries=0)
    return listing(user)


def _answer(user, question):
    """(answer, ok) through the same paths, and so the same privacy rules, as Ask ALFRED."""
    from apps.ml_engine.api.memory import memory_store
    from . import web_lookup
    from .cross_research import research_answer
    from .hybrid_intelligence import hybrid_answer
    from .instant_answers import instant_answer
    result = instant_answer(user, question)
    if result is None:
        if web_lookup.PERSONAL.search(question):
            result = research_answer(user, question)  # reads the person's own records with this PC's model
        else:
            result = hybrid_answer(memory_store(), user, question)
    return result["answer"], not result.get("model_unavailable")


def _news(item):
    """(result or None when nothing is new, the titles now known)."""
    from . import web_lookup
    found = web_lookup.news(item["text"])
    key = lambda story: sha256(re.sub(r"\W+", " ", story["title"].casefold()).encode()).hexdigest()[:16]
    fresh = [story for story in found if key(story) not in item["seen"]]
    seen = (item["seen"] + [key(story) for story in fresh])[-300:]
    if not fresh:
        return None, seen
    return {"text": "; ".join(story["title"] for story in fresh)[:ANSWER_CHARS],
            "links": [{"title": story["title"], "url": story["url"]} for story in fresh]}, seen


def _run_one(user, key, item):
    from alfred_ai.services import web_push
    from .local_embeddings import EmbeddingUnavailable
    now = timezone.localtime()
    result, seen, failed = None, item.get("seen"), False
    try:
        if item["kind"] == "topic":
            result, seen = _news(item)
        else:
            answer, ok = _answer(user, item["text"])
            result, failed = {"text": answer[:ANSWER_CHARS], "links": []}, not ok
    except EmbeddingUnavailable:
        failed = True
    except Exception as error:
        logger.warning("A standing %s failed for one account (%s)", item["kind"], type(error).__name__)
        failed = True
    with editing(user) as items:
        row = items.get(key)
        if row is None or row["at"] != item["at"] or row.get("paused"):
            return False  # removed, paused or changed while it was being answered
        if failed and row["tries"] + 1 < TRIES:
            row.update(tries=row["tries"] + 1, at=_utc(now + RETRY))
            return False
        if failed:
            result = {"text": "ALFRED could not answer this time: the local AI or the internet was not available.", "links": []}
        row.update(tries=0, at=_utc(_next(row, now)))
        if seen is not None:
            row["seen"] = seen
        if result:
            row["result"] = {**result, "at": timezone.now().isoformat(timespec="seconds"), "failed": failed}
    if result and not failed:
        try:
            web_push.send(user, f"New about {item['text']}" if item["kind"] == "topic" else item["text"], result["text"][:300], "/ai/insights/#chatReminders")
        except Exception as error:  # Home and the panel show it anyway
            logger.warning("A standing answer was not pushed (%s)", type(error).__name__)
    return bool(result)


def run_due(now=None):
    """The worker's job: answer every question and topic that is due. One that was due while ALFRED was off runs once."""
    from django.contrib.auth import get_user_model
    from alfred_ai.services import personal_keys
    now = now or timezone.now()
    if not cache.add("standing-questions", 1, 1800):
        return 0  # the previous pass is still answering
    done = 0
    try:
        for user in get_user_model().objects.filter(is_active=True).order_by("pk"):
            try:
                due = {key: item for key, item in listing_raw(user).items()
                       if item["kind"] in KINDS and not item.get("paused") and datetime.fromisoformat(item["at"]) <= now}
                for key, item in due.items():
                    with personal_keys.acting_for(user):
                        done += _run_one(user, key, item)
            except Exception as error:  # one person's unreadable vault never stops the rest
                logger.warning("Standing questions could not run for one account (%s)", type(error).__name__)
    finally:
        cache.delete("standing-questions")
    return done


def fresh_items(rows, now=None):
    """Home and briefing lines for answers of the last day."""
    now, items = now or timezone.now(), []
    for key, item in rows.items():
        result = item.get("result") if item["kind"] in KINDS else None
        if result and now - datetime.fromisoformat(result["at"]) < FRESH:
            text = result["text"]
            items.append({"id": f"standing:{key}:{result['at']}", "title": f"New about {item['text']}" if item["kind"] == "topic" else f"You asked: {item['text']}",
                          "detail": text if len(text) <= 400 else text[:400].rsplit(" ", 1)[0] + "…", "url": "/ai/insights/#chatReminders"})
    return items
