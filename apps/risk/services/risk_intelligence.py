from __future__ import annotations

from datetime import timedelta
from statistics import mean

from django.utils import timezone

from apps.behavioral.services import NOTES_SHOWN, recent_notes
from apps.career.models import CareerJobAnalysis, CareerProfile
from apps.career.services import job_intelligence
from apps.career.services.application_book import OWN_ENTRY
from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
from apps.family.models import Dependent
from apps.integrations.services import verified_intelligence
from apps.integrations.services.verified_intelligence import freshness_snapshot, proof_contract_payload
from apps.mobility.services import bike_service_intelligence
from apps.risk.models import RiskSignal

RISK_NEWS_QUERIES = {
    "financial": "India inflation fuel prices EMI interest rates cost of living",
    "health": "India workplace stress burnout health news",
    "relocation": "India rent prices relocation cost of living cities",
    "mobility": "India two wheeler recall road safety fuel prices maintenance",
}
# A manual risk snapshot older than this no longer describes the present (owner decision, 2026-11-05).
MANUAL_SNAPSHOT_MAX_AGE = timedelta(days=90)


def _clamp(value: float, lower: float = 0.0, upper: float = 100.0) -> float:
    return max(lower, min(upper, value))


def _covered_level(score: float, coverage: dict) -> str:
    return "insufficient_data" if coverage["status"] == "insufficient_data" else _level(score)


def _level(score: float) -> str:
    if score >= 75:
        return "critical"
    if score >= 55:
        return "high"
    if score >= 35:
        return "guarded"
    return "low"


def _trend(values: list[float]) -> str:
    if len(values) < 4:
        return "insufficient_history"
    midpoint = len(values) // 2
    recent = mean(values[:midpoint])
    older = mean(values[midpoint:])
    delta = recent - older
    if delta >= 5:
        return "rising"
    if delta <= -5:
        return "falling"
    return "stable"


def _category_coverage(inputs: dict[str, bool]) -> dict:
    available = [label for label, present in inputs.items() if present]
    missing = [label for label, present in inputs.items() if not present]
    status = "insufficient_data" if not available else ("partial" if missing else "observed")
    return {"status": status, "available_inputs": available, "missing_inputs": missing}


def _usable_evidence(items: list[dict]) -> bool:
    return any(item.get("status") in {"fresh", "stale"} for item in items if item)


