"""Gmail and Outlook inbox summary, triage and organizing (ASSIST2-019, ASSIST2-020; owner decision 2026-12-02).

- Read-only first: Gmail asks for gmail.readonly, Outlook for Mail.Read and Calendars.Read. Organizing asks again, only
  when the person turns it on, for gmail.modify or Mail.ReadWrite (incremental consent).
- Summary and triage are worked out here with plain rules; nothing from the mailbox goes to Gemini or any model.
- Organizing changes only labels or categories, archive, read or unread, star or flag, and move to Trash. Never a
  permanent delete, never emptying Trash, never sending. Changes are proposed as a batch from the person's own rules (or
  their own pick) and happen only after they approve the ticked ones; each batch is logged and the last one can be undone.
- Refresh tokens are encrypted under ALFRED's data folder. Disconnect revokes Google's token; Microsoft has no revoke
  call for personal accounts, so its token is deleted here and Settings links to Microsoft's app-permissions page.
"""
from __future__ import annotations

import json
import os
import re
import secrets
from collections import Counter
from datetime import timedelta
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone

from alfred_ai.services import private_files, public_http
from alfred_ai.services.public_http import PublicHTTPError

GMAIL, GRAPH = "https://gmail.googleapis.com/gmail/v1/users/me", "https://graph.microsoft.com/v1.0/me"
READ = {"google": "https://www.googleapis.com/auth/gmail.readonly",
        "microsoft": "https://graph.microsoft.com/Mail.Read https://graph.microsoft.com/Calendars.Read offline_access"}
MODIFY = {"google": "https://www.googleapis.com/auth/gmail.modify", "microsoft": "https://graph.microsoft.com/Mail.ReadWrite"}
LABEL = {"google": "Gmail", "microsoft": "Outlook"}
ACTIONS = ("label", "archive", "read", "unread", "star", "trash")
FIELDS = ("from", "subject")
INBOX_SIZE, BATCH_SIZE, MAX_RULES, KEEP_BATCHES = 40, 100, 50, 20
MS_IDS = {"Prefer": 'IdType="ImmutableId"'}  # Outlook ids stay the same after a move, so undo can find the message
BILLS = re.compile(r"\b(invoice|bill|statement|payment due|receipt|emi|premium|due date)\b", re.I)
BULK = re.compile(r"no-?reply|newsletter|notifications?@|mailer", re.I)
REVOKE_MICROSOFT = "https://account.live.com/consent/Manage"


class MailboxError(Exception):
    """A message safe to show the person."""


def scope(provider, organize=False) -> str:
    return READ[provider] + (f" {MODIFY[provider]}" if organize else "")


def _path(user) -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "mailbox" / f"user-{int(user.pk)}.json"


def _load(user) -> dict:
    try:
        data = json.loads(private_files.read_text(_path(user)) or "{}")
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if k in LABEL and isinstance(v, dict)} if isinstance(data, dict) else {}


def _box(user, provider) -> dict:
    if provider not in LABEL:
        raise MailboxError("Choose Gmail or Outlook.")
    box = _load(user).get(provider) or {}
    if not box.get("refresh"):
        raise MailboxError(f"Connect {LABEL[provider]} in Settings first.")
    return box


def _change(user, change) -> None:
    """The web server and the worker both change this file."""
    from alfred_private_storage import private_directory
    private_directory(_path(user).parent)
    try:
        private_files.change_json(_path(user), change)
    except OSError:  # also a lock that stayed taken
        raise MailboxError("ALFRED could not open its mailbox settings just now. Try again in a minute.") from None


def _save_box(user, provider, changes) -> None:
    """Save only what changed, or what changes(box) makes of the box as it is now: a mailbox disconnected during a call to
    the mail service stays disconnected."""
    def change(data):
        if not (data.get(provider) or {}).get("refresh"):
            raise MailboxError(f"Connect {LABEL[provider]} in Settings first.")
        return {**data, provider: {**data[provider], **(changes(data[provider]) if callable(changes) else changes)}}
    _change(user, change)


