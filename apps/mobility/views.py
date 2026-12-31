from datetime import date as date_cls
import hashlib
import json

from django.db import OperationalError, transaction
from django.db.models import Count, F, Max, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.generics import ListCreateAPIView, RetrieveUpdateDestroyAPIView
from rest_framework.parsers import FormParser, MultiPartParser
from alfred_ai.services.currency import rupee_amount
from alfred_ai.services.exchange_rates import approximate
from alfred_ai.services.api_parsing import TextJSONParser as JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from alfred_ai.pagination import OptionalPageNumberPagination
from alfred_ai.services import record_parser_learning
from alfred_ai.services.materialized_cache import materialize_payload
from apps.expenses.money import money_float
from apps.expenses.services.financial_intelligence import _numeric_currency_payload
from alfred_ai.services.upload_privacy import purge_uploaded_file_after_extraction, remove_unreferenced_files
from apps.reports.services import operational_logging_service
from .models import BikeConditionSnapshot, BikeDocument, BikeIssueReport, BikeProfile, BikeServiceRecord, FuelRefillLog, TravelPlan, TripLog, TripPhoto, TripVideo
from .serializers import (
    BikeConditionSnapshotSerializer,
    BikeDocumentSerializer,
    BikeIssueReportSerializer,
    BikeProfileSerializer,
    BikeServiceRecordSerializer,
    FuelRefillLogSerializer,
    TravelPlanSerializer,
    TripLogSerializer,
    TripPhotoSerializer,
    TripVideoSerializer,
)
from .services import bike_document_ai, bike_service_intelligence, build_profile_payload, catalog_coverage_summary, list_catalog_manufacturers, list_catalog_models, travel_advisor
from .services import build_document_payload, build_service_record_payload, merge_nested_payload, resolve_vehicle_identity
from .services.bike_service_intelligence import REMOVED_VEHICLE
from .services.payload_contracts import COST_HELD_FOR_REVIEW
from .services.travel import world


PROFILE_MANUAL_OVERRIDE_FIELDS = {
    "vehicle_type",
    "display_name",
    "make",
    "model_name",
    "variant",
    "vehicle_number",
    "bike_class",
    "engine_cc",
    "fuel_tank_capacity_l",
    "expected_mileage_kmpl",
    "service_interval_km",
    "service_interval_days",
    "optimal_cruising_speed_kmph",
    "tyre_front_spec",
    "tyre_rear_spec",
    "fuel_type",
    "usage_pattern",
    "estimated_market_value",
    "monthly_income_support",
}


PROFILE_SPEC_FIELDS = (
    "bike_class", "engine_cc", "fuel_tank_capacity_l", "expected_mileage_kmpl", "service_interval_km",
    "service_interval_days", "optimal_cruising_speed_kmph", "tyre_front_spec", "tyre_rear_spec", "fuel_type",
)


def _apply_profile_payload(profile, payload):
    for field, value in payload.items():
        if hasattr(profile, field):
            setattr(profile, field, value)
    profile.save()
    return profile


def _catalog_payload(profile):
    # The model field names the vehicle; the display name may be a nickname, so it is only a fallback.
    payload = build_profile_payload(profile.model_name or profile.display_name, profile.vehicle_number, profile.variant, profile.make)
    if not payload["catalog_key"]:
        by_display_name = build_profile_payload(profile.display_name, profile.vehicle_number, profile.variant, profile.make)
        if by_display_name["catalog_key"]:
            return by_display_name
    return payload


def _profile_manual_overrides(serializer):
    validated_data = getattr(serializer, "validated_data", {}) or {}
    return {
        field: validated_data[field]
        for field in PROFILE_MANUAL_OVERRIDE_FIELDS
        if field in validated_data
    }


def _resolve_bike_profile(user, profile_id):
    if not profile_id:
        return None
    return BikeProfile.objects.filter(user=user, pk=profile_id).first()


def _parse_optional_date(value):
    if not value:
        return None
    if isinstance(value, date_cls):
        return value
    try:
        return date_cls.fromisoformat(str(value))
    except ValueError:
        return None


class BikeModelCatalogView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        vehicle_type = str(request.query_params.get("vehicle_type", "") or "").strip().lower()
        make = (
            request.query_params.get("make")
            or request.query_params.get("brand")
            or request.query_params.get("manufacturer")
            or ""
        )
        return Response(
            {
                "results": list_catalog_models(vehicle_type=vehicle_type, make=make),
                "manufacturers": list_catalog_manufacturers(vehicle_type=vehicle_type),
                "selected_make": str(make or "").strip(),
                "coverage": catalog_coverage_summary(),
            }
        )


class BikeProfileListCreateView(ListCreateAPIView):
    serializer_class = BikeProfileSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return BikeProfile.objects.filter(user=self.request.user).order_by("-is_primary", "display_name", "-id")

    def perform_create(self, serializer):
        profile = serializer.save(user=self.request.user)
        manual_overrides = _profile_manual_overrides(serializer)
        payload = _catalog_payload(profile)
        payload["vehicle_type"] = profile.vehicle_type or payload.get("vehicle_type", "motorcycle")
        payload.update(manual_overrides)
        payload["is_primary"] = profile.is_primary or not BikeProfile.objects.filter(user=self.request.user).exclude(pk=profile.pk).exists()
        if payload["is_primary"]:
            BikeProfile.objects.filter(user=self.request.user).exclude(pk=profile.pk).update(is_primary=False)
        _apply_profile_payload(profile, payload)


class BikeProfileDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BikeProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BikeProfile.objects.filter(user=self.request.user)

    @transaction.atomic
    def perform_destroy(self, instance):
        # Other records keep the vehicle's name; a fault has none, so it says which vehicle it was about.
        for issue in instance.issue_reports.all():
            issue.tags = f"{REMOVED_VEHICLE}{instance.display_name}, {issue.tags}"[:200]
            issue.save(update_fields=["tags"])
        instance.delete()

    def perform_update(self, serializer):
        model_before = (serializer.instance.make, serializer.instance.model_name)
        specs_before = {field: getattr(serializer.instance, field) for field in PROFILE_SPEC_FIELDS}
        profile = serializer.save()
        if profile.is_primary:
            BikeProfile.objects.filter(user=self.request.user).exclude(pk=profile.pk).update(is_primary=False)
        # Only a different model re-reads the catalog; other edits keep earlier owner values.
        if (profile.make, profile.model_name) == model_before:
            return
        # The edit form sends every field; a specification sent back unchanged belongs to the old model, not the owner,
        # so it must not survive under the new model's catalog label.
        manual_overrides = {field: value for field, value in _profile_manual_overrides(serializer).items()
                            if field not in PROFILE_SPEC_FIELDS or value != specs_before[field]}
        # Catalog specifications cannot replace an owner's recorded financial values.
        # The saved profile includes explicit edits, including zero-value corrections.
        manual_overrides.update({
            field: getattr(profile, field)
            for field in ("display_name", "usage_pattern", "estimated_market_value", "monthly_income_support", "is_primary")
        })
        payload = _catalog_payload(profile)
        payload["vehicle_type"] = profile.vehicle_type or payload.get("vehicle_type", "motorcycle")
        payload.update(manual_overrides)
        _apply_profile_payload(profile, payload)


class BikeServiceRecordListCreateView(ListCreateAPIView):
    serializer_class = BikeServiceRecordSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return BikeServiceRecord.objects.filter(user=self.request.user).select_related("bike_profile").order_by("-service_date", "-id")

    def perform_create(self, serializer):
        bike_profile = serializer.validated_data.get("bike_profile")
        identity = resolve_vehicle_identity(
            bike_profile,
            bike_name=serializer.validated_data.get("bike_name", ""),
            vehicle_number=serializer.validated_data.get("vehicle_number", ""),
        )
        serializer.save(
            user=self.request.user,
            **identity,
        )


class BikeServiceRecordDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BikeServiceRecordSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BikeServiceRecord.objects.filter(user=self.request.user).select_related("bike_profile")

    def perform_update(self, serializer):
        instance = serializer.instance
        bike_profile = serializer.validated_data.get("bike_profile", instance.bike_profile)
        save_kwargs = resolve_vehicle_identity(
            bike_profile,
            bike_name=serializer.validated_data.get("bike_name", ""),
            vehicle_number=serializer.validated_data.get("vehicle_number", ""),
            existing_name=instance.bike_name,
            existing_number=instance.vehicle_number,
        )
        if "parsed_payload" in serializer.validated_data:
            save_kwargs["parsed_payload"] = merge_nested_payload(instance.parsed_payload, serializer.validated_data.get("parsed_payload"))
        if "cost" in serializer.validated_data:
            # The owner has stated the cost, so a later review must not post the read value over it.
            payload = save_kwargs.get("parsed_payload", instance.parsed_payload)
            save_kwargs["parsed_payload"] = {key: value for key, value in payload.items() if key != COST_HELD_FOR_REVIEW}
        serializer.save(**save_kwargs)


class FuelRefillLogListCreateView(ListCreateAPIView):
    serializer_class = FuelRefillLogSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return FuelRefillLog.objects.filter(user=self.request.user).select_related("bike_profile").order_by("-refill_date", "-id")

    def perform_create(self, serializer):
        bike_profile = serializer.validated_data.get("bike_profile")
        identity = resolve_vehicle_identity(
            bike_profile,
            bike_name=serializer.validated_data.get("bike_name", ""),
            vehicle_number=serializer.validated_data.get("vehicle_number", ""),
        )
        serializer.save(
            user=self.request.user,
            **identity,
        )


class FuelRefillLogDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = FuelRefillLogSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return FuelRefillLog.objects.filter(user=self.request.user).select_related("bike_profile")

    def perform_update(self, serializer):
        instance = serializer.instance
        bike_profile = serializer.validated_data.get("bike_profile", instance.bike_profile)
        identity = resolve_vehicle_identity(
            bike_profile,
            bike_name=serializer.validated_data.get("bike_name", ""),
            vehicle_number=serializer.validated_data.get("vehicle_number", ""),
            existing_name=instance.bike_name,
            existing_number=instance.vehicle_number,
        )
        serializer.save(**identity)


class BikeIssueReportListCreateView(ListCreateAPIView):
    serializer_class = BikeIssueReportSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return BikeIssueReport.objects.filter(user=self.request.user).select_related("bike_profile", "bike_service", "travel_plan").order_by("-reported_at", "-id")

    def perform_create(self, serializer):
        bike_profile = serializer.validated_data.get("bike_profile")
        bike_service = serializer.validated_data.get("bike_service")
        issue = serializer.save(
            user=self.request.user,
            bike_profile=bike_profile or getattr(bike_service, "bike_profile", None),
        )
        bike_service_intelligence.hydrate_issue(issue)


class BikeIssueReportDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BikeIssueReportSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BikeIssueReport.objects.filter(user=self.request.user).select_related("bike_profile", "bike_service", "travel_plan")

    def perform_update(self, serializer):
        issue = serializer.save()
        bike_service_intelligence.hydrate_issue(issue)


class BikeDocumentListCreateView(ListCreateAPIView):
    serializer_class = BikeDocumentSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return BikeDocument.objects.filter(user=self.request.user).select_related("bike_profile").order_by("expiry_date", "-id")

    def perform_create(self, serializer):
        bike_profile = serializer.validated_data.get("bike_profile")
        identity = resolve_vehicle_identity(
            bike_profile,
            bike_name=serializer.validated_data.get("bike_name", ""),
            vehicle_number=serializer.validated_data.get("vehicle_number", ""),
        )
        document = serializer.save(user=self.request.user, **identity)
        bike_service_intelligence.hydrate_document(document)


class BikeDocumentDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BikeDocumentSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self):
        return BikeDocument.objects.filter(user=self.request.user).select_related("bike_profile")

    def perform_update(self, serializer):
        instance = serializer.instance
        bike_profile = serializer.validated_data.get("bike_profile", instance.bike_profile)
        identity = resolve_vehicle_identity(
            bike_profile,
            bike_name=serializer.validated_data.get("bike_name", ""),
            vehicle_number=serializer.validated_data.get("vehicle_number", ""),
            existing_name=instance.bike_name,
            existing_number=instance.vehicle_number,
        )
        document = serializer.save(**identity)
        bike_service_intelligence.hydrate_document(document)

    def perform_destroy(self, instance):
        BikeServiceRecord.objects.filter(source_document=instance).delete()
        instance.delete()


class BikeDocumentUploadView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        bike_profile = _resolve_bike_profile(request.user, request.data.get("bike_profile_id") or request.data.get("vehicle_profile_id"))
        if bike_profile is None:
            return Response({"detail": "Select a vehicle profile before uploading a document."}, status=status.HTTP_400_BAD_REQUEST)

        upload = request.FILES.get("document_file")
        if upload is None:
            return Response({"detail": "Upload a document file."}, status=status.HTTP_400_BAD_REQUEST)

        override = request.data.get("document_type_override")
        if override and override not in dict(BikeDocument.DOCUMENT_TYPE_CHOICES):
            return Response({"detail": "Choose a supported document type."}, status=status.HTTP_400_BAD_REQUEST)

        parsed = bike_document_ai.parse(upload, upload.name, user=request.user)
        upload.seek(0)
        document_type = override or parsed.document_type
        relevance = bike_document_ai.verify_relevance(bike_profile, parsed, document_type)
        if not relevance["accepted"]:
            operational_logging_service.log(
                user=request.user,
                module="mobility",
                category="document",
                scope="vehicle_document",
                event_type="vehicle_document_rejected",
                severity="warning",
                file_name=upload.name,
                message="Vehicle document upload was rejected because it did not match the selected vehicle profile closely enough.",
                payload={"reasons": relevance["reasons"], "document_type": document_type},
            )
            return Response(
                {
                    "detail": "The uploaded file does not look related to the selected vehicle profile.",
                    "reasons": relevance["reasons"],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        amount = parsed.fields.get("amount") or 0
        document = BikeDocument.objects.create(
            user=request.user,
            bike_profile=bike_profile,
            bike_name=bike_profile.display_name,
            vehicle_number=parsed.fields.get("vehicle_number") or bike_profile.vehicle_number,
            document_type=document_type,
            issuer=parsed.fields.get("issuer", ""),
            document_number=parsed.fields.get("document_number", ""),
            issue_date=_parse_optional_date(parsed.fields.get("issue_date")),
            expiry_date=_parse_optional_date(parsed.fields.get("expiry_date")),
            premium_amount=amount if isinstance(amount, (int, float)) else 0,
            document_file=upload,
            document_title=parsed.title,
            parser_status=parsed.parser_status,
            parse_confidence=parsed.confidence,
            parser_notes=" ".join(filter(None, [parsed.parser_notes, *relevance["reasons"]])).strip(),
            source_text=parsed.source_text,
            extracted_payload=build_document_payload(parsed, relevance),
            notes=request.data.get("notes", ""),
        )
        bike_service_intelligence.hydrate_document(document)
        record_parser_learning(
            user=request.user,
            scope="vehicle_document",
            filename=upload.name,
            detected_type=document_type,
            text=parsed.source_text,
            field_names=list((document.extracted_payload or {}).keys()),
            parser_status=parsed.parser_status,
            confidence=parsed.confidence,
        )
        if document.parser_status != "parsed":
            operational_logging_service.log(
                user=request.user,
                module="mobility",
                category="document",
                scope="vehicle_document",
                event_type="vehicle_document_needs_review",
                severity="warning",
                document_id=document.id,
                file_name=upload.name,
                message="Vehicle document upload was saved, but Alfred still needs review before trusting the extracted fields.",
                payload={
                    "parse_confidence": document.parse_confidence,
                    "parser_notes": document.parser_notes,
                    "document_type": document.document_type,
                },
            )
        raw_file_retention = purge_uploaded_file_after_extraction(
            document,
            "document_file",
            reason="vehicle_document_extraction_complete",
        )
        payload = BikeDocumentSerializer(document, context={"request": request}).data
        payload["raw_file_retention"] = raw_file_retention
        return Response(payload, status=status.HTTP_201_CREATED)


class BikeConditionSnapshotListCreateView(ListCreateAPIView):
    serializer_class = BikeConditionSnapshotSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return BikeConditionSnapshot.objects.filter(user=self.request.user).select_related("bike_profile").order_by("-captured_at", "-id")

    def perform_create(self, serializer):
        bike_profile = serializer.validated_data.get("bike_profile")
        identity = resolve_vehicle_identity(
            bike_profile,
            bike_name=serializer.validated_data.get("bike_name", ""),
            vehicle_number=serializer.validated_data.get("vehicle_number", ""),
        )
        snapshot = serializer.save(
            user=self.request.user,
            **identity,
        )
        bike_service_intelligence.hydrate_condition(snapshot, self.request.user)


class BikeConditionSnapshotDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = BikeConditionSnapshotSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return BikeConditionSnapshot.objects.filter(user=self.request.user).select_related("bike_profile")

    def perform_update(self, serializer):
        instance = serializer.instance
        bike_profile = serializer.validated_data.get("bike_profile", instance.bike_profile)
        identity = resolve_vehicle_identity(
            bike_profile,
            bike_name=serializer.validated_data.get("bike_name", ""),
            vehicle_number=serializer.validated_data.get("vehicle_number", ""),
            existing_name=instance.bike_name,
            existing_number=instance.vehicle_number,
        )
        snapshot = serializer.save(**identity)
        bike_service_intelligence.hydrate_condition(snapshot, self.request.user)


class _ServiceImportConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "service_import_conflict"


def _service_import_receipt(upload, parsed, profile):
    upload.seek(0)
    digest = hashlib.sha256(upload.read()).hexdigest()
    upload.seek(0)
    fields = parsed.fields or {}
    identity = [fields.get("issuer"), fields.get("document_number") or fields.get("invoice_number"),
                fields.get("vehicle_number") or profile.vehicle_number, parsed.service_payload.get("service_date")]
    identity = ["".join(str(value or "").casefold().split()) for value in identity]
    identity[2] = "".join(char for char in identity[2] if char.isalnum())
    # shortcut: incomplete invoice identifiers support byte replays only; expand after reviewed layout evidence.
    return {"version": 1, "source_sha256": digest,
            "invoice_identity": hashlib.sha256(json.dumps(identity).encode()).hexdigest() if all(identity) else ""}


class BikeServiceImportView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        bike_profile = _resolve_bike_profile(request.user, request.data.get("bike_profile_id") or request.data.get("vehicle_profile_id"))
        if bike_profile is None:
            return Response({"detail": "Select a vehicle profile before importing a service bill."}, status=status.HTTP_400_BAD_REQUEST)

        upload = request.FILES.get("service_file")
        if upload is None:
            return Response({"detail": "Upload a service bill or work note."}, status=status.HTTP_400_BAD_REQUEST)

        parsed = bike_document_ai.parse(upload, upload.name, user=request.user)
        relevance = bike_document_ai.verify_relevance(bike_profile, parsed, "invoice")
        if not relevance["accepted"]:
            operational_logging_service.log(
                user=request.user,
                module="mobility",
                category="document",
                scope="vehicle_document",
                event_type="service_document_rejected",
                severity="warning",
                file_name=upload.name,
                message="Service bill upload was rejected because it did not match the selected vehicle profile closely enough.",
                payload={"reasons": relevance["reasons"]},
            )
            return Response(
                {
                    "detail": "The uploaded bill or work note does not look related to the selected vehicle profile.",
                    "reasons": relevance["reasons"],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        service_payload = parsed.service_payload
        if not service_payload:
            operational_logging_service.log(
                user=request.user,
                module="mobility",
                category="document",
                scope="vehicle_document",
                event_type="service_document_needs_review",
                severity="warning",
                file_name=upload.name,
                message="Service bill upload was read, but Alfred could not populate a structured service log from it yet.",
                payload={"parser_notes": parsed.parser_notes, "parse_confidence": parsed.confidence},
            )
            return Response(
                {"detail": "The file was read, but Alfred could not confidently extract service details. Try a clearer bill or add the log manually."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # An unsure reading stays in the review form; recorded spending changes when the owner accepts it.
        hold_cost = parsed.parser_status != "parsed"
        service_serializer = BikeServiceRecordSerializer(data={
            **service_payload, "bike_profile": bike_profile.pk, "bike_name": bike_profile.display_name,
            "vehicle_number": parsed.fields.get("vehicle_number") or bike_profile.vehicle_number,
            "service_date": service_payload.get("service_date") or timezone.localdate().isoformat(),
            "odometer_km": service_payload.get("odometer_km") or 0,
            "next_service_km": service_payload.get("next_service_km") or None,
            "next_service_date": service_payload.get("next_service_date") or None,
            "cost": 0 if hold_cost else service_payload.get("cost") or 0,
            "notes": request.data.get("notes", ""),
            "source_mode": "bill_import" if parsed.document_type == "invoice" else "work_note",
        }, context={"request": request})
        service_serializer.is_valid(raise_exception=True)
        receipt = _service_import_receipt(upload, parsed, bike_profile)
        try:
            return self._persist_import(request, bike_profile, upload, parsed, relevance, service_serializer, receipt)
        except OperationalError as error:
            if "locked" in str(error).lower() or "busy" in str(error).lower():
                raise _ServiceImportConflict("Another document operation is in progress. Retry this upload.") from error
            raise

    def _persist_import(self, request, bike_profile, upload, parsed, relevance, service_serializer, receipt):
        service_payload = parsed.service_payload
        document = None
        try:
            with transaction.atomic():
                # A no-op write serializes imports on SQLite as well as databases with row locks.
                claimed = BikeProfile.objects.filter(pk=bike_profile.pk, user=request.user, updated_at=bike_profile.updated_at).update(updated_at=F("updated_at"))
                if not claimed:
                    raise _ServiceImportConflict("The selected vehicle changed. Reload it before importing.")
                match = Q(extracted_payload__service_import_receipt__source_sha256=receipt["source_sha256"])
                if receipt["invoice_identity"]:
                    match |= Q(extracted_payload__service_import_receipt__invoice_identity=receipt["invoice_identity"])
                existing = BikeDocument.objects.filter(match, user=request.user, bike_profile=bike_profile).order_by("id").first()
                if existing is None and receipt["invoice_identity"]:
                    legacy = BikeDocument.objects.filter(user=request.user, bike_profile=bike_profile,
                        document_type="invoice", document_number=parsed.fields.get("document_number") or parsed.fields.get("invoice_number"),
                        issuer__iexact=parsed.fields.get("issuer"), issue_date=_parse_optional_date(service_payload.get("service_date")))
                    if legacy.exists():
                        raise _ServiceImportConflict("An invoice with these recorded identifiers already exists. Review its source before posting another log.")
                if existing is not None:
                    saved = (existing.extracted_payload or {}).get("service_import_receipt", {})
                    if saved.get("source_sha256") != receipt["source_sha256"]:
                        raise _ServiceImportConflict("This invoice identity is already stored with different source bytes. Review the existing document before posting another log.")
                    records = list(existing.imported_service_records.filter(user=request.user, bike_profile=bike_profile)[:2])
                    if len(records) != 1:
                        raise _ServiceImportConflict("The stored invoice needs review before another service log can be posted.")
                    return self._import_response(request, existing, records[0], (existing.extracted_payload or {}).get("raw_file_retention", {}), duplicate=True)
                upload.seek(0)
                document = BikeDocument.objects.create(
                    user=request.user,
                    bike_profile=bike_profile,
                    bike_name=bike_profile.display_name,
                    vehicle_number=parsed.fields.get("vehicle_number") or bike_profile.vehicle_number,
                    document_type="invoice",
                    issuer=parsed.fields.get("issuer", ""),
                    document_number=parsed.fields.get("document_number", ""),
                    issue_date=_parse_optional_date(service_payload.get("service_date")),
                    premium_amount=service_serializer.validated_data.get("cost", 0),
                    currency=service_serializer.validated_data.get("currency"),
                    document_file=upload,
                    document_title=parsed.title,
                    parser_status=parsed.parser_status,
                    parse_confidence=parsed.confidence,
                    parser_notes=" ".join(filter(None, [parsed.parser_notes, *relevance["reasons"]])).strip(),
                    source_text=parsed.source_text,
                    extracted_payload=merge_nested_payload(build_document_payload(parsed, relevance), {"service_import_receipt": receipt}),
                    notes=request.data.get("notes", ""),
                )
                bike_service_intelligence.hydrate_document(document)

                record_payload = build_service_record_payload(parsed, service_payload, document=document, document_payload=document.extracted_payload)
                if parsed.parser_status != "parsed":
                    record_payload[COST_HELD_FOR_REVIEW] = True
                service_record = service_serializer.save(
                    user=request.user, source_document=document, source_document_name=upload.name,
                    parsed_payload=record_payload,
                )
                record_parser_learning(
                    user=request.user,
                    scope="vehicle_document",
                    filename=upload.name,
                    detected_type="invoice",
                    text=parsed.source_text,
                    field_names=[*list((document.extracted_payload or {}).keys()), *list((service_record.parsed_payload or {}).keys())],
                    parser_status=parsed.parser_status,
                    confidence=parsed.confidence,
                )
                if document.parser_status != "parsed":
                    operational_logging_service.log(
                        user=request.user,
                        module="mobility",
                        category="document",
                        scope="vehicle_document",
                        event_type="service_document_review_import",
                        severity="warning",
                        document_id=document.id,
                        file_name=upload.name,
                        message="Service bill was imported, but parser confidence stayed below the trusted threshold.",
                        payload={"parse_confidence": document.parse_confidence, "parser_notes": document.parser_notes},
                    )
                raw_file_retention = purge_uploaded_file_after_extraction(
                    document,
                    "document_file",
                    reason="vehicle_service_document_extraction_complete",
                )
                return self._import_response(request, document, service_record, raw_file_retention, duplicate=False)
        except Exception:
            if document is not None and document.document_file:
                document.document_file.delete(save=False)
            raise

    def _import_response(self, request, document, service_record, retention, *, duplicate):
        return Response({
            "document": BikeDocumentSerializer(document, context={"request": request}).data,
            "service_record": BikeServiceRecordSerializer(service_record, context={"request": request}).data,
            "raw_file_retention": retention,
            "duplicate": duplicate,
            "cost_held_for_review": bool((service_record.parsed_payload or {}).get(COST_HELD_FOR_REVIEW)),
        }, status=status.HTTP_200_OK if duplicate else status.HTTP_201_CREATED)


class TravelPlanListCreateView(ListCreateAPIView):
    serializer_class = TravelPlanSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return TravelPlan.objects.filter(user=self.request.user).annotate(
            log_count=Count("logs", distinct=True),
            photo_count=Count("photos", distinct=True),
        ).select_related("vehicle_profile").order_by("start_date", "-id")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class TravelPlanDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = TravelPlanSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return TravelPlan.objects.filter(user=self.request.user).annotate(
            log_count=Count("logs", distinct=True),
            photo_count=Count("photos", distinct=True),
        ).select_related("vehicle_profile")


    @transaction.atomic
    def perform_update(self, serializer):
        from .services.travel_discovery import fact
        from .models import TravelPlanningSession
        from .services.travel.packing import planning_state_with_checklist
        session = TravelPlanningSession.objects.select_for_update().filter(plan_id=serializer.instance.pk, user=self.request.user).first()
        original = TravelPlan.objects.select_for_update().get(pk=serializer.instance.pk, user=self.request.user)
        serializer.instance = original
        core = ("destination", "start_date", "end_date", "budget", "transport_mode", "vehicle_profile")
        changes = {key for key in core if key in serializer.validated_data and getattr(original,key) != serializer.validated_data[key]}
        changed = bool(changes)
        timing_changed = any(key in serializer.validated_data and getattr(original,key) != serializer.validated_data[key]
                             for key in ("start_date", "end_date"))
        destination_changed = "destination" in serializer.validated_data and original.destination != serializer.validated_data["destination"]
        plan = serializer.save()
        from .services.travel.reminders import cancel_closed_trip
        cancel_closed_trip(plan)
        if session:
            session.refresh_from_db()
            if changed:
                if destination_changed:
                    session.state.pop("_itinerary_stops", None)
                for key, val in {"selected_destination":plan.destination, "available_start_date":str(plan.start_date) if plan.start_date else None,
                                 "available_end_date":str(plan.end_date) if plan.end_date else None, "trip_duration":plan.duration_days or None,
                                 "transport_mode":plan.transport_mode, "vehicle_profile":plan.vehicle_profile_id}.items():
                    if val is None:
                        session.state.pop(key,None)
                    else:
                        session.state[key] = fact(val,"plan_details",True)
                if "budget" in changes:  # the plan's budget is for the whole trip
                    session.state.update(budget=fact(money_float(plan.budget),"plan_details",True), budget_scope=fact("whole_trip","plan_details",True))
                if timing_changed:
                    from .services.travel.presentation import invalidate_trip_dates
                    from .services.travel_discovery import budget_for
                    from .services.travel.links import external_links
                    session.candidates = [invalidate_trip_dates(c) for c in session.candidates]
                    if session.state.get("_itinerary_stops"):
                        session.state["_itinerary_stops"] = fact([invalidate_trip_dates(s) for s in session.state["_itinerary_stops"]["value"]])
                    for candidate in session.candidates:
                        candidate["budget"] = budget_for(session.state, candidate)
                        candidate["external_links"] = external_links(session.state, candidate)
                session.revision += 1
                if session.itinerary and changes <= {"budget", "vehicle_profile"}:
                    from .services.travel.google_keep import saved_copy
                    from .services.travel_conversation import vehicle_state
                    from .services.travel_itinerary import revise_budget
                    vehicle_state(session)
                    session.itinerary = revise_budget(session.state, session.itinerary, vehicle_changed="vehicle_profile" in changes)
                    state, plan.itinerary = saved_copy(session)  # a saved trip never holds Google content
                else:
                    session.itinerary = {}
                    session.status = "destination_selected" if plan.destination else "discovery"
                    state, plan.itinerary = session.state, {}
                plan.planning_state = planning_state_with_checklist(state, plan)
                plan.save(update_fields=["itinerary","planning_state"])
            session.title = plan.title
            session.save()


class TripLogListCreateView(ListCreateAPIView):
    serializer_class = TripLogSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return TripLog.objects.filter(user=self.request.user).select_related("travel_plan", "travel_plan__vehicle_profile").order_by("-log_date", "-id")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class TripLogDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = TripLogSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return TripLog.objects.filter(user=self.request.user).select_related("travel_plan", "travel_plan__vehicle_profile")


class TripPhotoListCreateView(ListCreateAPIView):
    serializer_class = TripPhotoSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    pagination_class = OptionalPageNumberPagination

    def get_queryset(self):
        return TripPhoto.objects.filter(user=self.request.user).select_related("travel_plan", "travel_plan__vehicle_profile", "trip_log").order_by("-taken_at", "-id")

    def perform_create(self, serializer):
        photo = serializer.save(user=self.request.user)
        from .services.travel_media import enrich_photo
        enrich_photo(photo)


class TripVideoListCreateView(ListCreateAPIView):
    serializer_class = TripVideoSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    pagination_class = None

    def get_queryset(self):
        return TripVideo.objects.filter(user=self.request.user).select_related("travel_plan")

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class TripVideoDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = TripVideoSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self):
        return TripVideo.objects.filter(user=self.request.user).select_related("travel_plan")

    def perform_destroy(self, instance):
        name = instance.video.name
        with transaction.atomic():
            instance.delete()
            transaction.on_commit(lambda: remove_unreferenced_files({name}))


class TripPhotoDetailView(RetrieveUpdateDestroyAPIView):
    serializer_class = TripPhotoSerializer
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get_queryset(self):
        return TripPhoto.objects.filter(user=self.request.user).select_related("travel_plan", "travel_plan__vehicle_profile", "trip_log")

    def perform_update(self, serializer):
        photo = serializer.save()
        from .services.travel_media import learn_from_favorite
        learn_from_favorite(photo)


class TravelAdvisorPreviewView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        destination = (request.data.get("destination") or "").strip()
        start_date = request.data.get("start_date")
        end_date = request.data.get("end_date")
        budget = float(request.data.get("budget") or 0)
        transport_mode = request.data.get("transport_mode") or "ride"
        vehicle_profile = _resolve_bike_profile(request.user, request.data.get("vehicle_profile_id"))

        if not destination or not start_date or not end_date:
            from .services.travel_conversation import new_session, send_message
            from .planner_views import session_payload
            session = new_session(request.user)
            parts = [f"{start_date} to {end_date}" if start_date and end_date else "", f"Budget ₹{budget}" if budget else ""]
            text = ". ".join(p for p in parts if p) or "Help me plan a trip"
            return Response(session_payload(send_message(session.id, request.user, text)), status=status.HTTP_201_CREATED)

        try:
            parsed_start = date_cls.fromisoformat(start_date)
            parsed_end = date_cls.fromisoformat(end_date)
        except ValueError:
            return Response({"detail": "Use valid ISO dates for start and end date."}, status=status.HTTP_400_BAD_REQUEST)

        if parsed_end < parsed_start:
            return Response({"detail": "Trip end date cannot be earlier than the start date."}, status=status.HTTP_400_BAD_REQUEST)

        advice = travel_advisor.build_advice(request.user, destination, parsed_start, parsed_end, budget, transport_mode, vehicle_profile=vehicle_profile)
        return Response(advice)


class MobilityDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        revision = self._revision(request.user)
        payload = materialize_payload(
            namespace="mobility-dashboard",
            user_id=request.user.id,
            revision=revision,
            ttl_seconds=45,
            builder=lambda: _numeric_currency_payload(self._build_payload(request)),
        )
        # Display only: each plan budget in another currency gets an approximate figure in the viewer's currency.
        payload["travel_plans"], payload["display_currency"] = approximate(
            request, payload.get("travel_plans") or [], ("budget",), currency_key="budget_currency")
        return Response(payload)

    def _revision(self, user) -> str:
        profile_meta = BikeProfile.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
        plan_meta = TravelPlan.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
        log_meta = TripLog.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_date=Max("log_date"))
        photo_meta = TripPhoto.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_taken=Max("taken_at"))
        document_meta = BikeDocument.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
        condition_meta = BikeConditionSnapshot.objects.filter(user=user).aggregate(count=Count("id"), max_id=Max("id"), max_captured=Max("captured_at"))
        return "|".join(
            str(value or "")
            for value in [
                profile_meta["count"], profile_meta["max_id"], profile_meta["max_updated"],
                plan_meta["count"], plan_meta["max_id"], plan_meta["max_updated"],
                log_meta["count"], log_meta["max_id"], log_meta["max_date"],
                photo_meta["count"], photo_meta["max_id"], photo_meta["max_taken"],
                document_meta["count"], document_meta["max_id"], document_meta["max_updated"],
                condition_meta["count"], condition_meta["max_id"], condition_meta["max_captured"],
            ]
        )

    def _build_payload(self, request):
        bike_profiles = list(BikeProfile.objects.filter(user=request.user))
        travel_plans = list(
            TravelPlan.objects.filter(user=request.user)
            .annotate(log_count=Count("logs", distinct=True), photo_count=Count("photos", distinct=True))
            .select_related("vehicle_profile")
            .order_by("start_date", "-id")
        )
        trip_logs = list(TripLog.objects.filter(user=request.user).select_related("travel_plan", "travel_plan__vehicle_profile").order_by("-log_date", "-id"))
        trip_photos = list(
            TripPhoto.objects.filter(user=request.user)
            .select_related("travel_plan", "travel_plan__vehicle_profile", "trip_log")
            .order_by("-taken_at", "-id")
        )
        condition_snapshot = BikeConditionSnapshot.objects.filter(user=request.user).select_related("bike_profile").order_by("-captured_at", "-id").first()
        documents = list(BikeDocument.objects.filter(user=request.user).select_related("bike_profile").order_by("expiry_date", "-id"))
        current_documents = bike_service_intelligence.current_documents(documents)
        expiring_documents = [item for item in current_documents if item.verification_status in {"expiring_soon", "expired"}]

        active_trip_status = {"planned", "booked", "on_trip"}
        today = timezone.localdate()
        upcoming_plans = [plan for plan in travel_plans if plan.status in active_trip_status | {"confirmed"} and plan.end_date and plan.end_date >= today]
        completed_plans = [plan for plan in travel_plans if plan.status == "completed"]
        # FIN-15: rupee totals only; budgets and spend in other currencies are never added in.
        total_trip_budget = sum(rupee_amount(plan.budget or 0, plan.budget_currency) for plan in travel_plans)
        total_trip_spend = sum(rupee_amount(log.spend_amount or 0, log.currency) for log in trip_logs)
        total_trip_distance = sum(log.distance_km or 0 for log in trip_logs)
        visited = world.visited_regions(travel_plans, trip_logs)
        plan_payload = TravelPlanSerializer(travel_plans, many=True, context={"request": request}).data
        for row in plan_payload:
            row["place"] = world.match_text(row.get("destination"))
            logs = [log for log in trip_logs if log.travel_plan_id == row["id"]]
            # FIN-15: only spend in the plan's own currency is added to it; nothing is converted.
            row["logged_spend"] = sum(log.spend_amount or 0 for log in logs if (log.currency or "INR") == (row["budget_currency"] or "INR"))
            row["logged_distance_km"] = round(sum(log.distance_km or 0 for log in logs), 1)

        heatmap_points = []
        for log in trip_logs:
            if log.latitude is None or log.longitude is None:
                continue
            heatmap_points.append(
                {
                    "type": "log",
                    "title": log.title,
                    "location_name": log.location_name,
                    "latitude": log.latitude,
                    "longitude": log.longitude,
                    "date": log.log_date.isoformat(),
                    "intensity": max(log.distance_km or 0, log.spend_amount or 0, 1),
                }
            )
        for photo in trip_photos:
            if photo.latitude is None or photo.longitude is None:
                continue
            heatmap_points.append(
                {
                    "type": "photo",
                    "title": photo.caption or (photo.travel_plan.title if photo.travel_plan else "Unassigned trip photo"),
                    "location_name": photo.location_name,
                    "latitude": photo.latitude,
                    "longitude": photo.longitude,
                    "date": (photo.taken_at.isoformat() if photo.taken_at else ""),
                    "intensity": 1,
                    "photo_url": request.build_absolute_uri(photo.image.url) if photo.image else "",
                }
            )

        return {
            "summary": {
                "upcoming_trips": len(upcoming_plans),
                "completed_trips": len(completed_plans),
                "trip_logs": len(trip_logs),
                "photo_count": len(trip_photos),
                "total_trip_budget": round(total_trip_budget, 2),
                "total_trip_spend": round(total_trip_spend, 2),
                "total_trip_distance_km": round(total_trip_distance, 1),
                "mapped_points": len(heatmap_points),
                "countries_visited": visited["countries"],
                "states_visited": visited["states"],
                "expiring_documents": len(expiring_documents),
                "condition_score": condition_snapshot.overall_score if condition_snapshot else 0,
                "condition_status": condition_snapshot.get_overall_status_display() if condition_snapshot else "No data",
            },
            "condition_snapshot": BikeConditionSnapshotSerializer(condition_snapshot, context={"request": request}).data if condition_snapshot else None,
            "bike_profiles": BikeProfileSerializer(bike_profiles, many=True, context={"request": request}).data,
            "travel_plans": plan_payload,
            "trip_logs": TripLogSerializer(trip_logs[:12], many=True, context={"request": request}).data,
            "trip_photos": TripPhotoSerializer(trip_photos[:12], many=True, context={"request": request}).data,
            "heatmap_points": heatmap_points,
        }


class BikeServiceDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile_meta = BikeProfile.objects.filter(user=request.user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
        service_meta = BikeServiceRecord.objects.filter(user=request.user).aggregate(count=Count("id"), max_id=Max("id"), max_date=Max("service_date"))
        refill_meta = FuelRefillLog.objects.filter(user=request.user).aggregate(count=Count("id"), max_id=Max("id"), max_date=Max("refill_date"))
        issue_meta = BikeIssueReport.objects.filter(user=request.user).aggregate(count=Count("id"), max_id=Max("id"), max_reported=Max("reported_at"))
        plan_meta = TravelPlan.objects.filter(user=request.user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
        document_meta = BikeDocument.objects.filter(user=request.user).aggregate(count=Count("id"), max_id=Max("id"), max_updated=Max("updated_at"))
        condition_meta = BikeConditionSnapshot.objects.filter(user=request.user).aggregate(count=Count("id"), max_id=Max("id"), max_captured=Max("captured_at"))
        revision = "|".join(
            str(value or "")
            for value in [
                profile_meta["count"], profile_meta["max_id"], profile_meta["max_updated"],
                service_meta["count"], service_meta["max_id"], service_meta["max_date"],
                refill_meta["count"], refill_meta["max_id"], refill_meta["max_date"],
                issue_meta["count"], issue_meta["max_id"], issue_meta["max_reported"],
                plan_meta["count"], plan_meta["max_id"], plan_meta["max_updated"],
                document_meta["count"], document_meta["max_id"], document_meta["max_updated"],
                condition_meta["count"], condition_meta["max_id"], condition_meta["max_captured"],
            ]
        )
        payload = materialize_payload(
            namespace="bike-service-dashboard-view",
            user_id=request.user.id,
            revision=revision,
            ttl_seconds=45,
            builder=lambda: _numeric_currency_payload(self._build_payload(request)),
        )
        return Response({**payload, "current_date": timezone.localdate().isoformat()})

    def _build_payload(self, request):
        intelligence = bike_service_intelligence.build_dashboard(request.user)
        bike_profiles = BikeProfile.objects.filter(user=request.user)
        service_records = BikeServiceRecord.objects.filter(user=request.user).select_related("bike_profile").order_by("-service_date", "-id")[:18]
        refill_logs = FuelRefillLog.objects.filter(user=request.user).select_related("bike_profile").order_by("-refill_date", "-id")[:18]
        issue_reports = BikeIssueReport.objects.filter(user=request.user).select_related("bike_profile", "bike_service", "travel_plan").order_by("-reported_at", "-id")[:12]
        travel_plans = (TravelPlan.objects.filter(user=request.user).select_related("vehicle_profile")
                        .annotate(log_count=Count("logs", distinct=True), photo_count=Count("photos", distinct=True)).order_by("start_date", "-id")[:20])
        documents = BikeDocument.objects.filter(user=request.user).select_related("bike_profile").order_by("expiry_date", "-id")[:15]
        conditions = BikeConditionSnapshot.objects.filter(user=request.user).select_related("bike_profile").order_by("-captured_at", "-id")[:12]
        return {
            **intelligence,
            "bike_profiles": BikeProfileSerializer(bike_profiles, many=True, context={"request": request}).data,
            "bike_catalog": [],
            "bike_catalog_manufacturers": list_catalog_manufacturers(),
            "bike_catalog_summary": catalog_coverage_summary(),
            "bike_services": BikeServiceRecordSerializer(service_records, many=True, context={"request": request}).data,
            "bike_refills": FuelRefillLogSerializer(refill_logs, many=True, context={"request": request}).data,
            "bike_issues": BikeIssueReportSerializer(issue_reports, many=True, context={"request": request}).data,
            "bike_documents": BikeDocumentSerializer(documents, many=True, context={"request": request}).data,
            "bike_conditions": BikeConditionSnapshotSerializer(conditions, many=True, context={"request": request}).data,
            "travel_plans": TravelPlanSerializer(travel_plans, many=True, context={"request": request}).data,
        }


class TripToolsView(APIView):
    """Bookings, a recorded ride and imported places for one of the owner's trips (owner approval 2026-11-18)."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def _plan(self, request, pk):
        return TravelPlan.objects.filter(user=request.user, pk=pk).first()

    def _reply(self, payload, code=status.HTTP_200_OK):
        response = Response(payload, status=code)
        response["Cache-Control"] = "no-store, private"
        return response

    def get(self, request, pk):
        from .services.travel import trip_tools
        plan = self._plan(request, pk)
        if plan is None:
            return self._reply({"detail": "Trip not found."}, status.HTTP_404_NOT_FOUND)
        return self._reply(trip_tools.state(request.user, plan))

    def post(self, request, pk):
        from alfred_ai.services.upload_limits import UploadLimitExceeded, read_upload_bytes
        from .services.travel import trip_tools
        plan = self._plan(request, pk)
        if plan is None:
            return self._reply({"detail": "Trip not found."}, status.HTTP_404_NOT_FOUND)
        data, upload = request.data, request.FILES.get("file")
        operation, result = data.get("operation"), None
        try:
            raw = read_upload_bytes(upload) if upload else None
            if operation == "booking_add":
                trip_tools.add_booking(request.user, plan, data.get("booking"))
            elif operation == "booking_remove":
                trip_tools.remove_booking(request.user, plan, data.get("id"))
            elif operation == "booking_read":
                text = data.get("text") or ""
                if raw is not None:
                    from alfred_ai.services.document_extraction import extract_document_text
                    text = extract_document_text(raw, upload.name).text or ""
                result = trip_tools.read_confirmation(text)
            elif operation == "ride" and raw is not None:
                trip_tools.save_ride(request.user, plan, raw, upload.name)
            elif operation == "places" and raw is not None:
                result = trip_tools.import_places(request.user, plan, raw, upload.name)
            elif operation == "place_remove":
                trip_tools.remove_place(request.user, plan, data.get("id"))
            else:
                return self._reply({"detail": "Unknown trip tool, or the file is missing."}, status.HTTP_400_BAD_REQUEST)
        except UploadLimitExceeded:
            return self._reply({"detail": "That file is larger than the upload limit."}, status.HTTP_400_BAD_REQUEST)
        except ValueError as exc:
            return self._reply({"detail": str(exc)}, status.HTTP_400_BAD_REQUEST)
        return self._reply({"result": result, **trip_tools.state(request.user, plan)})


class TravelLookupView(APIView):
    """Public transport (Google) and public holidays (Nager.Date, else Google Calendar) lookups; nothing is stored (owner approvals 2026-11-18, 2026-11-19)."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request):
        from .services.travel import trip_tools
        data = request.data if isinstance(request.data, dict) else {}
        try:
            if data.get("operation") == "transit":
                result = trip_tools.transit(data.get("origin"), data.get("destination"), data.get("departure") or "")
            elif data.get("operation") == "holidays":
                result = trip_tools.holidays(data.get("country") or "", data.get("year"), request.user)
            else:
                return Response({"detail": "Unknown lookup."}, status=status.HTTP_400_BAD_REQUEST)
        except (ValueError, TypeError) as exc:
            return Response({"detail": str(exc) if isinstance(exc, ValueError) else "Check the year."}, status=status.HTTP_400_BAD_REQUEST)
        response = Response(result)
        response["Cache-Control"] = "no-store, private"
        return response
