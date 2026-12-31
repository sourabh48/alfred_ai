"""Google Maps Platform terms: a saved trip keeps the owner's words and Google's place IDs, never Google's content.
Every trip here is made up and Google is faked at the HTTP boundary."""
from copy import deepcopy
from datetime import timedelta
from io import StringIO
import json
import os
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from alfred_private_storage import private_directory
from apps.integrations.models import VerifiedExternalInsight
from apps.mobility.models import (TravelMessage, TravelPlan, TravelPlanningSession, TravelProviderRequest, TravelResearchEvidence,
                                  TravelResearchSession, UserDestinationHistory)
from apps.mobility.services.travel import google_keep
from apps.mobility.services.travel.gpx_export import itinerary_gpx
from apps.mobility.services.travel.ics_export import calendar_choices, itinerary_ics
from apps.mobility.services.travel.pdf_export import itinerary_pdf
from apps.mobility.services.travel.providers.base import Provider, ProviderError
from apps.mobility.services.travel_conversation import new_session, save_plan
from apps.mobility.services.travel_discovery import fact, value
from apps.mobility.services.travel_itinerary import build_multi_stop_itinerary
from apps.mobility.services.travel_research import queue_research, run_research

TOWN, HILL, LAKE, FORT = ("ChIJsyntheticYelagiriTown01", "ChIJsyntheticHillViewpoint1", "ChIJsyntheticLakePark00001", "ChIJsyntheticFort000000001")
NAMES = {TOWN: "Yelagiri", HILL: "Quartz Ridge Lookout", LAKE: "Teal Lily Boathouse", FORT: "Umber Gate Fort"}
SPOTS = {TOWN: (12.5786, 78.6419), HILL: (12.5911, 78.6533), LAKE: (12.5699, 78.6377), FORT: (12.6022, 78.6611)}
ADDRESS = "7 Synthetic Lake Road, Tamil Nadu"
# Google's own words and figures that no saved trip or export may contain.
CONTENT = ("Quartz Ridge", "Teal Lily", "Umber Gate", "Cobalt Heron Inn", "Vermilion Street", "Saffron Bypass", "171.3", "4.35", "231.00", "33.7", "12.5786", "78.6419")


class FakeGoogle:
    """Answers in Google's own response shapes, and records every address asked for."""
    def __init__(self):
        self.calls, self.down, self.refuse = [], False, ()

    def __call__(self, method, url, *, json=None, params=None, headers=None):
        self.calls.append(url)
        if self.down or any(part in url for part in self.refuse):
            raise ProviderError("network_error")
        return self.answer(url, json or {}, params or {}), "a" * 64

    def place(self, identity):
        lat, lon = SPOTS[identity]
        return {"id": identity, "displayName": {"text": NAMES[identity]}, "location": {"latitude": lat, "longitude": lon},
                "formattedAddress": "9 Vermilion Street", "types": ["tourist_attraction"], "googleMapsUri": f"https://maps.google.com/?cid={identity}"}

    def answer(self, url, body, params):
        if url.endswith("places:searchText"):
            return {"places": [self.place(TOWN)]}
        if url.endswith("places:searchNearby"):
            if body["includedTypes"] == ["lodging"]:
                return {"places": [{**self.place(FORT), "displayName": {"text": "Cobalt Heron Inn"}}]}
            return {"places": [self.place(i) for i in (HILL, LAKE, FORT)]}
        if "geocode.googleapis.com" in url:
            lat, lon = SPOTS[url.rsplit("/", 1)[1]]
            return {"formattedAddress": ADDRESS, "location": {"latitude": lat, "longitude": lon}}
        if "/v1/places/" in url:
            return self.place(url.rsplit("/", 1)[1])
        if "computeRoutes" in url:
            return {"routes": [{"distanceMeters": 171300, "duration": "15660s", "description": "Saffron Bypass", "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"},
                                "travelAdvisory": {"tollInfo": {"estimatedPrice": [{"currencyCode": "INR", "units": "231"}]}}}]}
        if "weather.googleapis.com" in url:
            today = timezone.localdate()
            days = [today + timedelta(days=i) for i in range(params["days"])]
            part = {"precipitation": {"qpf": {"quantity": 1}}, "wind": {"speed": {"value": 5}}, "weatherCondition": {"type": "CLEAR"}}
            return {"forecastDays": [{"displayDate": {"year": d.year, "month": d.month, "day": d.day}, "daytimeForecast": part, "nighttimeForecast": part,
                                      "maxTemperature": {"degrees": 33.7}, "minTemperature": {"degrees": 21}} for d in days]}
        raise AssertionError("Unexpected address: " + url)


