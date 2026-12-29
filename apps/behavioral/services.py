from __future__ import annotations

from collections import Counter
from datetime import timedelta
from decimal import Decimal
from statistics import mean

from django.utils import timezone

from apps.expenses.models import Expense
from apps.expenses.money import money_float
from apps.expenses.services.cashflow_treatment import classify_cashflow
from apps.expenses.services.financial_intelligence import (
    DISCRETIONARY_CATEGORIES,
    _behavior_personality,
    build_financial_intelligence,
)
from apps.integrations.services import verified_intelligence
from apps.integrations.services.verified_intelligence import freshness_snapshot, proof_contract_payload

from .models import BehavioralSignal

STRESS_WINDOWS = 7
NOTES_SHOWN = 7
# Texts built from savings or from the monthly stress score, which reads a missing income as no income.
INCOME_DERIVED_TEXT = (
    "You save less than 10%",
    "Stress levels rising",
    "Stress signals have accelerated",
    # Debits awaiting review are left out of that score, so "normal" can hide them.
    "All systems normal",
)


def build_behavioral_fingerprint(user) -> dict:
    linked = _build_linked_behavior_data(user)
    manual_series = linked["manual_series"]
    intelligence = linked["intelligence"]
    summary = intelligence["summary"]
    behavior = _usable_behavior(summary, intelligence["behavior"])
    planning_context = verified_intelligence.household_planning_context()

    if not linked["has_behavior_data"]:
        return {
            "fingerprint": "No data",
            "stress_level": None,
            "spending_pattern": "Not known yet",
            "decision_style": "Not known yet",
            "message": "Nothing to go on yet.",
            "insights": ["Note a few days here, or add a bank statement, to see your pattern."],
            "pattern_flags": [],
            "stress_drivers": [],
            "minute_details": [],
            "strategy": "Add a bank statement or note a few days.",
            "coach_tone": None,
            "linked_data": linked["linked_data"],
            "pressure_map": [],
            "grounding": _behavioral_grounding(
                linked["linked_data"],
                planning_context=planning_context,
                notes=[
                    "ALFRED has nothing of yours to work from yet.",
                ],
            ),
        }

    income_known = _income_metrics_known(summary)
    stress_level = _blend_current_stress(manual_series, linked["derived_pressure_scores"], _fallback_stress(summary))
    fingerprint = _derive_fingerprint(summary=summary, behavior=behavior, stress_level=stress_level, linked=linked,
                                      income_known=income_known)
    spending_pattern = _derive_spending_pattern(summary=summary, linked=linked, income_known=income_known)
    decision_style = _derive_decision_style(summary=summary, behavior=behavior, stress_level=stress_level,
                                            income_known=income_known)
    insights = _dedupe_items(
        behavior.get("ai_insights", []),
        behavior.get("pattern_flags", []),
        behavior.get("stress_drivers", []),
        behavior.get("minute_details", []),
    )[:7]

    transactions = linked["linked_data"]["transactions"]
    manual_signal_count = linked["linked_data"]["manual_signal_count"]
    reference_month = linked["linked_data"]["reference_month"]
    message_parts = []
    if transactions:
        message_parts.append(f"From {transactions} transaction{'s' if transactions != 1 else ''} up to {reference_month}")
    if manual_signal_count:
        message_parts.append(
            f"{'and' if transactions else 'From'} {manual_signal_count} day{'s' if manual_signal_count != 1 else ''} you noted."
        )
    if behavior.get("strategy"):
        message_parts.append(behavior["strategy"])

    return {
        "fingerprint": fingerprint,
        "stress_level": stress_level,
        "spending_pattern": spending_pattern,
        "decision_style": decision_style,
        "message": " ".join(message_parts).strip() or "From your own records.",
        "insights": insights,
        "pattern_flags": behavior.get("pattern_flags", []),
        "stress_drivers": behavior.get("stress_drivers", []),
        "minute_details": behavior.get("minute_details", []),
        "strategy": behavior.get("strategy", ""),
        "coach_tone": behavior.get("coach_tone"),
        "linked_data": linked["linked_data"],
        "pressure_map": linked["pressure_map"],
        "grounding": _behavioral_grounding(
            linked["linked_data"],
            planning_context=planning_context,
            notes=[
                "It comes from your spending, the payments that repeat, your costliest days and the days you noted.",
                "Public prices are shown beside it. They do not change it.",
            ],
        ),
    }


