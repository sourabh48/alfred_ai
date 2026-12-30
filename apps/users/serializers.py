from rest_framework import serializers
from alfred_ai.services.currency import CURRENCY_CHOICES
from alfred_ai.services.exchange_rates import DISPLAY_CURRENCIES, display_currency

from .models import IncomeBasis, User
from .money import ProfileMoneySerializerField

class UserSerializer(serializers.ModelSerializer):
    monthly_income = ProfileMoneySerializerField(required=False)
    monthly_income_basis = serializers.ChoiceField(choices=IncomeBasis.choices, required=False)
    variable_income = ProfileMoneySerializerField(required=False)
    take_home_monthly = ProfileMoneySerializerField(required=False)
    annual_bonus = ProfileMoneySerializerField(required=False)
    rent_or_emi = ProfileMoneySerializerField(required=False)
    income_currency = serializers.ChoiceField(choices=CURRENCY_CHOICES, required=False, allow_null=True, allow_blank=True)
    variable_income_currency = serializers.ChoiceField(choices=CURRENCY_CHOICES, required=False, allow_null=True, allow_blank=True)
    rent_currency = serializers.ChoiceField(choices=CURRENCY_CHOICES, required=False, allow_null=True, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    first_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    last_name = serializers.CharField(required=False, allow_blank=True, max_length=150)
    city = serializers.CharField(required=False, allow_blank=True, max_length=100)
    country = serializers.CharField(required=False, allow_blank=True, max_length=100)
    display_currency = serializers.ChoiceField(choices=DISPLAY_CURRENCIES, required=False, allow_null=True, allow_blank=True)
    display_currency_in_use = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "monthly_income",
            "monthly_income_basis",
            "variable_income",
            "take_home_monthly",
            "annual_bonus",
            "rent_or_emi",
            "income_currency",
            "variable_income_currency",
            "rent_currency",
            "city",
            "country",
            "display_currency",
            "display_currency_in_use",
            "created_at",
        ]
        read_only_fields = ["id", "username", "created_at"]

    def validate_email(self, value):
        """Only an address the person proved by signing in with it: first sign-in finds its account by address (audit 2026-12-30)."""
        from alfred_ai.services.social_login import password_signup_open
        value, user = value.strip(), self.instance
        if (user is None or value.lower() == user.email.lower() or password_signup_open()
                or user.email_identities.filter(email__iexact=value).exists()):
            return value
        raise serializers.ValidationError("Use an address you sign in with. Connect it under Settings > Sign-in and phone first.")

    def validate(self, attrs):
        for name in ("income_currency", "variable_income_currency", "rent_currency", "display_currency"):
            if name in attrs:
                attrs[name] = attrs[name] or None  # blank means not recorded, never a guessed INR
        return attrs

    def get_display_currency_in_use(self, user):
        request = self.context.get("request")
        code, basis = display_currency(user, request.META.get("HTTP_ACCEPT_LANGUAGE", "") if request else "")
        return {"currency": code, "basis": basis}

    def validate_monthly_income_basis(self, value):
        if value == IncomeBasis.UNCONFIRMED:
            raise serializers.ValidationError("Choose per month or per year.")
        return value
