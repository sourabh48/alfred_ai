from __future__ import annotations

import math
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from alfred_ai.services.currency import money_text
from .income_intelligence import build_employment_income_signals
from apps.ml_engine.inference_adapters.salary_predictor import MODEL_PATH, salary_predictor
from apps.ml_engine.models import AdaptiveModelState
from apps.ml_engine.training.quality import validation_blockers


CITY_TIER_SCORES = {
    "mumbai": 1.0,
    "bangalore": 0.95,
    "bengaluru": 0.95,
    "delhi": 0.92,
    "gurgaon": 0.9,
    "noida": 0.88,
    "pune": 0.86,
    "hyderabad": 0.83,
    "chennai": 0.82,
    "kolkata": 0.78,
}


def build_salary_projection(user, profile, *, macro: dict, latest_resume=None, overrides: dict | None = None, income_signals: dict | None = None) -> dict:
    inputs = build_projection_inputs(
        user,
        profile,
        latest_resume=latest_resume,
        overrides=overrides,
        income_signals=income_signals,
    )
    model_runtime = resolve_salary_model_runtime(user, inputs)
    growth_context = build_growth_context(macro=macro, inputs=inputs)

    base_income = (
        model_runtime["predicted_monthly_income"]
        if model_runtime["available"]
        else inputs["current_income"]
    )
    yearly_multiplier = 1 + growth_context["annual_growth"]
    projections = []
    # Growth on an unknown income would only draw a row of zeros.
    for year in range(1, 6) if base_income > 0 else ():
        if model_runtime["available"]:
            projected_income = base_income * (yearly_multiplier ** year)
        else:
            projected_income = inputs["current_income"] * (yearly_multiplier ** year)
        inflation = growth_context["inflation"]
        projections.append(
            {
                "year": year,
                "projected_income": round(projected_income, 2),
                "real_income_estimate": round(projected_income / ((1 + (inflation / 100)) ** year), 2) if inflation else round(projected_income, 2),
            }
        )

    projection_mode = "hybrid_model_backed" if model_runtime["available"] else "heuristic"
    projection_method = (
        "It starts from the pay ALFRED's own model expects for you, then adds a yearly raise worked out by a fixed rule."
        if model_runtime["available"]
        else "It starts from your own income and adds a yearly raise worked out by a fixed rule."
    )
    insights = [
        (
            f"It starts from {money_text(model_runtime['predicted_monthly_income'])} a month, the pay ALFRED's own model expects for you, "
            f"and adds {growth_context['annual_growth'] * 100:.1f}% a year."
            if model_runtime["available"]
            else f"It starts from your income and adds {growth_context['annual_growth'] * 100:.1f}% a year, from a fixed rule."
        ),
        *economy_lines(growth_context),
        "More skills and more experience raise the yearly figure.",
    ]
    if not projections:
        insights = ["Confirm your income in Settings to see a projection."]
    if (growth_context["market_return"] or 0) < -5:
        insights.append("The share market is weak, and companies may hire less. Keep more savings before you move.")
    elif (growth_context["market_return"] or 0) > 5:
        insights.append("The share market is strong, which often helps hiring.")
    reasoning = build_projection_reasoning(
        model_runtime=model_runtime,
        inputs=inputs,
        growth_context=growth_context,
        macro=macro,
    )

    return {
        "current_income": inputs["current_income"],
        "projections": projections,
        "message": "" if projections else "Confirm your income in Settings to see a projection.",
        "projection_mode": projection_mode,
        "projection_method": projection_method,
        "projection_basis": {
            "annual_growth_rate": round(growth_context["annual_growth"] * 100, 2),
            "skills_count": len(inputs["skills"]),
            "experience_years": inputs["experience_years"],
            "macro_drag": round(growth_context["macro_drag"] * 100, 2),
            "baseline_source": "salary_predictor_model" if model_runtime["available"] else "reported_income",
            "baseline_monthly_income": round(base_income, 2),
            "reported_current_income": round(inputs["current_income"], 2),
            "reported_income_mode": inputs["income_signals"]["reported_income"]["mode"],
            "annualized_compensation": round(inputs["income_signals"]["annualized_compensation"], 2),
            "current_employer": inputs["income_signals"]["current_employer"],
            "model_predicted_income": round(model_runtime["predicted_monthly_income"], 2) if model_runtime["available"] else None,
        },
        "macro_context": macro["payload"],
        "evidence": macro["evidence"],
        "income_signals": inputs["income_signals"],
        "insights": insights[:5],
        "reasoning": reasoning,
        "explainability_note": "An estimate from a fixed rule, not a promise.",
        "projection_confidence": build_projection_confidence(
            model_runtime=model_runtime,
            inputs=inputs,
            macro=macro,
        ),
    }


