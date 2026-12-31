"""
Budget Intelligence Service
Location-based budget suggestions, daily expenditure calculator, and smart forecasting.
"""
from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List
from django.utils import timezone

from alfred_ai.services.currency import counts_in_rupees, rupee_text as _inr

from apps.budgets.models import Budget
from apps.budgets.money import allocate_budget
from apps.expenses.money import money_float
from apps.expenses.models import Expense
from apps.expenses.services.financial_intelligence import card_loan_emis, resolve_canonical_financial_baseline
from apps.expenses.services.cashflow_treatment import cashflow_rows, recent_full_months, usual_months, variable_spend_rows
from apps.loans.models import Loan


def plan_month(plan):
    """First day of the plan's month, or None when the stored month cannot be read."""
    for pattern in ("%b %Y", "%B %Y", "%Y-%m"):
        try:
            return datetime.strptime(plan.month.strip(), pattern).date()
        except ValueError:
            continue
    return None


def current_budget_plan(user, *, today=None, budgets=None):
    today = today or timezone.localdate()
    plans = budgets if budgets is not None else Budget.objects.filter(user=user).order_by("-id")
    for plan in plans:
        month = plan_month(plan)
        if month and (month.year, month.month) == (today.year, today.month):
            return plan
    return None


def rupee_rows_to_date(user):
    """The cashflow_rows of all the person's rupee transactions up to today. A page with several of the figures below reads them once and passes them on as treated."""
    return cashflow_rows(Expense.objects.in_rupee_totals().filter(user=user, transaction_date__lte=timezone.localdate()).order_by("transaction_date", "id"))


def _living_spend(user, currency, start, end, treated=None):
    """(transaction, amount) for each living cost in one currency (FIN-15: nothing is converted)."""
    if counts_in_rupees(currency) and treated is not None:
        return variable_spend_rows(None, monthly_housing=user.rupee_rent_or_emi,
                                   treated=[row for row in treated if start <= row[0].transaction_date <= end and row[0].direction == "debit"])
    if counts_in_rupees(currency):
        compatible, housing = Expense.objects.in_rupee_totals(), user.rupee_rent_or_emi
    else:
        compatible = Expense.objects.filter(currency=currency)
        housing = user.rent_or_emi if user.rent_currency == currency else Decimal("0")
    rows = compatible.filter(user=user, transaction_date__gte=start, transaction_date__lte=end, direction="debit")
    return variable_spend_rows(rows, monthly_housing=housing)


def plan_spend_by_category(user, currency, start, end, *, treated=None):
    """Living spend per category from the owner's transactions in one currency."""
    spent = defaultdict(Decimal)
    for expense, amount in _living_spend(user, currency, start, end, treated):
        spent[expense.category] += amount
    return spent


def budget_spent(plan, *, today=None):
    """What was spent in the plan's month, worked out from transactions each time it is read; None if the month is unreadable."""
    return budgets_spent([plan], today=today)[0]


def budgets_spent(plans, *, today=None, treated=None):
    """budget_spent for each of one person's plans, in their order, from one read of the transactions per currency."""
    today, months, spent = today or timezone.localdate(), [plan_month(plan) for plan in plans], {}
    currencies = [None if counts_in_rupees(plan.currency) else plan.currency for plan in plans]
    for currency in set(currencies):
        wanted = {month for month, code in zip(months, currencies) if month and code == currency}
        if not wanted:
            continue
        last = max(wanted)
        end = min(last.replace(day=calendar.monthrange(last.year, last.month)[1]), today)
        for expense, amount in _living_spend(plans[0].user, currency, min(wanted), end, treated):
            key = (currency, expense.transaction_date.replace(day=1))
            spent[key] = spent.get(key, Decimal("0")) + amount
    return [None if month is None else spent.get((currency, month), Decimal("0")) for month, currency in zip(months, currencies)]


