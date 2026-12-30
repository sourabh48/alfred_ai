import json
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from alfred_private_storage import private_directory
from apps.expenses.models import BankAccount, Expense
from apps.expenses.services.financial_intelligence import build_financial_intelligence
from apps.investments.models import Investment
from apps.loans.models import Loan, LoanClosureDocument, LoanForeclosureSnapshot, LoanPaymentHistory
from apps.loans.serializers import LoanSerializer
from apps.loans.services.loan_closure_parser import loan_closure_parser
from apps.loans.services.loan_foreclosure_service import loan_foreclosure_service
from apps.loans.services.loan_intelligence import loan_intelligence_service
from apps.loans.services.payment_review import (
    _apply_payment_to_loan,
    reject_subscription_false_positive_match,
    review_loan_payment_match,
)
from apps.reports.models import OperationalLog, SystemTicket


class LoanLifecycleTests(TestCase):
    def setUp(self):
        limits = self.enterContext(TemporaryDirectory(prefix="alfred-loan-lifecycle-limits-"))
        private_directory(limits)
        self.enterContext(override_settings(ALFRED_ABUSE_THROTTLE_DIR=limits))
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username="loan_user", password="Pass12345!")
        self.user.monthly_income = 100000
        self.user.save(update_fields=["monthly_income"])
        self.client = Client()
        self.client.force_login(self.user)

    def _create_foreclosure_snapshot(
        self,
        *,
        loan: Loan,
        principal: float = 100000.0,
        interest: float = 2000.0,
        charges: float = 1000.0,
        penalties: float = 500.0,
        tax: float = 500.0,
    ) -> LoanForeclosureSnapshot:
        total_amount = principal + interest + charges + penalties + tax
        document = LoanClosureDocument.objects.create(
            loan=loan,
            uploaded_file=SimpleUploadedFile("closure.txt", b"closure", content_type="text/plain"),
            file_name="closure.txt",
            extracted_text="Axis Bank foreclosure statement",
            extracted_payload={
                "document_type": "foreclosure_statement",
                "lender_name": loan.lender,
                "loan_account_number": loan.loan_account_number,
                "outstanding_principal": principal,
                "accrued_interest": interest,
                "foreclosure_charges": charges,
                "overdue_charges": penalties,
                "taxes_gst": tax,
                "total_amount_payable": total_amount,
            },
            parser_status="parsed",
            parse_confidence=0.91,
            verification_status="verified",
            closure_amount=total_amount,
            closure_date=timezone.localdate(),
        )
        snapshot = LoanForeclosureSnapshot.objects.create(
            loan=loan,
            closure_document=document,
            document_type="foreclosure_statement",
            lender_name=loan.lender,
            borrower_name=self.user.username,
            loan_account_number=loan.loan_account_number,
            statement_date=timezone.localdate(),
            effective_closure_date=timezone.localdate(),
            due_by_date=timezone.localdate(),
            outstanding_principal=principal,
            accrued_interest=interest,
            foreclosure_charges=charges,
            taxes_gst=tax,
            overdue_charges=penalties,
            total_amount_payable=total_amount,
            classification_confidence=0.91,
            linkage_confidence=0.96,
            linkage_notes="Exact deterministic match",
        )
        loan_foreclosure_service._mark_foreclosure_pending(loan, snapshot)
        return snapshot

    def test_loan_detection_skips_legacy_google_play_subscription_mandates(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="car",
            lender="Google Play Store Mandateexecute",
            loan_account_number="MANDATEEXECUTE",
            principal=10000,
            verification_status="estimated",
            interest_rate=10,
            emi=149,
            tenure_months=24,
            remaining_balance=10000,
            start_date=timezone.localdate(),
            auto_detected=True,
        )
        expense = Expense.objects.create(
            user=self.user,
            amount=149,
            classification="loan",
            category="loan",
            payment_mode="UPI",
            merchant="Google Play Store Mandateexecute",
            description="Auto-classified as loan payment: UPI-GOOGLE PLAY STORE",
            raw_description=(
                "UPI-GOOGLE PLAY STORE-PLAYSTORE@AXISBANK "
                "0000700000000925-UTIB0000553-700000000925-MANDATEEXECUTE"
            ),
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="MANDATEEXECUTE",
            counterparty="Google Play Store Mandateexecute",
            company_name="Google Play Store Mandateexecute",
        )

        result = loan_intelligence_service.detect_loan_payments(self.user)

        self.assertEqual(result["new_payments"], 0)
        self.assertEqual(result["review_payments"], 0)
        self.assertFalse(LoanPaymentHistory.objects.filter(expense_reference=expense).exists())
        self.assertFalse(SystemTicket.objects.filter(module="loans").exists())
        loan.refresh_from_db()
        self.assertEqual(loan.total_paid, 0)
        self.assertEqual(loan.remaining_balance, 10000)

    def test_rejecting_subscription_false_positive_keeps_auto_detected_loan_out_of_debt(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="car",
            lender="Google Play Store Mandateexecute",
            loan_account_number="MANDATEEXECUTE",
            principal=3576,
            verification_status="estimated",
            interest_rate=10,
            emi=149,
            tenure_months=24,
            remaining_balance=0,
            start_date=timezone.localdate(),
            status="closed",
            is_active=False,
            auto_detected=True,
            total_paid=149,
            last_payment_date=timezone.localdate(),
        )
        expense = Expense.objects.create(
            user=self.user,
            amount=149,
            classification="expense",
            category="subscription",
            payment_mode="UPI",
            merchant="Google Play",
            description="Google Play subscription mandate",
            raw_description=(
                "UPI-GOOGLE PLAY-PLAYSTORE@AXISBANK-UTIB0000553 "
                "0000400000000325-MANDATEEXECUTE"
            ),
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="MANDATEEXECUTE",
            counterparty="Google Play",
            company_name="Google Play",
        )
        payment = LoanPaymentHistory.objects.create(
            loan=loan,
            payment_date=expense.transaction_date,
            amount=149,
            principal_component=119.2,
            interest_component=29.8,
            principal_paid=119.2,
            interest_paid=29.8,
            remaining_balance=0,
            is_auto_detected=True,
            detection_confidence=62,
            detection_reason="Recurring EMI-like pattern detected from statement history.",
            matched_reference=expense.external_reference,
            match_status="review",
            loan_effect_applied=True,
            expense_reference=expense,
        )

        response = self.client.post(
            f"/api/loans/payment-history/{payment.id}/review/",
            data=json.dumps({"decision": "reject", "notes": "Google Play subscription, not EMI."}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        payment.refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(payment.match_status, "rejected")
        self.assertFalse(payment.loan_effect_applied)
        self.assertFalse(loan.is_active)
        self.assertEqual(loan.status, "closed")
        self.assertEqual(loan.remaining_balance, 0)
        self.assertEqual(loan.total_paid, 0)
        self.assertIn("excluded after review rejected", loan.notes)

    def test_subscription_false_positive_rejects_historical_matched_payment(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="car",
            lender="Google Play Playstore Axisbank Mandateexecute",
            verification_status="estimated",
            loan_account_number="MANDATEEXECUTE",
            principal=3576,
            interest_rate=10,
            emi=149,
            tenure_months=24,
            remaining_balance=0,
            start_date=timezone.localdate(),
            status="closed",
            is_active=False,
            auto_detected=True,
            total_paid=149,
            last_payment_date=timezone.localdate(),
        )
        expense = Expense.objects.create(
            user=self.user,
            amount=149,
            classification="expense",
            category="subscription",
            payment_mode="UPI",
            merchant="Google Play",
            description="Google Play subscription mandate",
            raw_description="UPI-GOOGLE PLAY-PLAYSTORE@AXISBANK-UTIB0000553-MANDATEEXECUTE",
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="MANDATEEXECUTE",
            counterparty="Google Play",
            company_name="Google Play",
        )
        payment = LoanPaymentHistory.objects.create(
            loan=loan,
            payment_date=expense.transaction_date,
            amount=149,
            principal_component=119.2,
            interest_component=29.8,
            principal_paid=119.2,
            interest_paid=29.8,
            remaining_balance=0,
            is_auto_detected=True,
            detection_confidence=82,
            detection_reason="High-confidence historical match.",
            matched_reference=expense.external_reference,
            match_status="matched",
            loan_effect_applied=True,
            expense_reference=expense,
        )

        reject_subscription_false_positive_match(
            user=self.user,
            payment_id=payment.id,
            reviewer=self.user,
            notes="Google Play subscription, not EMI.",
        )

        payment.refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(payment.match_status, "rejected")
        self.assertFalse(payment.loan_effect_applied)
        self.assertFalse(loan.is_active)
        self.assertEqual(loan.status, "closed")
        self.assertEqual(loan.remaining_balance, 0)
        self.assertTrue(
            OperationalLog.objects.filter(
                user=self.user,
                scope="loan_payment_review",
                event_type="loan_payment_subscription_false_positive_rejected",
            ).exists()
        )

    def test_detected_repayments_name_their_loan_and_offer_review_without_counting_review_rows(self):
        # LOAN-03 in-app check 2026-12-10: review matches were invisible on Loans, and nothing on the page could review them.
        today = timezone.localdate()
        loan = Loan.objects.create(user=self.user, loan_type="car", lender="Synthetic Auto", principal=200000, interest_rate=9,
                                   emi=6000, tenure_months=36, remaining_balance=180000, start_date=today - timedelta(days=90),
                                   verified_at=timezone.now())
        rows = [Expense.objects.create(user=self.user, amount=6000, classification="loan", category="loan", direction="debit",
                                       merchant="Synthetic Auto EMI", description="Synthetic Auto EMI", source="bank_statement",
                                       transaction_date=today - timedelta(days=days)) for days in (40, 10)]
        loan_intelligence_service.detect_loan_payments(self.user)
        review = list(LoanPaymentHistory.objects.filter(loan=loan).order_by("payment_date"))
        self.assertEqual([item.match_status for item in review], ["review", "review"])  # both predate the confirmed balance

        def listed():
            portfolio = build_financial_intelligence(self.user)["loan_portfolio"]
            return portfolio, {item["date"]: item for item in portfolio["detected_repayments"]}

        portfolio, by_date = listed()
        for item in review:
            row = by_date[item.payment_date.isoformat()]
            self.assertEqual((row["linked_loan"], row["match_status"], row["payment_id"]), ("Synthetic Auto", "review", item.id))
        self.assertEqual(portfolio["payment_component_totals"]["principal_paid"], 0.0)

        review_loan_payment_match(user=self.user, payment_id=review[0].id, decision="accept", reviewer=self.user)
        review_loan_payment_match(user=self.user, payment_id=review[1].id, decision="reject", reviewer=self.user)
        _, by_date = listed()
        accepted, rejected = by_date[rows[0].transaction_date.isoformat()], by_date[rows[1].transaction_date.isoformat()]
        self.assertEqual((accepted["linked_loan"], accepted["match_status"]), ("Synthetic Auto", "matched"))
        self.assertEqual((rejected["linked_loan"], rejected["match_status"], rejected["payment_id"]), ("", "", None))
        loan.refresh_from_db()
        self.assertEqual(loan.remaining_balance, 180000)  # the accepted payment predates the confirmed balance

    def test_a_payment_never_closes_a_nearly_paid_loan_and_its_reversal_restores_the_full_balance(self):
        # Owner 2026-12-09: "Ask me before closing". A balance at or under 100 used to close the loan and zero it.
        loan = Loan.objects.create(
            user=self.user, loan_type="personal", lender="Nearly Paid Bank", loan_account_number="NEAR001",
            principal=100000, interest_rate=12, emi=5000, tenure_months=24, remaining_balance=5000,
            start_date=timezone.localdate() - timedelta(days=700), status="active", is_active=True,
        )
        payment = LoanPaymentHistory.objects.create(
            loan=loan, payment_date=timezone.localdate(), amount=5000, principal_component=4940,
            interest_component=60, principal_paid=4940, interest_paid=60, remaining_balance=60,
            match_status="review", loan_effect_applied=False,
        )
        review_loan_payment_match(user=self.user, payment_id=payment.id, decision="accept", reviewer=self.user, notes="")
        loan.refresh_from_db()
        self.assertEqual((loan.status, loan.is_active, loan.closed_on), ("active", True, None))
        self.assertEqual(loan.remaining_balance, Decimal("60.00"))
        self.assertTrue(loan.nearly_paid)
        self.assertTrue(LoanSerializer(loan).data["nearly_paid"])

        # A detected payment applied before review, then rejected: the whole 4,940 principal comes back.
        detected = Loan.objects.create(
            user=self.user, loan_type="personal", lender="Detected Bank", loan_account_number="NEAR002",
            principal=100000, interest_rate=12, emi=5000, tenure_months=24, remaining_balance=5000,
            start_date=timezone.localdate() - timedelta(days=700), status="active", is_active=True,
        )
        applied = LoanPaymentHistory.objects.create(
            loan=detected, payment_date=timezone.localdate(), amount=5000, principal_component=4940,
            interest_component=60, principal_paid=4940, interest_paid=60, match_status="review",
            loan_effect_applied=True,
        )
        _apply_payment_to_loan(detected, applied)
        detected.refresh_from_db()
        self.assertEqual((detected.status, detected.remaining_balance), ("active", Decimal("60.00")))
        review_loan_payment_match(user=self.user, payment_id=applied.id, decision="reject", reviewer=self.user, notes="")
        detected.refresh_from_db()
        self.assertEqual(detected.remaining_balance, Decimal("5000.00"))
        self.assertEqual((detected.status, detected.is_active), ("active", True))
        self.assertFalse(detected.nearly_paid)

        later = LoanPaymentHistory.objects.create(loan=loan, payment_date=timezone.localdate(), amount=5000, remaining_balance=0)
        loan_intelligence_service._update_loan_from_payment(loan, later)
        loan.refresh_from_db()
        self.assertEqual((loan.status, loan.is_active, loan.remaining_balance), ("active", True, Decimal("0.00")))
        self.assertTrue(loan.nearly_paid)

    def test_accepting_historical_applied_review_payment_refreshes_latest_loan_summary(self):
        older_date = timezone.localdate() - timedelta(days=30)
        latest_date = timezone.localdate()
        loan = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Poonawalla Fincorp",
            loan_account_number="POONAWALLA001",
            principal=120000,
            interest_rate=12,
            emi=4423,
            tenure_months=24,
            remaining_balance=53076.36,
            start_date=older_date,
            status="active",
            is_active=True,
            total_paid=55249,
            last_payment_date=older_date,
        )
        older_expense = Expense.objects.create(
            user=self.user,
            amount=4428,
            classification="loan",
            category="loan",
            merchant="Poonawalla Fincorp",
            description="Poonawalla EMI",
            raw_description="UPI-POONAWALLA FINCORP EMI",
            transaction_date=older_date,
            direction="debit",
            source="bank_statement",
            external_reference="POONAWALLA-OLD",
        )
        latest_expense = Expense.objects.create(
            user=self.user,
            amount=50821,
            classification="loan",
            category="loan",
            merchant="Poonawalla Fincorp",
            description="Poonawalla large repayment",
            raw_description="UPI-POONAWALLA FINCORP LARGE REPAYMENT",
            transaction_date=latest_date,
            direction="debit",
            source="bank_statement",
            external_reference="POONAWALLA-LARGE",
        )
        LoanPaymentHistory.objects.create(
            loan=loan,
            payment_date=older_date,
            amount=4428,
            principal_component=3500,
            interest_component=928,
            principal_paid=3500,
            interest_paid=928,
            remaining_balance=102608.6,
            match_status="matched",
            loan_effect_applied=True,
            expense_reference=older_expense,
        )
        latest_payment = LoanPaymentHistory.objects.create(
            loan=loan,
            payment_date=latest_date,
            amount=50821,
            principal_component=49965.93,
            interest_component=855.07,
            principal_paid=49965.93,
            interest_paid=855.07,
            remaining_balance=52642.67,
            match_status="review",
            loan_effect_applied=True,
            expense_reference=latest_expense,
        )

        review_loan_payment_match(
            user=self.user,
            payment_id=latest_payment.id,
            decision="accept",
            reviewer=self.user,
            notes="Large repayment verified.",
        )

        loan.refresh_from_db()
        latest_payment.refresh_from_db()
        self.assertEqual(latest_payment.match_status, "matched")
        self.assertEqual(loan.last_payment_date, latest_date)
        self.assertEqual(loan.remaining_balance, Decimal("52642.67"))
        self.assertEqual(loan.total_paid, Decimal("55249.00"))

    def test_consolidate_loans_creates_new_loan_and_closes_sources(self):
        loan_one = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Lender One",
            principal=100000,
            interest_rate=12,
            emi=5200,
            tenure_months=24,
            remaining_balance=82000,
            start_date=timezone.localdate(),
        )
        loan_two = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Lender Two",
            principal=80000,
            interest_rate=13,
            emi=4300,
            tenure_months=24,
            remaining_balance=64000,
            start_date=timezone.localdate(),
        )

        response = self.client.post(
            "/api/loans/consolidate/",
            data=json.dumps({
                "loan_ids": [loan_one.id, loan_two.id],
                "loan_type": "personal",
                "lender": "Unified Finance",
                "loan_account_number": "CONS12345",
                "principal": 146000,
                "interest_rate": 10.5,
                "emi": 6900,
                "tenure_months": 36,
                "start_date": timezone.localdate().isoformat(),
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        loan_one.refresh_from_db()
        loan_two.refresh_from_db()
        consolidated = Loan.objects.get(loan_account_number="CONS12345")
        self.assertFalse(loan_one.is_active)
        self.assertFalse(loan_two.is_active)
        self.assertEqual(loan_one.status, "prepaid")
        self.assertEqual(loan_one.consolidated_into_id, consolidated.id)
        self.assertTrue(consolidated.is_active)

    def test_home_loan_serializer_derives_down_payment_from_purchase_price(self):
        serializer = LoanSerializer(
            data={
                "loan_type": "home",
                "lender": "SBI",
                "loan_account_number": "HOME-001",
                "principal": 4000000,
                "interest_rate": 8.5,
                "emi": 36500,
                "tenure_months": 240,
                "remaining_balance": 3200000,
                "home_purchase_price": 4500000,
                "home_down_payment": 0,
                "home_other_upfront_payments": 150000,
                "start_date": timezone.localdate().isoformat(),
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        loan = serializer.save(user=self.user)

        self.assertEqual(loan.home_purchase_price, 4500000.0)
        self.assertEqual(loan.home_down_payment, 500000.0)
        self.assertEqual(loan.resolved_home_down_payment, 500000.0)
        self.assertEqual(loan.resolved_home_property_acquisition_cost, 4650000.0)
        self.assertEqual(LoanSerializer(loan).data["home_down_payment"], 500000.0)

    def test_networth_endpoint_matches_canonical_balance_sheet_exactly(self):
        BankAccount.objects.create(
            user=self.user,
            bank_name="HDFC",
            account_number="000011112222",
            account_type="savings",
            current_balance=125000,
            is_active=True,
        )
        Investment.objects.create(
            user=self.user,
            asset_type="mutual_fund",
            asset_name="Index Fund",
            institution="Groww",
            invested_amount=200000,
            current_value=240000,
            annual_return_rate=11.0,
        )
        Loan.objects.create(
            user=self.user,
            loan_type="home",
            lender="SBI",
            loan_account_number="HOME-NW-001",
            principal=4000000,
            home_purchase_price=4500000,
            home_other_upfront_payments=150000,
            interest_rate=8.4,
            emi=36000,
            tenure_months=240,
            remaining_balance=3200000,
            start_date=timezone.localdate(),
            is_active=True,
            status="active",
        )

        intelligence = build_financial_intelligence(self.user)
        balance_sheet = intelligence["balance_sheet"]

        response = self.client.get("/api/loans/networth/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["net_worth"], balance_sheet["net_worth"])
        self.assertEqual(payload["assets"]["total"], balance_sheet["total_assets"])
        self.assertEqual(payload["liabilities"]["total"], balance_sheet["total_liabilities"])
        self.assertEqual(payload["assets"]["cash"], 125000.0)
        self.assertEqual(payload["assets"]["investments"], 240000.0)
        self.assertEqual(payload["assets"]["home_property_acquisition_cost"], 4650000.0)

    def test_foreclosure_parser_extracts_structured_fields(self):
        parsed = loan_closure_parser.parse_document(
            BytesIO(
                b"""
                Axis Bank Foreclosure Statement
                Borrower Name: Aarav Sharma
                Loan Account Number: AXIS123456
                Statement Date: 30/03/2026
                Closure Date: 31/03/2026
                Due By: 05/04/2026
                Outstanding Principal: INR 125000
                Accrued Interest: INR 2200
                Foreclosure Charges: INR 900
                GST: INR 162
                Overdue Charges: INR 0
                Total Amount Payable: INR 128262
                """
            ),
            "foreclosure.txt",
            user=self.user,
        )

        self.assertEqual(parsed["parser_status"], "parsed")
        self.assertEqual(parsed["payload"]["document_type"], "foreclosure_statement")
        self.assertEqual(parsed["payload"]["lender_name"], "Axis Bank")
        self.assertEqual(parsed["payload"]["borrower_name"], "Aarav Sharma")
        self.assertEqual(parsed["payload"]["loan_account_number"], "AXIS123456")
        self.assertEqual(parsed["payload"]["statement_date"], "2026-03-30")
        self.assertEqual(parsed["payload"]["effective_closure_date"], "2026-03-31")
        self.assertEqual(parsed["payload"]["due_by_date"], "2026-04-05")
        self.assertEqual(parsed["payload"]["outstanding_principal"], 125000.0)
        self.assertEqual(parsed["payload"]["accrued_interest"], 2200.0)
        self.assertEqual(parsed["payload"]["foreclosure_charges"], 900.0)
        self.assertEqual(parsed["payload"]["taxes_gst"], 162.0)
        self.assertEqual(parsed["payload"]["total_amount_payable"], 128262.0)

    def test_foreclosure_parser_ignores_empty_ocr_amount_tokens(self):
        parsed = loan_closure_parser.parse_document(
            BytesIO(
                b"""
                Axis Bank Foreclosure Statement
                Loan Account Number: AXIS123456
                Outstanding Principal: INR 125000
                Accrued Interest: ,
                Foreclosure Charges: INR 900
                Total Amount Payable: INR 125900
                """
            ),
            "foreclosure-ocr-noise.txt",
            user=self.user,
        )

        self.assertEqual(parsed["parser_status"], "parsed")
        self.assertEqual(parsed["payload"]["outstanding_principal"], 125000.0)
        self.assertEqual(parsed["payload"]["accrued_interest"], 0.0)
        self.assertEqual(parsed["payload"]["foreclosure_charges"], 900.0)
        self.assertEqual(parsed["payload"]["total_amount_payable"], 125900.0)

    def test_pending_foreclosure_keeps_liability_until_statement_reconciliation_confirms_payment(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Axis Bank",
            loan_account_number="AXIS123456",
            principal=100000,
            interest_rate=12,
            emi=5200,
            tenure_months=24,
            remaining_balance=14000,
            start_date=timezone.localdate(),
        )

        response = self.client.post(f"/api/loans/{loan.id}/payoff/", data={})
        self.assertEqual(response.status_code, 400)

        foreclosure_doc = SimpleUploadedFile(
            "closure.txt",
            b"Axis Bank loan closure letter. Loan account number AXIS123456. Foreclosure amount 14000. Closure date 30/03/2026. No due certificate.",
            content_type="text/plain",
        )
        response = self.client.post(
            f"/api/loans/{loan.id}/payoff/",
            data={"file": foreclosure_doc, "final_payment_amount": "14000"},
        )
        self.assertEqual(response.status_code, 202)
        payload = response.json()
        loan.refresh_from_db()
        snapshot = LoanForeclosureSnapshot.objects.get(loan=loan)

        self.assertFalse(loan.is_active)
        self.assertEqual(loan.status, "foreclosure_pending")
        self.assertEqual(loan.remaining_balance, 14000.0)
        self.assertIsNone(loan.closed_on)
        self.assertEqual(payload["reconciliation"]["status"], "unmatched")
        self.assertEqual(snapshot.document_type, "noc")
        self.assertEqual(snapshot.loan_account_number, "AXIS123456")
        self.assertEqual(snapshot.total_amount_payable, 14000.0)
        self.assertEqual(snapshot.reconciliation_status, "unmatched")

        before_summary = build_financial_intelligence(self.user)
        self.assertEqual(before_summary["loan_portfolio"]["foreclosure_pending_count"], 1)
        self.assertEqual(before_summary["loan_portfolio"]["pending_foreclosure_excluded_balance"], 14000.0)
        self.assertEqual(before_summary["loan_portfolio"]["reconciled_foreclosures"], 0)
        self.assertEqual(before_summary["loan_portfolio"]["manual_total_outstanding"], 14000.0)
        self.assertEqual(before_summary["balance_sheet"]["pending_foreclosure_excluded_balance"], 14000.0)
        self.assertEqual(before_summary["balance_sheet"]["total_liabilities"], 14000.0)
        self.assertEqual(before_summary["loan_portfolio"]["active_loans"], 0)

        closure_expense = Expense.objects.create(
            user=self.user,
            amount=14000,
            classification="loan",
            category="loan",
            merchant="Axis Bank",
            description="Axis Bank foreclosure payment AXIS123456",
            raw_description="AXIS BANK FORECLOSURE AXIS123456",
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="TXN-CLOSE-001",
        )
        resolved = loan_foreclosure_service.reconcile_pending_foreclosures(user=self.user, expenses=[closure_expense])

        self.assertEqual(len(resolved), 1)
        loan.refresh_from_db()
        snapshot.refresh_from_db()

        self.assertFalse(loan.is_active)
        self.assertEqual(loan.status, "foreclosed")
        self.assertEqual(loan.closure_reason, "foreclosed")
        self.assertEqual(loan.remaining_balance, 0)
        self.assertEqual(snapshot.reconciliation_status, "full_match")
        self.assertEqual(snapshot.matched_payment_total, 14000.0)
        self.assertEqual(snapshot.matched_closure_transaction_ids, [closure_expense.id])

        after_summary = build_financial_intelligence(self.user)
        self.assertEqual(after_summary["loan_portfolio"]["foreclosure_pending_count"], 0)
        self.assertEqual(after_summary["loan_portfolio"]["pending_foreclosure_excluded_balance"], 0.0)
        self.assertEqual(after_summary["loan_portfolio"]["reconciled_foreclosures"], 1)
        self.assertEqual(after_summary["balance_sheet"]["pending_foreclosure_excluded_balance"], 0.0)
        self.assertEqual(after_summary["balance_sheet"]["total_liabilities"], 0.0)
        self.assertEqual(after_summary["loan_portfolio"]["active_loans"], 0)

    def test_detect_from_expenses_confirms_a_foreclosure_whose_payment_came_later(self):
        # In-app check 2026-12-13: the payoff arrived in a reviewed statement after the letter, and nothing matched it.
        loan = Loan.objects.create(user=self.user, loan_type="personal", lender="Axis Bank", loan_account_number="AXIS123456",
                                   principal=100000, interest_rate=12, emi=5200, tenure_months=24, remaining_balance=14000,
                                   start_date=timezone.localdate())
        letter = SimpleUploadedFile("closure.txt", b"Axis Bank loan closure letter. Loan account number AXIS123456. "
                                    b"Foreclosure amount 14000. Closure date 30/03/2026. No due certificate.", content_type="text/plain")
        self.assertEqual(self.client.post(f"/api/loans/{loan.id}/payoff/", data={"file": letter, "final_payment_amount": "14000"}).status_code, 202)
        Expense.objects.create(user=self.user, amount=14000, classification="loan", category="loan", merchant="Axis Bank",
                               description="Axis Bank foreclosure payment AXIS123456", raw_description="AXIS BANK FORECLOSURE AXIS123456",
                               transaction_date=date(2026, 3, 30), direction="debit", source="bank_statement", external_reference="TXN-CLOSE-LATE")
        loan.refresh_from_db(); self.assertEqual(loan.status, "foreclosure_pending")
        response = self.client.post("/api/loans/detect-from-expenses/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["foreclosures_confirmed"], 1)
        loan.refresh_from_db()
        self.assertEqual((loan.status, loan.remaining_balance), ("foreclosed", 0))
        self.assertEqual(LoanForeclosureSnapshot.objects.get(loan=loan).reconciliation_status, "full_match")
        self.assertEqual(self.client.post("/api/loans/detect-from-expenses/").json()["foreclosures_confirmed"], 0)

    def test_foreclosure_reconciliation_allocates_exact_component_split(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Axis Bank",
            loan_account_number="AXISSETTLE001",
            principal=150000,
            interest_rate=12,
            emi=5200,
            tenure_months=36,
            remaining_balance=100000,
            start_date=timezone.localdate(),
        )
        snapshot = self._create_foreclosure_snapshot(loan=loan)
        closure_expense = Expense.objects.create(
            user=self.user,
            amount=104000,
            classification="loan",
            category="loan",
            merchant="Axis Bank",
            description="Axis Bank foreclosure payment AXISSETTLE001",
            raw_description="AXIS BANK FORECLOSURE AXISSETTLE001",
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="TXN-SETTLE-001",
        )

        resolved = loan_foreclosure_service.reconcile_snapshot(snapshot, expenses=[closure_expense])

        self.assertTrue(resolved)
        loan.refresh_from_db()
        snapshot.refresh_from_db()
        payment = LoanPaymentHistory.objects.get(loan=loan, expense_reference=closure_expense)
        self.assertEqual(loan.status, "foreclosed")
        self.assertEqual(snapshot.reconciliation_status, "full_match")
        self.assertEqual(payment.principal_paid, 100000.0)
        self.assertEqual(payment.interest_paid, 2000.0)
        self.assertEqual(payment.charges_paid, 1000.0)
        self.assertEqual(payment.penalties_paid, 500.0)
        self.assertEqual(payment.tax_paid, 500.0)
        self.assertEqual(payment.principal_component, 100000.0)
        self.assertEqual(payment.interest_component, 2000.0)
        self.assertEqual(snapshot.audit_payload["settlement_allocation"]["allocation_status"], "finalized")
        self.assertEqual(
            snapshot.audit_payload["settlement_allocation"]["allocated_components"],
            {
                "principal_paid": 100000.0,
                "interest_paid": 2000.0,
                "charges_paid": 1000.0,
                "penalties_paid": 500.0,
                "tax_paid": 500.0,
            },
        )
        serialized = LoanSerializer(loan).data
        self.assertEqual(
            serialized["latest_foreclosure_snapshot"]["settlement_allocation"]["allocated_components"]["interest_paid"],
            2000.0,
        )

    def test_foreclosure_reconciliation_stores_proportional_partial_allocation_without_closing_loan(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Axis Bank",
            loan_account_number="AXISPARTIAL001",
            principal=150000,
            interest_rate=12,
            emi=5200,
            tenure_months=36,
            remaining_balance=100000,
            start_date=timezone.localdate(),
        )
        snapshot = self._create_foreclosure_snapshot(loan=loan)
        partial_expense = Expense.objects.create(
            user=self.user,
            amount=52000,
            classification="loan",
            category="loan",
            merchant="Axis Bank",
            description="Axis Bank foreclosure payment AXISPARTIAL001",
            raw_description="AXIS BANK FORECLOSURE AXISPARTIAL001",
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="TXN-PARTIAL-001",
        )

        resolved = loan_foreclosure_service.reconcile_snapshot(snapshot, expenses=[partial_expense])

        self.assertFalse(resolved)
        loan.refresh_from_db()
        snapshot.refresh_from_db()
        allocation = snapshot.audit_payload["settlement_allocation"]
        self.assertEqual(loan.status, "foreclosure_pending")
        self.assertEqual(snapshot.reconciliation_status, "partial_match")
        self.assertEqual(allocation["allocation_status"], "provisional_partial")
        self.assertEqual(
            allocation["allocated_components"],
            {
                "principal_paid": 50000.0,
                "interest_paid": 1000.0,
                "charges_paid": 500.0,
                "penalties_paid": 250.0,
                "tax_paid": 250.0,
            },
        )
        self.assertEqual(len(allocation["expense_allocations"]), 1)
        self.assertEqual(allocation["expense_allocations"][0]["remaining_balance_after_payment"], 50000.0)
        self.assertFalse(LoanPaymentHistory.objects.filter(loan=loan).exists())

    def test_foreclosure_reconciliation_supports_split_payments_across_multiple_transactions(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Axis Bank",
            loan_account_number="AXISSPLIT001",
            principal=150000,
            interest_rate=12,
            emi=5200,
            tenure_months=36,
            remaining_balance=100000,
            start_date=timezone.localdate(),
        )
        snapshot = self._create_foreclosure_snapshot(loan=loan)
        first_split = Expense.objects.create(
            user=self.user,
            amount=60000,
            classification="loan",
            category="loan",
            merchant="Axis Bank",
            description="Axis Bank closure transfer AXISSPLIT001 tranche 1",
            raw_description="AXIS BANK FORECLOSURE AXISSPLIT001 PART 1",
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="TXN-SPLIT-001A",
        )
        second_split = Expense.objects.create(
            user=self.user,
            amount=44000,
            classification="loan",
            category="loan",
            merchant="Axis Bank",
            description="Axis Bank closure transfer AXISSPLIT001 tranche 2",
            raw_description="AXIS BANK FORECLOSURE AXISSPLIT001 PART 2",
            transaction_date=timezone.localdate() + timedelta(days=2),
            direction="debit",
            source="bank_statement",
            external_reference="TXN-SPLIT-001B",
        )

        resolved = loan_foreclosure_service.reconcile_snapshot(snapshot, expenses=[first_split, second_split])

        self.assertTrue(resolved)
        snapshot.refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(loan.status, "foreclosed")
        self.assertEqual(snapshot.reconciliation_status, "full_match")
        self.assertEqual(snapshot.matched_payment_total, 104000.0)
        self.assertEqual(snapshot.matched_closure_transaction_ids, [first_split.id, second_split.id])
        payments = list(LoanPaymentHistory.objects.filter(loan=loan).order_by("payment_date", "id"))
        self.assertEqual(len(payments), 2)
        self.assertEqual(round(sum(payment.amount for payment in payments), 2), 104000.0)
        self.assertEqual(round(sum(payment.principal_paid for payment in payments), 2), 100000.0)
        self.assertEqual(round(sum(payment.interest_paid for payment in payments), 2), 2000.0)
        self.assertEqual(round(sum(payment.charges_paid for payment in payments), 2), 1000.0)
        self.assertEqual(round(sum(payment.penalties_paid for payment in payments), 2), 500.0)
        self.assertEqual(round(sum(payment.tax_paid for payment in payments), 2), 500.0)

    def test_foreclosure_reconciliation_keeps_mismatch_unallocated(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Axis Bank",
            loan_account_number="AXISMISMATCH001",
            principal=150000,
            interest_rate=12,
            emi=5200,
            tenure_months=36,
            remaining_balance=100000,
            start_date=timezone.localdate(),
        )
        snapshot = self._create_foreclosure_snapshot(loan=loan)
        mismatch_expense = Expense.objects.create(
            user=self.user,
            amount=130000,
            classification="loan",
            category="loan",
            merchant="Axis Bank",
            description="Axis Bank foreclosure payment AXISMISMATCH001",
            raw_description="AXIS BANK FORECLOSURE AXISMISMATCH001",
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="TXN-MISMATCH-001",
        )

        resolved = loan_foreclosure_service.reconcile_snapshot(snapshot, expenses=[mismatch_expense])

        self.assertFalse(resolved)
        loan.refresh_from_db()
        snapshot.refresh_from_db()
        self.assertEqual(loan.status, "foreclosure_pending")
        self.assertEqual(snapshot.reconciliation_status, "mismatch")
        self.assertEqual(snapshot.audit_payload["settlement_allocation"]["allocation_status"], "mismatch_unallocated")
        self.assertEqual(
            snapshot.audit_payload["settlement_allocation"]["allocated_components"],
            {
                "principal_paid": 0.0,
                "interest_paid": 0.0,
                "charges_paid": 0.0,
                "penalties_paid": 0.0,
                "tax_paid": 0.0,
            },
        )
        self.assertFalse(LoanPaymentHistory.objects.filter(loan=loan).exists())

    def test_financial_summary_recomputes_foreclosure_component_totals_after_reconciliation(self):
        loan = Loan.objects.create(
            user=self.user,
            loan_type="personal",
            lender="Axis Bank",
            loan_account_number="AXISSUMMARY001",
            principal=150000,
            interest_rate=12,
            emi=5200,
            tenure_months=36,
            remaining_balance=100000,
            start_date=timezone.localdate(),
        )
        snapshot = self._create_foreclosure_snapshot(loan=loan)
        closure_expense = Expense.objects.create(
            user=self.user,
            amount=104000,
            classification="loan",
            category="loan",
            merchant="Axis Bank",
            description="Axis Bank foreclosure payment AXISSUMMARY001",
            raw_description="AXIS BANK FORECLOSURE AXISSUMMARY001",
            transaction_date=timezone.localdate(),
            direction="debit",
            source="bank_statement",
            external_reference="TXN-SUMMARY-001",
        )

        self.assertTrue(loan_foreclosure_service.reconcile_snapshot(snapshot, expenses=[closure_expense]))

        summary = build_financial_intelligence(self.user)
        self.assertEqual(summary["balance_sheet"]["total_liabilities"], 0.0)
        self.assertEqual(summary["loan_portfolio"]["active_loans"], 0)
        self.assertEqual(summary["loan_portfolio"]["manual_total_outstanding"], 0.0)
        self.assertEqual(
            summary["loan_portfolio"]["payment_component_totals"],
            {
                "principal_paid": 100000.0,
                "interest_paid": 2000.0,
                "charges_paid": 1000.0,
                "penalties_paid": 500.0,
                "tax_paid": 500.0,
            },
        )
        self.assertEqual(summary["loan_portfolio"]["detected_repayments"][0]["interest_paid"], 2000.0)
        self.assertEqual(
            summary["loan_portfolio"]["foreclosure_watchlist"][0]["settlement_allocation"]["allocated_components"]["charges_paid"],
            1000.0,
        )


class ProjectedEndDateTests(TestCase):
    def test_the_projected_end_falls_on_the_emi_day_not_today(self):
        from datetime import date
        from unittest import mock
        from apps.expenses.services import financial_intelligence as fi
        user = get_user_model().objects.create_user(username="end-day", password="x")
        loan = Loan.objects.create(user=user, loan_type="personal", lender="Synthetic Bank", principal=12000, interest_rate=0,
                                   emi=1000, tenure_months=12, remaining_balance=12000, start_date=date(2026, 1, 15))
        with mock.patch.object(fi, "_loan_reporting_balance", return_value=3000):  # three EMIs left, from the 15th
            row = fi._serialize_loans([loan], date(2026, 12, 10))[0]
        self.assertEqual(row["projected_end_date"], "2027-02-15")  # was 2027-03-10: today's day, a month late


class NeverRepaidLoanTests(TestCase):
    def test_a_loan_whose_emi_never_repays_it_has_no_payoff_month_or_date(self):
        """Audit 2026-12-22: it was shown as 600 months with an end date fifty years away."""
        from datetime import date
        from apps.expenses.services import financial_intelligence as fi
        user = get_user_model().objects.create_user(username="never-repaid", password="x")
        # 24% on 1,00,000 is 2,000 of interest a month, so 1,500 (or a blank EMI) never repays it.
        for emi in (1500, 0):
            with self.subTest(emi=emi):
                loan = Loan.objects.create(user=user, loan_type="personal", lender="Synthetic Bank", principal=100000, interest_rate=24,
                                           emi=emi, tenure_months=12, remaining_balance=100000, start_date=date(2026, 1, 15))
                row = fi._serialize_loans([loan], date(2026, 12, 10))[0]
                self.assertEqual((row["months_remaining"], row["interest_remaining"], row["projected_end_date"]), (None, None, None))
        self.assertEqual(fi._forecast_payoff_months(balance=3000, annual_rate=0, emi=1000), (3, 0.0))
        self.client.force_login(user)
        portfolio = fi.build_financial_intelligence(user)["loan_portfolio"]
        self.assertIsNone(portfolio["projected_payoff_months"])
        self.assertIsNone(portfolio["manual_interest_remaining"])


class SystemTicketTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username="ticket_user", password="Pass12345!")
        self.superuser = user_model.objects.create_superuser(username="ticket_admin", password="Pass12345!", email="admin@example.com")
        self.user_client = Client()
        self.user_client.force_login(self.user)
        self.admin_client = Client()
        self.admin_client.force_login(self.superuser)

    def test_high_severity_ticket_is_escalated_to_superuser_developers(self):
        create_response = self.user_client.post(
            "/api/reports/tickets/",
            data=json.dumps({"module": "loans", "title": "Loan parser mismatch", "summary": "Loan payment was matched to the wrong lender after statement import."}),
            content_type="application/json",
        )
        self.assertEqual(create_response.status_code, 201)
        self.assertEqual(SystemTicket.objects.count(), 1)
        ticket = SystemTicket.objects.get()
        self.assertEqual(ticket.severity, "high")
        self.assertEqual(ticket.handled_by, "developer")
        self.assertEqual(ticket.status, "open")

        user_queue = self.user_client.get("/api/reports/tickets/")
        self.assertEqual(user_queue.status_code, 200)
        self.assertEqual(len(user_queue.json()), 1)
        self.assertEqual(user_queue.json()[0]["handled_by"], "developer")

        admin_queue = self.admin_client.get("/api/reports/tickets/")
        self.assertEqual(admin_queue.status_code, 200)
        self.assertEqual(len(admin_queue.json()), 1)

    def test_medium_severity_ticket_is_auto_handled_by_alfred(self):
        create_response = self.user_client.post(
            "/api/reports/tickets/",
            data=json.dumps({"module": "reports", "title": "Chart spacing issue", "summary": "The chart card spacing looks slightly off after refresh."}),
            content_type="application/json",
        )
        self.assertEqual(create_response.status_code, 201)
        payload = create_response.json()
        self.assertEqual(payload["handled_by"], "alfred")
        self.assertEqual(payload["severity"], "medium")
        self.assertIn("internal_clock", payload)

        ticket = SystemTicket.objects.latest("id")
        self.assertEqual(ticket.status, "resolved")
        self.assertEqual(ticket.handled_by, "alfred")
        self.assertIsNotNone(ticket.resolved_at)
        self.assertIn("internal_clock", ticket.context_payload)

    def test_superuser_can_resolve_escalated_ticket(self):
        create_response = self.user_client.post(
            "/api/reports/tickets/",
            data=json.dumps({"module": "expenses", "title": "Duplicate transaction risk", "summary": "Duplicate transaction detected in the wrong account after import."}),
            content_type="application/json",
        )
        self.assertEqual(create_response.status_code, 201)
        ticket = SystemTicket.objects.get()
        self.assertEqual(ticket.handled_by, "developer")

        resolve_response = self.admin_client.patch(
            f"/api/reports/tickets/{ticket.id}/",
            data=json.dumps({"status": "resolved", "admin_note": "Fixed in import dedupe patch.", "resolution_summary": "Developer validated and resolved the high-severity import issue."}),
            content_type="application/json",
        )
        self.assertEqual(resolve_response.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, "resolved")
        self.assertEqual(ticket.admin_note, "Fixed in import dedupe patch.")
        self.assertIsNotNone(ticket.resolved_at)