def build_projection_inputs(user, profile, *, latest_resume=None, overrides: dict | None = None, income_signals: dict | None = None) -> dict:
    overrides = overrides or {}
    resume_payload = (latest_resume.extracted_payload or {}) if latest_resume and latest_resume.parser_status == "parsed" else {}
    profile_skills = [item.strip() for item in (profile.skills or "").split(",") if item.strip()]
    resume_skills = [str(item).strip() for item in (resume_payload.get("skills") or []) if str(item).strip()]
    skills = overrides.get("skills")
    if skills is None:
        skills = resume_skills or profile_skills

    resolved_income_signals = income_signals or build_employment_income_signals(
        user=user,
        latest_resume=latest_resume,
        profile=profile,
    )
    current_income = float(
        overrides.get(
            "monthly_income",
            resolved_income_signals.get("monthly_cash_income")
            or 0,
        )
        or 0
    )
    variable_income = float(overrides.get("variable_income", getattr(user, "rupee_variable_income", 0) or 0) or 0)
    return {
        "current_income": current_income,
        "variable_income": variable_income,
        "rent_or_emi": float(overrides.get("rent_or_emi", getattr(user, "rupee_rent_or_emi", 0) or 0) or 0),
        "city": str(overrides.get("city", getattr(user, "city", "") or "") or ""),
        "experience_years": float(overrides.get("experience_years", profile.experience_years or 0) or 0),
        "skills": [str(item).strip() for item in skills if str(item).strip()],
        "account_age_days": max((timezone.now() - getattr(user, "created_at", timezone.now())).days, 0),
        "resume_used": bool(resume_skills and skills == resume_skills),
        "income_signals": resolved_income_signals,
    }


def economy_lines(growth_context) -> list[str]:
    """One sentence with the economy figures that are known; nothing when none is."""
    known = [text for key, text in (("unemployment", "unemployment in India is {:.1f}%"), ("inflation", "prices rise {:.1f}% a year"))
             if growth_context[key] is not None]
    values = [growth_context[key] for key in ("unemployment", "inflation") if growth_context[key] is not None]
    line = " and ".join(known).format(*values)
    return [line[0].upper() + line[1:] + "."] if line else []


def build_growth_context(*, macro: dict, inputs: dict) -> dict:
    def figure(part, key):  # None when the source gave nothing: a missing figure is never shown as 0.0%
        found = macro["payload"][part].get(key)
        return None if found is None else float(found)

    known = {"unemployment": figure("unemployment", "latest_value"), "inflation": figure("inflation", "latest_value"),
             "market_return": figure("market", "one_month_return_pct")}
    unemployment, inflation, market_return = (value or 0 for value in known.values())

    skills_score = min(len(inputs["skills"]) * 0.004, 0.02)
    experience_score = 0.012 if 2 <= inputs["experience_years"] <= 8 else (0.008 if inputs["experience_years"] > 8 else 0.004)
    macro_drag = max(unemployment - 5, 0) * 0.003 + max(inflation - 6, 0) * 0.002
    market_signal = 0.003 if market_return > 2 else (-0.003 if market_return < -5 else 0)
    annual_growth = min(max(0.07 + skills_score + experience_score + market_signal - macro_drag, 0.03), 0.16)

    return {
        "annual_growth": annual_growth,
        "skills_score": skills_score,
        "experience_score": experience_score,
        "macro_drag": macro_drag,
        **known,
    }


