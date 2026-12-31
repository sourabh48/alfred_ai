from decimal import ROUND_HALF_UP
from math import isfinite

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from alfred_ai.services.currency import CURRENCY_CHOICES, currency_status
from .models import CreditCardStatement, Loan, LoanClosureDocument, LoanForeclosureSnapshot, LoanImportDocument
from .money import loan_money, loan_money_float
from .diagnostics import import_message, public_allocation, public_payload, verification_message, reconciliation_message


class LoanForeclosureSnapshotSerializer(serializers.ModelSerializer):
    document_type_label = serializers.CharField(source="get_document_type_display", read_only=True)
    reconciliation_status_label = serializers.CharField(source="get_reconciliation_status_display", read_only=True)
    settlement_allocation = serializers.SerializerMethodField()

    class Meta:
        model = LoanForeclosureSnapshot
        fields = (
            "id",
            "document_type",
            "document_type_label",
            "lender_name",
            "borrower_name",
            "loan_account_number",
            "statement_date",
            "effective_closure_date",
            "due_by_date",
            "outstanding_principal",
            "accrued_interest",
            "foreclosure_charges",
            "taxes_gst",
            "overdue_charges",
            "total_amount_payable",
            "classification_confidence",
            "linkage_confidence",
            "linkage_notes",
            "reconciliation_status",
            "reconciliation_status_label",
            "reconciliation_confidence",
            "matched_payment_total",
            "matched_emi_transaction_ids",
            "matched_closure_transaction_ids",
            "reconciliation_notes",
            "settlement_allocation",
            "updated_at",
        )
        read_only_fields = fields

    def get_settlement_allocation(self, obj):
        return public_allocation((obj.audit_payload or {}).get("settlement_allocation"))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["linkage_notes"] = "Closure document linkage was evaluated against the selected loan."
        data["reconciliation_notes"] = reconciliation_message(instance.reconciliation_status)
        for field in ("outstanding_principal", "accrued_interest", "foreclosure_charges", "taxes_gst",
                      "overdue_charges", "total_amount_payable", "matched_payment_total"):
            data[field] = loan_money_float(getattr(instance, field))
        return data