def _granted(scopes: str, wanted: str) -> bool:
    # Google returns full scope URLs; Microsoft may return "Mail.Read" without its resource.
    return any(s == wanted or wanted.endswith("/" + s) for s in (scopes or "").split())


def status(user) -> dict:
    from alfred_ai.services import social_login
    ready = {p["id"] for p in social_login.configured()}
    data, found = _load(user), {}
    for provider in LABEL:
        box = data.get(provider) or {}
        found[provider] = {"available": provider in ready, "connected": bool(box.get("refresh")), "account": box.get("email", ""),
                           "organize": bool(box.get("organize")), "rules": box.get("rules", []), "pending": box.get("pending", []),
                           "log": box.get("log", [])[-5:][::-1]}
    return found


def connect(user, identity: dict, refresh_token: str | None, granted: str, organize: bool) -> None:
    from apps.integrations.models import _encrypt_token
    provider = identity["provider"]
    if provider not in LABEL:
        raise MailboxError("Only Gmail and Outlook mailboxes can be connected.")
    if not refresh_token:
        raise MailboxError(f"{LABEL[provider]} did not give ALFRED lasting access. Remove ALFRED from your account's app permissions and try again.")
    can_modify = _granted(granted, MODIFY[provider])
    if not (can_modify or _granted(granted, READ[provider].split()[0])):
        raise MailboxError(f"Tick \"read your email\" on {LABEL[provider]}'s screen so ALFRED can summarise your inbox.")
    if organize and not can_modify:
        raise MailboxError(f"Tick \"manage your email\" on {LABEL[provider]}'s screen to let ALFRED organise it.")
    def change(data):
        old = data.get(provider) or {}
        if old.get("email") and old["email"] != identity["email"]:
            old = {}  # another account: its rules and log do not carry over
        return {**data, provider: {**old, "email": identity["email"], "refresh": _encrypt_token(refresh_token), "organize": can_modify,
                                   "scope": scope(provider, can_modify), "rules": old.get("rules", []), "pending": [], "log": old.get("log", [])}}
    _change(user, change)


def disconnect(user, provider) -> dict:
    from apps.integrations.models import _decrypt_token
    from .connected_accounts import revoke_google
    box = {}
    _change(user, lambda data: box.update(data.pop(provider, None) or {}) or data)
    if provider == "google" and box.get("refresh"):
        revoke_google(user, _decrypt_token(box["refresh"]), box.get("email"))
    return status(user)


def _access(user, provider, box) -> str:
    from alfred_ai.services import social_login
    from apps.integrations.models import _decrypt_token, _encrypt_token
    client_id, secret = social_login._client(provider)
    form = {"grant_type": "refresh_token", "refresh_token": _decrypt_token(box["refresh"]), "client_id": client_id, "client_secret": secret}
    if provider == "microsoft":
        form["scope"] = box.get("scope") or scope(provider)
    try:
        token = public_http.request("POST", social_login.PROVIDERS[provider][2], headers={"Accept": "application/json"}, data=form).json()
    except PublicHTTPError as exc:
        raise MailboxError(f"{LABEL[provider]} refused ALFRED's access; connect it again in Settings." if exc.refused
                           else f"Could not reach {LABEL[provider]}. Try again later.") from None
    if not isinstance(token, dict) or not token.get("access_token"):
        raise MailboxError(f"{LABEL[provider]} refused ALFRED's access; connect it again in Settings.")
    if token.get("refresh_token"):  # Microsoft replaces the refresh token as it is used
        _save_box(user, provider, {"refresh": _encrypt_token(token["refresh_token"])})
    return token["access_token"]


def _call(token, method, url, params=None, body=None, headers=None):
    response = public_http.request(method, url, params=params, json_body=body, accepted_statuses=(200, 201, 202, 204),
                                   headers={"Authorization": f"Bearer {token}", "Accept": "application/json", **(headers or {})})
    return response.json() if response.status not in (202, 204) else {}


# ---- reading and triage (local only) -------------------------------------------------------------------------------