def resolve_salary_model_runtime(user, inputs: dict) -> dict:
    state = AdaptiveModelState.objects.filter(model_key="salary_predictor").first()
    state_payload = {
        "available": False,
        "status": "missing",
        "is_fresh": False,
        "quality_score": 0.0,
        "confidence_estimate": 0.0,
        "sample_count": 0,
        "artifact_path": "",
        "last_finished_at": None,
        "next_refresh_due_at": None,
        "inference_ready": False,
        "inference_reason": "no_model_state",
    }
    if state is None:
        return {"available": False, "predicted_monthly_income": None, "state": state_payload}

    artifact_path = resolve_artifact_path(state.artifact_path or MODEL_PATH)
    state_payload = {
        "available": state.status == "ready",
        "status": state.status,
        "is_fresh": state.is_fresh,
        "quality_score": round(float(state.quality_score or 0), 2),
        "confidence_estimate": round(float(state.confidence_estimate or 0), 2),
        "sample_count": int(state.sample_count or 0),
        "artifact_path": str(artifact_path),
        "last_finished_at": state.last_finished_at.isoformat() if state.last_finished_at else None,
        "next_refresh_due_at": state.next_refresh_due_at.isoformat() if state.next_refresh_due_at else None,
        "inference_ready": False,
        "inference_reason": "state_not_ready",
    }
    if state.status != "ready":
        return {"available": False, "predicted_monthly_income": None, "state": state_payload}
    if not artifact_path.is_file():
        state_payload["inference_reason"] = "artifact_missing"
        return {"available": False, "predicted_monthly_income": None, "state": state_payload}
    if not state.is_fresh:
        state_payload["inference_reason"] = "model_stale"
        return {"available": False, "predicted_monthly_income": None, "state": state_payload}
    blockers = validation_blockers(state.model_key, state.sample_count, state.quality_score, state.confidence_estimate)
    if blockers:
        state_payload["inference_reason"] = "validation_blocked"
        state_payload["validation_blockers"] = blockers
        return {"available": False, "predicted_monthly_income": None, "state": state_payload}

    feature_vector = {
        "variable_income": inputs["variable_income"],
        "rent_or_emi": inputs["rent_or_emi"],
        "city_tier_score": CITY_TIER_SCORES.get(inputs["city"].lower(), 0.75),
        "account_age_days": inputs["account_age_days"],
    }
    try:
        prediction = salary_predictor.predict(
            feature_vector,
            model_path=str(artifact_path),
            force_reload=getattr(salary_predictor, "_loaded_from", None) != str(artifact_path),
        )
    except Exception:
        state_payload["inference_reason"] = "load_or_predict_failed"
        return {"available": False, "predicted_monthly_income": None, "state": state_payload}

    if not math.isfinite(prediction) or prediction <= 0:
        state_payload["inference_reason"] = "invalid_prediction"
        return {"available": False, "predicted_monthly_income": None, "state": state_payload}

    state_payload["inference_ready"] = True
    state_payload["inference_reason"] = "ok"
    return {
        "available": True,
        "predicted_monthly_income": round(float(prediction), 2),
        "state": state_payload,
    }


def build_projection_confidence(*, model_runtime: dict, inputs: dict, macro: dict) -> dict:
    support = {
        "income_present": bool(inputs["current_income"] > 0),
        "skills_count": len(inputs["skills"]),
        "resume_used": bool(inputs["resume_used"]),
        "macro_evidence_count": len(macro.get("evidence") or []),
    }
    model_payload = model_runtime["state"]
    if model_runtime["available"]:
        freshness_note = "fresh" if model_payload["is_fresh"] else "stale"
        return {
            "status": "model_backed_baseline",
            "score": round(float(model_payload["confidence_estimate"] or 0), 1),
            "label": "Started from ALFRED's own model",
            "summary": (
                f"The starting pay comes from ALFRED's own model, trained on {model_payload['sample_count']} samples ({freshness_note})."
            ),
            "method": "The score is about the starting pay only, not the five years.",
            "model": model_payload,
            "support": support,
        }

    return {
        "status": "unavailable",
        "score": None,
        "label": "A fixed rule",
        "summary": "An estimate from a fixed rule, not a promise.",
        "method": "ALFRED cannot say how likely it is.",
        "model": model_payload,
        "support": support,
    }