class BudgetIntelligenceService:
    """Rule-based budget estimates from location, income, and spending history."""

    # Cost of living indices by major Indian cities (base = 100)
    CITY_COST_INDEX = {
        "mumbai": 100,
        "bangalore": 95,
        "delhi": 90,
        "gurgaon": 90,
        "noida": 85,
        "pune": 85,
        "hyderabad": 80,
        "chennai": 80,
        "kolkata": 75,
        "ahmedabad": 70,
        "jaipur": 65,
        "lucknow": 60,
        "indore": 58,
        "bhopal": 55,
    }

    # Category-wise typical allocation (percentage of disposable income)
    CATEGORY_ALLOCATION = {
        "food": 15,
        "groceries": 12,
        "shopping": 10,
        "bills": 8,
        "utilities": 7,
        "travel": 10,
        "fuel": 6,
        "health": 5,
        "subscription": 3,
        "entertainment": 8,
        "other": 16,
    }

    def suggest_budget(self, user, *, treated=None) -> Dict[str, any]:
        """
        Generate rule-based budget suggestions based on:
        - User's location
        - Income level
        - Historical spending patterns
        - City cost of living
        """
        treated = rupee_rows_to_date(user) if treated is None else treated
        baseline = resolve_canonical_financial_baseline(user, treated=treated)
        monthly_income = float(baseline.get("monthly_income", 0) or 0)
        city = getattr(user, "city", "").lower()

        if monthly_income <= 0:
            return {
                "success": False,
                "message": "Please update your monthly income in profile to get budget suggestions.",
                "financial_baseline": baseline,
            }

        # Calculate cost adjustment based on city
        city_multiplier = self._get_city_cost_multiplier(city)

        # Calculate fixed obligations
        fixed_obligations = float(baseline.get("fixed_obligations", 0) or 0)

        # Disposable income after fixed costs
        disposable_income = float(baseline.get("disposable_cash_flow", monthly_income - fixed_obligations) or 0)

        if disposable_income <= 0:
            return {
                "success": False,
                "message": "Your fixed obligations exceed your income. Consider debt restructuring.",
                "fixed_obligations": fixed_obligations,
                "financial_baseline": baseline,
            }

        # Generate category-wise budget
        category_budgets = self._generate_category_budgets(
            disposable_income, city_multiplier, user, treated
        )

        # Calculate daily expenditure affordability
        daily_expenditure = self._calculate_daily_expenditure(disposable_income)

        # Generate personalized recommendations
        recommendations = self._generate_budget_recommendations(
            user, monthly_income, fixed_obligations, disposable_income, category_budgets
        )

        return {
            "success": True,
            "monthly_income": monthly_income,
            "fixed_obligations": round(fixed_obligations, 2),
            "disposable_income": round(disposable_income, 2),
            "city": city.title() or "Unknown",
            "city_cost_index": city_multiplier,
            "category_budgets": category_budgets,
            "daily_expenditure_limit": round(daily_expenditure, 2),
            "recommendations": recommendations,
            "financial_baseline": baseline,
        }

    def calculate_daily_affordability(self, user, *, treated=None) -> Dict[str, any]:
        """
        Calculate how much user can afford to spend daily in their current situation.
        Considers remaining budget, days left in month, and upcoming obligations.
        """
        today = timezone.localdate()
        month_start = today.replace(day=1)
        days_in_month = calendar.monthrange(today.year, today.month)[1]
        days_remaining = days_in_month - today.day + 1

        # Get current month spending
        treated = rupee_rows_to_date(user) if treated is None else treated
        baseline = resolve_canonical_financial_baseline(user, treated=treated)
        rows = list(_living_spend(user, None, month_start, today, treated))
        month_spending = sum((amount for _, amount in rows), Decimal("0"))

        # Get monthly budget from the canonical baseline so EMI burden is not double counted.
        disposable = Decimal(str(baseline.get("disposable_cash_flow", 0) or 0))
        income_evidenced = baseline.get("metric_states", {}).get("monthly_income", {}).get("status", "unavailable") != "unavailable"
        monthly_budget = disposable
        plan = current_budget_plan(user, today=today)
        if plan is not None and plan.currency not in (None, "", "INR"):
            plan = None  # FIN-15: this guide is rupee spend; a plan in another currency is never compared to it
        if plan is not None:
            monthly_budget = plan.inflation_adjusted

        remaining_budget = monthly_budget - month_spending

        # Calculate safe daily spend
        safe_daily_spend = remaining_budget / days_remaining if days_remaining > 0 else 0

        # Get today's spending
        today_spending = sum((amount for expense, amount in rows if expense.transaction_date == today), Decimal("0"))

        # Calculate average daily spending this month
        days_elapsed = (today - month_start).days + 1
        avg_daily_spending = month_spending / days_elapsed if days_elapsed > 0 else 0

        status = "GOOD"
        if safe_daily_spend < 0:
            status = "OVER_BUDGET"
        elif today_spending > safe_daily_spend * Decimal("1.5"):
            status = "WARNING"

        message = self._get_affordability_message(status, safe_daily_spend, today_spending)
        available = plan is not None or income_evidenced
        if not available:
            status = "UNAVAILABLE"
            message = "Add a plan for this month or your income to see a daily amount."
        elif not income_evidenced:
            status = "OVER_BUDGET" if remaining_budget < 0 else "PLAN_ONLY"
            message = "This follows your plan only. Add your income to know whether you can afford it."
        elif plan is not None and monthly_budget > max(Decimal("0"), disposable):
            status = "OVER_BUDGET" if remaining_budget < 0 else "WARNING"
            message = "Your plan is more than you have left after rent and EMIs. Lower the plan, or check where the extra money comes from."

        return {
            "today_spending": money_float(today_spending),
            "safe_daily_spend": money_float(max(0, safe_daily_spend)) if available else None,
            "remaining_budget": money_float(remaining_budget) if available else None,
            "days_remaining": days_remaining,
            "avg_daily_spending": money_float(avg_daily_spending),
            "status": status,
            "message": message,
            "basis": "saved_plan" if plan is not None else "canonical_disposable_cash_flow" if income_evidenced else "unavailable",
            "income_evidenced": income_evidenced,
            "financial_baseline": baseline,
        }

    def forecast_finances(self, user, months_ahead: int = 6, *, treated=None) -> Dict[str, any]:
        """A dated planning estimate, with observed errors rather than invented confidence."""
        if type(months_ahead) is not int or not 1 <= months_ahead <= 24:
            raise ValueError("Forecast horizon must be an integer from 1 to 24 months.")
        today = timezone.localdate()
        treated = rupee_rows_to_date(user) if treated is None else treated
        expenses = [row[0] for row in treated]
        baseline = resolve_canonical_financial_baseline(user, expenses=expenses, reference_date=today, treated=treated)
        monthly_income = Decimal(str(baseline.get("monthly_income", 0) or 0))
        fixed_obligations = Decimal(str(baseline.get("fixed_obligations", 0) or 0))
        income_known = baseline.get("metric_states", {}).get("monthly_income", {}).get("status", "unavailable") != "unavailable"
        by_month = {month: Decimal("0") for month in recent_full_months(expenses, today, 12)}  # the months every page averages
        card_emis = card_loan_emis(Loan.objects.filter(user=user).in_rupee_totals(), today)
        for expense, amount in variable_spend_rows(expenses, monthly_housing=user.rupee_rent_or_emi, unlisted_card_bills=True, card_emis=card_emis, treated=treated):
            month = (expense.transaction_date.year, expense.transaction_date.month)
            if month in by_month:
                by_month[month] += amount
        history = sorted(by_month.items())
        income_by_month = defaultdict(Decimal)
        for expense, treatment, _ in treated:
            if expense.transaction_date < today.replace(day=1) and treatment.counts_income:
                income_by_month[(expense.transaction_date.year, expense.transaction_date.month)] += expense.amount
        def average(values):
            return (sum(values, Decimal("0")) / len(values)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        recent = [amount for _, amount in history[-3:]]
        avg_expense = average(recent) if recent else None
        available = bool(recent) and income_known
        forecasts = []
        for i in range(months_ahead if available else 0):
            predicted_savings = monthly_income - avg_expense - fixed_obligations
            month_index = today.year * 12 + today.month + i
            forecast_month = today.replace(year=month_index // 12, month=month_index % 12 + 1, day=1)
            forecasts.append({
                "month": forecast_month.strftime("%B %Y"),
                "month_key": forecast_month.strftime("%Y-%m"),
                "predicted_expense": money_float(avg_expense),
                "predicted_savings": money_float(predicted_savings),
                "cumulative_savings": money_float(predicted_savings * (i + 1)),
            })
        observations = [{"month": f"{year:04}-{month:02}", "living_spend": money_float(amount)} for (year, month), amount in history]
        uncertainty = {"status": "UNAVAILABLE", "coverage_probability": None,
                       "method": "It needs three full months."}
        if len(recent) >= 3:
            uncertainty.update(status="HISTORICAL_RANGE", expense_low=money_float(min(recent)), expense_high=money_float(max(recent)),
                savings_low=money_float(monthly_income-fixed_obligations-max(recent)) if income_known else None,
                savings_high=money_float(monthly_income-fixed_obligations-min(recent)) if income_known else None,
                method="That is your last three full months, not a limit on what comes next.")
        holdouts = []
        errors, repeat_errors = [], []
        far_errors = {3: [], 6: []}  # the page looks six months ahead, so one month ahead alone would flatter it
        for index in range(3, len(history)):
            window = [amount for _, amount in history[index-3:index]]
            predicted = average(window)
            actual = history[index][1]
            errors.append(abs(actual-predicted))
            repeat_errors.append(abs(actual-window[-1]))
            last_year, last_month = history[index-1][0]
            for ahead, found in far_errors.items():
                month = last_year * 12 + last_month - 1 + ahead
                later = by_month.get((month // 12, month % 12 + 1))
                if later is not None:
                    found.append(abs(later-predicted))
            holdouts.append({"month": observations[index]["month"], "training_through": observations[index-1]["month"],
                             "predicted_expense": money_float(predicted), "actual_expense": money_float(actual),
                             "within_observed_range": min(window) <= actual <= max(window)})
        typical = average([amount for _, amount in history[3:]]) if errors else Decimal("0")
        income_seen = [income_by_month[month] for month, _ in history if month in income_by_month]
        return {
            "as_of": today.isoformat(),
            "status": "PLANNING_ESTIMATE" if available else "UNAVAILABLE",
            "current_monthly_expense_avg": money_float(avg_expense) if recent else None,
            "trend": "held_constant" if recent else "unknown",
            "forecasts": forecasts,
            "method": "The average everyday spending of your last three full months. Income and fixed bills are kept the same.",
            "observations": observations,
            "uncertainty": uncertainty,
            "backtest": {"status": "OBSERVED_ERROR" if errors else "UNAVAILABLE", "samples": len(errors),
                         "mae": money_float(average(errors)) if errors else None, "holdouts": holdouts,
                         # Observed range coverage on this owner's own months: evidence for calibration, not a probability.
                         "range_hits": sum(row["within_observed_range"] for row in holdouts),
                         "error_percent": round(float(average(errors) / typical * 100)) if typical else None,
                         # The plainest guess there is: next month costs what this month did. The average must beat it to be worth using.
                         "repeat_last_month_mae": money_float(average(repeat_errors)) if errors else None,
                         "further_ahead": [{"months": ahead, "samples": len(found), "mae": money_float(average(found))}
                                           for ahead, found in far_errors.items() if found],
                         "income": {"assumed": money_float(monthly_income) if income_known else None, "months": len(history), "recorded": len(income_seen),
                                    "mae": money_float(average([abs(amount-monthly_income) for amount in income_seen])) if income_known and income_seen else None},
                         "method": "Each past month was estimated from the three months before it."},
            "calibration_status": "NOT_CALIBRATED",
            "assumptions": ["A month with no records is left out, not counted as zero.",
                            "It is before investments and bills you have not added, so it is not your future bank balance.",
                            "If your income or fixed bills change, this changes too."],
            "insights": self._generate_forecast_insights(forecasts, "held_constant") if available else ["Add your income and one full month of spending to see an estimate."],
            "financial_baseline": baseline,
        }

    def _get_city_cost_multiplier(self, city: str) -> float:
        """Get cost of living multiplier for city."""
        city_lower = city.lower()
        for city_name, index in self.CITY_COST_INDEX.items():
            if city_name in city_lower:
                return index / 100

        return 0.85  # Default for tier-2/3 cities

    def _generate_category_budgets(
        self, disposable_income: float, city_multiplier: float, user, treated=None
    ) -> Dict[str, Dict]:
        """Generate category-wise budget allocations."""
        category_budgets = {}

        treated = rupee_rows_to_date(user) if treated is None else treated
        recent_months, _ = usual_months([row[0] for row in treated], timezone.localdate())
        category_totals = defaultdict(Decimal)
        for expense, amount in variable_spend_rows(None, monthly_housing=user.rupee_rent_or_emi, treated=treated):
            if (expense.transaction_date.year, expense.transaction_date.month) in recent_months:
                category_totals[expense.category] += amount

        for category, _ in Expense.CATEGORY_CHOICES:
            if category in ["income", "transfer", "loan", "credit_card", "investment"]:
                continue

            historical_avg = category_totals[category] / len(recent_months) if recent_months else 0
            if category == "rent" and user.rupee_rent_or_emi > 0 and historical_avg == 0:
                continue

            # Blend historical data with ideal allocation
            ideal_allocation = (Decimal(str(disposable_income)) * self.CATEGORY_ALLOCATION.get(category, 5) / 100) * Decimal(str(city_multiplier))

            # Weight: 60% ideal, 40% historical
            suggested_budget = (ideal_allocation * Decimal("0.6")) + (historical_avg * Decimal("0.4")) if historical_avg > 0 else ideal_allocation

            category_budgets[category] = {
                "suggested": suggested_budget,
                "historical_avg": money_float(historical_avg),
            }

        limits = allocate_budget(disposable_income, {key: item["suggested"] for key, item in category_budgets.items()})
        for key, item in category_budgets.items():
            item["suggested"] = money_float(limits[key])
        return category_budgets

    def _calculate_daily_expenditure(self, disposable_income: float) -> float:
        """Calculate safe daily expenditure."""
        # Reserve 20% for savings
        spendable = disposable_income * 0.8
        return spendable / 30

    def _generate_budget_recommendations(
        self, user, monthly_income: float, fixed_obligations: float,
        disposable_income: float, category_budgets: Dict
    ) -> List[str]:
        """Generate personalized budget recommendations."""
        recommendations = []

        # Debt-to-income ratio
        dti = (fixed_obligations / monthly_income * 100) if monthly_income > 0 else 0
        if dti > 40:
            recommendations.append(
                f"Housing and loan EMIs use {dti:.1f}% of monthly income, leaving less for everyday spending."
            )
        elif dti < 25:
            recommendations.append(
                f"Housing and loan EMIs use {dti:.1f}% of monthly income."
            )

        # Savings recommendation
        ideal_savings = monthly_income * 0.2
        recommendations.append(
            f"Aim to save at least {_inr(ideal_savings)} a month (20% of income) for financial security."
        )

        # Emergency fund
        from apps.ml_engine.services.affordability import RESERVE_MONTHS, safe_baseline
        baseline = safe_baseline(user)
        emergency_fund_target = float(baseline.get("essential_monthly_outflow", 0) or 0) * RESERVE_MONTHS
        cash_known = (baseline.get("metric_states", {}).get("liquid_cash") or {}).get("status", "unavailable") != "unavailable"
        cash = max(float(baseline.get("liquid_cash", 0) or 0), 0)
        if not cash_known:
            recommendations.append(f"Build an emergency fund of {_inr(emergency_fund_target)} ({RESERVE_MONTHS} months of essential costs).")
        elif cash >= emergency_fund_target:
            recommendations.append(f"Your free money, {_inr(cash)} after card debt and unpaid bills, already covers {RESERVE_MONTHS} months of essential costs ({_inr(emergency_fund_target)}).")
        else:
            recommendations.append(f"A safety cushion of {RESERVE_MONTHS} months' essential costs is about {_inr(emergency_fund_target)}. "
                                   f"You have {_inr(cash)} free after card debt and unpaid bills, so about {_inr(emergency_fund_target - cash)} to go.")

        return recommendations

    def _get_affordability_message(self, status: str, safe_spend: float, today_spend: float) -> str:
        """Get personalized affordability message."""
        if status == "OVER_BUDGET":
            return "You are over this month's budget. Spend only on what you need for now."
        elif status == "WARNING":
            return f"Today's spending of ₹{today_spend:,.0f} is high. About ₹{safe_spend:,.0f} a day keeps you on budget."
        else:
            return f"About ₹{safe_spend:,.0f} per day remains in your flexible budget. Allow separately for savings and unrecorded bills."

    def _generate_forecast_insights(self, forecasts: List[Dict], trend: str) -> List[str]:
        """Generate insights from financial forecasts."""
        insights = []

        total_predicted_savings = sum((Decimal(str(f["predicted_savings"])) for f in forecasts), Decimal("0"))

        if total_predicted_savings > 0:
            insights.append(
                f"Estimated income left before investments: ₹{total_predicted_savings:,.0f} over {len(forecasts)} months."
            )
        elif total_predicted_savings < 0:
            insights.append(
                "At this pace you spend more than you earn. Cut back on what you can do without."
            )
        else:
            insights.append("The estimate breaks even before investments and unrecorded bills.")

        if trend == "increasing":
            insights.append(
                "Your expenses are trending upward. Review subscriptions and discretionary spending."
            )
        elif trend == "stable":
            insights.append(
                "Your spending is stable. Maintain this consistency."
            )

        return insights


# Singleton instance
budget_intelligence_service = BudgetIntelligenceService()
