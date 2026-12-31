"""Owner documents 2026-12-22: a Bank of Baroda statement with a loan, an HSBC card, a consolidated fund statement and a service bill
could not be read. Every name, number and amount here is made up; the lost spaces and split rows are what a scan really gives."""
import json
from datetime import date
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings

from alfred_ai.services.upload_limits import UploadTimeout
from apps.expenses.models import BankAccount, Expense, StatementUpload
from apps.expenses.services import statement_import
from apps.expenses.services.statement_layouts import read_layout
from apps.investments.models import Investment, InvestmentImportDocument
from apps.investments.services.portfolio_intelligence import _isin_ok, portfolio_intelligence_service
from apps.loans.models import CreditCardStatement
from apps.mobility.services.bike_document_ai import bike_document_ai

BARODA = """BankofBaroda
StatementoftransactionsinSavingsAccount99990100001111inINRfortheperiodNov01,2026-Nov30,2026
DATE NARRATION CHQ.NO. WITHDRAWAL(DR) DEPOSIT(CR) BALANCE
01-11-2026 OpeningBalance 1000.00Cr
01-11-2026 UPI/100000000001/16:11:20/UPI/synthetic 500.00 1500.00Cr
@okbank
UPI/100000000002/02:19:32/UPI/another
02-11-2026 @okbank 200.00 1300.00Cr
10-11-2026 LoanRecoveryFor99990600002222 900.00 400.00Cr
12-11-2026 UPI/100000000003/00:18:19/UPI/someone@o
kbank/ 6500.00 6900.00 Cr
Pay digitally,
Page1|3
https://mail.example/1 1/3
StatementoftransactiohsinLoanAccount99990600002222inINRfortheperiodNov01,2026-Nov30,2026
09-03-2026 100000.00 900.00 120M 7.6 10-03-2036 10-12-2026
01-11-2026 OpeningBalance 98000.00Dr
10-11-2026LoanColl.From99990100001111 900.00 97700.00Dr
30-11-2026 ClosingBalance 97700.00Dr"""
BARODA = BARODA.replace("Pay digitally,", "30-11-2026 ClosingBalance 6900.00Cr\nPay digitally,")

CARD = """HSBC CREDITCARDSTATEMENT
02 JAN 2027 100.00
HALTU 16NOV2026To15DEC2026 960.50
48XXXXXXXXXX 1234 48XXXXXXXXXX 1234
OPENING BALANCE 700.00 Shop at your convenience.
30NOV SYNTHETICPMT 700.00 CR Paybackin convenient EMIs.
Interest Rate applicable : 3.75% p.m. (45.00% p.a.)
24NOV SYNTHETICSHOP CITY IN 160.50 100%interest refund on 2 options
04DEC ANOTHERSHOP CITY IN 800.00
15DEC NET OUTSTANDING BALANCE 960.50"""


def isin(stem):
    return next(stem + digit for digit in "0123456789" if _isin_ok(stem + digit))


ISIN_A, ISIN_B = isin("INF999X01AB"), isin("INF999X01CD")
FUNDS = f"""CONSOLIDATEDACCOUNTSTATEMENT(CAS)FORSECURITIESHELDINDEMAT
MUTUALFUNDUNITSHELDASON30-11-2026
SYN-SyntheticFund{ISIN_A} 11112222/04 5.29 290.54 1,400.00 1,536.96 136.96 9.78
Fund-(Direct)- {ISIN_B}333344445555/0 4.265 343.1524 1,398.24 1,463.54 65.30 4.67
Grand Total 2,798.24 3,000.50"""
AMFI = {"items": [{"scheme_code": "999001", "scheme_name": "Synthetic Focused Fund - Direct Plan - Growth", "fund_house": "Synthetic Mutual Fund",
                   "isin_growth": ISIN_A, "isin_reinvestment": ""}]}


