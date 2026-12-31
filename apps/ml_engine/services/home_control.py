"""Smart home through Home Assistant (L3-HOME, moved into 2.0 by the owner on 2026-12-13).

Each person connects their own Home Assistant on the home network: the address must be this PC or a private home-network
IP (no cloud hubs, no vendor clouds, no names that could resolve elsewhere) and the long-lived token is kept encrypted.
Reading a device's state is free; switching lights, plugs and switches, fans or a scene is an action card the person
approves, and is re-checked when it runs. Locks, garage doors and gates, alarms, cameras, heaters, geysers, gas and water
valves are never switched, including any plug or switch whose name says it powers one, and a scene is switched only when
every device it holds is allowed. Nothing in a page, document, message or agent can switch a device: only the person's
own request becomes a card.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import threading
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings

from alfred_ai.services.native_web import HOME_NETWORKS

SWITCHABLE = ("light", "switch", "fan", "scene")
READABLE = SWITCHABLE + ("sensor", "binary_sensor")
BLOCKED_DOMAINS = {"lock", "alarm_control_panel", "camera", "cover", "climate", "water_heater", "valve", "siren"}
BLOCKED_WORDS = re.compile(r"(?i)\b(?:lock|locks|garage|gate|gates|alarm|camera|cctv|heater|geyser|geysers|boiler|gas|stove|"
                           r"water|valve|pump|oven|iron|immersion)\b")
# A light may be called "Front Door Light"; a relay with such a name may open the door.
DOOR_WORDS = re.compile(r"(?i)\b(?:doors?|shutters?|latch|bolt|entrance)\b")
TIMEOUT = 8
MAX_BYTES = 2_000_000
_lock = threading.Lock()
_ASKING = r"^(?:(?:please|pls|kindly|can you|could you|would you|alfred,?)\s+)*"  # "can you switch the TV plug on please"
_PLEASE = r"(?:,?\s+please)?\s*[.!?]?$"
ON = re.compile(_ASKING + r"(?:turn|switch|put)\s+(?P<state>on|off)\s+(?:the\s+|my\s+)?(?P<name>.{1,80}?)" + _PLEASE + "|" +
                _ASKING + r"(?:turn|switch|put)\s+(?:the\s+|my\s+)?(?P<name2>.{1,80}?)\s+(?P<state2>on|off)" + _PLEASE + "|" +
                _ASKING + r"(?:activate|start|run|set)\s+(?:the\s+|my\s+)?(?P<scene>.{1,80}?)\s+(?:scene|mode)" + _PLEASE + "|" +
                _ASKING + r"(?:kill|cut|shut(?:\s+(?:off|down))?)\s+(?:the\s+|my\s+)?(?P<off_name>.{1,80}?)" + _PLEASE, re.I)  # "kill the TV plug"
ASK = re.compile(r"^(?:is|are)\s+(?:the\s+|my\s+)?(?P<name>.{1,80}?)\s+(?:on|off|open|closed|running)\s*\??$|"
                 r"^what(?:'s| is)\s+the\s+(?P<name2>.{1,80}?)\s*\??$", re.I)


class HomeError(ValueError):
    pass


def _path() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "config" / "home_assistant.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(path)


def _address(url):
    """(scheme, host, port) for a Home Assistant on this PC or the home network; anything else is refused."""
    parts = urlsplit(str(url or "").strip())
    try:
        ip = ipaddress.ip_address(parts.hostname or "")
        port = parts.port or (443 if parts.scheme == "https" else 8123)
    except ValueError:
        raise HomeError("Give Home Assistant's address as its home-network IP, like http://192.168.1.20:8123.") from None
    if parts.scheme not in ("http", "https") or not (ip.is_loopback or any(ip in net for net in HOME_NETWORKS)) or parts.path.strip("/"):
        raise HomeError("Home Assistant must be on this PC or your home network (an address like http://192.168.1.20:8123).")
    return parts.scheme, str(ip), port


def _call(connection, method, path, body=None):
    scheme, host, port = _address(connection["url"])
    from apps.integrations.models import _decrypt_token
    token = _decrypt_token(connection["token"])
    if not token:
        raise HomeError("Connect Home Assistant again: its saved token can no longer be read.")
    client = (HTTPSConnection if scheme == "https" else HTTPConnection)(host, port, timeout=TIMEOUT)
    try:
        client.request(method, path, body=json.dumps(body) if body is not None else None,
                       headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        response = client.getresponse()
        raw = response.read(MAX_BYTES + 1)
    except (OSError, HTTPException):
        raise HomeError("Home Assistant is not answering on your home network.") from None
    finally:
        client.close()
    if response.status == 401:
        raise HomeError("Home Assistant refused the token. Make a new long-lived token and connect again.")
    if response.status != 200 or len(raw) > MAX_BYTES:
        raise HomeError("Home Assistant did not accept that request.")
    try:
        return json.loads(raw)
    except ValueError:
        raise HomeError("Home Assistant sent an answer ALFRED could not read.") from None


def connection(user):
    return _load().get(str(user.pk))


def connect(user, url, token):
    """Check the address and token with Home Assistant, then keep them for this person (token encrypted)."""
    _address(url)
    token = str(token or "").strip()
    if not 20 <= len(token) <= 2000 or any(c.isspace() for c in token):
        raise HomeError("Paste the whole long-lived access token from your Home Assistant profile.")
    from apps.integrations.models import _encrypt_token
    saved = {"url": str(url).strip().rstrip("/"), "token": _encrypt_token(token)}
    _call(saved, "GET", "/api/")
    with _lock:
        data = _load(); data[str(user.pk)] = saved; _save(data)
    return {"url": saved["url"], "devices": len(devices(user))}


def disconnect(user):
    with _lock:
        data = _load()
        found = data.pop(str(user.pk), None) is not None
        _save(data)
    return found


def allowed(state):
    """True when ALFRED may switch this entity: an allowed kind, and nothing in its id or name says it is dangerous."""
    domain = str(state.get("entity_id", "")).split(".")[0]
    name = f"{state.get('entity_id', '')} {(state.get('attributes') or {}).get('friendly_name', '')}".replace("_", " ")
    return (domain in SWITCHABLE and domain not in BLOCKED_DOMAINS and not BLOCKED_WORDS.search(name)
            and not (domain == "switch" and DOOR_WORDS.search(name)))


def _states(user):
    saved = connection(user)
    if not saved:
        raise HomeError("Connect your Home Assistant first, on Ask ALFRED's Smart home card.")
    states = _call(saved, "GET", "/api/states")
    return [s for s in states if isinstance(s, dict) and str(s.get("entity_id", "")).split(".")[0] in READABLE] if isinstance(states, list) else []


def devices(user):
    return [{"entity_id": s["entity_id"], "name": (s.get("attributes") or {}).get("friendly_name") or s["entity_id"], "state": s.get("state"),
             "unit": (s.get("attributes") or {}).get("unit_of_measurement", ""), "switchable": allowed(s)} for s in _states(user)]


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower().replace("_", " ")) if w not in {"the", "my", "light", "lights", "lamp"}} or \
           set(re.findall(r"[a-z0-9]+", text.lower()))


def _find(states, name, domains):
    """The one entity whose friendly name best matches the spoken name; none or a tie gives no guess."""
    wanted = _words(name)
    scored = []
    for s in states:
        if s["entity_id"].split(".")[0] not in domains:
            continue
        label = (s.get("attributes") or {}).get("friendly_name") or s["entity_id"]
        have = _words(label) | _words(s["entity_id"].split(".", 1)[-1])
        if wanted <= have:
            scored.append((len(have - wanted), s))
    scored.sort(key=lambda pair: pair[0])
    if not scored or (len(scored) > 1 and scored[0][0] == scored[1][0]):
        return None
    return scored[0][1]


def propose(user, text):
    """An action card for "turn off the hall light" / "start the movie scene", or None when the text asks neither."""
    match = ON.match(text)
    if not match or not connection(user):
        return None
    scene = match.group("scene")
    name = scene or match.group("name") or match.group("name2") or match.group("off_name")
    on = bool(scene) or (match.group("state") or match.group("state2") or "").lower() == "on"
    states = _states(user)
    found = _find(states, name, ("scene",) if scene else SWITCHABLE)
    if found is None:
        if match.group("off_name") and not BLOCKED_WORDS.search(name) and not DOOR_WORDS.search(name):
            return None  # "cut my monthly expenses by 10%" is no device
        raise HomeError(f"I could not tell which device \"{name}\" is. Use its name from Home Assistant.")
    label = (found.get("attributes") or {}).get("friendly_name") or found["entity_id"]
    if not allowed(found) or (found["entity_id"].startswith("scene.") and not _scene_allowed(found, states)):
        raise HomeError(f"ALFRED does not switch \"{label}\": locks, doors, gates, alarms, cameras, heaters, geysers, gas and water are left to you.")
    service = "turn_on" if on else "turn_off"
    verb = "Start" if found["entity_id"].startswith("scene.") else f"Turn {'on' if on else 'off'}"
    return {"action": "home_switch", "fields": {"entity_id": found["entity_id"], "service": service},
            "summary": f"{verb} {label} through your Home Assistant (now {found.get('state', 'unknown')}).",
            "depends_on": [f"\"{label}\" is still an allowed device when you approve"]}


def _scene_allowed(scene, states):
    held = (scene.get("attributes") or {}).get("entity_id") or []
    by_id = {s["entity_id"]: s for s in states}
    return bool(held) and all(e in by_id and allowed(by_id[e]) and not e.startswith("scene.") for e in held)


def apply(user, fields):
    """Run an approved switch once more against Home Assistant's current list; turning on what is on is harmless."""
    entity, service = str(fields.get("entity_id", "")), fields.get("service")
    if service not in ("turn_on", "turn_off") or set(fields) != {"entity_id", "service"}:
        raise HomeError("This home action is not supported.")
    states = _states(user)
    found = next((s for s in states if s["entity_id"] == entity), None)
    if found is None or not allowed(found) or (entity.startswith("scene.") and (service != "turn_on" or not _scene_allowed(found, states))):
        raise HomeError("That device is no longer one ALFRED may switch.")
    _call(connection(user), "POST", f"/api/services/{entity.split('.')[0]}/{service}", {"entity_id": entity})
    label = (found.get("attributes") or {}).get("friendly_name") or entity
    done = f"Started {label}." if entity.startswith("scene.") else f"Turned {'on' if service == 'turn_on' else 'off'} {label}."
    # the chat shows message and link (it fell back to "Open Budgets" without them, in-app check 2026-12-17)
    return {"entity_id": entity, "service": service, "message": done,
            "url": "/settings/#homeAssistant", "link_text": "Open Smart home"}


def answer(user, text):
    """A spoken-style reply for "is the hall light on?" or "what's the bedroom temperature?", or None."""
    match = ASK.match(text.strip())
    if not match or not connection(user):
        return None
    try:
        states = _states(user)
    except HomeError as error:
        return str(error)
    found = _find(states, match.group("name") or match.group("name2"), READABLE)
    if found is None:
        return None
    attributes = found.get("attributes") or {}
    unit = f" {attributes['unit_of_measurement']}" if attributes.get("unit_of_measurement") else ""
    return f"{attributes.get('friendly_name') or found['entity_id']} is {found.get('state', 'unknown')}{unit} (from your Home Assistant)."