class LoanSerializer(serializers.ModelSerializer):
    principal = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=False, rounding=ROUND_HALF_UP)
    emi = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=False, rounding=ROUND_HALF_UP)
    remaining_balance = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=False,
                                                rounding=ROUND_HALF_UP, required=False, allow_null=True)
    home_purchase_price = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=False,
                                                  rounding=ROUND_HALF_UP, required=False)
    home_down_payment = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=False,
                                                rounding=ROUND_HALF_UP, required=False)
    home_other_upfront_payments = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=False,
                                                         rounding=ROUND_HALF_UP, required=False)
    confirm_estimate = serializers.BooleanField(write_only=True, required=False, default=False)
    current_status = serializers.CharField(read_only=True)
    nearly_paid = serializers.BooleanField(read_only=True)
    loan_type_label = serializers.CharField(source="get_loan_type_display", read_only=True)
    consolidated_into_id = serializers.IntegerField(source="consolidated_into.id", read_only=True)
    closure_documents_count = serializers.SerializerMethodField()
    latest_foreclosure_snapshot = serializers.SerializerMethodField()
    home_upfront_cash_invested = serializers.SerializerMethodField()
    home_property_acquisition_cost = serializers.SerializerMethodField()
    currency = serializers.ChoiceField(choices=CURRENCY_CHOICES, required=False, allow_null=True, allow_blank=True)
    currency_status = serializers.SerializerMethodField()
    apr = serializers.DecimalField(max_digits=6, decimal_places=2, coerce_to_string=False, rounding=ROUND_HALF_UP, required=False, allow_null=True,
                                   min_value=0, max_value=100)
    processing_fee = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=False, rounding=ROUND_HALF_UP, required=False,
                                              allow_null=True, min_value=0)
    insurance_charges = serializers.DecimalField(max_digits=14, decimal_places=2, coerce_to_string=False, rounding=ROUND_HALF_UP, required=False,
                                                 allow_null=True, min_value=0)
    lock_in_months = serializers.IntegerField(required=False, allow_null=True, min_value=0, max_value=600)

    class Meta:
        model = Loan
        fields = (
            "id",
            "user",
            "loan_type",
            "loan_type_label",
            "lender",
            "loan_account_number",
            "principal",
            "interest_rate",
            "emi",
            "tenure_months",
            "remaining_balance",
            "home_purchase_price",
            "home_down_payment",
            "home_other_upfront_payments",
            "currency",
            "currency_status",
            "home_upfront_cash_invested",
            "home_property_acquisition_cost",
            "start_date",
            "closed_on",
            "is_active",
            "current_status",
            "nearly_paid",
            "verification_status",
            "verification_source",
            "verified_at",
            "confirm_estimate",
            "status",
            "consolidation_group",
            "consolidated_into",
            "consolidated_into_id",
            "closure_reason",
            "home_check",
            "closure_documents_count",
            "latest_foreclosure_snapshot",
            "notes",
            "apr",
            "rate_type",
            "processing_fee",
            "insurance_charges",
            "prepayment_restrictions",
            "lock_in_months",
            "terms_source",
            "transferred_balance",
            "top_up_amount",
            "created_at",
        )
        read_only_fields = ("user", "created_at", "verification_status", "verification_source", "verified_at", "terms_source",
                            "transferred_balance", "top_up_amount")

    TERM_FIELDS = ("apr", "rate_type", "processing_fee", "insurance_charges", "prepayment_restrictions", "lock_in_months")

    def _mark_terms(self, validated_data):
        """Terms typed through this form are the owner's; a reviewed document import sets "document" itself."""
        if any(validated_data.get(name) not in (None, "") for name in self.TERM_FIELDS):
            validated_data["terms_source"] = "user"

    def create(self, validated_data):
        validated_data.pop("confirm_estimate", None)
        self._mark_terms(validated_data)
        if validated_data.get("remaining_balance") is not None:
            validated_data.update(verification_status="confirmed", verification_source="user", verified_at=timezone.now())
        return super().create(validated_data)

    @transaction.atomic
    def update(self, instance, validated_data):
        instance = Loan.objects.select_for_update().get(pk=instance.pk, user=instance.user)
        confirm = validated_data.pop("confirm_estimate", False)
        self._mark_terms(validated_data)
        if confirm or (instance.is_confirmed and "remaining_balance" in validated_data):
            validated_data.update(verification_status="confirmed", verification_source="user", verified_at=timezone.now())
        return super().update(instance, validated_data)

    def get_closure_documents_count(self, obj):
        return obj.closure_documents.count()

    def get_currency_status(self, obj):
        return currency_status(obj.currency)

    def validate_currency(self, value):
        value = value or None  # blank means not recorded, never a guessed INR
        recorded = getattr(self.instance, "currency", None)
        # A recorded denomination owns the loan's payment history; recording a missing one stays allowed.
        if recorded and value != recorded and self.instance.payment_history.exists():
            raise serializers.ValidationError("This loan already has payments in its recorded currency; it cannot change.")
        return value

    def validate_consolidated_into(self, value):
        user = getattr(self.context.get("request"), "user", None)
        if value is not None and (not user or value.user_id != user.pk):
            raise serializers.ValidationError("Choose one of your own loans.")
        if value is not None and self.instance is not None and value.pk == self.instance.pk:
            raise serializers.ValidationError("A loan cannot be consolidated into itself.")
        return value

    def get_latest_foreclosure_snapshot(self, obj):
        snapshot = obj.foreclosure_snapshots.order_by("-updated_at", "-id").first()
        if snapshot is None:
            return None
        return LoanForeclosureSnapshotSerializer(snapshot).data

    def get_home_upfront_cash_invested(self, obj):
        return obj.resolved_home_upfront_cash_invested

    def get_home_property_acquisition_cost(self, obj):
        return obj.resolved_home_property_acquisition_cost

    def validate(self, attrs):
        if attrs.get("confirm_estimate"):
            required = {"lender", "principal", "interest_rate", "emi", "tenure_months", "remaining_balance", "start_date"}
            missing = sorted(required - attrs.keys())
            if missing:
                raise serializers.ValidationError({"confirm_estimate": f"Review and submit all loan terms: {', '.join(missing)}."})
            if attrs["remaining_balance"] is None or not attrs["lender"].strip():
                raise serializers.ValidationError("Confirm the lender and current remaining balance.")
        for name in ("principal", "interest_rate", "emi", "remaining_balance", "home_purchase_price", "home_down_payment", "home_other_upfront_payments"):
            value = attrs.get(name)
            if value is not None and (not isfinite(value) or value < 0):
                raise serializers.ValidationError({name: "Enter a finite, non-negative amount."})
        if "tenure_months" in attrs and attrs["tenure_months"] < 1:
            raise serializers.ValidationError({"tenure_months": "Tenure must be at least one month."})
        principal = attrs.get("principal", getattr(self.instance, "principal", 0))
        emi = attrs.get("emi", getattr(self.instance, "emi", 0))
        start_date = attrs.get("start_date", getattr(self.instance, "start_date", None))
        closed_on = attrs.get("closed_on", getattr(self.instance, "closed_on", None))
        remaining_balance = attrs.get("remaining_balance", getattr(self.instance, "remaining_balance", None))
        loan_type = attrs.get("loan_type", getattr(self.instance, "loan_type", "other"))
        home_purchase_price = loan_money(attrs.get("home_purchase_price", getattr(self.instance, "home_purchase_price", 0)))
        home_down_payment = loan_money(attrs.get("home_down_payment", getattr(self.instance, "home_down_payment", 0)))
        home_other_upfront_payments = loan_money(
            attrs.get("home_other_upfront_payments", getattr(self.instance, "home_other_upfront_payments", 0)) or 0
        )
        if principal <= 0:
            raise serializers.ValidationError("Principal must be greater than zero.")
        if emi <= 0 and (self.instance is None or "emi" in attrs or attrs.get("confirm_estimate")):
            raise serializers.ValidationError("EMI must be greater than zero.")
        if home_purchase_price < 0 or home_down_payment < 0 or home_other_upfront_payments < 0:
            raise serializers.ValidationError("Home-loan upfront cash fields cannot be negative.")
        if closed_on and start_date and closed_on < start_date:
            raise serializers.ValidationError("Closing date cannot be earlier than the loan start date.")
        paid_off = remaining_balance is not None and remaining_balance <= 0
        may_close = self.instance is None or attrs.get("consolidated_into") or self.instance.closure_documents.filter(verification_status="verified").exists()
        loan_status = attrs.get("status", getattr(self.instance, "status", "active"))
        if self.instance and set(attrs) == {"closure_reason"} and attrs["closure_reason"] != "home_sold":
            attrs["home_check"] = "own"  # "I still own this home"
        # An answer about the home (sold, still owned) changes nothing about a loan that is closed already.
        if self.instance and not set(attrs) <= {"closure_reason", "home_check"}:
            was_paid_off = self.instance.remaining_balance is not None and self.instance.remaining_balance <= 0
            ends = ((attrs.get("is_active") is False and loan_status != "defaulted") or closed_on
                    or (loan_status in {"foreclosed", "closed", "prepaid"} and loan_status != self.instance.status)
                    or (paid_off and not was_paid_off))
            if ends and not may_close:
                raise serializers.ValidationError("A verified foreclosure or closure document is required before manually closing a loan.")

        moved = getattr(self.instance, "transferred_balance", None) is not None
        if moved and loan_money(principal) < self.instance.transferred_balance + self.instance.top_up_amount:
            raise serializers.ValidationError("The principal cannot be less than the balance moved from your old loan plus the top-up.")
        # A moved loan can be larger or smaller than the home's price, and says nothing about the down payment.
        if loan_type == "home" and home_purchase_price > 0 and not moved:
            if home_purchase_price < loan_money(principal):
                raise serializers.ValidationError(
                    "Property purchase price cannot be lower than the financed home-loan amount. Clear the price field if the loan also covered non-property costs."
                )
            attrs["home_down_payment"] = loan_money(home_purchase_price - loan_money(principal))

        if loan_type != "home":
            attrs["home_purchase_price"] = loan_money(0)
            attrs["home_down_payment"] = loan_money(0)
            attrs["home_other_upfront_payments"] = loan_money(0)

        if closed_on or loan_status in {"foreclosed", "closed", "prepaid"} or (paid_off and may_close):
            attrs["is_active"] = False
        elif self.instance and (paid_off or (loan_status == "foreclosure_pending" and "status" not in attrs)):
            attrs["is_active"] = self.instance.is_active  # editing its details neither closes it nor takes it out of closing
        elif "is_active" not in attrs and not getattr(self.instance, "closed_on", None):
            attrs["is_active"] = True
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for field in ("principal", "emi", "remaining_balance", "home_purchase_price", "home_down_payment", "home_other_upfront_payments",
                      "transferred_balance", "top_up_amount"):
            if data[field] is not None:
                data[field] = loan_money_float(data[field])
        data["home_down_payment"] = instance.resolved_home_down_payment
        data["home_upfront_cash_invested"] = instance.resolved_home_upfront_cash_invested
        data["home_property_acquisition_cost"] = instance.resolved_home_property_acquisition_cost
        return data


