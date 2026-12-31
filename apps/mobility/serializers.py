from datetime import timedelta
from decimal import Decimal
from collections.abc import Mapping
from math import isfinite

from django.utils import timezone
from rest_framework import serializers
from apps.expenses.money import NumericMoneySerializerField, money_float

from .models import BikeConditionSnapshot, BikeDocument, BikeIssueReport, BikeProfile, BikeServiceRecord, FuelRefillLog, TravelPlan, TripLog, TripPhoto, TripVideo
from .services.bike_service_intelligence import bike_service_intelligence


class BlankCurrencyIsNotRecorded:
    """FIN-15: a blank currency means not recorded, never a guessed INR."""
    CURRENCY_FIELDS = ("currency", "value_currency", "income_support_currency", "budget_currency")

    def to_internal_value(self, data):
        if isinstance(data, Mapping) and any(data.get(name) == "" for name in self.CURRENCY_FIELDS):
            data = data.copy() if hasattr(data, "copy") else dict(data)
            for name in self.CURRENCY_FIELDS:
                if data.get(name) == "":
                    data[name] = None
        return super().to_internal_value(data)


class BikeProfileSerializer(BlankCurrencyIsNotRecorded, serializers.ModelSerializer):
    estimated_market_value = NumericMoneySerializerField(required=False)
    monthly_income_support = NumericMoneySerializerField(required=False)
    verification_status_label = serializers.CharField(source="get_verification_status_display", read_only=True)
    vehicle_type_label = serializers.CharField(source="get_vehicle_type_display", read_only=True)
    usage_pattern_label = serializers.CharField(source="get_usage_pattern_display", read_only=True)

    class Meta:
        model = BikeProfile
        fields = (
            "id",
            "user",
            "vehicle_type",
            "vehicle_type_label",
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
            "usage_pattern_label",
            "estimated_market_value",
            "monthly_income_support",
            "value_currency",
            "income_support_currency",
            "catalog_key",
            "official_source_name",
            "official_source_url",
            "verification_status",
            "verification_status_label",
            "is_primary",
            "ai_notes",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "user",
            "vehicle_type_label",
            "usage_pattern_label",
            "catalog_key",
            "official_source_name",
            "official_source_url",
            "verification_status",
            "verification_status_label",
            "ai_notes",
            "created_at",
            "updated_at",
        )


class BikeServiceRecordSerializer(BlankCurrencyIsNotRecorded, serializers.ModelSerializer):
    cost = NumericMoneySerializerField(required=False)
    service_type_label = serializers.CharField(source="get_service_type_display", read_only=True)
    source_mode_label = serializers.CharField(source="get_source_mode_display", read_only=True)
    bike_profile_name = serializers.CharField(source="bike_profile.display_name", read_only=True)
    bike_profile = serializers.PrimaryKeyRelatedField(queryset=BikeProfile.objects.all(), allow_null=True, required=False)

    class Meta:
        model = BikeServiceRecord
        fields = (
            "id",
            "user",
            "bike_profile",
            "bike_profile_name",
            "bike_name",
            "vehicle_number",
            "service_date",
            "odometer_km",
            "service_type",
            "service_type_label",
            "cost",
            "currency",
            "service_center",
            "next_service_date",
            "next_service_km",
            "notes",
            "source_mode",
            "source_mode_label",
            "source_document_name",
            "extracted_work_summary",
            "parsed_payload",
            "created_at",
        )
        read_only_fields = ("user", "created_at")

    def validate(self, attrs):
        request = self.context.get("request")
        service_date = attrs.get("service_date", getattr(self.instance, "service_date", None))
        next_service_date = attrs.get("next_service_date", getattr(self.instance, "next_service_date", None))
        odometer_km = attrs.get("odometer_km", getattr(self.instance, "odometer_km", 0))
        next_service_km = attrs.get("next_service_km", getattr(self.instance, "next_service_km", None))
        bike_profile = attrs.get("bike_profile", getattr(self.instance, "bike_profile", None))

        if service_date and next_service_date and next_service_date < service_date:
            raise serializers.ValidationError({"next_service_date": "Next service date cannot be earlier than the service date."})
        if next_service_km is not None and odometer_km is not None and next_service_km < odometer_km:
            raise serializers.ValidationError({"next_service_km": "Next service km must be greater than or equal to the current odometer."})
        if request is not None and bike_profile and bike_profile.user_id != request.user.id:
            raise serializers.ValidationError({"bike_profile": "You can only use your own saved vehicle profiles."})

        return attrs


