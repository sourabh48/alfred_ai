from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from apps.expenses.models import Expense


class ExpenseTimelineWindowTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(
            username="expense_window_user",
            password="Pass12345!",
        )
        self.client = Client()
        self.client.force_login(self.user)

        Expense.objects.create(
            user=self.user,
            amount=1000,
            classification="expense",
            category="food",
            payment_mode="UPI",
            merchant="Swiggy",
            description="Comfort dinner",
            raw_description="Comfort dinner",
            transaction_date=date(2026, 2, 5),
            direction="debit",
            source="manual",
            is_emotional=True,
            model_confidence=0.86,
        )
        Expense.objects.create(
            user=self.user,
            amount=4000,
            classification="expense",
            category="shopping",
            payment_mode="CARD",
            merchant="Myntra",
            description="Sale purchase",
            raw_description="Sale purchase",
            transaction_date=date(2026, 3, 10),
            direction="debit",
            source="manual",
            is_emotional=True,
            model_confidence=0.88,
        )
        Expense.objects.create(
            user=self.user,
            amount=1500,
            classification="other",
            category="other",
            payment_mode="BANK",
            merchant="Transfer",
            description="Other outflow",
            raw_description="Other outflow",
            transaction_date=date(2026, 3, 11),
            direction="debit",
            source="manual",
        )
        Expense.objects.create(
            user=self.user,
            amount=25000,
            classification="other",
            category="income",
            payment_mode="BANK",
            merchant="Employer",
            description="Salary",
            raw_description="Salary",
            transaction_date=date(2026, 3, 2),
            direction="credit",
            source="manual",
        )

    def test_timeline_returns_monthly_window_and_unwanted_spend_lane(self):
        response = self.client.get("/api/expenses/timeline/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()

        self.assertEqual(payload["monthly_window"]["reference_month"], "Mar 2026")
        self.assertEqual(payload["monthly_window"]["previous_month"], "Feb 2026")
        self.assertEqual(payload["monthly_window"]["current"]["outflow_total"], 5500.0)
        self.assertEqual(payload["monthly_window"]["current"]["income_total"], 25000.0)
        self.assertEqual(payload["monthly_window"]["current"]["unwanted_total"], 4000.0)
        self.assertEqual(payload["monthly_window"]["previous"]["outflow_total"], 1000.0)
        self.assertEqual(payload["monthly_window"]["window"][-1]["label"], "Mar 2026")

        self.assertEqual(payload["summary"]["unwanted_total"], 5000.0)
        self.assertEqual(payload["summary"]["unwanted_count"], 2)
        self.assertEqual(payload["unwanted_expenses"]["current_month_total"], 4000.0)
        self.assertAlmostEqual(payload["unwanted_expenses"]["current_month_ratio"], 72.7, places=1)
        self.assertEqual(payload["unwanted_expenses"]["overall_total"], 5000.0)
        self.assertEqual(payload["unwanted_expenses"]["emotional_total"], 5000.0)
        self.assertEqual(payload["unwanted_expenses"]["discretionary_total"], 5000.0)
        self.assertEqual(payload["unwanted_expenses"]["top_categories"][0]["label"], "Shopping")
        self.assertEqual(payload["unwanted_expenses"]["items"][0]["merchant"], "Myntra")
        self.assertEqual(payload["unwanted_expenses"]["items"][0]["signal"], "Impulse buy on an extra")
        self.assertEqual(payload["timeline_meta"]["total_matching_count"], 4)
        self.assertEqual(payload["timeline_meta"]["visible_count"], 4)
        self.assertEqual(payload["timeline_meta"]["filtered_expense_total"], 5000.0)
        self.assertEqual(payload["timeline_meta"]["filtered_loan_total"], 0.0)
        self.assertEqual(payload["timeline_meta"]["filtered_other_total"], 1500.0)
        self.assertEqual(payload["timeline_meta"]["filtered_outflow_total"], 6500.0)
        self.assertEqual(payload["timeline_meta"]["filtered_credit_total"], 25000.0)

    def test_timeline_filters_by_query_and_transaction_id(self):
        target = Expense.objects.get(merchant="Myntra")

        response = self.client.get("/api/expenses/timeline/?q=myntra")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["timeline_meta"]["total_matching_count"], 1)
        self.assertEqual(payload["timeline_meta"]["filtered_expense_total"], 4000.0)
        self.assertEqual(payload["timeline_meta"]["filtered_outflow_total"], 4000.0)
        self.assertEqual(payload["timeline"][0]["items"][0]["merchant"], "Myntra")

        response = self.client.get(f"/api/expenses/timeline/?transaction_id={target.id}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["timeline_meta"]["transaction_id"], str(target.id))
        self.assertEqual(payload["timeline_meta"]["total_matching_count"], 1)
        self.assertEqual(payload["timeline"][0]["items"][0]["id"], target.id)

    def test_timeline_meta_breaks_out_mixed_filtered_totals(self):
        response = self.client.get("/api/expenses/timeline/?q=outflow")

        self.assertEqual(response.status_code, 200)
        payload = response.json()

        self.assertEqual(payload["timeline_meta"]["total_matching_count"], 1)
        self.assertEqual(payload["timeline_meta"]["filtered_expense_total"], 0.0)
        self.assertEqual(payload["timeline_meta"]["filtered_loan_total"], 0.0)
        self.assertEqual(payload["timeline_meta"]["filtered_other_total"], 1500.0)
        self.assertEqual(payload["timeline_meta"]["filtered_outflow_total"], 1500.0)
        self.assertEqual(payload["timeline_meta"]["filtered_credit_total"], 0.0)

    def test_timeline_cashflow_excludes_transfers_and_review_gates_large_other_debits(self):
        Expense.objects.create(
            user=self.user,
            amount=60000,
            classification="other",
            category="transfer",
            payment_mode="BANK",
            merchant="Family transfer",
            description="Transfer from family",
            raw_description="TRANSFER FROM FAMILY",
            transaction_date=date(2026, 3, 12),
            direction="credit",
            source="manual",
        )
        Expense.objects.create(
            user=self.user,
            amount=10000,
            classification="other",
            category="transfer",
            payment_mode="BANK",
            merchant="Self transfer",
            description="Transfer to own account",
            raw_description="TRANSFER TO OWN ACCOUNT",
            transaction_date=date(2026, 3, 12),
            direction="debit",
            source="manual",
        )
        Expense.objects.create(
            user=self.user,
            amount=20000,
            classification="other",
            category="credit_card",
            payment_mode="BANK",
            merchant="Card payment",
            description="Credit card settlement",
            raw_description="CREDIT CARD SETTLEMENT",
            transaction_date=date(2026, 3, 13),
            direction="debit",
            source="manual",
        )
        Expense.objects.create(
            user=self.user,
            amount=5000,
            classification="other",
            category="investment",
            payment_mode="BANK",
            merchant="Mutual fund",
            description="SIP",
            raw_description="SIP",
            transaction_date=date(2026, 3, 14),
            direction="debit",
            source="manual",
        )
        Expense.objects.create(
            user=self.user,
            amount=7000,
            classification="loan",
            category="loan",
            payment_mode="BANK",
            merchant="Loan EMI",
            description="EMI",
            raw_description="EMI",
            transaction_date=date(2026, 3, 15),
            direction="debit",
            source="manual",
        )
        Expense.objects.create(
            user=self.user,
            amount=80000,
            classification="expense",
            category="other",
            payment_mode="BANK",
            merchant="Self cheque",
            description="Self Chq Paid",
            raw_description="SELF CHQ PAID",
            transaction_date=date(2026, 3, 16),
            direction="debit",
            source="manual",
        )

        response = self.client.get("/api/expenses/timeline/")

        self.assertEqual(response.status_code, 200)
        current = response.json()["monthly_window"]["current"]
        self.assertEqual(current["income_total"], 25000.0)
        self.assertEqual(current["bank_credit_total"], 85000.0)
        self.assertEqual(current["transfer_in_total"], 60000.0)
        self.assertEqual(current["transfer_out_total"], 10000.0)
        self.assertEqual(current["expense_total"], 4000.0)
        self.assertEqual(current["other_total"], 1500.0)
        self.assertEqual(current["loan_total"], 7000.0)
        self.assertEqual(current["credit_card_payment_total"], 20000.0)
        self.assertEqual(current["investment_total"], 5000.0)
        self.assertEqual(current["review_required_total"], 80000.0)
        self.assertEqual(current["bank_debit_total"], 127500.0)
        self.assertEqual(current["outflow_total"], 37500.0)
        self.assertEqual(current["net_total"], -12500.0)
        # Audit V1: the filtered breakdown the page shows has every part of the outflow total, so the parts add up.
        meta = response.json()["timeline_meta"]
        parts = ("expense", "loan", "other", "investment", "card_payment")
        self.assertEqual((meta["filtered_investment_total"], meta["filtered_card_payment_total"]), (5000.0, 20000.0))
        self.assertEqual(sum(meta[f"filtered_{part}_total"] for part in parts), meta["filtered_outflow_total"])

    def test_groceries_are_essential_not_spending_you_could_cut(self):
        Expense.objects.create(user=self.user, amount=3000, classification="expense", category="groceries", payment_mode="UPI",
                               merchant="Synthetic Grocer", description="Weekly groceries", transaction_date=date(2026, 3, 12),
                               direction="debit", source="manual")
        unwanted = self.client.get("/api/expenses/timeline/").json()["unwanted_expenses"]
        self.assertEqual((unwanted["overall_total"], unwanted["count"]), (5000.0, 2))
        self.assertNotIn("Synthetic Grocer", [item["merchant"] for item in unwanted["items"]])

    def test_date_range_limits_rows_and_server_totals_and_refuses_bad_ranges(self):
        march = self.client.get("/api/expenses/timeline/?date_from=2026-03-01&date_to=2026-03-31").json()["timeline_meta"]
        self.assertEqual((march["date_from"], march["date_to"]), ("2026-03-01", "2026-03-31"))
        self.assertEqual(march["filtered_expense_total"], 4000.0)  # the February dinner is outside the range
        february = self.client.get("/api/expenses/timeline/?date_to=2026-02-28").json()["timeline_meta"]
        self.assertEqual((february["total_matching_count"], february["filtered_expense_total"]), (1, 1000.0))
        everything = self.client.get("/api/expenses/timeline/").json()["timeline_meta"]
        self.assertEqual(everything["filtered_expense_total"], 5000.0)
        for query, field in (("date_from=2026-13-01", "date_from"), ("date_from=2026-03-31&date_to=2026-03-01", "date_to")):
            response = self.client.get(f"/api/expenses/timeline/?{query}")
            self.assertEqual(response.status_code, 400, query)
            self.assertIn(field, response.json())

    def test_csv_export_keeps_only_the_chosen_dates_and_names_them(self):
        response = self.client.get("/api/expenses/export/?date_from=2026-03-01&date_to=2026-03-31")
        self.assertEqual(response.status_code, 200)
        self.assertIn('filename="alfred-expenses-2026-03-01-2026-03-31.csv"', response["Content-Disposition"])
        rows = b"".join(response.streaming_content).decode().strip().splitlines()[1:]
        self.assertTrue(rows and all(",2026-03-" in row for row in rows), rows)
        self.assertFalse(any("Swiggy" in row for row in rows))
        self.assertEqual(self.client.get("/api/expenses/export/?date_to=nope").status_code, 400)

    def test_show_more_pages_continue_and_a_split_day_keeps_its_whole_total(self):
        for index in range(12):
            Expense.objects.create(user=self.user, amount=100, classification="expense", category="food", payment_mode="UPI",
                                   merchant=f"Synthetic Page Shop {index}", transaction_date=date(2026, 4, 1), direction="debit", source="manual")
        first = self.client.get("/api/expenses/timeline/?limit=10").json()
        meta = first["timeline_meta"]
        self.assertEqual((meta["offset"], meta["next_offset"], meta["visible_count"], meta["has_more"]), (0, 10, 10, True))
        self.assertEqual(first["timeline"][0]["date"], "2026-04-01")
        self.assertEqual(len(first["timeline"][0]["items"]), 10)
        self.assertEqual(first["timeline"][0]["day_total"], 1200.0)  # all 12 rows of the day, not only the 10 shown
        second = self.client.get("/api/expenses/timeline/?limit=10&offset=10").json()
        first_ids = {item["id"] for group in first["timeline"] for item in group["items"]}
        second_ids = {item["id"] for group in second["timeline"] for item in group["items"]}
        self.assertFalse(first_ids & second_ids)
        self.assertEqual(second["timeline"][0]["date"], "2026-04-01")
        self.assertEqual(second["timeline"][0]["day_total"], 1200.0)
        total = second["timeline_meta"]["total_matching_count"]
        self.assertEqual(len(first_ids | second_ids), min(total, 20))
        self.assertEqual(second["timeline_meta"]["has_more"], total > 20)
        for bad in ("-5", "abc", "1.5"):
            response = self.client.get(f"/api/expenses/timeline/?offset={bad}")
            self.assertEqual(response.status_code, 400, bad)
            self.assertIn("offset", response.json())
