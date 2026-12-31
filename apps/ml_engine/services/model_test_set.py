"""ASSIST2-009: ALFRED's own test set for comparing local models (OpenJarvis gap, written independently).

Fifty synthetic questions of the kinds ALFRED answers: rupee arithmetic, Indian tax, relative dates, trips, choosing a
record tool and citing a source. Expected answers come from ALFRED's own services (tax policy, capital-gains rules,
Decimal arithmetic, the calendar), never from a model, and every record is made up. No owner data is read. Results are
kept per model in the data folder so Settings can show them next to the model picker.
"""
from __future__ import annotations

import json
import logging
import os
import re
import statistics
import threading
import time
from itertools import combinations
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Callable

from django.conf import settings
from django.utils import timezone

D = Decimal
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
FEWER = 3  # APP2-009: a scorecard run this many answers worse than the model's last one shows a warning
logger = logging.getLogger(__name__)
_scorecard = {"running": False}
_lock = threading.Lock()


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


def _phone_cases(today: date):
    """APP2-009: 50 short phone-style questions over made-up records; expected answers by Decimal and the calendar."""
    spent = {"food": D("2340.50"), "fuel": D("1800.00"), "shopping": D("4125.75"), "travel": D("960.00"), "bills": D("3310.20")}
    week = {"ref": "spend-week", "classification": "owner_recorded_fact", "data": {f"{k}_this_week": str(v) for k, v in spent.items()}}
    budgets = {"groceries": (D(12000), D("8735.40")), "eating out": (D(4000), D("4610.00")), "fuel": (D(6000), D("3125.50")),
               "entertainment": (D(2500), D("2980.00")), "shopping": (D(8000), D("1999.99"))}
    plan = {"ref": "budgets", "classification": "owner_recorded_fact",
            "data": {name: {"limit": str(limit), "spent": str(used)} for name, (limit, used) in budgets.items()}}
    targets = {"car fund": (D(600000), D(150000)), "trip fund": (D(80000), D(60000)), "emergency fund": (D(300000), D(75000)),
               "laptop fund": (D(120000), D(30000)), "gift fund": (D(25000), D(5000))}
    goals = {"ref": "goals", "classification": "owner_recorded_fact",
             "data": {name: {"target": str(target), "saved": str(saved)} for name, (target, saved) in targets.items()}}
    due = {"Synthetic Power": (4, D("1875.25")), "Synthetic Broadband": (9, D("999.00")), "Synthetic Water": (15, D("420.00")),
           "Synthetic Phone": (21, D("599.00")), "Synthetic Gas": (2, D("1100.00"))}
    bills = {"ref": "bills-due", "classification": "owner_recorded_fact", "data": {"bills": [
        {"name": name, "due": (today + timedelta(days=days)).isoformat(), "rupees": str(value)} for name, (days, value) in due.items()]}}
    rows = []
    for name, value in spent.items():
        rows += [(f"How much did I spend on {name} this week?", week, has_number(value)), (f"{name} spend this week?", week, has_number(value))]
    for name, (limit, used) in budgets.items():
        over = used > limit
        rows += [(f"Am I over my {name} budget? Answer yes or no.", plan, first_word("yes" if over else "no")),
                 (f"How much {'over' if over else 'is left in'} my {name} budget?", plan, has_number(abs(limit - used)))]
    for name, (target, saved) in targets.items():
        rows += [(f"What percent of my {name} have I saved?", goals, has_number(saved / target * 100)),
                 (f"How much more do I need for my {name}?", goals, has_number(target - saved))]
    for name, (days, value) in due.items():
        rows += [(f"In how many days is {name} due?", bills, has_number(days)), (f"How much is {name}?", bills, has_number(value))]
    for first, second in combinations(spent, 2):
        rows.append((f"Did I spend more on {first} than {second} this week? Answer yes or no.", week,
                     first_word("yes" if spent[first] > spent[second] else "no")))
    return [Case(f"phone-{n}", "phone", query, (source,), check) for n, (query, source, check) in enumerate(rows, 1)]


def cases(today: date | None = None) -> list[Case]:
    today = today or timezone.localdate()
    return _money_cases() + _tax_cases() + _date_cases(today) + _trip_cases(today) + _tool_cases() + _citation_cases()