def _dedupe_evidence(items: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for item in items:
        if not item:
            continue
        key = (item.get("source_url", ""), item.get("verified_at", ""), item.get("title", ""))
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


class RiskIntelligenceService:
    def build_outlook(self, user) -> dict:
        history = list(
            RiskSignal.objects.filter(user=user)
            .only("id", "layoff_risk", "illness_risk", "relocation_risk", "timestamp")
            .order_by("-timestamp", "-id")[:12]
        )
        newest = history[0] if history else None
        latest = newest if newest and newest.timestamp >= timezone.now() - MANUAL_SNAPSHOT_MAX_AGE else None
        old_snapshot_note = (f"Your last rating ({timezone.localtime(newest.timestamp):%d %b %Y}) is older than 90 days; not counted"
                             if newest and not latest else "")
        profile = CareerProfile.objects.filter(user=user).only("role").first()
        latest_job_analysis = (
            CareerJobAnalysis.objects.filter(user=user).exclude(source_document_name=OWN_ENTRY)
            .only("fit_score", "extracted_payload", "company", "created_at")
            .order_by("-created_at", "-id")
            .first()
        )
        role = profile.role if profile and profile.role and profile.role != "Profile pending" else ""
        if role:
            # Only the generic role goes to the news search; the company of a job you analyzed stays on this PC (owner decision).
            career_market = job_intelligence.market_outlook(role, "")
        else:
            career_market = job_intelligence.market_without_role(verified_intelligence.macro_context())
        macro = career_market["macro_context"]

        unemployment = macro["unemployment"].get("latest_value") or 0
        inflation = macro["inflation"].get("latest_value") or 0
        market = macro["market"]
        market_return = market.get("one_month_return_pct") or 0
        market_volatility = market.get("india_vix") or market.get("realized_volatility_pct") or 0

        manual_layoff = float(latest.layoff_risk) if latest else 0.0
        manual_illness = float(latest.illness_risk) if latest else 0.0
        manual_relocation = float(latest.relocation_risk) if latest else 0.0

        # The same notes and average as the Mood page, so a months-old log cannot read as current burnout.
        recent_behavior = [(note.stress_score, note.sleep_hours, note.work_hours) for note in recent_notes(user)[:NOTES_SHOWN]]
        avg_stress = mean(row[0] for row in recent_behavior) if recent_behavior else 0.0
        # These model fields default to 0, which means "not logged" rather than a measured zero.
        logged_sleep = [row[1] for row in recent_behavior if row[1] > 0]
        logged_work = [row[2] for row in recent_behavior if row[2] > 0]
        avg_sleep = mean(logged_sleep) if logged_sleep else 0.0
        avg_work = mean(logged_work) if logged_work else 0.0

        baseline = resolve_canonical_financial_baseline(user)
        liquid_cash = float(baseline.get("liquid_cash", 0) or 0)
        monthly_emi = float(baseline.get("recurring_emi_burden", 0) or 0)
        dependents = Dependent.objects.filter(user=user).count()
        monthly_income = float(baseline.get("monthly_income", 0) or 0)
        debt_burden = float(baseline.get("debt_burden_ratio", 0) or 0)
        emergency_months = float(baseline.get("liquid_runway_months", 0) or 0)
        states = baseline.get("metric_states") or {}
        runway_known = (states.get("liquid_runway_months") or {}).get("status", "unavailable") != "unavailable"
        # No active bank account means liquid cash is unknown, not zero.
        liquid_known = (states.get("liquid_cash") or {}).get("status", "unavailable") != "unavailable"

        mobility = bike_service_intelligence.risk_snapshot(user)
        mobility_summary = mobility.get("summary", {})
        condition_score = mobility_summary.get("latest_condition_score") or 0
        mobility_risk = _clamp(
            (mobility_summary.get("critical_faults", 0) * 18)
            + (mobility_summary.get("expired_documents", 0) * 18)
            + (mobility_summary.get("expiring_documents", 0) * 8)
            + (max(0, 65 - condition_score) * 0.5 if condition_score else 0)
        )
        document_compliance = mobility_summary.get("document_compliance_score", 0)
        vehicle_records = bool(condition_score or document_compliance or mobility_summary.get("critical_faults")
                               or mobility_summary.get("expired_documents") or mobility_summary.get("expiring_documents"))
        market_usable = bool(role) and career_market.get("measured") is not False and _usable_evidence(career_market.get("evidence", []))

        available_fit = latest_job_analysis.available_fit_score if latest_job_analysis else None
        fit_gap = max(0.0, 100.0 - float(available_fit)) if available_fit is not None else 0.0

        career_score = _clamp(
            (manual_layoff * 0.35)
            + (career_market["risk_score"] * 0.45)
            + (fit_gap * 0.15)
            + (4 if market_return < -4 else 0)
        )
        health_score = _clamp(
            (manual_illness * 0.45)
            + (avg_stress * 5.5)
            + (max(0, 6 - avg_sleep) * 8 if logged_sleep else 0)
            + (max(0, avg_work - 9) * 3)
            + (max(0, inflation - 6) * 1.8)
        )
        financial_score = _clamp(
            (debt_burden * 0.7)
            + ((18 if emergency_months < 1 else (10 if emergency_months < 3 else 0)) if runway_known else 0)
            + (dependents * 3.5)
            + (max(0, unemployment - 5) * 2.8)
        )
        relocation_score = _clamp(
            (manual_relocation * 0.45)
            + (max(0, debt_burden - 35) * 0.6)
            + (6 if inflation >= 6 else 0)
            + (6 if market_volatility >= 20 else 0)
        )

        career_values = [float(item.layoff_risk) for item in history]
        health_values = [float(item.illness_risk) for item in history]
        relocation_values = [float(item.relocation_risk) for item in history]
        coverage = {
            "career": _category_coverage({"your layoff rating": bool(latest), "a job you checked": available_fit is not None,
                                          "job market news": market_usable}),
            "financial": _category_coverage({"income": bool(monthly_income), "savings": runway_known}),
            "health": _category_coverage({"your illness rating": bool(latest), "a mood entry": bool(recent_behavior)}),
            "relocation": _category_coverage({"your moving rating": bool(latest), "income": bool(monthly_income)}),
            "mobility": _category_coverage({"vehicle records": vehicle_records}),
        }

        consolidated = [
            {
                "key": "career",
                "label": "Job",
                "score": round(career_score, 1),
                "level": _covered_level(career_score, coverage["career"]),
                "coverage": coverage["career"],
                "trend": _trend(career_values),
                "note": "From the job market for your role, the last job you checked and your own rating.",
                "drivers": [
                    f"You rated it {manual_layoff:.0f} of 100" if latest else (old_snapshot_note or "You have not rated it"),
                    f"Job market risk {career_market['risk_score']:.0f} of 100" if market_usable
                    else ("No news of the job market now" if role else "Add your role on the Career page"),
                    f"The last job you checked: {fit_gap:.0f} of 100 short of a match" if available_fit is not None else "No job checked yet",
                ],
            },
            {
                "key": "financial",
                "label": "Money",
                "score": round(financial_score, 1),
                "level": _covered_level(financial_score, coverage["financial"]),
                "coverage": coverage["financial"],
                "trend": "not_tracked",
                "note": "From your loans, savings, family and the job market." if monthly_income else "From your savings, family and the job market. Loans are left out because your income is not known.",
                "drivers": [
                    f"Fixed costs (rent and EMIs) take {debt_burden:.1f}% of income" if monthly_income else "Income not set",
                    f"Savings, less card debt, cover {emergency_months:.1f} months" if runway_known else "Card debt not known" if liquid_known and baseline.get("unknown_cards") else "Savings not known",
                    f"{dependents} {'person depends' if dependents == 1 else 'people depend'} on you",
                ],
            },
            {
                "key": "health",
                "label": "Health",
                "score": round(health_score, 1),
                "level": _covered_level(health_score, coverage["health"]),
                "coverage": coverage["health"],
                "trend": _trend(health_values),
                "note": "From your own rating, your stress, sleep and work hours, and rising prices.",
                "drivers": [
                    f"You rated it {manual_illness:.0f} of 100" if latest else (old_snapshot_note or "You have not rated it"),
                    f"Stress you noted {avg_stress:.1f} of 10" if recent_behavior else "No mood entries yet",
                    f"Sleep {avg_sleep:.1f} hours" if logged_sleep else "No sleep hours recorded",
                ],
            },
            {
                "key": "relocation",
                "label": "Moving home",
                "score": round(relocation_score, 1),
                "level": _covered_level(relocation_score, coverage["relocation"]),
                "coverage": coverage["relocation"],
                "trend": _trend(relocation_values),
                "note": "From your own rating, rent, rising prices and the share market." if monthly_income else "From your own rating, rising prices and the share market.",
                "drivers": [
                    f"You rated it {manual_relocation:.0f} of 100" if latest else (old_snapshot_note or "You have not rated it"),
                    f"Fixed costs (rent and EMIs) take {debt_burden:.1f}% of income" if monthly_income else "Add your income to count rent and EMIs",
                    f"Prices rise {inflation:.1f}% a year" if inflation else "No price figures now",
                ],
            },
            {
                "key": "mobility",
                "label": "Vehicles",
                "score": round(mobility_risk, 1),
                "level": _covered_level(mobility_risk, coverage["mobility"]),
                "coverage": coverage["mobility"],
                "trend": "not_tracked",
                "note": "From the open problems, papers and condition on the Vehicles page.",
                "drivers": [
                    *([f"Serious problems: {mobility_summary.get('critical_faults', 0)}",
                       f"Expired papers: {mobility_summary.get('expired_documents', 0)}"] if vehicle_records else ["No vehicle records"]),
                    # Listed, not scored: a document not yet added to ALFRED is not proof it is missing (owner decision).
                    *([f"Papers still to add: {mobility_summary['missing_required_documents']}"]
                      if mobility_summary.get("managed_vehicle_count") and mobility_summary.get("missing_required_documents") else []),
                    f"Condition {condition_score} of 100" if condition_score else "Condition not recorded",
                ],
            },
        ]

        # Categories without enough data drive no actions, news searches or highest score.
        rated = [item for item in consolidated if item["coverage"]["status"] != "insufficient_data"]
        action_items = self._build_actions(rated, career_market, mobility, latest_job_analysis)
        related_news, extra_evidence = self._build_related_news(rated, career_market)
        evidence = _dedupe_evidence([*career_market["evidence"], *extra_evidence])

        top = max(rated, key=lambda item: item["score"]) if rated else None
        overall_average = round(mean(item["score"] for item in rated), 1) if rated else None
        evidence_freshness = freshness_snapshot(evidence)

        return {
            "history": history,
            "latest": latest,
            "outlook": {
                "layoff": round(career_score, 1),
                "illness": round(health_score, 1),
                "relocation": round(relocation_score, 1),
                "average": overall_average,
            },
            "summary": {
                "highest_label": top["label"] if top else "No data",
                "highest_score": top["score"] if top else None,
                "overall_average": overall_average,
                "news_count": len(related_news),
                "action_count": len(action_items),
                "rated_category_count": len(rated),
                "insufficient_category_count": len(consolidated) - len(rated),
            },
            "calibration": {
                "calibrated": False,
                "statement": "Scores are deterministic weighted heuristics over the listed inputs, not a calibrated prediction and not a diagnosis.",
            },
            "macro_context": macro,
            "consolidated_risks": consolidated,
            "related_news": related_news,
            "action_items": action_items,
            "module_signals": {
                "career_market_risk": round(career_market["risk_score"], 1),
                "job_fit_score": round(available_fit, 1) if available_fit is not None else None,
                "debt_burden_pct": round(debt_burden, 1) if monthly_income else None,
                "loan_dti": float(baseline.get("loan_dti", 0) or 0) if monthly_income else None,
                "emergency_months": round(emergency_months, 1) if runway_known else None,
                "average_stress": round(avg_stress, 1) if recent_behavior else None,
                "average_sleep": round(avg_sleep, 1) if logged_sleep else None,
                "mobility_document_compliance": document_compliance if vehicle_records or mobility_summary.get("managed_vehicle_count") else None,
                "mobility_condition_score": condition_score or None,
            },
            "financial_baseline": baseline,
            "insights": self._build_insights(rated, career_market if market_usable else {}, monthly_income,
                                             liquid_cash if liquid_known else None),
            "evidence": evidence,
            "evidence_freshness": evidence_freshness,
            "grounding": {
                "history": {
                    "tracked_snapshots": len(history),
                    "monthly_income": round(float(monthly_income or 0), 2),
                    "liquid_cash": round(liquid_cash, 2) if liquid_known else None,
                    "monthly_emi": round(float(monthly_emi or 0), 2),
                    "fixed_obligations": round(float(baseline.get("fixed_obligations", 0) or 0), 2),
                    "dependents": dependents,
                    "average_stress": round(avg_stress, 1) if recent_behavior else None,
                    "average_sleep": round(avg_sleep, 1) if logged_sleep else None,
                    "latest_manual_layoff": round(manual_layoff, 1) if latest else None,
                    "latest_manual_illness": round(manual_illness, 1) if latest else None,
                    "latest_manual_relocation": round(manual_relocation, 1) if latest else None,
                },
                "evidence": evidence,
                "freshness": evidence_freshness,
                "proof_contract": proof_contract_payload(
                    evidence_items=evidence,
                    freshness=evidence_freshness,
                    required_sources=["World Bank"],
                    advisory_surface="risk_outlook",
                ),
                "notes": [
                    "Your own records count most; news and the economy add a little.",
                    "A score is a simple sum, not a prediction and not medical advice. Anything you have not recorded adds nothing.",
                ],
            },
        }

    def _build_actions(self, consolidated: list[dict], career_market: dict, mobility: dict, latest_job_analysis) -> list[dict]:
        actions = []
        for item in sorted(consolidated, key=lambda value: value["score"], reverse=True):
            if item["key"] == "career" and item["score"] >= 55:
                actions.append(
                    {
                        "title": "Get ready to change jobs",
                        "priority": item["level"],
                        "note": "Update your CV and see which skills the jobs open now ask for.",
                    }
                )
            if item["key"] == "financial" and item["score"] >= 55:
                actions.append(
                    {
                        "title": "Save more for hard times",
                        "priority": item["level"],
                        "note": "Spend less on extras until your savings cover at least three months of rent and EMIs.",
                    }
                )
            if item["key"] == "health" and item["score"] >= 55:
                actions.append(
                    {
                        "title": "Rest more",
                        "priority": item["level"],
                        "note": "Protect your sleep and put off big decisions while stress is high.",
                    }
                )
            if item["key"] == "mobility" and item["score"] >= 35:
                pending = mobility.get("pending_tasks", [])
                if pending:
                    actions.append(
                        {
                            "title": "Look after your vehicle",
                            "priority": item["level"],
                            "note": pending[0]["note"],
                        }
                    )
        if latest_job_analysis and (latest_job_analysis.available_fit_score or 0) < 70:
            actions.append(
                {
                    "title": "Look at the last job again" if latest_job_analysis.available_fit_score is None else "Learn what that job asks for",
                    "priority": "guarded",
                    "note": ("ALFRED could not score it. Check your CV and the job description." if latest_job_analysis.available_fit_score is None else "The last job you checked matches less than 70 of 100."),
                }
            )
        return actions[:6]

    def _build_related_news(self, consolidated: list[dict], career_market: dict) -> tuple[list[dict], list[dict]]:
        news = []
        evidence = []
        for bucket, items in (("Layoff", career_market.get("layoff_news", [])), ("Hiring", career_market.get("job_market_news", []))):
            for item in items[:8]:
                news.append(
                    {
                        "bucket": bucket,
                        "title": item.get("title", ""),
                        "link": item.get("link", ""),
                        "published": item.get("published", ""),
                        "source": item.get("source", ""),
                    }
                )
        extra_categories = [
            item for item in sorted(consolidated, key=lambda value: value["score"], reverse=True)
            if item["key"] in RISK_NEWS_QUERIES and item["score"] >= 35
        ][:2]
        for item in extra_categories:
            result = verified_intelligence.google_news_search(RISK_NEWS_QUERIES[item["key"]])
            evidence.append(result.evidence)
            for article in result.payload.get("items", [])[:4]:
                news.append(
                    {
                        "bucket": item["label"],
                        "title": article.get("title", ""),
                        "link": article.get("link", ""),
                        "published": article.get("published", ""),
                        "source": article.get("source", ""),
                    }
                )

        deduped_news = []
        seen = set()
        for item in news:
            key = item.get("link", "") or f"{item.get('bucket', '')}:{item.get('title', '')}"
            if key in seen:
                continue
            seen.add(key)
            deduped_news.append(item)
        return deduped_news[:12], evidence

    def _build_insights(self, consolidated: list[dict], career_market: dict, monthly_income: float, liquid_cash: float | None) -> list[str]:
        insights = []
        top = max(consolidated, key=lambda item: item["score"]) if consolidated else None
        if top:
            insights.append(f"Your highest risk is {top['label'].lower()}, at {top['score']:.0f} of 100.")
        if monthly_income and liquid_cash is not None and liquid_cash < monthly_income * 2:
            insights.append("Your savings are less than two months of income.")
        insights.extend(career_market.get("insights", [])[:2])
        if not insights:
            insights.append("Nothing stands out right now.")
        return insights[:6]


risk_intelligence = RiskIntelligenceService()
