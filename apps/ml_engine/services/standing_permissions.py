"""ASSIST2-029: a remembered yes for harmless actions (owner 2026-12-23).

On the card for a reminder, a market watch, a value alert or one home device, the person can tick "don't ask again". The
next time they ask for the same kind of thing on this PC it is done at once. A home device is remembered one by one, never
"all devices" and never a scene, which switches several and can be changed later. Money, trips, messages, deletions and saving a routine always ask, whatever is stored here, and each
remembered yes is listed in Settings with a way to take it back. The action itself runs through the same checks as Confirm.
"""
from __future__ import annotations

from django.utils import timezone

from .chat_reminders import _store

KEY = "remembered_actions"
KINDS = {"add_reminder": "Reminders", "add_watch": "Market watches", "set_value_alert": "Investment value alerts"}


def key(action, fields):
    """What a yes would cover, or None when this action must always ask."""
    if action in KINDS:
        return action
    if action == "home_switch" and isinstance(fields, dict) and isinstance(fields.get("entity_id"), str) and not fields["entity_id"].startswith("scene."):
        return f"home_switch:{fields['entity_id']}"
    return None


def listing(user):
    from .persistent_memory import _owner
    store = _store()
    with store._transaction() as db:
        saved = store._sync_state(db, _owner(user)).get(KEY, {})
    return [{"key": name, **item} for name, item in sorted(saved.items())]


def _change(user, change):
    from .persistent_memory import _owner
    store, owner = _store(), _owner(user)
    with store._transaction() as db:
        state = store._sync_state(db, owner)
        saved = dict(state.get(KEY, {}))
        change(saved)
        state[KEY] = saved
        store._write_sync_state(db, owner, state)


def remember(user, action, fields, message=""):
    name = key(action, fields)
    if name is None:
        return False
    label = KINDS.get(action) or f"Home: {message.removeprefix('Turned on ').removeprefix('Turned off ').removeprefix('Started ').rstrip('.') or fields['entity_id']}"
    _change(user, lambda saved: saved.update({name: {"label": label[:120], "since": timezone.now().isoformat(timespec="seconds")}}))
    return True


def forget(user, name):
    _change(user, lambda saved: saved.pop(name, None))
    return listing(user)


def run(user, proposal):
    """Do a prepared action the person already said yes to for good; None when it still has to be confirmed, as it always has
    to when the local model worked out what was meant."""
    from .assistant_actions import confirm
    name = key(proposal["action"], proposal["fields"])
    if name is None or proposal.get("read_by_model") or name not in {item["key"] for item in listing(user)}:
        return None
    return confirm(user, proposal["proposal_id"], proposal["action"], proposal["fields"], how="your remembered yes")