def recent_notes(user) -> list[BehavioralSignal]:
    """The person's own notes of the last seven weeks, newest first. Mood and Risk both average the first NOTES_SHOWN."""
    first = timezone.localdate() - timedelta(days=(STRESS_WINDOWS * 7) - 1)
    return list(BehavioralSignal.objects.filter(user=user, timestamp__date__gte=first).order_by("-timestamp", "-id"))


def build_behavioral_stress(user) -> dict:
    linked = _build_linked_behavior_data(user)
    intelligence = linked["intelligence"]
    summary = intelligence["summary"]
    behavior = _usable_behavior(summary, intelligence["behavior"])
    planning_context = verified_intelligence.household_planning_context()

    if not linked["has_behavior_data"]:
        return {
            "own_average": None,
            "own_notes": [],
            "current_stress": None,
            "average_stress": None,
            "trend": "Unknown",
            "weekly_data": [],
            "weekly_labels": [],
            "message": "No stress data available",
            "recommendations": ["Log a few days or import your spending, then ALFRED can comment on stress."],
            "pressure_map": [],
            "linked_transactions": 0,
            "manual_signal_count": 0,
            "grounding": _behavioral_grounding(
                linked["linked_data"],
                planning_context=planning_context,
                notes=[
                    "Stress guidance has no user-owned behavioral pattern data yet; verified household context is attached only as a planning-pressure baseline.",
                    "External evidence contextualizes affordability pressure while Alfred waits for personal stress or spending signals.",
                ],
            ),
        }

    combined_series = _build_combined_stress_series(
        manual_series=linked["manual_series"],
        derived_scores=linked["derived_pressure_scores"],
        fallback_stress=_fallback_stress(summary),
    )
    trend = _series_trend(combined_series) if combined_series else "Unknown"
    recommendations = _dedupe_items(
        behavior.get("stress_drivers", []),
        behavior.get("ai_insights", []),
        _stress_recommendations_from_manual(linked["manual_signal_objects"]),
    )[:6]
    transactions = linked["linked_data"]["transactions"]
    manual_signal_count = linked["linked_data"]["manual_signal_count"]

    state = (f" Money pressure now: {summary['risk_level'].lower()}." if _income_metrics_known(summary)
             else f" {_income_gap(summary)}")
    if not combined_series:
        message = "Nothing noted and no spending in the last seven weeks." + state
    elif transactions and manual_signal_count:
        message = f"From {transactions} transaction{'s' if transactions != 1 else ''} and {manual_signal_count} days you noted." + state
    elif transactions:
        message = f"From {transactions} transaction{'s' if transactions != 1 else ''}." + state
    else:
        message = "From the days you noted."
    window_labels = linked["window_labels"]
    if window_labels and window_labels[0] != _window_label(timezone.localdate(), 0):
        message += f" The newest is from {window_labels[0]}."

    own_notes = [note.stress_score for note in linked["manual_signal_objects"]]
    return {
        "own_average": round(mean(own_notes), 1) if own_notes else None,
        "own_notes": own_notes,
        # Notes and spending mixed, for the weekly chart; never shown as the person's stress.
        "current_stress": round(combined_series[0], 2) if combined_series else None,
        "average_stress": round(mean(combined_series), 2) if combined_series else None,
        "trend": trend,
        "weekly_data": combined_series[:STRESS_WINDOWS],
        "weekly_labels": window_labels,
        "message": message,
        "recommendations": recommendations,
        "pressure_map": linked["pressure_map"],
        "linked_transactions": transactions,
        "manual_signal_count": manual_signal_count,
        "grounding": _behavioral_grounding(
            linked["linked_data"],
            planning_context=planning_context,
            notes=[
                "It comes from your weekly spending, the payments that repeat, your costliest days and the days you noted.",
                "Public prices are shown beside it. They do not change it.",
            ],
        ),
    }


