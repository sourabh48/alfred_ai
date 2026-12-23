"""Bounded, resumable research through the existing verified public-source cache."""
from alfred_ai.services import personal_keys
from datetime import date, timedelta
from copy import deepcopy
import logging
from uuid import uuid4

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.mobility.models import TravelMessage, TravelPlanningSession, TravelResearchEvidence, TravelResearchSession
from .travel_discovery import candidates_for, value, fact

TERMINAL = {"ready", "failed", "superseded"}
logger = logging.getLogger(__name__)
STAGES = {"queued": "Queued", "destinations": "Researching Destinations", "weather": "Checking Weather",
          "routes": "Checking Routes", "stays": "Checking Stays", "costs": "Comparing Costs",
          "recommendations": "Building Recommendations", "ready": "Ready", "failed": "Failed", "superseded": "Request updated"}


SCOPE = ("force_refresh", "refresh_categories", "destination_batch_offset", "automatic")


def queue_research(session, deep=False, recheck=False, force=False, categories=None, batch_offset=None, automatic=""):
    request = deepcopy(session.state)
    # Refresh scope belongs to this job, never to the user's persistent preferences.
    for key in SCOPE:
        request.pop(key, None)
    if automatic:  # opening a trip loads Google's details again (google_keep): no chat message, and the trip keeps its status
        usual = session.status if session.status != "researching" else "ready" if session.itinerary else "researched"
        request["automatic"] = fact({"scope": automatic, "status": usual}, "opened_trip", False)
    if batch_offset is not None:
        request["destination_batch_offset"] = fact(batch_offset, "requested_batch")
    if categories:
        request["refresh_categories"] = fact(sorted(categories), "requested_research")
    if force:
        request["force_refresh"] = fact(True, "explicit_refresh")
    active = session.research_runs.exclude(status__in=TERMINAL).filter(revision=session.revision).first()
    if active and any(active.request.get(key) != request.get(key) for key in SCOPE):
        session.revision += 1
        session.save(update_fields=["revision"])
        active = None
    if active:
        if deep and not active.deep:
            if active.status == "queued":
                active.deep = True
                active.save(update_fields=["deep"])
                return active
            session.revision += 1
            session.save(update_fields=["revision"])
        else:
            return active
    run = TravelResearchSession.objects.create(session=session, request=request, revision=session.revision,
                                              deep=deep, recheck=recheck)
    session.status = "researching"
    session.save(update_fields=["status", "updated_at"])
    # Database row is the outbox. Broker outages leave it queued for the sweeper.
    transaction.on_commit(lambda: dispatch(run.id))
    return run


def reload_google(session):
    """Opening a trip loads the Google details that were not kept, at most once a day while Google answers."""
    from .travel.google_keep import reload_needed
    scope = reload_needed(session)
    if scope:
        queue_research(session, recheck=bool(session.itinerary), automatic=scope)


def send_task(name, *args) -> bool:
    """Hand a Travel job to the background worker; False when the worker cannot be reached."""
    from apps.mobility import tasks
    task = getattr(tasks, name)
    try:
        if hasattr(task, "queued"):
            task.delay(*args)
        else:
            # Bounded broker handoff; internet work is never run in this request.
            with task.app.connection_for_write(connect_timeout=1) as connection:
                task.apply_async(args=list(args), connection=connection, retry=False, ignore_result=True)  # nobody reads it, and waiting for its store can take minutes
        return True
    except Exception as exc:
        logger.info("Travel job %s not handed over: %s", name, type(exc).__name__)
        return False


def dispatch(run_id):
    if not send_task("research_travel", run_id):
        TravelResearchSession.objects.filter(pk=run_id, status="queued").update(
            summary="Saved and queued. Waiting for the background worker; retry is automatic.")


def store_evidence(run, destination, kind, finding, *, evidence=None, confidence="UNKNOWN", source="Not verified", url=""):
    evidence = evidence or {}
    retrieved = parse_datetime(evidence.get("fetched_at") or "")
    valid = parse_datetime(evidence.get("stale_after") or "")
    fresh = evidence.get("status") == "fresh" and retrieved and valid and valid > timezone.now()
    if evidence and not fresh:
        confidence = "UNKNOWN"
    item = TravelResearchEvidence.objects.create(
        research=run, destination=destination, data_type=kind, source_url=evidence.get("source_url", url),
        source_name=evidence.get("source_name", source), retrieved_at=retrieved,
        valid_until=valid, confidence=confidence,
        freshness="RECENTLY_VERIFIED" if fresh else "CACHED" if retrieved else "ESTIMATED" if confidence == "ESTIMATED" else "UNKNOWN", finding=finding)
    return evidence_payload(item)


