"""Official-table boundaries, relief ordering and dated tax API regressions."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from alfred_ai.services.public_http import PublicHTTPError, PublicResponse
from apps.integrations.services import verified_intelligence
from apps.integrations.services.verified_intelligence import latest_budget_year
from apps.investments.models import Investment
from apps.loans.models import Loan, LoanPaymentHistory
from apps.ml_engine.services.tax_optimizer import tax_optimizer
from apps.ml_engine.services.tax_policy import (
    POLICY_VERSION, TaxPolicyError, calculate_income_tax, default_financial_year, get_policy, policy_coverage,
)


D = Decimal


class TaxPolicyTests(SimpleTestCase):
    def ordinary(self, income, regime="new", **kwargs):
        return calculate_income_tax(income, regime, income_type="ordinary", **kwargs)

    def test_zero_and_salary_standard_deduction_limited_to_income(self):
        for regime in ("old", "new"):
            for income in (0, 1, 10000):
                with self.subTest(regime=regime, income=income):
                    result = calculate_income_tax(income, regime)
                    self.assertEqual(result["standard_deduction"], income)
                    self.assertEqual(result["taxable_income"], 0)
                    self.assertEqual(result["final_tax"], 0)
                    self.assertEqual(result["cess"], 0)

    def test_all_slab_boundaries_one_rupee_below_exact_and_above(self):
        # Independent cumulative tax values at the published slab boundaries,
        # before rebates/cess. Rates on either side detect boundary drift.
        cases = {
            "old": [(250000, 0, 0, 5), (500000, 12500, 5, 20), (1000000, 112500, 20, 30)],
            "new": [(400000, 0, 0, 5), (800000, 20000, 5, 10), (1200000, 60000, 10, 15),
                    (1600000, 120000, 15, 20), (2000000, 200000, 20, 25), (2400000, 300000, 25, 30)],
        }
        for regime, rows in cases.items():
            for boundary, tax, lower_rate, upper_rate in rows:
                for offset, expected in ((-1, D(tax) - D(lower_rate) / 100),
                                         (0, D(tax)), (1, D(tax) + D(upper_rate) / 100)):
                    with self.subTest(regime=regime, boundary=boundary, offset=offset):
                        self.assertEqual(self.ordinary(boundary + offset, regime)["base_tax"], expected)

    def test_old_rebate_precedes_cess_and_has_no_rebate_marginal_relief(self):
        for income in (499999, 500000):
            result = self.ordinary(income, "old")
            self.assertEqual(result["rebate_87a"], result["base_tax"])
            self.assertEqual(result["cess"], 0)
            self.assertEqual(result["final_tax"], 0)
        result = self.ordinary(500001, "old")
        self.assertEqual(result["rebate_87a"], 0)
        self.assertEqual(result["rebate_marginal_relief"], 0)
        self.assertEqual(result["final_tax"], D("13000.21"))

    def test_new_rebate_and_marginal_relief_before_cess(self):
        for income in (1199999, 1200000):
            result = self.ordinary(income)
            self.assertEqual(result["final_tax"], 0)
            self.assertEqual(result["cess"], 0)
        result = self.ordinary(1200001)
        self.assertEqual(result["base_tax"], D("60000.15"))
        self.assertEqual(result["rebate_marginal_relief"], D("59999.15"))
        self.assertEqual(result["cess"], D("0.04"))
        self.assertEqual(result["final_tax"], D("1.04"))

    def test_official_marginal_relief_examples(self):
        for income, tax_before_cess in ((1210000, 10000), (1225000, 25000), (1250000, 50000)):
            with self.subTest(income=income):
                result = self.ordinary(income)
                self.assertEqual(result["tax_before_cess"], tax_before_cess)
                self.assertEqual(result["final_tax"], D(tax_before_cess) * D("1.04"))
        self.assertEqual(self.ordinary(1270589)["rebate_marginal_relief"], 0)

    def test_salary_and_non_salary_are_distinct(self):
        self.assertEqual(calculate_income_tax(1275000, "new")["final_tax"], 0)
        self.assertEqual(calculate_income_tax(1500000, "new")["final_tax"], 97500)
        self.assertEqual(calculate_income_tax(1500000, "old")["final_tax"], 257400)
        self.assertEqual(self.ordinary(1500000)["final_tax"], 109200)
        self.assertEqual(self.ordinary(1500000)["standard_deduction"], 0)

    def test_surcharge_and_relief_at_all_thresholds(self):
        expected = {
            "old": [(5000000, 1365000), (10000000, 3217500), (20000000, 6951750), (50000000, 19256250)],
            "new": [(5000000, 1123200), (10000000, 2951520), (20000000, 6673680)],
        }
        for regime, rows in expected.items():
            for threshold, final in rows:
                with self.subTest(regime=regime, threshold=threshold):
                    below = self.ordinary(threshold - 1, regime)
                    exact = self.ordinary(threshold, regime)
                    above = self.ordinary(threshold + 1, regime)
                    self.assertEqual(exact["final_tax"], final)
                    self.assertLess(below["final_tax"], exact["final_tax"])
                    self.assertEqual(above["final_tax"], D(final) + D("1.04"))
                    self.assertGreater(above["surcharge_marginal_relief"], 0)
                    self.assertEqual(exact["surcharge_marginal_relief"], 0)

    def test_surcharge_caps_and_cess_after_surcharge(self):
        new = self.ordinary(60000000)
        old = self.ordinary(60000000, "old")
        self.assertEqual(new["surcharge_rate"], D("0.25"))
        self.assertEqual(old["surcharge_rate"], D("0.37"))
        self.assertEqual(new["surcharge_marginal_relief"], 0)
        for regime, expected in (("new", 1578720), ("old", 1844700)):
            self.assertEqual(self.ordinary(6000000, regime)["final_tax"], expected)

    def test_nonresident_does_not_get_rebate_or_rebate_relief(self):
        self.assertEqual(self.ordinary(1200000, resident=False)["final_tax"], 62400)
        self.assertEqual(self.ordinary(1200001, resident=False)["rebate_marginal_relief"], 0)
        self.assertEqual(self.ordinary(500000, "old", resident=False)["final_tax"], 13000)

    def test_age_exemptions_only_for_resident_old_regime(self):
        for age, base in (("under_60", 2500), ("60_to_79", 0), ("80_plus", 0)):
            self.assertEqual(self.ordinary(300000, "old", age_group=age)["base_tax"], base)
        self.assertEqual(self.ordinary(500000, "old", age_group="80_plus")["base_tax"], 0)
        self.assertEqual(self.ordinary(300000, "old", age_group="80_plus", resident=False)["base_tax"], 2500)

    def test_deduction_caps_and_regime_eligibility(self):
        deductions = {"80C": 200000, "80CCD(1B)": 60000, "80CCD(2)": 30000}
        old = calculate_income_tax(2000000, "old", deductions)
        new = calculate_income_tax(2000000, "new", deductions)
        self.assertEqual(old["total_deductions"], 230000)
        self.assertEqual(old["capped_deductions"], {"80C": 50000, "80CCD(1B)": 10000})
        self.assertEqual(new["total_deductions"], 30000)
        self.assertEqual(new["ignored_deductions"], {"80C": 200000, "80CCD(1B)": 60000})
        comparison = tax_optimizer.compare_regimes(2000000, deductions)
        self.assertEqual(comparison["new_regime"]["total_deductions"], 30000)

    def test_unsupported_years_and_mismatch_are_never_substituted(self):
        for options in ({"financial_year": "2024-25"}, {"financial_year": "2027-28"},
                        {"assessment_year": "2025-26"}, {"assessment_year": "2027-28"},
                        {"financial_year": "2025-26", "assessment_year": "2027-28"},
                        {"financial_year": "2026-27", "assessment_year": "2026-27"},
                        {"financial_year": ""}):
            with self.subTest(options=options), self.assertRaises(TaxPolicyError):
                calculate_income_tax(1000000, **options)
        result = calculate_income_tax(1000000, assessment_year="2026-27")
        self.assertEqual(result["financial_year"], "2025-26")

    def test_invalid_income_deductions_and_scope(self):
        for bad in (-1, True, None, "", "bad", "NaN", "Infinity", "-Infinity", "1e1000000", "9" * 100, {}, []):
            with self.subTest(bad=bad), self.assertRaises(TaxPolicyError):
                calculate_income_tax(bad)
        for deductions in ([], {"unknown": 10}, {"80C": -1}, {"80D": "NaN"}):
            with self.subTest(deductions=deductions), self.assertRaises(TaxPolicyError):
                calculate_income_tax(1000000, deductions=deductions)
        for options in ({"regime": "NEW"}, {"special_rate_income": 1}, {"income_type": "capital_gains"},
                        {"resident": "true"}, {"age_group": "unknown"}):
            with self.subTest(options=options), self.assertRaises(TaxPolicyError):
                calculate_income_tax(1000000, **options)

    def test_decimal_values_and_official_policy_metadata(self):
        result = calculate_income_tax("1275000.01", "new")
        self.assertIsInstance(result["base_tax"], Decimal)
        self.assertEqual(result["final_tax"], D("0.01"))
        self.assertEqual(result["policy"]["version"], "india-ordinary-income-2026-27-v1")
        self.assertEqual(result["policy"]["verified_at"], "2026-11-06")
        self.assertEqual(calculate_income_tax(1, financial_year="2025-26")["policy"]["version"], POLICY_VERSION)
        self.assertEqual(result["policy"]["freshness"], "STATIC_REFERENCE")
        self.assertEqual(get_policy("new").metadata()["rebate_limit"], 60000)


class TaxYear202627Tests(SimpleTestCase):
    """Tax year 2026-27 under the Income-tax Act, 2025 and the enacted Finance Act, 2026."""

    def test_every_figure_matches_the_enacted_texts_and_previous_year(self):
        # Finance Act 2026 s.3 kept the slabs, surcharge and 4% cess; the 2025 Act kept the
        # s.156 rebates, s.19 standard deductions and Chapter VIII caps.
        for regime in ("old", "new"):
            previous, current = get_policy(regime, financial_year="2025-26"), get_policy(regime, financial_year="2026-27")
            for field in ("slabs", "standard_deduction", "rebate_threshold", "rebate_limit", "rebate_marginal_relief",
                          "surcharge_bands", "deduction_limits", "cess_rate"):
                with self.subTest(regime=regime, field=field):
                    self.assertEqual(getattr(current, field), getattr(previous, field))
            self.assertIsNone(current.assessment_year)
            self.assertEqual(current.act, "Income-tax Act, 2025")
        sections = get_policy("new", financial_year="2026-27").metadata()["legal_sections"]
        self.assertEqual((sections["rebate"], sections["new_regime"], sections["80C"]), ("156", "202", "123 (Schedule XV)"))

    def test_published_examples_hold_for_tax_year_2026_27(self):
        # FAQ Budget 2026 (Rates of Income-tax Q.6-Q.11) worked examples.
        cases = ((1200000, 0), (1210000, 10000), (1250000, 50000), (1270588, 70588))
        for income, tax in cases:
            with self.subTest(income=income):
                result = calculate_income_tax(income, "new", income_type="ordinary", financial_year="2026-27")
                self.assertEqual(result["tax_before_cess"], tax)
        self.assertEqual(calculate_income_tax(1275000, "new", financial_year="2026-27")["final_tax"], 0)
        old = calculate_income_tax(500001, "old", income_type="ordinary", financial_year="2026-27")
        self.assertEqual(old["final_tax"], D("13000.21"))
        senior = calculate_income_tax(1000000, "old", income_type="ordinary", financial_year="2026-27", age_group="60_to_79")
        self.assertEqual(senior["base_tax"], 110000)

    def test_default_year_follows_the_date_and_never_invents_rules(self):
        self.assertEqual(default_financial_year(date(2026, 3, 31)), "2025-26")
        self.assertEqual(default_financial_year(date(2026, 4, 1)), "2026-27")
        self.assertEqual(default_financial_year(date(2027, 4, 1)), "2026-27")  # 2027-28 unverified

    def test_coverage_warns_after_budget_day_and_when_a_year_starts_unverified(self):
        quiet = policy_coverage(date(2026, 11, 6))
        self.assertEqual((quiet["status"], quiet["notice"]), ("CURRENT", ""))
        self.assertIn("tax year 2025-26", quiet["filing_hint"])
        self.assertEqual(quiet["filing_year"], "2025-26")
        self.assertEqual(policy_coverage(date(2027, 1, 31))["status"], "CURRENT")
        budget = policy_coverage(date(2027, 2, 1))
        self.assertEqual(budget["status"], "NEXT_BUDGET_UNVERIFIED")
        self.assertIn("2027-28", budget["notice"])
        self.assertIn("2026-27 rules", budget["notice"])
        self.assertIn("Correcting your return for tax year 2025-26", budget["filing_hint"])
        self.assertEqual(budget["filing_year"], "2025-26")
        started = policy_coverage(date(2027, 4, 1))
        self.assertEqual(started["status"], "CURRENT_YEAR_UNVERIFIED")
        self.assertIn("Tax year 2027-28 has started", started["notice"])
        self.assertIn("tax year 2026-27", started["filing_hint"])
        self.assertEqual(policy_coverage(date(2026, 2, 1))["status"], "CURRENT")  # 2026-27 is verified

    def test_budget_year_is_read_only_from_plausible_budget_labels(self):
        page = "Budget 2024-25 | Union Budget 2026-2027 | Budget 2025–26 | Budget 2026-29 | Budget 2031-32"
        self.assertEqual(latest_budget_year(page, 2026), "2026-27")
        self.assertEqual(latest_budget_year(page + " Budget 2027-2028", 2027), "2027-28")
        self.assertEqual(latest_budget_year("No year here", 2026), "")

    def test_published_budget_raises_a_notice_but_never_changes_rules(self):
        check = {"latest_budget_year": "2027-28", "checked_at": "2027-02-02T01:45:00+00:00"}
        published = policy_coverage(date(2027, 2, 2), check)
        self.assertEqual(published["status"], "NEW_BUDGET_PUBLISHED")
        self.assertIn("lists Budget 2027-28", published["notice"])
        self.assertIn("still use the 2026-27 rules", published["notice"])
        self.assertEqual(published["budget_check"], check)
        started = policy_coverage(date(2027, 4, 1), check)
        self.assertEqual(started["status"], "CURRENT_YEAR_UNVERIFIED")
        self.assertIn("Tax year 2027-28 has started", started["notice"])
        same = policy_coverage(date(2026, 11, 6), {"latest_budget_year": "2026-27"})
        self.assertEqual((same["status"], same["notice"]), ("CURRENT", ""))
        self.assertEqual(default_financial_year(date(2027, 4, 1)), "2026-27")


class TaxOverviewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(username="tax-policy-user", monthly_income=200000)
        self.client.force_login(self.user)
        self.url = "/api/integrations/tax/overview/"

    def tearDown(self):
        cache.clear()

    def test_api_keeps_comparison_and_savings_on_same_income_and_year(self):
        # First-time reference creation changes the existing dashboard revision.
        # Seed those local references before testing reuse of a stable revision.
        verified_intelligence.tax_regime_reference()
        verified_intelligence.nps_tax_reference()
        verified_intelligence.ppf_reference()
        response = self.client.get(self.url, {"annual_income": "1500000", "financial_year": "2025-26"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["regime_comparison"]["new_regime"]["final_tax"], 97500)
        self.assertEqual(data["tax_savings"]["current_tax"], data["regime_comparison"]["old_regime"]["final_tax"])
        self.assertEqual(data["inputs"]["assessment_year"], "2026-27")
        self.assertEqual(data["tax_policy"]["freshness"], "STATIC_REFERENCE")
        cached = self.client.get(self.url, {"annual_income": "1500000", "financial_year": "2025-26"}).json()
        self.assertTrue(cached["_materialized"]["cached"])
        self.assertEqual(cached["regime_comparison"], data["regime_comparison"])

    def test_savings_use_the_persons_own_slab_and_hra_needs_their_own_figures(self):
        """Audit 2026-12-22: every step claimed 30%, even for someone who pays no tax, and HRA came from invented salary parts."""
        year = {"financial_year": "2025-26"}
        low = self.client.get(self.url, {"annual_income": "450000", **year}).json()  # the rebate already takes this tax to zero
        self.assertEqual(low["tax_savings"]["current_tax"], 0)
        self.assertEqual(low["tax_savings"]["action_plan"], [])
        self.assertEqual(low["hra"], {"status": "unavailable", "missing": ["monthly basic", "monthly HRA", "monthly rent"]})
        self.assertIsNone(low["inputs"]["basic_salary"])
        middle = self.client.get(self.url, {"annual_income": "900000", **year, "basic_salary": "30000", "hra_received": "12000", "rent_paid": "13000"}).json()
        # HRA: least of 1,44,000 received, 1,80,000 (half of basic), and 1,56,000 - 36,000 = 1,20,000. 20.8% of that is 24,960.
        self.assertEqual((middle["hra"]["hra_exemption"], middle["hra"]["tax_saved"]), (120000, 24960))
        self.assertEqual(self.client.get(self.url, {"annual_income": "900000", "basic_salary": "", "hra_received": "", "rent_paid": ""}).status_code, 200)

    def test_no_step_is_suggested_when_the_new_regime_stays_cheaper(self):
        """Critic C-01: steps were priced on the old regime alone, so people were told to spend money that saves nothing."""
        for income, new, old_after in (("1200000", 0, 91000), ("1500000", 97500, 171600), ("2500000", 319800, 483600)):
            with self.subTest(income=income):
                savings = self.client.get(self.url, {"annual_income": income, "financial_year": "2026-27"}).json()["tax_savings"]
                self.assertEqual((savings["new_regime_tax"], savings["optimized_tax"]), (new, old_after))
                self.assertEqual((savings["potential_savings"], savings["required_investment"], savings["action_plan"]), (0, 0, []))
                self.assertIn("Nothing here beats the new rules", savings["message"])
                self.assertNotIn("expected", str(savings))  # no promised returns

    def test_steps_are_priced_against_the_cheaper_regime_when_the_old_one_can_win(self):
        def plan(income, **deductions):
            return tax_optimizer.suggest_tax_saving_investments(self.user, annual_income=income, deductions=deductions, financial_year="2026-27")
        # Old regime now 3,51,000, new 3,19,800, old after every step 2,65,200: the real gain is 54,600, not 85,800.
        behind = plan(2500000, HRA=500000, **{"24B": 200000})
        self.assertEqual((behind["current_tax"], behind["new_regime_tax"], behind["optimized_tax"]), (351000, 319800, 265200))
        self.assertEqual((behind["potential_savings"], behind["required_investment"]), (54600, 275000))
        self.assertEqual([(step["section"], step["amount"], step["tax_benefit"]) for step in behind["action_plan"]],
                         [("80C", 150000, 46800), ("80CCD(1B)", 50000, 15600), ("80D", 75000, 23400)])
        self.assertIn("₹54,600.00 less", behind["message"])
        # The old regime already wins: the gain is measured from it.
        ahead = plan(2500000, HRA=800000, **{"24B": 200000, "80C": 150000})
        self.assertEqual((ahead["current_tax"], ahead["potential_savings"]), (210600, 39000))
        self.assertEqual([step["section"] for step in ahead["action_plan"]], ["80CCD(1B)", "80D"])
        # The first two steps already take the tax to zero, so health cover is not sold as a saving.
        zero = plan(1400000, HRA=450000, **{"24B": 200000})
        self.assertEqual((zero["optimized_tax"], zero["potential_savings"], [step["section"] for step in zero["action_plan"]]),
                         (0, 54600, ["80C", "80CCD(1B)"]))
        # Every limit already used: nothing more to do, and no claim that the new regime is better.
        full = plan(2500000, HRA=800000, **{"24B": 200000, "80C": 150000, "80CCD(1B)": 50000, "80D": 75000})
        self.assertEqual((full["action_plan"], full["potential_savings"]), ([], 0))
        self.assertIn("old rules already cost less", full["message"])

    def test_the_hra_exemption_counts_for_the_old_regime_only(self):
        """The page worked out the exemption but left it out of the comparison and the steps, so the old regime looked worse than it is."""
        year = {"annual_income": "2500000", "financial_year": "2026-27", "qualified_home_loan_interest": "200000"}
        salary = {"basic_salary": "100000", "hra_received": "50000", "metro": "true"}
        taxes = lambda data: tuple(data["regime_comparison"][name]["final_tax"] for name in ("old_regime", "new_regime"))
        without = self.client.get(self.url, {**year, **salary}).json()  # rent is unknown: named, never guessed
        self.assertEqual((without["hra"], taxes(without)), ({"status": "unavailable", "missing": ["monthly rent"]}, (507000, 319800)))
        # Rent 6,00,000 less a tenth of basic 1,20,000 is 4,80,000, the least of the three. Old regime: tax on 17,70,000.
        counted = self.client.get(self.url, {**year, **salary, "rent_paid": "50000"}).json()
        self.assertEqual((counted["hra"]["hra_exemption"], counted["hra"]["tax_saved"], taxes(counted)), (480000, 149760, (357240, 319800)))
        self.assertEqual(counted["deductions"], {"24B": 200000})
        self.assertEqual((counted["tax_savings"]["current_tax"], counted["tax_savings"]["optimized_tax"], counted["tax_savings"]["potential_savings"]),
                         (357240, 271440, 48360))
        # The housing cost in the profile may be a home loan EMI: it fills the form, but a cleared rent stays unknown.
        type(self.user).objects.filter(pk=self.user.pk).update(rent_or_emi=50000)
        self.assertEqual(self.client.get(self.url, {**year}).json()["inputs"]["rent_paid"], 50000)
        self.assertIsNone(self.client.get(self.url, {**year, "rent_paid": ""}).json()["inputs"]["rent_paid"])  # not the answer kept for the first opening
        cleared = self.client.get(self.url, {**year, **salary, "rent_paid": ""}).json()
        self.assertEqual((cleared["hra"]["missing"], cleared["inputs"]["rent_paid"], taxes(cleared)), (["monthly rent"], None, (507000, 319800)))
        # With 80C used as well the old regime is cheaper, and advance tax follows it.
        ahead = self.client.get(self.url, {**year, **salary, "rent_paid": "50000", "qualified_80c": "150000", "tax_deducted": "0"}).json()
        self.assertEqual((ahead["regime_comparison"]["recommendation"], taxes(ahead)), ("old", (310440, 319800)))
        self.assertEqual((ahead["tax_savings"]["potential_savings"], ahead["advance_tax"]["left"]), (39000, 310440))

    def test_the_city_list_for_half_of_basic_follows_the_year(self):
        """Rule 2A of 1962 names four cities; rule 279 of 2026 adds Bengaluru, Hyderabad, Pune and Ahmedabad from 1 April 2026."""
        for city, before, after in (("Mumbai", True, True), ("Pune", False, True), ("Ahmedabad", False, True), ("Bengaluru", False, True), ("Jaipur", False, False)):
            type(self.user).objects.filter(pk=self.user.pk).update(city=city)
            for year, expected in (("2025-26", before), ("2026-27", after)):
                with self.subTest(city=city, year=year):
                    self.assertIs(self.client.get(self.url, {"financial_year": year}).json()["inputs"]["metro"], expected)

    def test_the_hra_exemption_is_exact_to_the_paisa(self):
        result = tax_optimizer.calculate_hra_exemption(Decimal("33333.33"), Decimal("20000.10"), Decimal("30000.05"), False)
        self.assertEqual((result["hra_exemption"], result["taxable_hra"], result["monthly_exemption"]),
                         (Decimal("159999.98"), Decimal("80001.22"), Decimal("13333.33")))
        self.assertEqual(tax_optimizer.calculate_hra_exemption(Decimal(50000), Decimal(10000), Decimal(5000))["hra_exemption"], 0)

    def test_invalid_requests_return_400_even_after_valid_cached_request(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        for params in ({"annual_income": "NaN"}, {"annual_income": "-1"}, {"annual_income": "bad"},
                       {"rent_paid": "Infinity"}, {"annual_income": ""}, {"financial_year": "2024-25"},
                       {"financial_year": "2027-28"}, {"assessment_year": "2027-28"}):
            with self.subTest(params=params):
                response = self.client.get(self.url, params)
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json())

    def test_assessment_year_selection_and_default_are_explicit(self):
        data = self.client.get(self.url, {"assessment_year": "2026-27"}).json()
        self.assertEqual(data["tax_policy"]["financial_year"], "2025-26")
        self.assertEqual(data["inputs"]["financial_year"], "2025-26")
        current = self.client.get(self.url, {"financial_year": "2026-27"}).json()
        self.assertEqual(current["tax_policy"]["act"], "Income-tax Act, 2025")
        self.assertIsNone(current["inputs"]["assessment_year"])
        self.assertIn(current["tax_policy_coverage"]["status"],
                      ("CURRENT", "NEXT_BUDGET_UNVERIFIED", "CURRENT_YEAR_UNVERIFIED"))

    def test_recorded_payments_use_selected_year_without_inferred_eligibility(self):
        loan = Loan.objects.create(user=self.user, loan_type="home", lender="Test", principal=1000000,
                                   interest_rate=8, emi=10000, tenure_months=120, remaining_balance=900000,
                                   start_date=date(2025, 4, 1))
        for payment_date, principal in ((date(2025, 4, 1), 10000), (date(2026, 3, 31), 20000),
                                        (date(2026, 4, 1), 90000)):
            LoanPaymentHistory.objects.create(loan=loan, payment_date=payment_date, amount=principal,
                                               principal_component=principal, match_status="matched")
        data = self.client.get(self.url, {"financial_year": "2025-26"}).json()
        self.assertEqual(data["home_loan"], {"principal_paid": 30000, "interest_paid": 0})
        self.assertEqual(data["deductions"], {})

    def test_only_confirmed_deductions_affect_tax_estimates(self):
        holding = Investment.objects.create(
            user=self.user, asset_type="mutual_fund", asset_name="ELSS Growth Fund",
            invested_amount=120000, current_value=150000,
        )
        Investment.objects.filter(pk=holding.pk).update(created_at=timezone.make_aware(
            timezone.datetime(2018, 1, 1),
        ))
        Loan.objects.create(
            user=self.user, loan_type="home", lender="Test", principal=6000000, interest_rate=8,
            emi=80000, tenure_months=120, remaining_balance=5000000, start_date=date(2025, 4, 1),
        )
        params = {"annual_income": "1500000", "financial_year": "2025-26"}
        baseline = self.client.get(self.url, params).json()
        self.assertEqual(baseline["deductions"], {})
        self.assertEqual(baseline["regime_comparison"]["old_regime"]["final_tax"], 257400)
        self.assertIsNone(baseline["home_loan"])

        confirmed = self.client.get(self.url, {
            **params, "qualified_80c": "10000.50", "qualified_home_loan_interest": "20000",
        }).json()
        self.assertEqual(confirmed["deductions"], {"80C": 10000.50, "24B": 20000})
        self.assertEqual(confirmed["regime_comparison"]["old_regime"]["total_deductions"], 30000.50)
        self.assertEqual(confirmed["tax_savings"]["current_tax"],
                         confirmed["regime_comparison"]["old_regime"]["final_tax"])
        self.assertEqual(self.client.get(self.url, {**params, "qualified_80c": "NaN"}).status_code, 400)
        self.assertEqual(self.client.get(self.url, params).json()["deductions"], {})

    def test_reference_uses_versioned_rules_and_refresh_does_not_change_rule_date(self):
        from apps.integrations.models import VerifiedExternalInsight

        legacy = VerifiedExternalInsight.objects.create(
            scope="tax", cache_key="india-income-tax-regimes", title="Previous rules",
            source_name="Income Tax Department", source_url="https://www.incometax.gov.in/iec/foportal/",
            payload={"new_regime_basic_exemption": 300000}, status="stale", stale_after=timezone.now(),
        )
        result = verified_intelligence.tax_regime_reference()
        self.assertEqual(result.payload["new_regime_basic_exemption"], 400000)
        record = VerifiedExternalInsight.objects.get(cache_key=f"india-income-tax-regimes:{POLICY_VERSION}")
        self.assertEqual(verified_intelligence._refresh_record(record), "refreshed")
        record.refresh_from_db()
        self.assertEqual(record.payload["rules_verified_at"], "2026-10-01")
        legacy.refresh_from_db()
        self.assertFalse(legacy.is_active)
        self.assertEqual(legacy.payload["new_regime_basic_exemption"], 300000)

    @patch("apps.integrations.services.verified_intelligence.public_http.request")
    def test_budget_check_is_stored_shown_and_notice_only(self, request):
        self.assertIsNone(self.client.get(self.url).json()["tax_policy_coverage"]["budget_check"])
        request.side_effect = PublicHTTPError("timeout")
        verified_intelligence.budget_publication_check()
        self.assertIsNone(verified_intelligence.stored_budget_publication())
        page = PublicResponse(b"<h1>Union Budget 2099-2100</h1><p>Budget 2027-2028</p>", "text/html")
        request.side_effect = lambda method, url, **kwargs: PublicResponse(b"", "text/html", 404) if url.endswith("/robots.txt") else page
        result = verified_intelligence.budget_publication_check(force=True)
        self.assertEqual(result.payload["latest_budget_year"], "2027-28")
        self.assertEqual(request.call_args.args[1], "https://www.indiabudget.gov.in/")
        cache.clear()
        data = self.client.get(self.url, {"financial_year": "2026-27"}).json()
        coverage = data["tax_policy_coverage"]
        self.assertEqual(coverage["status"], "NEW_BUDGET_PUBLISHED")
        self.assertEqual(coverage["budget_check"]["latest_budget_year"], "2027-28")
        self.assertEqual(data["tax_policy"]["financial_year"], "2026-27")
        self.assertEqual(data["regime_comparison"]["new_regime"]["final_tax"],
                         self.client.get(self.url, {"financial_year": "2025-26"}).json()["regime_comparison"]["new_regime"]["final_tax"])

    @patch("apps.integrations.services.verified_intelligence.public_http.request")
    def test_budget_check_respects_robots_txt(self, request):
        request.return_value = PublicResponse(b"User-agent: AlfredAI\nDisallow: /", "text/plain")
        verified_intelligence.budget_publication_check(force=True)
        self.assertIsNone(verified_intelligence.stored_budget_publication())
        self.assertEqual([c.args[1] for c in request.call_args_list], ["https://www.indiabudget.gov.in/robots.txt"])

    def test_other_users_income_is_not_reused(self):
        self.client.get(self.url)
        other = get_user_model().objects.create_user(username="other-tax-policy", monthly_income=10000)
        self.client.force_login(other)
        data = self.client.get(self.url).json()
        self.assertEqual(data["regime_comparison"]["new_regime"]["final_tax"], 0)

    def test_anonymous_access_requires_authentication(self):
        self.client.logout()
        self.assertIn(self.client.get(self.url).status_code, (401, 403))
