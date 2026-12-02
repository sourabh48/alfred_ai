"""Phone and desktop notifications through standard Web Push (owner decision 2026-12-03: Telegram plus Web Push, no
paid WhatsApp pushes).

- The person turns notifications on per device in Settings; the browser asks permission there.
- Each device's subscription is kept per person, encrypted under ALFRED's data folder. Dead ones (404 or 410 from the
  push service) are removed automatically.
- Payloads are encrypted end to end (RFC 8291, aes128gcm) with the device's own keys, so the browser's push service
  (Google's FCM for Chrome, Mozilla, Microsoft or Apple) carries only ciphertext. Requests are signed with ALFRED's own
  VAPID key (RFC 8292), made on this PC on first use and never committed or bundled.
- The same daily briefing as Telegram, at the hour the person picks, once a day.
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
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.utils import timezone

LOGGER = logging.getLogger(__name__)
PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
PUSH_SUFFIXES = (".notify.windows.com", ".push.apple.com")
MAX_DEVICES, RECORD_SIZE = 10, 4096
CONTACT = "https://github.com/sourabh48/alfred_ai"
_lock = threading.Lock()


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
    temporary = path.with_suffix(".saving")
    temporary.write_text(_encrypt_token(json.dumps(data)), encoding="utf-8")
    os.replace(temporary, path)


def _read(path: Path) -> dict:
    from apps.integrations.models import _decrypt_token
    try:
        data = json.loads(_decrypt_token(path.read_text(encoding="utf-8")))
    except Exception:  # missing, unreadable or from another PC's key: treated as empty
        return {}
    return data if isinstance(data, dict) else {}


def _vapid() -> ec.EllipticCurvePrivateKey:
    path = _root() / "vapid.json"
    with _lock:
        found = _read(path).get("private")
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


def _person(user) -> dict:
    data = _read(_person_path(user))
    return {"devices": [d for d in data.get("devices", []) if isinstance(d, dict)], "hour": data.get("hour"), "pushed": data.get("pushed", "")}


def allowed_endpoint(endpoint) -> bool:
    parts = urlsplit(str(endpoint or ""))
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and not parts.username and (host in PUSH_HOSTS or host.endswith(PUSH_SUFFIXES))


def status(user) -> dict:
    person = _person(user)
    return {"devices": [{"id": d["id"], "name": d.get("name", ""), "added": d.get("added", "")} for d in person["devices"]],
            "hour": person["hour"], "public_key": public_key()}


def subscribe(user, subscription: dict, name: str = "") -> dict:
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
    with _lock:
        person = _person(user)
        devices = [d for d in person["devices"] if d["endpoint"] != endpoint]
        devices.append({"id": secrets.token_hex(4), "endpoint": endpoint, "p256dh": _b64(p256dh), "auth": _b64(auth),
                        "name": " ".join(str(name or "").split())[:60] or "This device", "added": timezone.localdate().isoformat()})
        _write(_person_path(user), {**person, "devices": devices[-MAX_DEVICES:]})
    return status(user)


def remove(user, *, device_id=None, endpoint=None) -> dict:
    with _lock:
        person = _person(user)
        person["devices"] = [d for d in person["devices"] if d["id"] != device_id and d["endpoint"] != endpoint]
        _write(_person_path(user), person)
    return status(user)


def set_hour(user, hour) -> dict:
    if hour is not None and (isinstance(hour, bool) or not isinstance(hour, int) or not 0 <= hour <= 23):
        raise PushError("Choose an hour from 0 to 23, or no briefing.")
    with _lock:
        person = _person(user)
        _write(_person_path(user), {**person, "hour": hour})
    return status(user)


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


def send(user, title: str, body: str, url: str = "/") -> int:
    """Send one notification to each of the person's devices; returns how many push services accepted it."""
    from alfred_ai.services import public_http
    from alfred_ai.services.public_http import PublicHTTPError
    payload = json.dumps({"title": title[:120], "body": body[:3000], "url": url if url.startswith("/") else "/"}).encode()
    delivered, dead = 0, []
    for device in _person(user)["devices"]:
        if not allowed_endpoint(device["endpoint"]):
            dead.append(device["id"])
            continue
        try:
            response = public_http.request("POST", device["endpoint"], data=encrypt(payload, _unb64(device["p256dh"]), _unb64(device["auth"])),
                                           headers={"TTL": "86400", "Urgency": "normal", "Content-Encoding": "aes128gcm",
                                                    "Content-Type": "application/octet-stream", "Authorization": _vapid_header(device["endpoint"])},
                                           content_types=("", "text/plain", "text/html", "application/json"),
                                           accepted_statuses=(200, 201, 202, 404, 410), max_bytes=100_000)
        except PublicHTTPError:
            LOGGER.warning("A push notification was not delivered.")
            continue
        if response.status in (404, 410):  # the browser dropped this subscription
            dead.append(device["id"])
        else:
            delivered += 1
    for device_id in dead:
        remove(user, device_id=device_id)
    return delivered


def push_due() -> int:
    """Today's briefing, once, at each person's chosen hour, on every device they turned on."""
    from django.contrib.auth import get_user_model
    from alfred_ai.services.briefing import as_text, build
    now, sent = timezone.localtime(), 0
    today = now.date().isoformat()
    for path in _root().glob("user-*.json") if _root().is_dir() else []:
        number = path.stem.removeprefix("user-")
        user = get_user_model().objects.filter(pk=int(number), is_active=True).first() if number.isdigit() else None
        if user is None:
            continue
        person = _person(user)
        if person["hour"] != now.hour or person["pushed"] == today or not person["devices"]:
            continue
        with _lock:  # marked first, so a failed send is never repeated the same day
            _write(_person_path(user), {**person, "pushed": today})
        lines = build(user, now.date())
        if lines:
            sent += send(user, f"ALFRED briefing for {now:%A} {now.day} {now:%B}", as_text(lines), "/")
    return sent
