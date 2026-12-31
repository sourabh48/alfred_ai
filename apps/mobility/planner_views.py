from copy import deepcopy

from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated, IsAdminUser
from rest_framework.throttling import UserRateThrottle
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import BikeProfile, TravelFeedback, TravelPlan, TravelPlanningSession, TripPhoto
from .serializers import TravelPlanSerializer
from .services.travel_conversation import STYLE_WORDS, new_session, fill_plan, save_plan, say, send_message
from apps.expenses.money import money_float
from .services.travel_discovery import budget_for, fact, learn, profile_for, value
from .services.travel_research import STAGES, TERMINAL, evidence_payload, queue_research, reload_google
from .services.travel.presentation import age_saved_facts
from .services.travel.restrictions import KIND, record_restriction, restriction_context
from .services.travel.links import booking_sites
from .services.travel.mapping import map_configuration, map_features
from .services.travel.cache import budget_status, query, usage_summary
from .services.travel.google_keep import show_kept
from .services.travel.discovery import remember, place_key
from .services.travel.intent import PROFILE_KEYS, validate_preference
from .services.travel_itinerary import build_itinerary, build_multi_stop_itinerary, compare_stop_orders
from .services.travel.editor import apply_edit, editor_payload
from .services.travel.documents import document_links, update_documents
from .services.travel.packing import packing_payload, update_packing
from .services.travel.reminders import reminder_payload, update_reminders, cancel_closed_trip
from .services.travel.pdf_export import itinerary_pdf
from .services.travel.gpx_export import itinerary_gpx
from .services.travel.ics_export import calendar_choices, itinerary_ics
from .services.travel.affordability import FIELDS
from .services.travel.affordability_ui import affordability_dashboard, affordability_scenario, trip_context
from .services.travel.savings import calculate_savings, savings_source
from django.utils.crypto import constant_time_compare


class PlannerWriteThrottle(UserRateThrottle):
    scope = "travel_planner"
    rate = "60/min"

    def allow_request(self, request, view):
        return True if request.method == "GET" else super().allow_request(request, view)


def gallery_places(session):
    selected = value(session.state, "_itinerary_stops", [])
    names = {p["name"] for p in selected} or {value(session.state, "selected_destination")}
    places = {}
    for place in [*selected, *session.candidates, *value(session.state, "_destination_pool", [])]:
        places.setdefault(place_key(place), place)
    return [(key, place, place["name"] in names) for key, place in list(places.items())[:20]]


