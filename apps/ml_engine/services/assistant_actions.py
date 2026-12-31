"""AI-17: the assistant proposes a small set of record changes; nothing is saved until the owner confirms.

Parsing is deterministic (no model). Allowed actions never move money, book, trade or send anything.
"""
from __future__ import annotations

import calendar
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from alfred_ai.services.currency import money_text
from apps.budgets.models import SavingsGoal
from apps.budgets.money import budget_money
from apps.budgets.serializers import SavingsGoalSerializer
from apps.reports.models import OperationalLog
from apps.reports.services import operational_logging_service

UNITS = {"k": Decimal("1000"), "thousand": Decimal("1000"), "lakh": Decimal("100000"), "lakhs": Decimal("100000"),
         "lac": Decimal("100000"), "lacs": Decimal("100000"), "crore": Decimal("10000000"), "crores": Decimal("10000000"),
         "cr": Decimal("10000000")}
AMOUNT = r"(?:₹|rs\.?|inr)?\s*(?P<{0}>\d[\d,]*(?:\.\d{{1,2}})?)[\s-]*(?P<{0}_unit>k|thousand|lakhs?|lacs?|crores?|cr)?\b(?:\s*rupees)?"
CREATE = re.compile(
    r"^(?:please\s+)?(?:add|create|set\s+up|start|make)\s+(?:a\s+|an\s+|the\s+)?(?:new\s+)?savings\s+goal\s+"
    r"(?:called\s+|named\s+|for\s+)?[\"']?(?P<name>.+?)[\"']?\s+(?:of|for|with\s+a\s+target\s+of|target(?:ing)?)\s+"
    + AMOUNT.format("target") + r"(?:\s+(?:by|before)\s+(?P<date>.+?))?\s*[.!]?$", re.I)
UPDATE = re.compile(
    r"^(?:please\s+)?(?:update|set)\s+(?:my\s+|the\s+)?[\"']?(?P<name>.+?)[\"']?\s+(?:goal\s+)?(?:saved|savings|progress|saved\s+amount)\s+to\s+"
    + AMOUNT.format("saved") + r"\s*[.!]?$", re.I)
GOAL_ACTIONS = ("create_savings_goal", "update_savings_goal")
REMINDER_ACTIONS = ("add_reminder", "add_watch", "set_value_alert", "save_routine")  # ASSIST2-010
CARD_ACTIONS = ("add_expense", "note_loan", "plan_weekend", "draft_recruiter_reply")  # APP2-007, in action_cards
HOME_ACTIONS = ("home_switch",)  # Home Assistant, moved into 2.0 by the owner 2026-12-13
ACTIONS = GOAL_ACTIONS + REMINDER_ACTIONS + CARD_ACTIONS + HOME_ACTIONS
MONEY_ACTIONS = GOAL_ACTIONS + ("add_expense",)  # these need a passkey in the last 5 minutes on the phone
PROPOSAL_TTL = timedelta(minutes=10)
SCOPE = "assistant_action"


class ActionError(ValueError):
    pass


class ActionConflict(ActionError):
    pass


def _digest(value):
    try:
        encoded = json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise ActionError("Use valid action fields.") from None
    if len(encoded.encode()) > 4096:
        raise ActionError("The action is too large. Make a new request.")
    # Keyed fingerprints keep low-entropy personal values out of audit records.
    return salted_hmac("alfred.assistant-action.v1", encoded, algorithm="sha256").hexdigest()


def _revision(goal):
    values = {key: getattr(goal, key) for key in (
        "id", "user_id", "name", "target_amount", "saved_amount", "target_date", "currency")}
    values["updated_at"] = goal.updated_at.isoformat()
    return _digest(values)


def _amount(match, key):
    try:
        value = Decimal(match.group(key).replace(",", ""))
    except InvalidOperation:
        raise ActionError("I could not read that amount.") from None
    unit = (match.group(key + "_unit") or "").lower()
    try:
        return budget_money(value * UNITS.get(unit, Decimal("1")))
    except ValueError:
        raise ActionError("Enter an amount within the supported range.") from None


