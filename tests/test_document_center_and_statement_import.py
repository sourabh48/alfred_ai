from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.utils import OperationalError
from django.test import Client, TestCase
from django.utils import timezone

from apps.expenses.models import BankAccount, Expense, StatementUpload
from datetime import date
from decimal import Decimal

from apps.expenses.services.statement_import import (
    ParsedTransaction,
    StatementTextExtraction,
    StatementParseResult,
    _extract_account_holder,
    _extract_account_number,
    classify_transaction_text,
    parse_bank_statement,
)
from apps.expenses.services.transaction_intelligence import build_user_merchant_profiles, enrich_imported_expense
from alfred_ai.services.pdf_recovery import RecoveredPdf
from apps.loans.models import Loan
from apps.mobility.models import BikeProfile


class DocumentCenterAndStatementImportTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username="doc_user", password="Pass12345!")
        self.client = Client()
        self.client.force_login(self.user)

    def confirm_preview(self, response):
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['imported_count'], 0)
        identity = response.json()['upload']['id']
        preview = self.client.get(f'/api/expenses/uploads/{identity}/preview/').json()
        confirmation = self.client.post(f'/api/expenses/uploads/{identity}/confirm/',
            {'confirm': True, 'token': preview['token']}, content_type='application/json')
        self.assertEqual(confirmation.status_code, 200, confirmation.content)
        return confirmation

    def test_documents_page_renders_for_authenticated_user(self):
        response = self.client.get("/documents/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your documents")
        self.assertContains(response, "Statements")
        self.assertContains(response, "Loan papers")

    def test_statement_upload_persists_parser_metadata_even_without_transactions(self):
        parsed = StatementParseResult(
            bank_name="HDFC Bank",
            account_holder="Doc User",
            account_number="1234567890",
            statement_start=None,
            statement_end=None,
            transactions=[],
            statement_kind="credit_card_statement",
            parser_status="needs_review",
            confidence=0.61,
            source_text="Credit card statement. Minimum amount due. Card ending 7890.",
            loan_hints={"loan_type": "credit_card"},
        )
        statement_file = SimpleUploadedFile("credit-card.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

        with patch("apps.expenses.views.parse_bank_statement", return_value=parsed), patch(
            "apps.expenses.views.loan_intelligence_service.detect_loan_payments",
            return_value={
                "detected_loans": 0,
                "updated_loans": 0,
                "new_payments": 0,
                "review_payments": 0,
            },
        ):
            response = self.client.post(
                "/api/expenses/import-statement/",
                data={
                    "statement_kind": "credit_card_statement",
                    "statement": statement_file,
                },
            )

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertIn("No entries could be read", payload["detail"])
        self.assertEqual(payload["upload"]["parser_status"], "needs_review")
        self.assertEqual(payload["upload"]["source"], "credit_card_statement")

        upload = StatementUpload.objects.get()
        self.assertFalse(BankAccount.objects.exists())
        self.assertEqual(upload.source, "credit_card_statement")
        self.assertEqual(upload.parser_status, "needs_review")
        self.assertAlmostEqual(upload.parse_confidence, 0.61)
        self.assertIsNone(upload.bank_account_id)
        self.assertEqual(upload.extracted_payload["loan_hints"]["loan_type"], "credit_card")

    def test_malformed_statement_pdf_is_stored_for_review_instead_of_crashing(self):
        statement_file = SimpleUploadedFile("hdfc statement.pdf", b"%PDF-1.7 truncated", content_type="application/pdf")

        with patch(
            "apps.expenses.views.loan_intelligence_service.detect_loan_payments",
            return_value={
                "detected_loans": 0,
                "updated_loans": 0,
                "new_payments": 0,
                "review_payments": 0,
            },
        ):
            response = self.client.post(
                "/api/expenses/import-statement/",
                data={
                    "statement_kind": "bank_statement",
                    "statement": statement_file,
                },
            )

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertIn("No entries could be read", payload["detail"])
        self.assertEqual(payload["imported_count"], 0)
        self.assertEqual(payload["upload"]["parser_status"], "failed")
        self.assertIn("PDF reader", payload["parser_notes"])

        upload = StatementUpload.objects.latest("id")
        self.assertEqual(upload.parser_status, "failed")
        self.assertIn("parser_notes", upload.extracted_payload)

    def test_parse_bank_statement_confidence_is_capped_after_learning_adjustment(self):
        extraction = StatementTextExtraction(
            text="HDFC BANK Statement of account Account No: 1234567890",
            notes=[],
            preview_only=False,
        )

        with patch("apps.expenses.services.statement_import._extract_statement_text", return_value=extraction), patch(
            "apps.expenses.services.statement_import.apply_parser_learning",
            return_value=(1.42, []),
        ):
            parsed = parse_bank_statement(BytesIO(b"%PDF-1.4 fake"))

        self.assertEqual(parsed.confidence, 0.99)

    def test_parse_bank_statement_recovers_hdfc_credit_card_rows(self):
        extraction = StatementTextExtraction(
            text="""
            HDFC BANK Diners Privilege Credit Card Statement
            Credit Card No. 00361010XXXX2088
            DATE&TIME TRANSACTIONDESCRIPTION REWARDS AMOUNT P1
            19/02/2026|00:00 IGST-VPS2605102613986-RATE 18.0-29(Ref# 17800192200219999997420) 95.21
            Share the benefits, 02/03/2026| 16:27 BPPYCCPAYMENTDP2160616DNF5YVVTIM(Ref# ST260620083000010100970) +1,310.00
            17/03/2026| 15:09 BPPYCCPAYMENTDP2160768UZCWT1NI1(Ref# ST260770083000010104369) +24,703.00
            19/03/2026|00:00 FINANCE CHARGES(Ref#17800192200319999997400) 779.63
            """,
            notes=[],
            preview_only=False,
        )

        with patch("apps.expenses.services.statement_import._extract_statement_text", return_value=extraction), patch(
            "apps.expenses.services.statement_import.apply_parser_learning",
            return_value=(0.9, []),
        ):
            parsed = parse_bank_statement(BytesIO(b"%PDF-1.4 fake"))

        self.assertEqual(parsed.statement_kind, "credit_card_statement")
        self.assertEqual(parsed.parser_status, "parsed")
        self.assertEqual(len(parsed.transactions), 4)
        self.assertEqual([item.direction for item in parsed.transactions], ["debit", "credit", "credit", "debit"])
        self.assertEqual([item.amount for item in parsed.transactions],
                         [Decimal("95.21"), Decimal("1310.00"), Decimal("24703.00"), Decimal("779.63")])
        self.assertEqual(parsed.transactions[1].category, "transfer")
        self.assertEqual(parsed.transactions[3].classification, "expense")
        self.assertEqual(parsed.transactions[3].category, "bills")

    def test_statement_upload_list_exposes_parser_notes_and_transaction_flag(self):
        StatementUpload.objects.create(
            user=self.user,
            source="bank_statement",
            file_name="review.pdf",
            parser_status="needs_review",
            parse_confidence=0.62,
            extracted_payload={"parser_notes": "Recovered metadata only."},
            imported_count=0,
        )

        response = self.client.get("/api/expenses/uploads/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload[0]["parser_notes"], "Recovered metadata only.")
        self.assertFalse(payload[0]["has_transactions"])

    def test_parse_bank_statement_uses_repaired_pdf_ocr_preview_for_metadata(self):
        preview_text = """
        HDFC BANK
        Statement of account
        Account No : 50100000000001 PRIME
        MR AARAV SHARMA
        Statement of accountFrom : 31/03/2025 To : 30/03/2026
        Date Narration Chq./Ref.No. Value Dt Withdrawal Amt. Deposit Amt. Closing Balance
        """

        with patch("apps.expenses.services.statement_import._extract_with_pypdf", return_value=""), patch(
            "apps.expenses.services.statement_import._extract_with_own_reader",
            return_value="",
        ), patch(
            "apps.expenses.services.statement_import.rebuild_orphaned_pdf",
            return_value=RecoveredPdf(repaired_bytes=b"%PDF-1.7 repaired", page_count=123),
        ), patch(
            "apps.expenses.services.statement_import._extract_with_ocr",
            return_value=preview_text,
        ):
            from apps.expenses.services.statement_import import parse_bank_statement

            parsed = parse_bank_statement(BytesIO(b"%PDF-1.7 broken"))

        self.assertEqual(parsed.bank_name, "HDFC Bank")
        self.assertEqual(parsed.account_number, "50100000000001 PRIME")
        self.assertEqual(parsed.account_holder, "Aarav Sharma")
        self.assertEqual(parsed.statement_kind, "bank_statement")
        self.assertEqual(parsed.parser_status, "needs_review")
        self.assertEqual(parsed.transactions, [])
        self.assertLessEqual(parsed.confidence, 0.62)
        self.assertIn("OCR preview recovered header data", parsed.parser_notes)

    def test_parse_bank_statement_keeps_partial_ocr_transactions_for_repaired_pdf(self):
        preview_text = """
        HDFC BANK
        Statement of account
        Account No : 50100000000001 PRIME
        MR AARAV SHARMA
        Statement of accountFrom : 31/03/2025 To : 30/03/2026
        Date Narration Chq./Ref.No. Value Dt Withdrawal Amt. Deposit Amt. Closing Balance
        31/03/25 UPI-CAFE LAZY LAD-Q900000493@YBL-YESB0YBLUPI-100000000974-UPI 0000100000000974 01/04/25 560.00 50000.81
        """

        with patch("apps.expenses.services.statement_import._extract_with_pypdf", return_value=""), patch(
            "apps.expenses.services.statement_import._extract_with_own_reader",
            return_value="",
        ), patch(
            "apps.expenses.services.statement_import.rebuild_orphaned_pdf",
            return_value=RecoveredPdf(repaired_bytes=b"%PDF-1.7 repaired", page_count=123),
        ), patch(
            "apps.expenses.services.statement_import._extract_with_ocr",
            return_value=preview_text,
        ):
            from apps.expenses.services.statement_import import parse_bank_statement

            parsed = parse_bank_statement(BytesIO(b"%PDF-1.7 broken"))

        self.assertEqual(parsed.parser_status, "needs_review")
        self.assertTrue(parsed.preview_only)
        self.assertEqual(parsed.processed_page_count, 2)
        self.assertEqual(parsed.total_page_count, 123)
        self.assertEqual(parsed.preview_transaction_count, 1)
        self.assertEqual(len(parsed.transactions), 1)
        self.assertIn("partial slice", parsed.parser_notes)

    def test_google_play_mandate_is_classified_as_subscription_not_loan(self):
        details = classify_transaction_text(
            "UPI-GOOGLE PLAY STORE-PLAYSTORE@AXISBANK 0000700000000925 -UTIB0000553-700000000925-MANDATEEXECUTE",
            "debit",
        )

        self.assertEqual(details["classification"], "expense")
        self.assertEqual(details["category"], "subscription")
        self.assertEqual(details["merchant"], "Google Play")
        self.assertEqual(details["company_name"], "Google Play")

    def test_a_loan_foreclosure_payment_is_a_loan_payment_not_spending(self):
        # In-app check 2026-12-13: a 1,02,360 payoff labelled only "FORECLOSURE" counted as "other" spending.
        for text in ("DEMO LENDER FORECLOSURE DEMO-LN-7788", "NEFT-LOAN PRECLOSURE AMT", "PRE-CLOSURE CHARGES SYN FIN"):
            details = classify_transaction_text(text, "debit")
            self.assertEqual((details["classification"], details["category"]), ("loan", "loan"), text)
        self.assertEqual(classify_transaction_text("SYNTHETIC CLOSURE SALE STORE", "debit")["category"], "other")

    def test_google_pay_mandate_is_classified_as_transfer_not_loan(self):
        details = classify_transaction_text(
            "UPI-GOOGLE PAY INDIA PVT LTD-GPAY@AXISBANK 0000700000000925-UTIB0000553-MANDATEEXECUTE",
            "debit",
        )

        self.assertEqual(details["classification"], "other")
        self.assertEqual(details["category"], "transfer")
        self.assertEqual(details["merchant"], "Google Pay")
        self.assertEqual(details["company_name"], "Google Pay")

    def test_a_brand_that_only_ends_in_ola_is_not_a_taxi(self):
        self.assertEqual(classify_transaction_text("UPI-OLACABS-RIDE", "debit")["category"], "travel")
        for name in ("MOTOROLA STORE", "CHOCOLATE HOUSE", "MADEUPUBERA"):  # audit 2026-12-28
            self.assertEqual(classify_transaction_text(f"UPI-{name}", "debit")["category"], "other")
        self.assertEqual(classify_transaction_text("UPI-UBER INDIA", "debit")["category"], "travel")

    def test_the_word_credit_is_not_the_company_cred(self):
        self.assertNotEqual(classify_transaction_text("CREDIT INTEREST CAPITALISED", "credit")["company_name"], "Cred")
        self.assertEqual(classify_transaction_text("UPI-CRED-PAYMENT", "debit")["company_name"], "Cred")

    def test_merchant_profiles_reinterpret_legacy_google_play_rows(self):
        for index in range(2):
            Expense.objects.create(
                user=self.user,
                amount=2.0,
                classification="loan",
                category="loan",
                payment_mode="UPI",
                merchant="Google Play Store Mandateexecute",
                description="Auto-classified as loan payment: UPI-GOOGLE PLAY STORE",
                raw_description="UPI-GOOGLE PLAY STORE-PLAYSTORE@AXISBANK-UTIB0000553-MANDATEEXECUTE",
                transaction_date=date(2026, 4, 1),
                direction="debit",
                source="bank_statement",
                external_reference=f"GPAY-{index}",
                counterparty="Google Play Store Mandateexecute",
                company_name="Google Play Store Mandateexecute",
            )

        profiles = build_user_merchant_profiles(user=self.user)

        google_play_profile = profiles.get(("debit", "GOOGLE PLAY"))
        self.assertIsNotNone(google_play_profile)
        self.assertEqual(google_play_profile["classification"], "expense")
        self.assertEqual(google_play_profile["category"], "subscription")

    def test_merchant_profiles_do_not_learn_google_pay_mandate_as_loan(self):
        for index in range(2):
            Expense.objects.create(
                user=self.user,
                amount=1499.0,
                classification="loan",
                category="loan",
                payment_mode="UPI",
                merchant="Google Pay India Pvt Ltd",
                description="Auto-classified as loan payment: UPI-GOOGLE PAY INDIA PVT LTD",
                raw_description="UPI-GOOGLE PAY INDIA PVT LTD-GPAY@AXISBANK-UTIB0000553-MANDATEEXECUTE",
                transaction_date=date(2026, 4, 1),
                direction="debit",
                source="manual",
                external_reference=f"GPAY-M-{index}",
                counterparty="Google Pay India Pvt Ltd",
                company_name="Google Pay India Pvt Ltd",
            )

        profiles = build_user_merchant_profiles(user=self.user)

        google_pay_profile = profiles.get(("debit", "GOOGLE PAY"))
        self.assertIsNotNone(google_pay_profile)
        self.assertEqual(google_pay_profile["classification"], "other")
        self.assertEqual(google_pay_profile["category"], "transfer")

    def test_enrich_imported_expense_reuses_dominant_merchant_history(self):
        for index in range(2):
            Expense.objects.create(
                user=self.user,
                amount=499.0,
                classification="expense",
                category="subscription",
                payment_mode="ACH",
                merchant="Adobe India",
                description="Creative Cloud recurring charge",
                raw_description="ACH D- ADOBE INDIA-IDFCFIRSTBQE",
                transaction_date=date(2026, 4, 1),
                direction="debit",
                source="manual",
                external_reference=f"ADOBE-{index}",
                counterparty="Adobe India",
                company_name="Adobe India",
            )

        enriched = enrich_imported_expense(
            user=self.user,
            amount=499.0,
            classification="expense",
            category="other",
            payment_mode="ACH",
            merchant="Adobe India",
            description="ACH D- ADOBE INDIA-IDFCFIRSTBQE",
            raw_description="ACH D- ADOBE INDIA-IDFCFIRSTBQE",
            direction="debit",
            transaction_date=date(2026, 4, 2),
            external_reference="ADOBE-NEW",
            counterparty="Adobe India",
            company_name="Adobe India",
        )

        self.assertEqual(enriched["classification"], "expense")
        self.assertEqual(enriched["category"], "subscription")
        self.assertEqual(enriched["merchant"], "Adobe India")
        self.assertEqual(enriched["company_name"], "Adobe India")

    def test_a_loan_statements_outstanding_balance_is_never_counted_as_cash(self):
        """Audit 2026-12-22: a confirmed loan statement made a cash account holding the amount owed."""
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        parsed = StatementParseResult(
            bank_name="Example Finance", account_holder="Doc User", account_number="LN0099887766",
            statement_start=date(2026, 11, 1), statement_end=date(2026, 11, 30),
            transactions=[ParsedTransaction(
                transaction_date=date(2026, 11, 5), amount=12668.0, closing_balance=450000.0, direction="credit",
                classification="loan", category="loan", payment_mode="NACH", merchant="Example Finance",
                description="EMI received", raw_description="EMI RECEIVED", external_reference="LNEMI0001",
                counterparty="Example Finance", company_name="Example Finance")],
            statement_kind="loan_statement", parser_status="parsed", confidence=0.9, source_text="Synthetic loan statement",
            loan_hints={}, parser_notes="",
        )
        statement_file = SimpleUploadedFile("loan-statement.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
        with patch("apps.expenses.views.parse_bank_statement", return_value=parsed):
            self.confirm_preview(self.client.post("/api/expenses/import-statement/", data={"statement": statement_file}))
        self.assertEqual(StatementUpload.objects.get(file_name="loan-statement.pdf").source, "loan_statement")
        account = BankAccount.objects.get(user=self.user)
        self.assertIsNone(account.current_balance)
        self.assertEqual(resolve_canonical_financial_baseline(self.user)["liquid_cash"], 0)

    def test_partial_ocr_statement_upload_imports_preview_rows_and_tracks_progress(self):
        parsed = StatementParseResult(
            bank_name="HDFC Bank",
            account_holder="Doc User",
            account_number="1234567890",
            statement_start=date(2025, 3, 31),
            statement_end=date(2026, 3, 30),
            transactions=[
                ParsedTransaction(
                    transaction_date=date(2025, 4, 1),
                    amount=560.0,
                    closing_balance=50000.81,
                    direction="debit",
                    classification="expense",
                    category="food",
                    payment_mode="UPI",
                    merchant="Cafe Lazy Lad",
                    description="Cafe Lazy Lad purchase",
                    raw_description="UPI-CAFE LAZY LAD",
                    external_reference="0000100000000974",
                    counterparty="Cafe Lazy Lad",
                    company_name="Cafe Lazy Lad",
                ),
            ],
            statement_kind="bank_statement",
            parser_status="needs_review",
            confidence=0.64,
            source_text="Recovered OCR preview text",
            loan_hints={},
            parser_notes="OCR preview recovered 1 transaction row from the first repaired pages.",
            preview_only=True,
            processed_page_count=2,
            total_page_count=123,
            preview_transaction_count=1,
        )
        statement_file = SimpleUploadedFile("hdfc-preview.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

        with patch("apps.expenses.views.parse_bank_statement", return_value=parsed), patch(
            "apps.expenses.views.loan_intelligence_service.detect_loan_payments",
            return_value={
                "detected_loans": 0,
                "updated_loans": 0,
                "new_payments": 0,
                "review_payments": 0,
            },
        ):
            response = self.client.post("/api/expenses/import-statement/", data={"statement": statement_file})

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload["imported_count"], 0)
        self.assertFalse(Expense.objects.exists())
        self.assertEqual(self.confirm_preview(response).json()['imported_count'], 1)
        upload = StatementUpload.objects.get(file_name="hdfc-preview.pdf")
        self.assertEqual(upload.parser_status, "needs_review")
        self.assertEqual(upload.imported_count, 1)
        self.assertTrue(upload.extracted_payload["preview_only"])
        self.assertEqual(upload.extracted_payload["ocr_progress"]["processed_pages"], 2)
        self.assertEqual(upload.extracted_payload["ocr_progress"]["total_pages"], 123)

    def test_statement_confirmation_does_not_approve_separate_loan_postings(self):
        parsed = StatementParseResult(
            bank_name="HDFC Bank",
            account_holder="Doc User",
            account_number="1234567890",
            statement_start=date(2026, 3, 1),
            statement_end=date(2026, 3, 31),
            transactions=[
                ParsedTransaction(
                    transaction_date=date(2026, 3, 15),
                    amount=5200.0,
                    closing_balance=44220.81,
                    direction="debit",
                    classification="loan",
                    category="loan",
                    payment_mode="UPI",
                    merchant="Axis Bank",
                    description="Axis loan payment",
                    raw_description="UPI AXIS LOAN PAYMENT",
                    external_reference="LOCK-TXN-001",
                    counterparty="Axis Bank",
                    company_name="Axis Bank",
                ),
            ],
            statement_kind="bank_statement",
            parser_status="parsed",
            confidence=0.91,
            source_text="Axis loan payment",
            loan_hints={},
            parser_notes="",
        )
        statement_file = SimpleUploadedFile("locked-follow-up.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

        with patch("apps.expenses.views.parse_bank_statement", return_value=parsed), patch(
            "apps.expenses.services.statement_lifecycle.loan_intelligence_service.detect_loan_payments",
            side_effect=OperationalError("database is locked"),
        ) as detection:
            response = self.client.post("/api/expenses/import-statement/", data={"statement": statement_file})

            self.assertEqual(self.confirm_preview(response).json()['imported_count'], 1)
            detection.assert_not_called()

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload["imported_count"], 0)
        self.assertEqual(payload["loan_detection"]["new_payments"], 0)
        self.assertTrue(StatementUpload.objects.filter(file_name="locked-follow-up.pdf", imported_count=1).exists())

    def test_account_number_extraction_does_not_confuse_account_branch(self):
        text = """
        HDFC BANK
        Account Branch : EXAMPLE PARK BENGALURU
        Account No : 50100000000001 PRIME
        """

        self.assertEqual(_extract_account_number(text), "50100000000001 PRIME")

    def test_account_holder_extraction_stops_before_location_tokens(self):
        text = """
        MR AARAV SHARMA BENGALURU
        KARNATAKA
        """

        self.assertEqual(_extract_account_holder(text), "Aarav Sharma")

    def test_dashboard_returns_balance_sheet_without_expense_history(self):
        BankAccount.objects.create(
            user=self.user,
            bank_name="State Bank of India",
            account_number="SBI123456789",
            account_type="savings",
            current_balance=125000,
            is_primary=True,
        )
        BikeProfile.objects.create(
            user=self.user,
            display_name="Honda Activa",
            model_name="Activa",
            vehicle_type="scooter",
            bike_class="scooter",
            usage_pattern="personal",
            estimated_market_value=70000,
        )

        response = self.client.get("/api/expenses/dashboard/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["summary"]["risk_level"], "Limited data")
        self.assertEqual(payload["balance_sheet"]["total_assets"], 195000)
        self.assertEqual(payload["balance_sheet"]["total_liabilities"], 0)
        self.assertEqual(payload["balance_sheet"]["net_worth"], 195000)
        self.assertEqual(len(payload["balance_sheet"]["vehicle_positions"]), 1)
        self.assertEqual(payload["balance_sheet"]["vehicle_positions"][0]["bucket"], "asset")
        self.assertEqual(payload["balance_sheet"]["vehicle_positions"][0]["recognized_value"], 70000)

    def test_partial_overlap_statement_still_imports_new_rows_when_reference_repeats(self):
        first = StatementParseResult(
            bank_name="HDFC Bank",
            account_holder="Doc User",
            account_number="1234567890",
            statement_start=None,
            statement_end=None,
            transactions=[
                ParsedTransaction(
                    transaction_date=date(2026, 3, 2),
                    amount=200.0,
                    closing_balance=800.0,
                    direction="debit",
                    classification="expense",
                    category="shopping",
                    payment_mode="CARD",
                    merchant="Store Alpha",
                    description="Store Alpha purchase",
                    raw_description="CARD STORE ALPHA REF1234567890",
                    external_reference="REF1234567890",
                    counterparty="Store Alpha",
                    company_name="Store Alpha",
                ),
            ],
            statement_kind="bank_statement",
            parser_status="parsed",
            confidence=0.91,
            source_text="first statement",
            loan_hints={},
            parser_notes="",
        )
        second = StatementParseResult(
            bank_name="HDFC Bank",
            account_holder="Doc User",
            account_number="1234567890",
            statement_start=None,
            statement_end=None,
            transactions=[
                ParsedTransaction(
                    transaction_date=date(2026, 3, 2),
                    amount=200.0,
                    closing_balance=800.0,
                    direction="debit",
                    classification="expense",
                    category="shopping",
                    payment_mode="CARD",
                    merchant="Store Alpha",
                    description="Store Alpha purchase",
                    raw_description="CARD STORE ALPHA REF1234567890",
                    external_reference="REF1234567890",
                    counterparty="Store Alpha",
                    company_name="Store Alpha",
                ),
                ParsedTransaction(
                    transaction_date=date(2026, 3, 2),
                    amount=200.0,
                    closing_balance=600.0,
                    direction="debit",
                    classification="expense",
                    category="fuel",
                    payment_mode="UPI",
                    merchant="Fuel Point",
                    description="Fuel refill",
                    raw_description="UPI FUEL POINT REF1234567890",
                    external_reference="REF1234567890",
                    counterparty="Fuel Point",
                    company_name="Fuel Point",
                ),
            ],
            statement_kind="bank_statement",
            parser_status="parsed",
            confidence=0.92,
            source_text="second statement",
            loan_hints={},
            parser_notes="",
        )
        statement_file = SimpleUploadedFile("hdfc-overlap.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

        with patch("apps.expenses.views.parse_bank_statement", side_effect=[first, second]), patch(
            "apps.expenses.views.loan_intelligence_service.detect_loan_payments",
            return_value={
                "detected_loans": 0,
                "updated_loans": 0,
                "new_payments": 0,
                "review_payments": 0,
            },
        ):
            first_response = self.client.post("/api/expenses/import-statement/", data={"statement": statement_file})
            second_response = self.client.post(
                "/api/expenses/import-statement/",
                data={"statement": SimpleUploadedFile("hdfc-overlap-2.pdf", b"%PDF-1.4 fake", content_type="application/pdf")},
            )

        self.assertEqual(first_response.status_code, 201)
        self.assertEqual(second_response.status_code, 201)
        self.assertEqual(self.confirm_preview(first_response).json()["imported_count"], 1)
        second_confirmation = self.confirm_preview(second_response).json()
        self.assertEqual(second_confirmation["imported_count"], 1)
        self.assertEqual(second_confirmation["skipped_count"], 1)
        self.assertTrue(
            StatementUpload.objects.filter(file_name="hdfc-overlap-2.pdf", imported_count=1).exists()
        )

    def test_loan_import_returns_document_type_and_confidence(self):
        loan_file = SimpleUploadedFile("sanction-letter.pdf", b"%PDF-1.4 fake", content_type="application/pdf")

        with patch(
            "apps.loans.views.loan_pdf_parser.parse_document",
            return_value={
                "document_type": "sanction_letter",
                "confidence": 0.84,
                "extracted_text": "Sanction letter",
                "loans": [
                    {
                        "lender": "Axis Bank",
                        "loan_type": "personal",
                        "loan_account_number": "AXIS-PL-001",
                        "principal": 250000,
                        "interest_rate": 11.5,
                        "emi": 8450,
                        "tenure_months": 36,
                        "remaining_balance": 250000,
                        "start_date": timezone.localdate(),
                    }
                ],
            },
        ):
            response = self.client.post("/api/loans/import-pdf/", data={"file": loan_file})

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload["document_type"], "sanction_letter")
        self.assertAlmostEqual(payload["parse_confidence"], 0.84)
        self.assertEqual(payload['loans'], [])
        preview = self.client.get(f"/api/loans/import-uploads/{payload['upload']['id']}/preview/").json()
        self.assertEqual(preview['rows'][0]['loan_type'], 'personal')
        self.assertEqual(preview['state'], 'pending')
        self.assertEqual(payload['upload']['parser_status'], 'needs_review')
        self.assertFalse(Loan.objects.filter(user=self.user, loan_account_number='AXIS-PL-001').exists())