def _behavioral_grounding(linked_data: dict, *, notes: list[str], planning_context: dict | None = None) -> dict:
    planning_context = planning_context or verified_intelligence.household_planning_context()
    evidence = [item for item in planning_context.get("evidence", []) if item]
    freshness = planning_context.get("freshness") or freshness_snapshot(evidence)
    return {
        "history": {
            "transactions": int(linked_data.get("transactions") or 0),
            "manual_signal_count": int(linked_data.get("manual_signal_count") or 0),
            "recurring_commitments": int(linked_data.get("recurring_commitments") or 0),
            "spike_days": int(linked_data.get("spike_days") or 0),
            "reference_month": linked_data.get("reference_month") or "",
            "peak_day": linked_data.get("peak_day") or "",
            "top_recurring": linked_data.get("top_recurring") or "",
            "top_categories": linked_data.get("top_categories") or [],
        },
        "evidence": evidence,
        "freshness": freshness,
        "external_context": planning_context.get("payload", {}),
        "proof_contract": _behavioral_proof_contract(evidence, freshness),
        "notes": [
            *notes,
            "These are rough guides from your own records, not a medical opinion or a prediction.",
            *planning_context.get("notes", []),
        ],
    }


def _behavioral_proof_contract(evidence: list[dict], freshness: dict) -> dict:
    return proof_contract_payload(
        evidence_items=evidence,
        freshness=freshness,
        required_sources=["World Bank", "Yahoo Finance"],
        advisory_surface="behavioral",
    )


def _build_linked_behavior_data(user) -> dict:
    intelligence = build_financial_intelligence(user)
    today = timezone.localdate()
    recent_signals = recent_notes(user)
    manual_signal_objects = recent_signals[:NOTES_SHOWN]
    manual_series = _manual_window_scores(recent_signals, today)
    derived_pressure = _build_derived_pressure_series(user)
    linked_transactions = int(intelligence["summary"].get("transactions") or 0)
    recurring_commitments = intelligence.get("recurring_commitments", []) or []
    spike_days = intelligence.get("spike_days", []) or []
    category_distribution = intelligence.get("charts", {}).get("category_labels", []) or []
    has_behavior_data = bool(recent_signals or linked_transactions or intelligence["loan_portfolio"]["active_loans"])

    return {
        "intelligence": intelligence,
        "manual_signal_objects": manual_signal_objects,
        "manual_series": manual_series,
        "window_labels": [
            _window_label(today, index)
            for index in range(STRESS_WINDOWS)
            if manual_series[index] is not None or (derived_pressure and derived_pressure[index]["has_activity"])
        ],
        "derived_pressure_scores": [item["score"] if item["has_activity"] else None for item in derived_pressure],
        "derived_pressure": derived_pressure,
        "pressure_map": _build_pressure_map(intelligence, derived_pressure),
        "linked_data": {
            "transactions": linked_transactions,
            "manual_signal_count": len(manual_signal_objects),
            "recurring_commitments": len(recurring_commitments),
            "spike_days": len(spike_days),
            "top_categories": category_distribution[:3],
            "reference_month": intelligence["summary"].get("reference_month", timezone.localdate().strftime("%B %Y")),
            "peak_day": spike_days[0]["date"] if spike_days else "",
            "top_recurring": recurring_commitments[0]["merchant"] if recurring_commitments else "",
        },
        "has_behavior_data": has_behavior_data,
    }


def _window_label(today, index: int) -> str:
    window_end = today - timedelta(days=index * 7)
    window_start = window_end - timedelta(days=6)
    return f"{window_start.strftime('%d %b')} - {window_end.strftime('%d %b')}"


def _manual_window_scores(signals: list[BehavioralSignal], today) -> list[float | None]:
    """Newest log of each weekly window (signals arrive newest first), so a log only meets its own week's spending."""
    scores = [None] * STRESS_WINDOWS
    for signal in signals:
        index = (today - timezone.localdate(signal.timestamp)).days // 7
        if 0 <= index < STRESS_WINDOWS and scores[index] is None:
            scores[index] = float(signal.stress_score or 0)
    return scores


