
from rest_framework.generics import ListAPIView, ListCreateAPIView, RetrieveUpdateDestroyAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from alfred_ai.services.api_parsing import TextJSONParser as JSONParser
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework import status
from django.utils import timezone
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from datetime import date
from decimal import Decimal

from alfred_ai.services.materialized_cache import materialize_payload
from alfred_ai.services.currency import RUPEE
from alfred_ai.services.exchange_rates import approximate
from alfred_ai.services.calculation_risk import calculation_risk_snapshot
from alfred_ai.services.upload_privacy import purge_uploaded_file_after_extraction
from alfred_ai.services.api_errors import safe_error_details, safe_error_response
from alfred_ai.services.upload_limits import UploadLimitExceeded, UploadFormatError, UploadStorageUnavailable, UploadProtectionUnavailable
from apps.expenses.models import Expense
from apps.expenses.services.financial_intelligence import _loan_reporting_balance, build_financial_intelligence
from apps.investments.models import Investment
from apps.mobility.models import BikeProfile
from alfred_ai.services import record_parser_learning
from alfred_ai.services.document_extraction import PDF_PASSWORD_MESSAGE, pdf_is_password_locked
from apps.reports.services import operational_logging_service
from apps.loans.services.loan_pdf_parser import loan_pdf_parser
from apps.loans.services import loan_closure_parser, loan_foreclosure_service, loan_intelligence_service
from apps.loans.services.loan_foreclosure_service import ClosureLinkError
from apps.loans.services.payment_review import review_loan_payment_match, serialize_payment_review
from apps.reports.services import reporting_service

from .models import Loan, LoanClosureDocument, LoanImportDocument, LoanPaymentHistory
from .money import loan_money, loan_money_float
from .serializers import CreditCardStatementSerializer, LoanClosureDocumentSerializer, LoanImportDocumentSerializer, LoanSerializer
from .diagnostics import LOAN_PROCESSING_ERROR, LOAN_ERROR_CODE, import_message, public_retention, public_allocation, reconciliation_message


def _loan_dashboard_revision(user) -> str:
    loan_meta = Loan.objects.filter(user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_update=Max("updated_at"),
        total_principal=Sum("principal"),
        total_balance=Sum("remaining_balance"),
    )
    payment_meta = LoanPaymentHistory.objects.filter(loan__user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_payment=Max("payment_date"),
        total_amount=Sum("amount"),
        # Accepting or rejecting a match changes no date, id or amount, only these counts.
        matched=Count("id", filter=Q(match_status="matched")),
        review=Count("id", filter=Q(match_status="review")),
    )
    import_meta = LoanImportDocument.objects.filter(user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_import=Max("created_at"),
    )
    closure_meta = LoanClosureDocument.objects.filter(loan__user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_update=Max("updated_at"),
    )
    investment_meta = Investment.objects.filter(user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_update=Max("updated_at"),
        total_value=Sum("current_value"),
    )
    expense_meta = Expense.objects.filter(user=user).aggregate(
        count=Count("id"),
        max_id=Max("id"),
        latest_expense=Max("transaction_date"),
        total_amount=Sum("amount"),
    )
    vehicle_meta = BikeProfile.objects.filter(user=user).aggregate(
        count=Count("id"), latest_update=Max("updated_at"), total_value=Sum("estimated_market_value"),
    )
    profile_token = ":".join(
        str(value or "")
        for value in (
            getattr(user, "monthly_income", ""),
            getattr(user, "monthly_income_basis", ""),
            getattr(user, "rent_or_emi", ""),
            getattr(user, "income_currency", ""),
            getattr(user, "rent_currency", ""),
            getattr(user, "city_type", ""),
        )
    )
    return "|".join(
        str(value or "")
        for value in (
            "loan-dashboard-v7-safe-diagnostics",
            loan_meta["count"],
            loan_meta["max_id"],
            loan_meta["latest_update"],
            loan_meta["total_principal"],
            loan_meta["total_balance"],
            payment_meta["count"],
            payment_meta["max_id"],
            payment_meta["latest_payment"],
            payment_meta["matched"],
            payment_meta["review"],
            payment_meta["total_amount"],
            import_meta["count"],
            import_meta["max_id"],
            import_meta["latest_import"],
            closure_meta["count"],
            closure_meta["max_id"],
            closure_meta["latest_update"],
            investment_meta["count"],
            investment_meta["max_id"],
            investment_meta["latest_update"],
            investment_meta["total_value"],
            expense_meta["count"],
            expense_meta["max_id"],
            expense_meta["latest_expense"],
            expense_meta["total_amount"],
            vehicle_meta["count"],
            vehicle_meta["latest_update"],
            vehicle_meta["total_value"],
            profile_token,
        )
    )


def _create_loan_import_document(*, request, upload_file, parsed: dict, created_loans: list[Loan]):
    from .services.import_review import stage_loan_document
    return stage_loan_document(user=request.user, parsed=parsed, upload_file=upload_file)

class LoanListCreateView(ListCreateAPIView):
    serializer_class = LoanSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Loan.objects.filter(user=self.request.user).order_by("-start_date", "-id")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class LoanDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = LoanSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Loan.objects.filter(user=self.request.user)


class LoanSummaryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            payload = materialize_payload(
                namespace="loan-summary",
                user_id=request.user.id,
                revision=_loan_dashboard_revision(request.user),
                ttl_seconds=60,
                builder=lambda: _build_loan_summary_payload(request),
            )
        except Exception as exc:
            return safe_error_response(exc, "Loan summary is temporarily unavailable. Please retry.",
                                       logger_name=__name__, field="error", status_code=500)
        # Display only, after the cache: converted figures never reach the stored loan totals.
        summary = payload["summary"]
        groups = summary.get("other_currencies") or []
        summary["other_currencies"], summary["display_currency"] = approximate(
            request, groups, ("outstanding", "monthly_emi"),
            {"outstanding": [(summary.get("manual_total_outstanding") or 0, RUPEE)] + [(group["outstanding"], group["currency"]) for group in groups]})
        return Response(payload)


def _build_loan_summary_payload(request) -> dict:
    intelligence = build_financial_intelligence(request.user)
    return {
        "summary": intelligence["loan_portfolio"],
        "balance_sheet": {
            "total_liabilities": intelligence["balance_sheet"]["total_liabilities"],
            "pending_foreclosure_balance": intelligence["balance_sheet"].get(
                "pending_foreclosure_balance",
                intelligence["balance_sheet"].get("pending_foreclosure_excluded_balance", 0.0),
            ),
            "pending_foreclosure_excluded_balance": intelligence["balance_sheet"]["pending_foreclosure_excluded_balance"],
            "summary": intelligence["balance_sheet"]["summary"],
        },
        "behavior": {
            "stress_score": intelligence["summary"]["stress_score"],
            "financial_stress_score": intelligence["summary"].get("financial_stress_score", intelligence["summary"]["stress_score"]),
            # The one EMI share every page shows; None without an income, never 0%.
            "loan_dti": intelligence["baseline"]["loan_dti"] if intelligence["baseline"]["monthly_income"] > 0 else None,
            "coach_tone": intelligence["behavior"]["coach_tone"],
        },
        "chart": {
            "labels": intelligence["charts"]["debt_labels"],
            "values": intelligence["charts"]["debt_values"],
        },
        "recent_imports": LoanImportDocumentSerializer(
            LoanImportDocument.objects.filter(user=request.user).prefetch_related("linked_loans")[:8],
            many=True,
            context={"request": request},
        ).data,
        "recent_closures": LoanClosureDocumentSerializer(
            LoanClosureDocument.objects.filter(loan__user=request.user).select_related("loan", "foreclosure_snapshot")[:6],
            many=True,
            context={"request": request},
        ).data,
    }


class LoanImportDocumentListView(ListAPIView):
    serializer_class = LoanImportDocumentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return LoanImportDocument.objects.filter(user=self.request.user).prefetch_related("linked_loans")