def _messages(token, provider) -> list:
    found = []
    if provider == "google":
        listing = _call(token, "GET", f"{GMAIL}/messages", {"q": "in:inbox newer_than:14d", "maxResults": INBOX_SIZE})
        for item in (listing.get("messages") or [])[:INBOX_SIZE]:
            try:
                message = _call(token, "GET", f"{GMAIL}/messages/{quote(str(item.get('id')), safe='')}",
                                {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
            except PublicHTTPError as exc:
                if exc.status == 404:  # deleted since the list was read
                    continue
                raise
            head = {h.get("name", "").lower(): h.get("value", "") for h in (message.get("payload") or {}).get("headers", [])}
            labels = [str(label) for label in message.get("labelIds") or []]
            found.append({"id": str(message.get("id") or item.get("id")), "from": parseaddr(head.get("from", ""))[1][:200] or head.get("from", "")[:200],
                          "name": parseaddr(head.get("from", ""))[0][:120], "subject": str(head.get("subject", ""))[:300],
                          "snippet": str(message.get("snippet") or "")[:300], "unread": "UNREAD" in labels, "starred": "STARRED" in labels,
                          "bulk": any(label in labels for label in ("CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS"))})
    else:
        page = _call(token, "GET", f"{GRAPH}/mailFolders/inbox/messages", {
            "$top": INBOX_SIZE, "$orderby": "receivedDateTime desc",
            "$select": "id,subject,from,receivedDateTime,isRead,flag,categories,bodyPreview"}, headers=MS_IDS)
        for item in (page.get("value") or [])[:INBOX_SIZE]:
            sender = (item.get("from") or {}).get("emailAddress") or {}
            found.append({"id": str(item.get("id") or ""), "from": str(sender.get("address") or "")[:200], "name": str(sender.get("name") or "")[:120],
                          "subject": str(item.get("subject") or "")[:300], "snippet": str(item.get("bodyPreview") or "")[:300],
                          "unread": item.get("isRead") is False, "starred": (item.get("flag") or {}).get("flagStatus") == "flagged", "bulk": False})
    return found


def bucket(message) -> str:
    """Triage with plain rules on this PC: bills, newsletters, needs a reply, or everything else."""
    text = f"{message['subject']} {message['snippet']}"
    bulk = message["bulk"] or BULK.search(message["from"]) or "unsubscribe" in message["snippet"].lower()
    if BILLS.search(text):
        return "bills"
    if bulk:
        return "newsletters"
    return "needs_reply" if message["unread"] and "?" in text else "other"


def inbox(user, provider) -> dict:
    box = _box(user, provider)
    try:
        messages = _messages(_access(user, provider, box), provider)
    except PublicHTTPError:
        raise MailboxError(f"Could not read your {LABEL[provider]} inbox right now. Try again later.") from None
    for message in messages:
        message["bucket"] = bucket(message)
    counts = Counter(m["bucket"] for m in messages)
    senders = Counter(m["name"] or m["from"] for m in messages).most_common(3)
    return {"provider": provider, "messages": messages, "summary": {
        "total": len(messages), "unread": sum(m["unread"] for m in messages), "buckets": {k: counts.get(k, 0) for k in ("needs_reply", "bills", "newsletters", "other")},
        "top_senders": [{"who": who, "count": count} for who, count in senders]}}


def calendar(user) -> list:
    """Outlook events in the next 14 days, read-only."""
    box = _box(user, "microsoft")
    now = timezone.now()
    try:
        page = _call(_access(user, "microsoft", box), "GET", f"{GRAPH}/calendarView", {
            "startDateTime": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "endDateTime": (now + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "$select": "subject,start,end,location,isAllDay", "$orderby": "start/dateTime", "$top": 50},
            headers={"Prefer": f'outlook.timezone="{timezone.get_current_timezone_name()}"'})
    except PublicHTTPError:
        raise MailboxError("Could not read your Outlook calendar right now. Try again later.") from None
    return [{"subject": str(e.get("subject") or "")[:200], "start": str((e.get("start") or {}).get("dateTime") or "")[:16],
             "end": str((e.get("end") or {}).get("dateTime") or "")[:16], "all_day": e.get("isAllDay") is True,
             "location": str((e.get("location") or {}).get("displayName") or "")[:200]} for e in page.get("value") or []]


# ---- rules, batches, log and undo ----------------------------------------------------------------------------------

def _check_action(action, label):
    if action not in ACTIONS:
        raise MailboxError("Choose label, archive, read, unread, star or trash.")
    label = " ".join(str(label or "").split())[:40]
    if action == "label" and not label:
        raise MailboxError("Name the label.")
    return label if action == "label" else ""


def add_rule(user, provider, rule: dict) -> dict:
    _box(user, provider)
    name, contains = " ".join(str(rule.get("name") or "").split())[:60], " ".join(str(rule.get("contains") or "").split())[:100]
    if not name or not contains or rule.get("field") not in FIELDS:
        raise MailboxError("Give the rule a name, choose From or Subject, and the words to look for.")
    label = _check_action(rule.get("action"), rule.get("label"))

    def add(box):
        if len(box.get("rules", [])) >= MAX_RULES:
            raise MailboxError(f"Up to {MAX_RULES} rules.")
        return {"rules": box.get("rules", []) + [{"id": secrets.token_hex(4), "name": name, "field": rule["field"], "contains": contains,
                                                  "action": rule["action"], "label": label, "on": True}]}
    _save_box(user, provider, add)
    return status(user)


def change_rule(user, provider, rule_id, *, on=None, delete=False) -> dict:
    box = _box(user, provider)
    if not any(r["id"] == rule_id for r in box.get("rules", [])):
        raise MailboxError("That rule is gone.")
    if delete:
        _save_box(user, provider, lambda now: {"rules": [r for r in now.get("rules", []) if r["id"] != rule_id]})
    elif isinstance(on, bool):
        _save_box(user, provider, lambda now: {"rules": [{**r, "on": on} if r["id"] == rule_id else r for r in now.get("rules", [])]})
    return status(user)


def _no_op(message, action) -> bool:
    return (action == "read" and not message["unread"]) or (action == "unread" and message["unread"]) or (action == "star" and message["starred"])


def propose(user, provider, *, ids=None, action=None, label=None) -> dict:
    """A batch waiting for approval: from the person's switched-on rules, or the action they chose for messages they picked."""
    box = _box(user, provider)
    if not box.get("organize"):
        raise MailboxError(f"Turn on organizing for {LABEL[provider]} first.")
    messages = inbox(user, provider)["messages"]
    changes = []
    if ids is not None:
        label = _check_action(action, label)
        wanted = {str(i) for i in ids}
        changes = [{"id": m["id"], "action": action, "label": label, "rule": "", "subject": m["subject"], "from": m["from"]}
                   for m in messages if m["id"] in wanted and not _no_op(m, action)]
    else:
        for message in messages:
            for rule in box.get("rules", []):
                if rule["on"] and rule["contains"].lower() in message[rule["field"]].lower() and not _no_op(message, rule["action"]):
                    changes.append({"id": message["id"], "action": rule["action"], "label": rule["label"], "rule": rule["name"],
                                    "subject": message["subject"], "from": message["from"]})
    _save_box(user, provider, {"pending": changes[:BATCH_SIZE]})
    return status(user)


def _gmail_label_id(token, name) -> str:
    for label in _call(token, "GET", f"{GMAIL}/labels").get("labels") or []:
        if label.get("name") == name:
            return str(label["id"])
    return str(_call(token, "POST", f"{GMAIL}/labels", body={"name": name, "labelListVisibility": "labelShow",
                                                             "messageListVisibility": "show"})["id"])


def _apply_one(token, provider, change) -> dict:
    """Make one change and return what undo needs."""
    ident, action = quote(change["id"], safe=""), change["action"]
    if provider == "google":
        url = f"{GMAIL}/messages/{ident}"
        before = set(_call(token, "GET", url, {"format": "minimal"}).get("labelIds") or [])
        if action == "trash":
            _call(token, "POST", f"{url}/trash")
            return {"untrash": True}
        touched = {"label": _gmail_label_id(token, change["label"]) if action == "label" else "", "archive": "INBOX",
                   "read": "UNREAD", "unread": "UNREAD", "star": "STARRED"}[action]
        adding = action in ("label", "unread", "star")
        _call(token, "POST", f"{url}/modify", body={"addLabelIds" if adding else "removeLabelIds": [touched]})
        return {"label_id": touched, "had": touched in before}
    url = f"{GRAPH}/messages/{ident}"
    before = _call(token, "GET", url, {"$select": "isRead,flag,categories"}, headers=MS_IDS)
    if action in ("archive", "trash"):
        _call(token, "POST", f"{url}/move", body={"destinationId": "archive" if action == "archive" else "deleteditems"}, headers=MS_IDS)
        return {"move_back": "inbox"}
    patch = {"label": {"categories": list(dict.fromkeys((before.get("categories") or []) + [change["label"]]))},
             "read": {"isRead": True}, "unread": {"isRead": False}, "star": {"flag": {"flagStatus": "flagged"}}}[action]
    _call(token, "PATCH", url, body=patch, headers=MS_IDS)
    return {"restore": {"label": {"categories": before.get("categories") or []}, "read": {"isRead": before.get("isRead") is True},
                        "unread": {"isRead": before.get("isRead") is True},
                        "star": {"flag": {"flagStatus": (before.get("flag") or {}).get("flagStatus") or "notFlagged"}}}[action]}


def _undo_one(token, provider, change) -> None:
    ident, undo = quote(change["id"], safe=""), change["undo"]
    if provider == "google":
        if undo.get("untrash"):
            _call(token, "POST", f"{GMAIL}/messages/{ident}/untrash")
        else:
            _call(token, "POST", f"{GMAIL}/messages/{ident}/modify", body={"addLabelIds" if undo["had"] else "removeLabelIds": [undo["label_id"]]})
    elif undo.get("move_back"):
        _call(token, "POST", f"{GRAPH}/messages/{ident}/move", body={"destinationId": undo["move_back"]}, headers=MS_IDS)
    else:
        _call(token, "PATCH", f"{GRAPH}/messages/{ident}", body=undo["restore"], headers=MS_IDS)


def apply(user, provider, ticked) -> dict:
    """Make only the ticked changes of the waiting batch, log them, and keep the batch for undo."""
    box = _box(user, provider)
    if not box.get("organize"):
        raise MailboxError(f"Turn on organizing for {LABEL[provider]} first.")
    pending = box.get("pending", [])
    chosen = [pending[i] for i in sorted({int(i) for i in ticked if isinstance(i, int) and 0 <= i < len(pending)})]
    if not chosen:
        raise MailboxError("Tick at least one change.")
    token, done = _access(user, provider, box), []
    for change in chosen:
        try:
            done.append({**change, "undo": _apply_one(token, provider, change), "result": "done"})
        except PublicHTTPError:
            done.append({**change, "result": "failed"})
    box = _box(user, provider)
    box["log"] = (box.get("log", []) + [{"id": secrets.token_hex(4), "at": timezone.now().isoformat(timespec="seconds"), "kind": "batch", "changes": done, "undone": False}])[-KEEP_BATCHES:]
    _save_box(user, provider, {"pending": [], "log": box["log"]})
    return status(user)


def undo_last(user, provider) -> dict:
    box = _box(user, provider)
    batches = [b for b in box.get("log", []) if b["kind"] == "batch" and not b["undone"]]
    if not batches:
        raise MailboxError("There is no batch to undo.")
    last, token, undone = batches[-1], _access(user, provider, box), []
    for change in reversed(last["changes"]):  # newest first: two rules may have changed the same message
        if change["result"] == "done":
            try:
                _undo_one(token, provider, change)
                undone.append({**change, "result": "undone"})
            except PublicHTTPError:
                undone.append({**change, "result": "undo failed"})
    box = _box(user, provider)
    for batch in box["log"]:
        if batch.get("id") == last["id"]:
            batch["undone"] = True
    box["log"] = (box["log"] + [{"id": secrets.token_hex(4), "at": timezone.now().isoformat(timespec="seconds"), "kind": "undo", "changes": undone, "undone": True}])[-KEEP_BATCHES:]
    _save_box(user, provider, {"log": box["log"]})
    return status(user)
