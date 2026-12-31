"""DATA-02, DATA-03, DATA-06: confirming, deleting and finding statement rows."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, TransactionTestCase

from apps.expenses.models import BankAccount, Expense, StatementTransactionEvidence, StatementUpload
from apps.expenses.services import statement_lifecycle, statement_review
from apps.expenses.services.statement_import import ParsedTransaction, StatementParseResult, classify_transaction_text


def row(day, text, amount, direction, balance):
    return ParsedTransaction(transaction_date=date(2026, 11, day), amount=Decimal(amount), closing_balance=Decimal(balance), **classify_transaction_text(text, direction))


ROWS = [row(3, "UPI-CORNER SHOP-Q1@YBL-0000111122223333", "100.00", "debit", "900.00"),
        row(12, "UPI-BOOK SHOP-Q2@YBL-0000111122224444", "200.00", "debit", "700.00"),
        row(20, "UPI-TEA SHOP-Q3@YBL-0000111122225555", "50.00", "debit", "650.00")]


class StatementCase:
    def setUp(self):
        self.user = get_user_model().objects.create_user("statement-rules")
        self.addCleanup(lambda: [upload.original_file.delete(save=False) for upload in StatementUpload.objects.all() if upload.original_file])

    def stage(self, rows, name="synthetic.pdf"):
        parsed = StatementParseResult(bank_name="Synthetic Bank", account_holder="", account_number="1234567890", statement_start=rows[0].transaction_date,
                                      statement_end=rows[-1].transaction_date, transactions=list(rows), statement_kind="bank_statement", parser_status="parsed",
                                      confidence=0.9, source_text="", loan_hints={})
        return statement_review.stage_statement(user=self.user, parsed=parsed, statement_kind="bank_statement",
                                                statement_file=SimpleUploadedFile(name, name.encode())).upload

    def add(self, rows, name="synthetic.pdf"):
        upload = self.stage(rows, name)
        statement_review.confirm_statement(upload, token=statement_review.statement_preview(upload)["token"])
        return StatementUpload.objects.get(pk=upload.pk)

    def account(self):
        return BankAccount.objects.get(user=self.user)


class DeletedStatementTests(StatementCase, TestCase):
    def test_a_balance_typed_by_hand_stays(self):
        first = self.add(ROWS[:2])
        BankAccount.objects.filter(user=self.user).update(current_balance=Decimal("4321.00"))
        statement_lifecycle.delete_statement_upload(first)
        self.assertEqual((Expense.objects.count(), self.account().current_balance), (0, Decimal("4321.00")))

    def test_the_balance_the_statement_set_goes_back_to_the_one_before(self):
        self.add(ROWS[:1], "october.pdf")
        second = self.add(ROWS[1:], "november.pdf")
        self.assertEqual(self.account().current_balance, Decimal("650.00"))
        statement_lifecycle.delete_statement_upload(second)
        self.assertEqual(self.account().current_balance, Decimal("900.00"))

    def test_days_another_statement_also_lists_stay(self):
        first = self.add(ROWS[:2], "first.pdf")
        second = self.add(ROWS[1:], "second.pdf")  # 12 November is in both and was added once
        self.assertEqual((Expense.objects.count(), second.imported_count), (3, 1))
        statement_lifecycle.delete_statement_upload(first)
        second.refresh_from_db()
        self.assertEqual(list(Expense.objects.order_by("transaction_date").values_list("transaction_date", "statement_upload")), [(date(2026, 11, 12), second.pk), (date(2026, 11, 20), second.pk)])
        self.assertEqual((second.imported_count, StatementTransactionEvidence.objects.filter(statement_upload=second).count()), (2, 2))
        self.assertEqual(self.account().current_balance, Decimal("650.00"))


class ConfirmLockTests(StatementCase, TransactionTestCase):
    def test_rows_are_analysed_before_the_database_is_locked(self):
        upload, locked, real = self.stage(ROWS), [], statement_lifecycle.enrich_imported_expense

        def enrich(**values):
            locked.append(connection.in_atomic_block)
            return real(**values)
        with patch.object(statement_lifecycle, "enrich_imported_expense", enrich):
            receipt = statement_review.confirm_statement(upload, token=statement_review.statement_preview(upload)["token"])
        self.assertEqual((receipt["imported_count"], locked), (3, [False, False, False]))

    def test_a_row_recorded_while_the_statement_was_analysed_stops_the_import(self):
        self.add(ROWS[:1], "first.pdf")
        upload, real = self.stage(ROWS, "second.pdf"), statement_lifecycle.analyse_new_rows
        token = statement_review.statement_preview(upload)["token"]

        def analyse(**values):
            found = real(**values)
            Expense.objects.create(user=self.user, bank_account=self.account(), amount=Decimal("200.00"), direction="debit", transaction_date=date(2026, 11, 12), source="bank_statement")
            return found
        with patch.object(statement_lifecycle, "analyse_new_rows", analyse), self.assertRaises(statement_review.StatementReviewConflict):
            statement_review.confirm_statement(upload, token=token)
        self.assertEqual(Expense.objects.count(), 2)


class DateIndexTests(TestCase):
    def test_one_persons_days_are_found_by_index(self):
        user = get_user_model().objects.create_user("date-index")
        plan = Expense.objects.filter(user=user, transaction_date__range=(date(2026, 11, 1), date(2026, 11, 7))).order_by().explain()
        self.assertRegex(plan, r"USING (COVERING )?INDEX \w+ \(user_id=\? AND transaction_date>")