class LayoutTests(SimpleTestCase):
    def test_baroda_rows_follow_the_printed_balances_and_the_loan_stays_apart(self):
        found = read_layout(BARODA)
        self.assertEqual((found["bank_name"], found["account_number"], found["start"], found["end"], found["unparsed"]),
                         ("Bank of Baroda", "99990100001111", date(2026, 11, 1), date(2026, 11, 30), []))
        self.assertEqual([(row[1], str(row[2]), row[3], str(row[4])) for row in found["rows"]], [
            ("UPI/100000000001/16:11:20/UPI/synthetic@okbank", "500.00", "credit", "1500.00"),
            ("UPI/100000000002/02:19:32/UPI/another@okbank", "200.00", "debit", "1300.00"),
            ("Loan Recovery For99990600002222", "900.00", "debit", "400.00"),
            ("UPI/100000000003/00:18:19/UPI/someone@o kbank/", "6500.00", "credit", "6900.00")])
        self.assertEqual({key: found["loan"][key] for key in ("principal", "emi", "tenure_months", "interest_rate", "start_date", "remaining_balance")},
                         {"principal": "100000.00", "emi": "900.00", "tenure_months": 120, "interest_rate": "7.6", "start_date": "2026-03-09",
                          "remaining_balance": "97700.00"})
        self.assertIn("does not add it", found["notes"][0])

    def test_a_missing_or_misread_baroda_row_is_listed_and_never_guessed(self):
        found = read_layout(BARODA.replace("10-11-2026 LoanRecoveryFor99990600002222 900.00 400.00Cr\n", ""))
        self.assertEqual(len(found["rows"]), 2)
        self.assertIn("does not follow", found["unparsed"][0]["reason"])
        found = read_layout(BARODA.replace("ClosingBalance 6900.00Cr", "ClosingBalance 7000.00Cr"))
        self.assertIn("some rows are missing", found["unparsed"][0]["reason"])

    def test_card_rows_get_their_year_and_must_add_up_to_what_is_owed(self):
        found = read_layout(CARD)
        self.assertEqual((found["bank_name"], found["account_number"], found["kind"], found["unparsed"]), ("HSBC", "48XXXXXXXXXX1234", "credit_card_statement", []))
        self.assertEqual([(row[0], str(row[2]), row[3], row[4] and str(row[4])) for row in found["rows"]], [
            (date(2026, 11, 24), "160.50", "debit", None), (date(2026, 11, 30), "700.00", "credit", None), (date(2026, 12, 4), "800.00", "debit", "960.50")])
        self.assertEqual(found["card"], {"statement_date": "2026-12-15", "due_date": "2027-01-02", "statement_balance": "960.50", "minimum_due": "100.00", "apr": "45.00"})
        self.assertIn("missing or misread", read_layout(CARD.replace("160.50", "150.50"))["unparsed"][0]["reason"])

    def test_other_statements_keep_their_own_reader(self):
        self.assertIsNone(read_layout("HDFC BANK\n01/11/26 UPI-SYNTHETIC 500.00 1,500.00"))


