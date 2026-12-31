"""Phone and desktop notifications through standard Web Push (owner decision 2026-12-03: Telegram plus Web Push, no
paid WhatsApp pushes).

- The person turns notifications on per device in Settings; the browser asks permission there.
- Each device's subscription is kept per person, encrypted under ALFRED's data folder. Dead ones (404 or 410 from the
  push service) are removed automatically.
- Payloads are encrypted end to end (RFC 8291, aes128gcm) with the device's own keys, so the browser's push service
  (Google's FCM for Chrome, Mozilla, Microsoft or Apple) carries only ciphertext. Requests are signed with ALFRED's own
  VAPID key (RFC 8292), made on this PC on first use and never committed or bundled.
- The same daily briefing as Telegram, at the hour the person picks, once a day.
- APP2-012: money alerts (off until the person turns them on) and an optional Sunday money summary; each opens its
  question in the chat. Quiet hours hold every push except security alerts and a test the person asked for, and deliver
  them when quiet hours end.
- Only the known browser push services are ever called.
- Browsers allow push only on a secure page: localhost on this PC, or an HTTPS address a phone trusts.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import struct
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.utils import timezone

from alfred_ai.services import private_files

LOGGER = logging.getLogger(__name__)
PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
PUSH_SUFFIXES = (".notify.windows.com", ".push.apple.com")
MAX_DEVICES, RECORD_SIZE = 10, 4096
MAX_HELD, MAX_ALERTS_A_RUN, SUNDAY_HOUR = 10, 5, 18
BRIEFING_QUESTION = "What is in today's briefing?"  # APP2-005: a tap opens the chat with this; ALFRED answers it from records
CONTACT = "https://github.com/sourabh48/alfred_ai"


class PushError(Exception):
    """A message safe to show the person."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(str(text) + "=" * (-len(str(text)) % 4))


def _root() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "web-push"


def _write(path: Path, data: dict) -> None:
    from alfred_private_storage import private_directory
    from apps.integrations.models import _encrypt_token
    private_directory(path.parent)
    private_files.replace_text(path, _encrypt_token(json.dumps(data)))


@contextmanager
def _locked():
    """The web server and the worker both change these files, so each change is read and written back in one turn."""
    from alfred_private_storage import private_directory
    private_directory(_root())
    try:
        with private_files.locked(_root() / "web-push.lock"):
            yield
    except OSError:
        raise PushError("ALFRED could not open its notification settings just now. Try again in a minute.") from None


def _read(path: Path, *, change=False) -> dict:
    """change: read to be written back. Trouble then stops the change instead of saving an empty list over the devices."""
    from apps.integrations.models import _decrypt_token
    try:
        text = private_files.read_text(path)
    except OSError:
        if change:
            raise
        return {}
    if text is None:
        return {}
    try:
        data = json.loads(_decrypt_token(text))
    except Exception:  # damaged, or from another PC's key
        data = None
    if not isinstance(data, dict):
        if change:
            private_files.set_aside(path)
        return {}
    return data


def _vapid() -> ec.EllipticCurvePrivateKey:
    path = _root() / "vapid.json"
    found = _read(path).get("private")
    if not found:
        with _locked():
            found = _read(path, change=True).get("private")
            if not found:
                key = ec.generate_private_key(ec.SECP256R1())
                found = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
                _write(path, {"private": found})
    return serialization.load_pem_private_key(found.encode(), None)


def _raw_public(key) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key() -> str:
    """The applicationServerKey a browser subscribes with."""
    return _b64(_raw_public(_vapid()))


def _person_path(user) -> Path:
    return _root() / f"user-{int(user.pk)}.json"


def _person(user, *, change=False) -> dict:
    data = _read(_person_path(user), change=change)
    return {"devices": [d for d in data.get("devices", []) if isinstance(d, dict)], "hour": data.get("hour"), "pushed": data.get("pushed", ""),
            "alerts": data.get("alerts") is True, "sunday": data.get("sunday") is True, "quiet": data.get("quiet") or None,
            "quiet_on": data.get("quiet_on", ""), "alerted": list(data.get("alerted") or [])[-500:], "held": list(data.get("held") or [])[-MAX_HELD:],
            "checked": data.get("checked", ""), "summary": data.get("summary", "")}


