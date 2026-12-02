"""ALFRED on WhatsApp (ASSIST2-018, owner decision 2026-12-02), through Meta's official WhatsApp Business Cloud API only.

Like Telegram: trips, Career follow-ups, Home notices without money and public questions (telegram_bot.answer_for), and
the daily briefing if the person turns it on. Meta's servers see every message, which Settings says.

- Each person's own Cloud API keys (access token, phone number ID, app secret), saved encrypted in Settings; never a
  PC-wide or bundled key. Off until that person switches it on.
- Only the WhatsApp number that sent the person's one-time code from Settings gets answers.
- Only free replies: free-form text inside the 24-hour window that the person's own message opens. No template is ever
  sent (templates are paid). Since 1 October 2026 Meta gives each business number 1,000 free service messages a month
  and charges after that, so ALFRED stops at MONTHLY_LIMIT and never sends the 1,000th.
- Messages arrive at a webhook signed with the app secret (X-Hub-Signature-256). Reaching it from the internet needs a
  public address or tunnel, which is the owner's decision; nothing here opens one.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

LOGGER = logging.getLogger(__name__)
GRAPH = "https://graph.facebook.com/v23.0"
TOKEN, PHONE_ID, APP_SECRET = "ALFRED_WHATSAPP_ACCESS_TOKEN", "ALFRED_WHATSAPP_PHONE_NUMBER_ID", "ALFRED_WHATSAPP_APP_SECRET"
KEYS = (TOKEN, PHONE_ID, APP_SECRET)
WINDOW_SECONDS = 24 * 3600
MONTHLY_LIMIT = 950  # Meta's free tier is 1,000 service messages per number per month; a margin for retries and clock skew
CODE_SECONDS, WRONG_CODES_PER_HOUR = 600, 5
_lock = threading.Lock()


def _path() -> Path:
    import os
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "config" / "whatsapp.json"


def _load() -> dict:
    try:
        state = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    people = state.get("people") if isinstance(state, dict) and isinstance(state.get("people"), dict) else {}
    seen = state.get("seen") if isinstance(state, dict) and isinstance(state.get("seen"), list) else []
    return {"people": people, "seen": [str(item) for item in seen][-500:]}


def _save(state) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state), encoding="utf-8")
    temporary.replace(path)


def _person(state, user) -> dict:
    return state["people"].setdefault(str(user.pk), {"on": False, "verify": secrets.token_urlsafe(24), "number": "",
                                                     "last_in": 0, "month": "", "sent": 0, "push_hour": None, "pushed": ""})


def keys(user) -> dict:
    from alfred_ai.services import personal_keys
    return {name: personal_keys.own(user, name) for name in KEYS}


def is_on(user) -> bool:
    return bool((_load()["people"].get(str(user.pk)) or {}).get("on")) and all(keys(user).values())


def status(user) -> dict:
    with _lock:
        state = _load()
        person = _person(state, user)
        _save(state)
    month = timezone.localdate().strftime("%Y-%m")
    return {"keys_saved": all(keys(user).values()), "on": person["on"], "linked": bool(person["number"]),
            "number_end": person["number"][-4:] if person["number"] else "", "verify_token": person["verify"],
            "webhook_path": "/api/whatsapp/webhook/", "sent_this_month": person["sent"] if person["month"] == month else 0,
            "monthly_limit": MONTHLY_LIMIT, "push_hour": person["push_hour"]}


def update(user, *, on=None, push_hour="keep", unlink=False) -> dict:
    if on is not None and not isinstance(on, bool):
        raise ValueError("Choose on or off.")
    if push_hour != "keep" and push_hour is not None and (isinstance(push_hour, bool) or not isinstance(push_hour, int) or not 0 <= push_hour <= 23):
        raise ValueError("Choose an hour from 0 to 23, or no briefing.")
    if on and not all(keys(user).values()):
        raise ValueError("Save your WhatsApp access token, phone number ID and app secret first.")
    with _lock:
        state = _load()
        person = _person(state, user)
        if on is not None:
            person["on"] = on
        if push_hour != "keep":
            person["push_hour"] = push_hour
        if unlink:
            person["number"] = ""  # the open window stays, so the "Unlinked" confirmation still goes out
        _save(state)
    return status(user)


def new_code(user) -> str:
    code = f"{secrets.randbelow(10**8):08d}"
    cache.set(f"whatsapp:code:{code}", user.pk, CODE_SECONDS)
    return code


def verify_subscription(mode, token, challenge):
    """Meta's one-time GET check when the owner registers the webhook: echo the challenge for a known verify token."""
    if mode != "subscribe" or not isinstance(token, str) or not re.fullmatch(r"\d{1,20}", str(challenge or "")):
        return None
    known = [person["verify"] for person in _load()["people"].values() if person.get("verify")]
    return str(challenge) if any(hmac.compare_digest(token, item) for item in known) else None


def _owner_of(phone_id):
    from django.contrib.auth import get_user_model
    for pk, person in _load()["people"].items():
        user = get_user_model().objects.filter(pk=int(pk), is_active=True).first()
        if user is not None and person.get("on") and keys(user)[PHONE_ID] == phone_id:
            return user
    return None


