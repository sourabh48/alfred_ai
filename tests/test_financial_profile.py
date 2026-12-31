"""FIN2-001: complete financial profile. Hand-checkable synthetic fixtures; no double counting or currency mixing."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.budgets.models import DeclaredItem
from apps.budgets.services.financial_profile import build_profile

TODAY = date(2027, 4, 15)
BASE = {"decimal_amounts": {"monthly_income": "60000.00", "liquid_cash": "120000.00", "recurring_emi_burden": "6000.00",
                            "essential_monthly_outflow": "30000.00", "total_assets": "520000.00", "total_liabilities": "200000.00",
                            "net_worth": "320000.00"},
        "income_source": "salary_credits", "sample_months": 3, "observed_average_monthly_total_outflow": 50000}
SHEET = {"assets": [{"label": "Cash and bank balances", "amount": 120000.0}, {"label": "Investments", "amount": 400000.0}],
         "liabilities": [{"label": "Loans still to pay", "amount": 200000.0}]}


def item(kind, amount, *, payment="0", basis="estimated", currency=None, name=None):
    return DeclaredItem(kind=kind, name=name or kind, amount=Decimal(amount), monthly_payment=Decimal(payment), basis=basis, currency=currency)


def spend(day, category, amount, direction="debit"):
    return SimpleNamespace(pk=None, transaction_date=day, category=category, classification="expense", direction=direction, amount=Decimal(amount))


class FinancialProfileFixtureTests(SimpleTestCase):
    def test_income_kinds_add_up_and_carry_their_labels(self):
        profile = build_profile(BASE, SHEET, [item("rental", "15000"), item("freelance", "5000", basis="actual")], [], today=TODAY)
        income = profile["income"]
        self.assertEqual([(row["kind"], row["basis"]) for row in income["items"]],
                         [("salary", "actual"), ("rental", "estimated"), ("freelance", "actual")])
        self.assertEqual((income["total_monthly"], income["basis"], income["annual_projected"]),
                         (Decimal("80000.00"), "estimated", Decimal("960000.00")))

    def test_ratios_emergency_months_and_runway(self):
        profile = build_profile(BASE, SHEET, [item("bnpl", "9000", payment="3000")], [], today=TODAY)
        ratios = profile["ratios"]
        # (6,000 EMIs + 3,000 BNPL) / 60,000 = 15%; 1,20,000 / 30,000 = 4 months; outflow 53,000 vs income 60,000 is not running down.
        self.assertEqual((ratios["debt_to_income"]["value"], ratios["debt_to_income"]["basis"]), (Decimal("15.0"), "estimated"))
        self.assertEqual(ratios["emergency_months"]["value"], Decimal("4.0"))
        self.assertEqual((ratios["runway_months"]["value"], ratios["runway_months"]["basis"]), ("not_running_down", "projected"))
        burning = build_profile({**BASE, "observed_average_monthly_total_outflow": 90000}, SHEET, [], [], today=TODAY)
        self.assertEqual(burning["ratios"]["runway_months"]["value"], Decimal("4.0"))  # 1,20,000 / (90,000 - 60,000)

    def test_declared_items_are_apart_from_recorded_totals_and_other_currencies_are_not_added(self):
        profile = build_profile(BASE, SHEET, [item("property", "2500000"), item("bnpl", "10000", payment="2000"),
                                              item("rental", "500", currency="USD", name="Flat abroad")], [], today=TODAY)
        self.assertEqual(profile["assets"]["recorded_total"], Decimal("520000.00"))
        self.assertEqual(profile["net_worth"], {"recorded": Decimal("320000.00"), "with_declared": Decimal("2810000.00"),
                                                "basis_recorded": "actual", "basis_with_declared": "estimated"})
        self.assertEqual(profile["left_out"], [{"name": "Flat abroad", "kind": "Rental income", "currency": "USD"}])
        self.assertEqual(profile["income"]["total_monthly"], Decimal("60000.00"))

    def test_no_double_counting_of_observed_income_or_the_home_and_vehicles(self):
        observed = build_profile({**BASE, "income_source": "observed_credit_inflow"}, SHEET, [item("rental", "15000")], [], today=TODAY)
        self.assertEqual(observed["income"]["total_monthly"], Decimal("60000.00"))
        self.assertTrue(any("may already include" in text for text in observed["warnings"]))
        home = build_profile(BASE, {**SHEET, "home_loan_asset_proxy_total": 3000000.0, "vehicle_positions": [{}]},
                             [item("property", "4000000"), item("vehicle", "80000")], [], today=TODAY)
        self.assertEqual(len(home["warnings"]), 2)

    def test_expense_groups_exclude_transfers_loans_cards_and_investments(self):
        rows = [spend(date(2027, 3, 2), "groceries", "6000"), spend(date(2027, 2, 2), "groceries", "4000"), spend(date(2027, 1, 2), "groceries", "2000"), spend(date(2027, 3, 5), "rent", "20000"),
                spend(date(2027, 3, 6), "transfer", "50000"), spend(date(2027, 3, 7), "loan", "6000"), spend(date(2027, 3, 8), "credit_card", "9000"),
                spend(date(2027, 3, 9), "investment", "5000"), spend(date(2027, 3, 10), "food", "1000", direction="credit"),
                spend(date(2027, 4, 1), "food", "99999"), spend(date(2026, 12, 1), "food", "99999")]
        groups = build_profile(BASE, SHEET, [], rows, today=TODAY)["expenses"]
        by_key = {row["key"]: row for row in groups["groups"]}
        # The last three recorded months, as on every page (Jan, Feb, Mar): groceries 12,000 / 3 = 4,000; rent 20,000 / 3 = 6,666.67.
        self.assertEqual((groups["months_sampled"], by_key["household"]["monthly"], by_key["rent"]["monthly"]), (3, Decimal("4000.00"), Decimal("6666.67")))
        self.assertEqual(groups["total_monthly"], Decimal("10666.67"))
        self.assertEqual((by_key["insurance"]["monthly"], by_key["insurance"]["basis"]), (None, "unknown"))

    def test_no_recorded_bank_account_leaves_emergency_months_and_runway_unknown(self):
        ratios = build_profile({**BASE, "metric_states": {"liquid_cash": {"status": "unavailable"}}}, SHEET, [], [], today=TODAY)["ratios"]
        self.assertEqual((ratios["emergency_months"]["value"], ratios["runway_months"]["value"]), (None, None))

    def test_missing_figures_stay_unknown(self):
        empty = build_profile({"decimal_amounts": {}, "sample_months": 0}, {}, [], [], today=TODAY)
        self.assertEqual((empty["income"]["total_monthly"], empty["income"]["basis"]), (None, "unknown"))
        self.assertEqual([empty["ratios"][key]["value"] for key in ("debt_to_income", "emergency_months", "runway_months")], [None, None, None])
        self.assertIsNone(empty["expenses"]["total_monthly"])


class FinancialProfileApiTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("fin2_profile_owner", password="unused-synthetic-pass-1")
        self.other = get_user_model().objects.create_user("fin2_profile_other", password="unused-synthetic-pass-1")
        self.foreign = DeclaredItem.objects.create(user=self.other, kind="rental", name="Not yours", amount="1000")
        self.client.force_login(self.owner)

    def test_declare_read_and_isolation(self):
        response = self.client.post("/api/budgets/declared/", {"kind": "rental", "name": " Flat  rent ", "amount": "15000", "basis": "actual"},
                                    content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["name"], "Flat rent")
        profile = self.client.get("/api/budgets/profile/").json()
        self.assertEqual([row["name"] for row in profile["income"]["items"] if row["kind"] == "rental"], ["Flat rent"])
        self.assertEqual(self.client.get("/api/budgets/declared/").json()[0]["side"], "income")
        self.assertEqual(self.client.get(f"/api/budgets/declared/{self.foreign.pk}/").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/budgets/declared/{self.foreign.pk}/").status_code, 404)
        self.assertTrue(DeclaredItem.objects.filter(pk=self.foreign.pk).exists())

    def test_profile_reads_only_and_bad_input_is_refused(self):
        before = list(DeclaredItem.objects.order_by("id").values())
        self.assertEqual(self.client.get("/api/budgets/profile/").status_code, 200)
        self.assertEqual(list(DeclaredItem.objects.order_by("id").values()), before)
        for body in ({"kind": "rental", "name": "x", "amount": "0"}, {"kind": "rental", "name": "x", "amount": "5", "monthly_payment": "1"},
                     {"kind": "lottery", "name": "x", "amount": "5"}, {"kind": "rental", "name": " ", "amount": "5"}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/api/budgets/declared/", body, content_type="application/json").status_code, 400)
        self.client.logout()
        self.assertIn(self.client.get("/api/budgets/profile/").status_code, (401, 403))
