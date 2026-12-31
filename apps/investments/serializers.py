from math import isfinite

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from alfred_ai.services.currency import CURRENCY_CHOICES, currency_status
from .money import investment_money, investment_total_float
from .models import Investment, InvestmentImportDocument, InvestmentInstalment


class InvestmentCurrencySerializerField(serializers.Field):
    def to_internal_value(self, data):
        if data is None:
            raise serializers.ValidationError("Investment amounts cannot be null.")
        try:
            return investment_money(data)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def to_representation(self, value):
        return investment_total_float(value)


class InvestmentReturnRateField(serializers.FloatField):
    def to_internal_value(self, data):
        if isinstance(data, bool):
            raise serializers.ValidationError("Return rate must be a finite percentage.")
        value = super().to_internal_value(data)
        if not isfinite(value):
            raise serializers.ValidationError("Return rate must be a finite percentage.")
        return value


class InvestmentInstalmentSerializer(serializers.ModelSerializer):
    amount = InvestmentCurrencySerializerField()  # typed above zero; kept and shown below zero when it was taken out
    cost = InvestmentCurrencySerializerField(required=False, allow_null=True)
    taken_out = serializers.BooleanField(required=False, default=False, write_only=True)
    monthly_until = serializers.DateField(required=False, allow_null=True, write_only=True)

    class Meta:
        model = InvestmentInstalment
        fields = ("id", "paid_on", "amount", "cost", "taken_out", "monthly_until")

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("The amount must be more than zero.")
        return value

    def validate_cost(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("What it had cost cannot be below zero.")
        return value

    def validate(self, attrs):
        until = attrs.get("monthly_until")
        if attrs.pop("taken_out") != (attrs.get("cost") is not None):
            raise serializers.ValidationError("Money taken out needs what that part had cost you, and only money taken out has it.")
        if attrs.get("cost") is not None:
            attrs["amount"] = -attrs["amount"]
        if max(attrs["paid_on"], until or attrs["paid_on"]) > timezone.localdate():
            raise serializers.ValidationError("The date cannot be in the future.")
        if until and until < attrs["paid_on"]:
            raise serializers.ValidationError("The last month cannot be before the first date.")
        return attrs


class InvestmentSerializer(serializers.ModelSerializer):
    invested_amount = InvestmentCurrencySerializerField(required=False)
    monthly_sip = InvestmentCurrencySerializerField(required=False)
    current_value = InvestmentCurrencySerializerField(required=False)
    gain_loss = serializers.FloatField(read_only=True)
    annual_return_rate = InvestmentReturnRateField(required=False)
    units = serializers.DecimalField(max_digits=22, decimal_places=8, required=False, allow_null=True, normalize_output=True)
    nav = serializers.DecimalField(max_digits=24, decimal_places=10, read_only=True, normalize_output=True)
    currency = serializers.ChoiceField(choices=CURRENCY_CHOICES, required=False, allow_null=True, allow_blank=True)
    currency_status = serializers.SerializerMethodField()
    nav_state = serializers.SerializerMethodField()
    gain_loss_percent = serializers.SerializerMethodField()
    yearly_return = serializers.SerializerMethodField()

    class Meta:
        model = Investment
        fields = (
            "id",
            "user",
            "asset_type",
            "asset_name",
            "institution",
            "account_number",
            "invested_amount",
            "monthly_sip",
            "current_value",
            "amfi_scheme_code",
            "coingecko_id",
            "units",
            "nav",
            "nav_date",
            "value_before_nav",
            "value_date",
            "matures_on",
            "valued_on",
            "nav_state",
            "currency",
            "currency_status",
            "annual_return_rate",
            "risk_level",
            "notes",
            "gain_loss",
            "gain_loss_percent",
            "yearly_return",
            "created_at",
            "updated_at",
        )
        read_only_fields = ["user", "gain_loss", "nav", "nav_date", "value_before_nav", "valued_on", "created_at", "updated_at"]

    def validate_amfi_scheme_code(self, value):
        value = (value or "").strip()
        if value and not (value.isdigit() and len(value) <= 12):
            raise serializers.ValidationError("Pick the fund from the list so ALFRED has its AMFI code.")
        return value

    def validate_coingecko_id(self, value):
        from .services.crypto_prices import COIN
        value = (value or "").strip()
        if value and not COIN.fullmatch(value):
            raise serializers.ValidationError("Pick the coin from the list so ALFRED has its CoinGecko id.")
        return value

    def validate_units(self, value):
        if value is not None and value <= 0:
            raise serializers.ValidationError("Units must be more than zero.")
        return value

    def validate_value_date(self, value):
        if value and value > timezone.localdate():
            raise serializers.ValidationError("The date of a value cannot be in the future.")
        return value

    def get_currency_status(self, obj):
        return currency_status(obj.currency)

    def get_gain_loss_percent(self, obj):
        """Gain or loss as a share of what was invested; None when nothing invested is recorded."""
        return round((obj.current_value - obj.invested_amount) * 100 / obj.invested_amount, 1) if obj.invested_amount else None

    def get_yearly_return(self, obj):
        from .services.yearly_return import yearly_return
        return yearly_return(obj)

    def get_nav_state(self, obj):
        from .services.fund_prices import nav_state
        return nav_state(obj)

    def create(self, validated_data):
        validated_data.setdefault("value_date", timezone.localdate())  # typed in now; an import passes its own, or none
        return super().create(validated_data)

    def update(self, instance, validated_data):
        """Keep units, fund identity, the retained NAV and the value consistent when a priced fund is edited."""
        if validated_data.get("current_value", instance.current_value) != instance.current_value:
            validated_data.setdefault("value_date", timezone.localdate())
        elif instance.nav_date and any(validated_data.get(field, getattr(instance, field)) != getattr(instance, field)
                                       for field in ("amfi_scheme_code", "coingecko_id", "currency", "units")):
            # New units are as of now; and if the price is dropped below, the unchanged value still belongs to its date.
            validated_data.setdefault("value_date", instance.nav_date)
        before = (instance.amfi_scheme_code, instance.coingecko_id, instance.currency, instance.units)
        with transaction.atomic():
            instance = super().update(instance, validated_data)
            after = (instance.amfi_scheme_code, instance.coingecko_id, instance.currency, instance.units)
            if after != before and instance.nav is not None:
                if after[:3] != before[:3] or not instance.units:
                    instance.nav = instance.nav_date = None  # another fund, coin or currency: this price proves nothing about it
                else:  # same fund, different units: the value follows the retained NAV at once
                    try:
                        instance.current_value = investment_money(instance.units * instance.nav)
                    except ValueError as exc:
                        raise serializers.ValidationError({"units": str(exc)}) from exc
                instance.value_before_nav = None  # the old comparison no longer describes a price move
                instance.save(update_fields=["nav", "nav_date", "current_value", "value_before_nav", "updated_at"])
        return instance

    def validate_currency(self, value):
        return value or None  # blank means not recorded, never a guessed INR

    def validate(self, attrs):
        invested_amount = attrs.get("invested_amount", getattr(self.instance, "invested_amount", 0))
        current_value = attrs.get("current_value", getattr(self.instance, "current_value", 0))
        monthly_sip = attrs.get("monthly_sip", getattr(self.instance, "monthly_sip", 0))
        if invested_amount < 0 or current_value < 0 or monthly_sip < 0:
            raise serializers.ValidationError("Investment amounts cannot be negative.")
        return attrs


class InvestmentImportDocumentSerializer(serializers.ModelSerializer):
    parser_status_label = serializers.CharField(source="get_parser_status_display", read_only=True)
    file_url = serializers.SerializerMethodField()
    linked_investments = InvestmentSerializer(many=True, read_only=True)

    class Meta:
        model = InvestmentImportDocument
        fields = (
            "id",
            "file_name",
            "broker_name",
            "parser_status",
            "parser_status_label",
            "parse_confidence",
            "summary",
            "extracted_payload",
            "file_url",
            "linked_investments",
            "created_at",
            "updated_at",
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
        review = (instance.extracted_payload or {}).get('import_review')
        if isinstance(review, dict):
            data['review_state'] = review.get('state')
            data['review_url'] = f'/investments/import-uploads/{instance.pk}/review/'
            data['extracted_payload'] = {'review_state': review.get('state')}
            layout = (instance.extracted_payload or {}).get('layout_review')
            if isinstance(layout, dict):
                data['extracted_payload']['layout_review'] = {key: layout[key] for key in ('status', 'reason') if key in layout}
        return data