class LoanClosureDocumentSerializer(serializers.ModelSerializer):
    verification_status_label = serializers.CharField(source="get_verification_status_display", read_only=True)
    parser_status_label = serializers.CharField(source="get_parser_status_display", read_only=True)
    foreclosure_snapshot = serializers.SerializerMethodField()

    class Meta:
        model = LoanClosureDocument
        fields = (
            "id",
            "loan",
            "uploaded_file",
            "file_name",
            "extracted_payload",
            "parser_status",
            "parser_status_label",
            "parse_confidence",
            "verification_status",
            "verification_status_label",
            "verification_notes",
            "closure_amount",
            "closure_date",
            "foreclosure_snapshot",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "loan",
            "file_name",
            "extracted_payload",
            "parser_status",
            "parser_status_label",
            "parse_confidence",
            "verification_status",
            "verification_status_label",
            "verification_notes",
            "closure_amount",
            "closure_date",
            "created_at",
            "updated_at",
        )

    def get_foreclosure_snapshot(self, obj):
        snapshot = getattr(obj, "foreclosure_snapshot", None)
        if snapshot is None:
            return None
        return LoanForeclosureSnapshotSerializer(snapshot).data

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["closure_amount"] = loan_money_float(instance.closure_amount)
        data["extracted_payload"] = public_payload(instance.extracted_payload)
        data["verification_notes"] = verification_message(instance.verification_status)
        return data