def _target_date(text, today):
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text.strip().rstrip(".!").replace(",", ""), flags=re.I)
    for pattern in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            pass
    for pattern in ("%B %Y", "%b %Y"):
        try:
            month = datetime.strptime(text, pattern).date()
            return month.replace(day=calendar.monthrange(month.year, month.month)[1])
        except ValueError:
            pass
    for year in (today.year, today.year + 1):  # "5 January" is the next one
        for pattern in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y"):
            try:
                found = datetime.strptime(f"{text} {year}", pattern).date()
            except ValueError:
                continue
            if found >= today:
                return found
    raise ActionError("Write the date like 31 March 2027, March 2027 or 2027-03-31.")


def _rupees(value):
    return money_text(value)


def _money(value, currency):
    return money_text(value, currency)


def propose(user, text, today=None, *, smart=True):
    """Return a proposal dict, or None when the text is not one of the supported actions. With smart, a freely worded
    command the fixed wordings miss is read by the local model into one of them (smart_actions)."""
    today = today or date.today()
    if text is not None and (not isinstance(text, str) or len(text.encode()) > 1200):
        raise ActionError("Use a short text request for the savings goal.")
    text = re.sub(r"^(?:hey|hi|ok|okay)\s+alfred\b[\s,.!]*", "", " ".join((text or "").split()), flags=re.I)
    if match := CREATE.match(text):
        name = match.group("name").strip()
        fields = {"name": name, "target_amount": str(_amount(match, "target")), "saved_amount": "0.00"}
        summary = f"Create savings goal \"{name}\" with a target of {_rupees(Decimal(fields['target_amount']))}"
        if match.group("date"):
            due = _target_date(match.group("date"), today)
            if due < today:
                raise ActionError("That target date has already passed.")
            fields["target_date"] = due.isoformat()
            summary += f" by {due:%d %b %Y}"
        if _same_name(user, name).exists():
            raise ActionError(f"You already have a savings goal named \"{name}\". Ask to update it instead.")
        return {"action": "create_savings_goal", "fields": fields, "summary": summary + ".",
                "depends_on": [f"No savings goal named \"{name}\" yet"]}
    if match := UPDATE.match(text):
        name = match.group("name").strip()
        # The pattern's optional "goal" word also ends names such as "Car goal": try both; two matches stay ambiguous.
        goals = list(SavingsGoal.objects.filter(Q(name__iexact=name) | Q(name__iexact=f"{name} goal"), user=user)[:2])
        if len(goals) != 1:
            raise ActionError(f"I found {'no' if not goals else 'more than one'} savings goal named \"{name}\". Check the name on Budgets.")
        saved = _amount(match, "saved")
        goal = goals[0]
        return {"action": "update_savings_goal", "fields": {"id": goal.pk, "saved_amount": str(saved)},
                "revision": _revision(goal),
                "summary": f"Set saved so far for \"{goal.name}\" from {_money(goal.saved_amount, goal.currency)} to {_money(saved, goal.currency)}.",
                "depends_on": [f"\"{goal.name}\" as last saved {timezone.localtime(goal.updated_at):%d %b %Y %H:%M}"]}
    from .chat_reminders import ReminderError
    from .routines import propose as routine
    try:
        if found := routine(user, text):
            return found
    except ReminderError as error:
        raise ActionError(str(error)) from None
    from .action_cards import CardError, propose as card
    try:
        if found := card(user, text, today):
            return found
    except CardError as error:
        raise ActionError(str(error)) from None
    from .home_control import HomeError, propose as home
    try:
        if found := home(user, text):
            return found
    except HomeError as error:
        raise ActionError(str(error)) from None
    from .chat_reminders import ReminderError, propose as reminder
    try:
        found = reminder(user, text, today)
    except ReminderError as error:
        raise ActionError(str(error)) from None
    if found is None and smart:
        from .smart_actions import understand
        if (fixed := understand(text, today)) and fixed.lower() != text.lower():
            found = propose(user, fixed, today, smart=False)
            return found and {**found, "read_by_model": True}  # the person checks what it read, whatever they said yes to before
    return found


def _same_name(user, name):
    """WEALTH2-002 dependency of a new goal: no goal of the owner's with this name, however it is spaced or cased."""
    return SavingsGoal.objects.filter(user=user, name__iexact=" ".join(str(name).split()))


