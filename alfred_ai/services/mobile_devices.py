"""ALFRED Link phones (LINK2-002, owner design 2026-12-03): pairing by QR code and passkey, approved on the PC.

- The PC shows a QR code (valid 5 minutes). The phone opens it at the ALFRED Link address, makes a passkey and its own
  device key, and both screens show the same 4-digit code; the person approves the phone on the PC. No passwords.
- Phones never get a cookie. Each request carries a 15-minute access token; a refresh token works only with a signature
  from the phone's own non-extractable key, and a fresh passkey is needed every 7 days and before sensitive views.
- Revoking a phone blocks it on its next request; the phone then wipes what it kept, files waiting to be sent included.
  So "revoked" is said only for a phone the list marks as removed, never for a list that could not be read or a phone that
  is not on it (an older backup was restored). Every phone action is audited.
- New pairings and bursts of failed sign-ins alert the owner by Web Push and Telegram (when they turned those on).
- Phones only use the ALFRED Link https address (owner 2026-12-03), so passkeys are bound to it. Tailscale identity
  headers are never trusted.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone as tz
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache

from . import passkeys, private_files

logger = logging.getLogger(__name__)
PAIR_SECONDS = 300
ACCESS_SECONDS = 900
PASSKEY_DAYS = 7
SENSITIVE_SECONDS = 300
CLOCK_SKEW = 120
FAIL_LIMIT, FAIL_WINDOW = 10, 300
MAX_DEVICES = 10
AUDIT_KEEP = 20000
SALT = "alfred-link-access"
_lock = threading.Lock()
_rp = {"at": 0.0, "id": ""}


class MobileError(Exception):
    def __init__(self, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.status, self.extra = status, extra


def folder() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "mobile-devices"


def _now() -> float:
    return time.time()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _load(*, start_again=False) -> dict:
    """The paired phones. A list that cannot be read is a 503, never an empty list; pairing a phone sets a damaged one aside."""
    from apps.integrations.models import _decrypt_token
    path = folder() / "devices.json"
    try:
        text = private_files.read_text(path)
        if text is None:
            return {"devices": {}}
        try:
            data = json.loads(_decrypt_token(text))
        except ValueError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("devices"), dict):
            return data
        if start_again:
            private_files.set_aside(path)
            return {"devices": {}}
    except OSError:
        raise MobileError("ALFRED could not read its list of paired phones just now. Try again in a minute.", 503) from None
    raise MobileError("ALFRED's list of paired phones is damaged. On the PC, open Settings > Remote access and pair this phone again.", 503)


def _save(data: dict) -> None:
    from alfred_private_storage import private_directory
    from apps.integrations.models import _encrypt_token
    private_directory(folder())
    try:
        private_files.replace_text(folder() / "devices.json", _encrypt_token(json.dumps(data)))
    except OSError:
        raise MobileError("ALFRED could not save its list of paired phones just now. Try again in a minute.", 503) from None


def rp_id() -> str:
    """ALFRED Link's own https host, from the helper (never from a request header)."""
    if _now() - _rp["at"] < 60 and _rp["id"]:
        return _rp["id"]
    from . import alfred_link
    address = alfred_link.status().get("address", "")
    host = address.removeprefix("https://").rstrip("/")
    if not host:
        raise MobileError("Turn on Remote access and finish its setup first, so phones have an address to use.", 409)
    _rp.update(at=_now(), id=host)
    return host


def origin() -> str:
    """The only page address a phone's passkey may be used from."""
    return f"https://{rp_id()}"


# ---- audit and alerts ----------------------------------------------------------------------------------------------

DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{16}")  # secrets.token_urlsafe(12)


def _known_shape(device_id):
    """A device id as ALFRED makes them, else None: an unauthenticated caller's text never reaches the log or a cache key."""
    return device_id if isinstance(device_id, str) and DEVICE_ID.fullmatch(device_id) else None


def audit(device_id: str | None, user_id: int | None, action: str, status: int) -> None:
    from alfred_private_storage import private_directory
    device_id = _known_shape(device_id)
    entry = {"at": datetime.now(tz.utc).isoformat(timespec="seconds"), "device": device_id, "user": user_id,
             "action": str(action)[:120], "status": int(status)}
    try:
        with _lock:
            private_directory(folder())
            path = folder() / "audit.jsonl"
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
            if path.stat().st_size > AUDIT_KEEP * 220:
                lines = path.read_text(encoding="utf-8").splitlines()[-AUDIT_KEEP:]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        logger.warning("Phone audit entry not written", exc_info=True)