class LoanConsolidationView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request):
        loan_ids = request.data.get("loan_ids") or []
        if not isinstance(loan_ids, list) or not all(str(item).isdigit() for item in loan_ids):
            return Response({"detail": "Choose loans from your own register."}, status=status.HTTP_400_BAD_REQUEST)
        loan_ids = [int(item) for item in loan_ids]
        if len(loan_ids) < 2:
            return Response({"detail": "Select at least two active loans to consolidate."}, status=status.HTTP_400_BAD_REQUEST)

        source_loans = list(Loan.objects.filter(user=request.user, pk__in=loan_ids, is_active=True, verification_status="confirmed").order_by("id"))
        if len(source_loans) != len(set(loan_ids)):
            return Response({"detail": "Choose active, confirmed loans from your own register."}, status=status.HTTP_400_BAD_REQUEST)
        if len({loan.currency for loan in source_loans}) > 1:  # no FX: balances in different currencies cannot be added
            return Response({"detail": "Consolidate only loans recorded in the same currency."}, status=status.HTTP_400_BAD_REQUEST)

        start_date_value = request.data.get("start_date") or timezone.localdate().isoformat()
        try:
            start_date = date.fromisoformat(start_date_value)
        except (TypeError, ValueError):
            return Response({"detail": "Provide a valid consolidation start date."}, status=status.HTTP_400_BAD_REQUEST)

        total_balance = sum((loan_money(loan.remaining_balance if loan.remaining_balance is not None else loan.principal)
                             for loan in source_loans), loan_money(0))
        lender = str(request.data.get("lender") or "").strip()
        if not lender or not isinstance(request.data["lender"], str):
            return Response({"detail": "Provide the new lender for the consolidated loan."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            principal = loan_money(request.data.get("principal") or total_balance)
            emi = loan_money(request.data.get("emi") or 0)
        except ValueError as exc:
            return safe_error_response(exc, "Enter valid principal and EMI amounts.", logger_name=__name__)
        loan_type = request.data.get("loan_type") or "other"
        if loan_type not in dict(Loan.LOAN_TYPE_CHOICES):
            return Response({"detail": "Choose a loan type from the list."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            interest_rate = float(request.data.get("interest_rate") or 0)
            tenure_months = int(request.data.get("tenure_months") or 0)
        except (TypeError, ValueError, OverflowError):
            return Response({"detail": "Enter the interest rate and tenure as numbers."}, status=status.HTTP_400_BAD_REQUEST)
        if not 0 <= interest_rate <= 100 or tenure_months > 600:
            return Response({"detail": "The interest rate must be 0 to 100% and the tenure at most 600 months."}, status=status.HTTP_400_BAD_REQUEST)
        if principal <= 0 or emi <= 0 or tenure_months <= 0:
            return Response({"detail": "Principal, EMI, and tenure must be greater than zero."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            consolidated_loan = loan_intelligence_service.consolidate_loans(
                user=request.user,
                source_loans=source_loans,
                consolidated_loan_type=loan_type,
                lender=lender,
                loan_account_number=str(request.data.get("loan_account_number") or "").strip(),
                principal=principal,
                interest_rate=interest_rate,
                emi=emi,
                tenure_months=tenure_months,
                start_date=start_date,
                notes=str(request.data.get("notes") or "").strip(),
            )
        except ValueError as exc:
            return safe_error_response(exc, "One of these loans changed meanwhile. Reload the page and try again.", logger_name=__name__)

        return Response(
            {
                "success": True,
                "message": f"Consolidated {len(source_loans)} loans into a new loan with {lender}.",
                "loan": LoanSerializer(consolidated_loan).data,
            },
            status=status.HTTP_201_CREATED,
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def import_loan_pdf(request):
    """Import loans from PDF (loan book or statement)."""
    processing_stage = "validation"
    try:
        if 'file' not in request.FILES:
            return Response(
                {"error": "No file provided"},
                status=status.HTTP_400_BAD_REQUEST
            )

        pdf_file = request.FILES['file']

        # Validate file type
        if not pdf_file.name.lower().endswith('.pdf'):
            return Response(
                {"error": "Only PDF files are supported"},
                status=status.HTTP_400_BAD_REQUEST
            )
        head = pdf_file.read()
        pdf_file.seek(0)
        if pdf_is_password_locked(head):
            return Response({"error": PDF_PASSWORD_MESSAGE}, status=status.HTTP_400_BAD_REQUEST)

        processing_stage = "parser"
        parsed = loan_pdf_parser.parse_document(pdf_file, user=request.user, filename=pdf_file.name)
        processing_stage = "persistence"

        upload_record = _create_loan_import_document(request=request, upload_file=pdf_file, parsed=parsed, created_loans=[])
        created_loans = []
        raw_file_retention = {'deleted': False, 'enabled': False}
        return Response({
            "success": True,
            "message": "Loan extraction saved for review. No canonical loan records were changed.",
            "document_type": parsed["document_type"],
            "parse_confidence": parsed["confidence"],
            "loans": LoanSerializer(created_loans, many=True).data,
            "upload": LoanImportDocumentSerializer(upload_record, context={"request": request}).data,
            "raw_file_retention": public_retention(raw_file_retention),
        }, status=status.HTTP_201_CREATED)

    except (UploadLimitExceeded, UploadFormatError, UploadStorageUnavailable, UploadProtectionUnavailable) as exc:
        return safe_error_response(exc, type(exc).default_detail, logger_name=__name__, status_code=exc.status_code)
    except APIException as exc:
        return safe_error_response(exc, LOAN_PROCESSING_ERROR, logger_name=__name__, status_code=exc.status_code)
    except Exception as e:
        diagnostic = safe_error_details(e, LOAN_PROCESSING_ERROR, logger_name=f"{__name__}.{processing_stage}", field="error")
        diagnostic["error_code"] = LOAN_ERROR_CODE
        if processing_stage == "parser":
            parsed = {
                "document_type": "other",
                "confidence": 0.0,
                "extracted_text": "",
                "loans": [],
            }
            try:
                with transaction.atomic():
                    upload_record = _create_loan_import_document(
                        request=request,
                        upload_file=pdf_file,
                        parsed=parsed,
                        created_loans=[],
                    )
                    upload_record.parser_status = "failed"
                    upload_record.summary = import_message("failed")
                    upload_record.extracted_payload.update(diagnostic)
                    upload_record.save(update_fields=["parser_status", "summary", "extracted_payload"])
                    operational_logging_service.log(
                        user=request.user,
                        module="loans",
                        category="document",
                        scope="loan_document",
                        event_type="loan_document_failed",
                        severity="error",
                        document_id=upload_record.id,
                        file_name="",
                        message="Loan document upload hit a parser failure and was kept for review.",
                        payload=diagnostic,
                    )
                    raw_file_retention = {'deleted': False, 'enabled': False}
                return Response(
                    {
                        "success": False,
                        "message": upload_record.summary,
                        **diagnostic,
                        "document_type": "other",
                        "parse_confidence": 0,
                        "loans": [],
                        "upload": LoanImportDocumentSerializer(upload_record, context={"request": request}).data,
                        "raw_file_retention": public_retention(raw_file_retention),
                    },
                    status=status.HTTP_201_CREATED,
                )
            except Exception as fallback_error:
                return safe_error_response(fallback_error, "Loan document could not be saved. Please retry.",
                                           logger_name=f"{__name__}.review_persistence", field="error", status_code=500)
        return Response(
            diagnostic,
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def payoff_loan(request, pk):
    """Close a loan using a foreclosure / no-due document."""
    try:
        loan = Loan.objects.get(pk=pk, user=request.user)

        if loan.current_status in {"foreclosed", "closed", "prepaid"}:  # one waiting for its closing payment may still get a corrected letter
            return Response(
                {"error": "Loan is already paid off"},
                status=status.HTTP_400_BAD_REQUEST
            )

        closure_file = request.FILES.get("file")
        if closure_file is None:
            return Response({"detail": "Upload the foreclosure or no-due document to close this loan."}, status=status.HTTP_400_BAD_REQUEST)

        parsed = loan_closure_parser.parse_document(closure_file, closure_file.name, user=request.user)
        try:
            result = loan_foreclosure_service.process_document(
                user=request.user,
                selected_loan=loan,
                closure_file=closure_file,
                parsed=parsed,
                requested_closure_amount=(loan_money(request.data["final_payment_amount"])
                                          if request.data.get("final_payment_amount") not in (None, "") else None),
                requested_closure_date=(request.data.get("closure_date") or "").strip() or None,
            )
        except ClosureLinkError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ValueError as exc:
            return safe_error_response(exc, "Check the closure document, payment amount, and selected loan.", logger_name=__name__)

        closure_document = result.closure_document
        record_parser_learning(
            user=request.user,
            scope="loan_closure_document",
            filename=closure_file.name,
            detected_type="loan_closure_document",
            text=parsed.get("extracted_text") or "",
            field_names=[key for key, value in parsed.get("payload", {}).items() if value not in ("", None, 0)],
            parser_status=closure_document.parser_status,
            confidence=closure_document.parse_confidence,
        )
        raw_file_retention = purge_uploaded_file_after_extraction(
            closure_document,
            "uploaded_file",
            reason="loan_closure_document_extraction_complete",
            metadata_filter=public_retention,
        )

        if closure_document.verification_status != "verified":
            reporting_service.create_system_ticket(
                user=request.user,
                module="loans",
                title="Rejected foreclosure document",
                summary=f"A foreclosure document for loan {loan.id} was rejected because it could not be verified against the selected loan.",
                context_payload={
                    "loan_id": loan.id,
                    "document_id": closure_document.id,
                    "reason": closure_document.verification_notes,
                },
            )
            return Response(
                {
                    "detail": "Closure document could not be verified against the selected loan.",
                    "document": LoanClosureDocumentSerializer(closure_document, context={"request": request}).data,
                    "raw_file_retention": public_retention(raw_file_retention),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response({
            "success": True,
            "message": result.message,
            "loan": LoanSerializer(result.loan).data,
            "document": LoanClosureDocumentSerializer(closure_document, context={"request": request}).data,
            "raw_file_retention": public_retention(raw_file_retention),
            "reconciliation": {
                "status": getattr(result.snapshot, "reconciliation_status", "unmatched"),
                "matched_payment_total": loan_money_float(getattr(result.snapshot, "matched_payment_total", 0)),
                "notes": reconciliation_message(getattr(result.snapshot, "reconciliation_status", "unmatched")),
                "settlement_allocation": public_allocation((getattr(result.snapshot, "audit_payload", {}) or {}).get("settlement_allocation")),
            },
        }, status=status.HTTP_200_OK if result.confirmed else status.HTTP_202_ACCEPTED)

    except Loan.DoesNotExist:
        return Response(
            {"error": "Loan not found"},
            status=status.HTTP_404_NOT_FOUND
        )
    except (UploadLimitExceeded, UploadFormatError, UploadStorageUnavailable, UploadProtectionUnavailable) as exc:
        return safe_error_response(exc, type(exc).default_detail, logger_name=__name__, status_code=exc.status_code)
    except APIException as exc:
        return safe_error_response(exc, LOAN_PROCESSING_ERROR, logger_name=__name__, status_code=exc.status_code)
    except Exception as e:
        return safe_error_response(e, "Closure document could not be processed. Please retry.",
                                   logger_name=__name__, field="error", status_code=500)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def detect_loans_from_expenses(request):
    """Auto-detect loans from expense transactions."""
    try:
        result = loan_intelligence_service.detect_loan_payments(request.user)
        # A reviewed statement never closes a loan by itself, and the closure letter was not retried, so a payoff that
        # arrived after the letter was never matched (in-app check 2026-12-13). This owner click checks it.
        closed = loan_foreclosure_service.reconcile_pending_foreclosures(user=request.user)
        message = f"Detected {result['detected_loans']} new loans and tracked {result['new_payments']} payments"
        if result["detected_loans"]:
            message += "; a new loan is an estimate and stays out of your totals until you confirm its terms"
        if result["balances_changed"]:
            message += f"; {result['balances_changed']} payment(s) changed a loan balance; check it against your lender's statement"
        if closed:
            message += f"; {len(closed)} foreclosure(s) confirmed by a matching payment"

        return Response({
            "success": True,
            "detected_loans": result['detected_loans'],
            "updated_loans": result['updated_loans'],
            "new_payments": result['new_payments'],
            "review_payments": result['review_payments'],
            "foreclosures_confirmed": len(closed),
            "message": message,
        })

    except Exception as e:
        return safe_error_response(e, "Loan payment detection is temporarily unavailable. Please retry.",
                                   logger_name=__name__, field="error", status_code=500)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([JSONParser, FormParser])
def review_loan_payment(request, payment_id):
    """Accept or reject a low-confidence loan repayment match."""
    try:
        payment = review_loan_payment_match(
            user=request.user,
            payment_id=payment_id,
            decision=request.data.get("decision"),
            reviewer=request.user,
            notes=(request.data.get("notes") or "").strip(),
        )
        return Response(
            {
                "success": True,
                "payment": serialize_payment_review(payment),
                "calculation_risk": calculation_risk_snapshot(),
            },
            status=status.HTTP_200_OK,
        )
    except LoanPaymentHistory.DoesNotExist:
        return Response({"detail": "Loan payment review row not found."}, status=status.HTTP_404_NOT_FOUND)
    except ValueError as exc:
        return safe_error_response(exc, "Choose a valid loan payment review decision.", logger_name=__name__)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def loan_metrics(request):
    """Get comprehensive loan metrics."""
    try:
        payload = materialize_payload(
            namespace="loan-metrics",
            user_id=request.user.id,
            revision=_loan_dashboard_revision(request.user),
            ttl_seconds=60,
            builder=lambda: loan_intelligence_service.calculate_loan_metrics(request.user),
        )
        return Response(payload)

    except Exception as e:
        return safe_error_response(e, "Loan metrics are temporarily unavailable. Please retry.",
                                   logger_name=__name__, field="error", status_code=500)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def calculate_networth(request):
    """Calculate user's net worth across all financial assets."""
    try:
        payload = materialize_payload(
            namespace="loan-networth",
            user_id=request.user.id,
            revision=_loan_dashboard_revision(request.user),
            ttl_seconds=60,
            builder=lambda: _build_networth_payload(request.user),
        )
        return Response(payload)

    except Exception as e:
        return safe_error_response(e, "Net worth is temporarily unavailable. Please retry.",
                                   logger_name=__name__, field="error", status_code=500)


def _build_networth_payload(user) -> dict:
    intelligence = build_financial_intelligence(user)
    balance_sheet = intelligence["balance_sheet"]
    total_assets = round(float(balance_sheet.get("total_assets", 0) or 0), 2)
    total_debt = round(float(balance_sheet.get("total_liabilities", 0) or 0), 2)
    net_worth = round(float(balance_sheet.get("net_worth", 0) or 0), 2)

    asset_rows = balance_sheet.get("assets") or []
    liability_rows = balance_sheet.get("liabilities") or []

    asset_lookup = {str(item.get("label") or ""): round(float(item.get("amount", 0) or 0), 2) for item in asset_rows}
    liability_lookup = {str(item.get("label") or ""): round(float(item.get("amount", 0) or 0), 2) for item in liability_rows}

    assets_breakdown = {
        "cash": asset_lookup.get("Cash and bank balances", 0.0),
        "investments": asset_lookup.get("Investments", 0.0),
        "home_property_acquisition_cost": asset_lookup.get("Your home (what it cost)", 0.0),
        "vehicles": asset_lookup.get("Vehicles (estimated current market value)", 0.0),
        # Compatibility alias; totals use the canonical asset rows only.
        "utility_and_income_supporting_vehicles": asset_lookup.get("Vehicles (estimated current market value)", 0.0),
        "total": total_assets,
    }

    liabilities_breakdown = {
        "loans": liability_lookup.get("Loans still to pay", 0.0),
        "pending_foreclosure_balance": round(
            balance_sheet.get("pending_foreclosure_balance", balance_sheet.get("pending_foreclosure_excluded_balance", 0.0)),
            2,
        ),
        "pending_foreclosure_excluded_balance": round(balance_sheet.get("pending_foreclosure_excluded_balance", 0.0), 2),
        "credit_card_liability": liability_lookup.get("Credit card balances", 0.0),
        "overdrawn_accounts": liability_lookup.get("Overdrawn accounts", 0.0),
        "lifestyle_vehicle_burden": 0.0,
        "total": total_debt,
    }

    investment_by_type = {}
    for inv in Investment.objects.filter(user=user).in_rupee_totals():
        asset_type = inv.get_asset_type_display()
        if asset_type not in investment_by_type:
            investment_by_type[asset_type] = 0
        investment_by_type[asset_type] += inv.current_value

    loan_by_type = {}
    for loan in Loan.objects.filter(user=user, verification_status="confirmed").in_rupee_totals().exclude(status__in=["foreclosed", "closed", "prepaid"]):
        loan_type = loan.get_loan_type_display()
        if loan_type not in loan_by_type:
            loan_by_type[loan_type] = 0
        loan_by_type[loan_type] += Decimal(str(_loan_reporting_balance(loan, today=timezone.localdate())))  # as in the total: unknown is estimated, not 0

    debt_to_asset_ratio = (total_debt / total_assets * 100) if total_assets > 0 else 0

    if not total_assets and not total_debt:
        health_status = "No data"
        message = "Add current account balances, investments and loans to assess your net worth."
    elif net_worth > 1000000:
        health_status = "Excellent"
        message = "Strong financial position with healthy net worth"
    elif net_worth > 500000:
        health_status = "Good"
        message = "Good financial health, continue building wealth"
    elif net_worth > 100000:
        health_status = "Fair"
        message = "Moderate net worth, focus on increasing assets"
    elif net_worth > 0:
        health_status = "Needs Improvement"
        message = "Low net worth, reduce debt and increase savings"
    elif net_worth == 0:
        health_status = "Balanced"
        message = "Recorded assets equal recorded liabilities."
    else:
        health_status = "Critical"
        message = "Negative net worth - debt exceeds assets. Urgent action needed"

    return {
        "net_worth": net_worth,
        "assets": assets_breakdown,
        "liabilities": liabilities_breakdown,
        "investment_breakdown": {k: float(round(v, 2)) for k, v in investment_by_type.items()},
        "loan_breakdown": {k: float(round(v, 2)) for k, v in loan_by_type.items()},
        "metrics": {
            "debt_to_asset_ratio": round(debt_to_asset_ratio, 2),
            "asset_allocation": {
                "cash_percentage": round((assets_breakdown["cash"] / total_assets * 100) if total_assets > 0 else 0, 2),
                "investment_percentage": round((assets_breakdown["investments"] / total_assets * 100) if total_assets > 0 else 0, 2),
                "home_property_percentage": round((assets_breakdown["home_property_acquisition_cost"] / total_assets * 100) if total_assets > 0 else 0, 2),
                "vehicle_asset_percentage": round((assets_breakdown["vehicles"] / total_assets * 100) if total_assets > 0 else 0, 2),
            }
        },
        "health": {
            "status": health_status,
            "message": message
        },
        "insights": [
            f"Your net worth is INR {net_worth:,.0f}",
            f"Total assets: INR {total_assets:,.0f}",
            f"Total liabilities: INR {total_debt:,.0f}",
            f"Debt-to-Asset ratio: {debt_to_asset_ratio:.1f}%"
        ]
    }


def _json_money(value):
    return {key: _json_money(item) for key, item in value.items()} if isinstance(value, dict) else (
        float(value) if hasattr(value, "quantize") else value)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def move_loan_to_another_lender(request, pk):
    """The owner confirms that a loan was closed by a new lender, with an optional top-up."""
    from .services.balance_transfer import move_loan, top_up_marked_as_income

    try:
        moved_on = date.fromisoformat(str(request.data.get("moved_on") or ""))
        new_id = int(request.data.get("new_loan_id") or 0)
    except (TypeError, ValueError):
        return Response({"detail": "Choose the new loan and the date the old one was closed."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        loan = move_loan(request.user, pk, new_id=new_id, paid_to_old=request.data.get("paid_to_old"), moved_on=moved_on,
                         other_costs=request.data.get("other_costs") or 0, home_purchase_price=request.data.get("home_purchase_price") or 0)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    message = "Loan moved. The old loan is closed and no longer counts in your EMIs or what you owe."
    credits = top_up_marked_as_income(loan)
    if credits:
        dates = ", ".join(f"{row.transaction_date:%d %b %Y}" for row in credits)
        message += f" A credit on {dates} looks like your top-up but is filed as income. Change its category under Spending."
    return Response({"message": message, "loan": LoanSerializer(loan, context={"request": request}).data})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def loan_prepayment(request, pk):
    """Read-only prepayment what-if for one active loan; nothing is written."""
    from decimal import Decimal, InvalidOperation
    from apps.ml_engine.services.affordability import safe_baseline
    from apps.loans.services.prepayment import liquidity_after, simulate

    loan = Loan.objects.filter(pk=pk, user=request.user).first()
    if loan is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    if loan.current_status != "active":
        return Response({"detail": "Prepayment what-ifs are for active loans only."}, status=status.HTTP_400_BAD_REQUEST)
    if not loan.is_confirmed:
        return Response({"detail": "This loan is an estimate from your payments. Confirm its terms first; savings are never worked out from guesses."},
                        status=status.HTTP_400_BAD_REQUEST)
    if loan.remaining_balance is None:
        return Response({"detail": "Record the outstanding balance first; it is never guessed from the original principal."},
                        status=status.HTTP_400_BAD_REQUEST)
    try:
        amount = loan_money(request.query_params.get("amount", ""))
        raw_return = request.query_params.get("expected_return", "")
        expected = Decimal(raw_return) if raw_return != "" else None
        if expected is not None and not (expected.is_finite() and Decimal("0") <= expected <= Decimal("30")):
            raise ValueError("Enter an expected yearly return between 0 and 30 percent.")
        result = simulate(balance=loan.remaining_balance, emi=loan.emi, annual_rate=loan.interest_rate, amount=amount,
                          mode=request.query_params.get("mode", "reduce_tenure"), expected_return=expected)
    except (ValueError, InvalidOperation) as exc:
        message = str(exc) if isinstance(exc, ValueError) and str(exc) else "Enter a valid amount."
        return Response({"detail": message}, status=status.HTTP_400_BAD_REQUEST)
    if loan.currency in (None, "INR"):
        liquidity = liquidity_after(safe_baseline(request.user), result["prepayment"])
    else:
        liquidity = {"status": "unknown", "detail": f"Bank balances are totalled in rupees; this loan is in {loan.currency}, with no conversion."}
    result.update(loan_id=loan.pk, currency=loan.currency, annual_interest_rate=loan.interest_rate,
                  outstanding_balance=loan.remaining_balance, liquidity=liquidity, assumptions=[
                      "Interest is charged monthly on the reducing balance; your lender may accrue daily.",
                      "Prepayment or foreclosure charges and tax effects are not included.",
                      "The investing comparison assumes a steady yearly return, compounded monthly; real returns vary and can be negative.",
                  ])
    return Response(_json_money(result))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def loan_strategies(request):
    """FIN2-004: read-only comparison of debt strategies on the person's active, confirmed rupee loans; nothing is written."""
    from decimal import Decimal, InvalidOperation
    from apps.loans.money import LOAN_MONEY_LIMIT
    from apps.loans.services.debt_strategies import compare

    rows = Loan.objects.filter(user=request.user, verification_status="confirmed")
    loans = [dict(name=loan.lender or loan.get_loan_type_display(), balance=loan.remaining_balance, rate=loan.interest_rate, emi=loan.emi)
             for loan in rows.in_rupee_totals().order_by("id") if loan.current_status == "active"]
    other = sum(1 for loan in rows.exclude(pk__in=rows.in_rupee_totals()) if loan.current_status == "active")

    def number(key, high, default="0"):
        value = Decimal(request.query_params.get(key) or default)
        if not (value.is_finite() and Decimal("0") <= value <= high):
            raise ValueError(f"Enter {key.replace('_', ' ')} between 0 and {high}.")
        return value

    try:
        rate = request.query_params.get("consolidation_rate") or None
        options = dict(monthly_extra=number("monthly_extra", LOAN_MONEY_LIMIT), lump_sum=number("lump_sum", LOAN_MONEY_LIMIT),
                       consolidation_rate=number("consolidation_rate", Decimal("60")) if rate else None,
                       consolidation_fee_percent=number("consolidation_fee_percent", Decimal("10")),
                       foreclosure_fee_percent=number("foreclosure_fee_percent", Decimal("10")), fund_rate=number("fund_rate", Decimal("20")))
    except (ValueError, InvalidOperation) as exc:
        message = str(exc) if isinstance(exc, ValueError) and str(exc) else "Enter valid amounts and percentages."
        return Response({"detail": message}, status=status.HTTP_400_BAD_REQUEST)
    today = timezone.localdate()
    start = date(today.year + today.month // 12, today.month % 12 + 1, 1)
    result = compare(loans, start=start, **options)
    result.update(currency=RUPEE, other_currency_loans=other)
    return Response(result)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def loan_foreclosure_plan(request, pk):
    """FIN2-005: read-only monthly foreclosure-fund plan for one active loan; nothing is paid, saved or changed."""
    from decimal import Decimal, InvalidOperation
    from apps.loans.money import LOAN_MONEY_LIMIT
    from apps.loans.services.foreclosure_planner import plan_for_loan

    loan = Loan.objects.filter(pk=pk, user=request.user).first()
    if loan is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    if loan.current_status != "active":
        return Response({"detail": "Foreclosure plans are for active loans only."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        saving = Decimal(request.query_params.get("saving") or "0")
        fee = request.query_params.get("fee_percent") or None
        if not (saving.is_finite() and Decimal("0") < saving <= LOAN_MONEY_LIMIT):
            raise ValueError("Enter the amount you can save each month.")
        if fee is not None and not (Decimal(fee).is_finite() and Decimal("0") <= Decimal(fee) <= Decimal("10")):
            raise ValueError("Enter a foreclosure charge between 0 and 10 percent.")
    except (ValueError, InvalidOperation) as exc:
        message = str(exc) if isinstance(exc, ValueError) and str(exc) else "Enter valid amounts."
        return Response({"detail": message}, status=status.HTTP_400_BAD_REQUEST)
    savings = [saving / 2, saving, saving * 2]  # the amount asked for, with half and double beside it
    return Response(_exact_text(plan_for_loan(request.user, loan, savings=savings, entered_fee_percent=fee)))


def _exact_text(value):
    """Exact money as text, through nested lists and dicts (DRF would turn Decimal into a float)."""
    from decimal import Decimal
    if isinstance(value, dict):
        return {key: _exact_text(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_exact_text(item) for item in value]
    return str(value) if isinstance(value, Decimal) else value


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def loan_scenarios(request):
    """FIN2-006: two options side by side on the person's canonical figures and confirmed rupee loans; nothing is written."""
    from decimal import InvalidOperation
    from apps.ml_engine.services.affordability import safe_baseline
    from apps.loans.services.foreclosure_planner import closing_facts
    from apps.loans.services.scenarios import KINDS, compare

    kind = request.query_params.get("kind") or ""
    if not kind:
        return Response({"kinds": KINDS})
    loans = [dict(id=loan.pk, name=loan.lender or loan.get_loan_type_display(), balance=loan.remaining_balance, rate=loan.interest_rate, emi=loan.emi)
             for loan in Loan.objects.filter(user=request.user, verification_status="confirmed").in_rupee_totals().order_by("id")
             if loan.current_status == "active" and loan.remaining_balance and loan.emi and loan.interest_rate is not None]
    if kind in ("foreclose_or_invest", "prepay_home_or_keep_cash"):
        for item in loans:
            if str(item["id"]) == str(request.query_params.get("loan") or ""):
                item["terms"] = closing_facts(request.user, Loan.objects.get(pk=item["id"], user=request.user))["terms"]
    try:
        result = compare(kind, request.query_params, baseline=safe_baseline(request.user), loans=loans)
    except (ValueError, InvalidOperation) as exc:
        message = str(exc) if isinstance(exc, ValueError) and str(exc) else "Enter valid amounts and percentages."
        return Response({"detail": message}, status=status.HTTP_400_BAD_REQUEST)
    result.update(currency=RUPEE, loans=[{"id": loan["id"], "name": loan["name"]} for loan in loans])
    return Response(_exact_text(result))


class CreditCardStatementListCreateView(ListCreateAPIView):
    """FIN2-003: the owner's card statements; written only when the owner submits one."""
    serializer_class = CreditCardStatementSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        from .models import CreditCardStatement
        return CreditCardStatement.objects.filter(user=self.request.user).select_related("card")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class CreditCardStatementDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = CreditCardStatementSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        from .models import CreditCardStatement
        return CreditCardStatement.objects.filter(user=self.request.user).select_related("card")


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def credit_card_overview(request):
    """FIN2-003: each Credit Card account with its latest statement assessed; missed and revolving cards first. Read only."""
    from apps.expenses.models import BankAccount
    from .models import CreditCardStatement
    from .services.credit_cards import assess

    today = timezone.localdate()
    cards = []
    for card in BankAccount.objects.filter(user=request.user, account_type="credit").order_by("bank_name", "id"):
        latest = CreditCardStatement.objects.filter(card=card).order_by("-statement_date", "-id").first()
        row = {"card": card.pk, "name": card.display_name, "currency": card.currency, "closed": not card.is_active,
               "balance_on_account": card.current_balance, "statement": None}
        if latest:
            seen = Expense.objects.filter(user=request.user, direction="debit", category="credit_card",
                                          transaction_date__gte=latest.statement_date, transaction_date__lte=max(latest.due_date, today))
            row["statement"] = {"id": latest.pk, "statement_date": latest.statement_date.isoformat(), "due_date": latest.due_date.isoformat(),
                                **assess(latest, today=today),
                                "card_payments_seen_in_bank": sum((item.amount for item in seen.in_rupee_totals()), Decimal("0"))}
        cards.append(row)
    cards.sort(key=lambda row: (row["statement"]["rank"] if row["statement"] else 5, row["name"]))
    return Response(_exact_text({"cards": cards, "flags": [{"card": row["name"], "status": row["statement"]["status"], "text": row["statement"]["text"]}
                                                           for row in cards if row["statement"] and row["statement"]["rank"] <= 2]}))


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def credit_card_balance_transfer(request, pk):
    """FIN2-003: keep a statement's balance on the card or move it; read only."""
    from decimal import InvalidOperation
    from .models import CreditCardStatement
    from .services.credit_cards import balance_transfer

    statement = CreditCardStatement.objects.filter(pk=pk, user=request.user).first()
    if statement is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    if statement.apr is None:
        return Response({"detail": "Record this card's interest rate (APR) first; it is never guessed."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        def number(key, high, default=None):
            value = Decimal(request.query_params.get(key) or default or "")
            if not (value.is_finite() and Decimal("0") <= value <= high):
                raise ValueError(f"Enter {key.replace('_', ' ')} between 0 and {high}.")
            return value
        after = request.query_params.get("after_rate") or None
        result = balance_transfer(max(statement.statement_balance - statement.amount_paid, 0), card_apr=statement.apr,
                                  monthly_payment=number("monthly_payment", Decimal("999999999999.99")), fee_percent=number("fee_percent", Decimal("10"), "0"),
                                  promo_rate=number("promo_rate", Decimal("60"), "0"), promo_months=int(number("promo_months", Decimal("60"), "0")),
                                  after_rate=number("after_rate", Decimal("60")) if after else None)
    except (ValueError, InvalidOperation) as exc:
        message = str(exc) if isinstance(exc, ValueError) and str(exc) else "Enter valid amounts and percentages."
        return Response({"detail": message}, status=status.HTTP_400_BAD_REQUEST)
    return Response(_exact_text({**result, "currency": statement.card.currency}))
