"""Break a public question into research tasks with hard limits (Research Intelligence R3).

Tasks come from a fixed menu of registered sources; nothing a fetched page says can add, change or start a task. The
local model may only suggest up to three extra search wordings for the owner's own question, and each must pass the same
privacy check before it is used. Opening the pages found (depth 2) is added by the runner, inside the same limits.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import re

from alfred_ai.services import personal_keys
from ..web_lookup import PrivateQuestion, check_public
from . import own_index, workflows

PAID = {"google_geocode", "google_places_nearby", "google_routes"}  # calls that may bill a key the owner pays for
LINE_MARK = re.compile(r"^\s*(?:[-*•]+|\d{1,2}[.)])\s*")
SUB_ASK = ("Write up to three short web search queries that together research the question below. One per line, no "
           "numbering, no explanation. Do not answer it.\nQuestion: ")


@dataclass(frozen=True)
class Budget:
    max_depth: int = 2  # 1: search only; 2: also open the pages the search found
    max_queries: int = 8  # source calls, retries included
    max_sources: int = 20
    max_seconds: int = 300
    max_retries: int = 1  # per task, only for a temporary failure
    max_paid_calls: int = 0  # a call that may bill the owner's key needs the owner to allow it for this run
    max_page_reads: int = 4


CEILING = Budget(max_depth=2, max_queries=30, max_sources=60, max_seconds=900, max_retries=3, max_paid_calls=10, max_page_reads=12)


def budget(overrides=None) -> Budget:
    """The default limits with the owner's overrides, each a whole number from 0 (1 for time and queries) to its ceiling."""
    overrides = {} if overrides is None else overrides
    names = {f.name for f in fields(Budget)}
    if not isinstance(overrides, dict) or set(overrides) - names:
        raise ValueError("Use only the listed research limits.")
    chosen = {**asdict(Budget()), **overrides}
    for name, value in chosen.items():
        low = 1 if name in ("max_seconds", "max_queries", "max_depth") else 0
        if type(value) is not int or not low <= value <= getattr(CEILING, name):
            raise ValueError(f"{name} must be a whole number from {low} to {getattr(CEILING, name)}.")
    return Budget(**chosen)


def task(number, provider, params, depth=1):
    return {"id": f"t{number}", "provider": provider, "params": params, "depth": depth, "status": "pending",
            "attempts": 0, "error": "", "found": 0}


def sub_queries(question, reasoner, deadline=None) -> list:
    """At most three other wordings from the local model; [] when it is busy, missing or answers badly."""
    if reasoner is None:
        return []
    try:
        reply = reasoner.reason({"query": SUB_ASK + question, "sources": [], "response_style": "concise"},
                                max_output_tokens=96, deadline=deadline)
    except Exception:  # the model is optional here: any failure falls back to the question itself
        return []
    found = []
    for line in str(reply or "").splitlines()[:6]:
        line = LINE_MARK.sub("", line).strip().strip('"')
        try:
            line = check_public(line)
        except PrivateQuestion:
            continue
        if 3 <= len(line) <= 120 and line.casefold() not in {q.casefold() for q in [question, *found]}:
            found.append(line)
    return found[:3]


def plan(question, *, reasoner=None, deadline=None, kind="", user_email="") -> list:
    from ..law import is_legal
    question = check_public(question)
    kind = kind or workflows.detect(question)
    queries = [question, *sub_queries(question, reasoner, deadline)]
    tasks = []
    if own_index.has_pages(personal_keys.person()):  # first: free, unlimited and on this PC
        tasks.append(task(1, "own_sites", {"query": question}))
    tasks.append(task(len(tasks) + 1, "web_search", {"query": question}))  # BLOCKED without a Tavily key; shown, not hidden
    tasks += [task(len(tasks) + 1, "wikipedia_news", {"query": q}) for q in queries]
    if is_legal(question):
        tasks.append(task(len(tasks) + 1, "law_bns", {"query": question}))
    for provider, params in workflows.tasks(kind, question, user_email):
        tasks.append(task(len(tasks) + 1, provider, params))
    return tasks