@transaction.atomic
def session_payload(session):
    # Keep the session and worker status in one snapshot; terminal status stops UI polling.
    session = TravelPlanningSession.objects.select_for_update().get(pk=session.pk)
    run = session.research_runs.first()
    outdated = bool(run and any(value(run.request, key) != value(session.state, key)
                    for key in ("available_start_date", "available_end_date", "trip_duration")))
    candidates = deepcopy(session.candidates)
    now = timezone.now().isoformat()
    for candidate in candidates:
        for source in candidate.get("sources", []):
            if source.get("valid_until") and source["valid_until"] <= now:
                source["freshness"] = "CACHED"
                source["confidence"] = "UNKNOWN"
                if source["data_type"] == "weather":
                    candidate["weather"] = {"summary":"This forecast is stale. Recheck this trip for current information.","confidence":"UNKNOWN"}
                    candidate["factors"]["Weather"] = "Stale · recheck"
    itinerary, editor = editor_payload(session)
    if itinerary:
        show_kept(itinerary, session.state)
        for source in itinerary.get("sources", []):
            if source.get("valid_until") and source["valid_until"] <= now:
                source["freshness"] = "CACHED"
                source["confidence"] = "UNKNOWN"
                if source["data_type"] == "weather":
                    itinerary["weather"] = {"summary":"This forecast is stale. Recheck Trip before relying on it.","confidence":"UNKNOWN"}
    offset = value(session.state, "_destination_offset", 0)
    pool_count = len(value(session.state, "_destination_pool", []))
    payload = age_saved_facts({"id": session.id, "title": session.title,
            "state": {key: val for key, val in session.state.items() if not key.startswith(("_destination_", "_itinerary_"))}, "status": session.status,
            "itinerary_stops": [s["name"] for s in value(session.state, "_itinerary_stops", [])],
            "destination_pool": {"total": pool_count, "offset": offset,
                "has_previous": offset > 0 and (not value(session.state, "selected_destination") or bool(value(session.state, "_itinerary_stops"))),
                "has_more": offset+3 < pool_count and (not value(session.state, "selected_destination") or bool(value(session.state, "_itinerary_stops")))},
            "map_config":map_configuration(), "booking_sites":booking_sites(), "can_view_provider_usage":session.user.is_staff,
            "revision": session.revision, "plan_id": session.plan_id, "candidates": candidates, "itinerary": itinerary,
            "gallery_places": [{"key": key, "name": place["name"], "selected": selected}
                               for key, place, selected in gallery_places(session)],
            "itinerary_editor": editor, "trip_documents": document_links(session), "packing_checklist": packing_payload(session), "travel_reminders": reminder_payload(session),
            "messages": list(session.messages.values("id", "role", "text", "chips", "created_at")),
            "research": ({"id": run.id, "status": run.status, "outdated": outdated,
                          "stage": "Recheck needed" if outdated else STAGES.get(run.status, run.status),
                          "deep": run.deep,
                          "summary": "Trip dates changed. Previous research applies to the earlier window; recheck weather and offers." if outdated else run.summary,
                          "error": "" if outdated else run.error, "changes": [] if outdated else run.changes,
                          "sources_checked": 0 if outdated else run.sources_checked, "candidate_count": run.candidate_count,
                          "created_at": run.created_at, "completed_at": None if outdated else run.completed_at,
                          "evidence": [] if outdated else [evidence_payload(e) for e in run.evidence.all()]} if run else None)})
    return restriction_context(session, payload)


