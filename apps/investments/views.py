import logging
from collections import defaultdict
from datetime import date
from hashlib import sha256
from decimal import Decimal, DecimalException, localcontext

from django.db import transaction
from django.db.models import Count, Max
from django.shortcuts import get_object_or_404
from rest_framework.generics import ListAPIView, ListCreateAPIView, RetrieveUpdateDestroyAPIView
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework import status
from django.utils import timezone

from alfred_ai.services.materialized_cache import materialize_payload
from apps.integrations.services.verified_intelligence import freshness_snapshot, proof_contract_payload
from alfred_ai.services.currency import RUPEE
from alfred_ai.services.exchange_rates import approximate
from .services.beginner_guide import beginner_guide
from .services.portfolio_intelligence import portfolio_intelligence_service
from .models import FundPortfolioSnapshot, Investment, InvestmentImportDocument
from .money import investment_money, investment_total_float
from .serializers import InvestmentImportDocumentSerializer, InvestmentInstalmentSerializer, InvestmentSerializer
from .services.yearly_return import add_instalments, portfolio_yearly_return


class FundSearchView(APIView):
    """AMFI funds by name, so a holding gets its scheme code without the person knowing it."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .services.fund_prices import search_funds
        return Response({"funds": search_funds(request.query_params.get("q", "")[:80])})


class CoinSearchView(APIView):
    """CoinGecko coins by name or symbol; only the typed text leaves this PC."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .services.crypto_prices import search_coins
        return Response({"coins": search_coins(request.query_params.get("q", "")[:60])})


class InvestmentListCreateView(ListCreateAPIView):
    serializer_class = InvestmentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Investment.objects.filter(user=self.request.user).order_by("-current_value", "-id").prefetch_related("instalments")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class InvestmentDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = InvestmentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Investment.objects.filter(user=self.request.user)


