from __future__ import annotations

from dataclasses import dataclass

from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
from apps.integrations.services import verified_intelligence
from apps.integrations.services.verified_intelligence import freshness_snapshot, proof_contract_payload
from apps.ml_engine.inference_adapters.relationship_model import relationship_model_predictor
from apps.relationship.models import RelationshipProfile


@dataclass
class RelationshipAlignment:
    payload: dict


def build_relationship_alignment(user) -> RelationshipAlignment:
    baseline = resolve_canonical_financial_baseline(user)
    profile = RelationshipProfile.objects.filter(user=user).order_by("-id").first()
    if not profile:
        empty_freshness = freshness_snapshot([])
        return RelationshipAlignment(
            {
                "alignment_score": 0,
                "compatibility": "Unknown",
                "message": "Add your partner to see where you match.",
                "insights": ["Add your partner's name and three rough scores."],
                "factors": [],
                "financial_baseline": baseline,
                "grounding": {
                    "history": {
                        "monthly_income": float(baseline.get("monthly_income", 0) or 0),
                        "monthly_expenses": 0.0,
                        "savings_rate": 0.0,
                        "debt_pressure": 0.0,
                    },
                    "evidence": [],
                    "freshness": empty_freshness,
                    "proof_contract": proof_contract_payload(
                        evidence_items=[],
                        freshness=empty_freshness,
                        required_sources=["World Bank", "Yahoo Finance"],
                        advisory_surface="relationship_alignment",
                    ),
                    "notes": [
                        "Nothing to compare until you add your partner.",
                    ],
                },
            }
        )

    monthly_income = float(baseline.get("monthly_income", 0) or 0)
    recent_expense_total = float(baseline.get("observed_average_monthly_variable_spend", 0) or 0)
    monthly_emi = float(baseline.get("recurring_emi_burden", 0) or 0)
    fixed_load = float(baseline.get("fixed_obligations", 0) or 0)
    savings_rate = max(0.0, min(100.0, float(baseline.get("savings_rate", 0) or 0)))
    debt_pressure = max(0.0, min(100.0, float(baseline.get("debt_burden_ratio", 0) or 0)))

    planning_context = verified_intelligence.household_planning_context()
    planning_payload = planning_context.get("payload", {})
    inflation_payload = planning_payload.get("inflation", {})
    market_payload = planning_payload.get("market", {})
    evidence_items = planning_context.get("evidence", [])
    evidence_freshness = planning_context.get("freshness") or freshness_snapshot(evidence_items)

    # Fields default to 0 and absent evidence reads as 0, so neither may be scored as a measurement.
    income_known = monthly_income > 0
    # Without recorded spending (e.g. a credit-only statement) the savings rate is income minus fixed load, not a measured habit.
    savings_known = (income_known and recent_expense_total > 0
                     and baseline.get("metric_states", {}).get("savings_capacity", {}).get("status", "unavailable") != "unavailable")
    partner_score = float(profile.partner_financial_score or 0)
    compatibility_input = float(profile.compatibility_score or 0)
    inflation_value = inflation_payload.get("latest_value")
    volatility_value = market_payload.get("india_vix")
    # Each source fails independently; a missing one must not be scored as zero pressure.
    planning_known = inflation_value is not None and volatility_value is not None
    missing_inputs = [label for label, present in (
        ("Your income", income_known), ("Your spending history", savings_known or not income_known),
        ("Partner financial score", bool(partner_score)), ("Compatibility input", bool(compatibility_input)),
        ("Inflation context", inflation_value is not None), ("Market volatility context", volatility_value is not None)) if not present]

    baseline_financial_score = round(max(25.0, min(95.0, (savings_rate * 0.55) + (100.0 - debt_pressure) * 0.45)), 2)
    user_habit_score = max(20.0, min(100.0, savings_rate))
    financial_alignment = max(20.0, 100.0 - abs(partner_score - baseline_financial_score))
    habit_alignment = max(20.0, 100.0 - abs(float((profile.partner_savings_habits or 0) * 20) - user_habit_score))
    shared_resilience = max(20.0, min(100.0, (compatibility_input * 0.65) + ((100.0 - debt_pressure) * 0.35)))
    planning_pressure = max(
        15.0,
        min(
            100.0,
            100.0
            - (
                float(inflation_value or 0) * 4.5
                + float(volatility_value or 0) * 1.1
            ),
        ),
    )

    factors = []
    if savings_known and partner_score:
        factors.append({"label": "Money skills", "score": round(financial_alignment, 2), "weight": 0.32, "detail": "Your partner's score beside yours. Closer is higher."})
    if savings_known:
        factors.append({"label": "Saving habits", "score": round(habit_alignment, 2), "weight": 0.23, "detail": "Your partner's habit beside what you really save. Closer is higher."})
    if income_known and compatibility_input:
        factors.append({"label": "Room for shared plans", "score": round(shared_resilience, 2), "weight": 0.3, "detail": "How well you agree, and how much of your income is free of rent and loans."})
    if planning_known:
        factors.append({"label": "Calm prices and markets", "score": round(planning_pressure, 2), "weight": 0.15, "detail": "Planning together is easier when prices and markets are calm."})

    scored = income_known and bool(factors)
    if scored:
        weights = {"Money skills": financial_alignment, "Saving habits": habit_alignment,
                   "Room for shared plans": shared_resilience, "Calm prices and markets": planning_pressure}
        total_weight = sum(item["weight"] for item in factors)
        heuristic_score = round(sum(weights[item["label"]] * item["weight"] for item in factors) / total_weight, 2)
    else:
        heuristic_score = 0
    ml_prediction = None if missing_inputs else relationship_model_predictor.predict_score(
        {
            "partner_financial_score": partner_score,
            "partner_savings_habits": float(profile.partner_savings_habits or 0),
            "user_savings_rate": float(savings_rate or 0),
            "user_debt_pressure": float(debt_pressure or 0),
            "monthly_income_band": min(12.0, float(monthly_income or 0) / 25000.0) if monthly_income else 0.0,
        }
    )
    if ml_prediction is not None:
        alignment_score = round((heuristic_score * 0.7) + (float(ml_prediction) * 0.3), 2)
        model_note = "A small model on this PC adjusted the score a little."
    else:
        alignment_score = heuristic_score
        model_note = "The score comes from fixed rules."

    if not scored:
        compatibility = "Unknown"
    elif alignment_score >= 80:
        compatibility = "Very well"
    elif alignment_score >= 65:
        compatibility = "Well"
    elif alignment_score >= 50:
        compatibility = "In part"
    else:
        compatibility = "Little"

    insights = []
    if not income_known:
        insights.append("Add your income in Settings. ALFRED cannot compare without it.")
    elif debt_pressure >= 45:
        insights.append("Loans and rent take a large part of your income. Take on big shared costs one at a time.")
    elif not savings_known:
        insights.append("Add recent spending so ALFRED can see what you save.")
    elif savings_rate >= 25:
        insights.append("You save well, so shared goals a few years away look reachable.")
    else:
        insights.append("You save little now. Talk about this month's costs before the far-off goals.")
    if scored:
        message = f"From your partner's scores, your own income and loans, and today's prices."
    elif income_known:
        message = "No score yet: ALFRED has too little to compare."
    else:
        message = "No score yet: add your income in Settings."
    if income_known and missing_inputs:
        message += f" Still missing: {', '.join(missing_inputs)}."

    return RelationshipAlignment(
        {
            "alignment_score": alignment_score,
            "compatibility": compatibility,
            "message": message,
            "insights": insights,
            "coverage": {"status": "insufficient_data" if not scored else ("partial" if missing_inputs else "observed"),
                         "missing_inputs": missing_inputs},
            "financial_baseline": baseline,
            "factors": factors if scored else [],
            "grounding": {
                "history": {
                    "monthly_income": round(monthly_income, 2),
                    "monthly_expenses": round(recent_expense_total, 2),
                    "spend_observed": savings_known,
                    "monthly_emi": round(monthly_emi, 2),
                    "fixed_load": round(fixed_load, 2),
                    "savings_rate": round(savings_rate, 2),
                    "debt_pressure": round(debt_pressure, 2),
                },
                "evidence": evidence_items,
                "freshness": evidence_freshness,
                "external_context": planning_payload,
                "proof_contract": proof_contract_payload(
                    evidence_items=evidence_items,
                    freshness=evidence_freshness,
                    required_sources=["World Bank", "Yahoo Finance"],
                    advisory_surface="relationship_alignment",
                ),
                "notes": [
                    "It uses your own records and public prices.",
                    "It is about money plans only, not about how you feel for each other.",
                    "It is a rough guide, not a prediction.",
                    *planning_context.get("notes", []),
                    model_note,
                ],
            },
        }
    )
