"""Claims drawn from the sources, checked against each other (Research Intelligence R4).

A claim is a sentence quoted from a source, never one a model wrote. Sentences from different sources about the same
thing are grouped; a group whose figures or negation disagree is a conflict. A claim is stored as text plus the sources
for and against it, and judged when it is read (evidence.assess with today's date), so old research never looks current:
it turns OUTDATED by itself.
"""
from __future__ import annotations

import re

from ..prompt_injection import finding
from .evidence import AUTHORITY, Claim, Source, assess

PER_SOURCE = 2
MAX_CLAIMS = 12
SAME_SUBJECT = 0.6  # shared share of words (figures aside) before two sentences are about the same thing
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"[^\W\d_]{3,}")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NEGATION = re.compile(r"(?i)\b(?:no|not|never|cannot|closed|discontinued|unsupported|without|nor)\b|n't\b")
STOP = set("the and for with that this from are was were has have had its their there which who what when where how why does did "
           "will would can could should about into over under than then also been being more most some such only other".split())


def terms(text) -> set:
    return {w for w in (m.casefold() for m in _WORD.findall(text or "")) if w not in STOP}


def overlap(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def sentences(source: dict, question_terms: set) -> list:
    """The source's sentences that share the most words with the question, verbatim."""
    scored, need = [], min(len(question_terms), max(2, len(question_terms) // 2))  # a long question needs more than a passing match
    for position, line in enumerate(_SENTENCE.split(source.get("excerpt") or "")):
        line = " ".join(line.split())
        shared = len(question_terms & terms(line))
        if 30 <= len(line) <= 300 and line[-1] in ".!" and shared >= need and not finding(line):  # not a question, not an instruction to an AI
            scored.append((-shared, position, line))
    return [line for _, _, line in sorted(scored)[:PER_SOURCE]]


def _disagrees(a: str, b: str) -> bool:
    first, second = _figures(a), _figures(b)
    if first and second and not (first <= second or second <= first):
        return True
    return bool(_NEGATION.search(a)) != bool(_NEGATION.search(b))


def _figures(text) -> set:
    return {number.replace(",", "") for number in _NUMBER.findall(text)}


def _supports(claim: str, line: str) -> bool:
    """A sentence backs a claim only when it states every figure the claim states: "The rate was changed" says nothing about 5.25."""
    return _figures(claim) <= _figures(line)


def extract(question: str, sources: list, kind: str = "general") -> list:
    wanted = terms(question)
    groups = []  # {"text", "words", "support": [...], "against": [...]}
    for source in sources:
        for line in sentences(source, wanted):
            words = terms(line)
            match = next((g for g in groups if overlap(words, g["words"]) >= SAME_SUBJECT
                          and (_disagrees(g["text"], line) or _supports(g["text"], line))), None)
            if match is None:
                groups.append({"text": line, "words": words, "support": [{"url": source["url"], "quote": line}], "against": []})
                continue
            side = match["against"] if _disagrees(match["text"], line) else match["support"]
            if all(entry["url"] != source["url"] for entry in side):
                side.append({"url": source["url"], "quote": line})
    official = {s["url"] for s in sources if s.get("category") in AUTHORITY}
    groups.sort(key=lambda g: (not official & {e["url"] for e in g["support"]},  # an official page's own words come first
                               -len(g["support"]) - len(g["against"]), -len(wanted & g["words"])))
    return [claim(g["text"], kind, g["support"], g["against"]) for g in groups[:MAX_CLAIMS]]


def claim(text, kind, support=(), against=(), *, inferred=False, gap=False) -> dict:
    return {"text": text, "kind": kind, "support": list(support), "against": list(against), "inferred": inferred, "gap": gap}


def judged(claims: list, sources: list, now=None) -> list:
    """The stored claims with today's status, reasons in words and numbered citations (numbers follow the source list)."""
    numbered = {s["url"]: (number, s) for number, s in enumerate(sources, 1)}

    def cited(entries):
        out = []
        for entry in entries:
            if entry["url"] in numbered:
                number, source = numbered[entry["url"]]
                out.append({"n": number, "url": entry["url"], "title": source["title"], "quote": entry["quote"]})
        return out

    result = []
    for item in claims:
        found = assess(Claim(item["text"], item["kind"], [Source.from_dict(numbered[e["url"]][1]) for e in item["support"] if e["url"] in numbered],
                             [Source.from_dict(numbered[e["url"]][1]) for e in item["against"] if e["url"] in numbered], item["inferred"]), now)
        result.append({"text": item["text"], "kind": item["kind"], "status": found.status, "strength": found.strength,
                       "reasons": list(found.reasons), "gap": item["gap"], "support": cited(item["support"]), "against": cited(item["against"])})
    return result