def allowed_endpoint(endpoint) -> bool:
    parts = urlsplit(str(endpoint or ""))
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and not parts.username and (host in PUSH_HOSTS or host.endswith(PUSH_SUFFIXES))


def status(user) -> dict:
    person = _person(user)
    return {"devices": [{"id": d["id"], "name": d.get("name", ""), "added": d.get("added", "")} for d in person["devices"]],
            "hour": person["hour"], "alerts": person["alerts"], "sunday": person["sunday"], "quiet": person["quiet"],
            "held": len(person["held"]), "public_key": public_key()}


def subscribe(user, subscription: dict, name: str = "", *, phone: bool = False) -> dict:
    keys = subscription.get("keys") if isinstance(subscription, dict) else None
    endpoint = subscription.get("endpoint") if isinstance(subscription, dict) else None
    if not allowed_endpoint(endpoint) or len(str(endpoint)) > 1000 or not isinstance(keys, dict):
        raise PushError("This browser's push service is not one ALFRED knows. Use Chrome, Edge, Firefox or Safari.")
    try:
        p256dh, auth = _unb64(keys["p256dh"]), _unb64(keys["auth"])
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256dh)
    except Exception:
        raise PushError("The browser sent an unusable subscription. Turn notifications off and on again.") from None
    if len(auth) != 16:
        raise PushError("The browser sent an unusable subscription. Turn notifications off and on again.")
    with _locked():
        person = _person(user, change=True)
        devices = [d for d in person["devices"] if d["endpoint"] != endpoint]
        devices.append({"id": secrets.token_hex(4), "endpoint": endpoint, "p256dh": _b64(p256dh), "auth": _b64(auth),
                        "name": " ".join(str(name or "").split())[:60] or "This device", "added": timezone.localdate().isoformat(),
                        "phone": phone is True})  # the phone app, reached over ALFRED Link, where only /m/ pages answer
        _write(_person_path(user), {**person, "devices": devices[-MAX_DEVICES:]})
    return status(user)


def remove(user, *, device_id=None, endpoint=None) -> dict:
    with _locked():
        person = _person(user, change=True)
        person["devices"] = [d for d in person["devices"] if d["id"] != device_id and d["endpoint"] != endpoint]
        _write(_person_path(user), person)
    return status(user)


def set_hour(user, hour) -> dict:
    if hour is not None and (isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23):
        raise PushError("Choose an hour from 0 to 23, or no briefing.")
    with _locked():
        person = _person(user, change=True)
        _write(_person_path(user), {**person, "hour": hour})
    return status(user)


def _check_quiet(quiet) -> None:
    if quiet is not None and (not isinstance(quiet, list) or len(quiet) != 2 or quiet[0] == quiet[1]
                              or any(isinstance(h, bool) or not isinstance(h, int) or not 0 <= h <= 23 for h in quiet)):
        raise PushError("Choose two different hours for quiet hours, or none.")


def _quiet_since(person, quiet) -> dict:
    """The hours and the day they were chosen; saving the same hours again keeps that day."""
    return {"quiet": quiet, "quiet_on": person["quiet_on"] if quiet == person["quiet"] else timezone.localdate().isoformat()}


def quiet_hours(user) -> tuple:
    """([from, to) hours or None, the day they were chosen or "")."""
    person = _person(user)
    return person["quiet"], person["quiet_on"]


def set_quiet(user, quiet) -> None:
    _check_quiet(quiet)
    with _locked():
        person = _person(user, change=True)
        if quiet != person["quiet"]:
            _write(_person_path(user), {**person, **_quiet_since(person, quiet)})


def forget(user) -> None:
    """Remove my data: the quiet hours and the texts still waiting go; the devices and which alerts are on stay."""
    with _locked():
        if _person_path(user).exists():
            _write(_person_path(user), {**_person(user, change=True), "quiet": None, "quiet_on": "", "held": [], "alerted": []})


