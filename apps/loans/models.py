from django.conf import settings
from django.db import models
from django.utils import timezone
from decimal import Decimal

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE
from .money import LoanMoneyField, loan_money

# shortcut: one figure in the loan's own currency; scale it per currency if non-rupee loans need it.
NEARLY_PAID = Decimal("100")  # at or below this the loans page asks the owner to close the loan


class LoanQuerySet(models.QuerySet):
    def in_rupee_totals(self):
        """Loans that join rupee totals and bank-payment matching: INR, or never recorded (the legacy INR convention).

        Other currencies are reported as separate groups; there is no FX conversion (FIN-15).
        """
        return self.filter(models.Q(currency__isnull=True) | models.Q(currency=RUPEE))

    def in_other_currencies(self):
        return self.exclude(currency__isnull=True).exclude(currency=RUPEE)

    def confirmed(self):
        """Loans whose terms the owner confirmed; the queryset form of Loan.is_confirmed. An estimate is never a figure."""
        return self.filter(verification_status="confirmed")


class Loan(models.Model):
    VERIFICATION_CHOICES = [
        ("estimated", "Estimated - needs review"),
        ("needs_review", "Needs review"),
        ("confirmed", "Confirmed"),
    ]
    VERIFICATION_SOURCE_CHOICES = [
        ("user", "User recorded"),
        ("emi_pattern", "Recurring payment estimate"),
        ("legacy_inference", "Legacy inferred record"),
        ("bureau", "Bureau report"),
    ]
    LOAN_TYPE_CHOICES = [
        ("home", "Home Loan"),
        ("personal", "Personal Loan"),
        ("car", "Car Loan"),
        ("education", "Education Loan"),
        ("business", "Business Loan"),
        ("credit_card", "Credit Card Debt"),
        ("other", "Other"),
    ]

    STATUS_CHOICES = [
        ("active", "Active"),
        ("foreclosure_pending", "Foreclosure Pending"),
        ("foreclosed", "Foreclosed"),
        ("closed", "Closed"),
        ("defaulted", "Defaulted"),
        ("prepaid", "Prepaid"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="loans")
    loan_type = models.CharField(max_length=50, choices=LOAN_TYPE_CHOICES, default="other")
    lender = models.CharField(max_length=120, blank=True)
    loan_account_number = models.CharField(max_length=64, blank=True)
    principal = LoanMoneyField(max_digits=14, decimal_places=2)
    interest_rate = models.FloatField()
    emi = LoanMoneyField(max_digits=14, decimal_places=2)
    tenure_months = models.PositiveIntegerField(default=12)
    remaining_balance = LoanMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)
    home_purchase_price = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    home_down_payment = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    home_other_upfront_payments = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    # Contract denomination of every amount on this loan; null means not recorded and is never guessed (FIN-15).
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, null=True, blank=True, default=None)
    start_date = models.DateField()
    closed_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    consolidated_into = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="consolidated_loans",
    )
    consolidation_group = models.CharField(max_length=64, blank=True)
    closure_reason = models.CharField(max_length=30, blank=True)
    # The owner's answer about the home of a closed loan (services/home_question.py); "ask" was set once, on loans closed before ALFRED kept such homes.
    HOME_CHECK_CHOICES = [("ask", "Not answered yet"), ("own", "Still owned"), ("same", "Same home as a newer loan")]
    home_check = models.CharField(max_length=4, choices=HOME_CHECK_CHOICES, blank=True, default="")

    # ML-tracked fields
    auto_detected = models.BooleanField(default=False)
    verification_status = models.CharField(max_length=20, choices=VERIFICATION_CHOICES, default="confirmed")
    verification_source = models.CharField(max_length=30, choices=VERIFICATION_SOURCE_CHOICES, default="user")
    verified_at = models.DateTimeField(null=True, blank=True)
    last_payment_date = models.DateField(null=True, blank=True)
    total_paid = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    missed_payments = models.PositiveIntegerField(default=0)

    # FIN2-002: contract terms. Null or blank means not recorded and is never guessed; terms_source says who recorded them.
    RATE_TYPE_CHOICES = [("fixed", "Fixed"), ("floating", "Floating")]
    TERMS_SOURCE_CHOICES = [("user", "Entered by you"), ("document", "From a loan document you reviewed")]
    apr = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    rate_type = models.CharField(max_length=10, choices=RATE_TYPE_CHOICES, blank=True)
    processing_fee = LoanMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)
    insurance_charges = LoanMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)
    prepayment_restrictions = models.TextField(blank=True)
    lock_in_months = models.PositiveIntegerField(null=True, blank=True)
    terms_source = models.CharField(max_length=10, choices=TERMS_SOURCE_CHOICES, blank=True)

    # Set on the new loan when another loan was moved into it: what closed the old loan, and the extra borrowed on top.
    transferred_balance = LoanMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)
    top_up_amount = LoanMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)

    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = LoanQuerySet.as_manager()

    class Meta:
        ordering = ["-start_date", "-id"]
        indexes = [
            models.Index(fields=["user", "is_active"]),
            models.Index(fields=["user", "status"]),
            models.Index(fields=["user", "consolidation_group"]),
        ]

    def __str__(self):
        lender = f" | {self.lender}" if self.lender else ""
        return f"{self.user.username} | {self.loan_type}{lender}"

    @property
    def is_confirmed(self) -> bool:
        return self.verification_status == "confirmed"

    @property
    def current_status(self) -> str:
        if self.status == "foreclosure_pending":
            return "foreclosure_pending"
        if self.status in {"foreclosed", "closed", "prepaid", "defaulted"}:
            return self.status
        if self.closed_on or not self.is_active:
            return "closed"
        return self.status

    @property
    def nearly_paid(self) -> bool:
        return self.current_status == "active" and self.remaining_balance is not None and self.remaining_balance <= NEARLY_PAID

    @property
    def months_remaining(self) -> int:
        if not self.is_active or self.closed_on:
            return 0
        today = timezone.localdate()
        return max(0, (self.start_date.year - today.year) * 12 + self.start_date.month - today.month + self.tenure_months)

    @property
    def completion_percentage(self) -> float:
        if self.principal <= 0:
            return 100.0
        principal = loan_money(self.principal)
        remaining = loan_money(self.remaining_balance if self.remaining_balance is not None else self.principal)
        return float(min(100, (principal - remaining) / principal * 100))

    @property
    def resolved_home_purchase_price(self) -> float:
        if self.loan_type != "home":
            return 0.0
        purchase_price = max(loan_money(self.home_purchase_price), 0)
        if purchase_price > 0:
            return float(purchase_price)
        if self.transferred_balance is not None:
            return 0.0  # a moved loan's amount is not what the home cost; unknown until the owner records the price
        financed_amount = max(loan_money(self.principal), 0)
        down_payment = max(loan_money(self.home_down_payment), 0)
        return float(financed_amount + down_payment)

    @property
    def resolved_home_down_payment(self) -> float:
        if self.loan_type != "home":
            return 0.0
        financed_amount = max(loan_money(self.principal), 0)
        purchase_price = max(loan_money(self.home_purchase_price), 0)
        if purchase_price > 0 and self.transferred_balance is None:
            return float(max(purchase_price - financed_amount, 0))
        return float(max(loan_money(self.home_down_payment), 0))

    @property
    def resolved_home_other_upfront_payments(self) -> float:
        if self.loan_type != "home":
            return 0.0
        return float(max(loan_money(self.home_other_upfront_payments), 0))

    @property
    def resolved_home_upfront_cash_invested(self) -> float:
        return float(loan_money(self.resolved_home_down_payment) + loan_money(self.resolved_home_other_upfront_payments))

    @property
    def resolved_home_property_acquisition_cost(self) -> float:
        if self.loan_type != "home" or (self.transferred_balance is not None and not self.resolved_home_purchase_price):
            return 0.0
        # A computed property total can exceed the limit of a single stored field.
        return float(Decimal(str(self.resolved_home_purchase_price)) + loan_money(self.resolved_home_other_upfront_payments))