def _serializer(user, action, fields):
    if action not in ACTIONS or not isinstance(fields, dict):
        raise ActionError("This action is not supported.")
    if action == "create_savings_goal":
        serializer = SavingsGoalSerializer(data=fields)
    else:
        if type(fields.get("id")) is not int:
            raise ActionError("Choose a valid savings goal.")
        goal = SavingsGoal.objects.select_for_update().filter(user=user, pk=fields["id"]).first()
        if goal is None:
            raise ActionConflict("That savings goal no longer exists. Make a new request.")
        serializer = SavingsGoalSerializer(goal, data={"saved_amount": fields.get("saved_amount")}, partial=True)
    if not serializer.is_valid():
        raise ActionError("Those values are not valid: " + "; ".join(f"{key}: {' '.join(map(str, value))}" for key, value in serializer.errors.items()))
    return serializer


def prepare(user, text, today=None, proposal=None):
    """Register a proposal for confirmation: from the text, or a card built elsewhere (APP2-003's photo reading)."""
    proposal = proposal or propose(user, text, today)  # may ask the local model or Home Assistant, so before the transaction
    return None if proposal is None else _register(user, proposal)


@transaction.atomic
def _register(user, proposal):
    serializer = _serializer(user, proposal["action"], proposal["fields"]) if proposal["action"] in GOAL_ACTIONS else None
    if serializer and serializer.instance and _revision(serializer.instance) != proposal["revision"]:
        raise ActionConflict("The goal changed while preparing this review. Make a new request.")
    now = timezone.now()
    if _records(user).filter(created_at__gt=now-PROPOSAL_TTL, event_type="assistant_action_pending").count() >= 20:
        raise ActionError("Too many pending actions. Cancel a review or wait ten minutes.")
    identity = uuid4().hex
    expires = now + PROPOSAL_TTL
    operational_logging_service.log(user=user, module="assistant", category="api", scope=SCOPE,
        event_type="assistant_action_pending", message="Assistant action awaiting owner confirmation.",
        payload=dict(proposal_id=identity, action=proposal["action"], state="pending", expires_at=expires.isoformat(),
                     revision=proposal.get("revision"), binding=_digest([user.pk, identity, proposal["action"], proposal["fields"]])))
    return {**proposal, "proposal_id": identity, "expires_at": expires.isoformat()}


def prepare_receipt(user, data: bytes, today=None):
    """APP2-003: a photo of a receipt or bill becomes a spend card; the reading stays on this PC and nothing is stored."""
    from .action_cards import CardError, receipt
    from .image_questions import read_receipt
    today = today or timezone.localdate()
    try:
        return prepare(user, None, today, proposal=receipt(user, read_receipt(user, data), today))
    except CardError as error:
        raise ActionError(str(error)) from None


def _records(user):
    return OperationalLog.objects.filter(user=user, module="assistant", scope=SCOPE)


def _identity(identity):
    if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{32}", identity):
        raise ActionError("Review a new server proposal before confirming.")


def _receipt(payload, replay=False):
    if "receipt" in payload:  # ASSIST2-010 reminders and watches, APP2-007 cards
        return {**payload["receipt"], "already_applied": replay}
    return dict(message="Savings goal saved. Open Budgets to see it.", url="/budgets/",
                goal_id=payload["goal_id"], already_applied=replay)


def _finished(user, payload, how, fields):
    from .activity_log import after_commit
    receipt = _receipt(payload)
    named = {"add_reminder": "text", "add_watch": "index", "save_routine": "phrase"}.get(payload["action"])
    after_commit(user, f"{payload['action'].split('_')[1].capitalize()} saved: {fields[named]}" if named else receipt["message"], how)
    return receipt


def confirm(user, identity, action, fields, how="you confirmed"):
    return (_confirm_home if action in HOME_ACTIONS else _confirm)(user, identity, action, fields, how)


@transaction.atomic
def _claim(user, identity, action, fields):
    """(record, None) once for a valid pending proposal, or (record, receipt) when it was already applied."""
    _identity(identity)
    if action not in ACTIONS or not isinstance(fields, dict):
        raise ActionError("This action is not supported.")
    binding = _digest([user.pk, identity, action, fields])
    records = _records(user).filter(payload__proposal_id=identity)
    # Write before reading: SQLite must serialize concurrent claims, not upgrade a stale read transaction.
    claimed = records.filter(event_type="assistant_action_pending").update(event_type="assistant_action_claimed")
    record = records.select_for_update().first()
    if record is None:
        raise ActionError("This proposal is unavailable. Make a new request.")
    payload = record.payload
    if not constant_time_compare(payload["binding"], binding):
        raise ActionError("The reviewed action was changed. Make a new request.")
    if not claimed:
        if payload["state"] == "confirmed":
            return record, _receipt(payload, replay=True)
        if record.event_type == "assistant_action_claimed":
            raise ActionConflict("This is already being done. Check the device before you ask again.")
        raise ActionConflict("This proposal was cancelled. Make a new request.")
    if timezone.now() >= datetime.fromisoformat(payload["expires_at"]):
        raise ActionConflict("This proposal expired. Make a new request.")
    return record, None


