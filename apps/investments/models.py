from django.db import models
from django.db.models import Q
from django.conf import settings

from alfred_ai.services.currency import CURRENCY_CHOICES, RUPEE
from .money import InvestmentMoneyField, investment_money, investment_total_float


class InvestmentQuerySet(models.QuerySet):
    def in_rupee_totals(self):
        """Positions that join rupee totals: INR, or never recorded (the legacy INR convention).

        Other currencies are reported as separate groups; there is no FX conversion.
        """
        return self.filter(Q(currency__isnull=True) | Q(currency=RUPEE))

    def same_currency_as(self, holding):
        """The positions one holding can be weighed against, since nothing is converted."""
        return self.in_rupee_totals() if holding.currency in (None, RUPEE) else self.filter(currency=holding.currency)


class Investment(models.Model):
    ASSET_TYPES = [
        ("equity", "Equity"),
        ("debt", "Debt"),
        ("gold", "Gold"),
        ("reit", "REIT"),
        ("mutual_fund", "Mutual Fund"),
        ("crypto", "Crypto"),
        ("cash", "Cash / Liquid"),
        ("fixed_deposit", "Fixed Deposit"),
        ("epf", "EPF"),
        ("ppf", "PPF"),
        ("nps", "NPS"),
    ]
    FIXED_INCOME = {"debt", "fixed_deposit", "epf", "ppf"}  # an NPS account mixes shares and debt, so its split is unknown

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    asset_type = models.CharField(max_length=20, choices=ASSET_TYPES)
    asset_name = models.CharField(max_length=120)
    institution = models.CharField(max_length=120, blank=True)
    account_number = models.CharField(max_length=64, blank=True)
    invested_amount = InvestmentMoneyField(max_digits=14, decimal_places=2, default=0)
    monthly_sip = InvestmentMoneyField(max_digits=14, decimal_places=2, default=0)
    current_value = InvestmentMoneyField(max_digits=14, decimal_places=2, default=0)
    # Mutual funds: with an AMFI scheme code and units, the value follows AMFI's daily NAV (services/fund_prices.py).
    amfi_scheme_code = models.CharField(max_length=12, blank=True, default="")
    # Crypto: with a CoinGecko coin id, units and a currency, the value follows CoinGecko (services/crypto_prices.py).
    coingecko_id = models.CharField(max_length=100, blank=True, default="")
    # Room for a hundred-millionth of a coin, and for coins priced far below a paisa.
    units = models.DecimalField(max_digits=22, decimal_places=8, null=True, blank=True)
    nav = models.DecimalField(max_digits=24, decimal_places=10, null=True, blank=True)
    nav_date = models.DateField(null=True, blank=True)
    value_before_nav = InvestmentMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)
    # The day current_value belongs to when no daily price sets it; null means not recorded and is never guessed.
    value_date = models.DateField(null=True, blank=True)
    matures_on = models.DateField(null=True, blank=True)  # when a deposit ends or a lock-in opens
    # Denomination of the three amounts above; null means not recorded and is never guessed (FIN-15).
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, null=True, blank=True, default=None)
    annual_return_rate = models.FloatField(default=0)
    risk_level = models.CharField(max_length=20, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = InvestmentQuerySet.as_manager()

    class Meta:
        ordering = ["-current_value", "-id"]

    def __str__(self):
        return f"{self.user.username} - {self.asset_name}"

    @property
    def valued_on(self):
        return self.nav_date or self.value_date

    @property
    def gain_loss(self) -> float:
        return investment_total_float(investment_money(self.current_value) - investment_money(self.invested_amount))


class InvestmentInstalment(models.Model):
    """Money the owner put into a holding, or took out of it, on a date; typed in by them and used only for its yearly return."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="investment_instalments")
    investment = models.ForeignKey(Investment, on_delete=models.CASCADE, related_name="instalments")
    paid_on = models.DateField()
    amount = InvestmentMoneyField(max_digits=14, decimal_places=2)  # below zero: taken out
    # Taken out only: what the part sold had cost, by which the invested amount went down; 0 for a dividend or interest.
    cost = InvestmentMoneyField(max_digits=14, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["paid_on", "id"]
        constraints = [models.UniqueConstraint(fields=["investment", "paid_on", "amount"], name="unique_investment_instalment")]


class InvestmentImportDocument(models.Model):
    PARSER_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("parsed", "Parsed"),
        ("needs_review", "Needs Review"),
        ("failed", "Failed"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="investment_import_documents")
    uploaded_file = models.FileField(upload_to="investment_imports/%Y/%m/")
    file_name = models.CharField(max_length=255)
    broker_name = models.CharField(max_length=120, blank=True)
    parser_status = models.CharField(max_length=20, choices=PARSER_STATUS_CHOICES, default="pending")
    parse_confidence = models.FloatField(default=0)
    extracted_text = models.TextField(blank=True)
    extracted_payload = models.JSONField(default=dict, blank=True)
    summary = models.TextField(blank=True)
    linked_investments = models.ManyToManyField(Investment, blank=True, related_name="source_documents")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
        indexes = [
            models.Index(fields=["user", "parser_status", "updated_at"]),
            models.Index(fields=["user", "broker_name", "updated_at"]),
        ]

    def __str__(self):
        broker = self.broker_name or "investment"
        return f"{self.user.username} - {broker} - {self.file_name}"


class InvestmentMoneySnapshot(models.Model):
    original_investment_id = models.PositiveBigIntegerField(unique=True)
    investment = models.ForeignKey(Investment, null=True, on_delete=models.SET_NULL, related_name="money_snapshots")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="investment_money_snapshots")
    source_values = models.JSONField()
    normalized_values = models.JSONField()
    policy = models.CharField(max_length=30, default="investment-money-v1")
    applied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class InvestmentDocumentEvidence(models.Model):
    document = models.ForeignKey(InvestmentImportDocument, on_delete=models.CASCADE, related_name="field_evidence")
    investment = models.ForeignKey(Investment, null=True, on_delete=models.SET_NULL, related_name="document_evidence")
    original_investment_id = models.PositiveBigIntegerField()
    source_values = models.JSONField(default=dict)
    reviewed_fields = models.JSONField(default=dict)
    review_generation = models.PositiveBigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("document", "original_investment_id"), name="investment_source_record_once")]


class ResearchDecision(models.Model):
    """An owner's dated research call on an instrument, kept apart from owned holdings (INVEST2-002).

    Mirrors the TradingAgents decision log (Apache-2.0, pin e8f5503e: memory/log.py, settlement.py, agents/rating.py),
    independently written: a five-tier rating stays pending until its review date, then the owner records the closing
    prices and a lesson. Prices are what the owner enters; nothing is fetched, traded or written to holdings.
    """
    RATINGS = [("buy", "Buy"), ("overweight", "Overweight"), ("hold", "Hold"), ("underweight", "Underweight"), ("sell", "Sell")]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="research_decisions")
    instrument = models.CharField(max_length=120)
    rating = models.CharField(max_length=12, choices=RATINGS)
    thesis = models.TextField(max_length=4000)
    decided_on = models.DateField()
    review_on = models.DateField()
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, null=True, blank=True, default=None)
    entry_price = models.DecimalField(max_digits=18, decimal_places=4)
    benchmark = models.CharField(max_length=60, blank=True)
    benchmark_entry = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    settled_on = models.DateField(null=True, blank=True)
    exit_price = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    benchmark_exit = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True)
    lesson = models.TextField(max_length=2000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-decided_on", "-id"]
        indexes = [models.Index(fields=["user", "instrument", "decided_on"])]

    def __str__(self):
        return f"{self.user.username} - {self.instrument} - {self.rating}"


class FundPortfolioSnapshot(models.Model):
    """A fund's monthly portfolio the owner chose to save for look-through (WEALTH2-001).

    Only the parsed rows are kept (security ISIN, name, sector, country and weight as text); the uploaded file is
    never stored. The file's SHA-256 stops the same file being saved twice for a holding.
    """
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="fund_portfolio_snapshots")
    investment = models.ForeignKey(Investment, on_delete=models.CASCADE, related_name="portfolio_snapshots")
    scheme = models.CharField(max_length=160, blank=True)
    as_of = models.DateField(null=True, blank=True)
    source_sha256 = models.CharField(max_length=64)
    securities = models.JSONField(default=list)
    opaque = models.JSONField(default=list)
    parser_version = models.PositiveSmallIntegerField(default=1)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = [models.F("as_of").desc(nulls_last=True), "-uploaded_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["investment", "source_sha256"], name="unique_fund_portfolio_file")]

    def __str__(self):
        return f"{self.investment_id} - {self.as_of}"


class ResearchSearch(models.Model):
    """Bounded owner search history, separate from holdings and personal investment decisions."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="research_searches")
    symbol = models.CharField(max_length=20)
    searched_at = models.DateTimeField()
    checked_at = models.DateTimeField(null=True)
    last_attempt_at = models.DateTimeField(null=True)
    summary = models.JSONField(default=dict)
    error = models.CharField(max_length=160, blank=True)

    class Meta:
        ordering = ["-searched_at", "-id"]
        constraints = [models.UniqueConstraint(fields=["user", "symbol"], name="unique_research_search")]
