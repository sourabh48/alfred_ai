from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from math import log
from statistics import mean, pstdev

from django.db.models import Count, Max, Q
from django.utils import timezone

from alfred_ai.services.currency import counts_in_rupees, currency_fingerprint, money_text, rupee_amount
from alfred_ai.services.materialized_cache import materialize_payload
from apps.loans.diagnostics import public_allocation, reconciliation_message
from apps.expenses.models import BankAccount, Expense
from apps.expenses.services.cashflow_treatment import cashflow_rows, usual_months, variable_spend_rows
from apps.investments.money import investment_total_float
from apps.investments.models import Investment
from apps.loans.models import Loan, LoanForeclosureSnapshot, LoanPaymentHistory
from apps.loans.money import loan_money, loan_money_float
from apps.loans.services.home_question import home_moved_on, home_question
from apps.loans.services.payment_history_access import fetch_payment_history_rows
from apps.ml_engine.behavior.anomaly_detector import anomaly_detector
from apps.ml_engine.behavior.behavior_signature import GAP_UP_TO, STEADY_UP_TO, behavior_signature
from apps.ml_engine.behavior.insight_generator import insight_generator
from apps.ml_engine.behavior.personalizer import personalizer
from apps.mobility.models import BikeProfile, BikeServiceRecord, TripLog
from .balance_roll_forward import owed_on_accounts
from .financial_relationships import build_financial_relationships
from .transaction_intelligence import _normalize_account_number


# Groceries are essential, not "spending you could cut" (same set as transaction_intelligence).
DISCRETIONARY_CATEGORIES = {
    "food",
    "shopping",
    "travel",
    "subscription",
    "entertainment",
}
RECURRING_CATEGORIES = {"loan", "utilities", "subscription", "rent", "bills", "credit_card"}
MONEY_QUANT = Decimal("0.01")
PERCENT_QUANT = Decimal("0.01")
SCHEDULE_ESTIMATE_LABEL = "Estimated from schedule (assumes on-time EMIs)"
CLOSED_LOAN_STATUSES = {"foreclosed", "closed", "prepaid"}

BASELINE_FORMULAS = {
    "monthly_income": "Normalized reliable monthly income from salary credits, reported income, career salary, or observed credit inflow fallback.",
    "annual_income": "The income confirmed per year, otherwise monthly_income * 12",
    "recurring_emi_burden": "Sum of confirmed active loan EMIs that still report an outstanding balance.",
    "rent_burden": "User-reported monthly rent or housing obligation.",
    "fixed_obligations": "rent_burden + recurring_emi_burden",
    "disposable_cash_flow": "monthly_income - fixed_obligations",
    "observed_average_monthly_variable_spend": "Average living spend across the latest three completed months with records (the running month only when there is no completed one), excluding housing already reserved in fixed obligations.",
    "savings_capacity": "monthly_income - fixed_obligations - observed_average_monthly_variable_spend",
    "liquid_cash": "Positive active non-credit bank balances.",
    "essential_monthly_outflow": "fixed_obligations + observed_average_monthly_variable_spend",
    "liquid_runway_months": "(liquid_cash - known card debt and overdrafts) / essential_monthly_outflow; not known while a card's balance is not known",
    "total_assets": "Cash, investments, and recognized asset positions.",
    "total_liabilities": "Open loan, pending foreclosure, credit, and recognized liability positions.",
    "net_worth": "total_assets - total_liabilities",
    "pending_foreclosure_balance": "Foreclosure-pending balances kept in liabilities until closure proof is accepted.",
    "debt_burden_ratio": "Obligation ratio: fixed_obligations / monthly_income * 100 (rent included).",
    "loan_dti": "Loan debt-to-income: recurring_emi_burden / monthly_income * 100 (EMIs only, as on the loans page).",
}


def build_financial_intelligence(user) -> dict:
    revision = _financial_revision(user)
    return materialize_payload(
        namespace="financial-intelligence",
        user_id=user.id,
        revision=revision,
        ttl_seconds=45,
        builder=lambda: _build_financial_intelligence_uncached(user),
    )


def build_canonical_financial_baseline(user, *, treated=None) -> dict:
    revision = _financial_revision(user)
    return materialize_payload(
        namespace="financial-baseline-display-v1",
        user_id=user.id,
        revision=revision,
        ttl_seconds=45,
        builder=lambda: _build_canonical_financial_baseline_uncached(user, expenses=[row[0] for row in treated] if treated is not None else None, treated=treated),
    )


def resolve_canonical_financial_baseline(user, *, fresh=False, expenses=None, reference_date=None, treated=None) -> dict:
    """treated: the cashflow_rows of all the person's rupee transactions up to today, when the caller has them already."""
    # Explicit dated inputs must never reuse or overwrite the ordinary cached baseline.
    payload = (_build_canonical_financial_baseline_uncached(user, expenses=expenses, reference_date=reference_date, treated=treated)
               if fresh or expenses is not None or reference_date is not None else build_canonical_financial_baseline(user, treated=treated))
    return {key: value for key, value in payload.items() if key != "_materialized"}