def set_alerts(user, alerts, sunday, quiet) -> dict:
    """Money alerts and the Sunday summary on or off, and quiet hours [from, to) or None."""
    from apps.ml_engine.services.money_alerts import collect
    if not isinstance(alerts, bool) or not isinstance(sunday, bool):
        raise PushError("Turn money alerts and the Sunday summary on or off.")
    _check_quiet(quiet)
    # Turning alerts on counts what is already there as seen, so only new charges alert.
    seen = [alert["id"] for alert in collect(user, timezone.localdate())] if alerts and not _person(user)["alerts"] else []
    with _locked():
        person = _person(user, change=True)
        _write(_person_path(user), {**person, "alerts": alerts, "sunday": sunday, **_quiet_since(person, quiet),
                                      "alerted": (person["alerted"] + seen)[-500:]})
    return status(user)


def _quiet(person, hour) -> bool:
    if not person["quiet"]:
        return False
    start, end = person["quiet"]
    return start <= hour < end if start < end else hour >= start or hour < end


def after_quiet(user, hour) -> int:
    """The hour itself, or the hour quiet hours end when it falls inside them."""
    person = _person(user)
    return person["quiet"][1] if _quiet(person, hour) else hour


def _hkdf(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]  # one block is enough for 32 bytes or fewer


def encrypt(payload: bytes, p256dh: bytes, auth: bytes, *, salt: bytes | None = None, server_key=None) -> bytes:
    """RFC 8291 aes128gcm: one record, readable only by the device that holds the matching private key."""
    receiver = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256dh)
    server_key = server_key or ec.generate_private_key(ec.SECP256R1())
    server_public, salt = _raw_public(server_key), salt or secrets.token_bytes(16)
    shared = server_key.exchange(ec.ECDH(), receiver)
    ikm = _hkdf(auth, shared, b"WebPush: info\x00" + p256dh + server_public, 32)
    key = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    if len(payload) + 17 > RECORD_SIZE:
        raise PushError("That notification is too long.")
    return salt + struct.pack("!IB", RECORD_SIZE, len(server_public)) + server_public + AESGCM(key).encrypt(nonce, payload + b"\x02", None)