def build_projection_reasoning(*, model_runtime: dict, inputs: dict, growth_context: dict, macro: dict) -> list[dict]:
    model_payload = model_runtime["state"]
    reasoning = [
        {
            "label": "Starting point",
            "detail": (
                f"ALFRED's own model expects {money_text(model_runtime['predicted_monthly_income'])} a month for you."
                if model_runtime["available"]
                else f"Your income of {money_text(inputs['current_income'])} a month."
            ),
            "source": "salary_model" if model_runtime["available"] else "reported_income",
        },
        {
            "label": "Skills",
            "detail": f"{len(inputs['skills'])} on your list add {growth_context['skills_score'] * 100:.1f}% a year.",
            "source": "profile_and_resume",
        },
        {
            "label": "Experience",
            "detail": f"{inputs['experience_years']:.1f} years add {growth_context['experience_score'] * 100:.1f}% a year.",
            "source": "career_profile",
        },
        {
            "label": "The economy",
            "detail": " ".join([*economy_lines(growth_context), f"This takes off {growth_context['macro_drag'] * 100:.1f}% a year."
                                if economy_lines(growth_context) else "No current figures, so it changes nothing here."]),
            "source": "verified_macro_context",
        },
        {
            "label": "The share market",
            "detail": (f"It moved {growth_context['market_return']:.1f}% lately." if growth_context["market_return"] is not None
                       else "No current figure, so it changes nothing here.") + f" All together: {growth_context['annual_growth'] * 100:.1f}% a year.",
            "source": "verified_market_context",
        },
    ]
    if model_runtime["available"]:
        reasoning.append(
            {
                "label": "ALFRED's own model",
                "detail": (
                    f"The stored salary model is {model_payload['status']} with confidence {model_payload['confidence_estimate']:.1f}/100, "
                    f"quality {model_payload['quality_score']:.1f}/100, and {model_payload['sample_count']} training samples."
                ),
                "source": "model_training_state",
            }
        )
    return reasoning


def build_projection_simulation(*, user, profile, macro: dict, latest_resume=None, overrides: dict) -> dict:
    baseline = build_salary_projection(user, profile, macro=macro, latest_resume=latest_resume)
    scenario = build_salary_projection(user, profile, macro=macro, latest_resume=latest_resume, overrides=overrides)
    baseline_year_1 = baseline["projections"][0]["projected_income"] if baseline["projections"] else 0.0
    baseline_year_5 = baseline["projections"][-1]["projected_income"] if baseline["projections"] else 0.0
    scenario_year_1 = scenario["projections"][0]["projected_income"] if scenario["projections"] else 0.0
    scenario_year_5 = scenario["projections"][-1]["projected_income"] if scenario["projections"] else 0.0

    return {
        "baseline": baseline,
        "scenario": scenario,
        "delta": {
            "year_1_projected_income": round(scenario_year_1 - baseline_year_1, 2) if baseline["projections"] and scenario["projections"] else None,
            "year_5_projected_income": round(scenario_year_5 - baseline_year_5, 2) if baseline["projections"] and scenario["projections"] else None,
            "baseline_mode": baseline["projection_mode"],
            "scenario_mode": scenario["projection_mode"],
        },
        "assumptions": {
            "macro_context_locked": True,
            "macro_source": "Current verified macro snapshot",
            "overridden_fields": sorted(overrides.keys()),
            "baseline_method": baseline["projection_method"],
            "scenario_method": scenario["projection_method"],
            "explainability_note": "Baseline and scenario reasoning are returned separately so users can see exactly which inputs changed the outcome.",
        },
    }


def resolve_artifact_path(raw_path: str) -> Path:
    candidate = Path(raw_path or MODEL_PATH)
    if not candidate.is_absolute():
        candidate = Path(settings.BASE_DIR) / candidate
    return candidate