def _confirm_home(user, identity, action, fields, how):
    """Home Assistant may take 16 seconds: the claim commits first, so nothing else waits for it and no second tap switches again."""
    from .home_control import HomeError, apply as apply_home
    record, done = _claim(user, identity, action, fields)
    if done:
        return done
    try:
        receipt = apply_home(user, fields)
    except Exception as error:
        record.event_type = "assistant_action_pending"  # not confirmed: the same card can be tried again
        record.save(update_fields=["event_type"])
        if isinstance(error, HomeError):
            raise ActionConflict(str(error)) from None
        raise
    payload = {**record.payload, "state": "confirmed", "receipt": receipt, "confirmed_at": timezone.now().isoformat()}
    with transaction.atomic():
        record.payload, record.event_type, record.message = payload, "assistant_action_confirmed", "Owner-approved home switch run once."
        record.save(update_fields=["payload", "event_type", "message"])
        return _finished(user, payload, how, fields)


@transaction.atomic
def _confirm(user, identity, action, fields, how):
    """The redacted audit claim and canonical write commit together, including on SQLite."""
    record, done = _claim(user, identity, action, fields)
    if done:
        return done
    payload = record.payload
    if action in REMINDER_ACTIONS:
        from .chat_reminders import ReminderError, apply
        try:
            receipt = apply(user, action, fields, timezone.localdate())
        except ReminderError as error:
            raise ActionError(str(error)) from None
        payload.update(state="confirmed", receipt=receipt, confirmed_at=timezone.now().isoformat())
        record.payload, record.event_type, record.message = payload, "assistant_action_confirmed", "Owner-confirmed reminder or watch saved once."
        record.save(update_fields=["payload", "event_type", "message"])
        return _finished(user, payload, how, fields)
    if action in CARD_ACTIONS:
        from .action_cards import CardError, apply as apply_card
        try:
            receipt = apply_card(user, action, fields)
        except CardError as error:
            raise ActionConflict(str(error)) from None
        payload.update(state="confirmed", receipt=receipt, confirmed_at=timezone.now().isoformat())
        record.payload, record.event_type, record.message = payload, "assistant_action_confirmed", "Owner-approved action card applied once."
        record.save(update_fields=["payload", "event_type", "message"])
        return _finished(user, payload, how, fields)
    serializer = _serializer(user, action, fields)
    if serializer.instance and _revision(serializer.instance) != payload["revision"]:
        raise ActionConflict("The goal changed after this review. Make a new request.")
    if action == "create_savings_goal" and _same_name(user, fields.get("name", "")).exists():
        raise ActionConflict("A savings goal with this name was added after this review. Make a new request.")
    goal = serializer.save(user=user) if action == "create_savings_goal" else serializer.save()
    payload.update(state="confirmed", goal_id=goal.pk, confirmed_at=timezone.now().isoformat())
    record.payload = payload
    record.event_type = "assistant_action_confirmed"
    record.message = "Owner-confirmed savings-goal action applied once."
    record.save(update_fields=["payload", "event_type", "message"])
    return _finished(user, payload, how, fields)


@transaction.atomic
def cancel(user, identity):
    _identity(identity)
    records = _records(user).filter(payload__proposal_id=identity)
    records.filter(event_type="assistant_action_pending").update(event_type="assistant_action_cancelled")
    record = records.select_for_update().first()
    if record is None:
        raise ActionError("This proposal is unavailable. Make a new request.")
    if record.payload["state"] == "confirmed":
        raise ActionConflict("This action was already saved. Check Budgets.")
    if record.event_type == "assistant_action_claimed":
        raise ActionConflict("This is already being done, so it can no longer be cancelled.")
    record.payload = {**record.payload, "state": "cancelled"}
    record.message = "Savings-goal proposal cancelled; no financial posting."
    record.save(update_fields=["payload", "message"])
    return {"message": "Cancelled. Nothing was saved."}