class FuelRefillLogSerializer(BlankCurrencyIsNotRecorded, serializers.ModelSerializer):
    total_cost = NumericMoneySerializerField(required=False)
    bike_profile_name = serializers.CharField(source="bike_profile.display_name", read_only=True)
    bike_profile = serializers.PrimaryKeyRelatedField(queryset=BikeProfile.objects.all(), allow_null=True, required=False)
    actual_mileage_kmpl = serializers.SerializerMethodField()
    fuel_price_per_liter = serializers.SerializerMethodField()

    class Meta:
        model = FuelRefillLog
        fields = (
            "id",
            "user",
            "bike_profile",
            "bike_profile_name",
            "bike_name",
            "vehicle_number",
            "refill_date",
            "odometer_km",
            "trip_meter_km",
            "fuel_liters",
            "total_cost",
            "currency",
            "fuel_price_per_liter",
            "is_full_tank",
            "station_name",
            "notes",
            "actual_mileage_kmpl",
            "created_at",
        )
        read_only_fields = ("user", "bike_profile_name", "fuel_price_per_liter", "actual_mileage_kmpl", "created_at")
        extra_kwargs = {
            "bike_name": {"required": False, "allow_blank": True},
            "vehicle_number": {"required": False, "allow_blank": True},
        }

    def get_actual_mileage_kmpl(self, obj):
        """None until a full tank with every distance since the last one: a top-up alone says nothing."""
        from .services.bike_service_intelligence import full_tanks, kmpl
        vehicle = dict(user_id=obj.user_id, bike_profile_id=obj.bike_profile_id) if obj.bike_profile_id else dict(
            user_id=obj.user_id, bike_profile_id=None, bike_name=obj.bike_name, vehicle_number=obj.vehicle_number)
        tanks = self.context.setdefault("full_tanks", {})
        key = tuple(vehicle.values())
        if key not in tanks:
            tanks[key] = full_tanks(FuelRefillLog.objects.filter(**vehicle).order_by("refill_date", "id"))
        return kmpl(tanks[key][obj.id]) if obj.id in tanks[key] else None

    def get_fuel_price_per_liter(self, obj):
        if not obj.fuel_liters:
            return 0
        return money_float(Decimal(str(obj.total_cost or 0)) / Decimal(str(obj.fuel_liters)))

    def validate(self, attrs):
        request = self.context.get("request")
        bike_profile = attrs.get("bike_profile", getattr(self.instance, "bike_profile", None))
        refill_date = attrs.get("refill_date", getattr(self.instance, "refill_date", None))
        odometer_km = attrs.get("odometer_km", getattr(self.instance, "odometer_km", None))
        trip_meter_km = attrs.get("trip_meter_km", getattr(self.instance, "trip_meter_km", 0))
        fuel_liters = attrs.get("fuel_liters", getattr(self.instance, "fuel_liters", 0))

        for field, value in (("trip_meter_km", trip_meter_km), ("fuel_liters", fuel_liters)):
            if value is None or not isfinite(value):
                raise serializers.ValidationError({field: "Measurement must be finite."})

        if request is not None and bike_profile and bike_profile.user_id != request.user.id:
            raise serializers.ValidationError({"bike_profile": "You can only use your own saved vehicle profiles."})
        if refill_date and refill_date > timezone.localdate():
            raise serializers.ValidationError({"refill_date": "Refill date cannot be in the future."})
        if odometer_km is not None and odometer_km < 0:
            raise serializers.ValidationError({"odometer_km": "Odometer cannot be negative."})
        if trip_meter_km is not None and trip_meter_km < 0:
            raise serializers.ValidationError({"trip_meter_km": "Trip value cannot be negative."})
        if fuel_liters is None or fuel_liters <= 0:
            raise serializers.ValidationError({"fuel_liters": "Fuel liters must be greater than zero."})
        total_cost = attrs.get("total_cost", getattr(self.instance, "total_cost", 0))
        if not isfinite(trip_meter_km / fuel_liters) or not isfinite(float(Decimal(str(total_cost)) / Decimal(str(fuel_liters)))):
            raise serializers.ValidationError({"fuel_liters": "The entered measurements produce a result outside the supported numeric range."})
        return attrs

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            return super().to_internal_value(data)
        normalized = data.copy()
        for field in ("trip_meter_km", "fuel_liters"):
            if isinstance(normalized.get(field), bool):
                raise serializers.ValidationError({field: "Measurement must be numeric, not a boolean."})
        for field in ("bike_profile", "odometer_km", "trip_meter_km", "fuel_liters", "total_cost", "station_name", "notes"):
            if normalized.get(field) == "":
                normalized[field] = None if field == "odometer_km" else (0 if field in {"trip_meter_km", "fuel_liters", "total_cost"} else "")
        return super().to_internal_value(normalized)