class GoogleTrips:
    def setUp(self):
        self.google = FakeGoogle()
        base = "apps.mobility.services.travel.providers."
        for module in ("geocoding", "places", "routing", "weather"):
            self.enterContext(patch(base + module + ".request_json", self.google))
        self.enterContext(patch(base + "base.request", side_effect=AssertionError("no network in tests")))
        self.enterContext(patch.object(Provider, "min_interval", 0))
        self.enterContext(patch.dict(os.environ, {"TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic-key"}))
        self.enterContext(patch("apps.mobility.services.travel_research.dispatch"))
        self.enterContext(patch("apps.mobility.services.travel_research.send_task", return_value=True))
        limits = self.enterContext(TemporaryDirectory(prefix="alfred-google-keep-"))
        private_directory(limits)
        self.enterContext(self.settings(ALFRED_ABUSE_THROTTLE_DIR=limits))
        self.user = get_user_model().objects.create_user("google-keep", password="Test12345!", city="Bengaluru")
        self.client.force_login(self.user)
        self.now = timezone.now()

    def trip(self, start_in=3):
        """A researched car trip to a town only Google knows, with the owner's own activity and note."""
        session = new_session(self.user)
        start = timezone.localdate() + timedelta(days=start_in)
        session.state.update({key: fact(val) for key, val in {
            "origin": "Bengaluru", "requested_destination": "Yelagiri", "transport_mode": "roadtrip", "trip_duration": 4, "budget": 30000,
            "available_start_date": start.isoformat(), "available_end_date": (start + timedelta(days=3)).isoformat()}.items()})
        session.save()
        self.assertEqual(run_research(queue_research(session).pk)["status"], "ready")
        session.refresh_from_db()
        return session

    def edit(self, session, **data):
        session.refresh_from_db()
        response = self.client.post(f"/api/mobility/planner/sessions/{session.pk}/", {"action": "itinerary_edit", "revision": session.revision,
                                    "request_id": str(uuid4()), **data}, content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content[:300])
        session.refresh_from_db()
        return response.json()

    def save(self, session):
        plan = save_plan(session)
        session.refresh_from_db()
        plan.refresh_from_db()
        return plan

    def items(self, itinerary, kind="activity"):
        return [item for day in itinerary["days"] for item in day["items"] if item["type"] == kind]

    def age(self, session, **delta):
        """Let the clean-up run as if this much time had passed."""
        google_keep.purge(timezone.now() + timedelta(**delta))
        session.refresh_from_db()

    def assertClean(self, *values):
        text = json.dumps(values, ensure_ascii=False, default=str)
        text = re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d\.\d+", "", text)  # 20:34:33.712 is a clock time, not Google's 33.7 km (CI run #369)
        self.assertEqual([word for word in CONTENT if word in text], [])

    def open(self, plan):
        with patch("apps.mobility.services.travel_research.dispatch") as dispatch, self.captureOnCommitCallbacks(execute=True):
            response = self.client.post("/api/mobility/planner/sessions/", {"plan_id": plan.pk}, content_type="application/json")
        self.assertIn(response.status_code, (200, 201), response.content[:300])
        return response.json(), dispatch

    def old_plan(self, session):
        """A trip saved before this rule: an exact copy of the planner chat, Google content included."""
        plan = self.save(session)
        TravelPlan.objects.filter(pk=plan.pk).update(itinerary=session.itinerary, planning_state=session.state)
        plan.refresh_from_db()
        self.assertIn("Quartz Ridge", json.dumps(plan.itinerary))
        return plan


