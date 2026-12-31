from __future__ import annotations

from collections import defaultdict

from apps.ml_engine.inference_adapters.artifacts import dump_artifact
from apps.ml_engine.inference_adapters.service_cost_predictor import (
    MODEL_PATH,
    ServiceCostPredictor,
    service_type_score,
    vehicle_type_score,
)
from apps.mobility.models import BikeServiceRecord
from .quality import baseline_shortfall, skipped
from .simple_models import fit_linear_regression, mean_absolute_percentage_error


def train_service_cost_model():
    records = list(
        BikeServiceRecord.objects.in_rupee_totals().select_related("bike_profile")  # FIN-15: learn rupee costs only
        .filter(user__ml_training_consent_granted=True, cost__gt=0)
        .order_by("bike_profile_id", "bike_name", "service_date", "id")
    )
    sample_count = len(records)
    if sample_count < 10:
        return skipped(
            "Need at least 10 paid service records before service-cost training is useful.",
            sample_count=sample_count,
        )

    rows = _feature_rows(records)
    if len(rows) < 10:
        return skipped(
            "Service-cost training could not build enough feature-complete records.",
            sample_count=len(rows),
        )

    feature_names = ServiceCostPredictor.FEATURE_NAMES
    rows.sort(key=lambda row: row["service_date"])  # tested on the latest quarter: a random split would train on later visits
    X = [[row[name] for name in feature_names] for row in rows]
    y = [row["target_cost"] for row in rows]

    held_back = max(1, round(len(rows) * 0.25))
    X_train, X_test, y_train, y_test = X[:-held_back], X[-held_back:], y[:-held_back], y[-held_back:]
    model = fit_linear_regression(X_train, y_train)

    predictions = model.predict(X_test)
    mape = float(mean_absolute_percentage_error(y_test, predictions)) if len(y_test) else 1.0
    average = sum(y_train) / len(y_train)
    shortfall = baseline_shortfall(mape, float(mean_absolute_percentage_error(y_test, [average] * len(y_test))))
    if shortfall:
        return skipped(shortfall, sample_count=len(rows))
    quality_score = round(max(0.0, min(100.0, 100.0 - (mape * 100.0))), 2)
    coverage_score = min(100.0, (len(rows) / 50.0) * 100.0)
    confidence_estimate = round(max(18.0, (quality_score * 0.65) + (coverage_score * 0.35)), 2)

    dump_artifact({"model": model, "feature_names": feature_names}, MODEL_PATH)

    return {
        "status": "ready",
        "sample_count": len(rows),
        "quality_score": quality_score,
        "confidence_estimate": confidence_estimate,
        "artifact_path": MODEL_PATH,
        "notes": f"Service-cost regressor trained on {len(rows)} service records with holdout MAPE {mape:.2f}.",
    }


def _feature_rows(records: list[BikeServiceRecord]) -> list[dict]:
    rows = []
    history_by_vehicle = defaultdict(list)

    for record in records:
        profile = getattr(record, "bike_profile", None)
        vehicle_key = profile.id if profile is not None else f"{record.vehicle_number or ''}:{record.bike_name or ''}"
        prior_costs = history_by_vehicle[vehicle_key]
        service_payload = ((record.parsed_payload or {}).get("service_payload") or {})
        parts_items = service_payload.get("parts_items") or []
        labour_items = service_payload.get("labour_items") or []
        line_item_count = int(
            service_payload.get("line_item_count")
            or len(parts_items) + len(labour_items)
            or 0
        )
        rows.append(
            {
                "vehicle_type_score": vehicle_type_score(getattr(profile, "vehicle_type", "")),
                "service_type_score": service_type_score(record.service_type),
                "odometer_band": round(float(record.odometer_km or 0) / 10000.0, 4),
                "engine_cc_band": round(float(getattr(profile, "engine_cc", 0) or 0) / 100.0, 4),
                "expected_mileage_band": round(float(getattr(profile, "expected_mileage_kmpl", 0) or 0) / 10.0, 4),
                "line_item_count": line_item_count,
                "parts_item_count": int(service_payload.get("parts_item_count") or len(parts_items)),
                "labour_item_count": int(service_payload.get("labour_item_count") or len(labour_items)),
                "recent_average_cost": round(sum(prior_costs[-3:]) / len(prior_costs[-3:]), 2) if prior_costs else 0.0,
                "target_cost": float(record.cost or 0),
                "service_date": record.service_date,
            }
        )
        prior_costs.append(float(record.cost or 0))
    return rows