def _build_derived_pressure_series(user, *, windows: int = STRESS_WINDOWS) -> list[dict]:
    today = timezone.localdate()
    # Same outflow rule as the canonical baseline: own transfers and unreviewed debits are not spending.
    expenses = [
        item
        for item in Expense.objects.in_rupee_totals().filter(
            user=user,
            direction="debit",
            transaction_date__gte=today - timedelta(days=(windows * 7) + 6),
        )
        .only("amount", "direction", "classification", "category", "merchant", "description", "raw_description",
              "counterparty", "company_name", "is_emotional", "transaction_date")
        .order_by("-transaction_date", "-id")
        if classify_cashflow(item).counts_cashflow_outflow
    ]
    if not expenses:
        return []

    window_payloads = []
    for index in range(windows):
        window_end = today - timedelta(days=index * 7)
        window_start = window_end - timedelta(days=6)
        window_items = [
            item
            for item in expenses
            if window_start <= item.transaction_date <= window_end
        ]
        if not window_items:
            window_payloads.append(
                {
                    "label": _window_label(today, index),
                    "score": 0.0,
                    "driver": "No debit activity captured in this window.",
                }
            )
            continue

        # Exact paise sums; one rounding at the API edge (FIN money sweep 2026-12-12).
        outflow_total = money_float(sum((item.amount or Decimal(0) for item in window_items), Decimal(0)))
        loan_total = sum((item.amount or Decimal(0) for item in window_items if classify_cashflow(item).bucket == "loan"), Decimal(0))
        discretionary_total = sum((item.amount or Decimal(0) for item in window_items if item.category in DISCRETIONARY_CATEGORIES), Decimal(0))
        emotional_count = sum(1 for item in window_items if item.is_emotional)
        merchant_counter = Counter(
            (item.merchant or item.category or "Unspecified").strip()
            for item in window_items
            if item.merchant or item.category
        )
        window_payloads.append(
            {
                "label": _window_label(today, index),
                "outflow_total": outflow_total,
                "loan_ratio": _safe_ratio(loan_total, outflow_total),
                "discretionary_ratio": _safe_ratio(discretionary_total, outflow_total),
                "emotional_count": emotional_count,
                "top_merchant": merchant_counter.most_common(1)[0][0] if merchant_counter else "Unspecified",
            }
        )

    average_outflow = mean(item["outflow_total"] for item in window_payloads if item.get("outflow_total")) if any(
        item.get("outflow_total") for item in window_payloads
    ) else 0.0

    results = []
    for item in window_payloads:
        if "outflow_total" not in item:
            results.append({**item, "outflow_total": 0.0, "has_activity": False})
            continue
        outflow_total = float(item.get("outflow_total") or 0)
        spend_intensity = _safe_ratio(outflow_total, average_outflow or outflow_total or 1)
        loan_ratio = float(item.get("loan_ratio") or 0)
        discretionary_ratio = float(item.get("discretionary_ratio") or 0)
        emotional_count = int(item.get("emotional_count") or 0)
        score = min(
            10.0,
            max(0.0, (max(spend_intensity - 0.75, 0) * 3.4))
            + (loan_ratio * 3.2)
            + (discretionary_ratio * 1.7)
            + min(emotional_count * 0.45, 1.35),
        )
        driver = _pressure_driver(
            loan_ratio=loan_ratio,
            discretionary_ratio=discretionary_ratio,
            emotional_count=emotional_count,
            spend_intensity=spend_intensity,
            top_merchant=item.get("top_merchant", "Unspecified"),
        )
        results.append(
            {
                "label": item["label"],
                "score": round(score, 2),
                "driver": driver,
                "outflow_total": round(outflow_total, 2),
                "has_activity": True,
            }
        )

    return results


