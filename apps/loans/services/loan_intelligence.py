"""
Loan Intelligence Service
Automatically detects loan payments from expense transactions and tracks loan lifecycle.
"""
from __future__ import annotations

import re
from decimal import Decimal
from uuid import uuid4
from django.db import transaction
from django.utils import timezone
from typing import Dict, List, Optional

from apps.expenses.models import Expense
from apps.loans.models import Loan, LoanPaymentHistory
from apps.loans.money import loan_money, loan_money_float
from apps.loans.services.payment_review import opening_balance, replay_balance
from apps.reports.services import reporting_service

# Bank ACH lines cut the payee at 20 characters ("BAJAJ HOUSING FINANC"); these complete such a cut name.
KNOWN_LENDERS = (
    "Aditya Birla Finance", "Axis Bank", "Bajaj Finance", "Bajaj Finserv", "Bajaj Housing Finance", "Fullerton India",
    "HDFC Bank", "ICICI Bank", "ICICI Home Finance", "IDFC First Bank", "Kotak Mahindra Bank", "L&T Finance",
    "LIC Housing Finance", "Manappuram Finance", "Muthoot Finance", "PNB Housing Finance", "Poonawalla Fincorp",
    "State Bank of India", "Tata Capital", "Tata Capital Housing Finance",
)


def full_lender_name(name: str) -> str:
    """The known lender a cut-off name starts, when exactly one matches; otherwise the name unchanged."""
    text = " ".join(str(name or "").split())
    key = text.casefold()
    if len(key) < 8 or any(known.casefold() == key for known in KNOWN_LENDERS):
        return text
    matches = [known for known in KNOWN_LENDERS if known.casefold().startswith(key)]
    return matches[0] if len(matches) == 1 else text