def run(reasoner, *, today: date | None = None, limit: int | None = None, phone: bool = False) -> dict:
    """Ask every case once; a case the model fails to answer counts as failed, never skipped. With phone=True the 50
    phone-style questions are added (APP2-009). An online model's privacy check refusing a case counts as not sent."""
    from .local_ai_limits import deadline
    from .memory_reasoning import ReasoningBudgetExceeded

    today = today or timezone.localdate()
    chosen = (cases(today) + (_phone_cases(today) if phone else []))[:limit]
    by_kind, failed, not_sent, times, started = {}, [], [], [], time.monotonic()
    for case in chosen:
        asked = time.monotonic()
        try:
            answer = reasoner.reason({"query": case.query, "sources": list(case.sources), "response_style": "concise"},
                                     max_output_tokens=200, deadline=deadline())
            passed = isinstance(answer, str) and case.check(answer)
        except (PermissionError, ReasoningBudgetExceeded):  # an online model's privacy check or the daily allowance
            not_sent.append(case.id)
            continue
        except Exception:  # unavailable, timed out or refused by the provider: a failed answer
            passed = False
        times.append(time.monotonic() - asked)
        kind = by_kind.setdefault(case.kind, {"passed": 0, "total": 0})
        kind["total"] += 1
        kind["passed"] += passed
        if not passed:
            failed.append(case.id)
    total = len(chosen) - len(not_sent)
    return {"model": getattr(reasoner, "model", None), "passed": total - len(failed), "total": total, "not_sent": not_sent,
            "by_kind": by_kind, "failed": failed, "seconds": round(time.monotonic() - started, 1),
            "median_seconds": round(statistics.median(times), 2) if times else None,
            "tested_at": timezone.now().isoformat(timespec="seconds")}


def warning(row: dict) -> str:
    """APP2-009: a regression against the same model's previous run of the same questions, or ""."""
    from .ai_speed import SLOWER
    before, notes = row.get("previous") or {}, []
    if isinstance(before.get("passed"), int) and row.get("passed", 0) <= before["passed"] - FEWER:
        notes.append(f"{before['passed'] - row['passed']} fewer right answers")
    if before.get("median_seconds") and row.get("median_seconds") and row["median_seconds"] > before["median_seconds"] / SLOWER:
        notes.append(f"slower: {row['median_seconds']} s per answer, was {before['median_seconds']} s")
    return f"Worse than the run on {str(before.get('tested_at'))[:10]}: {'; '.join(notes)}." if notes else ""


def scorecard() -> dict:
    """Saved runs for Diagnostics, local models first; online rows are for comparison only."""
    rows = [{**{key: row.get(key) for key in ("model", "passed", "total", "median_seconds", "tested_at")},
             "phone": (row.get("by_kind") or {}).get("phone"), "not_sent": len(row.get("not_sent") or []),
             "online": str(name).startswith("gemini:"), "warning": warning(row)}
            for name, row in results().items() if isinstance(row, dict)]
    return {"rows": sorted(rows, key=lambda row: (row["online"], str(row["model"]))), "running": _scorecard["running"]}


class _Allowance:
    """Gemini for the comparison: every question is checked and counted like any other Gemini answer."""
    def __init__(self, provider, store, user):
        self.provider, self.store, self.user, self.model = provider, store, user, provider.model

    def reason(self, payload, *, max_output_tokens, deadline):
        from .memory_reasoning import charge
        charge(self.store, self.user, self.provider, payload, max_output_tokens=max_output_tokens)
        return self.provider.reason(payload, max_output_tokens=max_output_tokens, deadline=deadline)


def _score_models(user, names, gemini):
    from .hybrid_intelligence import OllamaReasoner
    for model in dict.fromkeys((settings.ALFRED_MEMORY_OLLAMA_MODEL, settings.ALFRED_QUICK_OLLAMA_MODEL)):
        if model in names:
            reasoner = OllamaReasoner()
            reasoner.model = model
            save(run(reasoner, phone=True))
    if gemini:
        from apps.ml_engine.api.memory import memory_store
        from .memory_reasoning import reasoning_provider
        store = memory_store()
        provider = reasoning_provider(store, user)
        if getattr(provider, "name", "") == "gemini":
            save({**run(_Allowance(provider, store, user), phone=True), "model": f"gemini:{provider.model}"})


def start_scorecard(user, *, gemini: bool = False) -> bool:
    """Run the 100 synthetic questions on this PC's main and quick models (and Gemini when asked) in the background."""
    with _lock:
        if _scorecard["running"]:
            return False
        _scorecard["running"] = True

    def work():
        from alfred_ai.services.local_models import installed
        from .ai_lane import BACKGROUND, marked
        try:
            with marked(BACKGROUND):  # a chat goes first
                _score_models(user, installed(), gemini)
        except Exception:
            logger.warning("Proof scorecard failed", exc_info=True)
        finally:
            _scorecard["running"] = False
    threading.Thread(target=work, name="alfred-proof-scorecard", daemon=True).start()
    return True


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
    old = data.get(str(result["model"]))
    if isinstance(old, dict) and old.get("total") == result["total"]:  # the same questions: comparable (APP2-009)
        result = {**result, "previous": {key: old.get(key) for key in ("passed", "median_seconds", "tested_at")}}
    data[str(result["model"])] = result
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    part.replace(path)