def audit_for(user, device_id: str, limit: int = 15) -> list[dict]:
    try:
        lines = (folder() / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in reversed(lines):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if item.get("device") == device_id:  # devices(user) lists only their own random ids; token calls carry no user
            found.append({key: item.get(key) for key in ("at", "action", "status")})
            if len(found) >= limit:
                break
    return found


def alert(user, text: str) -> None:
    """Web Push to the person's subscribed devices; Telegram when they turned its messages on."""
    from . import telegram_bot, web_push
    try:
        web_push.send(user, "ALFRED security", text, "/settings/#settingsRemoteAccess", urgent=True)  # never held by quiet hours
    except Exception:
        logger.info("Security alert not pushed", exc_info=True)
    try:
        if telegram_bot.configured() and telegram_bot.push_setting(user).get("on"):
            for chat in telegram_bot.links_for(user):
                telegram_bot.send(chat, f"ALFRED security: {text}")
    except Exception:
        logger.info("Security alert not sent to Telegram", exc_info=True)


def failed(user, device_id: str | None, client: str, action: str) -> None:
    """Count a failed phone sign-in; at 10 within 5 minutes the owner is alerted (at most once an hour)."""
    device_id = _known_shape(device_id)
    audit(device_id, getattr(user, "pk", None), f"refused: {action}", 401)
    key = "mobile-fail:" + _hash(f"{device_id or ''}|{client}")
    count = cache.get(key, 0) + 1
    cache.set(key, count, FAIL_WINDOW)
    if count < FAIL_LIMIT or not cache.add("mobile-fail-alerted:" + (device_id or client), 1, 3600):
        return
    people = [user] if user is not None else list(get_user_model().objects.filter(is_superuser=True, is_active=True))
    for person in people:
        alert(person, "Many failed phone sign-ins to ALFRED in the last few minutes. If that was not you, revoke the "
                      "phone in Settings > Remote access, or turn Remote access off.")


# ---- pairing ---------------------------------------------------------------------------------------------------------

def _ticket(secret: str) -> tuple[str, dict]:
    if not isinstance(secret, str) or not 20 <= len(secret) <= 100:
        raise MobileError("This pairing link is not valid. Show a new QR code on the PC.", 404)
    key = "mobile-pair:" + _hash(secret)
    found = cache.get(key)
    if not isinstance(found, dict) or found.get("expires", 0) < _now():
        raise MobileError("This pairing QR code expired. Show a new one on the PC.", 404)
    return key, found


def _by_id(user, ticket_id: str) -> tuple[str, dict]:
    key = cache.get(f"mobile-pair-id:{ticket_id}") if isinstance(ticket_id, str) and len(ticket_id) < 64 else None
    found = cache.get(key) if key else None
    if not isinstance(found, dict) or found.get("user") != user.pk or found.get("expires", 0) < _now():
        raise MobileError("That pairing expired. Start again.", 404)
    return key, found


def start(user) -> dict:
    """A 5-minute QR code for the phone, made on the PC by the signed-in person."""
    from . import qr
    host = rp_id()
    with _lock:
        paired = _load(start_again=True)["devices"].values()
    active = [d for d in paired if d.get("user") == user.pk and not d.get("revoked_at")]
    if len(active) >= MAX_DEVICES:
        raise MobileError(f"You already have {MAX_DEVICES} phones paired. Revoke one first.")
    secret, ticket_id = secrets.token_urlsafe(32), secrets.token_urlsafe(12)
    key = "mobile-pair:" + _hash(secret)
    cache.set(key, {"id": ticket_id, "user": user.pk, "state": "waiting", "expires": _now() + PAIR_SECONDS,
                    "challenge": passkeys.b64(secrets.token_bytes(32)), "handle": passkeys.b64(secrets.token_bytes(16))}, PAIR_SECONDS)
    cache.set(f"mobile-pair-id:{ticket_id}", key, PAIR_SECONDS)
    url = f"https://{host}/pair/#{secret}"  # the secret stays in the fragment: never in a request line or a log
    return {"ticket": ticket_id, "url": url, "qr": qr.svg(url, label="QR code that pairs a phone with ALFRED"),
            "minutes": PAIR_SECONDS // 60}


def options(secret: str) -> dict:
    """What the phone needs to make its passkey for ALFRED Link's address."""
    _, found = _ticket(secret)
    if found["state"] != "waiting":
        raise MobileError("This QR code was already used. Show a new one on the PC.", 409)
    user = get_user_model().objects.get(pk=found["user"])
    return {"rp": {"id": rp_id(), "name": "ALFRED"}, "challenge": found["challenge"],
            "user": {"id": found["handle"], "name": user.get_username(), "displayName": user.get_full_name() or user.get_username()},
            "pubKeyCredParams": [{"type": "public-key", "alg": passkeys.ES256}, {"type": "public-key", "alg": passkeys.RS256}],
            "authenticatorSelection": {"residentKey": "preferred", "userVerification": "required"},
            "attestation": "none", "timeout": 120000}


def register(secret: str, *, name, credential: dict, device_key) -> dict:
    """Check the phone's new passkey and device key; the phone waits for approval on the PC with a matching code."""
    key, found = _ticket(secret)
    if found["state"] != "waiting":
        raise MobileError("This QR code was already used. Show a new one on the PC.", 409)
    name = (name or "").strip() if isinstance(name, str) else ""
    if not 1 <= len(name) <= 40:
        raise MobileError("Give this phone a name of up to 40 characters.")
    if not isinstance(credential, dict):
        raise MobileError("The passkey reply was not readable.")
    made = passkeys.register(client_data_json=credential.get("clientDataJSON"), attestation_object=credential.get("attestationObject"),
                             challenge=passkeys.unb64(found["challenge"]), rp_id=rp_id(), origin=origin())
    if not isinstance(device_key, str) or not passkeys.verify_device_signature(device_key, b"pair." + found["challenge"].encode(),
                                                                               credential.get("deviceSignature", "")):
        raise MobileError("The phone's own key could not be checked. Use an up-to-date Chrome or Safari.")
    code = f"{secrets.randbelow(10**4):04d}"
    cache.set(key, {**found, "state": "ready", "name": name, "code": code, "made": made, "device_key": device_key},
              max(1, int(found["expires"] - _now())))
    return {"code": code}


def pc_status(user, ticket_id: str) -> dict:
    _, found = _by_id(user, ticket_id)
    return {"state": found["state"], "name": found.get("name", ""), "code": found.get("code", "")}


def decide(user, ticket_id: str, approve: bool) -> dict:
    """The person on the PC approves or rejects the phone showing the same code."""
    key, found = _by_id(user, ticket_id)
    if found["state"] != "ready":
        raise MobileError("No phone is waiting for approval yet.", 409)
    if not approve:
        cache.set(key, {**found, "state": "rejected"}, 60)
        audit(None, user.pk, "pairing rejected", 200)
        return {"state": "rejected"}
    device_id, refresh = secrets.token_urlsafe(12), secrets.token_urlsafe(32)
    now = _now()
    with _lock:
        data = _load(start_again=True)
        data["devices"][device_id] = {"user": user.pk, "name": found["name"], **found["made"], "device_key": found["device_key"],
                                      "refresh": _hash(refresh), "paired_at": now, "passkey_at": now, "last_seen": now,
                                      "revoked_at": None}
        _save(data)
    cache.set(key, {**found, "state": "approved", "device": device_id, "refresh": refresh}, 120)
    audit(device_id, user.pk, "paired", 200)
    alert(user, f"A phone named {found['name']} was paired with your ALFRED. If that was not you, revoke it in Settings > Remote access.")
    return {"state": "approved"}


def phone_status(secret: str) -> dict:
    """The phone's check while it waits; once approved it gets its tokens, once."""
    key, found = _ticket(secret)
    if found["state"] != "approved":
        return {"state": found["state"], "code": found.get("code", "")}
    cache.delete(key)
    return {"state": "approved", "device": found["device"], "refresh": found["refresh"],
            "access": access_token(found["device"]), "expires_in": ACCESS_SECONDS}


# ---- signing in ----------------------------------------------------------------------------------------------------

def access_token(device_id: str) -> str:
    return signing.dumps({"d": device_id}, salt=SALT, compress=False)


def _device(device_id) -> dict:
    found = _load()["devices"].get(device_id) if isinstance(device_id, str) else None
    if not isinstance(found, dict):
        raise MobileError("This phone is not paired with ALFRED on this PC. Pair it again from the PC; files waiting on this phone are kept.", 401)
    if found.get("revoked_at"):
        raise MobileError("This phone was removed from ALFRED. Its saved data is being wiped.", 401, revoked=True)
    user = get_user_model().objects.filter(pk=found.get("user"), is_active=True).first()
    if user is None:
        raise MobileError("This phone's account is not active.", 401, revoked=True)
    return {**found, "id": device_id, "account": user}


def authenticate(request) -> tuple:
    """(user, device) for a phone request with a valid access token; raises MobileError otherwise."""
    if not getattr(request, "alfred_edge", False):
        raise MobileError("Phones use ALFRED Link's address.", 403)
    header = request.META.get("HTTP_AUTHORIZATION", "")
    if not header.startswith("Bearer "):
        raise MobileError("Sign in again.", 401)
    try:
        token = signing.loads(header[7:], salt=SALT, max_age=ACCESS_SECONDS)
    except signing.BadSignature:
        raise MobileError("Sign in again.", 401, expired=True) from None
    device = _device(token.get("d") if isinstance(token, dict) else None)
    if _now() - device["last_seen"] > 60:
        with _lock:
            data = _load()
            if device["id"] in data["devices"]:
                data["devices"][device["id"]]["last_seen"] = _now()
                _save(data)
    return device["account"], device


def refresh(device_id, token, stamp, signature) -> dict:
    """New tokens for a phone that proves it holds its own key; a passkey is needed every 7 days."""
    device = _device(device_id)
    if not isinstance(token, str) or not hmac.compare_digest(_hash(token), device.get("refresh", "")):
        raise MobileError("Sign in again.", 401, failed=True)
    if not isinstance(stamp, int) or abs(_now() - stamp) > CLOCK_SKEW or not passkeys.verify_device_signature(
            device["device_key"], f"refresh.{device_id}.{stamp}.{token}".encode(), signature):
        raise MobileError("Sign in again.", 401, failed=True)
    if _now() - device["passkey_at"] > PASSKEY_DAYS * 86400:
        raise MobileError("Use your passkey to continue.", 401, passkey=True)
    return _issue(device_id)


def _issue(device_id: str, **changes) -> dict:
    new = secrets.token_urlsafe(32)
    with _lock:
        data = _load()
        data["devices"][device_id].update(refresh=_hash(new), last_seen=_now(), **changes)
        _save(data)
    return {"access": access_token(device_id), "refresh": new, "expires_in": ACCESS_SECONDS}


def passkey_challenge(device_id) -> dict:
    device = _device(device_id)
    challenge = passkeys.b64(secrets.token_bytes(32))
    cache.set(f"mobile-pk:{device['id']}", challenge, 120)
    return {"challenge": challenge, "rpId": rp_id(), "allowCredentials": [{"type": "public-key", "id": device["credential_id"]}],
            "userVerification": "required", "timeout": 120000}


def passkey_sign_in(device_id, assertion: dict) -> dict:
    device = _device(device_id)
    challenge = cache.get(f"mobile-pk:{device['id']}")
    cache.delete(f"mobile-pk:{device['id']}")
    if not challenge or not isinstance(assertion, dict):
        raise MobileError("This passkey request expired. Try again.", 401, failed=True)
    try:
        count = passkeys.verify(stored=device, credential_id=assertion.get("id"), client_data_json=assertion.get("clientDataJSON"),
                                authenticator_data=assertion.get("authenticatorData"), signature=assertion.get("signature"),
                                challenge=passkeys.unb64(challenge), rp_id=rp_id(), origin=origin())
    except passkeys.PasskeyError as exc:
        raise MobileError(str(exc), 401, failed=True) from None
    return _issue(device["id"], sign_count=count, passkey_at=_now())


def passkey_fresh(device: dict, seconds: int = SENSITIVE_SECONDS) -> bool:
    """Sensitive views (L3) need a passkey within the last few minutes."""
    return _now() - float(device.get("passkey_at") or 0) <= seconds


# ---- the PC's list ---------------------------------------------------------------------------------------------------

def devices(user) -> list[dict]:
    def when(value):
        return datetime.fromtimestamp(value, tz.utc).isoformat(timespec="seconds") if value else None
    return [{"id": device_id, "name": d.get("name"), "paired_at": when(d.get("paired_at")), "last_seen": when(d.get("last_seen")),
             "passkey_at": when(d.get("passkey_at")), "revoked": bool(d.get("revoked_at")), "audit": audit_for(user, device_id)}
            for device_id, d in sorted(_load()["devices"].items(), key=lambda item: -(item[1].get("paired_at") or 0))
            if d.get("user") == user.pk]


def revoke(user, device_id) -> None:
    with _lock:
        data = _load()
        found = data["devices"].get(device_id) if isinstance(device_id, str) else None
        if not isinstance(found, dict) or found.get("user") != user.pk:
            raise MobileError("That phone is not one of yours.", 404)
        found.update(revoked_at=_now(), refresh="")
        _save(data)
    audit(device_id, user.pk, "revoked on the PC", 200)
    if found.get("push"):
        from . import web_push
        try:
            web_push.remove(user, endpoint=found["push"])  # a removed phone gets no more notifications
        except web_push.PushError:
            raise MobileError("The phone was removed, but ALFRED could not stop its notifications just now. Remove it again in a minute.", 503) from None


def set_push(device_id: str, endpoint: str) -> None:
    """Remember the phone's push subscription so removing the phone also stops its notifications."""
    with _lock:
        data = _load()
        if device_id in data["devices"]:
            data["devices"][device_id]["push"] = endpoint
            _save(data)