def signed(user, body: bytes, signature) -> bool:
    secret = keys(user)[APP_SECRET]
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return bool(secret) and isinstance(signature, str) and hmac.compare_digest(expected, signature)


def receive(body: bytes, signature) -> list:
    """Check one webhook delivery and return the (user, sender, text, message id) to answer. Unsigned or unknown: nothing."""
    try:
        payload = json.loads(body)
        changes = [change["value"] for entry in payload["entry"] for change in entry["changes"] if change.get("field") == "messages"]
    except (ValueError, KeyError, TypeError):
        return []
    work = []
    for value in changes:
        user = _owner_of(str((value.get("metadata") or {}).get("phone_number_id") or ""))
        if user is None or not signed(user, body, signature):
            continue
        for message in value.get("messages") or []:
            if message.get("type") == "text" and isinstance((message.get("text") or {}).get("body"), str):
                work.append((user, str(message.get("from") or ""), message["text"]["body"], str(message.get("id") or "")))
    return work


def _link(user, sender, code) -> str:
    tries = f"whatsapp:wrong:{sender}"
    if cache.get(tries, 0) >= WRONG_CODES_PER_HOUR:
        return "Too many wrong codes. Try again in an hour."
    owner = cache.get(f"whatsapp:code:{code}") if re.fullmatch(r"\d{8}", code or "") else None
    if owner != user.pk:
        cache.set(tries, cache.get(tries, 0) + 1, 3600)
        return "That code is wrong or has expired. Get a new one in ALFRED: Settings, WhatsApp."
    cache.delete(f"whatsapp:code:{code}")
    with _lock:
        state = _load()
        person = _person(state, user)
        person["number"] = sender
        _save(state)
    from alfred_ai.services.telegram_bot import HELP
    return "Linked. " + HELP.replace("/unlink stops this chat", "Send unlink to stop")


def reply_text(user, sender, text) -> str | None:
    """The reply for one message from WhatsApp, or None when this sender gets no answer at all."""
    from alfred_ai.services.telegram_bot import answer_for
    words = " ".join(str(text or "").split())[:500]
    command, _, rest = words.partition(" ")
    person = _load()["people"].get(str(user.pk)) or {}
    if command.lower() in ("link", "/link") and rest:
        return _link(user, sender, rest.strip())
    if not person.get("number") or not hmac.compare_digest(person["number"], sender):
        return None  # only the linked number is answered; strangers get silence (a reply would cost a free message)
    if command.lower() in ("unlink", "/unlink"):
        update(user, unlink=True)
        return "Unlinked. This number gets no more answers."
    return answer_for(user, words)


def _send(user, to, text) -> bool:
    """One free-form reply, only inside the open 24-hour window and under the monthly free allowance."""
    from alfred_ai.services import public_http
    month = timezone.localdate().strftime("%Y-%m")
    with _lock:
        state = _load()
        person = _person(state, user)
        if person["month"] != month:
            person["month"], person["sent"] = month, 0
        if person["sent"] >= MONTHLY_LIMIT or time.time() - float(person["last_in"] or 0) >= WINDOW_SECONDS:
            _save(state)
            return False
        person["sent"] += 1  # counted first, so a failed send is never retried past the limit
        _save(state)
    found = keys(user)
    public_http.request("POST", f"{GRAPH}/{found[PHONE_ID]}/messages", headers={"Authorization": f"Bearer {found[TOKEN]}"},
                        json_body={"messaging_product": "whatsapp", "to": to, "type": "text",
                                   "text": {"body": text[:4000] or "-", "preview_url": False}}, max_bytes=200_000)
    return True


def handle(user, sender, text, message_id) -> bool:
    with _lock:  # Meta retries deliveries: each message is answered once
        state = _load()
        if message_id and message_id in state["seen"]:
            return False
        state["seen"] = (state["seen"] + [message_id])[-500:] if message_id else state["seen"]
        _save(state)
    reply = reply_text(user, sender, text)  # may link this number first
    if reply is None:
        return False
    with _lock:
        state = _load()
        person = _person(state, user)
        if person["number"] == sender:
            person["last_in"] = time.time()  # the person's own message opens the free 24-hour window
        _save(state)
    try:
        return _send(user, sender, reply)
    except Exception:
        LOGGER.warning("A WhatsApp reply was not sent.")
        return False


def push_due() -> int:
    """The daily briefing, for people who turned it on, only while their own message keeps the free window open."""
    from django.contrib.auth import get_user_model
    from alfred_ai.services.briefing import as_text, build
    now, sent = timezone.localtime(), 0
    today = now.date().isoformat()
    for pk, person in _load()["people"].items():
        if not person.get("on") or person.get("push_hour") != now.hour or person.get("pushed") == today or not person.get("number"):
            continue
        user = get_user_model().objects.filter(pk=int(pk), is_active=True).first()
        if user is None:
            continue
        with _lock:
            state = _load(); _person(state, user)["pushed"] = today; _save(state)
        lines = build(user, now.date())
        try:
            if lines and _send(user, person["number"], f"ALFRED briefing for {now:%A} {now.day} {now:%B}\n" + as_text(lines)):
                sent += 1
        except Exception:
            LOGGER.warning("A WhatsApp briefing was not sent.")
    return sent
