"""Smart actions (2026-12-13): the local model reads a request worded freely and calls one of ALFRED's actions.

"I paid 450 for lunch at Swiggy yesterday" or "ping me to renew the bike insurance on 3 Feb 2027" miss the fixed wordings
in assistant_actions, action_cards and chat_reminders. The model only turns the request into that fixed wording
("add 450 lunch at Swiggy yesterday", "remind me to renew the bike insurance on 3 Feb 2027"); the same parsers then build
the proposal, so every check, limit and the owner's confirmation stay exactly as before. The text goes only to the model
on this PC, and only when it reads like a command, so ordinary questions never wait for it.
"""
from __future__ import annotations

import logging
import re
import time
from decimal import Decimal, InvalidOperation

from django.conf import settings

logger = logging.getLogger(__name__)
LOOKS_LIKE_ACTION = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+|pls\s+)?(?:i\s+)?(?:just\s+)?(?:paid|spent|bought|add|log|record|note|put|remind|ping|nudge|"
    r"alert|notify|warn|tell me (?:if|when)|let me know (?:if|when)|save|start|create|set up|make|update|set|plan|book|draft|"
    r"write|reply|turn|switch|it's|its|too)\b", re.I)
SECONDS = 20
SYSTEM = ("You are ALFRED's action reader. If the owner's message asks ALFRED to record, remind, alert, save towards a goal, "
          "plan a weekend, draft a recruiter reply or switch a home device, call exactly one tool with the values written in the message. Never "
          "invent an amount, date or name that is not in the message. If the message is a question or asks for anything "
          "else, reply with the single word: none. Today is {today}.")
TOOLS = [
    {"name": "add_expense", "description": "Record money the owner spent.",
     "properties": {"amount": {"type": "number", "description": "Amount in the home currency, digits only"},
                    "what": {"type": "string", "description": "What it was for, with the shop if given, e.g. lunch at Swiggy"},
                    "when": {"type": "string", "enum": ["today", "yesterday"]}},
     "required": ["amount", "what"]},
    {"name": "add_reminder", "description": "Remind the owner to do something.",
     "properties": {"task": {"type": "string", "description": "What to do, e.g. pay the electricity bill"},
                    "when": {"type": "string", "description": "One of: today, tomorrow, in N days, on the Nth, every month on "
                                                              "the Nth, on D Month YYYY"}},
     "required": ["task", "when"]},
    {"name": "alert_when", "description": "Tell the owner once when an index or one of their holdings crosses a level.",
     "properties": {"name": {"type": "string", "description": "Index or holding name, e.g. nifty 50 or HDFC Bank"},
                    "direction": {"type": "string", "enum": ["below", "above"]},
                    "level": {"type": "number"}},
     "required": ["name", "direction", "level"]},
    {"name": "create_savings_goal", "description": "Start a new savings goal.",
     "properties": {"name": {"type": "string"}, "target": {"type": "number"},
                    "by": {"type": "string", "description": "Target date such as March 2027, if given"}},
     "required": ["name", "target"]},
    {"name": "update_savings_goal", "description": "Set how much is saved so far in an existing goal.",
     "properties": {"name": {"type": "string"}, "saved": {"type": "number"}}, "required": ["name", "saved"]},
    {"name": "home_switch", "description": "Turn a light, plug, switch or fan on or off, or start a scene, through Home Assistant.",
     "properties": {"device": {"type": "string", "description": "The device or scene name as the owner said it, e.g. hall light"},
                    "state": {"type": "string", "enum": ["on", "off", "scene"]}},
     "required": ["device", "state"]},
    {"name": "plan_weekend", "description": "Start a weekend trip plan. Nothing is booked.",
     "properties": {"place": {"type": "string"}}, "required": ["place"]},
    {"name": "draft_recruiter_reply", "description": "Draft a reply to a recruiter. Nothing is sent.",
     "properties": {"company": {"type": "string"}}, "required": []},
]
WHEN = re.compile(r"^(?:today|tomorrow|in \d{1,3} days?|on the \d{1,2}(?:st|nd|rd|th)?|every month on the \d{1,2}(?:st|nd|rd|th)?|"
                  r"on \d{1,2} [A-Za-z]{3,9} \d{4})$", re.I)