class GoogleKeepTests(GoogleTrips, TestCase):
    def test_a_saved_trip_holds_no_google_content_and_the_open_chat_still_does(self):
        session = self.trip()
        self.assertIn("Quartz Ridge Lookout", [i["title"] for i in self.items(session.itinerary)])  # the fixture really is Google's
        day = self.client.get(f"/api/mobility/planner/sessions/{session.pk}/").json()["itinerary"]["days"][1]
        self.edit(session, operation="add", day_id=day["id"], fields={"title": "Lunch with Asha at the old tree"})
        plan = self.save(session)
        self.assertClean(plan.itinerary, plan.planning_state)
        titles = [i["title"] for i in self.items(plan.itinerary)]
        self.assertIn("Lunch with Asha at the old tree", titles)
        self.assertIn("Sight in Yelagiri", titles)
        self.assertEqual({i["place_id"] for i in self.items(plan.itinerary) if i.get("name_hidden")}, {f"google:{i}" for i in (HILL, LAKE, FORT)})
        self.assertEqual((plan.destination, plan.itinerary["destination"], value(plan.planning_state, "budget")), ("Yelagiri", "Yelagiri", 30000))
        self.assertIn("Quartz Ridge", json.dumps(session.itinerary))

    def test_unedited_trip_keeps_a_labelled_estimate_and_the_car_toll_allowance(self):
        session = self.trip()
        before = session.itinerary["budget"]
        self.assertEqual(before["categories"]["Tolls"], 462)
        plan = self.save(session)
        self.assertClean(plan.itinerary, plan.planning_state)
        route, budget = plan.itinerary["route"], plan.itinerary["budget"]
        self.assertEqual((route["distance_km_one_way"], route["confidence"]), (160, "ESTIMATED"))
        self.assertIn("not a verified route", route["note"])
        self.assertEqual(self.items(plan.itinerary, "travel")[0]["duration"], "~3.8 hours per leg; estimate only")
        self.assertEqual(budget["categories"]["Tolls"], 400)
        self.assertEqual(budget["categories"]["Fuel"], before["categories"]["Fuel"])  # rupee amounts stay as saved
        self.assertEqual(budget["expected"], sum(budget["categories"].values()))
        self.assertEqual(budget["expected"], sum(day["estimated_cost"] for day in plan.itinerary["days"]))
        self.assertEqual(budget["low"], sum(line["low"] for line in budget["line_items"]))

    def test_a_multi_stop_trip_keeps_order_and_nights_without_google_legs(self):
        session = self.trip()
        town = {**deepcopy(session.candidates[0]), "editor_id": "stop-town"}
        coorg = {"name": "Coorg", "lat": 12.4244, "lon": 75.7382, "nightly": 1500, "stay": "Madikeri", "activities": ["Coffee-estate walk"], "issues": [],
                 "weather": {"summary": "Not checked"}, "editor_id": "stop-coorg"}
        session.itinerary = build_multi_stop_itinerary(session.state, [town, coorg])
        session.state["_itinerary_stops"] = fact([town, coorg])
        session.save()
        self.assertIn("(Google, tolls about INR 231.00)", self.items(session.itinerary, "travel")[0]["duration"])
        plan = self.save(session)
        self.assertClean(plan.itinerary, plan.planning_state)
        self.assertEqual([s["name"] for s in plan.itinerary["stops"]], ["Yelagiri", "Coorg"])
        self.assertEqual({leg["confidence"] for leg in plan.itinerary["route"]["legs"]}, {"ESTIMATED"})
        self.assertIn("km allowance", self.items(plan.itinerary, "travel")[0]["duration"])
        self.assertIn("Sight in Yelagiri", [i["title"] for i in self.items(plan.itinerary)])
        # Opening it brings the legs and names back into the chat only.
        self.age(session, days=1, minutes=1)
        self.assertClean(session.itinerary)
        _, dispatch = self.open(plan)
        self.assertEqual(run_research(dispatch.call_args.args[0])["status"], "ready")
        session.refresh_from_db()
        self.assertEqual({leg["confidence"] for leg in session.itinerary["route"]["legs"]}, {"PROVIDER"})
        self.assertIn("Quartz Ridge Lookout", [i["title"] for i in self.items(session.itinerary)])
        self.assertIn("(Google", self.items(session.itinerary, "travel")[0]["duration"])
        plan.refresh_from_db()
        self.assertClean(plan.itinerary, plan.planning_state)

    def test_exports_carry_no_google_content_and_link_to_the_place_instead(self):
        from alfred_ai.services.pdf_reader import Pdf
        plan = self.save(self.trip())
        with Pdf(itinerary_pdf(plan)) as document:
            text = "\n".join(document.text(page) for page in range(len(document)))
        self.assertClean(text)
        self.assertIn("Sight in Yelagiri", text)
        self.assertIn(HILL, text.replace("\n", ""))
        session_pk = plan.planning_session.pk
        calendar = itinerary_ics(plan, {"snapshot": calendar_choices(plan, session_pk)["snapshot"]}, session_pk)[0].decode().replace("\r\n ", "")
        self.assertClean(calendar)
        self.assertIn(f"query_place_id={HILL}", calendar)
        with self.assertRaisesMessage(ValidationError, "Google Maps positions may not be exported"):
            itinerary_gpx(plan)

    def test_everything_google_leaves_after_a_day_and_coordinates_after_thirty(self):
        session = self.trip()
        self.save(session)
        self.age(session, hours=23)
        self.assertIn("Quartz Ridge", json.dumps(session.itinerary))
        self.age(session, days=1, minutes=1)
        coordinates = ("12.5786", "78.6419")
        rows = [session.itinerary, session.candidates, session.state, list(TravelResearchSession.objects.values_list("result", "request", "summary", "changes")),
                list(VerifiedExternalInsight.objects.values_list("payload", flat=True)), list(UserDestinationHistory.objects.values_list("name", flat=True))]
        text = json.dumps(rows, default=str)
        self.assertEqual([word for word in CONTENT if word in text and word not in coordinates], [])
        self.assertClean(list(TravelResearchEvidence.objects.values_list("finding", "request_parameters")))
        place = session.candidates[0]
        self.assertEqual((place["lat"], place["lon"]), SPOTS[TOWN])  # Google allows 30 days for these
        self.age(session, days=29)
        self.assertEqual((session.candidates[0]["lat"], session.candidates[0]["lon"]), SPOTS[TOWN])
        self.age(session, days=30, minutes=1)
        self.assertIsNone(session.candidates[0]["lat"])
        self.assertClean(session.itinerary, session.candidates, session.state, list(TravelProviderRequest.objects.values_list("parameters", flat=True)))
        self.assertEqual(google_keep.purge(timezone.now() + timedelta(days=30, minutes=2)), 0)  # nothing left, and nothing rewritten each time

    def test_other_sources_and_the_offline_guide_are_left_alone(self):
        flights = {"provider": "google_flights", "category": "flights", "success": True, "payload": {"options": [{"fare": "7450"}]}}  # SerpApi, not Google Maps
        old = {"name": "Nandi Hills", "id": 1262, "lat": 13.37, "lon": 77.68, "geocoding_result": {"provider": "open_meteo", "success": True}}
        session = TravelPlanningSession.objects.create(user=self.user, candidates=[{"name": "Coorg", "lat": 12.4244, "lon": 75.7382, "flights_result": flights}, old],
                                                       itinerary={"places_result": {"provider": "google_places_nearby", "success": True, "payload": {"places": [{"id": "google:x", "name": "Quartz Ridge"}]}}})
        before = deepcopy(session.candidates)
        self.age(session, days=60)
        self.assertEqual(session.candidates, before)
        self.assertClean(session.itinerary)

    def test_undo_still_works_after_the_clean_up(self):
        session = self.trip()
        page = self.client.get(f"/api/mobility/planner/sessions/{session.pk}/").json()
        self.edit(session, operation="add", day_id=page["itinerary"]["days"][1]["id"], fields={"title": "Tea at the bus stand"})
        self.age(session, days=1, minutes=1)
        self.assertNotIn("Quartz Ridge", json.dumps([session.itinerary, session.state]))  # the undo history included
        page = self.client.get(f"/api/mobility/planner/sessions/{session.pk}/").json()
        self.assertTrue(page["itinerary_editor"]["can_undo"])
        # Loading Google's details again is not an edit either.
        self.assertEqual(run_research(session.research_runs.first().pk)["status"], "ready")
        self.edit(session, operation="undo")
        self.assertNotIn("Tea at the bus stand", [i["title"] for i in self.items(session.itinerary)])

    def test_a_sight_the_owner_renamed_keeps_their_words(self):
        session = self.trip()
        page = self.client.get(f"/api/mobility/planner/sessions/{session.pk}/").json()
        day = next(d for d in page["itinerary"]["days"] if any(i.get("place_id") for i in d["items"]))
        item = next(i for i in day["items"] if i.get("place_id"))
        self.edit(session, operation="update", day_id=day["id"], item_id=item["id"], fields={"title": "Sunrise spot", "period": item["period"]})
        plan = self.save(session)
        self.assertIn("Sunrise spot", [i["title"] for i in self.items(plan.itinerary)])

    def test_opening_reloads_once_quietly_and_changes_neither_the_saved_trip_nor_the_revision(self):
        session = self.trip()
        plan = self.save(session)
        self.age(session, days=1, minutes=1)
        revision, messages, saved = session.revision, TravelMessage.objects.count(), deepcopy(plan.itinerary)
        page, dispatch = self.open(plan)
        self.assertEqual([i["title"] for i in self.items(page["itinerary"])][:1], ["Sight in Yelagiri"])  # readable while it loads
        self.assertEqual(dispatch.call_count, 1)
        self.assertEqual(self.open(plan)[1].call_count, 0)  # already on its way
        self.assertEqual(run_research(dispatch.call_args.args[0])["status"], "ready")
        session.refresh_from_db()
        plan.refresh_from_db()
        self.assertIn("Quartz Ridge Lookout", [i["title"] for i in self.items(session.itinerary)])
        self.assertEqual(session.itinerary["route"]["distance_km_one_way"], 171.3)
        self.assertEqual((session.revision, session.status, TravelMessage.objects.count(), plan.itinerary), (revision, "planned", messages, saved))
        self.assertEqual(self.open(plan)[1].call_count, 0)  # Google's day has just started

    def test_a_trip_opened_after_coordinates_are_gone_finds_them_by_place_id(self):
        session = self.trip(start_in=40)
        plan = self.save(session)
        self.age(session, days=30, minutes=1)
        self.google.calls.clear()
        _, dispatch = self.open(plan)
        run_research(dispatch.call_args.args[0])
        session.refresh_from_db()
        self.assertEqual((session.candidates[0]["lat"], session.candidates[0]["lon"]), SPOTS[TOWN])
        self.assertNotIn("https://places.googleapis.com/v1/places:searchText", self.google.calls)  # the same place, not a new search

    def test_a_saved_trip_without_its_chat_reloads_into_a_new_one(self):
        session = self.trip()
        plan = self.save(session)
        session.delete()
        page, dispatch = self.open(plan)
        self.assertClean(page["itinerary"])
        self.assertEqual(run_research(dispatch.call_args.args[0])["status"], "ready")
        fresh = TravelPlanningSession.objects.get(pk=page["id"])
        self.assertIn("Quartz Ridge Lookout", [i["title"] for i in self.items(fresh.itinerary)])

    def test_a_finished_trip_reloads_only_its_sight_names(self):
        session = self.trip()
        plan = self.save(session)
        self.age(session, days=1, minutes=1)
        TravelPlan.objects.filter(pk=plan.pk).update(status="completed")
        self.google.calls.clear()
        _, dispatch = self.open(plan)
        run_research(dispatch.call_args.args[0])
        session.refresh_from_db()
        self.assertIn("Quartz Ridge Lookout", [i["title"] for i in self.items(session.itinerary)])
        self.assertEqual({url.rsplit("/", 1)[0] for url in self.google.calls}, {"https://places.googleapis.com/v1/places"})

    def test_without_google_the_trip_opens_with_estimates_and_does_not_keep_trying(self):
        session = self.trip()
        plan = self.save(session)
        self.age(session, days=1, minutes=1)
        with patch.dict(os.environ, {"TRAVEL_GOOGLE_MAPS_API_KEY": ""}):
            page, dispatch = self.open(plan)
            self.assertEqual(dispatch.call_count, 0)
        self.assertIn("not a verified route", page["itinerary"]["route"]["note"])
        self.google.down = True
        _, dispatch = self.open(plan)
        run_research(dispatch.call_args.args[0])
        session.refresh_from_db()
        self.assertEqual(session.status, "planned")
        self.assertIn("Sight in Yelagiri", [i["title"] for i in self.items(session.itinerary)])
        self.assertEqual(self.open(plan)[1].call_count, 0)  # tried within the hour
        TravelResearchSession.objects.update(created_at=self.now - timedelta(hours=2))
        self.assertEqual(self.open(plan)[1].call_count, 1)

    def test_an_older_trip_without_place_ids_is_matched_by_name(self):
        session = self.trip()
        for item in self.items(session.itinerary):
            item.pop("place_id", None)
        session.candidates[0].pop("activity_ids")
        session.save()
        plan = self.save(session)
        self.assertClean(plan.itinerary)
        self.assertEqual({i.get("place_id") for i in self.items(plan.itinerary)}, {f"google:{i}" for i in (HILL, LAKE, FORT)})

    def test_addresses_are_kept_for_one_owner_only_and_never_exported(self):
        plan = self.save(self.trip())
        self.assertGreater(google_keep.keep_addresses(plan.pk), 0)
        plan.refresh_from_db()
        session = plan.planning_session
        self.assertEqual(plan.planning_state["_itinerary_addresses"]["value"][HILL]["address"], ADDRESS)
        page = self.client.get(f"/api/mobility/planner/sessions/{session.pk}/").json()
        self.assertNotIn("_itinerary_addresses", page["state"])
        sight = next(i for i in self.items(page["itinerary"]) if i.get("place_id"))
        self.assertEqual(sight["address"], ADDRESS)
        self.assertIn("query_place_id=", sight["maps_url"])
        self.assertFalse(VerifiedExternalInsight.objects.filter(source_name="google_geocoding").exists())
        calendar = itinerary_ics(plan, {"snapshot": calendar_choices(plan, session.pk)["snapshot"]}, session.pk)[0].decode()
        self.assertNotIn("Synthetic Lake", calendar.replace("\r\n ", ""))
        self.google.calls.clear()
        self.assertEqual(google_keep.keep_addresses(plan.pk), 0)  # kept for good, so not asked again
        self.assertEqual(self.google.calls, [])
        other = get_user_model().objects.create_user("google-keep-other", password="Test12345!", city="Bengaluru")
        self.user = other
        theirs = self.save(self.trip())
        self.assertNotIn(ADDRESS, json.dumps([theirs.planning_state, theirs.itinerary]))
        # After 30 days the owner's own address book supplies the position.
        self.age(session, days=30, minutes=1)
        self.assertEqual((session.candidates[0]["lat"], session.candidates[0]["lon"]), SPOTS[TOWN])

    def test_a_trip_still_saves_when_the_geocoding_api_is_off(self):
        self.google.refuse = ("geocode.googleapis.com",)
        plan = self.save(self.trip())
        self.assertEqual(google_keep.keep_addresses(plan.pk), 0)
        self.assertEqual(len([url for url in self.google.calls if "geocode.googleapis.com" in url]), 1)  # one refusal is enough

    def test_suggestions_nobody_chose_leave_and_come_back_when_the_chat_is_opened(self):
        session = new_session(self.user)
        option = {"name": "Umber Gate Fort", "id": f"google:{FORT}", "lat": 12.6022, "lon": 78.6611, "source_freshness": "LIVE", "styles": [], "issues": [],
                  "discovery_result": {"provider": "google_destinations", "success": True, "retrieved_at": self.now.isoformat(), "payload": {"destinations": []}}}
        session.candidates = [option]
        session.state["_destination_pool"] = fact([deepcopy(option)])
        session.save()
        self.age(session, days=1, minutes=1)
        self.assertEqual((session.candidates, value(session.state, "_destination_pool")), ([], []))
        with patch("apps.mobility.services.travel_research.dispatch") as dispatch, self.captureOnCommitCallbacks(execute=True):
            self.client.get(f"/api/mobility/planner/sessions/{session.pk}/")
        self.assertEqual(dispatch.call_count, 1)


