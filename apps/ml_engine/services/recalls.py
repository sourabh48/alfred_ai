"""Recall check for one thing in the household list (ALFRED 3.0: L3-SAFE), against the US CPSC's public recall service.

Only when the person presses the button, and only the brand leaves this PC; the model is compared here. Nothing is saved. The
service covers goods sold in the United States. No official service was found for India, and the answer always says so: an
empty result is never "no recalls".
Service: https://www.cpsc.gov/Recalls/CPSC-Recalls-Application-Program-Interface-API-Information (free, no key; read 2026-12-31)
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from alfred_ai.services.public_http import PublicHTTPError, normalized_link, request

from . import household
from .chat_reminders import ReminderError

SERVICE = "https://www.saferproducts.gov/RestWebServices/Recall"
INDIA = "Recall checks are not available for India. Ask the maker, or call the National Consumer Helpline on 1915."
SHOWN = 10


def _squeezed(text):
    return re.sub(r"[\W_]+", "", str(text)).casefold()


def _names(rows, key="Name"):
    return "; ".join(str(row.get(key) or "").strip() for row in rows or [] if isinstance(row, dict) and row.get(key))[:400]


def check(user, thing_id, today):
    thing = household.load(user)["things"].get(thing_id) if isinstance(thing_id, str) else None
    if thing is None:
        raise ReminderError("Choose something from your household list.")
    brand, model = thing.get("brand", ""), _squeezed(thing.get("model", ""))
    if len(_squeezed(brand)) < 2:
        raise ReminderError("Add the brand to this thing in your household list first.")
    try:
        found = request("GET", SERVICE, params={"format": "json", "RecallTitle": brand}, content_types=("application/json",), max_bytes=5_000_000).json()
        if not isinstance(found, list) or not all(isinstance(row, dict) for row in found):
            raise ValueError
    except (PublicHTTPError, ValueError):
        raise ReminderError(f"The US recall service did not answer, so nothing was checked. {INDIA}") from None
    word, rows = re.compile(rf"(?<!\w){re.escape(brand)}(?!\w)", re.I), []
    for row in found:
        if not word.search(str(row.get("Title") or "")):  # the service also finds the brand inside other words
            continue
        products = [item for item in row.get("Products") or [] if isinstance(item, dict)]
        link = normalized_link(row.get("URL"))
        rows.append({"title": str(row["Title"])[:300], "on": str(row.get("RecallDate") or "")[:10], "hazard": _names(row.get("Hazards")), "remedy": _names(row.get("Remedies")),
                     "url": link if (urlsplit(link).hostname or "").endswith(".cpsc.gov") else "https://www.cpsc.gov/Recalls",
                     "yours": len(model) >= 3 and model in _squeezed(" ".join([row["Title"], str(row.get("Description") or ""), *(f"{item.get('Name')} {item.get('Model')}" for item in products)]))})
    rows.sort(key=lambda row: row["on"], reverse=True)
    rows.sort(key=lambda row: not row["yours"])
    return {"thing": thing["name"], "sent": brand, "count": len(rows), "notices": rows[:SHOWN], "model_known": len(model) >= 3, "source": "US Consumer Product Safety Commission", "read_on": today.isoformat(), "india": INDIA}