def _pressure_driver(*, loan_ratio: float, discretionary_ratio: float, emotional_count: int, spend_intensity: float, top_merchant: str) -> str:
    if loan_ratio >= 0.28:
        return "Debt-servicing outflows dominated this period."
    if discretionary_ratio >= 0.38:
        return f"Lifestyle-heavy spending concentrated around {top_merchant}."
    if emotional_count >= 2:
        return "Emotion-tagged spending clustered in this period."
    if spend_intensity >= 1.3:
        return "Outflow volume spiked above your normal weekly pace."
    return "Pressure stayed within your recent spending range."


def _build_pressure_map(intelligence: dict, derived_pressure: list[dict]) -> list[dict]:
    summary = intelligence["summary"]
    behavior = _usable_behavior(summary, intelligence["behavior"])
    recurring_commitments = intelligence.get("recurring_commitments", []) or []
    spike_days = intelligence.get("spike_days", []) or []
    active_pressure = [item["score"] for item in derived_pressure if item["has_activity"]]
    fallback = _fallback_stress(summary)
    avg_pressure = round(mean(active_pressure), 2) if active_pressure else (
        round(fallback / 10, 2) if fallback is not None else None)
    income_known = _income_metrics_known(summary)

    return [
        {
            "label": "Money pressure",
            "score": round(float(summary.get("stress_score") or 0), 1) if income_known else None,
            "detail": (f"From what you save and what goes to loans."
                       if income_known else _income_gap(summary)),
        },
        {
            "label": "Extras",
            "score": round(float(summary.get("discretionary_ratio") or 0), 1),
            "detail": f"Shopping, eating out and similar, beside {len(recurring_commitments)} regular payment{'s' if len(recurring_commitments) != 1 else ''}.",
        },
        {
            "label": "Costly days",
            "score": min(round(len(spike_days) * 12.5, 1), 100.0),
            "detail": "How often one day costs far more than the rest.",
        },
        {
            "label": "Spending by week",
            "score": round(avg_pressure * 10, 1) if avg_pressure is not None else None,
            "detail": behavior.get("strategy") or "From your weekly spending alone: how much, on loans and on extras.",
        },
    ]


def _build_combined_stress_series(*, manual_series: list[float | None], derived_scores: list[float | None], fallback_stress: float) -> list[float]:
    series_length = max(len(manual_series), len(derived_scores))
    combined = []
    for index in range(series_length):
        manual_value = manual_series[index] if index < len(manual_series) else None
        derived_value = derived_scores[index] if index < len(derived_scores) else None
        if manual_value is not None and derived_value is not None:
            combined.append(round((manual_value * 0.65) + (derived_value * 0.35), 2))
        elif manual_value is not None:
            combined.append(round(manual_value, 2))
        elif derived_value is not None:
            combined.append(round(derived_value, 2))
    if combined or fallback_stress is None:
        return combined
    return [round(float(fallback_stress) / 10, 2)]


def _blend_current_stress(manual_series: list[float | None], derived_scores: list[float | None],
                          fallback_stress: float | None) -> float | None:
    combined = _build_combined_stress_series(
        manual_series=manual_series,
        derived_scores=derived_scores,
        fallback_stress=fallback_stress,
    )
    return round(combined[0], 2) if combined else None


def _income_metrics_known(summary: dict) -> bool:
    # Savings, debt service and the cash-flow stress score divide by recorded income, and debits awaiting review are
    # left out of the totals; without income, or with debits awaiting review, they read as 0% (the dashboard shows "-").
    return float(summary.get("history_income") or 0) > 0 and not float(summary.get("history_review_required") or 0) > 0


def _income_gap(summary: dict) -> str:
    if float(summary.get("history_review_required") or 0) > 0:
        return "Give your waiting payments a category first."
    return "Add your income to see this."


def _usable_behavior(summary: dict, behavior: dict) -> dict:
    """Without recorded income, drop the labels, tone and texts that read missing income as none."""
    if _income_metrics_known(summary):
        return behavior

    def keep(items):
        return [item for item in items or [] if not str(item).startswith(INCOME_DERIVED_TEXT)]

    return {
        **behavior,
        "ai_insights": keep(behavior.get("ai_insights")),
        "pattern_flags": keep(behavior.get("pattern_flags")),
        "stress_drivers": keep(behavior.get("stress_drivers")),
        "minute_details": keep(behavior.get("minute_details")),
        # Every strategy branch compares against the same monthly stress average.
        "strategy": "",
        "coach_tone": None,
        # The same rule with savings left out: loan and lifestyle shares come from debits alone.
        "personality": _behavior_personality(
            0.0,
            float(summary.get("loan_ratio") or 0) / 100,
            float(summary.get("discretionary_ratio") or 0) / 100,
            float(summary.get("stability_score") or 0),
        ),
    }


