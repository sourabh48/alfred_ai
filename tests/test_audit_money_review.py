"""Review of the money fixes: refunds, card bills, card loans and the usual month, each with a sum worked out by hand."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from apps.budgets.services.budget_intelligence import budget_intelligence_service
from apps.expenses.models import BankAccount, Expense
from apps.expenses.services import cashflow_treatment
from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
from apps.loans.models import Loan
from tests.test_audit_money_flow import MoneyFlowCase


class CardLoanTests(MoneyFlowCase):
    def setUp(self):
        super().setUp()
        for month in (9, 10, 11):
            self.salary(date(2026, month, 1))

    def card_loan(self):
        Loan.objects.create(user=self.user, lender="Card Bank", loan_type="credit_card", principal=Decimal("100000"), interest_rate=12, emi=Decimal("5000"),
                            tenure_months=36, start_date=date(2026, 8, 2), remaining_balance=Decimal("90000"), verification_status="confirmed")

    def usual(self):
        return (resolve_canonical_financial_baseline(self.user, fresh=True)["observed_average_monthly_variable_spend"],
                budget_intelligence_service.forecast_finances(self.user)["current_monthly_expense_avg"])

    def test_an_emi_paid_through_the_card_bill_counts_once(self):
        self.card_loan()
        for month in (9, 10, 11):
            self.add("5000", date(2026, month, 18), "credit_card", "CRED CLUB")
        self.assertEqual(self.usual(), (0, 0))
        base = resolve_canonical_financial_baseline(self.user, fresh=True)
        self.assertEqual((base["recurring_emi_burden"], base["essential_monthly_outflow"], base["savings_capacity"]), (5000, 5000, 95000))

    def test_only_one_emi_a_month_comes_off_the_bills(self):
        self.card_loan()
        for month in (9, 10, 11):
            self.add("5000", date(2026, month, 10), "credit_card", "CRED CLUB")
            self.add("8000", date(2026, month, 18), "credit_card", "CRED CLUB")
        self.assertEqual(self.usual(), (8000, 8000))  # 5,000 + 8,000 - 5,000

    def test_an_emi_paid_on_its_own_leaves_the_bill_whole(self):
        self.card_loan()
        for month in (9, 10, 11):
            self.add("5000", date(2026, month, 5), "loan", "CARD LOAN EMI", classification="loan")
            self.add("8000", date(2026, month, 18), "credit_card", "CRED CLUB")
        self.assertEqual(self.usual(), (8000, 8000))

    def test_the_first_emi_is_on_the_bill_of_the_next_month(self):
        self.card_loan()
        Loan.objects.update(start_date=date(2026, 9, 20))
        for month, amount in ((9, "8000"), (10, "13000"), (11, "13000")):
            self.add(amount, date(2026, month, 18), "credit_card", "CRED CLUB")
        self.assertEqual(self.usual(), (8000, 8000))  # (8,000 + 13,000 - 5,000 + 13,000 - 5,000) / 3

    def test_another_loan_with_the_same_emi_does_not_hide_the_cards(self):
        self.card_loan()
        Loan.objects.create(user=self.user, lender="Other Bank", loan_type="personal", principal=Decimal("100000"), interest_rate=12, emi=Decimal("5000"),
                            tenure_months=36, start_date=date(2026, 8, 2), remaining_balance=Decimal("90000"), verification_status="confirmed")
        for month in (9, 10, 11):
            self.add("5000", date(2026, month, 5), "loan", "OTHER BANK EMI", classification="loan")
            self.add("13000", date(2026, month, 18), "credit_card", "CRED CLUB")
        self.assertEqual(self.usual(), (8000, 8000))  # 13,000 - 5,000

    def test_another_kind_of_loan_changes_no_card_bill(self):
        self.card_loan()
        Loan.objects.update(loan_type="personal")
        for month in (9, 10, 11):
            self.add("5000", date(2026, month, 18), "credit_card", "CRED CLUB")
        self.assertEqual(self.usual(), (5000, 5000))


class RefundTests(MoneyFlowCase):
    def test_a_refund_that_names_a_shop_leaves_other_payments_alone(self):
        self.add("499", date(2026, 11, 5), "utilities", "PHONE RECHARGE", merchant="Phone Recharge")
        self.add("499", date(2026, 11, 9), "income", "REFUND AMAZON", direction="credit", merchant="Refund Amazon")
        totals = self.totals()
        self.assertEqual((totals["expense_total"], totals["other_credit_total"]), (499, 499))  # the refund stays on record, apart

    def test_a_refund_that_names_no_shop_never_takes_an_investment_or_a_loan(self):
        self.add("5000", date(2026, 11, 5), "investment", "GROWW SIP")
        self.add("5000", date(2026, 11, 6), "loan", "HOME LOAN EMI", classification="loan")
        self.add("5000", date(2026, 11, 9), "income", "UPI REVERSAL 123456", direction="credit", merchant="Upi Reversal 123456")
        totals = self.totals()
        self.assertEqual((totals["investment_total"], totals["loan_total"]), (5000, 5000))

    def test_a_refund_that_names_no_shop_takes_back_the_same_amount_of_spending(self):
        self.add("750", date(2026, 11, 5), "shopping", "SHOP")
        self.add("750", date(2026, 11, 9), "income", "UPI REVERSAL 123456", direction="credit", merchant="Upi Reversal 123456")
        self.assertEqual(self.totals()["expense_total"], 0)

    def test_a_shop_with_a_digit_in_its_name_is_a_shop(self):
        self.add("3000", date(2026, 11, 5), "health", "1MG", merchant="1Mg")
        self.add("900", date(2026, 11, 9), "income", "REFUND 1MG", direction="credit", merchant="1Mg")
        self.assertEqual(self.totals()["expense_total"], 2100)

    def test_a_shop_written_longer_on_the_purchase_is_the_same_shop(self):
        self.add("499", date(2026, 11, 5), "shopping", "AMAZON PAY INDIA", merchant="Amazon Pay India")
        self.add("499", date(2026, 11, 6), "utilities", "PHONE RECHARGE", merchant="Phone Recharge")
        self.add("499", date(2026, 11, 9), "income", "REFUND AMAZON", direction="credit", merchant="Refund Amazon")
        self.assertEqual({row["category"]: row["spent"] for row in self.spent()}, {"shopping": 0, "utilities": 499})

    def spent(self):
        from apps.expenses.services.cashflow_treatment import cashflow_rows
        return [{"category": item.category, "spent": amount} for item, _, amount in cashflow_rows(Expense.objects.filter(user=self.user, direction="debit"))]


class RefiledPaymentTests(MoneyFlowCase):
    def test_a_payment_the_person_filed_as_spending_stays_spending(self):
        row = self.add("10000", date(2026, 11, 5), "other", "OWN ACCOUNT TRANSFER")
        self.assertEqual(self.totals()["transfer_out_total"], 10000)
        Expense.objects.filter(pk=row.pk).update(category="groceries", classification="expense")
        self.assertEqual((self.totals()["transfer_out_total"], self.totals()["expense_total"]), (0, 10000))


class CardBillTests(MoneyFlowCase):
    def buy(self, amount, day, **more):
        return self.add(amount, day, "shopping", "SHOP", account=self.card, merchant="Shop", **more)

    def refund(self, amount, day):
        return self.add(amount, day, "income", "REFUND SHOP", direction="credit", account=self.card, merchant="Shop")

    def bill(self, amount, day, text="CRED CLUB", **more):
        return self.add(amount, day, "credit_card", text, **more)

    def test_a_refund_after_the_bill_was_paid(self):
        self.buy("5000", date(2026, 11, 2))
        self.bill("5000", date(2026, 11, 10))
        self.refund("1000", date(2026, 11, 15))
        self.assertEqual(self.totals()["outflow_total"], 4000)
        self.buy("1000", date(2026, 11, 20))  # paid by what the card owed back
        self.assertEqual(self.totals()["outflow_total"], 5000)
        self.bill("1000", date(2026, 12, 20), "ONECARD")  # nothing on the recorded card is left for this one
        self.assertEqual(self.totals()["outflow_total"], 6000)

    def test_a_refund_between_the_statement_and_its_payment(self):
        self.buy("5000", date(2026, 11, 2))
        self.refund("1000", date(2026, 11, 8))
        self.bill("5000", date(2026, 11, 10))  # the statement was made before the refund
        self.assertEqual(self.totals()["outflow_total"], 4000)

    def test_a_dollar_purchase_takes_nothing_off_a_rupee_bill(self):
        self.buy("5000", date(2026, 11, 2))
        Expense.objects.filter(category="shopping").update(currency="USD")
        self.bill("5000", date(2026, 11, 18))
        self.assertEqual(self.totals()["credit_card_payment_total"], 5000)

    def named(self, text):
        """What still counts of a 9,000 bill with this text, when an ICICI card ending 3333 shows 9,000 of purchases."""
        Expense.objects.all().delete()
        BankAccount.objects.filter(pk=self.card.pk).update(bank_name="ICICI Bank", account_number="000033333333")
        BankAccount.objects.filter(pk=self.bank.pk).update(bank_name="HDFC Bank")
        self.buy("9000", date(2026, 11, 2))
        self.bill("9000", date(2026, 11, 18), text)
        return self.totals()["credit_card_payment_total"]

    def test_a_bill_that_names_another_card_is_not_paid_by_this_cards_purchases(self):
        for text in ("ONECARD PAYMENT", "BILLPAY SBI CARD", "HDFC CREDIT CARD AUTOPAY", "UPI/CRED/HDFC BANK CREDIT CARD", "CC 000437551XXXXXX1234 AUTOPAY"):
            with self.subTest(text):
                self.assertEqual(self.named(text), 9000)

    def test_a_bill_that_names_this_card_or_none_is(self):
        for text in ("ICICI CREDIT CARD", "CC 000437551XXXXXX3333 AUTOPAY", "HDFC BANK BILLPAY", "UPI-CRED CLUB-CRED.CLUB@AXISB-UTIB0000114-PAYMENT ON CRED",
                     "UPI/CRED/cred.club@axisb/payment on CRED/AXIS BANK/412345678901"):  # the bank that is paid, not the card's
            with self.subTest(text):
                self.assertEqual(self.named(text), 0)


class FirstMonthTests(MoneyFlowCase):
    def test_a_month_with_only_a_salary_is_no_month_that_cost_nothing(self):
        self.user.monthly_income = Decimal("100000")
        self.user.save()
        self.salary(date(2026, 10, 1))
        self.salary(date(2026, 11, 1))
        base = resolve_canonical_financial_baseline(self.user, fresh=True)
        self.assertEqual((base["sample_months"], base["metric_states"]["savings_capacity"]["status"]), (0, "unavailable"))
        self.assertEqual(base["observed_average_monthly_inflow"], 100000)  # the salaries are still known
        self.add("6000", date(2026, 12, 5), "groceries", "SHOP")
        base = resolve_canonical_financial_baseline(self.user, fresh=True)
        self.assertEqual((base["sample_months"], base["observed_average_monthly_variable_spend"]), (1, 6000))  # not 6,000 / 3
        for key in ("observed_average_monthly_variable_spend", "savings_capacity", "essential_monthly_outflow"):
            self.assertEqual(base["metric_states"][key]["status"], "partial", key)
        self.client.force_login(self.user)
        self.assertContains(self.client.get("/"), "too early for a usual month")
        budgets = budget_intelligence_service._generate_category_budgets(Decimal("50000"), 1, self.user)
        self.assertEqual(budgets["groceries"]["historical_avg"], 6000)


class OneReadTests(MoneyFlowCase):
    def workings(self, path):
        """How often one page works the totals out from all the person's records."""
        self.client.force_login(self.user)
        with patch.object(cashflow_treatment, "_links", wraps=cashflow_treatment._links) as links:
            self.assertEqual(self.client.get(path).status_code, 200)
        return links.call_count

    def test_a_page_does_not_work_the_totals_out_again_and_again(self):
        self.user.monthly_income = Decimal("100000")
        self.user.save()
        self.salary()
        self.add("6000", date(2026, 11, 5), "groceries", "SHOP")
        self.add("700", date(2026, 12, 5), "groceries", "SHOP")
        # Budgets: once for its own figures (it was six times), once for the emergency fund advice, which reads its evidence afresh.
        for path, times in (("/api/budgets/dashboard/", 2), ("/api/expenses/timeline/?date_from=2026-12-01", 1)):
            with self.subTest(path):
                self.assertEqual(self.workings(path), times)
