"""FIN2-001: one financial profile, every figure labelled actual, estimated or projected. Read only.

Recorded figures come from the canonical baseline and balance sheet, so nothing is counted twice; what the owner
declares is listed and totalled apart. Transfers, loan payments, card payments and investments are not expenses.
Amounts in another currency are listed but never added: there is no verified rate.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

CENT, TENTH, ZERO = Decimal("0.01"), Decimal("0.1"), Decimal("0")
EXPENSE_GROUPS = [  # (key, title, expense categories)
    ("household", "Household (food, groceries, shopping)", ("food", "groceries", "shopping")),
    ("rent", "Rent", ("rent",)),
    ("utilities", "Utilities and bills", ("utilities", "bills")),
    ("insurance", "Insurance", ()),
    ("medical", "Medical", ("health",)),
    ("subscriptions", "Subscriptions", ("subscription",)),
    ("upkeep", "Upkeep and fuel", ("fuel",)),
    ("irregular", "Irregular (travel, entertainment, other)", ("travel", "entertainment", "other")),
]
SAMPLE_MONTHS = 3
SALARY_BASIS = {"salary_credits": "actual", "observed_credit_inflow": "actual", "reported_monthly_income": "estimated",
                "reported_annual_ctc": "estimated", "career_profile_last_salary": "estimated"}


def _d(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def _ratio(top, bottom, scale=1):
    return (top * scale / bottom).quantize(TENTH, rounding=ROUND_HALF_UP) if bottom > 0 else None


def _months_before(today: date, count: int):
    year, month = today.year, today.month
    for _ in range(count):
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
        yield year, month


def expense_groups(expenses, today: date) -> dict:
    """Average monthly spending per group over the last full months that have any spending."""
    from apps.expenses.services.cashflow_treatment import cashflow_rows

    wanted = set(_months_before(today, SAMPLE_MONTHS))
    totals, months = defaultdict(lambda: ZERO), set()
    group_of = {category: key for key, _, categories in EXPENSE_GROUPS for category in categories}
    for item, treatment, amount in cashflow_rows(expenses):
        month = (item.transaction_date.year, item.transaction_date.month)
        if month not in wanted or item.direction != "debit" or not treatment.counts_direct_expense:
            continue
        months.add(month)
        totals[group_of.get(item.category, "irregular")] += amount
    rows = [{"key": key, "title": title,
             "monthly": (totals[key] / len(months)).quantize(CENT, rounding=ROUND_HALF_UP) if months and categories else None,
             "basis": "actual" if months and categories else "unknown"}
            for key, title, categories in EXPENSE_GROUPS]
    for row in rows:
        if row["key"] == "insurance":
            row["note"] = "Not tracked as its own category yet; premiums sit in the groups they were filed under."
    return {"months_sampled": len(months), "groups": rows,
            "total_monthly": sum((row["monthly"] for row in rows if row["monthly"] is not None), ZERO) if months else None}


def build_profile(baseline: dict, balance_sheet: dict, declared, expenses, *, today: date) -> dict:
    """baseline: canonical figures; balance_sheet: its asset and liability rows; declared: DeclaredItem rows; expenses: rupee rows."""
    amounts = baseline.get("decimal_amounts") or {}
    salary = _d(amounts.get("monthly_income"))
    source = baseline.get("income_source") or "not_evidenced"
    rupee = [item for item in declared if item.currency in (None, "", "INR")]
    left_out = [{"name": item.name, "kind": item.get_kind_display(), "currency": item.currency} for item in declared if item not in rupee]

    def declared_rows(side):
        return [{"kind": item.kind, "title": item.get_kind_display(), "name": item.name, "amount": _d(item.amount),
                 "monthly_payment": _d(item.monthly_payment) if side == "debt" else None, "basis": item.basis, "declared": True}
                for item in rupee if item.side == side]

    # All observed credits may already include declared income, so it is then listed but not added.
    income_rows = declared_rows("income")
    overlap_income = source == "observed_credit_inflow"
    income = [{"kind": "salary", "title": "Salary or main income", "amount": salary if salary > 0 else None,
               "basis": SALARY_BASIS.get(source, "unknown"), "source": source}] + income_rows
    counted = [row for row in income if row["amount"] and (row["kind"] == "salary" or not overlap_income)]
    total_income = sum((row["amount"] for row in counted), ZERO)
    income_basis = "unknown" if not counted else "actual" if all(row["basis"] == "actual" for row in counted) else "estimated"

    debt_rows = declared_rows("debt")
    declared_payments = sum((row["monthly_payment"] for row in debt_rows), ZERO)
    emis = _d(amounts.get("recurring_emi_burden"))
    cash, essential = _d(amounts.get("liquid_cash")), _d(amounts.get("essential_monthly_outflow"))
    outflow = _d(baseline.get("observed_average_monthly_total_outflow")) + declared_payments
    known_spending = baseline.get("sample_months", 0) > 0
    cash = max(cash - _d(amounts.get("card_debt")), ZERO)  # as in the canonical months covered
    known_cash = (baseline.get("metric_states") or {}).get("liquid_cash", {}).get("status") != "unavailable" and not baseline.get("unknown_cards")
    burn = outflow - total_income
    assets = [{"title": row["label"], "amount": _d(row["amount"]), "basis": "actual", "declared": False} for row in balance_sheet.get("assets", [])]
    liabilities = [{"title": row["label"], "amount": _d(row["amount"]), "basis": "actual", "declared": False}
                   for row in balance_sheet.get("liabilities", [])]
    declared_assets = declared_rows("asset")
    recorded_net = _d(amounts.get("net_worth"))
    declared_net = sum((row["amount"] for row in declared_assets), ZERO) - sum((row["amount"] for row in debt_rows), ZERO)
    warnings = []
    if overlap_income and income_rows:
        warnings.append("Your income is read from all money coming into your bank, which may already include the income you declared, "
                        "so declared income is not added to it.")
    if balance_sheet.get("home_loan_asset_proxy_total") and any(row["kind"] == "property" for row in declared_assets):
        warnings.append("Your home loan already counts a home at its purchase price. If a declared property is the same home, remove one.")
    if balance_sheet.get("vehicle_positions") and any(row["kind"] == "vehicle" for row in declared_assets):
        warnings.append("Your vehicle profiles already count a vehicle. If a declared vehicle is the same one, remove one.")
    return {
        "income": {"items": income, "total_monthly": total_income if total_income > 0 else None, "basis": income_basis,
                   "annual_projected": total_income * 12 if total_income > 0 else None},
        "expenses": expense_groups(expenses, today),
        "assets": {"recorded": assets, "declared": declared_assets, "recorded_total": _d(amounts.get("total_assets")),
                   "note": "Tracked bank balances are what your statements and accounts show; they are not verified savings."},
        "liabilities": {"recorded": liabilities, "declared": debt_rows, "recorded_total": _d(amounts.get("total_liabilities"))},
        "net_worth": {"recorded": recorded_net, "with_declared": recorded_net + declared_net, "basis_recorded": "actual",
                      "basis_with_declared": "estimated" if declared_assets or debt_rows else "actual"},
        "ratios": {
            "debt_to_income": {"value": _ratio(emis + declared_payments, total_income, 100), "basis": "estimated" if declared_payments or income_basis != "actual" else "actual",
                               "detail": "Loan EMIs and declared debt payments as a share of monthly income."},
            "emergency_months": {"value": _ratio(cash, essential) if known_spending and known_cash else None, "basis": "actual",
                                 "detail": "Bank balances, less card debt, over a month of essential spending (fixed obligations and everyday spending)."},
            "runway_months": {"value": (None if not (known_spending and known_cash) else "not_running_down" if burn <= 0 else _ratio(cash, burn)), "basis": "projected",
                              "detail": "How long bank balances, less card debt, last if spending and income stay as they are."},
        },
        "left_out": left_out, "warnings": warnings,
        "rules": ["Transfers, loan payments, card payments and investments are not counted as expenses.",
                  "Amounts in another currency are listed but not added; there is no verified rate.",
                  "Missing figures are shown as not known, never as zero."],
    }


def profile_for(user, *, today=None) -> dict:
    from django.utils import timezone

    from apps.budgets.models import DeclaredItem
    from apps.expenses.models import Expense
    from apps.expenses.services.financial_intelligence import build_financial_intelligence, resolve_canonical_financial_baseline

    today = today or timezone.localdate()
    start = date(today.year - 1, today.month, 1)
    expenses = Expense.objects.filter(user=user, transaction_date__gte=start, transaction_date__lt=today.replace(day=1)).in_rupee_totals()
    return build_profile(resolve_canonical_financial_baseline(user), build_financial_intelligence(user).get("balance_sheet") or {},
                         list(DeclaredItem.objects.filter(user=user)), list(expenses), today=today)