class TravelPlanSerializer(BlankCurrencyIsNotRecorded, serializers.ModelSerializer):
    budget = NumericMoneySerializerField(required=False)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    transport_mode_label = serializers.CharField(source="get_transport_mode_display", read_only=True)
    duration_days = serializers.IntegerField(read_only=True)
    log_count = serializers.SerializerMethodField()
    photo_count = serializers.SerializerMethodField()
    vehicle_profile_name = serializers.CharField(source="vehicle_profile.display_name", read_only=True)
    vehicle_profile = serializers.PrimaryKeyRelatedField(queryset=BikeProfile.objects.all(), allow_null=True, required=False)

    class Meta:
        model = TravelPlan
        fields = (
            "id",
            "user",
            "vehicle_profile",
            "vehicle_profile_name",
            "title",
            "destination",
            "start_date",
            "end_date",
            "budget",
            "budget_currency",
            "transport_mode",
            "transport_mode_label",
            "status",
            "status_label",
            "stay_details",
            "notes",
            "duration_days",
            "planning_state",
            "itinerary",
            "log_count",
            "photo_count",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("user", "duration_days", "planning_state", "itinerary", "log_count", "photo_count", "created_at", "updated_at")

    def validate(self, attrs):
        request = self.context.get("request")
        start_date = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end_date = attrs.get("end_date", getattr(self.instance, "end_date", None))
        plan_status = attrs.get("status", getattr(self.instance, "status", "planned"))
        if plan_status not in {"draft", "researching", "suggestions_ready", "cancelled"}:
            missing = {field: "Required for a planned trip." for field in ("destination", "start_date", "end_date")
                       if not attrs.get(field, getattr(self.instance, field, None))}
            if missing:
                raise serializers.ValidationError(missing)
        if attrs.get("budget", 0) < 0:
            raise serializers.ValidationError({"budget": "Budget cannot be negative."})
        vehicle_profile = attrs.get("vehicle_profile", getattr(self.instance, "vehicle_profile", None))
        if start_date and end_date and end_date < start_date:
            raise serializers.ValidationError("Trip end date cannot be earlier than the start date.")
        if request is not None and vehicle_profile and vehicle_profile.user_id != request.user.id:
            raise serializers.ValidationError({"vehicle_profile": "You can only link your own vehicle profile."})
        return attrs

    def get_log_count(self, obj):
        return obj.log_count if hasattr(obj, "log_count") else obj.logs.count()

    def get_photo_count(self, obj):
        return obj.photo_count if hasattr(obj, "photo_count") else obj.photos.count()


class TripLogSerializer(BlankCurrencyIsNotRecorded, serializers.ModelSerializer):
    spend_amount = NumericMoneySerializerField(required=False)
    travel_plan_title = serializers.CharField(source="travel_plan.title", read_only=True)

    class Meta:
        model = TripLog
        fields = (
            "id",
            "user",
            "travel_plan",
            "travel_plan_title",
            "log_date",
            "title",
            "location_name",
            "notes",
            "latitude",
            "longitude",
            "distance_km",
            "spend_amount",
            "currency",
            "mood",
            "created_at",
        )
        read_only_fields = ("user", "travel_plan_title", "created_at")

    def validate(self, attrs):
        request = self.context.get("request")
        travel_plan = attrs.get("travel_plan", getattr(self.instance, "travel_plan", None))
        latitude = attrs.get("latitude", getattr(self.instance, "latitude", None))
        longitude = attrs.get("longitude", getattr(self.instance, "longitude", None))

        if request is not None and travel_plan and travel_plan.user_id != request.user.id:
            raise serializers.ValidationError({"travel_plan": "You can only log trips for your own travel plans."})
        if (latitude is None) != (longitude is None):
            raise serializers.ValidationError("Provide both latitude and longitude together.")

        return attrs


class TripVideoSerializer(serializers.ModelSerializer):
    """TRAVEL-20: owner-only trip video. The file is checked by its header, not just its name."""

    travel_plan_title = serializers.CharField(source="travel_plan.title", read_only=True, default="Unassigned")
    video_url = serializers.SerializerMethodField()

    class Meta:
        model = TripVideo
        fields = ("id", "travel_plan", "travel_plan_title", "video", "video_url", "caption", "created_at")
        read_only_fields = ("travel_plan_title", "video_url", "created_at")
        extra_kwargs = {"video": {"write_only": True}}

    def get_video_url(self, obj):
        return obj.video.url if obj.video else ""

    def validate_video(self, value):
        extension = value.name.lower().rsplit(".", 1)[-1]
        head = value.read(16)
        value.seek(0)
        if not ((extension in {"mp4", "m4v", "mov"} and head[4:8] == b"ftyp")
                or (extension == "webm" and head.startswith(bytes.fromhex("1a45dfa3")))):  # WebM EBML header
            raise serializers.ValidationError("Upload an MP4, MOV or WebM video.")
        return value

    def validate(self, attrs):
        request = self.context.get("request")
        if self.instance is not None and "video" in attrs:
            raise serializers.ValidationError({"video": "Upload a new video instead of replacing this one."})
        plan = attrs.get("travel_plan")
        if request is not None and plan and plan.user_id != request.user.id:
            raise serializers.ValidationError({"travel_plan": "You can only add videos to your own travel plans."})
        return attrs


class TripPhotoSerializer(serializers.ModelSerializer):
    image = serializers.ImageField()
    travel_plan_title = serializers.CharField(source="travel_plan.title", read_only=True, default="Unassigned")
    trip_log_title = serializers.CharField(source="trip_log.title", read_only=True)
    photo_url = serializers.SerializerMethodField()

    class Meta:
        model = TripPhoto
        fields = (
            "id",
            "user",
            "travel_plan",
            "travel_plan_title",
            "trip_log",
            "trip_log_title",
            "image",
            "photo_url",
            "caption",
            "is_favorite",
            "preference_tags",
            "location_name",
            "latitude",
            "longitude",
            "taken_at",
            "created_at",
        )
        read_only_fields = ("user", "travel_plan_title", "trip_log_title", "photo_url", "created_at")

    def get_photo_url(self, obj):
        request = self.context.get("request")
        if not obj.image:
            return ""
        if request is not None:
            return request.build_absolute_uri(obj.image.url)
        return obj.image.url

    def validate_preference_tags(self, value):
        from .services.travel_conversation import STYLE_WORDS
        if not isinstance(value, list) or len(value) > 10 or any(v not in STYLE_WORDS for v in value):
            raise serializers.ValidationError("Use up to ten known travel preference tags.")
        return list(dict.fromkeys(value))

    def validate(self, attrs):
        request = self.context.get("request")
        travel_plan = attrs.get("travel_plan", getattr(self.instance, "travel_plan", None))
        trip_log = attrs.get("trip_log", getattr(self.instance, "trip_log", None))
        latitude = attrs.get("latitude", getattr(self.instance, "latitude", None))
        longitude = attrs.get("longitude", getattr(self.instance, "longitude", None))

        if request is not None and travel_plan and travel_plan.user_id != request.user.id:
            raise serializers.ValidationError({"travel_plan": "You can only upload photos to your own travel plans."})
        if request is not None and trip_log and trip_log.user_id != request.user.id:
            raise serializers.ValidationError({"trip_log": "You can only attach photos to your own trip logs."})
        if trip_log and travel_plan and trip_log.travel_plan_id != travel_plan.id:
            raise serializers.ValidationError({"trip_log": "Selected trip log does not belong to the chosen travel plan."})
        if trip_log and not travel_plan:
            attrs["travel_plan"] = trip_log.travel_plan
        if (latitude is None) != (longitude is None):
            raise serializers.ValidationError("Provide both latitude and longitude together.")

        if latitude is not None and (not isfinite(latitude) or not isfinite(longitude)
                                     or not -90 <= latitude <= 90 or not -180 <= longitude <= 180):
            raise serializers.ValidationError("Provide finite latitude (-90 to 90) and longitude (-180 to 180).")

        return attrs


class BikeIssueReportSerializer(BlankCurrencyIsNotRecorded, serializers.ModelSerializer):
    projected_cost = NumericMoneySerializerField(read_only=True)
    system_label = serializers.CharField(source="get_system_display", read_only=True)
    severity_label = serializers.CharField(source="get_severity_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    bike_service_title = serializers.CharField(source="bike_service.bike_name", read_only=True)
    bike_profile_name = serializers.CharField(source="bike_profile.display_name", read_only=True)
    travel_plan_title = serializers.CharField(source="travel_plan.title", read_only=True)
    bike_profile = serializers.PrimaryKeyRelatedField(queryset=BikeProfile.objects.all(), allow_null=True, required=False)
    bike_service = serializers.PrimaryKeyRelatedField(queryset=BikeServiceRecord.objects.all(), allow_null=True, required=False)
    travel_plan = serializers.PrimaryKeyRelatedField(queryset=TravelPlan.objects.all(), allow_null=True, required=False)
    odometer_km = serializers.IntegerField(allow_null=True, required=False)
    next_action_at = serializers.DateTimeField(allow_null=True, required=False)
    actual_cost = NumericMoneySerializerField(allow_null=True, required=False)

    class Meta:
        model = BikeIssueReport
        fields = (
            "id",
            "user",
            "bike_profile",
            "bike_profile_name",
            "bike_service",
            "bike_service_title",
            "travel_plan",
            "travel_plan_title",
            "reported_at",
            "next_action_at",
            "title",
            "system",
            "system_label",
            "severity",
            "severity_label",
            "status",
            "status_label",
            "odometer_km",
            "symptom",
            "observation",
            "probable_cause",
            "suggested_action",
            "service_center_note",
            "projected_cost",
            "actual_cost",
            "currency",
            "tags",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "user",
            "bike_service_title",
            "travel_plan_title",
            "system_label",
            "severity_label",
            "status_label",
            "probable_cause",
            "suggested_action",
            "service_center_note",
            "projected_cost",
            "tags",
            "created_at",
            "updated_at",
        )

    def validate(self, attrs):
        request = self.context.get("request")
        bike_service = attrs.get("bike_service", getattr(self.instance, "bike_service", None))
        bike_profile = attrs.get("bike_profile", getattr(self.instance, "bike_profile", None))
        travel_plan = attrs.get("travel_plan", getattr(self.instance, "travel_plan", None))
        reported_at = attrs.get("reported_at", getattr(self.instance, "reported_at", None))
        next_action_at = attrs.get("next_action_at", getattr(self.instance, "next_action_at", None))

        if request is not None and bike_profile and bike_profile.user_id != request.user.id:
            raise serializers.ValidationError({"bike_profile": "You can only attach issues to your own vehicle profiles."})
        if request is not None and bike_service and bike_service.user_id != request.user.id:
            raise serializers.ValidationError({"bike_service": "You can only attach issues to your own bike service records."})
        if request is not None and travel_plan and travel_plan.user_id != request.user.id:
            raise serializers.ValidationError({"travel_plan": "You can only link issues to your own travel plans."})
        if reported_at and next_action_at and next_action_at < reported_at:
            raise serializers.ValidationError({"next_action_at": "Next action cannot be earlier than the reported time."})

        return attrs

    def to_internal_value(self, data):
        normalized = data.copy()
        for field in ("bike_service", "travel_plan", "odometer_km", "next_action_at", "actual_cost"):
            if normalized.get(field) == "":
                normalized[field] = None
        return super().to_internal_value(normalized)


class BikeDocumentSerializer(BlankCurrencyIsNotRecorded, serializers.ModelSerializer):
    premium_amount = NumericMoneySerializerField(required=False)
    document_type_label = serializers.CharField(source="get_document_type_display", read_only=True)
    verification_status_label = serializers.CharField(source="get_verification_status_display", read_only=True)
    parser_status_label = serializers.CharField(source="get_parser_status_display", read_only=True)
    document_url = serializers.SerializerMethodField()
    bike_profile_name = serializers.CharField(source="bike_profile.display_name", read_only=True)
    bike_profile = serializers.PrimaryKeyRelatedField(queryset=BikeProfile.objects.all(), allow_null=True, required=False)

    class Meta:
        model = BikeDocument
        fields = (
            "id",
            "user",
            "bike_profile",
            "bike_profile_name",
            "bike_name",
            "vehicle_number",
            "document_type",
            "document_type_label",
            "issuer",
            "document_number",
            "issue_date",
            "expiry_date",
            "premium_amount",
            "currency",
            "verification_status",
            "verification_status_label",
            "verification_notes",
            "document_file",
            "document_url",
            "document_title",
            "parser_status",
            "parser_status_label",
            "parse_confidence",
            "parser_notes",
            "extracted_payload",
            "notes",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "user",
            "document_type_label",
            "verification_status",
            "verification_status_label",
            "verification_notes",
            "document_url",
            "document_title",
            "parser_status",
            "parser_status_label",
            "parse_confidence",
            "parser_notes",
            "extracted_payload",
            "created_at",
            "updated_at",
        )

    def to_representation(self, instance):
        bike_service_intelligence.date_document(instance, timezone.localdate())  # every list shows today's status
        return super().to_representation(instance)

    def get_document_url(self, obj):
        request = self.context.get("request")
        if not obj.document_file:
            return ""
        if request is not None:
            return request.build_absolute_uri(obj.document_file.url)
        return obj.document_file.url

    def validate(self, attrs):
        receipt = (getattr(self.instance, "extracted_payload", None) or {}).get("service_import_receipt")
        if receipt and ("document_file" in attrs or ("bike_profile" in attrs and attrs["bike_profile"] != self.instance.bike_profile)):
            raise serializers.ValidationError("Imported invoice source and vehicle links cannot be replaced. Upload a separate document or use document review corrections.")
        request = self.context.get("request")
        issue_date = attrs.get("issue_date", getattr(self.instance, "issue_date", None))
        expiry_date = attrs.get("expiry_date", getattr(self.instance, "expiry_date", None))
        bike_profile = attrs.get("bike_profile", getattr(self.instance, "bike_profile", None))
        if issue_date and expiry_date and expiry_date < issue_date:
            raise serializers.ValidationError({"expiry_date": "Expiry date cannot be earlier than issue date."})
        if self.instance is None and not attrs.get("document_file"):
            raise serializers.ValidationError({"document_file": "Upload a document file so Alfred can parse it."})
        if request is not None and bike_profile and bike_profile.user_id != request.user.id:
            raise serializers.ValidationError({"bike_profile": "You can only attach documents to your own vehicle profiles."})
        return attrs

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            return super().to_internal_value(data)
        normalized = dict(data.items())
        for field in ("issue_date", "expiry_date", "document_number", "issuer", "vehicle_number", "notes"):
            if normalized.get(field) == "":
                normalized[field] = None if field in {"issue_date", "expiry_date"} else ""
        if normalized.get("premium_amount") == "":
            normalized["premium_amount"] = 0
        return super().to_internal_value(normalized)


class BikeConditionSnapshotSerializer(serializers.ModelSerializer):
    overall_status_label = serializers.CharField(source="get_overall_status_display", read_only=True)
    engine_status_label = serializers.CharField(source="get_engine_status_display", read_only=True)
    brake_status_label = serializers.CharField(source="get_brake_status_display", read_only=True)
    tyre_status_label = serializers.CharField(source="get_tyre_status_display", read_only=True)
    battery_status_label = serializers.CharField(source="get_battery_status_display", read_only=True)
    body_status_label = serializers.CharField(source="get_body_status_display", read_only=True)
    bike_profile_name = serializers.CharField(source="bike_profile.display_name", read_only=True)
    bike_profile = serializers.PrimaryKeyRelatedField(queryset=BikeProfile.objects.all(), allow_null=True, required=False)

    class Meta:
        model = BikeConditionSnapshot
        fields = (
            "id",
            "user",
            "bike_profile",
            "bike_profile_name",
            "bike_name",
            "vehicle_number",
            "captured_at",
            "odometer_km",
            "overall_status",
            "overall_status_label",
            "overall_score",
            "engine_status",
            "engine_status_label",
            "brake_status",
            "brake_status_label",
            "tyre_status",
            "tyre_status_label",
            "battery_status",
            "battery_status_label",
            "body_status",
            "body_status_label",
            "observed_symptoms",
            "ai_assessment",
            "notes",
            "created_at",
        )
        read_only_fields = (
            "user",
            "overall_status_label",
            "engine_status_label",
            "brake_status_label",
            "tyre_status_label",
            "battery_status_label",
            "body_status_label",
            "overall_score",
            "ai_assessment",
            "created_at",
        )

    def validate(self, attrs):
        request = self.context.get("request")
        captured_at = attrs.get("captured_at", getattr(self.instance, "captured_at", None))
        bike_profile = attrs.get("bike_profile", getattr(self.instance, "bike_profile", None))
        if captured_at and captured_at > (timezone.now() + timedelta(minutes=5)):
            raise serializers.ValidationError({"captured_at": "Condition snapshot time cannot be more than 5 minutes in the future."})
        if request is not None and bike_profile and bike_profile.user_id != request.user.id:
            raise serializers.ValidationError({"bike_profile": "You can only attach condition logs to your own vehicle profiles."})
        return attrs

    def to_internal_value(self, data):
        normalized = data.copy()
        for field in ("captured_at", "odometer_km"):
            if normalized.get(field) == "":
                normalized[field] = None
        return super().to_internal_value(normalized)