def evidence_payload(item):
    return {"id": item.id, "destination": item.destination, "data_type": item.data_type,
            "source_url": item.source_url, "source_name": item.source_name,
            "retrieved_at": item.retrieved_at.isoformat() if item.retrieved_at else None,
            "valid_until": item.valid_until.isoformat() if item.valid_until else None,
            "confidence": "UNKNOWN" if item.valid_until and item.valid_until <= timezone.now() else item.confidence,
            "freshness": "CACHED" if item.valid_until and item.valid_until <= timezone.now() else item.freshness,
            "provider": item.provider, "verified_at": item.verified_at.isoformat() if item.verified_at else None,
            "status": item.status, "error": item.error, "response_hash": item.response_hash,
            "finding": item.finding}


def store_provider_evidence(run, destination, result):
    kind = {"routing":"route", "hotels":"stay", "permits":"restrictions"}.get(result.category,result.category)
    item = TravelResearchEvidence.objects.create(research=run, destination=destination, data_type=kind,
        provider=result.provider, source_name=result.provider, source_url=result.source_url,
        retrieved_at=parse_datetime(result.retrieved_at or ""), verified_at=parse_datetime(result.verified_at or ""),
        valid_until=parse_datetime(result.expires_at or ""), response_hash=result.response_hash,
        request_parameters=result.request_parameters, status=result.status, error=result.error,
        confidence=result.confidence, freshness=result.freshness,
        finding={**result.payload,"attribution":result.attribution,"fallback":result.fallback})
    return evidence_payload(item)


def run_research(run_id):
    """Background research for one trip, with its owner's own Google Maps key when they saved one."""
    owner = TravelResearchSession.objects.filter(pk=run_id).values_list("session__user", flat=True).first()
    with personal_keys.acting_for(owner):
        return _run_research(run_id)


