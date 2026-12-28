from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase
from django.utils import timezone

from apps.budgets.services.budget_intelligence import budget_intelligence_service
from apps.career.models import CareerProfile
from apps.career.services import build_employment_income_signals
from apps.career.views import _career_timing_payload
from apps.expenses.models import BankAccount, Expense
from apps.expenses.services.financial_intelligence import build_financial_intelligence, resolve_canonical_financial_baseline
from apps.investments.models import Investment
from apps.loans.models import Loan
from apps.ml_engine.services.recommendation_engine import recommendation_engine
from apps.relationship.models import RelationshipProfile
from apps.relationship.services.relationship_intelligence import build_relationship_alignment
from apps.risk.services.risk_intelligence import risk_intelligence


class FinancialBaselineAlignmentTests(TestCase):
    def test_averages_leave_out_the_month_still_running(self):
        """Audit 2026-12-22: on 5 December, 5 days of spending counted as a whole month: 21,666.67 instead of 30,000."""
        user = get_user_model().objects.create_user(username="running-month")
        def spend(day, amount):
            Expense.objects.create(user=user, transaction_date=day, amount=amount, direction="debit",
                                   classification="expense", category="food", merchant="Synthetic Shop")
        spend(date(2026, 12, 3), 5000)
        only_running = resolve_canonical_financial_baseline(user, reference_date=date(2026, 12, 5))
        self.assertEqual(only_running["observed_average_monthly_variable_spend"], 5000)  # nothing completed to use yet
        spend(date(2026, 10, 10), 30000); spend(date(2026, 11, 10), 30000)
        baseline = resolve_canonical_financial_baseline(user, reference_date=date(2026, 12, 5))
        self.assertEqual(baseline["observed_average_monthly_variable_spend"], 30000)
        self.assertEqual(baseline["current_month_variable_spend"], 5000)
        january = resolve_canonical_financial_baseline(user, reference_date=date(2027, 1, 2))
        self.assertEqual(january["observed_average_monthly_variable_spend"], 21666.67)  # December is complete by then

    def test_every_page_and_the_budget_average_the_same_finished_months(self):
        """Audit 2026-12-28: Home left out a finished month when nothing was recorded since, so it disagreed with other pages;
        budget suggestions counted the running month as a whole one."""
        user = get_user_model().objects.create_user(username="same-months", monthly_income=100000, monthly_income_basis="monthly")
        def spend(day, amount):
            Expense.objects.create(user=user, transaction_date=day, amount=amount, direction="debit",
                                   classification="expense", category="food", merchant="Synthetic Shop")
        spend(date(2026, 10, 10), 10000); spend(date(2026, 11, 10), 30000)
        with patch("django.utils.timezone.localdate", return_value=date(2026, 12, 5)):
            home = build_financial_intelligence(user)["baseline"]["observed_average_monthly_variable_spend"]
            self.assertEqual((home, resolve_canonical_financial_baseline(user)["observed_average_monthly_variable_spend"]), (20000, 20000))
            spend(date(2026, 12, 3), 500)
            suggested = budget_intelligence_service.suggest_budget(user)
            self.assertEqual(suggested["category_budgets"]["food"]["historical_avg"], 20000)

    def test_travel_capacity_does_not_spend_cash_already_needed_for_living_costs(self):
        from apps.mobility.services.travel_advisor import travel_advisor
        before = (list(Expense.objects.values()), list(Investment.objects.values()), list(Loan.objects.values()))
        for savings, expected, tier in ((-7000, 0, 'budget'), (0, 0, 'budget'),
                (60000, 60000, 'semi-budget to comfortable')):
            with self.subTest(savings=savings), patch(
                    'apps.expenses.services.financial_intelligence.resolve_canonical_financial_baseline',
                    return_value=dict(disposable_cash_flow=100000, savings_capacity=savings, debt_burden_ratio=20)):
                advice = travel_advisor._stay_advice(self.user, per_day_budget=12000, duration_days=3)
                self.assertEqual(advice['affordability_basis']['monthly_trip_capacity'], expected)
                self.assertEqual(advice['tier'], tier)
        self.assertEqual((list(Expense.objects.values()), list(Investment.objects.values()), list(Loan.objects.values())), before)

    def setUp(self):
        cache.clear()
        recommendation_engine.user_profiles.clear()
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="baseline_user",
            password="Pass12345!",
            monthly_income=1200000,
            monthly_income_basis="annual",
            variable_income=60000,
            rent_or_emi=25000,
            city="Bengaluru",
        )
        self.profile = CareerProfile.objects.create(
            user=self.user,
            role="Data Analyst",
            experience_years=5,
            skills="Python, SQL, Power BI",
            last_salary=0,
        )
        RelationshipProfile.objects.create(
            user=self.user,
            partner_name="Ananya",
            partner_financial_score=72,
            partner_savings_habits=4,
            compatibility_score=78,
        )
        BankAccount.objects.create(
            user=self.user,
            bank_name="HDFC",
            account_number="000012340001",
            account_type="savings",
            current_balance=210000,
            is_active=True,
        )
        self.active_loan = Loan.objects.create(
            user=self.user,
            lender="HDFC",
            loan_type="personal",
            principal=500000,
            interest_rate=11.5,
            emi=15000,
            tenure_months=48,
            remaining_balance=320000,
            start_date="2025-01-01",
            is_active=True,
            status="active",
        )
        for month in (1, 2, 3):
            Expense.objects.create(
                user=self.user,
                amount=22000,
                classification="expense",
                category="utilities",
                payment_mode="BANK",
                merchant=f"Utilities {month}",
                description="Monthly recurring spend",
                raw_description="MONTHLY RECURRING SPEND",
                transaction_date=date(2026, month, 10),
                direction="debit",
                source="manual",
            )
        self.client = Client()
        self.client.force_login(self.user)

    def _risk_market_payload(self):
        return {
            "risk_score": 32,
            "layoff_news": [],
            "job_market_news": [],
            "macro_context": {
                "unemployment": {"latest_value": 5.0},
                "inflation": {"latest_value": 4.8},
                "market": {"one_month_return_pct": 1.8, "india_vix": 13.0},
            },
            "insights": ["Signals are stable."],
            "evidence": [],
        }

    def _career_market_payload(self):
        return {
            "risk_score": 28,
            "layoff_news": [],
            "job_market_news": [],
            "macro_context": {
                "unemployment": {"latest_value": 5.0},
                "inflation": {"latest_value": 4.8},
                "market": {"one_month_return_pct": 1.8, "india_vix": 13.0},
            },
            "insights": ["Market is stable."],
            "evidence": [],
        }

    def test_canonical_baseline_aligns_budget_recommendation_risk_relationship_and_career(self):
        baseline = resolve_canonical_financial_baseline(self.user)
        self.assertEqual(baseline["monthly_income"], 100000.0)
        self.assertEqual(baseline["income_source"], "reported_annual_ctc")
        self.assertEqual(baseline["recurring_emi_burden"], 15000.0)
        self.assertEqual(baseline["fixed_obligations"], 40000.0)
        self.assertEqual(baseline["disposable_cash_flow"], 60000.0)
        self.assertEqual(baseline["observed_average_monthly_variable_spend"], 22000.0)
        self.assertEqual(baseline["savings_capacity"], 38000.0)
        self.assertEqual(baseline["savings_rate"], 38.0)
        self.assertEqual(baseline["baseline_savings_rate"], baseline["savings_rate"])
        self.assertEqual(baseline["debt_burden_ratio"], 40.0)
        self.assertEqual(baseline["liquid_cash"], 210000.0)
        self.assertEqual(baseline["essential_monthly_outflow"], 62000.0)
        self.assertEqual(baseline["liquid_runway_months"], 3.39)
        self.assertEqual(baseline["annual_income"], 1200000.0)
        self.assertEqual(baseline["baseline_formulas"]["net_worth"], "total_assets - total_liabilities")
        self.assertEqual(baseline["metric_states"]["monthly_income"]["status"], "user-reported")
        self.assertEqual(baseline["metric_states"]["savings_capacity"]["status"], "derived")

        intelligence = build_financial_intelligence(self.user)
        self.assertEqual(intelligence["baseline"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(intelligence["baseline"]["fixed_obligations"], baseline["fixed_obligations"])
        self.assertEqual(intelligence["summary"]["observed_savings_rate"], intelligence["summary"]["savings_rate"])
        self.assertEqual(intelligence["summary"]["financial_stress_score"], intelligence["summary"]["stress_score"])

        budget = budget_intelligence_service.suggest_budget(self.user)
        self.assertTrue(budget["success"])
        self.assertEqual(budget["monthly_income"], baseline["monthly_income"])
        self.assertEqual(budget["fixed_obligations"], baseline["fixed_obligations"])
        self.assertEqual(budget["disposable_income"], baseline["disposable_cash_flow"])
        self.assertEqual(budget["financial_baseline"]["savings_capacity"], baseline["savings_capacity"])

        loan_metrics = self.client.get("/api/loans/metrics/").json()
        self.assertEqual(loan_metrics["monthly_income"], baseline["monthly_income"])
        self.assertEqual(loan_metrics["monthly_emi_burden"], baseline["recurring_emi_burden"])
        self.assertEqual(loan_metrics["fixed_obligations"], baseline["fixed_obligations"])
        self.assertEqual(loan_metrics["disposable_cash_flow"], baseline["disposable_cash_flow"])
        self.assertEqual(loan_metrics["savings_capacity"], baseline["savings_capacity"])
        self.assertEqual(loan_metrics["debt_to_income_ratio"], 15.0)
        self.assertEqual(loan_metrics["financial_baseline"]["monthly_income"], baseline["monthly_income"])

        recommendation_profile = recommendation_engine.build_user_profile(self.user)
        self.assertEqual(recommendation_profile["income"], baseline["monthly_income"])
        self.assertEqual(recommendation_profile["monthly_expenses"], baseline["observed_average_monthly_variable_spend"])
        self.assertEqual(recommendation_profile["monthly_savings"], baseline["savings_capacity"])
        self.assertEqual(recommendation_profile["total_emi"], baseline["recurring_emi_burden"])
        self.assertEqual(recommendation_profile["dti_ratio"], baseline["debt_burden_ratio"])

        with patch(
            "apps.relationship.services.relationship_intelligence.verified_intelligence.world_bank_indicator",
            return_value=_insight({"latest_value": 4.8}, "World Bank"),
        ), patch(
            "apps.relationship.services.relationship_intelligence.verified_intelligence.market_snapshot",
            return_value=_insight({"india_vix": 13.0, "one_month_return_pct": 1.8}, "Yahoo Finance"),
        ), patch(
            "apps.relationship.services.relationship_intelligence.relationship_model_predictor.predict_score",
            return_value=None,
        ):
            relationship = build_relationship_alignment(self.user).payload

        self.assertEqual(relationship["financial_baseline"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(relationship["grounding"]["history"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(relationship["grounding"]["history"]["monthly_expenses"], baseline["observed_average_monthly_variable_spend"])
        self.assertEqual(relationship["grounding"]["history"]["monthly_emi"], baseline["recurring_emi_burden"])
        self.assertEqual(relationship["grounding"]["history"]["fixed_load"], baseline["fixed_obligations"])
        self.assertEqual(relationship["grounding"]["history"]["savings_rate"], baseline["savings_rate"])
        self.assertEqual(relationship["grounding"]["history"]["debt_pressure"], baseline["debt_burden_ratio"])
        self.assertTrue(relationship["grounding"]["proof_contract"]["complete"])

        with patch(
            "apps.risk.services.risk_intelligence.job_intelligence.market_outlook",
            return_value=self._risk_market_payload(),
        ), patch(
            "apps.risk.services.risk_intelligence.bike_service_intelligence.risk_snapshot",
            return_value={"summary": {"critical_faults": 0, "expired_documents": 0, "expiring_documents": 0, "latest_condition_score": 84, "document_compliance_score": 100}},
        ):
            risk = risk_intelligence.build_outlook(self.user)

        self.assertEqual(risk["financial_baseline"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(risk["grounding"]["history"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(risk["grounding"]["history"]["monthly_emi"], baseline["recurring_emi_burden"])
        self.assertEqual(risk["grounding"]["history"]["fixed_obligations"], baseline["fixed_obligations"])
        self.assertEqual(risk["module_signals"]["debt_burden_pct"], baseline["debt_burden_ratio"])
        self.assertEqual(risk["module_signals"]["emergency_months"], round(baseline["liquid_runway_months"], 1))

        income_signals = build_employment_income_signals(user=self.user, profile=self.profile)
        career_timing = _career_timing_payload(
            self.user,
            self.profile,
            self._career_market_payload(),
            latest_analysis=None,
            income_signals=income_signals,
        )
        self.assertEqual(career_timing["financial_baseline"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(career_timing["financial_baseline"]["fixed_obligations"], baseline["fixed_obligations"])
        self.assertEqual(career_timing["financial_baseline"]["liquid_runway_months"], baseline["liquid_runway_months"])

    def test_pending_foreclosure_balance_stays_in_liabilities_while_recurring_emi_baseline_stays_stable(self):
        Loan.objects.create(
            user=self.user,
            lender="SBI",
            loan_type="home",
            principal=700000,
            interest_rate=9.1,
            emi=12000,
            tenure_months=120,
            remaining_balance=180000,
            start_date="2024-06-01",
            is_active=False,
            status="foreclosure_pending",
        )
        Loan.objects.create(
            user=self.user,
            lender="Axis Bank",
            loan_type="personal",
            principal=250000,
            interest_rate=13.2,
            emi=9200,
            tenure_months=48,
            remaining_balance=0,
            start_date="2024-01-01",
            is_active=False,
            status="closed",
        )
        cache.clear()
        recommendation_engine.user_profiles.clear()

        baseline = resolve_canonical_financial_baseline(self.user)
        intelligence = build_financial_intelligence(self.user)
        budget = budget_intelligence_service.suggest_budget(self.user)
        recommendation_profile = recommendation_engine.build_user_profile(self.user)
        loan_metrics = self.client.get("/api/loans/metrics/").json()

        self.assertEqual(baseline["pending_foreclosure_balance"], 180000.0)
        self.assertEqual(baseline["recurring_emi_burden"], 15000.0)
        self.assertEqual(baseline["fixed_obligations"], 40000.0)
        self.assertEqual(intelligence["baseline"]["pending_foreclosure_balance"], 180000.0)
        self.assertEqual(intelligence["loan_portfolio"]["pending_foreclosure_balance"], 180000.0)
        self.assertEqual(intelligence["loan_portfolio"]["pending_foreclosure_excluded_balance"], 180000.0)
        self.assertEqual(intelligence["balance_sheet"]["pending_foreclosure_balance"], 180000.0)
        self.assertEqual(intelligence["balance_sheet"]["pending_foreclosure_excluded_balance"], 180000.0)
        self.assertEqual(intelligence["balance_sheet"]["total_liabilities"], 500000.0)
        self.assertEqual(budget["financial_baseline"]["pending_foreclosure_balance"], 180000.0)
        self.assertEqual(recommendation_profile["financial_baseline"]["pending_foreclosure_balance"], 180000.0)
        self.assertEqual(recommendation_profile["total_emi"], 15000.0)
        self.assertEqual(loan_metrics["active_loan_count"], 1)
        self.assertEqual(loan_metrics["monthly_emi_burden"], 15000.0)
        self.assertEqual(loan_metrics["pending_foreclosure_balance"], 180000.0)
        self.assertEqual(loan_metrics["financial_baseline"]["pending_foreclosure_balance"], 180000.0)
        self.assertEqual(loan_metrics["disposable_cash_flow"], baseline["disposable_cash_flow"])
        self.assertEqual(loan_metrics["savings_capacity"], baseline["savings_capacity"])

    def test_api_responses_expose_the_same_financial_baseline(self):
        baseline = resolve_canonical_financial_baseline(self.user)

        with patch(
            "apps.career.views.verified_intelligence.macro_context",
            return_value={"payload": self._career_market_payload()["macro_context"], "evidence": []},
        ), patch(
            "apps.career.views.job_intelligence.market_outlook",
            return_value=self._career_market_payload(),
        ), patch(
            "apps.career.views.job_intelligence.suggest_openings",
            return_value={"openings": [], "evidence": []},
        ), patch(
            "apps.risk.services.risk_intelligence.job_intelligence.market_outlook",
            return_value=self._risk_market_payload(),
        ), patch(
            "apps.risk.services.risk_intelligence.bike_service_intelligence.risk_snapshot",
            return_value={"summary": {"critical_faults": 0, "expired_documents": 0, "expiring_documents": 0, "latest_condition_score": 84, "document_compliance_score": 100}},
        ), patch(
            "apps.relationship.services.relationship_intelligence.verified_intelligence.world_bank_indicator",
            return_value=_insight({"latest_value": 4.8}, "World Bank"),
        ), patch(
            "apps.relationship.services.relationship_intelligence.verified_intelligence.market_snapshot",
            return_value=_insight({"india_vix": 13.0, "one_month_return_pct": 1.8}, "Yahoo Finance"),
        ), patch(
            "apps.relationship.services.relationship_intelligence.relationship_model_predictor.predict_score",
            return_value=None,
        ), patch(
            "apps.integrations.views.verified_intelligence.market_snapshot",
            return_value=_insight({"india_vix": 13.0, "one_month_return_pct": 1.8}, "Yahoo Finance"),
        ), patch(
            "apps.integrations.views.verified_intelligence.world_bank_indicator",
            return_value=_insight({"latest_value": 4.8}, "World Bank"),
        ), patch(
            "apps.integrations.views.verified_intelligence.tax_regime_reference",
            return_value=_insight({"regime": "reference"}, "Income Tax Department"),
        ), patch(
            "apps.integrations.views.verified_intelligence.nps_tax_reference",
            return_value=_insight({"limit": 50000}, "NPS Trust"),
        ), patch(
            "apps.integrations.views.verified_intelligence.ppf_reference",
            return_value=_insight({"limit": 150000}, "India Post"),
        ):
            budget_payload = self.client.get("/api/budgets/dashboard/").json()
            loan_metrics_payload = self.client.get("/api/loans/metrics/").json()
            risk_payload = self.client.get("/api/risk/outlook/").json()
            relationship_payload = self.client.get("/api/relationship/alignment/").json()
            recommendation_payload = self.client.get("/api/integrations/recommendations/overview/").json()
            tax_payload = self.client.get("/api/integrations/tax/overview/").json()
            career_payload = self.client.get("/api/career/dashboard/").json()
            family_payload = self.client.get("/api/family/growth/").json()

        self.assertEqual(budget_payload["financial_baseline"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(loan_metrics_payload["financial_baseline"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(loan_metrics_payload["financial_baseline"]["recurring_emi_burden"], baseline["recurring_emi_burden"])
        self.assertEqual(loan_metrics_payload["fixed_obligations"], baseline["fixed_obligations"])
        self.assertEqual(loan_metrics_payload["disposable_cash_flow"], baseline["disposable_cash_flow"])
        self.assertEqual(risk_payload["financial_baseline"]["fixed_obligations"], baseline["fixed_obligations"])
        self.assertEqual(relationship_payload["financial_baseline"]["savings_capacity"], baseline["savings_capacity"])
        self.assertEqual(recommendation_payload["financial_baseline"]["recurring_emi_burden"], baseline["recurring_emi_burden"])
        self.assertEqual(recommendation_payload["profile"]["income"], baseline["monthly_income"])
        self.assertEqual(tax_payload["financial_baseline"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(tax_payload["inputs"]["annual_income"], baseline["annual_income"])
        self.assertEqual(tax_payload["inputs"]["rent_paid"], baseline["rent_burden"])
        self.assertEqual(career_payload["career_timing"]["financial_baseline"]["liquid_runway_months"], baseline["liquid_runway_months"])
        self.assertEqual(family_payload["financial_baseline"]["net_worth"], baseline["net_worth"])
        self.assertEqual(family_payload["current_net_worth"], baseline["net_worth"])
        self.assertEqual(family_payload["total_assets"], baseline["total_assets"])
        self.assertEqual(family_payload["total_liabilities"], baseline["total_liabilities"])
        self.assertEqual(family_payload["grounding"]["history"]["current_net_worth"], baseline["net_worth"])
        self.assertEqual(family_payload["grounding"]["freshness"]["tracked_records"], 2)
        self.assertTrue(family_payload["grounding"]["proof_contract"]["complete"])
        self.assertEqual(family_payload["grounding"]["proof_contract"]["refresh_contract"]["scheduled_refresh"], "refresh_due_records")

    def test_credit_travel_and_alfred_brain_read_canonical_financial_baseline(self):
        Loan.objects.create(
            user=self.user,
            lender="ICICI",
            loan_type="car",
            principal=180000,
            interest_rate=10.5,
            emi=35000,
            tenure_months=12,
            remaining_balance=150000,
            start_date="2026-01-01",
            is_active=True,
            status="active",
        )
        cache.clear()
        recommendation_engine.user_profiles.clear()

        baseline = resolve_canonical_financial_baseline(self.user)
        self.assertEqual(baseline["recurring_emi_burden"], 50000.0)
        self.assertEqual(baseline["fixed_obligations"], 75000.0)
        self.assertEqual(baseline["debt_burden_ratio"], 75.0)
        self.assertEqual(baseline["savings_capacity"], 3000.0)

        from apps.mobility.services.travel_advisor import travel_advisor
        from apps.ml_engine.services.alfred_financial_brain import alfred_brain

        stay_advice = travel_advisor._stay_advice(self.user, per_day_budget=12000, duration_days=1)
        self.assertEqual(stay_advice["tier"], "budget")
        self.assertEqual(stay_advice["affordability_basis"]["savings_capacity"], baseline["savings_capacity"])
        self.assertEqual(stay_advice["affordability_basis"]["debt_burden_ratio"], baseline["debt_burden_ratio"])

        with patch.object(alfred_brain.bank_service, "get_consolidated_view", return_value={"total_balance": baseline["liquid_cash"]}), patch.object(
            alfred_brain.loan_service,
            "calculate_loan_metrics",
            return_value={"debt_to_income_ratio": 1.0},
        ), patch.object(
            alfred_brain.portfolio_service,
            "analyze_portfolio_risk",
            return_value={"total_portfolio_value": 0, "diversification_score": 0},
        ), patch.object(
            alfred_brain.budget_service,
            "suggest_budget",
            return_value={"disposable_income": 999999},
        ), patch.object(
            alfred_brain.budget_service,
            "calculate_daily_affordability",
            return_value={"status": "GOOD"},
        ), patch.object(
            alfred_brain.budget_service,
            "forecast_finances",
            return_value={"forecasts": [{"predicted_savings": 1000}]},
        ), patch.object(
            alfred_brain.portfolio_service,
            "get_market_trends_and_suggestions",
            return_value={"recommendations": []},
        ):
            snapshot = alfred_brain.get_comprehensive_financial_snapshot(self.user)

        self.assertEqual(snapshot["financial_baseline"]["monthly_income"], baseline["monthly_income"])
        self.assertEqual(snapshot["financial_baseline"]["debt_burden_ratio"], baseline["debt_burden_ratio"])
        self.assertIn("High debt burden - consider restructuring", snapshot["health_score"]["contributing_factors"])
        self.assertTrue(any(item["action"] == "High Debt Burden" for item in snapshot["priority_actions"]))


class CanonicalFinancialBaselineEdgeCaseTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user_model = get_user_model()

    def _create_user(self, username: str, *, monthly_income=0, rent_or_emi=0, monthly_income_basis="monthly"):
        return self.user_model.objects.create_user(
            username=username,
            password="Pass12345!",
            monthly_income=monthly_income,
            monthly_income_basis=monthly_income_basis,
            rent_or_emi=rent_or_emi,
        )

    def _expense(self, user, *, amount, month, direction="debit", classification="expense", category="utilities", raw=""):
        return Expense.objects.create(
            user=user,
            amount=amount,
            classification=classification,
            category=category,
            payment_mode="BANK",
            merchant=raw or f"{category} {month}",
            description=raw,
            raw_description=raw,
            transaction_date=date(2026, month, 10),
            direction=direction,
            source="manual",
        )

    def _loan(self, user, *, emi, balance, status="active", active=True, loan_type="personal"):
        return Loan.objects.create(
            user=user,
            lender=f"{loan_type.title()} Bank",
            loan_type=loan_type,
            principal=max(balance, 1),
            interest_rate=10.0,
            emi=emi,
            tenure_months=36,
            remaining_balance=balance,
            start_date="2025-01-01",
            is_active=active,
            status=status,
        )

    def test_income_fallback_order_handles_salary_reported_ctc_and_observed_credits(self):
        salary_user = self._create_user("salary_agrees_with_ctc", monthly_income=960000, monthly_income_basis="annual")
        for month in (1, 2, 3):
            self._expense(salary_user, amount=70000, month=month, direction="credit", category="income", raw="SALARY ACME ANALYTICS")

        salary_baseline = resolve_canonical_financial_baseline(salary_user, reference_date=date(2026, 3, 31))
        self.assertEqual(salary_baseline["monthly_income"], 70000.0)
        self.assertEqual(salary_baseline["annual_income"], 960000.0)
        self.assertEqual(salary_baseline["income_source"], "salary_credits")
        self.assertEqual(salary_baseline["metric_states"]["monthly_income"]["status"], "observed")

        ctc_user = self._create_user("annual_ctc_only", monthly_income=720000, monthly_income_basis="annual")
        ctc_baseline = resolve_canonical_financial_baseline(ctc_user)
        self.assertEqual(ctc_baseline["monthly_income"], 60000.0)
        self.assertEqual(ctc_baseline["annual_income"], 720000.0)
        self.assertEqual(ctc_baseline["income_source"], "reported_annual_ctc")
        self.assertEqual(ctc_baseline["metric_states"]["monthly_income"]["status"], "user-reported")

        observed_user = self._create_user("observed_credit_only")
        for month in (1, 2, 3):
            self._expense(observed_user, amount=42000, month=month, direction="credit", category="income", raw="UPI TRANSFER FAMILY SUPPORT")

        observed_baseline = resolve_canonical_financial_baseline(observed_user, reference_date=date(2026, 3, 31))
        self.assertEqual(observed_baseline["monthly_income"], 42000.0)
        self.assertEqual(observed_baseline["income_source"], "observed_credit_inflow")
        self.assertEqual(observed_baseline["metric_states"]["monthly_income"]["status"], "observed")

    def test_baseline_excludes_transfers_and_review_gated_debits_from_variable_spend(self):
        user = self._create_user("cashflow_treatment_baseline")
        for month in (1, 2, 3):
            self._expense(user, amount=50000, month=month, direction="credit", category="income", raw="SALARY ACME ANALYTICS")
            self._expense(user, amount=90000, month=month, direction="credit", classification="other", category="transfer", raw="FAMILY TRANSFER")
            self._expense(user, amount=10000, month=month, category="food", raw="GROCERIES")
            self._expense(user, amount=2000, month=month, classification="other", category="other", raw="SMALL CASH OUTFLOW")
            self._expense(user, amount=40000, month=month, classification="other", category="transfer", raw="SELF TRANSFER")
            self._expense(user, amount=5000, month=month, classification="other", category="credit_card", raw="CARD PAYMENT")
            self._expense(user, amount=3000, month=month, classification="other", category="investment", raw="SIP INVESTMENT")
            self._expense(user, amount=80000, month=month, category="other", raw="SELF CHQ PAID")

        baseline = resolve_canonical_financial_baseline(user, reference_date=date(2026, 3, 31))
        intelligence = build_financial_intelligence(user)

        self.assertEqual(baseline["monthly_income"], 50000.0)
        self.assertEqual(baseline["observed_average_monthly_inflow"], 50000.0)
        self.assertEqual(baseline["observed_average_monthly_variable_spend"], 12000.0)
        self.assertEqual(baseline["observed_average_monthly_total_outflow"], 20000.0)
        self.assertEqual(baseline["current_month_variable_spend"], 12000.0)
        self.assertEqual(baseline["current_month_total_outflow"], 20000.0)
        self.assertEqual(baseline["savings_capacity"], 38000.0)
        self.assertEqual(intelligence["summary"]["current_month_income"], 50000.0)
        self.assertEqual(intelligence["summary"]["current_month_outflow"], 20000.0)
        self.assertEqual(intelligence["summary"]["current_month_transfer_in"], 90000.0)
        self.assertEqual(intelligence["summary"]["current_month_transfer_out"], 40000.0)
        self.assertEqual(intelligence["summary"]["current_month_review_required"], 80000.0)

    def test_missing_records_and_no_income_are_marked_unavailable(self):
        user = self._create_user("missing_financial_records")
        baseline = resolve_canonical_financial_baseline(user)

        self.assertEqual(baseline["monthly_income"], 0.0)
        self.assertEqual(baseline["fixed_obligations"], 0.0)
        self.assertEqual(baseline["savings_capacity"], 0.0)
        self.assertEqual(baseline["debt_burden_ratio"], 0.0)
        self.assertEqual(baseline["metric_states"]["monthly_income"]["status"], "unavailable")
        self.assertEqual(baseline["metric_states"]["savings_capacity"]["status"], "unavailable")
        self.assertEqual(baseline["metric_states"]["debt_burden_ratio"]["status"], "unavailable")

    def test_rent_multiple_emis_negative_savings_and_zero_liquidity_use_one_formula(self):
        user = self._create_user("negative_savings", monthly_income=720000, rent_or_emi=20000, monthly_income_basis="annual")
        self._loan(user, emi=12000, balance=240000)
        self._loan(user, emi=10000, balance=180000)
        BankAccount.objects.create(
            user=user,
            bank_name="Zero Bank",
            account_number="zero001",
            account_type="savings",
            current_balance=0,
            is_active=True,
        )
        for month in (1, 2, 3):
            self._expense(user, amount=25000, month=month)

        baseline = resolve_canonical_financial_baseline(user)

        self.assertEqual(baseline["monthly_income"], 60000.0)
        self.assertEqual(baseline["recurring_emi_burden"], 22000.0)
        self.assertEqual(baseline["fixed_obligations"], 42000.0)
        self.assertEqual(baseline["essential_monthly_outflow"], 67000.0)
        self.assertEqual(baseline["savings_capacity"], -7000.0)
        self.assertEqual(baseline["debt_burden_ratio"], 70.0)
        self.assertEqual(baseline["liquid_cash"], 0.0)
        self.assertEqual(baseline["liquid_runway_months"], 0.0)

    def test_debt_free_zero_liabilities_and_asset_liability_changes_stay_consistent(self):
        user = self._create_user("debt_free_assets", monthly_income=600000, monthly_income_basis="annual")
        BankAccount.objects.create(
            user=user,
            bank_name="Cash Bank",
            account_number="cash001",
            account_type="savings",
            current_balance=50000,
            is_active=True,
        )
        investment = Investment.objects.create(
            user=user,
            asset_type="mutual_fund",
            asset_name="Index Fund",
            invested_amount=100000,
            current_value=100000,
            annual_return_rate=10,
        )
        baseline = resolve_canonical_financial_baseline(user)
        self.assertEqual(baseline["total_assets"], 150000.0)
        self.assertEqual(baseline["total_liabilities"], 0.0)
        self.assertEqual(baseline["net_worth"], 150000.0)
        self.assertEqual(baseline["metric_states"]["net_worth"]["status"], "derived")

        self._loan(user, emi=15000, balance=300000)
        self._loan(user, emi=0, balance=250000, status="foreclosure_pending", active=False)
        cache.clear()
        high_liability_baseline = resolve_canonical_financial_baseline(user)
        self.assertEqual(high_liability_baseline["pending_foreclosure_balance"], 250000.0)
        self.assertEqual(high_liability_baseline["total_liabilities"], 550000.0)
        self.assertEqual(high_liability_baseline["net_worth"], -400000.0)

        investment.current_value = 300000
        investment.save(update_fields=["current_value"])
        cache.clear()
        changed_baseline = resolve_canonical_financial_baseline(user)
        self.assertEqual(changed_baseline["total_assets"], 350000.0)
        self.assertEqual(changed_baseline["total_liabilities"], 550000.0)
        self.assertEqual(changed_baseline["net_worth"], -200000.0)


def _insight(payload, source_name):
    class DummyInsight:
        def __init__(self):
            self.payload = payload
            self.evidence = {
                "source_name": source_name,
                "source_url": "https://example.com/proof",
                "status": "fresh",
                "stale_after": _future_stale_after(),
            }

    return DummyInsight()


def _future_stale_after():
    return (timezone.now() + timedelta(days=2)).isoformat()


class CareerTimingEvidenceTests(TestCase):
    """Career timing gives a score and go/hold advice only when income, fresh market evidence and a scored job comparison exist."""

    def setUp(self):
        from types import SimpleNamespace
        self.user = get_user_model().objects.create_user("synthetic-career-timing")
        self.profile = SimpleNamespace(role="Synthetic analyst")
        self.analysis = SimpleNamespace(available_fit_score=82)
        fresh = (timezone.now() + timedelta(hours=4)).isoformat()
        self.market = {"risk_score": 20, "evidence": [{"status": "fresh", "stale_after": fresh, "source_url": "https://example.org/synthetic"}]}
        self.baseline = {"monthly_income": 100000.0, "liquid_runway_months": 7.0, "debt_burden_ratio": 20.0}

    def timing(self, *, baseline=None, profile=None, market=None, analysis="scored"):
        with patch("apps.career.views.resolve_canonical_financial_baseline", return_value=self.baseline if baseline is None else baseline):
            return _career_timing_payload(self.user, self.profile if profile is None else None, self.market if market is None else market,
                                          self.analysis if analysis == "scored" else analysis, income_signals={"source_summary": "Synthetic"})

    def test_an_adequately_supported_profile_gets_a_score_window_and_moves(self):
        result = self.timing()
        self.assertEqual((result["readiness_level"], result["moves"][0]["status"]), ("favorable", "go"))
        self.assertGreaterEqual(result["readiness_score"], 72)
        self.assertTrue(result["window_start"] and result["window_end"])
        self.assertNotIn("missing_evidence", result)

    def test_empty_partial_and_stale_evidence_give_no_score_and_no_go(self):
        from types import SimpleNamespace
        stale = {"risk_score": 20, "evidence": [{"status": "fresh", "source_url": "https://example.org/synthetic",
                                                 "stale_after": (timezone.now() - timedelta(hours=1)).isoformat()}]}
        cases = {
            "audit case: nothing recorded": (dict(baseline={}, profile=False, market={}, analysis=None), 3),
            "no income": (dict(baseline={"liquid_runway_months": 9.0}), 1),
            "no role, so the market was never scored": (dict(market=self.market | {"risk_score": 0.0, "measured": False}), 1),
            "market not measured": (dict(market={"evidence": self.market["evidence"]}), 1),
            "market evidence missing": (dict(market={"risk_score": 0.0, "evidence": []}), 1),
            "market evidence stale": (dict(market=stale), 1),
            "no job comparison": (dict(analysis=None), 1),
            "fit score unavailable": (dict(analysis=SimpleNamespace(available_fit_score=None)), 1),
        }
        for name, (changes, count) in cases.items():
            with self.subTest(name):
                result = self.timing(**changes)
                self.assertIsNone(result["readiness_score"])
                self.assertEqual((result["readiness_level"], result["moves"], result["window_start"], result["window_end"]),
                                 ("insufficient_evidence", [], None, None))
                self.assertEqual(len(result["missing_evidence"]), count)
                self.assertIn("cannot judge career timing yet", result["summary"])
                self.assertNotIn("go", [move.get("status") for move in result["moves"]])
                self.assertIn("financial_baseline", result)

    def test_the_career_page_payload_carries_the_insufficient_state_for_a_new_account(self):
        self.client.force_login(self.user)
        offline = {"payload": {"unemployment": {}, "inflation": {}, "market": {}}, "evidence": []}
        with patch("apps.career.views.verified_intelligence.macro_context", return_value=offline):
            data = self.client.get("/api/career/dashboard/").json()
        timing = data["career_timing"]
        self.assertEqual((timing["readiness_score"], timing["readiness_level"], timing["moves"]), (None, "insufficient_evidence", []))
        self.assertTrue(any("no readiness score" in line for line in data["data_pipeline"]["processing"]))
