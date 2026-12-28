"""EPF, PPF, NPS and fixed deposits, the return of all holdings together, and advance tax dates. Synthetic figures only."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.investments.models import Investment, InvestmentInstalment
from apps.investments.services.portfolio_intelligence import portfolio_intelligence_service as portfolio
from apps.investments.services.yearly_return import portfolio_yearly_return
from apps.ml_engine.services import task_bots
from apps.ml_engine.services.tax_optimizer import advance_tax


class DepositTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-deposit-owner"), users.create_user("synthetic-deposit-other")
        self.client.force_login(self.owner)

    def hold(self, kind, value=1000, paid=(), user=None, **fields):
        row = Investment.objects.create(user=user or self.owner, asset_type=kind, asset_name=f"Synthetic {kind}", current_value=value, currency="INR",
                                        **{"invested_amount": sum(amount for _, amount in paid) or value, **fields})
        InvestmentInstalment.objects.bulk_create([InvestmentInstalment(user=row.user, investment=row, paid_on=day, amount=amount) for day, amount in paid])
        return row

    def test_a_deposit_is_saved_with_its_maturity_and_counted_as_debt(self):
        for kind in ("fixed_deposit", "epf", "ppf", "nps"):
            saved = self.client.post("/api/investments/", {"asset_type": kind, "asset_name": "Synthetic", "invested_amount": 100, "current_value": 100, "currency": "INR",
                                                           "matures_on": "2031-04-01"}, content_type="application/json")
            self.assertEqual((saved.status_code, saved.json()["matures_on"]), (201, "2031-04-01"))
        mix = portfolio._portfolio_mix(self.owner)
        self.assertEqual((mix["debt_pct"], mix["unknown_pct"]), (75.0, 25.0))
        self.assertLess(portfolio.analyze_portfolio_risk(self.owner)["risk_score"], 25)

    def test_the_type_is_read_from_a_statement_line(self):
        for line, kind in (("Public Provident Fund Scheme", "ppf"), ("PPF account", "ppf"), ("EPF balance", "epf"), ("NPS Tier 1 scheme E", "nps"), ("Bank Fixed Deposit", "fixed_deposit"),
                           ("Corporate bond", "debt"), ("Synthetic Mutual Fund", "mutual_fund"), ("Snpsys Limited", "equity")):
            self.assertEqual(portfolio._guess_asset_type(line), kind, line)

    def test_a_maturity_is_announced_a_month_before_to_its_owner_only(self):
        self.hold("ppf", matures_on=date(2027, 4, 1))
        self.hold("fixed_deposit", matures_on=date(2027, 6, 1))
        self.hold("fixed_deposit", matures_on=date(2027, 3, 1))
        self.assertEqual([item["title"] for item in task_bots.paperwork(self.owner, date(2027, 3, 10))], ["Synthetic ppf matures 01 Apr 2027"])
        self.assertEqual(task_bots.paperwork(self.other, date(2027, 3, 10)), [])

    def test_all_holdings_together_earn_one_yearly_rate_from_complete_ones_only(self):
        first = self.hold("equity", 1100, [(date(2026, 1, 1), Decimal(1000))], value_date=date(2027, 1, 1))
        second = self.hold("ppf", 3600, [(date(2025, 6, 1), Decimal(3000))], value_date=date(2026, 6, 1))
        missing = self.hold("gold", 9999, value_date=date(2027, 1, 1))
        self.assertEqual(portfolio_yearly_return([first]), {"percent": 10.0, "counted": 1, "of": 1})
        self.assertEqual(portfolio_yearly_return([first, second, missing]), {"percent": 17.5, "counted": 2, "of": 3})
        self.assertEqual(portfolio_yearly_return([missing]), {"percent": None, "counted": 0, "of": 1})
        self.assertEqual(portfolio_yearly_return([]), {"percent": None, "counted": 0, "of": 0})


class AdvanceTaxTests(SimpleTestCase):
    def plan(self, tax, deducted, today=date(2026, 10, 1)):
        return advance_tax(tax, deducted, "2026-27", today)

    def test_four_dates_add_up_to_the_tax_left_after_deduction(self):
        plan = self.plan("100001", Decimal("50000"))
        self.assertEqual([(row["date"], row["total"], row["passed"]) for row in plan["instalments"]],
                         [("2026-06-15", 7500, True), ("2026-09-15", 22500, True), ("2026-12-15", 37501, False), ("2027-03-15", 50001, False)])
        self.assertEqual((plan["status"], sum(row["amount"] for row in plan["instalments"])), ("due", 50001))

    def test_below_the_limit_or_unknown_there_is_no_amount(self):
        for tax, deducted, status in (("59999.99", Decimal(50000), "not_needed"), ("60000", Decimal(50000), "due"), ("100", Decimal(500), "not_needed"), ("60000", None, "unknown")):
            plan = self.plan(tax, deducted)
            self.assertEqual(plan["status"], status)
            self.assertEqual([row["amount"] is None for row in plan["instalments"]], [status != "due"] * 4)


class AdvanceTaxPageTests(TestCase):
    def test_the_page_uses_the_cheaper_regime_and_refuses_a_bad_amount(self):
        self.client.force_login(get_user_model().objects.create_user("synthetic-tax-owner"))
        url = "/api/integrations/tax/overview/?financial_year=2026-27&annual_income=3000000"
        body = self.client.get(url + "&tax_deducted=100000").json()
        cheaper = min(body["regime_comparison"][name]["final_tax"] for name in ("old_regime", "new_regime"))
        self.assertAlmostEqual(float(body["advance_tax"]["left"]), cheaper - 100000, places=2)
        self.assertEqual(float(body["inputs"]["tax_deducted"]), 100000)
        self.assertEqual(self.client.get(url).json()["advance_tax"]["status"], "unknown")
        self.assertEqual(self.client.get(url + "&tax_deducted=-1").status_code, 400)