def _run_research(run_id):
    token = str(uuid4())
    now = timezone.now()
    # Conditional UPDATE provides a cross-process lease on SQLite and Postgres.
    acquired = TravelResearchSession.objects.filter(pk=run_id).exclude(status__in=TERMINAL).filter(
        Q(lease_until__isnull=True) | Q(lease_until__lt=now)).update(
        lease_token=token, lease_until=now+timedelta(minutes=4), started_at=now, status="destinations")
    if not acquired:
        return {"status": "already_claimed_or_finished"}
    run = TravelResearchSession.objects.select_related("session__user").get(pk=run_id)

    def stage(name):
        if not TravelResearchSession.objects.filter(pk=run_id, lease_token=token).update(
                status=name, updated_at=timezone.now(), lease_until=timezone.now()+timedelta(minutes=4)):
            raise RuntimeError("Research lease expired.")

    try:
        from .travel.research import enrich_candidate, research_candidates
        from .travel.discovery import remember
        from .travel import google_keep
        from .travel_itinerary import reload_legs, show_hours, show_legs
        automatic = value(run.request, "automatic") or {}
        itinerary = run.session.itinerary
        located = google_keep.find_positions(run.request, run.session.candidates)
        stops = value(run.request, "_itinerary_stops") or []
        requested = value(run.request, "requested_destination") or value(run.request, "selected_destination")
        if value(run.request, "_itinerary_stops"):
            requested = None
        saved = [d for d in run.session.candidates if not requested or d["name"].casefold() == requested.casefold()]
        selected = value(run.request, "selected_location", {})
        if selected.get("lat") is not None and selected.get("lon") is not None:
            saved = [d for d in saved if all(d.get(key) == selected[key] for key in ("lat", "lon"))]
        if automatic and (automatic["scope"] == "names" or len(stops) > 1):
            options = []  # no destination to compare: only sight names, and the legs of a multi-stop trip
            pool = value(run.request, "_destination_pool", [])
            offset = value(run.request, "_destination_offset", 0)
        elif automatic and itinerary:
            name, pool = itinerary.get("destination"), value(run.request, "_destination_pool", [])
            offset = value(run.request, "_destination_offset", 0)
            options = [d for d in [*run.session.candidates, *stops, *pool] if d["name"] == name][:1] or research_candidates(
                run.session.user, {**run.request, "requested_destination": fact(name)}, candidates_for(run.session.user, run.request, limit=50))[:1]
        elif run.recheck and saved:
            options = saved
            pool = value(run.request, "_destination_pool", [])
            offset = value(run.request, "_destination_offset", 0)
        elif "destination_batch_offset" in run.request:
            pool = value(run.request, "_destination_pool", [])[:20]
            offset = value(run.request, "destination_batch_offset", 0)
            allowed = {d["name"].casefold() for d in candidates_for(run.session.user, run.request, limit=20, destinations=pool)}
            offset = sum(d["name"].casefold() in allowed for d in pool[:offset])
            pool = [d for d in pool if d["name"].casefold() in allowed]
            options = pool[offset:offset+3]
            if not options:
                offset = max(0, len(pool)-3)
                options = pool[offset:offset+3]
        else:
            preliminary = candidates_for(run.session.user, run.request, limit=50)
            pool = []
            seen = set()
            for candidate in research_candidates(run.session.user, run.request, preliminary):
                key = candidate["name"].strip().casefold()
                if key not in seen:
                    pool.append(candidate)
                    seen.add(key)
                if len(pool) == 20:
                    break
            offset = 0
            options = pool[:3]
        previous = {d["name"]: d for d in run.session.candidates}
        verified, changes, researched = 0, [], []
        for destination in options:
            stage("weather")
            d, results = enrich_candidate(run.session.user, run.request, destination)
            d["sources"] = [store_provider_evidence(run, d["name"], result) for result in results]
            d["sources"].append(store_evidence(run, d["name"], "budget", d["budget"],
                confidence="ESTIMATED", source="ALFRED budget formulas"))
            weather = d.get("weather_result", {})
            if weather.get("success") and not weather.get("stale"):
                verified += 1
            old_rain = previous.get(d["name"], {}).get("weather", {}).get("precipitation_total")
            rain = d["weather"].get("precipitation_total")
            # These sentences stay in the chat, so they carry none of Google's figures.
            if run.recheck and rain is not None and old_rain is not None and abs(rain-old_rain) >= 10:
                changes.append(f"{d['name']}: forecast rain changed; {'more' if rain > old_rain else 'less'} rain across the trip.")
            old_km, km = previous.get(d["name"], {}).get("distance_km"), d.get("distance_km")
            same_kind = previous.get(d["name"], {}).get("distance_basis") == d.get("distance_basis")  # an estimate next to a route is no news
            if run.recheck and same_kind and km and old_km and abs(km-old_km) >= max(10, old_km*0.1):
                changes.append(f"{d['name']}: route distance changed; the route is now {'longer' if km > old_km else 'shorter'}.")
            researched.append(d)
            stage("costs")
        options = researched
        stage("recommendations")
        options.sort(key=(lambda d: d["budget"]["expected"]) if value(run.request,"sort_by") == "cost" else (lambda d: -d["score"]))
        summary = (f"Compared {len(options)} destinations; {verified} current weather forecast(s) available. " if verified else
                   "Preliminary suggestions are ready. I couldn't verify live weather for these dates. ")
        summary += "Road conditions, permits, entry fees and room availability remain unverified."
        if "destination_batch_offset" in run.request and offset+len(options) >= len(pool):
            summary += " No further eligible batch is available in this pool; change preferences for a new search."
        if run.recheck:
            summary = (" ".join(changes) if changes else "No meaningful change in the facts I could compare.") + " Unverified facts are still unknown; this is not an all-clear."
        names = legs = None
        if itinerary.get("google_removed"):
            names = google_keep.find_names(itinerary, [d.get("places_result") for d in researched])
            legs = reload_legs(run.request, itinerary)
        if automatic:
            summary, changes = "Google's details for this trip were loaded again.", []
        with transaction.atomic():
            current = TravelPlanningSession.objects.select_for_update().get(pk=run.session_id)
            status = "ready" if current.revision == run.revision else "superseded"
            updated = TravelResearchSession.objects.filter(pk=run_id, lease_token=token).update(
                status=status, completed_at=timezone.now(), lease_until=None, summary=summary, changes=changes, result=options,
                candidate_count=len(options), sources_checked=run.evidence.exclude(retrieved_at=None).count())
            if status == "ready" and updated:
                previous_itinerary = deepcopy(current.itinerary)
                undo_works = bool(automatic) and google_keep.undo_works(current)
                if located:
                    for key in ("selected_location", "_itinerary_stops"):
                        if key in run.request:
                            current.state[key] = run.request[key]
                current.state["_destination_pool"] = fact(pool, "ranked_destination_pool", False)
                current.state["_destination_offset"] = fact(offset, "requested_batch")
                current.state.pop(google_keep.REMOVED, None)
                if automatic and itinerary:
                    fresh = {d["name"]: d for d in options}
                    current.candidates = [fresh.pop(d["name"], d) for d in run.session.candidates]
                    current.candidates = [*fresh.values(), *current.candidates][:3]
                    if len(stops) == 1 and options:
                        current.state["_itinerary_stops"] = fact([{**deepcopy(options[0]), **{k: stops[0][k] for k in ("editor_id",) if k in stops[0]}}])
                else:
                    current.candidates = options[:3]
                current.status = automatic.get("status") or ("ready" if current.itinerary else "researched")
                if value(current.state,"requested_destination") and len(options) == 1 and not current.itinerary:
                    from .travel_itinerary import build_itinerary
                    current.state["selected_destination"] = fact(options[0]["name"])
                    current.itinerary = build_itinerary(current.state,options[0])
                    current.status = "ready"
                for candidate in [] if automatic else current.candidates:
                    remember(current.user, candidate, "shown")
                    for place in candidate.get("places_result", {}).get("payload", {}).get("places", []):
                        remember(current.user, place, "shown")
                if current.itinerary.get("stops"):
                    current.itinerary["budget"]["recheck_note"] = "Destination research updated separately. Ordered legs, edited days and the multi-stop allowance are retained; no complete route or availability is verified."
                elif current.itinerary:
                    selected = next((c for c in options if c["name"] == current.itinerary.get("destination")), None)
                    if selected:
                        current.itinerary["weather"] = selected["weather"]
                        current.itinerary["sources"] = selected["sources"]
                        for key in ("route_result", "weather_result", "climate_result", "climate", "places_result", "permit_result", "hotels_result", "stays_guide_result", "flights_result", "flight_prices_result", "trains_result", "buses_result", "discovery_result", "weather_proposals", "map", "quality", "mode_comparison", "web_research", "external_links"):
                            current.itinerary[key] = selected.get(key, {})
                        current.itinerary["route"].update(distance_km_one_way=selected.get("distance_km"),hours_one_way=selected.get("travel_hours"),note=selected["distance_basis"],selected_route_id=selected.get("selected_route_id"))
                        show_hours(current.itinerary, selected.get("travel_hours"))
                        if current.itinerary.get("edits"):
                            current.itinerary["budget"]["recheck_note"] = "Research updated; your edited budget allowances were retained. Review changed route/prices before saving."
                        else:
                            current.itinerary["budget"] = selected["budget"]
                            days = current.itinerary["days"]
                            for i, day in enumerate(days):
                                total = selected["budget"]["expected"]
                                day["estimated_cost"] = total//len(days)+(total%len(days) if i == len(days)-1 else 0)
                if legs:
                    show_legs(current.itinerary, legs)
                if names:
                    google_keep.show_names(current.itinerary, names)
                answers = [d.get(key) or {} for d in options for key in ("route_result", "places_result", "weather_result", "hotels_result")]
                if legs or names or any(google_keep.is_google(answer) and answer.get("success") and not answer.get("stale") for answer in answers):
                    current.itinerary.pop("google_removed", None)
                if undo_works:
                    google_keep.keep_undo(current)
                if current.itinerary != previous_itinerary and not automatic:  # loading the same trip again is no edit
                    current.revision += 1
                current.save(update_fields=["candidates", "status", "itinerary", "state", "revision", "updated_at"])
                if current.plan_id and current.plan.status == "researching":
                    current.plan.status = "suggestions_ready"
                    current.plan.save(update_fields=["status","updated_at"])
                if not automatic:
                    TravelMessage.objects.create(session=current, role="assistant", text=summary,
                                                 chips=["Show attractions", "Find hotels", "Find offbeat places", "Change dates"] if current.itinerary else ["Compare destinations", "Research thoroughly", "Something cheaper"])
            elif automatic and not current.research_runs.exclude(status__in=TERMINAL).exists():
                TravelPlanningSession.objects.filter(pk=current.pk, status="researching").update(status=automatic["status"])
        return {"status": status, "candidate_count": len(options)}
    except Exception:
        logger.exception("Travel research run %s failed", run_id)
        TravelResearchSession.objects.filter(pk=run_id, lease_token=token).update(status="failed", lease_until=None,
            completed_at=timezone.now(), error="Research was interrupted. Your request is saved; retry research.")
        usual = (value(run.request, "automatic") or {}).get("status")
        if usual:
            TravelPlanningSession.objects.filter(pk=run.session_id, status="researching").update(status=usual)
        return {"status": "failed"}