class LoanMoneySnapshot(models.Model):
    """Retained pre-cutover values; not exposed through the loan API."""

    loan = models.ForeignKey(Loan, null=True, on_delete=models.SET_NULL, related_name="money_snapshots")
    original_loan_id = models.PositiveBigIntegerField(unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="loan_money_snapshots")
    source_values = models.JSONField()
    normalized_values = models.JSONField()
    policy = models.CharField(max_length=30, default="loan-money-v1")
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)


class LoanPaymentHistory(models.Model):
    MATCH_STATUS_CHOICES = [
        ("matched", "Matched"),
        ("review", "Needs Review"),
        ("rejected", "Rejected"),
    ]

    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name="payment_history")
    payment_date = models.DateField()
    amount = LoanMoneyField(max_digits=14, decimal_places=2)
    principal_component = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    interest_component = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    principal_paid = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    interest_paid = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    charges_paid = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    penalties_paid = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    tax_paid = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    remaining_balance = LoanMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)
    is_auto_detected = models.BooleanField(default=False)
    detection_confidence = models.FloatField(default=0)
    detection_reason = models.CharField(max_length=255, blank=True)
    matched_reference = models.CharField(max_length=120, blank=True)
    match_status = models.CharField(max_length=20, choices=MATCH_STATUS_CHOICES, default="matched")
    loan_effect_applied = models.BooleanField(default=False)
    expense_reference = models.ForeignKey(
        "expenses.Expense",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="linked_loan_payments",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-payment_date"]
        indexes = [
            models.Index(fields=["loan", "payment_date"]),
            models.Index(fields=["loan", "match_status", "payment_date"]),
        ]

    def __str__(self):
        return f"{self.loan.user.username} | {self.loan.loan_type} | {self.amount} on {self.payment_date}"


class LoanClosureDocument(models.Model):
    PARSER_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("parsed", "Parsed"),
        ("needs_review", "Needs Review"),
        ("failed", "Failed"),
    ]
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("verified", "Verified"),
        ("rejected", "Rejected"),
    ]

    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name="closure_documents")
    uploaded_file = models.FileField(upload_to="loan_closures/%Y/%m/")
    file_name = models.CharField(max_length=255)
    extracted_text = models.TextField(blank=True)
    extracted_payload = models.JSONField(default=dict, blank=True)
    parser_status = models.CharField(max_length=20, choices=PARSER_STATUS_CHOICES, default="pending")
    parse_confidence = models.FloatField(default=0)
    verification_status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    verification_notes = models.TextField(blank=True)
    closure_amount = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    closure_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        indexes = [
            models.Index(fields=["loan", "verification_status", "created_at"]),
            models.Index(fields=["loan", "parser_status", "updated_at"]),
        ]

    def __str__(self):
        return f"{self.loan_id} | {self.file_name}"


