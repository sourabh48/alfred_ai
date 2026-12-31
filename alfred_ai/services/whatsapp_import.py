"""WhatsApp chat-export import (owner decision 2026-12-03). The person exports a chat in WhatsApp (Export chat, without
media, as .txt) and gives it to ALFRED by upload or, from the installed web app on Android, the share sheet.

The export is parsed on this PC (Android and iPhone formats, multi-line messages), stored encrypted per person, and
summarised only by the local model; it never goes to Gemini. Importing the same chat again adds only new messages.
The person can delete an imported chat. ALFRED never reads WhatsApp itself: no linked device, bridge or backup decryption.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.utils import timezone

MAX_BYTES, MAX_MESSAGES, MODEL_CHARS = 5 * 1024 * 1024, 50_000, 12_000
MARKS = "‎‏‪‬  "  # direction marks and narrow spaces WhatsApp puts in exports
ANDROID = re.compile(r"^(\d{1,4})[/.-](\d{1,2})[/.-](\d{1,4}),? (\d{1,2}):(\d{2})(?::(\d{2}))? ?([AaPp]\.? ?[Mm]\.?)? - (.*)$")
IPHONE = re.compile(r"^\[(\d{1,4})[/.-](\d{1,2})[/.-](\d{1,4}),? (\d{1,2}):(\d{2})(?::(\d{2}))? ?([AaPp]\.? ?[Mm]\.?)?\] (.*)$")
AMOUNT = re.compile(r"(?:₹|\bRs\.?|\bINR)\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s?(?:rupees|rs\b)", re.I)
DATE_WORDS = re.compile(r"\b(?:today|tomorrow|tonight|(?:next |this )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
                        r"\d{1,2}(?:st|nd|rd|th)? (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|"
                        r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]* \d{1,2}(?:st|nd|rd|th)?|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\b", re.I)
TASK_WORDS = re.compile(r"\b(?:please|pls|remind|don't forget|dont forget|need to|have to|must|can you|could you|will you|pay|book|bring|call|send)\b", re.I)


class ChatImportError(ValueError):
    """A message safe to show the person."""


def _clean(line: str) -> str:
    return line.translate({ord(c): " " if c in "  " else None for c in MARKS}).rstrip()


def _day_first(rows) -> bool:
    """WhatsApp writes dates in the phone's own order; a first part above 12 means day first, a second one month first."""
    if any(int(a) > 12 and len(a) <= 2 for a, _b in rows):
        return True
    if any(int(b) > 12 for _a, b in rows):
        return False
    return True  # ambiguous throughout: day first, as phones in India write it


def parse(text: str) -> list[dict]:
    lines = [_clean(line) for line in text.replace("\r\n", "\n").split("\n")]
    heads = [(i, m) for i, line in enumerate(lines) if (m := IPHONE.match(line) or ANDROID.match(line))]
    if not heads:
        raise ChatImportError("This is not a WhatsApp chat export. In WhatsApp open the chat, choose Export chat, Without media, and share the .txt file.")
    day_first = _day_first([(m.group(1), m.group(2)) for _i, m in heads])
    messages = []
    for number, (i, match) in enumerate(heads):
        a, b, c, hour, minute, second, ampm, rest = match.groups()
        year, month, day = (int(a), int(b), int(c)) if len(a) == 4 else (int(c), int(b), int(a)) if day_first else (int(c), int(a), int(b))
        year += 2000 if year < 100 else 0
        hour = int(hour) % 12 + (12 if ampm and ampm.lower().startswith("p") else 0) if ampm else int(hour)
        try:
            at = datetime(year, month, day, hour, int(minute), int(second or 0))
        except ValueError:
            continue
        end = heads[number + 1][0] if number + 1 < len(heads) else len(lines)
        body = "\n".join([rest, *lines[i + 1:end]]).strip()
        sender, sep, words = body.partition(": ")
        if not sep or len(sender) > 80:  # "Messages and calls are end-to-end encrypted" and other notices have no sender
            continue
        messages.append({"at": at.isoformat(timespec="seconds"), "sender": sender.strip()[:80], "text": words.strip()[:4000]})
    if not messages:
        raise ChatImportError("No messages were found in this export.")
    return messages[-MAX_MESSAGES:]  # the newest, as a saved chat keeps