class LoanImportDocumentSerializer(serializers.ModelSerializer):
    parser_status_label = serializers.CharField(source="get_parser_status_display", read_only=True)
    file_url = serializers.SerializerMethodField()
    linked_loans = LoanSerializer(many=True, read_only=True)

    class Meta:
        model = LoanImportDocument
        fields = (
            "id",
            "file_name",
            "document_type",
            "parser_status",
            "parser_status_label",
            "parse_confidence",
            "summary",
            "extracted_payload",
            "file_url",
            "linked_loans",
            "created_at",
        )
        read_only_fields = fields

    def get_file_url(self, obj):
        request = self.context.get("request")
        if not obj.uploaded_file:
            return ""
        if request is not None:
            return request.build_absolute_uri(obj.uploaded_file.url)
        return obj.uploaded_file.url

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['summary'] = import_message(instance.parser_status)
        review = (instance.extracted_payload or {}).get('import_review')
        if isinstance(review, dict):
            data['review_url'] = f'/loans/import-uploads/{instance.pk}/review/'
            data['review_state'] = review.get('state')
            data['summary'] = ('Loan review confirmed; existing records were preserved.' if review.get('state') == 'confirmed'
                               else 'Extraction awaiting owner review; no financial posting.')
        data["extracted_payload"] = public_payload(instance.extracted_payload)
        return data


class CreditCardStatementSerializer(serializers.ModelSerializer):
    """FIN2-003: a card statement on one of the owner's own Credit Card accounts; amounts in that card's currency."""
    money = dict(max_digits=14, decimal_places=2, coerce_to_string=False, rounding=ROUND_HALF_UP, min_value=0)
    statement_balance = serializers.DecimalField(**money)
    minimum_due = serializers.DecimalField(**money)
    unbilled_spend = serializers.DecimalField(**money, required=False, allow_null=True)
    late_fee = serializers.DecimalField(**money, required=False, allow_null=True)
    amount_paid = serializers.DecimalField(**money, required=False)
    apr = serializers.DecimalField(max_digits=6, decimal_places=2, coerce_to_string=False, rounding=ROUND_HALF_UP, min_value=0, max_value=100,
                                   required=False, allow_null=True)
    interest_free_days = serializers.IntegerField(min_value=0, max_value=120, required=False, allow_null=True)
    currency = serializers.CharField(source="card.currency", read_only=True)

    class Meta:
        model = CreditCardStatement
        fields = ("id", "card", "currency", "statement_date", "due_date", "statement_balance", "minimum_due", "unbilled_spend", "apr", "late_fee",
                  "interest_free_days", "amount_paid", "paid_on", "created_at", "updated_at")
        read_only_fields = ("created_at", "updated_at")

    def validate_card(self, card):
        user = getattr(self.context.get("request"), "user", None)
        if not user or card.user_id != user.pk or card.account_type != "credit":
            raise serializers.ValidationError("Choose one of your own Credit Card accounts.")
        return card

    def validate(self, attrs):
        get = lambda name: attrs.get(name, getattr(self.instance, name, None))
        if get("minimum_due") is not None and get("statement_balance") is not None and get("minimum_due") > get("statement_balance"):
            raise serializers.ValidationError({"minimum_due": "The minimum due cannot be more than the total due."})
        if get("due_date") and get("statement_date") and get("due_date") < get("statement_date"):
            raise serializers.ValidationError({"due_date": "The due date comes after the statement date."})
        card, day = get("card"), get("statement_date")
        if card and day and CreditCardStatement.objects.filter(card=card, statement_date=day).exclude(pk=getattr(self.instance, "pk", None)).exists():
            raise serializers.ValidationError({"statement_date": "This card already has a statement on that date."})
        return attrs
