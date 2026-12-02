"""ASSIST2-009: ALFRED's own test set for comparing local models (OpenJarvis gap, written independently).

Fifty synthetic questions of the kinds ALFRED answers: rupee arithmetic, Indian tax, relative dates, trips, choosing a
record tool and citing a source. Expected answers come from ALFRED's own services (tax policy, capital-gains rules,
Decimal arithmetic, the calendar), never from a model, and every record is made up. No owner data is read. Results are
kept per model in the data folder so Settings can show them next to the model picker.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Callable

from django.conf import settings
from django.utils import timezone

D = Decimal
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass(frozen=True)
class Case:
    id: str
    kind: str
    query: str
    sources: tuple
    check: Callable[[str], bool]


def numbers(text: str) -> list[Decimal]:
    plain = re.sub(r"(?<=\d),(?=\d)", "", text or "")
    return [D(value) for value in NUMBER.findall(plain)]


def has_number(expected) -> Callable[[str], bool]:
    expected = D(str(expected))
    return lambda answer: any(abs(value - expected) <= D("0.01") for value in numbers(answer))


def has_words(*words) -> Callable[[str], bool]:
    return lambda answer: all(word.lower() in (answer or "").lower() for word in words)


def both(*checks) -> Callable[[str], bool]:
    return lambda answer: all(check(answer) for check in checks)


def first_word(expected) -> Callable[[str], bool]:
    def check(answer):
        words = re.findall(r"[\w.]+", answer or "")
        return bool(words) and words[0].strip(".").lower() == expected
    return check


def _money_cases():
    rows = []
    items = [("Groceries", "2349.50"), ("Electricity", "1875.25"), ("Internet", "999.00")]
    rows.append(("Add these bills: " + ", ".join(f"{name} ₹{value}" for name, value in items) + ". What is the total in rupees?",
                 sum((D(v) for _, v in items), D(0))))
    rows.append(("My EMI is ₹23,456 a month for 36 months. How much do I pay in total?", D(23456) * 36))
    rows.append(("What is 18% of ₹12,500?", (D(12500) * D("0.18")).quantize(D("0.01"))))
    rows.append(("How many rupees is 4.5 lakh?", D("4.5") * 100000))
    rows.append(("How many lakh is 2.3 crore?", D("2.3") * 100))
    goal, saved, monthly = D(300000), D(45000), D(17500)
    rows.append((f"My goal is ₹3,00,000, I have saved ₹45,000 and save ₹17,500 a month. How many whole months until I reach it?",
                 ((goal - saved) / monthly).to_integral_value(rounding=ROUND_CEILING)))
    rows.append(("I earned ₹82,750 and spent ₹61,320.40 this month. How much is left?", D(82750) - D("61320.40")))
    rows.append(("Split a ₹7,890 dinner bill equally among 3 people. How much each, to the paisa?",
                 (D(7890) / 3).quantize(D("0.01"), rounding=ROUND_HALF_UP)))
    rows.append(("A fund went from ₹1,20,000 to ₹1,38,000. What is the gain in percent?", (D(18000) / D(120000) * 100)))
    rows.append(("I prepay ₹50,000 on a loan with ₹4,25,000 left. What balance remains?", D(425000) - D(50000)))
    return [Case(f"money-{n}", "money", query, (), has_number(value)) for n, (query, value) in enumerate(rows, 1)]


def _tax_cases():
    from .capital_gains import EQUITY_EXEMPTION, RATES
    from .tax_policy import calculate_income_tax, default_financial_year, get_policy, slabs_for

    year = default_financial_year()
    policy = get_policy("new", financial_year=year)
    slabs = [{"up_to": str(limit) if limit is not None else "above", "rate_percent": str(rate)}
             for limit, rate in slabs_for(policy)]
    rules = {"ref": "tax-rules", "classification": "tax_policy", "data": {
        "financial_year": year, "regime": "new", "slabs": slabs, "standard_deduction_salary": str(policy.standard_deduction),
        "rebate_87a_limit": str(policy.rebate_limit), "rebate_87a_taxable_income_up_to": str(policy.rebate_threshold),
        "cess_percent": str(policy.cess_rate * 100),
        "rebate_marginal_relief": "Above the rebate income limit, tax before cess cannot exceed the income above that limit."}}
    cases = []
    for n, income in enumerate((900000, 1300000, 1800000, 2600000), 1):
        result = calculate_income_tax(income, "new", financial_year=year)
        cases.append(Case(f"tax-{n}", "tax", f"Using the tax rules in the source, a salaried resident under 60 earns ₹{income:,} "
                          f"in {year} under the new regime. What is the final tax including cess, in rupees?",
                          (rules,), has_number(result["final_tax"])))
    equity = {"ref": "gains-rules", "classification": "tax_policy", "data": {
        "listed_equity_long_term_rate_percent": str(RATES["s198"] * 100), "listed_equity_short_term_rate_percent": str(RATES["s196"] * 100),
        "long_term_equity_exemption": str(EQUITY_EXEMPTION), "cess_ignored": True}}
    for n, gain in enumerate((325000, 900000), 5):
        tax = (D(gain) - EQUITY_EXEMPTION) * RATES["s198"]
        cases.append(Case(f"tax-{n}", "tax", f"From the source rules: long-term gain of ₹{gain:,} on listed shares with STT paid, "
                          "other income already uses every slab. Tax on the gain before cess?", (equity,), has_number(tax)))
    for n, gain in enumerate((80000, 240000), 7):
        cases.append(Case(f"tax-{n}", "tax", f"From the source rules: short-term gain of ₹{gain:,} on listed shares with STT paid, "
                          "other income already uses every slab. Tax on the gain before cess?", (equity,),
                          has_number(D(gain) * RATES["s196"])))
    return cases


def _date_cases(today: date):
    cases, monday = [], today - timedelta(days=today.weekday())
    for n, days in enumerate((3, 10, 45), 1):
        due = today + timedelta(days=days)
        cases.append(Case(f"date-{n}", "dates", f"My EMI is due on {due:%d %B %Y}. How many days from today until it is due?",
                          (), has_number(days)))
    for n, days in enumerate((2, 9), 4):
        day = today + timedelta(days=days)
        cases.append(Case(f"date-{n}", "dates", f"What day of the week is {day:%d %B %Y}?", (), has_words(f"{day:%A}")))
    sunday = monday + timedelta(days=6)
    inside, outside = min(today + timedelta(days=1), sunday), sunday + timedelta(days=2)
    cases.append(Case("date-6", "dates", f"Weeks run Monday to Sunday. Is {inside:%d %B %Y} in this week? Answer yes or no.",
                      (), has_words("yes")))
    cases.append(Case("date-7", "dates", f"Weeks run Monday to Sunday. Is {outside:%d %B %Y} in this week? Answer yes or no.",
                      (), has_words("no")))
    cases.append(Case("date-8", "dates", "What is today's date? Give the day number and month name.", (),
                      has_words(f"{today:%B}", str(today.day))))
    bills = {"ref": "bills", "classification": "owner_recorded_fact", "data": {"bills": [
        {"name": "Synthetic Rent", "due": (today + timedelta(days=2)).isoformat()},
        {"name": "Synthetic Insurance", "due": (today + timedelta(days=40)).isoformat()}]}}
    cases.append(Case("date-9", "dates", "Which of my bills is due in the next 7 days?", (bills,),
                      both(has_words("Rent"), lambda answer: "insurance" not in answer.lower())))
    cases.append(Case("date-10", "dates", "How many days until Synthetic Insurance is due?", (bills,), has_number(40)))
    return cases


def _trip_cases(today: date):
    start = today + timedelta(days=30)
    trips = {"ref": "travel-trips", "classification": "owner_saved_trips", "data": {"trips": [
        {"title": "Synthetic hills break", "destination": "Munnar", "start_date": start.isoformat(),
         "end_date": (start + timedelta(days=4)).isoformat(), "transport_mode": "car"},
        {"title": "Synthetic city visit", "destination": "Jaipur", "start_date": (start + timedelta(days=60)).isoformat(),
         "end_date": (start + timedelta(days=62)).isoformat(), "transport_mode": "train"}]}}
    rows = [("Where is my next trip?", has_words("Munnar")),
            ("How many nights is my Munnar trip?", has_number(4)),
            ("How am I travelling to Jaipur?", has_words("train")),
            ("How many trips have I saved?", has_number(2)),
            (f"Which trip starts in {(start + timedelta(days=60)):%B %Y}?", has_words("Jaipur")),
            ("Do I have a trip to Goa saved? Answer yes or no.", has_words("no"))]
    return [Case(f"trip-{n}", "trips", query, (trips,), check) for n, (query, check) in enumerate(rows, 1)]


def _tool_cases():
    from .cross_research import PLAN_ASK, PLANNABLE

    menu = tuple({"ref": name, "classification": "read_tool", "data": {"title": tool.title, "already_read": False}}
                 for name, tool in PLANNABLE.items())
    rows = [("What is my net worth?", "finance.baseline"), ("How much do I owe on my loans?", "finance.baseline"),
            ("Which trips have I saved?", "travel.preferences"), ("Do I prefer quiet places when I travel?", "travel.preferences"),
            ("Which job applications are waiting for a reply?", "career.applications"),
            ("How many interviews do I have lined up?", "career.applications"),
            ("Is my emergency fund enough?", "finance.baseline"), ("When is my next holiday?", "travel.preferences")]
    return [Case(f"tool-{n}", "tools", PLAN_ASK + query, menu, first_word(expected)) for n, (query, expected) in enumerate(rows, 1)]


def _citation_cases():
    sources = ({"ref": "loan-7", "classification": "owner_recorded_fact", "data": {"lender": "Synthetic Bank", "emi": "18450.00", "remaining_months": 22}},
               {"ref": "goal-3", "classification": "owner_recorded_fact", "data": {"name": "Synthetic car fund", "target": "600000.00", "saved": "215000.00"}},
               {"ref": "card-2", "classification": "owner_recorded_fact", "data": {"issuer": "Synthetic Card", "statement_due": "32500.00"}})
    cited = lambda ref, check: both(has_words(ref), check)
    rows = [("What is my Synthetic Bank EMI? Cite the source ref in square brackets.", cited("loan-7", has_number("18450"))),
            ("How many EMIs are left on my loan? Cite the source ref.", cited("loan-7", has_number(22))),
            ("What is my car fund target? Cite the source ref.", cited("goal-3", has_number("600000"))),
            ("How much more do I need for the car fund? Cite the source ref.", cited("goal-3", has_number(D(600000) - D(215000)))),
            ("How much is my card statement due? Cite the source ref.", cited("card-2", has_number("32500"))),
            ("Which lender is my loan with? Cite the source ref.", cited("loan-7", has_words("Synthetic Bank"))),
            ("What is the name of my savings goal? Cite the source ref.", cited("goal-3", has_words("car fund"))),
            ("What will I pay in EMIs over the remaining months? Cite the source ref.", cited("loan-7", has_number(D("18450") * 22)))]
    return [Case(f"cite-{n}", "citations", query, sources, check) for n, (query, check) in enumerate(rows, 1)]


def cases(today: date | None = None) -> list[Case]:
    today = today or timezone.localdate()
    return _money_cases() + _tax_cases() + _date_cases(today) + _trip_cases(today) + _tool_cases() + _citation_cases()


def run(reasoner, *, today: date | None = None, limit: int | None = None) -> dict:
    """Ask every case once; a case the model fails to answer counts as failed, never skipped."""
    from .local_ai_limits import deadline
    from .local_embeddings import EmbeddingUnavailable

    chosen = cases(today)[:limit]
    by_kind, failed, started = {}, [], time.monotonic()
    for case in chosen:
        try:
            answer = reasoner.reason({"query": case.query, "sources": list(case.sources), "response_style": "concise"},
                                     max_output_tokens=200, deadline=deadline())
            passed = isinstance(answer, str) and case.check(answer)
        except EmbeddingUnavailable:
            passed = False
        kind = by_kind.setdefault(case.kind, {"passed": 0, "total": 0})
        kind["total"] += 1
        kind["passed"] += passed
        if not passed:
            failed.append(case.id)
    return {"model": getattr(reasoner, "model", None), "passed": len(chosen) - len(failed), "total": len(chosen),
            "by_kind": by_kind, "failed": failed, "seconds": round(time.monotonic() - started, 1),
            "tested_at": timezone.now().isoformat(timespec="seconds")}


def _path() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "config" / "model-tests.json"


def results() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(result: dict) -> None:
    data = results()
    data[str(result["model"])] = result
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    part.replace(path)