def _build_financial_intelligence_uncached(user) -> dict:
    today = timezone.localdate()
    # An entry dated ahead has not happened yet: it is listed on Spending and counts from its day.
    expenses = list(Expense.objects.filter(user=user, transaction_date__lte=today).in_rupee_totals().order_by("transaction_date", "id"))
    loans = list(Loan.objects.filter(user=user).in_rupee_totals().order_by("-start_date", "-id"))
    payment_rows = fetch_payment_history_rows(user=user) if loans else []

    intelligence = _empty_intelligence()
    reference_date = max([item.transaction_date for item in expenses], default=today)
    treated = cashflow_rows(expenses)
    monthly_buckets = _build_monthly_buckets(treated)
    balance_sheet = _build_balance_sheet(user=user, loans=loans, payment_rows=payment_rows)
    intelligence["balance_sheet"] = balance_sheet
    intelligence["baseline"] = _build_canonical_financial_baseline_uncached(
        user,
        expenses=expenses,
        loans=loans,
        payment_rows=payment_rows,
        balance_sheet=balance_sheet,
        monthly_buckets=monthly_buckets,
        treated=treated,
        reference_date=reference_date,
        income_as_of=today,
    )
    financial_relationships, transaction_relationships = build_financial_relationships(user=user, expenses=expenses, loans=loans)
    intelligence["financial_relationships"] = financial_relationships
    if not expenses and not loans:
        if balance_sheet["total_assets"] or balance_sheet["total_liabilities"] or balance_sheet["vehicle_positions"]:
            intelligence["summary"]["risk_level"] = "Limited data"
            intelligence["summary"]["liquidity_score"] = 55.0 if balance_sheet["total_assets"] else 0.0
            intelligence["behavior"]["ai_insights"] = [
                "ALFRED has balance-sheet data, but it still needs transaction history to learn spending patterns."
            ]
            intelligence["behavior"]["strategy"] = "Import a statement to combine cash-flow behavior with the balance-sheet view."
        other_rows = _serialize_loans(list(Loan.objects.filter(user=user).in_other_currencies()), today)
        intelligence["loan_portfolio"].update(other_currency_loans=other_rows, other_currencies=_other_currency_loan_groups(other_rows))
        return _numeric_currency_payload(intelligence)

    current_key = (reference_date.year, reference_date.month)
    previous_date = _shift_month(reference_date, -1)
    previous_key = (previous_date.year, previous_date.month)
    current_bucket = monthly_buckets.get(current_key, _empty_month_bucket())
    previous_bucket = monthly_buckets.get(previous_key, _empty_month_bucket())

    debit_expenses = [(item, amount) for item, treatment, amount in treated if treatment.counts_cashflow_outflow and amount > 0]
    income_entries = [item for item, treatment, _ in treated if treatment.counts_income]
    debt_entries = [item for item, treatment, _ in treated if treatment.counts_debt_service]

    income_total = sum(item.amount for item in income_entries)
    debit_total = sum(amount for _, amount in debit_expenses)
    loan_total = sum(amount for _, treatment, amount in treated if treatment.bucket == "loan")
    investment_total = sum(amount for _, treatment, amount in treated if treatment.bucket == "investment")
    discretionary_total = sum(amount for item, amount in debit_expenses if item.category in DISCRETIONARY_CATEGORIES)
    # Money put into investments is saved, not spent.
    savings_rate = float((income_total - debit_total + investment_total) / income_total) if income_total else 0.0
    loan_ratio = float(loan_total / debit_total) if debit_total else 0.0
    debt_service_ratio = float(sum(amount for _, treatment, amount in treated if treatment.counts_debt_service) / income_total) if income_total else 0.0
    discretionary_ratio = float(discretionary_total / debit_total) if debit_total else 0.0

    category_distribution = _build_category_distribution(debit_expenses)
    lifestyle = _build_lifestyle_profile(category_distribution, float(debit_total), discretionary_ratio)
    recurring_commitments = _build_recurring_commitments(debit_expenses)
    spike_days = _build_spike_days(debit_expenses)
    recent_transactions = _serialize_recent_transactions(expenses, transaction_relationships)
    manual_loans = _serialize_loans(loans, today)
    debt_trend = _build_debt_trend(monthly_buckets)
    # Scores compare whole months: the first days of a new month would look like a swing in spending (audit 2026-12-28).
    all_months = sorted(monthly_buckets.items())
    whole_months = [item for item in all_months if item[0] < (today.year, today.month)] or all_months
    monthly_outflows = [float(bucket["outflow"]) for _, bucket in whole_months]
    monthly_stress = [
        _build_monthly_stress_score(
            bucket["expense"],
            bucket["loan"] + bucket["credit_card_payment"],
            bucket["other"] + bucket["investment"],
            bucket["income"],
        )
        for _, bucket in whole_months
    ]
    avg_monthly_outflow = mean(monthly_outflows) if monthly_outflows else 0.0
    volatility_ratio = _safe_ratio(_series_std(monthly_outflows), max(avg_monthly_outflow, 1))
    signature = behavior_signature.generate_signature(monthly_outflows, monthly_stress)
    signature_readability = _humanize_behavior_signature(signature)
    expense_spike, spike_amount = anomaly_detector.detect_expense_spike(monthly_outflows)
    burnout_spike = anomaly_detector.detect_burnout_spike(monthly_stress)
    ai_insights = insight_generator.generate_insights(
        signature,
        {"expense_spike": expense_spike, "spike_amount": spike_amount},
    )

    stability_score = _clamp(100 - volatility_ratio * 100)
    discipline_score = _clamp(70 + (savings_rate * 80) - (discretionary_ratio * 65) - (debt_service_ratio * 50))
    liquidity_score = _clamp(55 + (savings_rate * 120) - (loan_ratio * 55))
    stress_score = _clamp(
        (loan_ratio * 42)
        + (debt_service_ratio * 35)
        + (volatility_ratio * 28)
        + (_safe_ratio(len(spike_days), max(len(monthly_buckets), 1)) * 18)
        + (max(0.0, (0.12 - savings_rate) * 110) if income_total else 0.0)  # no income on record is unknown, not "saves nothing"
    )
    health_score = _clamp((stability_score + discipline_score + liquidity_score + (100 - stress_score)) / 4)
    risk_level = _risk_level(stress_score)
    personality = _behavior_personality(savings_rate, loan_ratio, discretionary_ratio, stability_score)
    strategy = personalizer.suggest_savings_strategy(signature) if len(monthly_outflows) > 2 else ""  # one or two months show no pattern
    tone = personalizer.personalize_ai_tone(min(10, signature["stress_avg"]))
    if burnout_spike:
        ai_insights.append("Stress signals have accelerated. Slow down new obligations and protect liquidity.")

    top_recurring = recurring_commitments[0]["merchant"] if recurring_commitments else "No recurring pattern yet"

    intelligence.update(
        {
            "summary": {
                "reference_month": reference_date.strftime("%B %Y"),
                "history_income": round(income_total, 2),
                "history_outflow": round(debit_total, 2),
                "history_review_required": round(sum(bucket["review_required"] for bucket in monthly_buckets.values()), 2),
                "current_month_income": round(current_bucket["income"], 2),
                "current_month_expense": round(current_bucket["expense"], 2),
                "current_month_loans": round(current_bucket["loan"], 2),
                "current_month_other": round(current_bucket["other"], 2),
                "current_month_credit_card_payments": round(current_bucket["credit_card_payment"], 2),
                "current_month_investments": round(current_bucket["investment"], 2),
                "current_month_review_required": round(current_bucket["review_required"], 2),
                "current_month_transfer_in": round(current_bucket["transfer_in"], 2),
                "current_month_transfer_out": round(current_bucket["transfer_out"], 2),
                "current_month_bank_credit": round(current_bucket["bank_credit"], 2),
                "current_month_bank_debit": round(current_bucket["bank_debit"], 2),
                "current_month_outflow": round(current_bucket["outflow"], 2),
                "current_month_net": round(current_bucket["income"] - current_bucket["outflow"], 2),
                "monthly_expense_delta": round(current_bucket["expense"] - previous_bucket["expense"], 2),
                "financial_health_score": round(health_score, 1),
                "stability_score": round(stability_score, 1),
                "discipline_score": round(discipline_score, 1),
                "liquidity_score": round(liquidity_score, 1),
                "stress_score": round(stress_score, 1),
                "financial_stress_score": round(stress_score, 1),
                "risk_level": risk_level,
                "savings_rate": round(savings_rate * 100, 1),
                "observed_savings_rate": round(savings_rate * 100, 1),
                "loan_ratio": round(loan_ratio * 100, 1),
                "debt_service_ratio": round(debt_service_ratio * 100, 1),
                "discretionary_ratio": round(discretionary_ratio * 100, 1),
                "lifestyle_diversity_score": lifestyle["diversity_score"],
                "lifestyle_risk_level": lifestyle["risk_level"],
                "transactions": len(expenses),
            },
            "charts": {
                "monthly_labels": [f"{_month_name(year, month)} {year}" for year, month in sorted(monthly_buckets.keys())],
                "monthly_expense_values": [round(bucket["expense"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_loan_values": [round(bucket["loan"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_other_values": [round(bucket["other"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_income_values": [round(bucket["income"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_outflow_values": [round(bucket["outflow"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_bank_debit_values": [round(bucket["bank_debit"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_bank_credit_values": [round(bucket["bank_credit"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_transfer_in_values": [round(bucket["transfer_in"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_transfer_out_values": [round(bucket["transfer_out"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_credit_card_payment_values": [round(bucket["credit_card_payment"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_investment_values": [round(bucket["investment"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "monthly_review_required_values": [round(bucket["review_required"], 2) for _, bucket in sorted(monthly_buckets.items())],
                "category_labels": [item["label"] for item in category_distribution],
                "category_values": [item["amount"] for item in category_distribution],
                **_category_shares(category_distribution, debit_total),
                "trends": month_trends(monthly_buckets, today),
                "debt_labels": debt_trend["labels"],
                "debt_values": debt_trend["values"],
            },
            "behavior": {
                "personality": personality,
                "coach_tone": tone,
                "signature": signature,
                "signature_readability": signature_readability,
                "strategy": strategy,
                "ai_insights": ai_insights,
                "pattern_flags": _build_pattern_flags(
                    savings_rate=savings_rate if income_total else None,  # no income on record is not the same as saving nothing
                    loan_ratio=loan_ratio,
                    discretionary_ratio=discretionary_ratio,
                    spike_days=spike_days,
                ),
                "stress_drivers": _build_stress_drivers(loan_ratio, debt_service_ratio, discretionary_ratio, spike_days),
                "minute_details": _build_minute_details(
                    debit_expenses=debit_expenses,
                    income_entries=income_entries,
                ),
            },
            "loan_portfolio": _build_loan_portfolio(loans, debt_entries, current_bucket, payment_rows=payment_rows,
                                                    other_currency_loans=Loan.objects.filter(user=user).in_other_currencies()),
            "balance_sheet": balance_sheet,
            "financial_relationships": financial_relationships,
            "lifestyle": lifestyle,
            "recent_transactions": recent_transactions,
            "recurring_commitments": recurring_commitments,
            "spike_days": spike_days,
        }
    )

    return _numeric_currency_payload(intelligence)


def _financial_revision(user) -> str:
    from apps.career.models import CareerProfile, CareerResume

    expense_meta = Expense.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_date=Max("transaction_date"))
    loan_meta = Loan.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
    payment_meta = LoanPaymentHistory.objects.filter(loan__user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        max_date=Max("payment_date"),
        max_created=Max("created_at"),
        # Accepting or rejecting a match changes no date or id, only these counts.
        matched=Count("id", filter=Q(match_status="matched")),
        review=Count("id", filter=Q(match_status="review")),
    )
    account_meta = BankAccount.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_sync=Max("last_synced_at"))
    investment_meta = Investment.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"))
    foreclosure_meta = LoanForeclosureSnapshot.objects.filter(loan__user=user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
    vehicle_meta = BikeProfile.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
    service_meta = BikeServiceRecord.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_date=Max("service_date"))
    trip_meta = TripLog.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_date=Max("log_date"))
    career_profile_meta = CareerProfile.objects.filter(user=user).aggregate(count=Count("id"), max_last_salary=Max("last_salary"), salary_currency=Max("salary_currency"))
    career_resume_meta = CareerResume.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
    return "|".join(
        str(value or "")
        for value in [
            "expense-bank-money-v2-safe-loan-diagnostics-take-home",  # 2026-11-20: CTC becomes estimated take-home
            user.monthly_income, user.monthly_income_basis, user.variable_income, user.rent_or_emi, user.city,
            user.take_home_monthly, user.annual_bonus,
            user.income_currency, user.variable_income_currency, user.rent_currency,
            expense_meta["count"], expense_meta["max_id"], expense_meta["max_date"],
            loan_meta["count"], loan_meta["max_id"], loan_meta["max_updated"],
            payment_meta["count"], payment_meta["max_id"], payment_meta["max_date"], payment_meta["max_created"],
            payment_meta["matched"], payment_meta["review"],
            account_meta["count"], account_meta["max_id"], account_meta["max_sync"],
            investment_meta["count"], investment_meta["max_id"],
            foreclosure_meta["count"], foreclosure_meta["max_id"], foreclosure_meta["max_updated"],
            vehicle_meta["count"], vehicle_meta["max_id"], vehicle_meta["max_updated"],
            service_meta["count"], service_meta["max_id"], service_meta["max_date"],
            trip_meta["count"], trip_meta["max_id"], trip_meta["max_date"],
            career_profile_meta["count"], career_profile_meta["max_last_salary"], career_profile_meta["salary_currency"],
            currency_fingerprint(Expense.objects.filter(user=user), BankAccount.objects.filter(user=user), Investment.objects.filter(user=user),
                                 BikeProfile.objects.filter(user=user), BikeServiceRecord.objects.filter(user=user), TripLog.objects.filter(user=user),
                                 fields=("currency", "value_currency", "income_support_currency")),
            career_resume_meta["count"], career_resume_meta["max_id"], career_resume_meta["max_updated"],
        ]
    )


def _empty_intelligence() -> dict:
    return {
        "summary": {
            "reference_month": timezone.localdate().strftime("%B %Y"),
            "history_income": 0.0,
            "history_outflow": 0.0,
            "history_review_required": 0.0,
            "current_month_income": 0.0,
            "current_month_expense": 0.0,
            "current_month_loans": 0.0,
            "current_month_other": 0.0,
            "current_month_net": 0.0,
            "monthly_expense_delta": 0.0,
            "financial_health_score": 0.0,
            "stability_score": 0.0,
            "discipline_score": 0.0,
            "liquidity_score": 0.0,
            "stress_score": 0.0,
            "financial_stress_score": 0.0,
            "risk_level": "No data",
            "savings_rate": 0.0,
            "observed_savings_rate": 0.0,
            "loan_ratio": 0.0,
            "debt_service_ratio": 0.0,
            "discretionary_ratio": 0.0,
            "lifestyle_diversity_score": 0.0,
            "lifestyle_risk_level": "No data",
            "transactions": 0,
        },
        "charts": {
            "monthly_labels": [],
            "monthly_expense_values": [],
            "monthly_loan_values": [],
            "monthly_other_values": [],
            "monthly_income_values": [],
            "category_labels": [],
            "category_values": [],
            "debt_labels": [],
            "debt_values": [],
        },
        "behavior": {
            "personality": "Awaiting history",
            "coach_tone": "energetic",
            "signature": {"avg_expense": 0.0, "expense_volatility": 0.0, "stress_avg": 0.0, "spike_factor": 0.0},
            "signature_readability": {
                "volatility": {
                    "label": "No pattern yet",
                    "summary": "ALFRED needs more months of spending before it can describe how steady your outflow is.",
                },
                "spike_factor": {
                    "label": "No pattern yet",
                    "summary": "ALFRED needs more months of spending before it can explain how sharply your spend jumps.",
                },
            },
            "strategy": "Import bank statements or add expenses so ALFRED can build your profile.",
            "ai_insights": ["ALFRED needs transaction history before it can learn your patterns."],
            "pattern_flags": [],
            "stress_drivers": [],
            "minute_details": [],
        },
        "loan_portfolio": {
            "active_loans": 0,
            "manual_total_outstanding": 0.0,
            "manual_total_emi": 0.0,
            "manual_interest_remaining": 0.0,
            "pending_foreclosure_balance": 0.0,
            "pending_foreclosure_excluded_balance": 0.0,
            "payment_component_totals": {
                "principal_paid": 0.0,
                "interest_paid": 0.0,
                "charges_paid": 0.0,
                "penalties_paid": 0.0,
                "tax_paid": 0.0,
            },
            "foreclosure_pending_count": 0,
            "reconciled_foreclosures": 0,
            "foreclosure_watchlist": [],
            "detected_repayment_total": 0.0,
            "current_month_repayment": 0.0,
            "projected_payoff_months": 0,
            "manual_loans": [],
            "other_currency_loans": [],
            "other_currencies": [],
            "home_ownership_summary": {
                "positions": 0,
                "financed_asset_value_total": 0.0,
                "property_acquisition_cost_total": 0.0,
                "down_payment_total": 0.0,
                "other_upfront_payments_total": 0.0,
                "upfront_cash_invested_total": 0.0,
                "equity_built_total": 0.0,
                "principal_paid_recorded_total": 0.0,
                "interest_and_cost_paid_recorded_total": 0.0,
            },
            "home_ownership_positions": [],
            "detected_repayments": [],
        },
        "balance_sheet": {
            "total_assets": 0.0,
            "total_liabilities": 0.0,
            "net_worth": 0.0,
            "asset_liability_ratio": 0.0,
            "pending_foreclosure_balance": 0.0,
            "pending_foreclosure_excluded_balance": 0.0,
            "home_loan_asset_proxy_total": 0.0,
            "home_loan_upfront_cash_total": 0.0,
            "assets": [],
            "liabilities": [],
            "home_ownership_positions": [],
            "vehicle_positions": [],
            "summary": "Add account balances, investments, loans, or vehicle profiles to build the balance-sheet view.",
        },
        "baseline": _empty_canonical_financial_baseline(),
        "financial_relationships": {
            "summary": {
                "tracked_events": 0,
                "self_transfers": 0,
                "loan_disbursements": 0,
                "loan_repayments": 0,
                "loan_part_payments": 0,
                "loan_closure_payments": 0,
            },
            "events": [],
        },
        "lifestyle": {
            "diversity_score": 0.0,
            "concentration_ratio": 0.0,
            "dominant_categories": [],
            "risk_level": "No data",
            "summary": "Lifestyle diversification will appear once Alfred has enough spending history.",
        },
        "recent_transactions": [],
        "recurring_commitments": [],
        "spike_days": [],
    }


def _decimal_amount(value) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _decimal_average(values) -> Decimal:
    items = [_decimal_amount(value) for value in values]
    if not items:
        return Decimal("0")
    return (sum(items, Decimal("0")) / Decimal(len(items))).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def _money_float(value) -> float:
    return float(_decimal_amount(value).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP))


def _numeric_currency_payload(value):
    """Django JSON embeds Decimal as strings; retain the numeric finance API."""
    if isinstance(value, Decimal):
        return _money_float(value)
    if isinstance(value, dict):
        return {key: _numeric_currency_payload(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_numeric_currency_payload(item) for item in value]
    return value


def _percent_float(value) -> float:
    return float(_decimal_amount(value).quantize(PERCENT_QUANT, rounding=ROUND_HALF_UP))


def _baseline_metric_state(status: str, source: str, formula_key: str, *, inputs: list[str] | None = None, note: str = "") -> dict:
    return {
        "status": status,
        "source": source,
        "formula": BASELINE_FORMULAS.get(formula_key, ""),
        "inputs": inputs or [],
        "note": note,
    }


def _current_income_credits_amount(treated, as_of: date) -> Decimal:
    """Recorded income stands in for salary only if it recurs and has not stopped."""
    from apps.career.services.income_intelligence import SALARY_EVIDENCE_MAX_AGE, is_never_pay
    earliest = as_of - SALARY_EVIDENCE_MAX_AGE
    months = defaultdict(lambda: Decimal("0"))
    for item, treatment, _ in treated:
        if earliest <= item.transaction_date <= as_of and treatment.counts_income and not is_never_pay(item):
            months[(item.transaction_date.year, item.transaction_date.month)] += _decimal_amount(item.amount)
    return _decimal_average(months.values()) if len(months) >= 2 else Decimal("0")


def _income_metric_status(income_source: str) -> str:
    if income_source == "salary_credits":
        return "observed"
    if income_source in {"reported_annual_ctc", "reported_monthly_income"}:
        return "user-reported"
    if income_source == "observed_credit_inflow":
        return "observed"
    return "unavailable"


def _empty_canonical_financial_baseline() -> dict:
    metric_states = {
        key: _baseline_metric_state(
            "unavailable",
            "not_evidenced",
            key,
            note="No reliable source is available yet.",
        )
        for key in BASELINE_FORMULAS
    }
    return {
        "reference_month": timezone.localdate().strftime("%B %Y"),
        "sample_months": 0,
        "monthly_income": 0.0,
        "annual_income": 0.0,
        "income_source": "not_evidenced",
        "income_basis_needs_confirmation": False,
        "income_conflict": None,
        "confirmed_annual_income": 0.0,
        "income_source_summary": "ALFRED needs salary credits, a reported income baseline, or other credit history before it can set a monthly income baseline.",
        "supplemental_variable_income": 0.0,
        "observed_average_monthly_inflow": 0.0,
        "observed_average_monthly_variable_spend": 0.0,
        "observed_average_monthly_total_outflow": 0.0,
        "current_month_variable_spend": 0.0,
        "current_month_total_outflow": 0.0,
        "recurring_emi_burden": 0.0,
        "rent_burden": 0.0,
        "fixed_obligations": 0.0,
        "debt_burden_ratio": 0.0,
        "loan_dti": 0.0,
        "disposable_cash_flow": 0.0,
        "savings_capacity": 0.0,
        "savings_rate": 0.0,
        "baseline_savings_rate": 0.0,
        "savings_capacity_rate": 0.0,
        "liquid_cash": 0.0,
        "essential_monthly_outflow": 0.0,
        "liquid_runway_months": 0.0,
        "card_debt": 0.0,
        "unknown_cards": [],
        "pending_foreclosure_balance": 0.0,
        "total_assets": 0.0,
        "total_liabilities": 0.0,
        "net_worth": 0.0,
        "asset_liability_ratio": 0.0,
        "baseline_formulas": BASELINE_FORMULAS,
        "metric_states": metric_states,
        "metric_provenance": metric_states,
    }


def _build_canonical_financial_baseline_uncached(
    user,
    *,
    expenses: list[Expense] | None = None,
    loans: list[Loan] | None = None,
    payment_rows: list[dict] | None = None,
    balance_sheet: dict | None = None,
    monthly_buckets: dict[tuple[int, int], dict] | None = None,
    treated: list[tuple] | None = None,
    reference_date: date | None = None,
    income_as_of: date | None = None,
) -> dict:
    from apps.career.models import CareerProfile, CareerResume
    from apps.career.services import build_employment_income_signals

    today = timezone.localdate()
    expenses = list(expenses) if expenses is not None else list(
        Expense.objects.filter(user=user, transaction_date__lte=today).in_rupee_totals().order_by("transaction_date", "id"))
    loans = list(loans) if loans is not None else list(Loan.objects.filter(user=user).in_rupee_totals().order_by("-start_date", "-id"))
    payment_rows = list(payment_rows or [])
    if loans and not payment_rows:
        payment_rows = fetch_payment_history_rows(user=user)

    # Whether income evidence is current depends on the real date unless a historical date was asked for.
    income_as_of = income_as_of or reference_date or today
    resolved_reference_date = reference_date or max([item.transaction_date for item in expenses], default=today)
    treated = treated if treated is not None else cashflow_rows(expenses)
    monthly_buckets = monthly_buckets or _build_monthly_buckets(treated)
    # Averages use completed months: the month still running would count a few days as a whole month (audit 2026-12-22).
    # With no completed month yet, the running month is all there is, and is marked partial.
    recent_month_keys, only_running_month = usual_months(expenses, income_as_of)
    recent_buckets = [monthly_buckets[key] for key in recent_month_keys]
    current_key = (resolved_reference_date.year, resolved_reference_date.month)
    current_bucket = monthly_buckets.get(current_key, _empty_month_bucket())

    income_month_keys = sorted(monthly_buckets)[-3:] if only_running_month or not recent_month_keys else recent_month_keys  # a salary is known without spending
    observed_average_monthly_inflow_amount = _decimal_average(monthly_buckets[key]["income"] for key in income_month_keys)
    current_income_credits_amount = _current_income_credits_amount(treated, income_as_of)
    variable_by_month, card_bills_by_month = defaultdict(lambda: Decimal("0")), defaultdict(lambda: Decimal("0"))
    card_bills = {row.pk for row, treatment, _ in treated if treatment.bucket == "credit_card_payment"}
    housing = getattr(user, "rupee_rent_or_emi", 0)
    for expense, amount in variable_spend_rows(expenses, monthly_housing=housing, unlisted_card_bills=True, card_emis=card_loan_emis(loans, today), treated=treated):
        variable_by_month[(expense.transaction_date.year, expense.transaction_date.month)] += amount
        if expense.pk in card_bills:
            card_bills_by_month[(expense.transaction_date.year, expense.transaction_date.month)] += amount
    observed_average_monthly_variable_spend_amount = _decimal_average(
        variable_by_month[key] for key in recent_month_keys
    )
    observed_average_monthly_total_outflow_amount = _decimal_average(
        _decimal_amount(bucket["outflow"]) for bucket in recent_buckets
    )
    # What was bought so far this month, as Budgets shows it: paying a card bill is not buying.
    this_month = [row for row in treated if (row[0].transaction_date.year, row[0].transaction_date.month) == current_key]
    current_month_variable_spend_amount = sum((amount for _, amount in variable_spend_rows(None, monthly_housing=housing, treated=this_month)), Decimal("0"))
    current_month_total_outflow_amount = _decimal_amount(current_bucket["outflow"])

    profile = CareerProfile.objects.filter(user=user).first()
    latest_resume = CareerResume.objects.filter(user=user).order_by("-updated_at", "-id").first()
    income_signals = build_employment_income_signals(user=user, latest_resume=latest_resume, profile=profile, today=income_as_of)

    reported_income = income_signals.get("reported_income", {}) or {}
    salary_signal = income_signals.get("salary_credit_signal") or {}
    monthly_income_amount = _decimal_amount(income_signals.get("monthly_cash_income", 0) or 0)
    income_source = "not_evidenced"
    income_source_summary = income_signals.get("source_summary") or ""
    income_unconfirmed = reported_income.get("mode") == "unconfirmed"
    if salary_signal and not income_signals.get("income_conflict"):
        income_source = "salary_credits"
    elif income_unconfirmed:
        income_source = "reported_income_unconfirmed"
    elif _decimal_amount(reported_income.get("value", 0) or 0) > 0:
        income_source = "reported_annual_ctc" if reported_income.get("mode") == "annual_ctc" else "reported_monthly_income"
    elif current_income_credits_amount > 0:
        monthly_income_amount = current_income_credits_amount
        income_source = "observed_credit_inflow"
        income_source_summary = "Monthly income falls back to the recent average of observed credit inflows because a cleaner salary signal is not evidenced yet."

    monthly_income_amount = monthly_income_amount.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    annual_income_amount = (monthly_income_amount * Decimal("12")).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    # Tax needs the income the owner confirmed: credits are take-home, and an unconfirmed figure may be per year.
    confirmed_annual_income_amount = _decimal_amount(user.confirmed_annual_income).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    if reported_income.get("mode") == "annual_ctc":
        # An income confirmed per year stands, neither rounded through a month nor replaced by take-home credits.
        annual_income_amount = _decimal_amount(reported_income.get("value", 0)).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    supplemental_variable_income_amount = _decimal_amount(income_signals.get("variable_income", 0) or 0).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    rent_burden_amount = _decimal_amount(getattr(user, "rupee_rent_or_emi", 0) or 0).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)

    recurring_emi_burden_amount = Decimal("0")
    for loan in loans:
        balance = _loan_reporting_balance(loan, today=today)
        if _loan_counts_toward_recurring_emi(loan, balance):
            recurring_emi_burden_amount += _decimal_amount(loan.emi or 0)
    recurring_emi_burden_amount = recurring_emi_burden_amount.quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    fixed_obligations_amount = (rent_burden_amount + recurring_emi_burden_amount).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    disposable_cash_flow_amount = (monthly_income_amount - fixed_obligations_amount).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    savings_capacity_amount = (
        monthly_income_amount - fixed_obligations_amount - observed_average_monthly_variable_spend_amount
    ).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    savings_rate_amount = (
        (savings_capacity_amount / monthly_income_amount * Decimal("100")).quantize(PERCENT_QUANT, rounding=ROUND_HALF_UP)
        if monthly_income_amount > 0
        else Decimal("0")
    )
    debt_burden_ratio_amount = (
        (fixed_obligations_amount / monthly_income_amount * Decimal("100")).quantize(PERCENT_QUANT, rounding=ROUND_HALF_UP)
        if monthly_income_amount > 0
        else Decimal("0")
    )
    loan_dti_amount = (
        (recurring_emi_burden_amount / monthly_income_amount * Decimal("100")).quantize(PERCENT_QUANT, rounding=ROUND_HALF_UP)
        if monthly_income_amount > 0
        else Decimal("0")
    )

    accounts = list(BankAccount.objects.filter(user=user, is_active=True).in_rupee_totals())
    liquid_cash_amount = sum(
        (
            max(_decimal_amount(account.current_balance or 0), Decimal("0"))
            for account in accounts
            if account.is_cash_account
        ),
        Decimal("0"),
    ).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    essential_monthly_outflow_amount = (fixed_obligations_amount + observed_average_monthly_variable_spend_amount).quantize(
        MONEY_QUANT,
        rounding=ROUND_HALF_UP,
    )
    owing_cards, overdrawn_amount, unknown_cards = owed_on_accounts(accounts)
    card_debt_amount = (sum((abs(_decimal_amount(account.current_balance)) for account in owing_cards), Decimal("0")) + overdrawn_amount).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    liquid_runway_months_amount = (
        (max(liquid_cash_amount - card_debt_amount, Decimal("0")) / essential_monthly_outflow_amount).quantize(PERCENT_QUANT, rounding=ROUND_HALF_UP)
        if essential_monthly_outflow_amount > 0
        else Decimal("0")
    )

    resolved_balance_sheet = balance_sheet or _build_balance_sheet(user=user, loans=loans, payment_rows=payment_rows)
    pending_foreclosure_balance_amount = _decimal_amount(
        resolved_balance_sheet.get("pending_foreclosure_balance", resolved_balance_sheet.get("pending_foreclosure_excluded_balance", 0)) or 0
    ).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    total_assets_amount = _decimal_amount(resolved_balance_sheet.get("total_assets", 0) or 0).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    total_liabilities_amount = _decimal_amount(resolved_balance_sheet.get("total_liabilities", 0) or 0).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    net_worth_amount = (total_assets_amount - total_liabilities_amount).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)
    asset_liability_ratio_amount = (
        (total_assets_amount / total_liabilities_amount).quantize(PERCENT_QUANT, rounding=ROUND_HALF_UP)
        if total_liabilities_amount > 0
        else Decimal("0")
    )
    income_status = _income_metric_status(income_source)
    observed_status = "partial" if only_running_month else "observed" if recent_buckets else "unavailable"
    usual_status = "partial" if only_running_month else "derived"  # what is worked out from that spending is no better known
    balance_status = "derived" if total_assets_amount or total_liabilities_amount else "unavailable"
    # Liquid cash is known only from a non-credit account whose balance was entered; otherwise its 0 is not a measurement.
    liquid_known = any(account.is_cash_account and account.current_balance is not None for account in accounts)
    liquid_status = "observed" if liquid_known else "unavailable"
    metric_states = {
        "monthly_income": _baseline_metric_state(
            income_status,
            income_source,
            "monthly_income",
            inputs=["salary_credits", "reported_income", "observed_credit_inflow"],
            note=income_source_summary,
        ),
        "annual_income": _baseline_metric_state(
            "derived" if monthly_income_amount > 0 else "unavailable",
            "canonical_monthly_income",
            "annual_income",
            inputs=["monthly_income"],
        ),
        "recurring_emi_burden": _baseline_metric_state(
            "derived",
            "active_loans",
            "recurring_emi_burden",
            inputs=["loan.emi", "loan.status", "loan.remaining_balance"],
        ),
        "rent_burden": _baseline_metric_state(
            "user-reported" if rent_burden_amount > 0 else "unavailable",
            "user.rent_or_emi",
            "rent_burden",
            inputs=["user.rent_or_emi"],
        ),
        "fixed_obligations": _baseline_metric_state(
            "derived",
            "canonical_baseline",
            "fixed_obligations",
            inputs=["rent_burden", "recurring_emi_burden"],
        ),
        "disposable_cash_flow": _baseline_metric_state(
            "derived" if monthly_income_amount > 0 else "unavailable",
            "canonical_baseline",
            "disposable_cash_flow",
            inputs=["monthly_income", "fixed_obligations"],
        ),
        "observed_average_monthly_variable_spend": _baseline_metric_state(
            observed_status,
            "recent_transaction_history",
            "observed_average_monthly_variable_spend",
            inputs=["expense.direct_debit", "expense.uncategorized_cashflow_debit"],
            note="Transfers, investments, debt payments, and debits awaiting review are separate. A card bill counts only for purchases not on record. Rent up to the declared monthly housing amount is already reserved in fixed obligations; excess rent remains in living spend.",
        ),
        "savings_capacity": _baseline_metric_state(
            usual_status if monthly_income_amount > 0 and recent_buckets else "unavailable",
            "canonical_baseline",
            "savings_capacity",
            inputs=["monthly_income", "fixed_obligations", "observed_average_monthly_variable_spend"],
            note="Unavailable when income or observed spend history is missing; numeric zero is kept for backward-compatible clients.",
        ),
        "liquid_cash": _baseline_metric_state(
            liquid_status,
            "active_bank_accounts",
            "liquid_cash",
            inputs=["bank_account.current_balance", "bank_account.account_type"],
        ),
        "essential_monthly_outflow": _baseline_metric_state(
            usual_status if essential_monthly_outflow_amount > 0 else "unavailable",
            "canonical_baseline",
            "essential_monthly_outflow",
            inputs=["fixed_obligations", "observed_average_monthly_variable_spend"],
        ),
        "liquid_runway_months": _baseline_metric_state(
            usual_status if essential_monthly_outflow_amount > 0 and liquid_known and not unknown_cards else "unavailable",
            "canonical_baseline",
            "liquid_runway_months",
            inputs=["liquid_cash", "bank_account.current_balance (cards and overdrafts)", "essential_monthly_outflow"],
        ),
        "pending_foreclosure_balance": _baseline_metric_state(
            "derived" if pending_foreclosure_balance_amount > 0 else "unavailable",
            "loan_balance_sheet",
            "pending_foreclosure_balance",
            inputs=["loan.status", "loan.remaining_balance"],
        ),
        "total_assets": _baseline_metric_state(
            balance_status,
            "balance_sheet",
            "total_assets",
            inputs=["bank_accounts", "investments", "recognized_asset_positions"],
        ),
        "total_liabilities": _baseline_metric_state(
            balance_status,
            "balance_sheet",
            "total_liabilities",
            inputs=["active_loans", "pending_foreclosures", "credit_balances", "recognized_liability_positions"],
        ),
        "net_worth": _baseline_metric_state(
            "derived" if total_assets_amount or total_liabilities_amount else "unavailable",
            "balance_sheet",
            "net_worth",
            inputs=["total_assets", "total_liabilities"],
        ),
        "debt_burden_ratio": _baseline_metric_state(
            "derived" if monthly_income_amount > 0 else "unavailable",
            "canonical_baseline",
            "debt_burden_ratio",
            inputs=["fixed_obligations", "monthly_income"],
        ),
        "loan_dti": _baseline_metric_state(
            "derived" if monthly_income_amount > 0 else "unavailable",
            "canonical_baseline",
            "loan_dti",
            inputs=["recurring_emi_burden", "monthly_income"],
        ),
    }
    return {
        "reference_month": resolved_reference_date.strftime("%B %Y"),
        "decimal_amounts": {
            "monthly_income": format(monthly_income_amount, '.2f'),
            "liquid_cash": format(liquid_cash_amount, '.2f'),
            "card_debt": format(card_debt_amount, '.2f'),
            "recurring_emi_burden": format(recurring_emi_burden_amount, '.2f'),
            "essential_monthly_outflow": format(essential_monthly_outflow_amount, '.2f'),
            "card_bills_in_essentials": format(_decimal_average(card_bills_by_month[key] for key in recent_month_keys), '.2f'),
            "total_assets": format(total_assets_amount, '.2f'),
            "total_liabilities": format(total_liabilities_amount, '.2f'),
            "net_worth": format(net_worth_amount, '.2f'),
        },
        "sample_months": len(recent_buckets),
        "monthly_income": _money_float(monthly_income_amount),
        "annual_income": _money_float(annual_income_amount),
        "income_source": income_source,
        "income_basis_needs_confirmation": income_unconfirmed,
        "income_conflict": income_signals.get("income_conflict"),
        "confirmed_annual_income": float(confirmed_annual_income_amount),
        "income_source_summary": income_source_summary or _empty_canonical_financial_baseline()["income_source_summary"],
        "supplemental_variable_income": _money_float(supplemental_variable_income_amount),
        "observed_average_monthly_inflow": _money_float(observed_average_monthly_inflow_amount),
        "observed_average_monthly_variable_spend": _money_float(observed_average_monthly_variable_spend_amount),
        "observed_average_monthly_total_outflow": _money_float(observed_average_monthly_total_outflow_amount),
        "current_month_variable_spend": _money_float(current_month_variable_spend_amount),
        "current_month_total_outflow": _money_float(current_month_total_outflow_amount),
        "recurring_emi_burden": _money_float(recurring_emi_burden_amount),
        "rent_burden": _money_float(rent_burden_amount),
        "fixed_obligations": _money_float(fixed_obligations_amount),
        "debt_burden_ratio": _percent_float(debt_burden_ratio_amount),
        "loan_dti": _percent_float(loan_dti_amount),
        "disposable_cash_flow": _money_float(disposable_cash_flow_amount),
        "savings_capacity": _money_float(savings_capacity_amount),
        "savings_rate": _percent_float(savings_rate_amount),
        "baseline_savings_rate": _percent_float(savings_rate_amount),
        "savings_capacity_rate": _percent_float(savings_rate_amount),
        "liquid_cash": _money_float(liquid_cash_amount),
        "essential_monthly_outflow": _money_float(essential_monthly_outflow_amount),
        "liquid_runway_months": _percent_float(liquid_runway_months_amount),
        "card_debt": _money_float(card_debt_amount),
        "unknown_cards": [account.display_name for account in unknown_cards],
        "pending_foreclosure_balance": _money_float(pending_foreclosure_balance_amount),
        "total_assets": _money_float(total_assets_amount),
        "total_liabilities": _money_float(total_liabilities_amount),
        "net_worth": _money_float(net_worth_amount),
        "asset_liability_ratio": _percent_float(asset_liability_ratio_amount),
        "baseline_formulas": BASELINE_FORMULAS,
        "metric_states": metric_states,
        "metric_provenance": metric_states,
    }


def _build_monthly_buckets(treated: list[tuple]) -> dict[tuple[int, int], dict]:
    buckets: dict[tuple[int, int], dict] = defaultdict(_empty_month_bucket)

    for item, treatment, amount in treated:
        key = (item.transaction_date.year, item.transaction_date.month)
        bucket = buckets[key]
        if item.direction == "credit":
            bucket["bank_credit"] += _decimal_amount(item.amount)
        elif item.direction == "debit":
            bucket["bank_debit"] += _decimal_amount(item.amount)

        if treatment.bucket == "income":
            bucket["income"] += amount
        elif treatment.bucket == "transfer_in":
            bucket["transfer_in"] += amount
        elif treatment.bucket == "other_credit":
            bucket["other_credit"] += amount
        elif treatment.bucket == "expense":
            bucket["expense"] += amount
        elif treatment.bucket == "loan":
            bucket["loan"] += amount
        elif treatment.bucket == "credit_card_payment":
            bucket["credit_card_payment"] += amount
        elif treatment.bucket == "investment":
            bucket["investment"] += amount
        elif treatment.bucket == "transfer_out":
            bucket["transfer_out"] += amount
        elif treatment.bucket == "review_required":
            bucket["review_required"] += amount
        else:
            bucket["other"] += amount
        if treatment.counts_cashflow_outflow:
            bucket["outflow"] += amount
        bucket["count"] += 1

    return buckets


def _empty_month_bucket() -> dict:
    return {key: Decimal("0") if isinstance(value, float) else value for key, value in {
        "income": 0.0,
        "transfer_in": 0.0,
        "other_credit": 0.0,
        "bank_credit": 0.0,
        "expense": 0.0,
        "loan": 0.0,
        "credit_card_payment": 0.0,
        "investment": 0.0,
        "transfer_out": 0.0,
        "other": 0.0,
        "review_required": 0.0,
        "bank_debit": 0.0,
        "outflow": 0.0,
        "count": 0,
    }.items()}


def _build_category_distribution(expenses: list[tuple]) -> list[dict]:
    totals: Counter[str] = Counter()
    labels = dict(Expense.CATEGORY_CHOICES)

    for item, amount in expenses:
        totals[item.category] += amount

    return [
        {"key": key, "label": labels.get(key, key.replace("_", " ").title()), "amount": _money_float(amount)}
        for key, amount in totals.most_common(6)
    ]


def _category_shares(distribution: list[dict], total) -> dict:
    """Each listed category's share of all debits, and what the categories past the listed ones add up to."""
    total = _decimal_amount(total)
    rest = total - sum((_decimal_amount(item["amount"]) for item in distribution), Decimal("0"))
    share = lambda amount: _percent_float(_decimal_amount(amount) * 100 / total) if total else 0.0
    return {"category_total": _money_float(total), "category_rest": _money_float(max(rest, Decimal("0"))),
            "category_shares": [share(item["amount"]) for item in distribution], "category_rest_share": share(max(rest, Decimal("0")))}


def month_trends(monthly_buckets: dict[tuple[int, int], dict], today: date, months: int = 12) -> dict:
    """The last complete months for small trend lines. The running month is left out, so a half-finished month never
    reads as a fall, and a change is given only between two neighbouring months that both have records."""
    done = [(key, bucket) for key, bucket in sorted(monthly_buckets.items()) if key < (today.year, today.month)][-months:]
    trends = {"labels": [f"{_month_name(*key)} {key[0]}" for key, _ in done]}
    pair = done[-2:] if len(done) > 1 and _shift_month(date(*done[-1][0], 1), -1).timetuple()[:2] == done[-2][0] else None
    for name in ("income", "expense", "loan", "outflow"):
        change = None
        if pair and pair[0][1][name] > 0:
            before, after = _decimal_amount(pair[0][1][name]), _decimal_amount(pair[1][1][name])
            change = {"percent": _percent_float((after - before) * 100 / before), "month": trends["labels"][-1], "against": trends["labels"][-2]}
        trends[name] = {"values": [_money_float(bucket[name]) for _, bucket in done], "change": change}
    return trends


def _build_recurring_commitments(expenses: list[tuple]) -> list[dict]:
    grouped: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"count": 0, "total": Decimal("0"), "months": set(), "category": "other", "merchant": "Unspecified"}
    )
    labels = dict(Expense.CATEGORY_CHOICES)

    for item, amount in expenses:
        merchant = _normalized_merchant(item.merchant or item.raw_description or item.description)
        key = (merchant, item.category)
        grouped[key]["count"] += 1
        grouped[key]["total"] += amount
        grouped[key]["months"].add((item.transaction_date.year, item.transaction_date.month))
        grouped[key]["category"] = item.category
        grouped[key]["merchant"] = item.merchant or merchant.title()

    commitments = []
    for (_, _), value in grouped.items():
        recurring = len(value["months"]) >= 2 or (value["count"] >= 2 and value["category"] in RECURRING_CATEGORIES)
        if not recurring:
            continue

        commitments.append(
            {
                "merchant": value["merchant"],
                "category": labels.get(value["category"], value["category"].title()),
                "average_amount": _money_float(value["total"] / value["count"]),
                "count": value["count"],
                "cadence": "Recurring",
            }
        )

    commitments.sort(key=lambda item: (-item["average_amount"], -item["count"]))
    return commitments[:5]


def _build_spike_days(expenses: list[tuple]) -> list[dict]:
    daily_totals = defaultdict(lambda: Decimal("0"))
    daily_merchants: dict[date, list[str]] = defaultdict(list)

    for item, amount in expenses:
        daily_totals[item.transaction_date] += amount
        if item.merchant:
            daily_merchants[item.transaction_date].append(item.merchant)

    if len(daily_totals) < 3 or len(set(daily_totals.values())) == 1:  # equal days: none stands out (audit 2026-12-28)
        return []

    totals = [float(value) for value in daily_totals.values()]
    threshold = mean(totals) + (_series_std(totals) * 1.35)
    spikes = [
        {
            "date": day.isoformat(),
            "amount": round(amount, 2),
            "driver": ", ".join(daily_merchants[day][:2]) if daily_merchants[day] else "Multiple transactions",
        }
        for day, amount in daily_totals.items()
        if amount >= threshold
    ]
    spikes.sort(key=lambda item: item["amount"], reverse=True)
    return spikes[:5]


def _serialize_recent_transactions(expenses: list[Expense], transaction_relationships: dict[int, list[dict]] | None = None) -> list[dict]:
    category_labels = dict(Expense.CATEGORY_CHOICES)
    classification_labels = dict(Expense.CLASSIFICATION_CHOICES)
    transaction_relationships = transaction_relationships or {}

    recent = sorted(expenses, key=lambda item: (item.transaction_date, item.id), reverse=True)[:8]
    return [
        {
            "date": item.transaction_date.isoformat(),
            "merchant": item.merchant or "Unspecified",
            "classification": item.classification,
            "classification_label": classification_labels.get(item.classification, item.classification.title()),
            "category": item.category,
            "category_label": category_labels.get(item.category, item.category.title()),
            "direction": item.direction,
            "amount": round(item.amount, 2),
            "description": item.description or item.raw_description,
            "relationship_types": [relationship.get("relation_type", "") for relationship in transaction_relationships.get(item.id, [])],
            "linked_relationships": transaction_relationships.get(item.id, []),
        }
        for item in recent
    ]


def _other_currency_loan_groups(rows: list[dict]) -> list[dict]:
    """Per-currency subtotals for loans outside the rupee totals; never converted or added to them (FIN-15)."""
    groups = {}
    for item in rows:
        group = groups.setdefault(item["currency"], {"currency": item["currency"], "loans": 0, "outstanding": Decimal("0"), "monthly_emi": Decimal("0")})
        group["loans"] += 1
        if item["counts_toward_liabilities"]:
            group["outstanding"] += _decimal_amount(item["estimated_balance"])
        if item["counts_toward_recurring_emi"]:
            group["monthly_emi"] += _decimal_amount(item["emi"])
    return [dict(group, outstanding=_money_float(group["outstanding"]), monthly_emi=_money_float(group["monthly_emi"]))
            for _, group in sorted(groups.items())]


def _build_loan_portfolio(loans: list[Loan], debt_entries: list[Expense], current_bucket: dict, *, payment_rows: list[dict] | None = None,
                          other_currency_loans=()) -> dict:
    manual_loans = _serialize_loans(loans, timezone.localdate())
    other_currency_rows = _serialize_loans(list(other_currency_loans), timezone.localdate())
    active_manual_loans = [item for item in manual_loans if item["counts_toward_recurring_emi"]]
    liability_manual_loans = [item for item in manual_loans if item["counts_toward_liabilities"]]
    pending_manual_loans = [item for item in liability_manual_loans if item["status"] == "foreclosure_pending"]
    total_outstanding = sum(item["estimated_balance"] for item in liability_manual_loans)
    total_emi = sum(item["emi"] for item in active_manual_loans)
    never_repaid = any(item["months_remaining"] is None for item in active_manual_loans)
    interest_remaining = None if never_repaid else round(sum(item["interest_remaining"] for item in active_manual_loans), 2)
    pending_foreclosure_balance = round(sum(item["estimated_balance"] for item in pending_manual_loans), 2)
    current_month_repayment = current_bucket["loan"]
    payment_rows = list(payment_rows or [])
    payment_user = loans[0].user if loans else (debt_entries[0].user if debt_entries else None)
    if payment_user and not payment_rows:
        payment_rows = fetch_payment_history_rows(user=payment_user, include_loan_fields=True)
    expense_reference_ids = {entry.id for entry in debt_entries if entry.id}
    linked_payment_rows = [item for item in payment_rows if item.get("expense_reference_id") in expense_reference_ids]
    linked_payments = {
        item.get("expense_reference_id"): item
        for item in linked_payment_rows
        if item.get("expense_reference_id")
    }
    if payment_user and expense_reference_ids:
        # The list below names each payment's loan, and shows matches waiting for review (kept out of the totals
        # above) with Accept and Reject; a matched row wins over a review row for the same payment.
        rows = fetch_payment_history_rows(user=payment_user, expense_reference_ids=expense_reference_ids,
                                          include_loan_fields=True, include_review=True)
        for item in sorted(rows, key=lambda row: row.get("match_status") == "matched"):
            linked_payments[item.get("expense_reference_id")] = item
    home_ownership_positions, home_ownership_summary = _build_home_ownership_positions(loans=loans, payment_rows=payment_rows)
    payment_component_totals = {
        "principal_paid": _money_float(sum((loan_money(item.get("principal_paid") or item.get("principal_component")) for item in linked_payment_rows), Decimal("0"))),
        "interest_paid": _money_float(sum((loan_money(item.get("interest_paid") or item.get("interest_component")) for item in linked_payment_rows), Decimal("0"))),
        "charges_paid": _money_float(sum((loan_money(item.get("charges_paid")) for item in linked_payment_rows), Decimal("0"))),
        "penalties_paid": _money_float(sum((loan_money(item.get("penalties_paid")) for item in linked_payment_rows), Decimal("0"))),
        "tax_paid": _money_float(sum((loan_money(item.get("tax_paid")) for item in linked_payment_rows), Decimal("0"))),
    }
    detected_repayments = [
        {
            "date": item.transaction_date.isoformat(),
            "merchant": item.merchant or "Detected repayment",
            "amount": round(item.amount, 2),
            "description": item.description or item.raw_description,
            "category": dict(Expense.CATEGORY_CHOICES).get(item.category, item.category.title()),
            "linked_loan": linked_payments[item.id].get("loan__lender", "") if item.id in linked_payments else "",
            "match_status": linked_payments[item.id].get("match_status", "") if item.id in linked_payments else "",
            "payment_id": linked_payments[item.id].get("id") if item.id in linked_payments else None,
            "principal_paid": loan_money_float(linked_payments[item.id].get("principal_paid") or linked_payments[item.id].get("principal_component")) if item.id in linked_payments else 0.0,
            "interest_paid": loan_money_float(linked_payments[item.id].get("interest_paid") or linked_payments[item.id].get("interest_component")) if item.id in linked_payments else 0.0,
            "charges_paid": loan_money_float(linked_payments[item.id].get("charges_paid")) if item.id in linked_payments else 0.0,
            "penalties_paid": loan_money_float(linked_payments[item.id].get("penalties_paid")) if item.id in linked_payments else 0.0,
            "tax_paid": loan_money_float(linked_payments[item.id].get("tax_paid")) if item.id in linked_payments else 0.0,
        }
        for item in sorted(debt_entries, key=lambda value: (value.transaction_date, value.id), reverse=True)[:8]
    ]

    projected_months = None if never_repaid else max([loan["months_remaining"] for loan in active_manual_loans], default=0)
    snapshots = list(
        LoanForeclosureSnapshot.objects.select_related("loan")
        .filter(loan__in=[loan.id for loan in loans])
        .order_by("-updated_at", "-id")
    )
    foreclosure_watchlist = [
        {
            "loan_id": item.loan_id,
            "lender": item.loan.lender,
            "document_type": item.get_document_type_display(),
            "status": item.get_reconciliation_status_display(),
            "effective_closure_date": item.effective_closure_date.isoformat() if item.effective_closure_date else "",
            "amount_payable": loan_money_float(item.total_amount_payable),
            "matched_payment_total": loan_money_float(item.matched_payment_total),
            "settlement_allocation": public_allocation((item.audit_payload or {}).get("settlement_allocation")),
            "notes": reconciliation_message(item.reconciliation_status),
        }
        for item in snapshots[:6]
    ]

    return {
        "active_loans": len(active_manual_loans),
        "unconfirmed_loan_count": sum(1 for item in manual_loans if item["verification_status"] != "confirmed"),
        "manual_total_outstanding": round(total_outstanding, 2),
        "manual_total_emi": round(total_emi, 2),
        "manual_interest_remaining": interest_remaining,
        "pending_foreclosure_balance": pending_foreclosure_balance,
        "pending_foreclosure_excluded_balance": pending_foreclosure_balance,
        "payment_component_totals": payment_component_totals,
        "foreclosure_pending_count": sum(1 for item in manual_loans if item["status"] == "foreclosure_pending"),
        "reconciled_foreclosures": sum(1 for item in snapshots if item.reconciliation_status == "full_match"),
        "foreclosure_watchlist": foreclosure_watchlist,
        "detected_repayment_total": round(sum(item.amount for item in debt_entries), 2),
        "current_month_repayment": round(current_month_repayment, 2),
        "projected_payoff_months": projected_months,
        "manual_loans": manual_loans,
        "other_currency_loans": other_currency_rows,
        "other_currencies": _other_currency_loan_groups(other_currency_rows),
        "home_ownership_summary": home_ownership_summary,
        "home_ownership_positions": home_ownership_positions,
        "detected_repayments": detected_repayments,
    }


def _serialize_loans(loans: list[Loan], today: date) -> list[dict]:
    result = []

    for loan in loans:
        months_elapsed = max(0, _months_between(loan.start_date, today))
        estimated_balance = _loan_reporting_balance(loan, today=today, months_elapsed=months_elapsed)
        months_to_close, interest_remaining = _forecast_payoff_months(
            balance=estimated_balance,
            annual_rate=loan.interest_rate,
            emi=loan.emi,
        )
        home_purchase_price = loan.resolved_home_purchase_price
        home_down_payment = loan.resolved_home_down_payment
        home_other_upfront_payments = loan.resolved_home_other_upfront_payments
        home_upfront_cash_invested = loan.resolved_home_upfront_cash_invested
        home_property_acquisition_cost = loan.resolved_home_property_acquisition_cost
        months_remaining = months_to_close
        projected_end_date = None if months_remaining is None else _shift_month(loan.start_date, months_elapsed + months_remaining)  # the last EMI, on the EMI day
        result.append(
            {
                "id": loan.id,
                "loan_type": loan.loan_type,
                "loan_type_label": loan.get_loan_type_display(),
                "lender": loan.lender,
                "loan_account_number": loan.loan_account_number,
                "currency": loan.currency,
                "principal": _money_float(loan.principal),
                "interest_rate": round(loan.interest_rate, 2),
                "emi": _money_float(loan.emi),
                "tenure_months": loan.tenure_months,
                "start_date": loan.start_date.isoformat(),
                "remaining_balance": _money_float(loan.remaining_balance) if loan.remaining_balance is not None else None,
                "home_purchase_price": home_purchase_price,
                "home_down_payment": home_down_payment,
                "home_other_upfront_payments": home_other_upfront_payments,
                "home_upfront_cash_invested": home_upfront_cash_invested,
                "home_property_acquisition_cost": home_property_acquisition_cost,
                "estimated_balance": round(estimated_balance, 2),
                "balance_basis": _loan_balance_basis(loan),
                "balance_label": SCHEDULE_ESTIMATE_LABEL if _loan_balance_basis(loan) == "estimated_from_schedule" else None,
                "status": loan.status,
                "nearly_paid": loan.nearly_paid,  # the loans table reads these rows, not the loan API
                "verification_status": loan.verification_status,
                "verification_label": loan.get_verification_status_display(),
                "verification_source": loan.verification_source,
                "verified_at": loan.verified_at.isoformat() if loan.verified_at else None,
                "closure_reason": loan.closure_reason,
                "home_check": loan.home_check,
                "home_question": home_question(loan, loans),
                "consolidation_group": loan.consolidation_group,
                "consolidated_into_id": loan.consolidated_into_id,
                "months_elapsed": months_elapsed,
                "months_remaining": months_remaining,
                "interest_remaining": None if interest_remaining is None else round(interest_remaining, 2),
                "projected_end_date": projected_end_date and projected_end_date.isoformat(),
                "recommended_prepayment": _money_float(min(max(_decimal_amount(loan.emi) * 2, 0), _decimal_amount(estimated_balance) * Decimal("0.1"))),
                "notes": loan.notes,
                # FIN2-002: contract terms as recorded; null or blank is not recorded.
                "apr": float(loan.apr) if loan.apr is not None else None,
                "rate_type": loan.rate_type,
                "processing_fee": _money_float(loan.processing_fee) if loan.processing_fee is not None else None,
                "insurance_charges": _money_float(loan.insurance_charges) if loan.insurance_charges is not None else None,
                "prepayment_restrictions": loan.prepayment_restrictions,
                "lock_in_months": loan.lock_in_months,
                "terms_source": loan.terms_source,
                "transferred_balance": _money_float(loan.transferred_balance) if loan.transferred_balance is not None else None,
                "top_up_amount": _money_float(loan.top_up_amount) if loan.top_up_amount is not None else None,
                "is_active": loan.is_active and estimated_balance > 0,
                "counts_toward_liabilities": _loan_counts_toward_liabilities(loan, estimated_balance),
                "counts_toward_recurring_emi": _loan_counts_toward_recurring_emi(loan, estimated_balance),
            }
        )

    return result


def _build_debt_trend(monthly_buckets: dict[tuple[int, int], dict]) -> dict:
    keys = sorted(monthly_buckets.keys())
    return {
        "labels": [f"{_month_name(year, month)} {year}" for year, month in keys],
        "values": [round(monthly_buckets[key]["loan"], 2) for key in keys],
    }


def _build_balance_sheet(*, user, loans: list[Loan], payment_rows: list[dict] | None = None) -> dict:
    accounts = list(BankAccount.objects.filter(user=user, is_active=True).in_rupee_totals())
    investments = list(Investment.objects.filter(user=user).in_rupee_totals())
    other_currency_positions = Investment.objects.filter(user=user).count() - len(investments)
    other_currency_loans = Loan.objects.filter(user=user).count() - Loan.objects.filter(user=user).in_rupee_totals().count()
    other_currency_accounts = BankAccount.objects.filter(user=user, is_active=True).in_other_currencies().count()
    vehicle_profiles = list(BikeProfile.objects.filter(user=user))
    vehicle_services = list(BikeServiceRecord.objects.filter(user=user).select_related("bike_profile"))
    trip_logs = list(TripLog.objects.filter(user=user).select_related("travel_plan", "travel_plan__vehicle_profile"))
    payment_rows = list(payment_rows or [])
    if loans and not payment_rows:
        payment_rows = fetch_payment_history_rows(user=user)

    cash_balances = [_decimal_amount(account.current_balance or 0) for account in accounts if account.is_cash_account]
    liquid_cash = _money_float(sum((max(value, Decimal("0")) for value in cash_balances), Decimal("0")))
    # An overdraft is money owed, not zero cash.
    overdrawn_liability = _money_float(sum(
        (-_decimal_amount(account.current_balance or 0) for account in accounts
         if account.account_type != "credit" and _decimal_amount(account.current_balance or 0) < 0),
        Decimal("0"),
    ))
    credit_liability = _money_float(sum(abs(account.current_balance or 0) for account in accounts if account.account_type == "credit"))
    investment_row_total = sum((_decimal_amount(item.current_value or 0) for item in investments), Decimal("0"))
    # An investment-type bank account counts only when no investment record already carries the same account number.
    covered_numbers = {_normalize_account_number(item.account_number) for item in investments} - {""}
    uncovered_accounts = [
        account for account in accounts
        if account.account_type == "investment" and _normalize_account_number(account.account_number) not in covered_numbers
        and _decimal_amount(account.current_balance or 0) > 0
    ]
    account_investment_total = sum((_decimal_amount(account.current_balance) for account in uncovered_accounts), Decimal("0"))
    investment_assets = investment_total_float(investment_row_total + account_investment_total)
    investment_sources = [{"source": "investment_records", "label": "Investment records", "count": len(investments),
                           "amount": investment_total_float(investment_row_total)}]
    if uncovered_accounts:
        investment_sources.append({"source": "investment_accounts", "label": "Investment-type bank account balances",
                                   "count": len(uncovered_accounts), "amount": _money_float(account_investment_total)})
    home_ownership_positions, home_ownership_summary = _build_home_ownership_positions(loans=loans, payment_rows=payment_rows)
    home_loan_asset_proxy_total = round(home_ownership_summary["property_acquisition_cost_total"], 2)
    home_loan_upfront_cash_total = round(home_ownership_summary["upfront_cash_invested_total"], 2)
    liability_loans = []
    pending_foreclosure_balance = 0.0
    open_loan_liability = 0.0
    estimated_loan_liability = Decimal("0")
    today = timezone.localdate()
    for loan in loans:
        balance = _loan_reporting_balance(loan, today=today)
        if not _loan_counts_toward_liabilities(loan, balance):
            continue
        liability_loans.append((loan, balance))
        if _loan_balance_basis(loan) == "estimated_from_schedule":
            estimated_loan_liability += _decimal_amount(balance)
        if loan.status == "foreclosure_pending":
            pending_foreclosure_balance += balance
        else:
            open_loan_liability += balance

    open_loan_liability = round(open_loan_liability, 2)
    pending_foreclosure_balance = round(pending_foreclosure_balance, 2)
    loan_liability = round(open_loan_liability + pending_foreclosure_balance, 2)

    vehicle_positions = _build_vehicle_positions(vehicle_profiles, vehicle_services, trip_logs)
    vehicle_assets = round(sum(item["recognized_value"] for item in vehicle_positions), 2)

    assets = [
        {"label": "Cash and bank balances", "amount": liquid_cash},
        {"label": "Investments", "amount": investment_assets, "sources": investment_sources,
         "note": ("Includes balances of investment-type bank accounts with no matching investment record"
                  if uncovered_accounts else "From investment records")},
    ]
    if home_loan_asset_proxy_total:
        assets.append({"label": "Your home (what it cost)", "amount": home_loan_asset_proxy_total})
    if vehicle_assets:
        assets.append({"label": "Vehicles (estimated current market value)", "amount": vehicle_assets})

    liabilities = []
    estimated_loan_liability_float = _money_float(estimated_loan_liability)
    if open_loan_liability:
        row = {"label": "Loans still to pay", "amount": open_loan_liability}
        if estimated_loan_liability:
            row["note"] = f"INR {estimated_loan_liability_float:,.2f} of loan balances is {SCHEDULE_ESTIMATE_LABEL[0].lower()}{SCHEDULE_ESTIMATE_LABEL[1:]}"
        liabilities.append(row)
    if pending_foreclosure_balance:
        liabilities.append({"label": "Loans being closed", "amount": pending_foreclosure_balance})
    if credit_liability:
        liabilities.append({"label": "Credit card balances", "amount": credit_liability})
    if overdrawn_liability:
        liabilities.append({"label": "Overdrawn accounts", "amount": overdrawn_liability})

    total_assets = _money_float(sum(_decimal_amount(item["amount"]) for item in assets))
    total_liabilities = _money_float(sum(_decimal_amount(item["amount"]) for item in liabilities))
    net_worth = _money_float(_decimal_amount(total_assets) - _decimal_amount(total_liabilities))
    ratio = round((total_assets / total_liabilities), 2) if total_liabilities else 0.0
    if total_assets or total_liabilities:
        summary = f"Tracked assets total INR {total_assets:,.0f} and liabilities total INR {total_liabilities:,.0f}."
        if pending_foreclosure_balance:
            summary = (
                f"{summary} Pending foreclosure balances of INR {pending_foreclosure_balance:,.0f} "
                "remain in liabilities until a full closure-payment match is confirmed."
            )
        if home_loan_asset_proxy_total:
            summary = (
                f"{summary} Home-property acquisition cost of INR {home_loan_asset_proxy_total:,.0f} is shown as a conservative proxy, "
                f"including tracked upfront cash of INR {home_loan_upfront_cash_total:,.0f}. "
                "This still excludes appreciation and sale value unless you track them separately."
            )
    else:
        summary = "Add account balances, investments, loans, or vehicle profiles to build the balance-sheet view."
    if other_currency_positions:
        summary = (f"{summary} {other_currency_positions} investment position(s) recorded in another currency "
                   "are not included; there is no currency conversion.")
    if other_currency_loans:
        summary = (f"{summary} {other_currency_loans} loan(s) recorded in another currency "
                   "are not included; there is no currency conversion.")
    if other_currency_accounts:
        summary = (f"{summary} {other_currency_accounts} bank account(s) recorded in another currency "
                   "are not included; there is no currency conversion.")

    return {
        "total_assets": total_assets,
        "total_liabilities": total_liabilities,
        "net_worth": net_worth,
        "asset_liability_ratio": ratio,
        "pending_foreclosure_balance": pending_foreclosure_balance,
        "pending_foreclosure_excluded_balance": pending_foreclosure_balance,
        "home_loan_asset_proxy_total": home_loan_asset_proxy_total,
        "home_loan_upfront_cash_total": home_loan_upfront_cash_total,
        # Observed and schedule-estimated loan balances are kept apart; they add up to loan liabilities.
        "loan_liability_recorded": _money_float(_decimal_amount(loan_liability) - estimated_loan_liability),
        "loan_liability_estimated": estimated_loan_liability_float,
        "assets": assets,
        "liabilities": liabilities,
        "home_ownership_positions": home_ownership_positions,
        "vehicle_positions": vehicle_positions,
        "excluded_other_currency_investments": other_currency_positions,
        "excluded_other_currency_loans": other_currency_loans,
        "excluded_other_currency_accounts": other_currency_accounts,
        "summary": summary,
    }


def _loan_balance_basis(loan: Loan) -> str:
    """Where a loan's reported balance comes from; only "recorded" is an observed amount."""
    if loan.status in CLOSED_LOAN_STATUSES:
        return "closed"
    return "recorded" if loan.remaining_balance is not None else "estimated_from_schedule"


def _loan_reporting_balance(loan: Loan, *, today: date, months_elapsed: int | None = None) -> float:
    if loan.status in CLOSED_LOAN_STATUSES:
        return 0.0
    if loan.remaining_balance is not None:
        return round(max(float(loan.remaining_balance or 0), 0), 2)
    elapsed = months_elapsed if months_elapsed is not None else max(0, _months_between(loan.start_date, today))
    return round(
        _amortized_balance(
            principal=loan.principal,
            annual_rate=loan.interest_rate,
            emi=loan.emi,
            months_elapsed=elapsed,
            tenure_months=loan.tenure_months,
        ),
        2,
    )


def _loan_counts_toward_liabilities(loan: Loan, estimated_balance: float) -> bool:
    return loan.is_confirmed and loan.status not in {"foreclosed", "closed", "prepaid"} and round(float(estimated_balance or 0), 2) > 0


def _loan_counts_toward_recurring_emi(loan: Loan, estimated_balance: float) -> bool:
    if not loan.is_confirmed:
        return False
    if round(float(estimated_balance or 0), 2) <= 0:
        return False
    if loan.status in {"foreclosed", "closed", "prepaid", "foreclosure_pending"}:
        return False
    return bool(loan.is_active and float(loan.emi or 0) > 0)


def card_loan_emis(loans, today) -> list[tuple]:
    """(start date, EMI, how many other loans have the same EMI) of each loan on a card that is counted in fixed costs: the
    card's own bill pays it too."""
    running = [loan for loan in loans if _loan_counts_toward_recurring_emi(loan, _loan_reporting_balance(loan, today=today))]
    others = Counter(_decimal_amount(loan.emi) for loan in running if loan.loan_type != "credit_card")
    return [(loan.start_date, _decimal_amount(loan.emi), others[_decimal_amount(loan.emi)]) for loan in running if loan.loan_type == "credit_card"]


def _build_vehicle_positions(
    vehicle_profiles: list[BikeProfile],
    vehicle_services: list[BikeServiceRecord],
    trip_logs: list[TripLog],
) -> list[dict]:
    service_by_profile: dict[int | None, Decimal] = defaultdict(Decimal)
    for item in vehicle_services:
        service_by_profile[item.bike_profile_id] += _decimal_amount(rupee_amount(item.cost, item.currency))

    trip_by_profile: dict[int | None, Decimal] = defaultdict(Decimal)
    for item in trip_logs:
        profile_id = getattr(item.travel_plan, "vehicle_profile_id", None)
        trip_by_profile[profile_id] += _decimal_amount(rupee_amount(item.spend_amount, item.currency))

    positions = []
    for profile in vehicle_profiles:
        recorded_cost = service_by_profile.get(profile.id, Decimal("0")) + trip_by_profile.get(profile.id, Decimal("0"))
        # FIN-15: rupee totals only; a value in another currency is listed, never converted.
        market_value = _money_float(max(_decimal_amount(profile.rupee_market_value), Decimal("0")))
        monthly_income_support = _decimal_amount(profile.rupee_income_support)
        other_value = None if counts_in_rupees(profile.value_currency) else {
            "currency": profile.value_currency, "estimated_market_value": _money_float(_decimal_amount(profile.estimated_market_value))}

        positions.append(
            {
                "vehicle": profile.display_name,
                "usage_pattern": profile.get_usage_pattern_display(),
                "bucket": "asset",
                "recognized_value": market_value,
                "estimated_market_value": round(market_value, 2),
                "valuation_status": "other_currency_not_converted" if other_value else "user_estimate" if market_value > 0 else "no_positive_value_recorded",
                "other_currency_value": other_value,
                "monthly_income_support": _money_float(monthly_income_support),
                "recorded_running_cost_total": _money_float(recorded_cost),
                "running_cost_period": "all_recorded_history",
                "monthly_running_cost": None,
                "rationale": (
                    "The recorded current market-value estimate is an asset for every usage pattern. "
                    "Vehicle loans are counted separately in confirmed loan liabilities. "
                    "Recorded running costs describe spending and do not change the asset value or debt."
                    if market_value > 0 else
                    "No positive current market value is recorded. Costs and income support do not supply a resale value. "
                    "Any confirmed vehicle loan still counts separately as debt."
                ),
            }
        )

    return positions


def _build_monthly_stress_score(expense: float, loan: float, other: float, income: float) -> float:
    expense, loan, other, income = map(float, (expense, loan, other, income))
    total_outflow = expense + loan + other
    loan_ratio = _safe_ratio(loan, max(total_outflow, 1))
    liquidity_pressure = max(0.0, 1 - _safe_ratio(income, max(total_outflow, 1)))
    return round(min(10.0, (loan_ratio * 5.0) + (liquidity_pressure * 5.0)), 2)


# One sentence per finding, shared by the alerts and the habits list, so a page showing both says it once.
LOANS_HEAVY = "Loan payments are more than a fifth of what goes out, so less is left to save or invest."
EXTRAS_HEAVY = "Extras such as shopping and eating out are more than a third of what goes out. This is the easiest place to cut."
HIGH_DAYS = "A few days cost much more than the rest."


def _build_pattern_flags(
    *,
    savings_rate: float | None,
    loan_ratio: float,
    discretionary_ratio: float,
    spike_days: list[dict],
) -> list[str]:
    flags = []

    if savings_rate is not None and savings_rate < 0.1:
        flags.append("You save less than 10% of what comes in.")
    if loan_ratio > 0.2:
        flags.append(LOANS_HEAVY)
    if discretionary_ratio > 0.35:
        flags.append(EXTRAS_HEAVY)
    if spike_days:
        flags.append(HIGH_DAYS)

    return flags


def _build_home_ownership_positions(*, loans: list[Loan], payment_rows: list[dict]) -> tuple[list[dict], dict]:
    today = timezone.localdate()
    payment_totals_by_loan: dict[int, dict[str, Decimal]] = defaultdict(
        lambda: {
            "principal_paid": Decimal("0"),
            "interest_and_cost_paid": Decimal("0"),
        }
    )
    for item in payment_rows:
        loan_id = item.get("loan_id")
        if not loan_id:
            continue
        payment_totals_by_loan[loan_id]["principal_paid"] += loan_money(item.get("principal_paid") or item.get("principal_component"))
        payment_totals_by_loan[loan_id]["interest_and_cost_paid"] += (
            loan_money(item.get("interest_paid") or item.get("interest_component"))
            + loan_money(item.get("charges_paid"))
            + loan_money(item.get("penalties_paid"))
            + loan_money(item.get("tax_paid"))
        )

    positions = []
    for loan in loans:
        if not loan.is_confirmed or loan.loan_type != "home" or loan.status == "defaulted" or loan.closure_reason == "home_sold":
            continue
        # A paid-off loan keeps its home (audit 2026-12-30), unless a later home loan it was joined or moved into carries it.
        if home_moved_on(loan, loans):
            continue
        if loan.home_check == "same" or home_question(loan, loans):  # counted once, and never added back before the owner has said so
            continue
        financed_asset_value = max(loan_money(loan.principal), 0)
        purchase_price = _decimal_amount(loan.resolved_home_purchase_price)
        down_payment = _decimal_amount(loan.resolved_home_down_payment)
        other_upfront_payments = _decimal_amount(loan.resolved_home_other_upfront_payments)
        upfront_cash_invested = _decimal_amount(loan.resolved_home_upfront_cash_invested)
        property_acquisition_cost = _decimal_amount(loan.resolved_home_property_acquisition_cost)
        if property_acquisition_cost <= 0:
            continue
        current_loan_balance = _decimal_amount(_loan_reporting_balance(loan, today=today))
        estimated_principal_repaid = round(max(financed_asset_value - current_loan_balance, 0), 2)
        # A moved loan may hold a top-up and hides what the old loan repaid, so what is owned is the cost minus what is still owed.
        equity_built = round(max(property_acquisition_cost - current_loan_balance if loan.transferred_balance is not None
                                 else upfront_cash_invested + estimated_principal_repaid, 0), 2)
        recorded = payment_totals_by_loan.get(loan.id, {})
        principal_paid_recorded = recorded.get("principal_paid", Decimal("0"))
        interest_and_cost_paid_recorded = recorded.get("interest_and_cost_paid", Decimal("0"))
        ownership_progress_pct = float(round((equity_built / property_acquisition_cost) * 100, 1)) if property_acquisition_cost else 0.0
        positions.append(
            {
                "loan_id": loan.id,
                "lender": loan.lender,
                "loan_account_number": loan.loan_account_number,
                "status": loan.status,
                "status_label": loan.get_status_display(),
                "monthly_emi": loan_money(loan.emi),
                "financed_asset_value": financed_asset_value,
                "purchase_price": purchase_price,
                "property_acquisition_cost": property_acquisition_cost,
                "down_payment": down_payment,
                "other_upfront_payments": other_upfront_payments,
                "upfront_cash_invested": upfront_cash_invested,
                "current_loan_balance": round(current_loan_balance, 2),
                "equity_built": equity_built,
                "estimated_principal_repaid": estimated_principal_repaid,
                "ownership_progress_pct": ownership_progress_pct,
                "principal_paid_recorded": principal_paid_recorded,
                "interest_and_cost_paid_recorded": interest_and_cost_paid_recorded,
                "insight": (
                    f"Property acquisition cost proxy is INR {property_acquisition_cost:,.0f}, including "
                    f"upfront cash of INR {upfront_cash_invested:,.0f} "
                    f"against a purchase-price base of INR {purchase_price:,.0f}. "
                    f"Estimated owner equity built is INR {equity_built:,.0f}; recorded non-equity borrowing cost is INR {interest_and_cost_paid_recorded:,.0f}."
                ),
            }
        )

    summary = {
        "positions": len(positions),
        "financed_asset_value_total": _money_float(sum((item["financed_asset_value"] for item in positions), Decimal("0"))),
        "purchase_price_total": _money_float(sum((item["purchase_price"] for item in positions), Decimal("0"))),
        "property_acquisition_cost_total": _money_float(sum((item["property_acquisition_cost"] for item in positions), Decimal("0"))),
        "down_payment_total": _money_float(sum((item["down_payment"] for item in positions), Decimal("0"))),
        "other_upfront_payments_total": _money_float(sum((item["other_upfront_payments"] for item in positions), Decimal("0"))),
        "upfront_cash_invested_total": _money_float(sum((item["upfront_cash_invested"] for item in positions), Decimal("0"))),
        "equity_built_total": _money_float(sum((item["equity_built"] for item in positions), Decimal("0"))),
        "principal_paid_recorded_total": _money_float(sum((item["principal_paid_recorded"] for item in positions), Decimal("0"))),
        "interest_and_cost_paid_recorded_total": _money_float(sum((item["interest_and_cost_paid_recorded"] for item in positions), Decimal("0"))),
    }
    for position in positions:
        for field in ("monthly_emi", "financed_asset_value", "purchase_price", "property_acquisition_cost",
                      "down_payment", "other_upfront_payments", "upfront_cash_invested", "current_loan_balance",
                      "equity_built", "estimated_principal_repaid", "principal_paid_recorded", "interest_and_cost_paid_recorded"):
            position[field] = _money_float(position[field])
    return positions, summary


def _humanize_behavior_signature(signature: dict) -> dict:
    average_expense = float(signature.get("avg_expense") or 0)
    volatility = float(signature.get("expense_volatility") or 0)
    spike_factor = float(signature.get("spike_factor") or 0)
    volatility_ratio = _safe_ratio(volatility, max(average_expense, 1))
    spike_ratio = _safe_ratio(spike_factor, max(average_expense, 1))

    if volatility_ratio <= 0.15:
        volatility_label = "Very steady"
    elif volatility_ratio <= STEADY_UP_TO:
        volatility_label = "Mostly steady"
    elif volatility_ratio <= 0.6:
        volatility_label = "Noticeable swings"
    else:
        volatility_label = "High swings"

    if spike_ratio <= 0.25:
        spike_label = "Small gap"
    elif spike_ratio <= GAP_UP_TO:
        spike_label = "Some gap"
    elif spike_ratio <= 0.9:
        spike_label = "Large gap"
    else:
        spike_label = "Very large gap"

    return {
        "volatility": {
            "label": volatility_label,
            "summary": (
                f"Your monthly spending variation is about {volatility_ratio * 100:.0f}% of a typical month, "
                "worked out from every month you have recorded."
            ),
        },
        "spike_factor": {
            "label": spike_label,
            "summary": (
                f"Your costliest and cheapest months are about {spike_ratio * 100:.0f}% of a typical month apart."
            ),
        },
    }


def _build_stress_drivers(loan_ratio: float, debt_service_ratio: float, discretionary_ratio: float, spike_days: list[dict]) -> list[str]:
    drivers = []
    if debt_service_ratio > 0.25:
        drivers.append("Loan and card payments take a large share of what comes in each month.")
    if loan_ratio > 0.2:
        drivers.append(LOANS_HEAVY)
    if discretionary_ratio > 0.35:
        drivers.append(EXTRAS_HEAVY)
    if spike_days:
        drivers.append(HIGH_DAYS)
    return drivers[:4]


def _build_minute_details(
    *,
    debit_expenses: list[tuple],
    income_entries: list[Expense],
) -> list[str]:
    details = []

    if debit_expenses:
        avg_ticket = sum(amount for _, amount in debit_expenses) / len(debit_expenses)
        by_weekday = Counter(item.transaction_date.strftime("%A") for item, _ in debit_expenses)
        most_active_day, most_active_count = by_weekday.most_common(1)[0]
        details.append(f"Your average spend is {money_text(avg_ticket)}.")
        details.append(f"{most_active_day} is your busiest spending day, with {most_active_count} payments.")

    if income_entries:
        avg_credit = sum(item.amount for item in income_entries) / len(income_entries)
        details.append(f"Money that comes in averages {money_text(avg_credit)} at a time.")

    return details


def _behavior_personality(savings_rate: float, loan_ratio: float, discretionary_ratio: float, stability_score: float) -> str:
    if savings_rate >= 0.25 and stability_score >= 75:
        return "Saving a good share"
    if loan_ratio >= 0.25:
        return "Loan payments take a big share"
    if discretionary_ratio >= 0.38:
        return "Spending a lot on extras"
    return "A mix of spending and saving"


def _risk_level(stress_score: float) -> str:
    if stress_score >= 75:
        return "High"
    if stress_score >= 55:
        return "Guarded"
    if stress_score >= 35:
        return "Stable"
    return "Low"


def _normalized_merchant(value: str) -> str:
    cleaned = "".join(char for char in value.upper() if char.isalpha() or char == " ")
    return " ".join(cleaned.split())[:48] or "UNSPECIFIED"


def _months_between(start: date, end: date) -> int:
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        months -= 1
    return max(months, 0)


def _amortized_balance(*, principal: float, annual_rate: float, emi: float, months_elapsed: int, tenure_months: int) -> float:
    balance = _decimal_amount(principal)
    payment = _decimal_amount(emi)
    monthly_rate = _decimal_amount(annual_rate) / Decimal("1200")

    for _ in range(min(months_elapsed, tenure_months)):
        if balance <= 0:
            break
        interest = balance * monthly_rate
        principal_component = payment - interest if payment > interest else 0
        if principal_component <= 0:
            break
        balance = max(balance - principal_component, 0)

    return float(balance)


def _forecast_payoff_months(*, balance: float, annual_rate: float, emi: float) -> tuple[int | None, float | None]:
    """Months and interest left, or (None, None) when this EMI never repays the balance (audit 2026-12-22: shown as 600)."""
    if balance <= 0:
        return 0, 0.0
    if emi <= 0:
        return None, None

    monthly_rate = _decimal_amount(annual_rate) / Decimal("1200")
    payment = _decimal_amount(emi)
    months = 0
    interest_total = Decimal("0")
    current_balance = _decimal_amount(balance)

    while current_balance > 0 and months < 600:
        interest = current_balance * monthly_rate
        principal_component = payment - interest if payment > interest else 0
        if principal_component <= 0:
            return None, None
        current_balance = max(current_balance - principal_component, 0)
        interest_total += interest
        months += 1

    return (None, None) if current_balance > 0 else (months, float(interest_total))


def _shift_month(target: date, delta_months: int) -> date:
    month_index = (target.year * 12 + target.month - 1) + delta_months
    year, zero_based_month = divmod(month_index, 12)
    month = zero_based_month + 1
    day = min(target.day, _days_in_month(year, month))
    return date(year, month, day)


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        return 29 if leap else 28
    if month in {4, 6, 9, 11}:
        return 30
    return 31


def _month_name(year: int, month: int) -> str:
    return date(year, month, 1).strftime("%b")


def _build_lifestyle_profile(category_distribution: list[dict], debit_total: float, discretionary_ratio: float) -> dict:
    if not category_distribution or debit_total <= 0:
        return {
            "diversity_score": 0.0,
            "concentration_ratio": 0.0,
            "dominant_categories": [],
            "risk_level": "No data",
            "summary": "Lifestyle diversification will appear once Alfred has enough spending history.",
        }

    shares = [item["amount"] / debit_total for item in category_distribution if item["amount"] > 0]
    entropy = -sum(share * log(share) for share in shares if share > 0)
    max_entropy = log(len(shares)) if len(shares) > 1 else 1
    diversity_score = round((entropy / max_entropy) * 100, 1) if max_entropy else 0.0
    concentration_ratio = round((category_distribution[0]["amount"] / debit_total) * 100, 1)

    if concentration_ratio >= 45 or discretionary_ratio >= 0.4:
        risk_level = "High"
    elif concentration_ratio >= 30 or discretionary_ratio >= 0.28:
        risk_level = "Guarded"
    else:
        risk_level = "Stable"

    dominant = [item["label"] for item in category_distribution[:3]]
    summary = (
        f"Top spending concentration is {concentration_ratio:.1f}% in {dominant[0]}. "
        f"Lifestyle diversity score is {diversity_score:.1f}/100 across {len(shares)} active categories."
    )
    return {
        "diversity_score": diversity_score,
        "concentration_ratio": concentration_ratio,
        "dominant_categories": dominant,
        "risk_level": risk_level,
        "summary": summary,
    }


def _series_std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    return pstdev(values)


def _safe_ratio(value: float, base: float) -> float:
    if not base:
        return 0.0
    return value / base


def _clamp(value: float, lower: float = 0.0, upper: float = 100.0) -> float:
    return max(lower, min(upper, value))