class LoanForeclosureSnapshot(models.Model):
    DOCUMENT_TYPE_CHOICES = [
        ("foreclosure_statement", "Foreclosure Statement"),
        ("closure_letter", "Closure Letter"),
        ("noc", "No Objection / No Due"),
        ("loan_statement", "Loan Statement"),
        ("other", "Other"),
    ]
    RECONCILIATION_STATUS_CHOICES = [
        ("unmatched", "Unmatched"),
        ("partial_match", "Partial Match"),
        ("full_match", "Full Match"),
        ("mismatch", "Mismatch"),
    ]

    loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name="foreclosure_snapshots")
    closure_document = models.OneToOneField(
        LoanClosureDocument,
        on_delete=models.CASCADE,
        related_name="foreclosure_snapshot",
    )
    document_type = models.CharField(max_length=40, choices=DOCUMENT_TYPE_CHOICES, default="other")
    lender_name = models.CharField(max_length=120, blank=True)
    borrower_name = models.CharField(max_length=180, blank=True)
    loan_account_number = models.CharField(max_length=64, blank=True)
    statement_date = models.DateField(null=True, blank=True)
    effective_closure_date = models.DateField(null=True, blank=True)
    due_by_date = models.DateField(null=True, blank=True)
    outstanding_principal = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    accrued_interest = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    foreclosure_charges = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    taxes_gst = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    overdue_charges = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    total_amount_payable = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    classification_confidence = models.FloatField(default=0)
    linkage_confidence = models.FloatField(default=0)
    linkage_notes = models.TextField(blank=True)
    reconciliation_status = models.CharField(
        max_length=20,
        choices=RECONCILIATION_STATUS_CHOICES,
        default="unmatched",
    )
    reconciliation_confidence = models.FloatField(default=0)
    matched_payment_total = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    matched_emi_transaction_ids = models.JSONField(default=list, blank=True)
    matched_closure_transaction_ids = models.JSONField(default=list, blank=True)
    reconciliation_notes = models.TextField(blank=True)
    audit_payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        indexes = [
            models.Index(fields=["loan", "document_type", "updated_at"]),
            models.Index(fields=["loan", "reconciliation_status", "updated_at"]),
        ]

    def __str__(self):
        return f"{self.loan_id} | {self.document_type} | {self.reconciliation_status}"