class OlderTripsTests(GoogleTrips, TransactionTestCase):
    """Outside a transaction, as the command runs: SQLite copies only committed data."""
    def test_an_older_trip_waits_for_the_owner_then_is_counted_backed_up_and_cleaned_once(self):
        session = self.trip()
        plan = self.old_plan(session)
        before, chat = deepcopy(plan.itinerary), deepcopy(session.itinerary)
        self.age(session, days=45)
        plan.refresh_from_db()
        self.assertEqual((plan.itinerary, session.itinerary), (before, chat))  # the timer touches neither the trip nor its chat
        out = StringIO()
        call_command("clean_saved_trips", stdout=out)
        counted = json.loads(out.getvalue())
        self.assertEqual((counted["trips"], counted["affected"], counted["cleaned"], counted["backup"]), (1, 1, False, ""))
        self.assertGreater(counted["sights_with_place_id"], 0)
        plan.refresh_from_db()
        self.assertEqual(plan.itinerary, before)
        with TemporaryDirectory(prefix="alfred-trip-backup-") as folder, patch.dict(os.environ, {"ALFRED_DATA_DIR": folder}):
            private_directory(folder)
            private_directory(Path(folder) / "artifacts")
            out = StringIO()
            call_command("clean_saved_trips", apply=True, stdout=out)
            done = json.loads(out.getvalue())
            copy = sqlite3.connect(done["backup"])
            try:
                self.assertIn("Quartz Ridge", copy.execute("SELECT itinerary FROM mobility_travelplan").fetchone()[0])
            finally:
                copy.close()
        plan.refresh_from_db()
        self.assertTrue(done["cleaned"])
        self.assertClean(plan.itinerary, plan.planning_state)
        self.assertEqual([len(day["items"]) for day in plan.itinerary["days"]], [len(day["items"]) for day in before["days"]])
        self.age(session, days=45)
        self.assertClean(session.itinerary)
        out = StringIO()
        call_command("clean_saved_trips", stdout=out)
        self.assertEqual(json.loads(out.getvalue())["affected"], 0)