class PrivateTravelSessionAPI(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [PlannerWriteThrottle]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store, private"
        return response


class TravelPhotoThrottle(UserRateThrottle):
    scope = "travel_photos"
    rate = "12/min"


class TravelPlacePhotoView(PrivateTravelSessionAPI):
    throttle_classes = [TravelPhotoThrottle]

    def get(self, request, pk):
        from .services.travel.providers.photos import GooglePlacePhoto
        session = get_object_or_404(TravelPlanningSession, pk=pk, user=request.user)
        place = next((place for key, place, _ in gallery_places(session) if key == request.query_params.get("place")), None)
        if place is None and request.query_params.get("name"):
            # Weekend ideas come from the offline guide, so only its known places (with their map point) are looked up.
            from .services.travel_catalog import lookup
            guide = lookup(request.query_params["name"])
            place = guide and {"name": guide["name"], "lat": guide["lat"], "lon": guide["lon"]}
        if place is None and request.query_params.get("hotel"):
            # A stay from this trip's own hotel results; only its Google place id is looked up.
            stays = [o for c in [*session.candidates, session.itinerary or {}] for o in ((c.get("hotels_result") or {}).get("payload") or {}).get("options", [])]
            place = next(({"id": o["place_id"], "name": o["name"]} for o in stays
                          if str(o.get("place_id", "")).startswith("google:") and o["place_id"] == request.query_params["hotel"]), None)
        if place is None:
            raise ValidationError("Choose a place from this trip before viewing its photos.")
        index = request.query_params.get("index", "0")
        if index not in {str(i) for i in range(6)}:
            raise ValidationError("Choose a photo from this gallery.")
        identity = str(place.get("id") or "")
        google_id = identity.removeprefix("google:") if identity.startswith("google:") or place.get("geocoding_result", {}).get("provider") == "google_places" else ""
        parameters = {"place_id": google_id, "index": int(index)} if google_id else {
            "name": place["name"], "latitude": place.get("lat"), "longitude": place.get("lon"), "index": int(index)}
        result = query(GooglePlacePhoto(), parameters)
        if result.success:
            return Response({"status": "ready" if result.payload.get("count") else "empty", "place": place["name"], **result.payload})
        messages = {
            "missing_TRAVEL_GOOGLE_MAPS_API_KEY": "Connect Google Maps in Settings to see photos of this place.",
            "place_identity_unconfirmed": "We could not match photos to this exact place. Your itinerary is unchanged.",
            "invalid_parameters": "This place needs a confirmed map location before we can show photos.",
            "local_quota_exhausted": "Today's photo allowance has been reached. You can keep planning without photos.",
            "provider_busy_or_backoff": "Photos are temporarily busy. Try again shortly.",
        }
        return Response({"status": "unavailable", "place": place["name"], "count": 0, "busy": result.error == "provider_busy_or_backoff",
                         "message": messages.get(result.error, "Photos could not load. Try again; your itinerary is unchanged.")})


class TravelSessionList(PrivateTravelSessionAPI):

    def get(self, request):
        sessions = TravelPlanningSession.objects.filter(user=request.user)
        return Response({"sessions": list(sessions.values("id", "title", "status", "plan_id", "updated_at")[:100]),
                         "plans": TravelPlanSerializer(TravelPlan.objects.filter(user=request.user), many=True).data})

    def post(self, request):
        plan = None
        if request.data.get("plan_id"):
            plan = get_object_or_404(TravelPlan, pk=request.data["plan_id"], user=request.user)
            existing = TravelPlanningSession.objects.filter(plan=plan, user=request.user).first()
            if existing:
                # Refresh stale public evidence only for upcoming trips near departure.
                run = existing.research_runs.first()
                if plan.start_date and 0 <= (plan.start_date-timezone.localdate()).days <= 15 and run and run.evidence.filter(valid_until__lt=timezone.now()).exists():
                    queue_research(existing, recheck=True)
                else:
                    reload_google(existing)
                return Response(session_payload(existing))
        else:
            # A fresh window reuses an untouched chat instead of piling up empty conversations.
            blank = TravelPlanningSession.objects.filter(user=request.user, plan=None).exclude(messages__role="user").first()
            if blank:
                return Response(session_payload(blank))
        session = new_session(request.user, plan)
        reload_google(session)
        return Response(session_payload(session), status=201)


class TravelAffordabilityView(PrivateTravelSessionAPI):
    projection = False

    def owned(self, request, pk):
        session = get_object_or_404(TravelPlanningSession, pk=pk, user=request.user)
        if not session.plan_id:
            raise ValidationError({'detail': 'Save this trip or a draft before reviewing affordability.'})
        plan = get_object_or_404(TravelPlan, pk=session.plan_id, user=request.user)
        return session, plan

    @transaction.atomic
    def get(self, request, pk):
        session, plan = self.owned(request, pk)
        data = affordability_dashboard(request.user, session, plan)
        if self.projection:
            data['savings_source'] = savings_source(request.user)
        return Response(data)

    @transaction.atomic
    def post(self, request, pk):
        session, plan = self.owned(request, pk)
        data = request.data
        expected = {'revision', 'snapshot', 'confirmation'} | ({'savings'} if self.projection else set())
        if not isinstance(data, dict) or set(data) != expected:
            raise ValidationError({'detail': 'Choose a bounded saved-trip affordability scenario.'})
        if type(data['revision']) is not int or data['revision'] != session.revision:
            return Response({'detail': 'This trip changed. Reload affordability and confirm the new evidence.', 'code':'trip_changed'}, status=409)
        snapshot = data['snapshot']
        if not isinstance(snapshot, str) or len(snapshot) != 64 or not constant_time_compare(snapshot, trip_context(session, plan)['snapshot']):
            return Response({'detail': 'The saved trip changed. Reload affordability and confirm the new evidence.', 'code':'trip_changed'}, status=409)
        confirmation = data['confirmation']
        if (not isinstance(confirmation, dict) or
                set(confirmation) - set(FIELDS) - {'source_revision', 'complete', 'disjoint_allocations'} or
                any(isinstance(confirmation.get(field), dict) and set(confirmation[field]) - {'amount', 'currency', 'verified'} for field in FIELDS)):
            raise ValidationError({'detail': 'Use only the seven financial assumptions and their confirmation fields.'})
        result = (calculate_savings(request.user, confirmation, data['savings']) if self.projection
                  else affordability_scenario(request.user, confirmation))
        if 'STALE_OR_FOREIGN_SOURCE' in result['issues']:
            return Response({'detail': 'Financial evidence changed. Reload affordability and confirm current amounts.', 'code':'source_changed'}, status=409)
        return Response(result)


class TravelSavingsView(TravelAffordabilityView):
    projection = True


class TravelSessionDetail(PrivateTravelSessionAPI):

    def get(self, request, pk):
        session = get_object_or_404(TravelPlanningSession, pk=pk, user=request.user)
        reload_google(session)
        return Response(session_payload(session))

    @transaction.atomic
    def delete(self, request, pk):
        session = get_object_or_404(TravelPlanningSession.objects.select_for_update(), pk=pk, user=request.user)
        if session.research_runs.exclude(status__in=TERMINAL).filter(lease_until__gt=timezone.now()).exists():
            return Response({"detail": "Research is still running for this conversation. Delete it once it finishes."}, status=409)
        session.delete()  # A saved plan stays: the link to it is SET_NULL.
        return Response(status=204)

    def post(self, request, pk):
        reading, answer = None, ""
        if isinstance(request.data, dict) and request.data.get("action", "message") == "message":
            from .services.travel_conversation import answer_message, read_message
            text = request.data.get("text", "")
            reading = read_message(pk, request.user, text)  # outside the lock: the local model takes seconds
            answer = answer_message(pk, request.user, text)
        return self._post(request, pk, reading, answer)

    @transaction.atomic
    def _post(self, request, pk, reading, answer=""):
        if not isinstance(request.data, dict):
            return Response({"detail": "Choose a supported trip action."}, status=400)
        session = get_object_or_404(TravelPlanningSession.objects.select_for_update(), pk=pk, user=request.user)
        action = request.data.get("action", "message")
        if action == "message":
            session = send_message(pk, request.user, request.data.get("text", ""), reading, answer)
        elif action == "itinerary_edit":
            apply_edit(session, request.data)
        elif action == "packing":
            update_packing(session, request.data)
        elif action == "reminders":
            try:
                update_reminders(session, request.data)
            except ValidationError as error:
                return Response({"detail": error.detail}, status=400)
        elif action in ("export_pdf", "export_gpx", "calendar_preview", "export_ics"):
            expected = {'action', 'revision'} | ({'calendar'} if action == 'export_ics' else set())
            if set(request.data) != expected:
                raise ValidationError({"detail": "Choose a saved-itinerary export without extra fields."})
            if type(request.data.get("revision")) is not int or request.data["revision"] != session.revision:
                return Response({"detail": "This trip changed. Reload before exporting its saved itinerary."}, status=409)
            if session.plan_id or action not in ("export_pdf", "export_gpx"):
                plan = get_object_or_404(TravelPlan.objects.select_for_update(), pk=session.plan_id, user=request.user)
            else:  # chosen but not saved yet: the file comes from the trip on the page, and nothing is saved
                plan = fill_plan(TravelPlan(user=request.user), session)
            if action == 'calendar_preview':
                return Response(calendar_choices(plan, session.pk))
            if action == 'export_ics':
                options = request.data.get('calendar', {})
                if not isinstance(options, dict) or options.get('snapshot') != calendar_choices(plan, session.pk)['snapshot']:
                    return Response({'detail': 'The saved trip changed. Review calendar dates again before exporting.'}, status=409)
                try:
                    content, warnings = itinerary_ics(plan, options, session.pk)
                except ValidationError as error:
                    return Response(error.detail if isinstance(error.detail, dict) else {'detail': error.detail}, status=400)
                response = HttpResponse(content, content_type='text/calendar; charset=utf-8')
                response['Content-Disposition'] = 'attachment; filename="alfred-itinerary.ics"'
                response['X-ALFRED-Calendar-Warnings'] = str(warnings)
            else:
                gpx = action == "export_gpx"
                response = HttpResponse(itinerary_gpx(plan) if gpx else itinerary_pdf(plan), content_type="application/gpx+xml" if gpx else "application/pdf")
                response["Content-Disposition"] = 'attachment; filename="alfred-itinerary.gpx"' if gpx else 'attachment; filename="alfred-itinerary.pdf"'
            response["X-Content-Type-Options"] = "nosniff"
            response["Referrer-Policy"] = "no-referrer"
            return response
        elif action == "trip_documents":
            choices = update_documents(session, request.data)
            return Response({**session_payload(session), **({"document_choices": choices} if choices is not None else {})})
        elif action in ("restriction_review", "restriction_withdraw"):
            if type(request.data.get("revision")) is not int or request.data["revision"] != session.revision:
                return Response({"detail": "This trip changed. Reload before reviewing a route restriction."}, status=409)
            data = {k: v for k, v in request.data.items() if k not in ("action", "revision")}
            if action == "restriction_review":
                evidence = record_restriction(session, data)
                say(session, f"Saved your reviewed restriction reference #{evidence.pk}. Source authenticity and whole-route motorcycle legality remain unverified.")
            else:
                if set(data) != {"evidence_id"} or type(data["evidence_id"]) is not int or data["evidence_id"] < 1:
                    raise ValidationError({"detail": "Choose one of this conversation's reviewed references."})
                from .models import TravelResearchEvidence
                evidence = get_object_or_404(TravelResearchEvidence, pk=data["evidence_id"], research__session=session,
                    data_type=KIND, provider="owner_reviewed_reference")
                evidence.status = "withdrawn"
                evidence.save(update_fields=["status"])
                say(session, f"Withdrew your review of restriction reference #{evidence.pk}; the historical quotation and source are retained.")
            session.revision += 1
            session.save(update_fields=["revision", "updated_at"])
        elif action == "route_choice":
            if type(request.data.get("revision")) is not int or request.data["revision"] != session.revision:
                return Response({"detail": "This trip changed. Reload it before choosing a route."}, status=409)
            if len(value(session.state, "_itinerary_stops", [])) > 1:
                raise ValidationError("These routes start at home, not at the preceding stop. Multi-stop legs need separate verification.")
            index, route_id = request.data.get("candidate_index"), request.data.get("route_id")
            if type(index) is not int or not 0 <= index < len(session.candidates) or not isinstance(route_id, str):
                raise ValidationError("Choose a route shown for this conversation's destination.")
            candidate = session.candidates[index]
            result = candidate.get("route_result", {})
            route = next((r for r in result.get("payload", {}).get("routes", []) if r.get("route_id") == route_id), None)
            try:
                checked, expiry = (parse_datetime(str(result.get(k) or "")) for k in ("retrieved_at", "expires_at"))
            except (ValueError, TypeError, OverflowError):
                checked = expiry = None
            now = timezone.now()
            if (not route or not result.get("success") or result.get("stale") or not result.get("source_url")
                    or not checked or not expiry or not timezone.is_aware(checked) or not timezone.is_aware(expiry)
                    or not checked <= now < expiry):
                return Response({"detail": "This route changed or expired. Recheck the trip before choosing again."}, status=409)
            candidate.update(selected_route_id=route_id, route_choice_confirmed=True, route_choice_required=False,
                distance_km=route["distance_km"], travel_hours=route["duration_hours"],
                distance_basis="Selected provider geometry; duration is an estimate. Scenic quality, motorcycle legality, closures and corridor stops remain unverified.")
            candidate["budget"] = budget_for(session.state, candidate)
            candidate["map"] = map_features(candidate)
            candidate["sources"] = [s for s in candidate.get("sources", []) if s.get("data_type") != "budget"] + [{
                "data_type": "budget", "finding": candidate["budget"], "confidence": "ESTIMATED", "freshness": "ESTIMATED",
                "source_name": "ALFRED budget formulas; selected route allowance", "source_url": "", "retrieved_at": now.isoformat()}]
            candidate["factors"]["Budget"] = "Over target" if candidate["budget"]["over_budget"] else "Within estimate"
            candidate["route_alternatives_note"] = "Route choice updates the allowance, not the destination ranking. Stops, road access and scenic quality need separate verification."
            pool = value(session.state, "_destination_pool", [])
            if pool:
                session.state["_destination_pool"] = fact([deepcopy(candidate) if (c["name"], c.get("lat"), c.get("lon")) ==
                    (candidate["name"], candidate.get("lat"), candidate.get("lon")) else c for c in pool])
            if session.itinerary.get("destination") == candidate["name"]:
                session.itinerary = build_itinerary(session.state, candidate)
                if value(session.state, "_itinerary_stops", []):
                    session.state["_itinerary_stops"] = fact([deepcopy(candidate)])
            session.revision += 1
            session.save()
        elif action in ("itinerary_stops", "itinerary_order_preview"):
            revision = request.data.get("revision")
            if type(revision) is not int or revision != session.revision:
                return Response({"detail": "This trip changed. Reload it before editing stops."}, status=409)
            if action == "itinerary_order_preview":
                proposal = compare_stop_orders(session.state, value(session.state, "_itinerary_stops", []))
                return Response({**session_payload(session), "stop_order_proposal": proposal})
            names = request.data.get("stops")
            if (not isinstance(names, list) or len(names) > 5 or any(not isinstance(n, str) or not 1 <= len(n) <= 180 for n in names)
                    or len(set(names)) != len(names)):
                raise ValidationError("Choose up to five distinct destinations in order.")
            available = {s["name"]: s for s in value(session.state, "_itinerary_stops", [])+session.candidates}
            if any(n not in available for n in names):
                raise ValidationError("Add destinations shown in this conversation; arbitrary or other-account places are not accepted.")
            stops = [deepcopy(available[n]) for n in names]
            itinerary = (build_multi_stop_itinerary(session.state, stops) if len(stops) > 1 else
                         build_itinerary(session.state, stops[0]) if stops else {})
            session.state["_itinerary_stops"] = fact(stops)
            session.state.pop("requested_destination", None)
            session.state.pop("selected_location", None)
            if stops:
                session.state["selected_destination"] = fact(names[0])
            else:
                session.state.pop("selected_destination", None)
            session.itinerary = itinerary
            session.revision += 1
            session.status = "ready" if stops else "researched"
            session.save()
        elif action == "save":
            if (value(session.state, "_itinerary_editor", {}) or "_itinerary_documents" in session.state) and (type(request.data.get("revision")) is not int or request.data["revision"] != session.revision):
                return Response({"detail": "This trip changed. Reload before saving the edited itinerary."}, status=409)
            save_plan(session, draft=request.data.get("draft") is True)
        elif action == "vehicle":
            bike = get_object_or_404(BikeProfile, pk=request.data.get("vehicle_id"), user=request.user)
            session.state["vehicle_profile"] = fact(bike.id)
            session.revision += 1
            session.save()
            from .services.travel_conversation import vehicle_state
            vehicle_state(session)
            stops = value(session.state, "_itinerary_stops", [])
            if stops:
                session.itinerary = build_multi_stop_itinerary(session.state, stops) if len(stops) > 1 else build_itinerary(session.state, stops[0])
            session.save()
        elif action == "reject":
            if request.data.get("destination") in [s["name"] for s in value(session.state, "_itinerary_stops", [])]:
                raise ValidationError("Remove this destination from your ordered stops before rejecting it.")
            chosen = next((c for c in session.candidates if c["name"] == request.data.get("destination")), None)
            if not chosen:
                raise ValidationError("Choose one of this session's destinations.")
            remember(request.user,chosen,"rejected")
            # Rejection is tentative, not a permanent dislike of every activity there.
            learn(request.user, "destination:"+chosen["name"], False, "Rejected recommendation", .5)
            avoided = value(session.state, "must_avoid", [])
            session.state["must_avoid"] = fact(list(dict.fromkeys(avoided+[chosen["name"]])))
            session.state.pop("_destination_pool", None)
            session.state.pop("_destination_offset", None)
            session.revision += 1
            session.save()
            queue_research(session)
        elif action == "refresh":
            queue_research(session,recheck=True,force=request.data.get("force") is True)
        elif action == "place":
            places = list(session.candidates)
            for candidate in session.candidates:
                places.extend(candidate.get("places_result",{}).get("payload",{}).get("places",[]))
            chosen = next((p for p in places if place_key(p) == request.data.get("place_key")),None)
            if not chosen:
                raise ValidationError("Choose a place returned in this conversation.")
            remember(request.user,chosen,request.data.get("event"))
        elif action == "status":
            status = request.data.get("status")
            if status not in {"draft","planned","completed","cancelled"}:
                raise ValidationError("Choose a valid trip status.")
            if status in {"planned","completed"} and not session.plan_id:
                raise ValidationError("Save a planned trip before marking its status.")
            session.status = status
            session.save(update_fields=["status","updated_at"])
            if session.plan_id:
                session.plan.status = status
                session.plan.full_clean()
                session.plan.save(update_fields=["status","updated_at"])
                cancel_closed_trip(session.plan)
            if status == "completed" and value(session.state,"selected_destination"):
                remember(request.user,{"name":value(session.state,"selected_destination")},"visited")
        else:
            raise ValidationError("Unknown planner action.")
        return Response(session_payload(session))


class TravelProviderUsage(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        from .services.travel.providers.geocoding import GooglePlaceSearch
        from .services.travel.providers.weather import GoogleWeather
        from .services.travel.providers.routing import GoogleRoutes, GoogleTransit
        from .services.travel.providers.holidays import NagerHolidays
        from .services.travel.providers.places import GoogleDestinations, GoogleLodging, GooglePlacesNearby
        from .services.travel.providers.photos import GooglePlacePhoto
        from .services.travel.providers.transport import AmadeusFlights, IndianRailProvider, SerpApiFlights, SkyscannerFlights
        providers = [GooglePlaceSearch(),GoogleWeather(),GoogleRoutes(),GooglePlacesNearby(),GoogleLodging(),GoogleDestinations(),
                     SerpApiFlights(),SkyscannerFlights(),AmadeusFlights(),IndianRailProvider(),GooglePlacePhoto(),GoogleTransit(),NagerHolidays()]
        return Response({"usage":usage_summary(),"configuration":[{"provider":p.name,"category":p.category,
            "unavailable_reason":p.unavailable_reason(),"application_limits":p.limits,"application_budget":budget_status(p)} for p in providers]})


class TravelSuggestionsView(APIView):
    """Proactive next steps for saved trips and ideas for the next free weekend; read-only."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .services.travel.proactive import next_steps, trip_ideas, upcoming_steps
        identity = request.query_params.get("session")
        if identity is not None:
            if not identity.isdigit():
                raise ValidationError("Choose one of your trips.")
            session = get_object_or_404(TravelPlanningSession.objects.select_related("plan"), pk=int(identity), user=request.user)
            steps = next_steps(session.plan) if session.plan_id else []
            shown = [c["name"] for c in session.candidates or []] + [value(session.state, "selected_destination") or ""]
        else:
            steps, shown = upcoming_steps(request.user), []
        # Once the open trip shows its own places, weekend ideas would only repeat that list (owner, 2026-11-19).
        ideas = {"free_dates": None, "ideas": [], "note": ""} if any(shown) else trip_ideas(request.user)
        response = Response({"next_steps": steps, "trip_ideas": ideas})
        response["Cache-Control"] = "no-store, private"
        return response


class TravelPreferencesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        p = profile_for(request.user)
        return Response({"preferences": p.preferences, "novelty": p.novelty,
                         "learning_enabled": p.learning_enabled, "media_learning_enabled": p.media_learning_enabled,
                         "reset_at": p.reset_at})

    def patch(self, request):
        p = profile_for(request.user)
        data = request.data
        if "novelty" in data:
            if data["novelty"] not in {"mostly_new", "balanced", "mostly_familiar"}:
                raise ValidationError("Choose mostly new, balanced or mostly familiar.")
            p.novelty = data["novelty"]
        for key in ("learning_enabled", "media_learning_enabled"):
            if key in data:
                if not isinstance(data[key], bool):
                    raise ValidationError(f"{key} must be true or false.")
                setattr(p, key, data[key])
        if data.get("action") == "reset":
            p.preferences = {k: v for k, v in p.preferences.items() if v.get("confirmed_by_user")}
            p.reset_at = timezone.now()
        if "key" in data:
            key = str(data["key"])
            if key not in STYLE_WORDS and key not in PROFILE_KEYS and key not in p.preferences and key not in {"typical_duration", "typical_spend", "preferred_transport", "preferred_stay", "daily_distance", "climate", "riding_hours", "time_of_day", "companions"}:
                raise ValidationError("Unknown travel preference.")
            if data.get("action") == "remove":
                # Explicit suppression prevents learning it back without user intent.
                p.preferences[key] = {**fact(False, "user_removed", True), "reasons": ["Removed by you"]}
            else:
                val = data.get("value")
                validate_preference(key,val)
                p.preferences[key] = {**fact(val, "settings", True), "reasons": ["Edited by you"]}
        p.save()
        return self.get(request)


class TravelFeedbackView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        plans = TravelPlan.objects.filter(user=request.user, end_date__lt=timezone.localdate()).exclude(status__in=["draft", "cancelled"]).filter(feedback__isnull=True)
        return Response({"due": list(plans.values("id", "title", "destination")[:20])})

    def post(self, request):
        plan = get_object_or_404(TravelPlan, pk=request.data.get("plan_id"), user=request.user)
        if not plan.end_date or plan.end_date >= timezone.localdate():
            raise ValidationError("Feedback is available after the trip ends.")
        rating = request.data.get("rating")
        if rating not in {"loved", "good", "okay", "disliked"}:
            raise ValidationError("Choose a trip rating.")
        liked, disliked = request.data.get("liked", []), request.data.get("disliked", [])
        allowed = set(STYLE_WORDS) | {"scenery", "ride", "stay", "weather", "activities", "crowds", "roads", "distance", "cost"}
        if any(not isinstance(tags, list) or len(tags) > 20 or any(t not in allowed for t in tags) for tags in (liked, disliked)):
            raise ValidationError("Choose valid feedback tags.")
        if set(liked) & set(disliked):
            raise ValidationError("Choose either liked or disliked for each topic.")
        TravelFeedback.objects.update_or_create(plan=plan, defaults={"rating": rating, "liked": liked, "disliked": disliked})
        for tag in liked:
            learn(request.user, tag, True, f"Trip feedback: {plan.title}", .9)
        for tag in disliked:
            learn(request.user, tag, False, f"Trip feedback: {plan.title}", .9)
        learn(request.user, "typical_duration", plan.duration_days, f"Completed trip: {plan.title}", .65)
        if plan.budget_currency in (None, "", "INR"):  # FIN-15: learned spend stays rupee; nothing is converted
            learn(request.user, "typical_spend", money_float(plan.budget), f"Completed trip budget: {plan.title}", .55)
        return Response({"saved": True})


def photo_matches(photo, plan):
    if not photo.taken_at or not plan.start_date or not plan.end_date or plan.id in photo.ignored_plan_ids:
        return False
    taken_date = timezone.localtime(photo.taken_at).date() if timezone.is_aware(photo.taken_at) else photo.taken_at.date()
    if not plan.start_date <= taken_date <= plan.end_date:
        return False
    from .services.travel_media import near_destination
    return bool(plan.destination and ((photo.location_name and plan.destination.lower() in photo.location_name.lower())
                                      or near_destination(photo, plan.destination)))


class TravelMediaSuggestionsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        plans = list(TravelPlan.objects.filter(user=request.user, end_date__lt=timezone.localdate()).exclude(status="cancelled"))
        suggestions = []
        for photo in TripPhoto.objects.filter(user=request.user, travel_plan=None)[:500]:
            for plan in plans:
                if photo_matches(photo, plan):
                    suggestions.append({"photo_id": photo.id, "plan_id": plan.id, "plan_title": plan.title,
                                        "caption": photo.caption, "location": photo.location_name,
                                        "photo_url": photo.image.url, "reason": "Date window and location metadata match; please review."})
        return Response({"suggestions": suggestions})

    @transaction.atomic
    def post(self, request):
        photo = get_object_or_404(TripPhoto.objects.select_for_update(), pk=request.data.get("photo_id"), user=request.user)
        plan = get_object_or_404(TravelPlan, pk=request.data.get("plan_id"), user=request.user)
        if photo.travel_plan_id or not photo_matches(photo, plan):
            raise ValidationError("This association is no longer suggested. Review the photo details.")
        if request.data.get("action") == "add":
            photo.travel_plan = plan
        elif request.data.get("action") == "ignore":
            photo.ignored_plan_ids = list(set(photo.ignored_plan_ids+[plan.id]))
        else:
            raise ValidationError("Choose add or ignore.")
        photo.save()
        return Response({"saved": True})
