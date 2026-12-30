"""MONEY-02, MONEY-03, MONEY-04: what counts as income, spending and saving when other records tell the same payment again."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.expenses.models import BankAccount, Expense
from apps.expenses.services.cashflow_treatment import cashflow_rows, summarize_cashflow, variable_spend_rows
from apps.expenses.services.financial_intelligence import build_financial_intelligence, resolve_canonical_financial_baseline
from apps.loans.models import Loan

TODAY = date(2026, 12, 20)


class MoneyFlowCase(TestCase):
    def setUp(self):
        cache.clear()
        clock = patch.object(timezone, "localdate", return_value=TODAY)
        clock.start()
        self.addCleanup(clock.stop)
        self.user = get_user_model().objects.create_user("flow", first_name="Asha", last_name="Rao")
        self.bank = BankAccount.objects.create(user=self.user, bank_name="First Bank", account_number="1111", account_type="savings")
        self.second = BankAccount.objects.create(user=self.user, bank_name="Second Bank", account_number="2222", account_type="savings")
        self.card = BankAccount.objects.create(user=self.user, bank_name="Card Bank", account_number="3333", account_type="credit")

    def add(self, amount, day, category, text, *, direction="debit", account=None, merchant=None, reference="", classification=None):
        if classification is None:
            classification = "other" if category in ("income", "transfer", "credit_card", "investment") else "expense"
        return Expense.objects.create(user=self.user, bank_account=account or self.bank, amount=Decimal(amount), direction=direction, category=category,
                                      classification=classification, merchant=text.title() if merchant is None else merchant, description=text,
                                      raw_description=text, transaction_date=day, external_reference=reference, source="bank_statement")

    def salary(self, day=date(2026, 11, 1), account=None):
        return self.add("100000", day, "income", "NEFT CR-ACME0000001-ACME CORP-ASHA RAO-SALARY", direction="credit", merchant="Acme Corp", account=account)

    def totals(self):
        return summarize_cashflow(Expense.objects.filter(user=self.user))

    def savings_rate(self):
        return build_financial_intelligence(self.user)["summary"]["savings_rate"]


class IncomeTests(MoneyFlowCase):
    def test_loan_money_is_not_income(self):
        self.salary()
        self.add("500000", date(2026, 11, 3), "income", "NEFT CR-LEND0000001-SOME BANK-LOAN DISBURSEMENT", direction="credit")
        self.add("60000", date(2026, 11, 5), "shopping", "SHOP")
        self.assertEqual(self.totals()["income_total"], 100000)
        self.assertEqual(self.totals()["other_credit_total"], 500000)  # still on record, apart from income
        self.assertEqual(self.savings_rate(), 40.0)  # (1,00,000 - 60,000) / 1,00,000

    def test_loan_money_that_only_the_loan_record_explains_waits_for_review(self):
        self.salary()
        Loan.objects.create(user=self.user, lender="Lend Well", loan_type="personal", principal=Decimal("500000"), interest_rate=12, emi=Decimal("17000"),
                            tenure_months=36, start_date=date(2026, 11, 2), remaining_balance=Decimal("500000"))
        row = self.add("490000", date(2026, 11, 3), "income", "IMPS CR-000111-LEND WELL-ASHA RAO", direction="credit")
        treatment = {item.pk: treatment for item, treatment, _ in cashflow_rows(Expense.objects.filter(user=self.user))}[row.pk]
        self.assertEqual((treatment.counts_income, treatment.requires_review), (False, True))
        self.assertEqual(self.totals()["income_total"], 100000)

    def test_a_refund_takes_back_its_purchase(self):
        self.salary()
        self.add("10000", date(2026, 11, 5), "shopping", "AMAZON ORDER", merchant="Amazon")
        self.add("10000", date(2026, 11, 9), "income", "REFUND AMAZON", direction="credit", merchant="Amazon")
        totals = self.totals()
        self.assertEqual((totals["income_total"], totals["expense_total"], totals["bank_debit_total"], totals["bank_credit_total"]), (100000, 0, 10000, 110000))
        self.assertEqual(self.savings_rate(), 100.0)  # nothing was spent in the end

    def test_a_part_refund_months_later_comes_off_the_month_of_the_purchase(self):
        self.add("3000", date(2026, 10, 28), "shopping", "MYNTRA ORDER", merchant="Myntra")
        self.add("900", date(2026, 11, 9), "income", "REFUND MYNTRA", direction="credit", merchant="Myntra")
        october = Expense.objects.filter(user=self.user, transaction_date__month=10)
        self.assertEqual([amount for _, amount in variable_spend_rows(october)], [Decimal("2100.00")])  # 3,000 - 900
        self.assertEqual(list(variable_spend_rows(Expense.objects.filter(user=self.user, transaction_date__month=11))), [])

    def test_a_refund_without_its_purchase_on_record_changes_no_spending(self):
        self.add("500", date(2026, 11, 5), "food", "CAFE", merchant="Cafe")
        self.add("2000", date(2026, 11, 9), "income", "REFUND SOME SHOP", direction="credit", merchant="Some Shop")
        totals = self.totals()
        self.assertEqual((totals["expense_total"], totals["income_total"], totals["other_credit_total"]), (500, 0, 2000))

    def test_money_moved_between_two_own_accounts_is_neither_income_nor_spending(self):
        self.salary()
        self.add("30000", date(2026, 11, 6), "other", "NEFT DR-SCND0000001-MR ASHA RAO-NETBANK", merchant="Asha Rao", reference="UTR0000012345")
        self.add("30000", date(2026, 11, 7), "income", "NEFT CR-FRST0000001-ASHA RAO-ASHA RAO-UTR", direction="credit", account=self.second, merchant="Asha Rao", reference="UTR0000012345")
        totals = self.totals()
        self.assertEqual((totals["income_total"], totals["outflow_total"], totals["transfer_in_total"], totals["transfer_out_total"]), (100000, 0, 30000, 30000))

    def test_the_same_reference_in_two_accounts_is_one_transfer_whatever_the_name(self):
        self.add("30000", date(2026, 11, 6), "other", "IMPS SENT", merchant="Sent", reference="UTR0000012345")
        self.add("30000", date(2026, 11, 7), "income", "IMPS CR RECEIVED", direction="credit", account=self.second, merchant="Received", reference="UTR0000012345")
        totals = self.totals()
        self.assertEqual((totals["income_total"], totals["outflow_total"]), (0, 0))

    def test_real_income_stays_income(self):
        self.salary()
        for amount, text in (("200000", "NEFT CR-ACME0000001-ACME CORP-ASHA RAO-DIWALI BONUS"), ("15000", "NEFT CR-GIFT0000001-MEERA RAO-ASHA RAO-GIFT"),
                             ("12000", "NEFT CR-CLNT0000001-CLIENT STUDIO-ASHA RAO-INVOICE 12"), ("4000", "NEFT CR-ITDX0000001-INCOME TAX REFUND-ASHA RAO"),
                             ("700", "NEFT CR-FUND0000001-SOME MUTUAL FUND DIVIDEND-ASHA RAO")):
            self.add(amount, date(2026, 11, 12), "income", text, direction="credit")
        # rent of the same amount as the client's payment, in other words and without a shared reference, is no transfer
        self.add("12000", date(2026, 11, 12), "rent", "NEFT DR-LAND0000001-LANDLORD-NETBANK", account=self.second)
        self.assertEqual(self.totals()["income_total"], 100000 + 200000 + 15000 + 12000 + 4000 + 700)
        self.assertEqual(self.totals()["expense_total"], 12000)

    def test_another_persons_records_change_nothing(self):
        other = get_user_model().objects.create_user("someone", first_name="Meera", last_name="Rao")
        Expense.objects.create(user=other, amount=Decimal("12000"), direction="debit", category="other", merchant="x", raw_description="IMPS",
                               transaction_date=date(2026, 11, 12), external_reference="UTR0000099999")
        self.add("12000", date(2026, 11, 12), "income", "IMPS CR CLIENT", direction="credit", reference="UTR0000099999")
        self.assertEqual(self.totals()["income_total"], 12000)


class CardTests(MoneyFlowCase):
    def purchases(self, *rows):
        for amount, day in rows:
            self.add(amount, day, "shopping", "SHOP", account=self.card, merchant="Shop")

    def bill(self, amount, day, text="CRED CLUB", category="credit_card", **more):
        return self.add(amount, day, category, text, **more)

    def test_a_bill_whose_purchases_are_recorded_is_not_spent_twice(self):
        self.salary()
        self.purchases(("12000", date(2026, 11, 2)), ("8000", date(2026, 11, 10)))
        self.bill("20000", date(2026, 11, 18))
        totals = self.totals()
        self.assertEqual((totals["outflow_total"], totals["expense_total"], totals["credit_card_payment_total"], totals["bank_debit_total"]), (20000, 20000, 0, 40000))
        self.assertEqual(self.savings_rate(), 80.0)  # (1,00,000 - 20,000) / 1,00,000

    def test_only_the_part_without_recorded_purchases_counts(self):
        self.purchases(("12000", date(2026, 11, 2)))
        self.bill("20000", date(2026, 11, 18))
        self.assertEqual((self.totals()["credit_card_payment_total"], self.totals()["outflow_total"]), (8000, 20000))  # 20,000 - 12,000 stays

    def test_the_bill_the_card_and_the_payment_received_count_once(self):
        self.purchases(("20000", date(2026, 11, 2)))
        self.bill("20000", date(2026, 11, 18))
        self.add("20000", date(2026, 11, 19), "income", "NEFT CR PAYMENT RECEIVED", direction="credit", account=self.card)
        totals = self.totals()
        self.assertEqual((totals["outflow_total"], totals["income_total"]), (20000, 0))

    def test_a_bill_of_a_card_that_is_not_recorded_counts_in_full(self):
        self.purchases(("9000", date(2026, 11, 2)), ("5000", date(2026, 11, 28)))
        self.bill("9000", date(2026, 11, 15))
        self.add("9000", date(2026, 11, 16), "transfer", "PAYMENT RECEIVED", direction="credit", account=self.card)
        self.bill("7000", date(2026, 11, 20), "ONECARD")  # the recorded card runs to 28 November and shows no 7,000
        self.assertEqual((self.totals()["outflow_total"], self.totals()["credit_card_payment_total"]), (21000, 7000))  # 9,000 + 5,000 + 7,000

    def test_a_card_paid_from_an_unknown_account_does_not_hide_another_cards_bill(self):
        self.purchases(("9000", date(2026, 11, 2)))
        self.add("9000", date(2026, 11, 10), "transfer", "PAYMENT RECEIVED", direction="credit", account=self.card)
        self.bill("9000", date(2026, 12, 2), "ONECARD")
        self.assertEqual(self.totals()["outflow_total"], 18000)

    def test_a_bill_paid_in_parts_uses_each_purchase_once(self):
        self.purchases(("30000", date(2026, 10, 2)))
        for day in (date(2026, 10, 20), date(2026, 11, 20), date(2026, 12, 15)):
            self.bill("10000", day)
        self.bill("5000", date(2026, 12, 16))
        self.assertEqual(self.totals()["outflow_total"], 35000)  # 30,000 bought, and 5,000 more paid than bought

    def test_a_refunded_card_purchase_leaves_the_rest_covered(self):
        self.purchases(("12000", date(2026, 11, 2)), ("8000", date(2026, 11, 3)))
        self.add("8000", date(2026, 11, 8), "income", "REFUND SHOP", direction="credit", account=self.card, merchant="Shop")
        self.bill("12000", date(2026, 11, 18))
        self.assertEqual((self.totals()["outflow_total"], self.totals()["income_total"]), (12000, 0))

    def test_one_week_of_rows_still_knows_last_months_purchases(self):
        self.purchases(("20000", date(2026, 11, 2)))
        self.bill("20000", date(2026, 12, 15))
        week = Expense.objects.filter(user=self.user, transaction_date__gte=date(2026, 12, 14))
        self.assertEqual(summarize_cashflow(week)["outflow_total"], 0)

    def test_with_only_the_bank_statement_the_bill_is_a_cost_of_the_month(self):
        self.card.delete()
        self.user.rent_or_emi = Decimal("20000")
        self.user.save()
        for month in (9, 10, 11):
            self.salary(date(2026, month, 1))
            self.bill("30000", date(2026, month, 18))
        baseline = resolve_canonical_financial_baseline(self.user, fresh=True)
        self.assertEqual(baseline["savings_capacity"], 50000)  # 1,00,000 - 20,000 rent - 30,000 card bill


class InvestingTests(MoneyFlowCase):
    def test_investing_is_not_spending_in_the_savings_rate(self):
        self.salary()
        self.add("30000", date(2026, 11, 5), "investment", "GROWW SIP")
        self.add("50000", date(2026, 11, 6), "shopping", "SHOP")
        self.assertEqual(self.savings_rate(), 50.0)  # (1,00,000 - 50,000) / 1,00,000
        self.assertEqual(self.totals()["outflow_total"], 80000)  # money out still shows both
