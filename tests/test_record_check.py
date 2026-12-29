"""Record check: a stored statement read again, compared and corrected only where ticked. Synthetic statement only."""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase

from apps.expenses.models import BankAccount, Expense, StatementUpload
from apps.expenses.services import record_check
from apps.expenses.services.statement_import import StatementParseResult, _collect_transaction_groups, ParsedTransaction, classify_transaction_text, returned_payments
from apps.expenses.services.transaction_intelligence import duplicate_finder
from apps.ml_engine.services import task_bots


def row(day, text, amount, direction, balance):
    return ParsedTransaction(transaction_date=date(2027, 1, day), amount=Decimal(amount), closing_balance=None if balance is None else Decimal(balance),
                             **classify_transaction_text(text, direction))


ROWS = [row(1, "NEFT CR-SYNTHETIC PAY 0000111122223333", "1000.00", "credit", "1000.00"),
        row(5, "ACH D- SYNTHETIC LENDER-42 0000222233334444", "300.00", "debit", "700.00"),
        row(5, "ACH D- SYNTHETIC LENDER-42 0000222233334444", "300.00", "credit", "1000.00"),
        row(9, "UPI-PLAIN STORE-Q1@YBL 0000333344445555", "40.00", "debit", "960.00")]
HEADING = " 12 SYNTHETIC ROAD SAMPLE FOOD COURT, this statement."


class PageBreakTests(SimpleTestCase):
    def test_a_page_heading_inside_an_entry_is_left_out_and_its_own_next_line_is_kept(self):
        groups = _collect_transaction_groups(["01/01/27 UPI-PLAIN STORE-Q1@YBL 0000333344445555 01/01/27 40.00 960.00", "FIRST TAIL",
            "Page No .: 2", "MR SYNTHETIC", "12 SYNTHETIC ROAD", "Account Branch : X", "SAMPLE FOOD COURT", "Date Narration Chq", "SECOND TAIL", ".", "THIRD TAIL",
            "02/01/27 NEXT 0000333344445556 02/01/27 1.00 959.00", "HDFC BANK LIMITED", "this statement."])
        self.assertEqual(groups[0], "01/01/27 UPI-PLAIN STORE-Q1@YBL 0000333344445555 01/01/27 40.00 960.00 FIRST TAIL SECOND TAIL THIRD TAIL")
        self.assertTrue(groups[1].startswith("02/01/27 NEXT"))

    def test_a_row_is_known_by_its_balance_however_its_text_is_printed(self):
        saved = [dict(transaction_fingerprint=f"old{n}", transaction_date=item.transaction_date, amount=item.amount, direction=item.direction, external_reference="HEADING",
                      raw_description=item.raw_description + HEADING, transaction_identity={}, closing_balance=item.closing_balance) for n, item in enumerate(ROWS)]
        find = duplicate_finder(saved, None, ROWS)
        self.assertEqual([find(item)[1] for item in ROWS], [True] * 4)
        find = duplicate_finder(saved[:2] + saved[3:], None, ROWS)
        self.assertEqual([find(item)[1] for item in ROWS], [True, True, False, True])

    def test_a_payment_the_bank_returns_is_found_with_its_return_only(self):
        self.assertEqual(returned_payments(ROWS), {1, 2})
        later = row(9, "ACH D- SYNTHETIC LENDER-42 0000222233334444", "300.00", "credit", "1000.00")
        self.assertEqual(returned_payments([ROWS[1], later]), set())
        self.assertEqual(returned_payments([ROWS[1], row(5, "NEFT CR-OTHER 0000999988887777", "300.00", "credit", "1000.00")]), set())

    def test_the_same_payment_tried_twice_in_one_file_is_kept_twice(self):
        again = ROWS[:3] + [row(5, "ACH D- SYNTHETIC LENDER-42 0000222233334444", "300.00", "debit", "699.00")]
        find = duplicate_finder([], None, again)
        self.assertEqual([find(item)[1] for item in again], [False] * 4)


class RecordCheckTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-check-owner"), users.create_user("synthetic-check-other")
        self.account = BankAccount.objects.create(user=self.owner, account_number="1234567890", bank_name="Synthetic Bank", currency="INR")
        self.upload = StatementUpload.objects.create(user=self.owner, bank_account=self.account, source="investment_statement", file_name="synthetic.pdf",
            original_file=SimpleUploadedFile("synthetic.pdf", b"synthetic"), account_number="1234567890", imported_count=3)
        self.addCleanup(lambda: self.upload.original_file.storage.delete(self.upload.original_file.name))
        self.parsed = StatementParseResult(bank_name="Synthetic Bank", account_holder="", account_number="1234567890", statement_start=None, statement_end=None, transactions=list(ROWS),
            statement_kind="bank_statement", parser_status="parsed", confidence=0.9, source_text="", loan_hints={})
        self.enterContext(patch.object(record_check, "parse_bank_statement", side_effect=lambda *args, **kwargs: self.parsed))
        self.client.force_login(self.owner)
        self.url = f"/expenses/uploads/{self.upload.pk}/check/"

    def record(self, item, **changes):
        fields = {name: getattr(item, name) for name in ("transaction_date", "amount", "closing_balance", "direction", "category", "classification", "merchant", "raw_description", "external_reference")}
        return Expense.objects.create(user=self.owner, bank_account=self.account, statement_upload=self.upload, source="bank_statement", currency="INR", **{**fields, **changes})

    def older_import(self):
        """What an older reader saved: a day late, the bounced payment only once, a page heading in the text."""
        self.record(ROWS[0], transaction_date=date(2027, 1, 2))
        self.record(ROWS[1], closing_balance=Decimal("1000.00"))
        return self.record(ROWS[3], raw_description=ROWS[3].raw_description + HEADING, external_reference="HEADING", category="food")

    def post(self, **data):
        token = self.client.get(self.url).context["result"].token
        return self.client.post(self.url, {"token": token, **data})

    def test_only_ticked_parts_change_and_a_second_check_finds_nothing(self):
        store = self.older_import()
        result = self.client.get(self.url).context["result"]
        self.assertEqual((len(result.fixes), len(result.missing), len(result.texts), len(result.categories), result.extra, result.kind), (2, 1, 1, 1, [], "bank_statement"))
        self.assertEqual(Expense.objects.count(), 3)
        self.assertContains(self.post(parts=["fix", "add"]), "2 record(s) corrected and 1 added")
        store.refresh_from_db()
        self.assertEqual((store.category, store.external_reference), ("food", "HEADING"))
        done = self.post(parts=["text", "kind"], categories=[result.categories[0]["key"]])
        self.assertContains(done, "Your records match this statement.")
        store.refresh_from_db()
        self.assertEqual((store.category, store.raw_description), (ROWS[3].category, ROWS[3].raw_description))
        self.assertEqual(list(Expense.objects.order_by("transaction_date", "id").values_list("transaction_date", "direction", "closing_balance")),
                         sorted(((item.transaction_date, item.direction, item.closing_balance) for item in ROWS), key=lambda item: (item[0], item[1] == "credit")))
        self.assertEqual(set(Expense.objects.filter(amount=300).values_list("direction", "category")), {("debit", "transfer"), ("credit", "transfer")})
        self.upload.refresh_from_db()
        self.assertEqual((self.upload.source, self.upload.imported_count), ("bank_statement", 4))
        kept = self.upload.extracted_payload["record_checks"]
        self.assertIn({"transaction_date": "2027-01-02"}, [{k: v for k, v in item.items() if k != "id"} for item in kept[0]["before"]])
        self.assertEqual(kept[1]["source_before"], "investment_statement")

    def test_changed_records_an_empty_choice_and_other_people_are_refused(self):
        store = self.older_import()
        token = self.client.get(self.url).context["result"].token
        Expense.objects.filter(pk=store.pk).update(category="travel")
        stale = self.client.post(self.url, {"token": token, "parts": ["fix", "add", "text"]})
        self.assertEqual((stale.status_code, Expense.objects.count()), (409, 3))
        self.assertContains(self.post(), "Tick what you want to change.", status_code=409)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"token": token, "parts": ["fix"]}).status_code, 404)

    def test_a_statement_that_does_not_add_up_corrects_no_date_and_adds_nothing(self):
        self.older_import()
        self.parsed.transactions[1] = row(5, "ACH D- SYNTHETIC LENDER-42 0000222233334444", "300.00", "debit", "555.00")
        page = self.client.get(self.url)
        self.assertEqual((page.context["result"].fixes, page.context["result"].missing), ([], []))
        self.assertContains(page, "do not follow from each other")

    def test_an_entry_saved_a_day_off_from_another_statement_is_not_offered_again(self):
        for item in ROWS[:3]:
            self.record(item)
        other = StatementUpload.objects.create(user=self.owner, bank_account=self.account, source="bank_statement", file_name="synthetic-2.pdf", account_number="1234567890")
        saved = self.record(ROWS[3], transaction_date=ROWS[3].transaction_date + timedelta(days=1))
        Expense.objects.filter(pk=saved.pk).update(statement_upload=other)
        self.assertEqual(record_check.compare(self.upload).missing, [])

    def test_a_record_the_statement_lacks_is_shown_and_kept(self):
        for item in ROWS:
            self.record(item)
        extra = self.record(ROWS[3], transaction_date=date(2027, 1, 20), closing_balance=Decimal("1.00"), amount=Decimal("7.00"), external_reference="")
        self.assertEqual(self.client.get(self.url).context["result"].extra, [extra])
        self.post(parts=["kind"])
        self.assertTrue(Expense.objects.filter(pk=extra.pk).exists())

    def test_files_that_cannot_be_checked_say_why(self):
        self.assertContains(self.client.get(self.url), "Nothing was imported from this statement yet.", status_code=409)
        self.older_import()
        self.parsed.statement_kind = "loan_statement"
        self.assertContains(self.client.get(self.url), "Only a bank or card statement can be checked.", status_code=409)
        with patch.object(record_check, "parse_bank_statement", side_effect=ValueError("synthetic detail")):
            page = self.client.get(self.url)
        self.assertContains(page, "could not be read again", status_code=409)
        self.assertNotContains(page, "synthetic detail", status_code=409)
        StatementUpload.objects.filter(pk=self.upload.pk).update(original_file="")
        self.assertContains(self.client.get(self.url), "no longer stored", status_code=409)

    def test_months_without_a_statement_are_named_once_between_the_first_and_last_entry(self):
        for month in (1, 2, 5):
            self.record(ROWS[3], transaction_date=date(2027, month, 9), closing_balance=None)
        titles = [item["title"] for item in task_bots.statements_due(self.owner, date(2027, 5, 20))]
        self.assertEqual(len(titles), 1)
        self.assertIn("No statement for Mar 2027, Apr 2027", titles[0])
        StatementUpload.objects.filter(pk=self.upload.pk).update(statement_start=date(2027, 3, 1), statement_end=date(2027, 4, 30))
        self.assertEqual(task_bots.statements_due(self.owner, date(2027, 5, 20)), [])