class LoanIntelligenceService:
    """ML-powered loan tracking and detection."""

    LOAN_KEYWORDS = [
        "BAJAJ", "POONAWALLA", "HOUSING FINANCE", "HDFC HOME", "ICICI HOME",
        "SBI LOAN", "AXIS LOAN", "EMI", "LOAN", "FINCORP", "FINSERV",
        "BAJAJ HOUSING", "TATA CAPITAL", "FULLERTON", "MUTHOOT", "MANAPPURAM",
    ]
    SUBSCRIPTION_PROTECTED_KEYWORDS = (
        "GOOGLE PLAY",
        "PLAYSTORE",
        "GOOGLE INDIA DIGITAL",
        "NETFLIX",
        "SPOTIFY",
        "YOUTUBE",
        "SUBSCRIPTION",
        "MEMBERSHIP",
    )
    WALLET_KEYWORDS = ("GOOGLE PAY", "GOOGLEPAY", "GPAY", "G PAY")
    MANDATE_KEYWORDS = ("MANDATEEXECUTE", "AUTOPAY", "AUTO PAY", "EMANDATE", "E-MANDATE", "ENACH")

    @transaction.atomic  # all or nothing; the installed app lets one writer in at a time, so two runs cannot post one EMI twice
    def detect_loan_payments(self, user, expenses: Optional[List[Expense]] = None) -> Dict[str, any]:
        """
        Scan expense transactions to detect loan payments and auto-create/update loan records.
        """
        if expenses is None:
            loan_expenses = list(
                Expense.objects.in_rupee_totals().filter(
                    user=user,
                    direction="debit",
                    classification="loan"
                ).order_by("transaction_date", "id")
            )
        else:
            loan_expenses = [
                item for item in expenses
                if item.user_id == user.pk and item.direction == "debit" and item.classification == "loan"
            ]

        detected_loans = []
        updated_loans = []
        new_payments = []
        review_payments = []

        for expense in loan_expenses:
            if self._looks_like_non_loan_subscription(expense):
                continue
            # Check if payment is already linked
            if hasattr(expense, "linked_loan_payments") and expense.linked_loan_payments.exists():
                continue

            # The same payment from a statement that was deleted and imported again: keep its record and what was decided.
            match = self.match_expense_to_loan(user, expense)
            matched_loan = match.get("loan")
            orphans = LoanPaymentHistory.objects.filter(loan__user=user, expense_reference__isnull=True, payment_date=expense.transaction_date,
                                                        amount=loan_money(expense.amount))
            orphans = list(orphans.select_related("loan").order_by("id"))
            known = next((row for row in orphans if row.loan == matched_loan), None)
            if known is None:
                # When the debit clearly fits another loan better, the record stays for its own statement.
                needed = match["confidence"] if matched_loan and match["confidence"] >= 70 else 45
                known = next((row for row in orphans if round(self._loan_match_score(row.loan, expense)[0], 1) >= needed), None)
            if known is not None:
                known.expense_reference = expense
                known.save(update_fields=["expense_reference"])
                continue

            if matched_loan:
                # Update existing loan
                payment = self._create_payment_record(matched_loan, expense, match)
                if payment.match_status == "matched":
                    self._update_loan_from_payment(matched_loan, payment)
                updated_loans.append(matched_loan)
                new_payments.append(payment)
                if payment.match_status == "review":
                    review_payments.append(payment)
            else:
                # Create new loan from detected pattern
                new_loan = self._create_loan_from_expense(user, expense)
                if new_loan:
                    payment = self._create_payment_record(
                        new_loan,
                        expense,
                        {"confidence": 62.0, "reason": "Recurring EMI-like pattern detected from statement history."},
                    )
                    if payment.match_status == "matched":
                        self._update_loan_from_payment(new_loan, payment)
                    detected_loans.append(new_loan)
                    new_payments.append(payment)
                    review_payments.append(payment)

        if review_payments:
            reporting_service.create_system_ticket(
                user=user,
                module="loans",
                title="Loan payment matches need review",
                summary=f"{len(review_payments)} detected loan payment(s) were linked with lower confidence and may need parser or matching review.",
                context_payload={
                    "payment_ids": [item.id for item in review_payments],
                    "loans": [item.loan_id for item in review_payments],
                },
            )

        return {
            "detected_loans": len(detected_loans),
            "updated_loans": len(updated_loans),
            "new_payments": len(new_payments),
            "review_payments": len(review_payments),
            "balances_changed": sum(1 for item in new_payments if item.loan_effect_applied),
            "loans": detected_loans,
        }

    def match_expense_to_loan(self, user, expense: Expense) -> Dict[str, any]:
        """Match an expense to the most likely active loan and expose confidence metadata."""
        if self._looks_like_non_loan_subscription(expense):
            return {
                "loan": None,
                "confidence": 0.0,
                "reason": "Subscription or wallet mandate signals excluded this expense from loan matching.",
            }

        # Bank debits have no recorded currency, so only rupee loans may claim them (FIN-15).
        active_loans = list(Loan.objects.filter(user=user, is_active=True).in_rupee_totals().order_by("-updated_at", "-id"))
        best_loan = None
        best_score = 0.0
        best_reason = "No reliable loan match was found."

        for loan in active_loans:
            score, reason = self._loan_match_score(loan, expense)
            if score > best_score:
                best_loan = loan
                best_score = score
                best_reason = reason

        if best_loan and best_score >= 45:
            return {"loan": best_loan, "confidence": round(best_score, 1), "reason": best_reason}
        return {"loan": None, "confidence": round(best_score, 1), "reason": best_reason}

    def _create_loan_from_expense(self, user, expense: Expense) -> Optional[Loan]:
        """Auto-create loan from detected EMI pattern."""
        if self._looks_like_non_loan_subscription(expense):
            return None

        # Look for recurring payments (same merchant, similar amounts)
        similar_expenses = Expense.objects.in_rupee_totals().filter(
            user=user,
            direction="debit",
            classification="loan",
            company_name__iexact=expense.company_name or "",
            amount__gte=Decimal(str(expense.amount)) * Decimal("0.95"),
            amount__lte=Decimal(str(expense.amount)) * Decimal("1.05"),
        ).order_by("transaction_date")

        if similar_expenses.count() < 2:
            return None

        # Estimate loan parameters
        emi = expense.amount
        first_payment = similar_expenses.first()
        lender = full_lender_name(expense.company_name or expense.merchant) or "Unknown Lender"
        # An older statement imported later must not bring a loan that moved to another bank back to life.
        if Loan.objects.filter(user=user, closure_reason__in=("balance_transfer", "home_sold"), lender__iexact=lender[:120],
                               closed_on__gte=expense.transaction_date).exists():
            return None

        # Estimate principal (rough approximation)
        estimated_principal = emi * 24  # Assume 2-year tenure initially

        loan = Loan.objects.create(
            user=user,
            loan_type=self._infer_loan_type(lender, expense.description),
            lender=lender[:120],
            loan_account_number=expense.external_reference[:64] if expense.external_reference else "",
            principal=loan_money(estimated_principal),
            interest_rate=10.0,  # Default estimate
            emi=loan_money(emi),
            tenure_months=24,  # Default estimate
            remaining_balance=loan_money(estimated_principal),
            start_date=first_payment.transaction_date,
            is_active=True,
            status="active",
            auto_detected=True,
            verification_status="estimated",
            verification_source="emi_pattern",
            total_paid=loan_money(0),
        )

        return loan

    def _create_payment_record(self, loan: Loan, expense: Expense, match: Optional[Dict[str, any]] = None) -> LoanPaymentHistory:
        """Create payment history record from expense."""
        # Calculate principal vs interest split
        remaining = loan_money(loan.remaining_balance if loan.remaining_balance is not None else loan.principal)
        interest_component = loan_money(remaining * Decimal(str(loan.interest_rate or 0)) / Decimal("1200"))
        principal_component = loan_money(expense.amount) - interest_component
        confidence = float((match or {}).get("confidence", 0) or 0)
        reason = (match or {}).get("reason", "")
        # A blank balance is unknown, never the original principal: such a payment waits for review (audit 2026-12-22).
        current_terms = loan.is_confirmed and loan.remaining_balance is not None and not (
            loan.verified_at and expense.transaction_date <= timezone.localtime(loan.verified_at).date()
        )
        match_status = "matched" if current_terms and confidence >= 70 else "review"
        if not current_terms:
            # Only the payment amount is observed; its allocation is unknown.
            principal_component = interest_component = loan_money(0)
            reason = f"Loan terms are unconfirmed, no balance is recorded, or the payment predates the confirmed balance. {reason}"

        payment = LoanPaymentHistory.objects.create(
            loan=loan,
            payment_date=expense.transaction_date,
            amount=loan_money(expense.amount),
            principal_component=max(0, principal_component),
            interest_component=max(0, interest_component),
            principal_paid=max(0, principal_component),
            interest_paid=max(0, interest_component),
            charges_paid=0,
            penalties_paid=0,
            tax_paid=0,
            remaining_balance=max(0, remaining - principal_component) if current_terms else None,
            is_auto_detected=True,
            detection_confidence=confidence,
            detection_reason=reason[:255],
            matched_reference=(expense.external_reference or "")[:120],
            match_status=match_status,
            expense_reference=expense,
        )

        return payment

    def _update_loan_from_payment(self, loan: Loan, payment: LoanPaymentHistory):
        """Apply a matched payment to its confirmed loan."""
        opening = opening_balance(loan)
        payment.loan_effect_applied = True
        payment.save(update_fields=["loan_effect_applied"])
        loan.last_payment_date = max(filter(None, [loan.last_payment_date, payment.payment_date]))
        loan.total_paid = loan_money(loan.total_paid) + loan_money(payment.amount)
        replay_balance(loan, opening)
        payment.refresh_from_db()

        loan.save(update_fields=[
            "last_payment_date",
            "total_paid",
            "remaining_balance",
            "is_active",
            "status",
            "closed_on",
            "updated_at",
        ])

    def _infer_loan_type(self, lender: str, description: str) -> str:
        """Infer loan type from lender name and description."""
        text = f"{lender} {description}".upper()
        # Whole words only: "CARD" is not a car and an "AUTO DEBIT" mandate is not an auto loan (owner data 2026-11-20).
        rules = (
            ("home", r"\b(?:HOME|HOUSING|MORTGAGE)\b"),
            ("car", r"\b(?:CAR|VEHICLE|AUTO\s+LOAN)\b"),
            ("education", r"\b(?:EDUCATION|STUDENT)\b"),
            ("business", r"\b(?:BUSINESS|COMMERCIAL)\b"),
            ("personal", r"\b(?:PERSONAL|PL)\b"),
            ("credit_card", r"\bCARDS?\b"),
        )
        return next((loan_type for loan_type, pattern in rules if re.search(pattern, text)), "other")

    @transaction.atomic
    def consolidate_loans(
        self,
        *,
        user,
        source_loans: List[Loan],
        consolidated_loan_type: str,
        lender: str,
        loan_account_number: str,
        principal: float,
        interest_rate: float,
        emi: float,
        tenure_months: int,
        start_date,
        notes: str = "",
    ) -> Loan:
        chosen = {loan.pk for loan in source_loans}
        source_loans = list(Loan.objects.select_for_update().filter(pk__in=chosen, user=user, is_active=True).confirmed().order_by("id"))
        if len(source_loans) != len(chosen):  # read again here: another request may have closed one meanwhile
            raise ValueError("Only your active, confirmed loans can be consolidated.")
        currencies = {loan.currency for loan in source_loans}
        if len(currencies) > 1:
            raise ValueError("Only loans recorded in the same currency can be consolidated.")
        consolidation_group = uuid4().hex[:12]
        consolidated_loan = Loan.objects.create(
            user=user,
            loan_type=consolidated_loan_type,
            lender=lender,
            loan_account_number=loan_account_number,
            principal=loan_money(principal),
            interest_rate=interest_rate,
            emi=loan_money(emi),
            tenure_months=tenure_months,
            remaining_balance=loan_money(principal),
            start_date=start_date,
            status="active",
            is_active=True,
            consolidation_group=consolidation_group,
            currency=currencies.pop() if currencies else None,
            notes=notes,
        )
        homes = [loan for loan in source_loans if loan.loan_type == "home"]
        if homes and consolidated_loan_type == "home":  # the home keeps its price; the new loan's amount is not what it cost
            moved = sum((loan_money(loan.remaining_balance if loan.remaining_balance is not None else loan.principal) for loan in source_loans), loan_money(0))
            consolidated_loan.transferred_balance = min(moved, consolidated_loan.principal)
            consolidated_loan.top_up_amount = consolidated_loan.principal - consolidated_loan.transferred_balance
            consolidated_loan.home_purchase_price = sum((loan_money(loan.resolved_home_purchase_price) for loan in homes), loan_money(0))
            consolidated_loan.home_down_payment = sum((loan_money(loan.resolved_home_down_payment) for loan in homes), loan_money(0))
            consolidated_loan.home_other_upfront_payments = sum((loan_money(loan.home_other_upfront_payments) for loan in homes), loan_money(0))
            consolidated_loan.save()

        for loan in source_loans:
            loan.is_active = False
            loan.status = "prepaid"
            loan.closed_on = start_date
            loan.closure_reason = "consolidated"
            loan.consolidated_into = consolidated_loan
            loan.consolidation_group = consolidation_group
            loan.save(
                update_fields=[
                    "is_active",
                    "status",
                    "closed_on",
                    "closure_reason",
                    "consolidated_into",
                    "consolidation_group",
                    "updated_at",
                ]
            )

        return consolidated_loan

    def calculate_loan_metrics(self, user) -> Dict[str, any]:
        """Calculate comprehensive loan metrics for user."""
        from apps.expenses.services.financial_intelligence import (
            _loan_counts_toward_recurring_emi,
            _loan_reporting_balance,
            resolve_canonical_financial_baseline,
        )

        baseline = resolve_canonical_financial_baseline(user)
        today = timezone.localdate()
        all_loans = list(Loan.objects.filter(user=user).in_rupee_totals().order_by("-updated_at", "-id"))
        recurring_loans = []
        pending_foreclosure_balance = 0.0

        for loan in all_loans:
            if not loan.is_confirmed:
                continue
            balance = _loan_reporting_balance(loan, today=today)
            if loan.status == "foreclosure_pending" and round(float(balance or 0), 2) > 0:
                pending_foreclosure_balance += float(balance or 0)
            if _loan_counts_toward_recurring_emi(loan, balance):
                recurring_loans.append((loan, balance))

        total_principal = sum(float(loan.principal or 0) for loan, _ in recurring_loans)
        total_remaining = sum(float(balance or 0) for _, balance in recurring_loans)
        total_paid = sum(float(loan.total_paid or 0) for loan, _ in recurring_loans)
        total_monthly_emi = float(baseline.get("recurring_emi_burden", 0) or 0)
        monthly_income = float(baseline.get("monthly_income", 0) or 0)
        dti_ratio = float(baseline.get("loan_dti", 0) or 0)

        # Get loan breakdown by type
        loan_breakdown = []
        for loan_type, label in Loan.LOAN_TYPE_CHOICES:
            type_loans = [(loan, balance) for loan, balance in recurring_loans if loan.loan_type == loan_type]
            if type_loans:
                loan_breakdown.append({
                    "type": label,
                    "count": len(type_loans),
                    "total_emi": round(sum(float(loan.emi or 0) for loan, _ in type_loans), 2),
                    "remaining_balance": round(sum(float(balance or 0) for _, balance in type_loans), 2),
                })

        return {
            "active_loan_count": len(recurring_loans),
            "total_principal": round(total_principal, 2),
            "total_remaining": round(total_remaining, 2),
            "total_paid": round(total_paid, 2),
            "completion_percentage": round(max(0, min(100, (1 - total_remaining / total_principal) * 100)) if total_principal > 0 else 0, 2),  # of the principal, not the interest paid
            "monthly_emi_burden": round(total_monthly_emi, 2),
            "debt_to_income_ratio": round(dti_ratio, 2),
            "monthly_income": round(monthly_income, 2),
            "fixed_obligations": round(float(baseline.get("fixed_obligations", 0) or 0), 2),
            "disposable_cash_flow": round(float(baseline.get("disposable_cash_flow", 0) or 0), 2),
            "savings_capacity": round(float(baseline.get("savings_capacity", 0) or 0), 2),
            "pending_foreclosure_balance": round(pending_foreclosure_balance, 2),
            "financial_baseline": baseline,
            "loan_breakdown": loan_breakdown,
        }

    def _loan_match_score(self, loan: Loan, expense: Expense) -> tuple[float, str]:
        if self._looks_like_non_loan_subscription(expense):
            return 0.0, "Subscription or wallet mandate signals excluded this expense from loan matching."

        text = " ".join(
            part for part in [
                expense.description,
                expense.raw_description,
                expense.external_reference,
                expense.company_name,
                expense.merchant,
                expense.counterparty,
            ]
            if part
        ).upper()
        reasons = []
        score = 0.0

        normalized_account = "".join(char for char in (loan.loan_account_number or "").upper() if char.isalnum())
        if normalized_account and normalized_account[-6:] and normalized_account[-6:] in text:
            score += 62
            reasons.append("Statement text contains the loan account reference.")

        lender = (loan.lender or "").upper()
        lender_tokens = [token for token in lender.replace("&", " ").split() if len(token) > 2]
        token_hits = [token for token in lender_tokens if token in text]
        if token_hits:
            score += min(45, 15 * len(token_hits))
            reasons.append(f"Lender tokens matched: {', '.join(token_hits[:3])}.")

        amount_delta = abs(float(loan.emi or 0) - float(expense.amount or 0))
        if loan.emi and amount_delta <= max(loan_money_float(loan.emi) * 0.02, 50):
            score += 30
            reasons.append("Expense amount closely matches the configured EMI.")
        elif loan.emi and amount_delta <= max(loan_money_float(loan.emi) * 0.05, 150):
            score += 16
            reasons.append("Expense amount is within the EMI tolerance band.")

        if any(keyword in text for keyword in self.LOAN_KEYWORDS):
            score += 10
            reasons.append("Loan-related keywords were detected in the bank statement text.")

        if loan.loan_type == "credit_card" and "CARD" in text:
            score += 6
            reasons.append("Credit-card debt wording was detected.")

        return score, " ".join(reasons) if reasons else "Only weak signals matched this expense to the loan."

    def _looks_like_non_loan_subscription(self, expense: Expense) -> bool:
        text = " ".join(
            part for part in [
                expense.description,
                expense.raw_description,
                expense.external_reference,
                expense.company_name,
                expense.merchant,
                expense.counterparty,
            ]
            if part
        ).upper()

        if not text:
            return False

        category_is_subscription = (expense.category or "").lower() == "subscription"
        protected_subscription = any(keyword in text for keyword in self.SUBSCRIPTION_PROTECTED_KEYWORDS)
        if protected_subscription and (
            category_is_subscription
            or any(keyword in text for keyword in self.MANDATE_KEYWORDS)
            or "GOOGLE PLAY" in text
            or "PLAYSTORE" in text
        ):
            return True

        wallet_mandate = any(keyword in text for keyword in self.WALLET_KEYWORDS) and any(
            keyword in text for keyword in self.MANDATE_KEYWORDS
        )
        strong_loan_signal = any(keyword in text for keyword in self.LOAN_KEYWORDS)
        return wallet_mandate and not strong_loan_signal


# Singleton instance
loan_intelligence_service = LoanIntelligenceService()