class InvestmentInstalmentsView(APIView):
    """The dated instalments of one holding, and money taken out. They never change its invested amount, units or value."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        holding = get_object_or_404(Investment, pk=pk, user=request.user)
        return Response({"instalments": InvestmentInstalmentSerializer(holding.instalments.all(), many=True).data})

    @transaction.atomic
    def post(self, request, pk):
        holding = get_object_or_404(Investment.objects.select_for_update(), pk=pk, user=request.user)
        serializer = InvestmentInstalmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            added = add_instalments(holding, **serializer.validated_data)
        except ValueError as error:
            return Response({"detail": str(error)}, status=400)
        holding.save(update_fields=["updated_at"])  # the cached summary follows this date
        return Response({"added": added}, status=201)

    @transaction.atomic
    def delete(self, request, pk, instalment=None):
        """One instalment, or all of them when none is named."""
        holding = get_object_or_404(Investment.objects.select_for_update(), pk=pk, user=request.user)
        rows = holding.instalments.all()
        (rows if instalment is None else get_object_or_404(rows, pk=instalment)).delete()
        holding.save(update_fields=["updated_at"])
        return Response(status=204)


class InvestmentImportDocumentListView(ListAPIView):
    serializer_class = InvestmentImportDocumentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return InvestmentImportDocument.objects.filter(user=self.request.user).prefetch_related("linked_investments__instalments")


class InvestmentSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        portfolios = FundPortfolioSnapshot.objects.filter(user=request.user).order_by("pk").values_list("pk", "parser_version")
        portfolio_revision = sha256(repr(list(portfolios)).encode()).hexdigest()
        revision = f"{_investment_revision(request.user)}:market-v4:{timezone.localdate().isoformat()}:{portfolio_revision}"
        payload = materialize_payload(
            namespace="investments-summary",
            user_id=request.user.id,
            revision=revision,
            ttl_seconds=45,
            builder=lambda: _investment_summary_payload(request.user),
        )
        # Cached owner totals cannot extend a provider's evidence lifetime.
        context = payload.get("market_context") or {}
        context_freshness = freshness_snapshot(context.get("evidence") or [])
        if not context_freshness["proof_complete"]:
            payload["market_context"] = {**context, "freshness": context_freshness, "suggestions": [{
                "type": "source_unavailable", "message": "Market figures could not be read just now, so nothing is said about the market. Your holdings are unchanged."
            }]}
        watchlist = payload.get("watchlist") or {}
        if watchlist.get("available"):
            evidence = watchlist.get("evidence") or []
            freshness = freshness_snapshot(evidence[:3])
            if len(evidence) < 3 or not freshness["proof_complete"]:
                payload["watchlist"] = {**watchlist, "available": False, "items": [], "freshness": freshness,
                    "summary": "Today's market or fund prices could not be read, so there is no list. Your holdings are unchanged."}
        payload["beginner"] = beginner_guide(request.user, payload["watchlist"])  # after the freshness check above
        if payload["watchlist"].get("available") and payload["beginner"]["picks_reason"]:  # the reason the picks wait holds for the ranked list too
            payload["watchlist"] = {**payload["watchlist"], "items": [], "summary": payload["beginner"]["picks_reason"]}
        # Display only, after the cache: the viewer's currency and today's rate are not part of the stored totals.
        summary = payload["summary"]
        groups = summary.get("other_currencies") or []
        summary["other_currencies"], summary["display_currency"] = approximate(
            request, groups, ("total_value", "total_invested", "monthly_sip"),
            {"total_value": [(summary["total_value"], RUPEE)] + [(group["total_value"], group["currency"]) for group in groups]})
        return Response(payload)


class InvestmentAllocationView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        revision = _investment_revision(request.user)
        payload = materialize_payload(
            namespace="investments-allocation",
            user_id=request.user.id,
            revision=revision,
            ttl_seconds=60,
            builder=lambda: _investment_allocation_payload(request.user),
        )
        return Response(payload)


class InvestmentGrowthView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        as_of = timezone.localdate()
        revision = f"{_investment_revision(request.user)}:growth-v5:{as_of:%Y-%m}"
        payload = materialize_payload(
            namespace="investments-growth",
            user_id=request.user.id,
            revision=revision,
            ttl_seconds=90,
            builder=lambda: _investment_growth_payload(request.user, as_of=as_of),
        )
        return Response(payload)


def _investment_revision(user) -> str:
    state = Investment.objects.filter(user=user).aggregate(count=Count("id"), latest=Max("updated_at"))
    return f"investments-money-v1:{state['count']}:{state['latest'].isoformat() if state['latest'] else '0'}"


def _other_currency_groups(positions) -> list[dict]:
    """Per-currency totals for positions outside rupee totals; never converted or added to INR."""
    groups: dict[str, dict] = {}
    for item in positions:
        if item.currency and item.currency != RUPEE:
            group = groups.setdefault(item.currency, dict(currency=item.currency, positions=0, total_value=Decimal("0"),
                                                          total_invested=Decimal("0"), monthly_sip=Decimal("0")))
            group["positions"] += 1
            group["total_value"] += item.current_value
            group["total_invested"] += item.invested_amount
            group["monthly_sip"] += item.monthly_sip
    money = ("total_value", "total_invested", "monthly_sip")
    return [{**group, **{key: format(group[key], ".2f") for key in money}} for _, group in sorted(groups.items())]


def _investment_summary_payload(user) -> dict:
    positions = list(Investment.objects.filter(user=user).order_by("-current_value", "-id").prefetch_related("instalments"))
    investments = [item for item in positions if item.currency in (None, RUPEE)]
    total_value = sum(item.current_value for item in investments)
    total_invested = sum(item.invested_amount for item in investments)
    total_sip = sum(item.monthly_sip for item in investments)
    weighted_return = (
        sum(item.current_value * Decimal(str(item.annual_return_rate)) for item in investments) / total_value if total_value else 0.0
    )
    with localcontext() as context:
        context.prec = max(28, Decimal(str(weighted_return)).adjusted() + 4)
        annual_return = float(round(weighted_return, 2))
    gain_loss = total_value - total_invested
    analysis = portfolio_intelligence_service.analyze_portfolio_risk(user)
    market_context = portfolio_intelligence_service.get_market_trends_and_suggestions(user)
    watchlist = portfolio_intelligence_service.build_short_horizon_watchlist(user)
    evidence = market_context.get("evidence", [])
    evidence_freshness = market_context.get("freshness", {})

    return {
        "summary": {
            "total_value": investment_total_float(total_value),
            "total_invested": investment_total_float(total_invested),
            "monthly_sip": investment_total_float(total_sip),
            "annual_return": annual_return,
            "gain_loss": investment_total_float(gain_loss),
            "yearly_return": portfolio_yearly_return(investments),
            "risk": _portfolio_risk(investments, {fund["id"] for fund in analysis.get("fund_categories", []) if fund["weight"] >= 80}),
            "positions": len(positions),
            "positions_in_rupee_totals": len(investments),
            "other_currencies": _other_currency_groups(positions),
        },
        "analysis": analysis,
        "market_context": market_context,
        "watchlist": watchlist,
        "positions": InvestmentSerializer(positions, many=True).data,
        "grounding": {
            "history": {
                "positions": len(investments),
                "total_value": investment_total_float(total_value),
                "total_invested": investment_total_float(total_invested),
                "monthly_sip": investment_total_float(total_sip),
            },
            "evidence": evidence,
            "freshness": evidence_freshness,
            "proof_contract": proof_contract_payload(
                evidence_items=evidence,
                freshness=evidence_freshness,
                required_sources=["Yahoo Finance", "World Bank"],
                advisory_surface="investment_summary",
            ),
            "notes": [
                "What ALFRED noticed comes from your holdings and the public figures below. It is not advice from a licensed adviser.",
            ],
        },
    }


def _investment_allocation_payload(user) -> dict:
    investments = list(Investment.objects.filter(user=user).in_rupee_totals())
    buckets: dict[str, Decimal] = defaultdict(Decimal)
    labels = dict(Investment.ASSET_TYPES)

    for item in investments:
        buckets[item.asset_type] += item.current_value

    ordered = sorted(buckets.items(), key=lambda pair: pair[1], reverse=True)
    return {
        "labels": [labels.get(key, key.replace("_", " ").title()) for key, _ in ordered],
        "values": [investment_total_float(value) for _, value in ordered],
    }


def _investment_growth_payload(user, *, as_of: date | None = None) -> dict:
    investments = list(Investment.objects.filter(user=user).in_rupee_totals())
    as_of = as_of or timezone.localdate()
    today = as_of.replace(day=1)
    labels = []
    values = []
    put_in = []  # today's value plus the SIPs still to come, before any assumed growth
    months_elapsed = list(range(13))

    for month_index in months_elapsed:
        target_year = today.year + ((today.month - 1 + month_index) // 12)
        target_month = ((today.month - 1 + month_index) % 12) + 1
        labels.append(date(target_year, target_month, 1).strftime("%b %Y"))

    unavailable_reason = ""
    try:
        for month_index in months_elapsed:
            projected_value = Decimal("0")
            for item in investments:
                projected_value += _project_position_money(
                    current_value=item.current_value,
                    monthly_sip=item.monthly_sip,
                    annual_return_rate=item.annual_return_rate,
                    months=_months_growing(item, month_index, as_of),
                )
            values.append(investment_total_float(projected_value))
            put_in.append(investment_total_float(sum((item.current_value + item.monthly_sip * _months_growing(item, month_index, as_of) for item in investments), Decimal("0"))))
    except (ValueError, DecimalException, OverflowError):
        values = put_in = []
        unavailable_reason = "Projection unavailable: a recorded return or forecast is outside the supported numeric range. Review your entered return assumptions; recorded holdings are unchanged."

    return {
        "labels": labels,
        "values": values,
        "put_in": put_in,
        "months_elapsed": months_elapsed,
        "available": not unavailable_reason,
        "unavailable_reason": unavailable_reason,
        "assumptions": {
            "month_zero": "recorded_current_value",
            "contribution_timing": "beginning_of_month",
            "annual_return_rate_source": "user_entered",
            "monthly_return_rate_formula": "(1 + annual_return_rate / 100) ^ (1 / 12) - 1",
            "note": "Future months add the entered monthly SIP before applying one month's assumed return; growth and SIPs stop when a holding matures. Actual returns can differ.",
        },
    }


def _portfolio_risk(investments: list[Investment], equity_like_funds=frozenset()) -> str:
    """equity_like_funds: holding ids whose AMFI category weighs as much as equity (INV-04)."""
    if not investments:
        return "No data"

    total_value = sum(item.current_value for item in investments)
    if not total_value:
        return "No data"  # holdings without a value say nothing about risk
    high_risk_weight = sum(
        item.current_value
        for item in investments
        if item.asset_type in {"equity", "crypto", "reit"} or item.risk_level.lower() == "high" or item.pk in equity_like_funds
    )
    ratio = high_risk_weight / total_value
    if ratio >= Decimal("0.65"):
        return "High"
def _months_growing(holding, months: int, as_of: date) -> int:
    """The part of these months a deposit still earns: nothing is assumed about the money after it matures."""
    end = holding.matures_on
    if end is None:
        return months
    return min(months, max(0, (end.year - as_of.year) * 12 + end.month - as_of.month - (end.day < as_of.day)))


    if ratio >= Decimal("0.35"):
        return "Moderate"
    return "Conservative"


def _project_position_value(**kwargs) -> float:
    """Preserve the numeric helper contract for existing projection callers."""
    return float(_project_position_money(**kwargs))


def _project_position_money(*, current_value, monthly_sip, annual_return_rate, months: int) -> Decimal:
    """Start at the recorded value; each future month adds SIP before growth.

    The monthly rate is the one that compounds to the entered yearly return, so 12% a year
    turns 1,00,000 into 1,12,000. Month zero includes no new contribution or growth.
    growth = max(1 + yearly_rate, Decimal("0")) ** (Decimal("1") / 12)
    """
    value = investment_money(current_value)
    yearly_rate = Decimal(str(annual_return_rate or 0)) / 100
    if not yearly_rate.is_finite():
        raise ValueError("Return rate must be finite.")
    contribution = investment_money(monthly_sip)
    for _ in range(months):
        value = (value + contribution) * growth
    return value


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def import_investment_pdf(request):
    upload = request.FILES.get("file")
    if not upload:
        return Response({"error": "Upload an investment PDF or statement first."}, status=status.HTTP_400_BAD_REQUEST)
    if not upload.name.lower().endswith('.pdf'):
        return Response({'detail': 'Choose a PDF investment source.'}, status=400)
    from alfred_ai.services.document_extraction import PDF_PASSWORD_MESSAGE, pdf_is_password_locked
    head = upload.read()
    upload.seek(0)
    if pdf_is_password_locked(head):  # CAMS/KFintech statements always come locked
        return Response({'error': PDF_PASSWORD_MESSAGE}, status=status.HTTP_400_BAD_REQUEST)

    from alfred_ai.services.api_errors import safe_error_details
    from alfred_ai.services.upload_limits import UploadLimitExceeded, UploadFormatError, UploadStorageUnavailable, UploadProtectionUnavailable, UploadTimeout
    from .services.import_review import stage_investment_document
    from .tasks import read_investment_document
    try:
        parsed = portfolio_intelligence_service.parse_portfolio_pdf(upload, request.user, filename=upload.name)
        document = InvestmentImportDocument.objects.get(pk=parsed['upload_id'], user=request.user)
    except UploadTimeout:
        # A scan on a busy PC: keep the file and read it in the background instead of refusing it.
        document = stage_investment_document(user=request.user, parsed={}, upload_file=upload)
        document.summary = 'This scanned file takes a few minutes to read. ALFRED keeps reading it in the background; open its review again later.'
        document.save(update_fields=['summary'])
        try:
            read_investment_document.delay(document.pk)
        except Exception:  # the file is kept; without the background worker it can still be retried from Documents
            logging.getLogger(__name__).warning('Background read of investment document %s could not be queued.', document.pk, exc_info=True)
    except (UploadLimitExceeded, UploadFormatError, UploadStorageUnavailable, UploadProtectionUnavailable) as exc:
        return Response(safe_error_details(exc, type(exc).default_detail, logger_name=__name__), status=exc.status_code)
    except Exception as exc:
        diagnostic = safe_error_details(exc, 'Investment extraction could not complete. The source is retained for review.', logger_name=__name__)
        try:
            document = stage_investment_document(user=request.user, parsed={}, upload_file=upload)
            document.extracted_payload.update(error_code='investment_extraction_failed', error_id=diagnostic['error_id'])
            document.save(update_fields=['extracted_payload'])
        except Exception as persistence_error:
            return Response(safe_error_details(persistence_error, 'The source could not be saved. Keep the original and retry.', logger_name=__name__), status=500)
    return Response(dict(success=True, message=document.summary, investments=[],
        upload=InvestmentImportDocumentSerializer(document, context={'request': request}).data,
        raw_file_retention={'deleted': False, 'enabled': False}), status=201)