def _fallback_stress(summary: dict) -> float | None:
    return float(summary.get("stress_score") or 0) if _income_metrics_known(summary) else None


def _derive_fingerprint(*, summary: dict, behavior: dict, stress_level: float | None, linked: dict,
                        income_known: bool) -> str:
    if (income_known and float(summary.get("debt_service_ratio") or 0) >= 28) or (stress_level or 0) >= 7:
        return "Planning under pressure"
    if income_known and float(summary.get("stability_score") or 0) >= 75 and float(summary.get("savings_rate") or 0) >= 18:
        return "Steady saver"
    if linked["linked_data"]["transactions"] >= 8:
        return behavior.get("personality") or "A mix of spending and saving"
    return "A mix of spending and saving"


def _derive_spending_pattern(*, summary: dict, linked: dict, income_known: bool) -> str:
    discretionary_ratio = float(summary.get("discretionary_ratio") or 0)
    loan_ratio = float(summary.get("loan_ratio") or 0)
    recurring_count = int(linked["linked_data"]["recurring_commitments"] or 0)

    if loan_ratio >= 22:
        return "Much of it goes to loans"
    if discretionary_ratio >= 35:
        return "Much of it goes on extras"
    if recurring_count >= 3:
        return "Mostly regular payments"
    if income_known and float(summary.get("savings_rate") or 0) >= 20:
        return "Well under control"
    return "Mixed"


def _derive_decision_style(*, summary: dict, behavior: dict, stress_level: float | None, income_known: bool) -> str:
    if (stress_level or 0) >= 7 or (income_known and str(summary.get("risk_level") or "").lower() == "high"):
        return "Quickly, under pressure"
    if income_known and float(summary.get("discipline_score") or 0) >= 70 and float(summary.get("stability_score") or 0) >= 70:
        return "By the numbers"
    if income_known and behavior.get("coach_tone") == "gentle":
        return "Carefully"
    return "Balanced"


def _stress_recommendations_from_manual(signals: list[BehavioralSignal]) -> list[str]:
    if not signals:
        return []
    # The model default of 0 means "not logged", as in the Risk health score.
    logged_sleep = [float(item.sleep_hours) for item in signals if item.sleep_hours > 0]
    avg_work = mean(float(item.work_hours or 0) for item in signals)
    avg_stress = mean(float(item.stress_score or 0) for item in signals)
    recommendations = []
    if avg_stress > 6:
        recommendations.append("You noted high stress lately. Put off buying what you do not need.")
    if logged_sleep and mean(logged_sleep) < 6:
        recommendations.append("You slept little lately. Sleep on big money decisions.")
    if avg_work > 10:
        recommendations.append("You worked long days lately. Leave big money decisions for a calmer day.")
    return recommendations


def _series_trend(values: list[float]) -> str:
    if len(values) >= 4:
        midpoint = len(values) // 2
        recent_window = mean(values[:midpoint])
        older_window = mean(values[midpoint:])
        delta = recent_window - older_window
        if delta >= 0.6:
            return "Increasing"
        if delta <= -0.6:
            return "Decreasing"
        return "Stable"
    if len(values) >= 2:
        delta = values[0] - values[-1]
        if delta >= 0.5:
            return "Increasing"
        if delta <= -0.5:
            return "Decreasing"
    return "Stable"


def _dedupe_items(*groups: list[str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for item in group or []:
            text = str(item or "").strip()
            if not text or text in seen:
                continue
            seen.add(text)
            ordered.append(text)
    return ordered


def _safe_ratio(value: float, base: float) -> float:
    if not base:
        return 0.0
    return float(value or 0) / float(base or 1)