PLAIN = re.compile(r"^[^\n\r]{1,80}$")


def tools():
    return [{"type": "function", "function": {"name": tool["name"], "description": tool["description"],
             "parameters": {"type": "object", "properties": tool["properties"], "required": tool["required"]}}} for tool in TOOLS]


def _number(value):
    try:
        number = Decimal(str(value).replace(",", ""))
    except InvalidOperation:
        return None
    if not number.is_finite() or number <= 0:
        return None
    return format(number.quantize(Decimal("0.01")) if number != number.to_integral_value() else number.to_integral_value(), "f")


def _text(value):
    text = " ".join(str(value or "").split()).strip(" .\"'")
    return text if PLAIN.match(text) and not re.match(r"^\d", text) else None


def wording(name, arguments):
    """ALFRED's fixed wording for one tool call, or None when a value is missing or not usable."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "add_expense":
        amount, what = _number(args.get("amount")), _text(args.get("what"))
        when = " yesterday" if str(args.get("when", "")).lower() == "yesterday" else ""
        return amount and what and f"add {amount} {what}{when}"
    if name == "add_reminder":
        task, when = _text(args.get("task")), " ".join(str(args.get("when", "")).split())
        return task and WHEN.match(when) and f"remind me to {task} {when}"
    if name == "alert_when":
        what, level = _text(args.get("name")), _number(args.get("level"))
        verb = {"below": "falls below", "above": "rises above"}.get(str(args.get("direction", "")).lower())
        return what and level and verb and f"tell me when {what} {verb} {level}"
    if name == "create_savings_goal":
        goal, target, by = _text(args.get("name")), _number(args.get("target")), _text(args.get("by"))
        return goal and target and f"create savings goal {goal} of {target}" + (f" by {by}" if by else "")
    if name == "update_savings_goal":
        goal, saved = _text(args.get("name")), _number(args.get("saved"))
        return goal and saved and f"update {goal} saved to {saved}"
    if name == "home_switch":
        device, state = _text(args.get("device")), str(args.get("state", "")).lower()
        if not device or state not in ("on", "off", "scene"):
            return None
        return f"start the {device.removesuffix(' scene')} scene" if state == "scene" else f"turn {state} the {device}"
    if name == "plan_weekend":
        place = _text(args.get("place"))
        return place and f"plan a weekend in {place}"
    if name == "draft_recruiter_reply":
        company = _text(args.get("company"))
        return "draft a reply to the recruiter" + (f" at {company}" if company else "")
    return None


def understand(text, today):
    """The fixed wording for a freely worded command, or None (not a command, no tool call, or the model is unavailable)."""
    if not getattr(settings, "ALFRED_SMART_ACTIONS", True) or not isinstance(text, str) or not LOOKS_LIKE_ACTION.match(text.strip()) \
            or text.rstrip().endswith("?") or len(text) > 300:
        return None
    from .hybrid_intelligence import OllamaReasoner
    from .local_ai_limits import context_tokens
    from .local_embeddings import EmbeddingUnavailable
    from .quick_maths import quick_maths
    if quick_maths(text):  # "add 18% GST to 500" is a sum; the model made a spend of it (household benchmark, 2026-12-31)
        return None
    deadline = time.monotonic() + SECONDS
    try:
        reasoner = OllamaReasoner()
        reasoner._digest(deadline=deadline)  # learns the model's window: another num_ctx would make Ollama reload the chat's model
        body = {"model": reasoner.model, "stream": False, "think": False, "tools": tools(), "keep_alive": "5m",
                "options": {"temperature": 0, "num_predict": 160, "num_ctx": context_tokens(reasoner)},
                "messages": [{"role": "system", "content": SYSTEM.format(today=f"{today:%A %d %B %Y}")},
                             {"role": "user", "content": text.strip()}]}
        result = reasoner._request("POST", "/api/chat", body, deadline=deadline)
    except (EmbeddingUnavailable, OSError, ValueError) as exc:
        logger.info("Smart action not read: %s", type(exc).__name__)
        return None
    calls = (result.get("message") or {}).get("tool_calls") or []
    if len(calls) != 1 or not isinstance(calls[0], dict):
        return None
    call = calls[0].get("function") or {}
    return wording(call.get("name"), call.get("arguments")) or None