class StatementUploadTests(TestCase):
    def setUp(self):
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(TemporaryDirectory(prefix="alfred-scan-synthetic-"))))
        self.user = get_user_model().objects.create_user("synthetic-scans")
        self.client.force_login(self.user)

    def upload(self, text=None, error=None):
        read = patch.object(statement_import, "_extract_statement_text", side_effect=error,
                            return_value=statement_import.StatementTextExtraction(text=text, notes=[], preview_only=False))
        with read:
            response = self.client.post("/api/expenses/import-statement/", {"statement": SimpleUploadedFile("scan.pdf", b"%PDF-synthetic", "application/pdf")})
        self.assertEqual(response.status_code, 201, response.content)
        return StatementUpload.objects.get()

    def confirm(self, upload):
        preview = self.client.get(f"/api/expenses/uploads/{upload.pk}/preview/").json()
        self.assertTrue(preview["can_confirm"], preview)
        response = self.client.post(f"/api/expenses/uploads/{upload.pk}/confirm/", json.dumps({"token": preview["token"], "confirm": True}), content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)

    def test_a_confirmed_card_statement_records_the_debt_and_its_due_date(self):
        upload = self.upload(CARD)
        self.assertFalse(CreditCardStatement.objects.exists())  # nothing before the owner confirms
        self.confirm(upload)
        card = BankAccount.objects.get()
        self.assertEqual((card.account_type, card.current_balance), ("credit", Decimal("960.50")))
        dues = CreditCardStatement.objects.get()
        self.assertEqual((dues.card, dues.due_date, dues.statement_balance, dues.minimum_due, dues.apr),
                         (card, date(2027, 1, 2), Decimal("960.50"), Decimal("100.00"), Decimal("45.00")))
        self.assertFalse(Expense.objects.filter(category="income").exists())  # paying the card is not income

    def test_a_confirmed_savings_statement_sets_the_balance_and_adds_no_loan(self):
        self.confirm(self.upload(BARODA))
        account = BankAccount.objects.get()
        self.assertEqual((account.account_type, account.current_balance, Expense.objects.count()), ("savings", Decimal("6900.00"), 4))
        self.assertFalse(self.user.loans.exists())

    def test_a_slow_scan_is_kept_and_read_in_the_background(self):
        upload = self.upload(error=UploadTimeout())
        self.assertIn("in the background", upload.extracted_payload["import_review"]["candidate"]["parser_notes"])
        self.assertEqual(upload.extracted_payload["background_retry"]["state"], "queued")
        from apps.expenses.tasks import retry_statement_upload_task
        with patch.object(statement_import, "_extract_statement_text",
                          return_value=statement_import.StatementTextExtraction(text=CARD, notes=[], preview_only=False)):
            self.assertEqual(retry_statement_upload_task.run(upload.pk)["status"], "ok")
        upload.refresh_from_db()
        self.assertEqual(upload.source, "credit_card_statement")
        self.confirm(upload)

    def test_every_page_of_a_short_scan_is_read_and_a_long_one_is_previewed(self):
        from tests import pdf_maker
        for pages, limit, preview in ((3, 3, False), (9, 2, True)):
            with pdf_maker.open() as pdf:
                for _ in range(pages):
                    pdf.new_page()
                raw = pdf.tobytes() + b" " * 4096
            with self.subTest(pages=pages), patch.object(statement_import, "_extract_with_isolated_ocr", return_value="text") as ocr:
                found = statement_import._extract_statement_text(raw, ocr_page_limit=6, preview_page_limit=2, enable_isolated_ocr=True)
                self.assertEqual((ocr.call_args.kwargs["page_limit"], found.preview_only, found.total_page_count), (limit, preview, pages))


    def test_a_real_scan_is_read_by_this_pcs_own_reader(self):
        from alfred_ai.services.pdf_reader import Pdf
        from tests import pdf_maker
        lines = [("Bank of Baroda",), ("Statement of transactions in Savings Account 99990100001111 in INR for the period Nov 01, 2026 - Nov 30, 2026",),
                 ("DATE", "NARRATION", "WITHDRAWAL(DR)", "DEPOSIT(CR)", "BALANCE"), ("01-11-2026", "Opening Balance", "", "", "1000.00Cr"),
                 ("02-11-2026", "UPI/100000000002/synthetic", "200.00", "", "800.00Cr"), ("10-11-2026", "UPI/100000000003/synthetic", "", "500.00", "1300.00Cr"),
                 ("30-11-2026", "Closing Balance", "", "", "1300.00Cr")]
        with pdf_maker.open() as typed, pdf_maker.open() as scan:
            page = typed.new_page(width=842, height=595)
            for number, line in enumerate(lines):
                for left, text in zip((40, 130, 400, 540, 680), line):
                    page.insert_text((left, 60 + 34 * number), text, fontsize=12)
            with Pdf(typed.tobytes()) as drawn:
                picture = drawn.image(0, 200 / 72)
            scan.new_page(width=842, height=595).insert_image((0, 0, 842, 595), picture)
            raw = scan.tobytes(packed=True)
        found = statement_import._extract_statement_text(raw, ocr_page_limit=6, preview_page_limit=2, enable_isolated_ocr=True)
        read = read_layout(found.text) or self.fail(found.text)
        self.assertEqual(([(str(row[0]), str(row[2]), row[3], str(row[4])) for row in read["rows"]], read["unparsed"]),
                         ([("2026-11-02", "200.00", "debit", "800.00"), ("2026-11-10", "500.00", "credit", "1300.00")], []), found.text)