def read_upload(name: str, content: bytes) -> tuple[str, str]:
    """(chat name, text) from a .txt export or the .zip WhatsApp makes on some phones."""
    if len(content) > MAX_BYTES:
        raise ChatImportError("That export is larger than 5 MB. Export it without media.")
    if content[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                texts = [i for i in archive.infolist() if i.filename.lower().endswith(".txt") and i.file_size <= MAX_BYTES]
                if not texts:
                    raise ChatImportError("That zip has no chat .txt inside. Export the chat without media.")
                content, name = archive.read(texts[0]), texts[0].filename
        except zipfile.BadZipFile:
            raise ChatImportError("That zip could not be opened.") from None
    title = re.sub(r"\.(txt|zip)$", "", Path(str(name or "")).name, flags=re.I)
    title = re.sub(r"^WhatsApp Chat (?:with |- )", "", title).strip() or "WhatsApp chat"
    return title[:80], content.decode("utf-8-sig", "replace")


def _folder(user) -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "whatsapp-chats" / f"user-{int(user.pk)}"


def _chat_id(title: str) -> str:
    return hashlib.sha256(" ".join(title.lower().split()).encode()).hexdigest()[:16]


def _read(path: Path) -> dict:
    from apps.integrations.models import _decrypt_token
    return json.loads(_decrypt_token(path.read_text(encoding="utf-8")))


def _write(path: Path, chat: dict) -> None:
    from alfred_private_storage import private_directory
    from apps.integrations.models import _encrypt_token
    private_directory(path.parent)
    temporary = path.with_suffix(".saving")
    temporary.write_text(_encrypt_token(json.dumps(chat)), encoding="utf-8")
    os.replace(temporary, path)


def _key(message) -> str:
    return hashlib.sha256(f"{message['at']}|{message['sender']}|{message['text']}".encode()).hexdigest()[:20]


def import_chat(user, name: str, content: bytes) -> dict:
    title, text = read_upload(name, content)
    found = parse(text)
    path = _folder(user) / f"{_chat_id(title)}.json"
    chat = _read(path) if path.exists() else {"title": title, "messages": [], "imported": []}
    seen = {_key(m) for m in chat["messages"]}
    new = [m for m in found if _key(m) not in seen]
    chat["messages"] = sorted(chat["messages"] + new, key=lambda m: m["at"])[-MAX_MESSAGES:]
    chat["imported"] = (chat["imported"] + [timezone.now().isoformat(timespec="seconds")])[-50:]
    _write(path, chat)
    return {"id": path.stem, "title": chat["title"], "added": len(new), "skipped": len(found) - len(new), "total": len(chat["messages"])}


def chats(user) -> list:
    found = []
    for path in sorted(_folder(user).glob("*.json")) if _folder(user).is_dir() else []:
        try:
            chat = _read(path)
        except Exception:
            continue
        found.append({"id": path.stem, "title": chat["title"], "total": len(chat["messages"]),
                      "first": chat["messages"][0]["at"][:10] if chat["messages"] else "", "last": chat["messages"][-1]["at"][:10] if chat["messages"] else ""})
    return found


def _chat(user, chat_id) -> tuple[Path, dict]:
    if not isinstance(chat_id, str) or not re.fullmatch(r"[0-9a-f]{16}", chat_id):
        raise ChatImportError("Choose one of your imported chats.")
    path = _folder(user) / f"{chat_id}.json"
    if not path.exists():
        raise ChatImportError("That chat is not imported.")
    return path, _read(path)


def delete(user, chat_id) -> list:
    path, _chat_data = _chat(user, chat_id)
    path.unlink()
    return chats(user)


def candidates(messages) -> list:
    """Money, dates and requests found by plain rules, each with its message number, for the person to act on."""
    found = []
    for number, message in enumerate(messages, 1):
        for kind, pattern in (("money", AMOUNT), ("date", DATE_WORDS), ("task", TASK_WORDS)):
            match = pattern.search(message["text"])
            if match:
                item = {"n": number, "kind": kind, "at": message["at"], "sender": message["sender"], "text": message["text"][:300]}
                if kind == "money":  # the figure the rule found, for the person to check before Add as a spend
                    item["amount"] = re.sub(r"[^\d.]", "", match.group(0).replace(",", "")).strip(".")
                found.append(item)
    return found[-60:]


def summarise(user, chat_id, *, local=None) -> dict:
    """The local model's summary of the most recent messages that fit, plus rule-based money, dates and requests."""
    from apps.ml_engine.services.hybrid_intelligence import ANSWER_STYLES, OllamaReasoner
    from apps.ml_engine.services.local_ai_limits import deadline, max_output_tokens
    from apps.ml_engine.services.prompt_injection import finding
    _path, chat = _chat(user, chat_id)
    lines, size = [], 0
    for number in range(len(chat["messages"]), 0, -1):
        message = chat["messages"][number - 1]
        text = " ".join(message["text"].split())
        line = f"[{number}] {message['at'][:16].replace('T', ' ')} {message['sender']}: {'(left out: written as an order to an AI)' if finding(text) else text}"
        if size + len(line) > MODEL_CHARS:
            break
        lines.insert(0, line)
        size += len(line) + 1
    reasoner = local if local is not None else OllamaReasoner()
    reply = reasoner.reason({"query": "Summarise the private chat in the source.", "sources": [
        {"ref": "chat", "classification": "owner_chat_export", "data": {"messages": lines}}], "response_style": "chat_summary"},
                            max_output_tokens=min(ANSWER_STYLES["chat_summary"][0], max_output_tokens()), deadline=deadline())
    model = getattr(reasoner, "model", None)
    first = len(chat["messages"]) - len(lines) + 1
    return {"id": chat_id, "title": chat["title"], "summary": reply.strip() if isinstance(reply, str) else "",
            "model": model if isinstance(model, str) else None, "covers": f"messages {first} to {len(chat['messages'])} of {len(chat['messages'])}",
            "candidates": [c for c in candidates(chat["messages"]) if c["n"] >= first],
            "note": "Summarised on this PC by the local AI from your own export; nothing was sent out. Check it against the chat."}


def spend(user, description, amount, day) -> dict:
    """Save one money item from a chat as a spend, after the person checked its words, amount and day (owner rule: money
    from a chat is never saved by itself). Written by the same code as Ask ALFRED's confirmed spend card."""
    import datetime as dt
    from decimal import Decimal, InvalidOperation
    from apps.expenses.services.statement_import import classify_transaction_text
    from apps.ml_engine.services.action_cards import LIMIT, _home, apply
    from django.utils import timezone
    description = " ".join(str(description or "").split())
    today = timezone.localdate()
    try:
        value = Decimal(str(amount or "").replace(",", "").strip())
        if not value.is_finite() or value != value.quantize(Decimal("0.01")):
            raise InvalidOperation
    except InvalidOperation:
        raise ChatImportError("Type the amount, like 450 or 450.50.") from None
    if not Decimal("0") < value < LIMIT:
        raise ChatImportError("Type an amount above zero and below 10,00,000; larger amounts go through Expenses.")
    try:
        when = dt.date.fromisoformat(str(day or ""))
    except ValueError:
        raise ChatImportError("Choose the day of the spend.") from None
    if not today - dt.timedelta(days=366) <= when <= today:
        raise ChatImportError("Choose a day from the past year, up to today.")
    if not 1 <= len(description) <= 120:
        raise ChatImportError("Keep the description from 1 to 120 characters.")
    fields = {"amount": str(value), "description": description, "date": when.isoformat(), "currency": _home(user),
              "category": classify_transaction_text(description, "debit")["category"] or "other", "merchant": ""}
    return apply(user, "add_expense", fields)


def remind(user, text, due) -> dict:
    """Save one item the person picked from a chat as an ALFRED reminder, after they checked its words and day."""
    import datetime as dt
    from apps.ml_engine.services.chat_reminders import ReminderError, apply
    from django.utils import timezone
    text = " ".join(str(text or "").split())
    today = timezone.localdate()
    try:
        day = dt.date.fromisoformat(str(due or ""))
    except ValueError:
        raise ChatImportError("Choose the day for the reminder.") from None
    if not 1 <= len(text) <= 200:
        raise ChatImportError("Keep the reminder from 1 to 200 characters.")
    if not today <= day <= today + dt.timedelta(days=366):
        raise ChatImportError("Choose a day from today to a year ahead.")
    try:
        return apply(user, "add_reminder", {"text": text, "due": day.isoformat(), "monthly_day": None}, today)
    except ReminderError as error:
        raise ChatImportError(str(error)) from None


def _shared_path(user) -> Path:
    return _folder(user) / "shared.pending"


def hold_shared(user, name: str, content: bytes) -> None:
    """Keep one shared export, encrypted, until the person confirms or discards it on the Documents page."""
    import base64
    title, text = read_upload(name, content)
    parse(text)  # refuse anything that is not a chat export before keeping it
    _write(_shared_path(user), {"name": str(name or "")[:120], "content": base64.b64encode(content).decode()})


def shared_name(user) -> str:
    try:
        return read_upload(_read(_shared_path(user))["name"], b"")[0] if _shared_path(user).exists() else ""
    except Exception:
        return ""


def take_shared(user) -> tuple[str, bytes]:
    import base64
    path = _shared_path(user)
    if not path.exists():
        raise ChatImportError("No shared chat is waiting.")
    held = _read(path)
    path.unlink()
    return held["name"], base64.b64decode(held["content"])