def _vapid_header(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    key = _vapid()
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": CONTACT}
    signing = f"{_b64(json.dumps({'typ': 'JWT', 'alg': 'ES256'}).encode())}.{_b64(json.dumps(claims).encode())}"
    r, s = decode_dss_signature(key.sign(signing.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={signing}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={_b64(_raw_public(key))}"


def send(user, title: str, body: str, url: str = "/", *, ask: str = "", urgent: bool = False) -> int:
    """Send one notification to each of the person's devices; returns how many push services accepted it. In quiet hours
    it is held instead (0), unless urgent. With `ask`, a tap opens that question in the chat: the phone app on a phone,
    Ask ALFRED on a computer; nothing is asked until the person sends it."""
    from alfred_ai.services import public_http
    from alfred_ai.services.public_http import PublicHTTPError
    if not urgent:
        with _locked():
            person = _person(user, change=True)
            if _quiet(person, timezone.localtime().hour):
                _write(_person_path(user), {**person, "held": (person["held"] + [[title, body, url, ask]])[-MAX_HELD:]})
                return 0
    delivered, dead = 0, []
    for device in _person(user)["devices"]:
        if not allowed_endpoint(device["endpoint"]):
            dead.append(device["id"])
            continue
        # In the fragment, so the question never travels in a request URL.
        target = (("/m/#ask=" if device.get("phone") else "/ai/insights/?scope=finance#ask=") + quote(ask[:300])) if ask else url
        text = body[:3000]
        while len(payload := json.dumps({"title": title[:120], "body": text, "url": target if target.startswith("/") else "/"},
                                        ensure_ascii=False).encode()) + 17 > RECORD_SIZE and text:
            text = text[:len(text) * 9 // 10]  # a letter of an Indian script takes three bytes
        try:
            response = public_http.request("POST", device["endpoint"], data=encrypt(payload, _unb64(device["p256dh"]), _unb64(device["auth"])),
                                           headers={"TTL": "86400", "Urgency": "normal", "Content-Encoding": "aes128gcm",
                                                    "Content-Type": "application/octet-stream", "Authorization": _vapid_header(device["endpoint"])},
                                           content_types=None,  # success is the status; the reply body is never read
                                           accepted_statuses=(200, 201, 202, 404, 410), max_bytes=100_000)
        except PublicHTTPError as exc:
            LOGGER.warning("A push notification was not delivered (%s).", exc)  # a fixed reason code, never the endpoint
            continue
        if response.status in (404, 410):  # the browser dropped this subscription
            dead.append(device["id"])
        else:
            delivered += 1
    for device_id in dead:
        try:
            remove(user, device_id=device_id)
        except PushError:
            LOGGER.warning("A device that no longer takes notifications could not be removed now; the next one tries again.")
    return delivered


def push_due() -> int:
    """Held pushes once quiet hours end; today's briefing, once, at each person's chosen hour; money alerts at most once an
    hour; the Sunday summary once, at the briefing hour (18:00 if none)."""
    from django.contrib.auth import get_user_model
    from alfred_ai.services.briefing import as_text, build
    now, sent = timezone.localtime(), 0
    today = now.date().isoformat()
    for path in _root().glob("user-*.json") if _root().is_dir() else []:
        number = path.stem.removeprefix("user-")
        user = get_user_model().objects.filter(pk=int(number), is_active=True).first() if number.isdigit() else None
        if user is None:
            continue
        try:
            person = _person(user)
            if not person["devices"]:
                continue
            sent += _release_held(user, person, now)
            sent += _money(user, person, now)
            if person["hour"] != now.hour or person["pushed"] == today:
                continue
            lines = build(user, now.date())
            with _locked():  # marked first, so a failed send is never repeated the same day
                _write(_person_path(user), {**_person(user, change=True), "pushed": today})
            if lines:
                sent += _send_or_hold(user, [[f"ALFRED briefing for {now:%A} {now.day} {now:%B}", as_text(lines), "/", BRIEFING_QUESTION]])
        except PushError as exc:  # one person's trouble does not cost the next one theirs
            LOGGER.warning("Notifications for one person wait for the next look (%s).", exc)
    return sent


def _send_or_hold(user, items) -> int:
    """Send [title, body, url, ask] items that are already marked as sent; what ALFRED itself could not send is held for the
    next look instead of being lost."""
    sent = 0
    for number, (title, body, url, ask) in enumerate(items):
        try:
            sent += send(user, title, body, url, ask=ask)
        except PushError as exc:
            LOGGER.warning("Notifications are held for the next look (%s).", exc)
            with _locked():
                person = _person(user, change=True)
                _write(_person_path(user), {**person, "held": (person["held"] + items[number:])[-MAX_HELD:]})
            break
    return sent


def _release_held(user, person, now) -> int:
    if not person["held"] or _quiet(person, now.hour):
        return 0
    with _locked():
        _write(_person_path(user), {**_person(user, change=True), "held": []})
    return _send_or_hold(user, person["held"])


def _money(user, person, now) -> int:
    from apps.ml_engine.services.money_alerts import collect, unseen
    from apps.ml_engine.services.preferences import known
    from apps.ml_engine.services.task_bots import money_review
    answers_only = known(user).get("suggestions") == "answers"  # alerts still count as seen, so switching back brings no old ones
    sent, today, hour = 0, now.date(), now.strftime("%Y-%m-%dT%H")
    if person["sunday"] and now.weekday() == 6 and now.hour == (SUNDAY_HOUR if person["hour"] is None else person["hour"]) \
            and person["summary"] != today.isoformat():
        with _locked():
            _write(_person_path(user), {**_person(user, change=True), "summary": today.isoformat()})
        items = [] if answers_only else money_review(user, today)
        if items:
            sent += _send_or_hold(user, [["Your week in money", "\n".join(f"{item['title']}. {item['detail']}" for item in items),
                                          "/expenses/", "How did my spending go this week compared with last week?"]])
    if not person["alerts"] or person["checked"] == hour:
        return sent
    now_there = collect(user, today)
    over = not any(alert["id"].startswith("shortfall:") for alert in now_there)  # the next shortfall is a new one
    kept = lambda told: [key for key in told if not (over and key.startswith("shortfall:"))]
    found = unseen(now_there, kept(person["alerted"]), today)[:MAX_ALERTS_A_RUN]
    with _locked():  # marked first: an alert is never sent twice
        latest = _person(user, change=True)
        _write(_person_path(user), {**latest, "checked": hour, "alerted": (kept(latest["alerted"]) + [a["id"] for a in found])[-500:]})
    return sent + _send_or_hold(user, [] if answers_only else [[alert["title"], alert["body"], "/expenses/", alert["ask"]] for alert in found])
