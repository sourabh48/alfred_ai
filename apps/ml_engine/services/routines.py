"""ASSIST2-031: one phrase that does several harmless things (owner 2026-12-23).

"When I say good night, turn off the hall light and set an alarm for 6:30 am" becomes a card listing the exact steps; once
confirmed, saying "good night" does them. A step can be an alarm, a timer, a reminder, a list item or a home switch, read
by the same fixed wordings as when it is asked alone. Money, trips, messages and deletions can never be a step. Routines
are kept, listed and removed beside the person's reminders.
"""
from __future__ import annotations

import logging
import re
from uuid import uuid4

from django.utils import timezone

from .chat_reminders import LIMIT, ReminderError, editing, listing_raw

logger = logging.getLogger(__name__)

MOST = 8
DEFINE = re.compile(r"^(?:when(?:ever)?\s+i\s+say|(?:create|make|add|set\s+up)\s+an?\s+routine\s+(?:called|named|for))\s+(?:[\"'](?P<quoted>[^\"']+)[\"']|(?P<plain>[^,:]+?))\s*[,:]\s*(?P<steps>.+)$", re.I)
# A new step starts only where a new command does: "add milk and eggs to my shopping list" stays one step.
SPLIT = re.compile(r"\s*(?:[;,]\s*(?:and\s+)?(?:then\s+)?|\band\s+then\s+|\bthen\s+|\band\s+)(?=(?:turn|switch|put|set|add|remind|wake|start|activate|clear)\b)", re.I)
LEAD = re.compile(r"^(?:please|and|then)\s+", re.I)


def _said(text):
    return " ".join(re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.casefold()))


def _check(user, step, now):
    """The step as it will be done, or ReminderError saying why it cannot be part of a routine."""
    from . import everyday, home_control
    if everyday.SET_TIMER.match(step) and everyday.DURATION.search(step):
        return
    if everyday.SET_ALARM.match(step) and everyday._when(step, now, alarm=True):
        return
    if everyday.ADD_TO.match(step):
        return
    if (remind := everyday.REMIND.match(step)) and everyday._when(remind["rest"], now, alarm=False):
        return
    if home_control.ON.match(step):
        if not home_control.connection(user):
            raise ReminderError("Connect your Home Assistant in Settings first, then make this routine.")
        try:
            if home_control.propose(user, step):
                return
        except home_control.HomeError as error:
            raise ReminderError(str(error)) from None
    raise ReminderError(f"\"{step}\" cannot be part of a routine. Use alarms, timers, reminders with a time, list items and home switches.")


def _checked(user, phrase, steps, now):
    from . import everyday, home_control
    if not _said(phrase) or len(phrase) > 60 or not 1 <= len(steps) <= MOST:
        raise ReminderError(f"Give the routine a short phrase and up to {MOST} steps.")
    if home_control.ON.match(phrase) or any(pattern.match(phrase) for pattern in (
            everyday.SET_ALARM, everyday.SET_TIMER, everyday.REMIND, everyday.ADD_TO, everyday.CLEAR, everyday.STOP_IT, everyday.SNOOZE_IT, everyday.CANCEL)):
        raise ReminderError("That phrase already does something. Choose another one, like \"good night\".")
    for step in steps:
        _check(user, step, now)


def propose(user, text):
    match = DEFINE.match(text)
    if not match:
        return None
    phrase = " ".join((match["quoted"] or match["plain"]).split())
    steps = [LEAD.sub("", step.strip(" .,;")) for step in SPLIT.split(match["steps"]) if step.strip(" .,;")]
    _checked(user, phrase, steps, timezone.localtime())
    replaced = any(row["kind"] == "routine" and _said(row["text"]) == _said(phrase) for row in listing_raw(user).values())
    return {"action": "save_routine", "fields": {"phrase": phrase, "steps": steps},
            "summary": f"{'Replace' if replaced else 'Save'} the routine \"{phrase}\". Saying it will: {'; '.join(steps)}.", "depends_on": []}


def apply(user, fields):
    if (not isinstance(fields, dict) or set(fields) != {"phrase", "steps"} or not isinstance(fields["phrase"], str) or not isinstance(fields["steps"], list)
            or any(not isinstance(step, str) or not 1 <= len(step) <= 300 for step in fields["steps"])):
        raise ReminderError("Use the reviewed routine.")
    _checked(user, fields["phrase"], fields["steps"], timezone.localtime())
    with editing(user) as items:
        for key in [key for key, row in items.items() if row["kind"] == "routine" and _said(row["text"]) == _said(fields["phrase"])]:
            del items[key]
        if sum(row["kind"] != "list" for row in items.values()) >= LIMIT:
            raise ReminderError(f"You can keep up to {LIMIT} alarms, reminders and routines. Remove one first.")
        items[uuid4().hex[:12]] = {"kind": "routine", "text": fields["phrase"], "steps": fields["steps"], "created": timezone.now().isoformat(timespec="seconds")}
    return {"message": f"Saved. Say or type \"{fields['phrase']}\" to run it.", "url": "/ai/insights/#chatReminders", "link_text": "See your routines"}


def run(user, text, now):
    """Do every step of the routine this text names, saying what happened to each; None when it names none."""
    from . import everyday
    from .assistant_actions import ActionError, confirm, prepare
    said = _said(text)
    routine = next((row for row in listing_raw(user).values() if row["kind"] == "routine" and _said(row["text"]) == said), None) if said else None
    if routine is None:
        return None
    done = []
    for step in routine["steps"]:
        try:
            result = everyday.do(user, step, now)
            if result is None:
                proposal = prepare(user, step)
                if proposal is None or proposal["action"] != "home_switch" or proposal.get("read_by_model"):
                    raise ReminderError("this step no longer works.")
                result = confirm(user, proposal["proposal_id"], proposal["action"], proposal["fields"], how=f"your routine \"{routine['text']}\"")["message"]
            done.append(result.replace(f" {everyday.RINGS_HERE}", ""))
        except (ReminderError, ActionError) as error:
            done.append(f"Not done, {step}: {error}")
        except Exception as error:  # one broken step never stops the rest
            logger.warning("A routine step failed (%s)", type(error).__name__)
            done.append(f"Not done, {step}: something went wrong. Try that one by itself.")
    return " ".join(done)