class FundStatementTests(TestCase):
    def setUp(self):
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(TemporaryDirectory(prefix="alfred-funds-synthetic-"))))
        self.enterContext(patch.object(portfolio_intelligence_service, "_get_amfi_latest_nav_report", return_value=AMFI))
        self.user = get_user_model().objects.create_user("synthetic-funds")
        self.client.force_login(self.user)

    def test_funds_are_named_by_isin_and_a_wrong_figure_stops_the_whole_table(self):
        rows, review = portfolio_intelligence_service._parse_consolidated_statement(FUNDS)
        self.assertEqual([(row["asset_name"], row["account_number"], row["units"], row["current_value"], row["amfi_scheme_code"], row["value_date"]) for row in rows], [
            ("Synthetic Focused Fund - Direct Plan - Growth", "11112222/04", "5.29", "1536.96", "999001", "2026-11-30"),
            (f"Mutual fund {ISIN_B}", "333344445555/0", "4.265", "1463.54", "", "2026-11-30")])
        self.assertEqual(review["status"], "parsed")
        wrong = ISIN_A[:-1] + str((int(ISIN_A[-1]) + 1) % 10)
        for old, new in (("5.29 ", "5.39 "), ("2,798.24", "2,798.25"), (ISIN_A, wrong), ("Grand Total", "Total")):
            with self.subTest(old=old):
                self.assertEqual(portfolio_intelligence_service._parse_consolidated_statement(FUNDS.replace(old, new))[0], [])
        self.assertEqual(portfolio_intelligence_service._parse_consolidated_statement("Some other broker"), (None, None))

    def test_a_scanned_statement_is_reviewed_then_created_with_units_and_the_date_of_its_value(self):
        from alfred_ai.services.document_extraction import ExtractedDocumentText
        with patch("apps.investments.services.portfolio_intelligence.extract_document_text",
                   return_value=ExtractedDocumentText(FUNDS, "rapidocr_pdf", 0.6, [], {})):
            document = self.upload()
        url = f"/api/investments/import-uploads/{document.pk}/"
        preview = self.client.get(url + "preview/").json()
        self.assertFalse(preview["can_confirm"])  # the return assumption is the owner's to check
        edits = [{"index": row["index"], "annual_return_rate": "0"} for row in preview["rows"]]
        response = self.client.patch(url + "preview/", json.dumps({"revision": preview["revision"], "edits": edits}), content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        preview = self.client.get(url + "preview/").json()
        self.assertTrue(preview["can_confirm"], preview)
        response = self.client.post(url + "confirm/", json.dumps({"token": preview["token"], "confirm": True}), content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        fund = Investment.objects.get(amfi_scheme_code="999001")
        self.assertEqual((fund.units, fund.current_value, fund.invested_amount, fund.value_date, fund.currency),
                         (Decimal("5.29"), Decimal("1536.96"), Decimal("1400.00"), date(2026, 11, 30), "INR"))

    def upload(self):
        response = self.client.post("/api/investments/import-pdf/", {"file": SimpleUploadedFile("cas.pdf", b"%PDF-synthetic", "application/pdf")})
        self.assertEqual(response.status_code, 201, response.content)
        return InvestmentImportDocument.objects.get()

    def test_a_slow_scan_is_kept_and_queued_instead_of_refused(self):
        with patch("apps.investments.services.portfolio_intelligence.extract_document_text", side_effect=UploadTimeout()), \
                patch("apps.investments.tasks.read_investment_document.delay") as queued:
            document = self.upload()
        queued.assert_called_once_with(document.pk)
        self.assertIn("in the background", document.summary)
        self.assertFalse(Investment.objects.exists())


class BackgroundReadTests(SimpleTestCase):
    def test_a_background_read_gets_longer_than_an_upload(self):
        import subprocess
        from alfred_ai.services import bounded_parser
        from alfred_ai.services.upload_limits import BACKGROUND_PARSER_SECONDS, parser_budget
        for seconds, expected in ((None, 90), (BACKGROUND_PARSER_SECONDS, 900)):
            with self.subTest(seconds=seconds), patch.object(bounded_parser.subprocess, "run", side_effect=subprocess.TimeoutExpired("parser", 1)) as run:
                with self.assertRaises(UploadTimeout):
                    parser_budget(bounded_parser.run_bounded_parser, seconds=seconds)("document", b"%PDF-synthetic", "scan.pdf")
                self.assertAlmostEqual(run.call_args.kwargs["timeout"], expected, delta=5)


class SideBySideBillTests(SimpleTestCase):
    def test_a_bill_with_boxes_side_by_side_gives_the_vehicle_and_every_line(self):
        from tests import pdf_maker
        rows = [("Service Pre-Invoice",), ("Customer Name", "Synthetic Owner", "Job Card Number", "RJC00SYN1"),
                ("Registration Number", "KA01SY1234", "Job Card Date", "19-12-2026 15:27"), ("Odometer Reading", "12,345", "Service Centre", "Synthetic Motors"),
                ("Parts Description",), ("3600027", "ENGINE OIL", "1.00", "100.00", "0.00", "9.00", "9.00", "9.00", "0.00", "0.00", "118.00", "118.00"),
                ("Total", "118.00", "118.00"), ("Labour Description",),
                ("GELA003", "OIL CHANGE", "1.00", "50.00", "0.00", "9.00", "4.50", "4.50", "0.00", "0.00", "59.00", "59.00"),
                ("Total", "59.00", "59.00"), ("Total Amount", "177.00"), ("Total Customer Amount", "177.00")]
        with pdf_maker.open() as pdf:
            page = pdf.new_page(width=900)
            for index, cells in enumerate(rows):
                for column, cell in enumerate(cells):
                    page.insert_text((30 + column * (190 if len(cells) < 6 else 70), 50 + index * 24), cell, fontsize=8)
            raw = pdf.tobytes()
        from io import BytesIO
        with patch("apps.mobility.services.bike_document_ai.apply_parser_learning", side_effect=lambda **kwargs: (kwargs["confidence"], [])):
            found = bike_document_ai.parse(BytesIO(raw), "bill.pdf")
        self.assertEqual((found.fields["vehicle_number"], found.fields["odometer_km"]), ("KA01SY1234", 12345))
        self.assertEqual([(item["code"], item["customer_amount"]) for item in found.fields["parts_items"] + found.fields["labour_items"]],
                         [("3600027", 118.0), ("GELA003", 59.0)])
        self.assertNotIn("does not match", found.parser_notes)