class LoanRelatedMoneySnapshot(models.Model):
    """Retained ancillary currency and original linkage; not exposed by APIs."""

    source_model = models.CharField(max_length=40)
    original_source_id = models.PositiveBigIntegerField()
    original_loan_id = models.PositiveBigIntegerField()
    original_parent_ids = models.JSONField(default=dict)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="loan_related_money_snapshots")
    loan = models.ForeignKey(Loan, null=True, on_delete=models.SET_NULL, related_name="related_money_snapshots")
    payment_history = models.ForeignKey(LoanPaymentHistory, null=True, on_delete=models.SET_NULL, related_name="money_snapshots")
    closure_document = models.ForeignKey(LoanClosureDocument, null=True, on_delete=models.SET_NULL, related_name="money_snapshots")
    foreclosure_snapshot = models.ForeignKey(LoanForeclosureSnapshot, null=True, on_delete=models.SET_NULL, related_name="money_snapshots")
    source_values = models.JSONField()
    normalized_values = models.JSONField()
    policy = models.CharField(max_length=30, default="loan-money-v1")
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["source_model", "original_source_id"], name="loan_related_money_source_unique")]


class LoanImportDocument(models.Model):
    PARSER_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("parsed", "Parsed"),
        ("needs_review", "Needs Review"),
        ("failed", "Failed"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="loan_import_documents")
    uploaded_file = models.FileField(upload_to="loan_imports/%Y/%m/")
    file_name = models.CharField(max_length=255)
    document_type = models.CharField(max_length=40, blank=True)
    parser_status = models.CharField(max_length=20, choices=PARSER_STATUS_CHOICES, default="pending")
    parse_confidence = models.FloatField(default=0)
    extracted_text = models.TextField(blank=True)
    extracted_payload = models.JSONField(default=dict, blank=True)
    summary = models.TextField(blank=True)
    linked_loans = models.ManyToManyField(Loan, blank=True, related_name="source_documents")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["user", "document_type", "created_at"]),
            models.Index(fields=["user", "parser_status", "created_at"]),
        ]

    def __str__(self):
        document_type = self.document_type or "other"
        return f"{self.user.username} | {document_type} | {self.file_name}"


class LoanDocumentEvidence(models.Model):
    document = models.ForeignKey(LoanImportDocument, on_delete=models.CASCADE, related_name="field_evidence")
    loan = models.ForeignKey(Loan, null=True, on_delete=models.SET_NULL, related_name="document_evidence")
    original_loan_id = models.PositiveBigIntegerField()
    source_values = models.JSONField(default=dict)
    reviewed_fields = models.JSONField(default=dict)
    review_generation = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("document", "original_loan_id"), name="loan_source_record_once")]


class CreditCardStatement(models.Model):
    """FIN2-003: one card statement as the owner records it. The card is a Credit Card bank account; amounts are its currency.

    Its balance already counts in liabilities through that account, so statements never join canonical totals.
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="card_statements")
    card = models.ForeignKey("expenses.BankAccount", on_delete=models.CASCADE, related_name="card_statements")
    statement_date = models.DateField()
    due_date = models.DateField()
    statement_balance = LoanMoneyField(max_digits=14, decimal_places=2)  # the total due
    minimum_due = LoanMoneyField(max_digits=14, decimal_places=2)
    unbilled_spend = LoanMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)
    apr = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)  # annual; null is not recorded
    late_fee = LoanMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)
    interest_free_days = models.PositiveIntegerField(null=True, blank=True)
    amount_paid = LoanMoneyField(max_digits=14, decimal_places=2, default=0)
    paid_on = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-statement_date", "-id"]
        constraints = [models.UniqueConstraint(fields=["card", "statement_date"], name="loans_one_statement_per_card_date")]

    def __str__(self):
        return f"{self.user.username} | card {self.card_id} | {self.statement_date}"
