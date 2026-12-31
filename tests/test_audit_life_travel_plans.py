"""Audit 2026-12-30: trip dates (TRAVEL-03, 04), budget edits (05, 07, 13), vehicle (08, 14), forecast, alert and toll wording (09-12), L9 and L10."""
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from apps.mobility.models import BikeProfile, BikeServiceRecord, TravelPlan
from apps.mobility.services.travel_advisor import travel_advisor
from apps.mobility.services.travel_conversation import extract, new_session, save_plan, send_message, vehicle_state
from apps.mobility.services.travel_discovery import fact, value
from apps.mobility.services.travel_itinerary import build_itinerary, edit_itinerary, hours_text, legs_tolls
from apps.mobility.services.travel.costs import calculate_budget
from apps.mobility.services.travel.proactive import next_steps
from apps.mobility.services.travel.providers import safety
from apps.mobility.services.travel.providers.base import ProviderError
from apps.mobility.services.travel.providers.flight_status import AeroDataBoxStatus
from apps.mobility.services.travel.providers.routing import GoogleRoutes
from apps.mobility.services.travel.trip_tools import planned_km
from tests import test_travel_planner as planner
from tests.test_travel_sachet import feed

TODAY = date(2026, 12, 1)
PLACE = {"name": "Coorg", "nightly": 1000, "distance_km": 250, "travel_hours": 6, "activities": ["Abbey Falls", "Raja's Seat", "Dubare"], "stay": "Homestay",
         "weather": {"summary": "Not checked"}, "sources": [], "issues": []}


class TripDateTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch("apps.mobility.services.travel_conversation.timezone.localdate", return_value=TODAY))

    def dates(self, text, state=None, reading=None):
        state, notes = extract(state or {}, text, reading)
        return tuple(value(state, key) for key in ("available_start_date", "available_end_date", "trip_duration")), state, notes

    def test_a_year_after_a_range_over_new_year_belongs_to_the_end(self):
        for text, start, end, days in (
                ("30 Dec to 2 Jan 2027", "2026-12-30", "2027-01-02", 4), ("Dec 30 to Jan 2, 2027", "2026-12-30", "2027-01-02", 4),
                ("30 Dec 2026 to 2 Jan 2027", "2026-12-30", "2027-01-02", 4), ("30 Dec 2026 to 2 Jan", "2026-12-30", "2027-01-02", 4),
                ("30 Dec to 2 Jan", "2026-12-30", "2027-01-02", 4), ("24 Dec to 27 Dec", "2026-12-24", "2026-12-27", 4), ("10-12 Jan 2027", "2027-01-10", "2027-01-12", 3),
                ("5 March to 8 March", "2027-03-05", "2027-03-08", 4)):  # March 2026 is over, so it is next year's
            with self.subTest(text=text):
                self.assertEqual(self.dates(text)[0], (start, end, days))

    def test_dates_that_can_mean_two_days_stay_unknown(self):
        for text in ("24/12", "from 5/6 to 7/6", "around 24 Dec"):
            with self.subTest(text=text):
                self.assertEqual(self.dates(text)[0], (None, None, None))

    def test_a_new_length_moves_the_last_day(self):
        _, state, _ = self.dates("10-12 Jan 2027")
        # 10 January and 5 days: 10, 11, 12, 13, 14.
        for text, reading, end, days in (("make it 5 days", None, "2027-01-14", 5), ("add one day", None, "2027-01-13", 4), ("a little longer", {"trip_duration": 6}, "2027-01-15", 6),
                                         ("somewhere cool", None, "2027-01-12", 3), ("12 Jan to 15 Jan 2027", None, "2027-01-15", 4)):
            with self.subTest(text=text):
                self.assertEqual(self.dates(text, state, reading)[0][1:], (end, days))
        inferred = self.dates("10-12 Jan")[1]
        longer = self.dates("make it 5 days", inferred)[1]
        self.assertFalse(longer["available_end_date"]["confirmed_by_user"])  # its year is still ALFRED's guess, like the start's

    def test_a_couple_of_days_is_not_two_people(self):
        self.assertIsNone(value(self.dates("Coorg for a couple of days")[1], "number_of_travelers"))
        self.assertEqual(value(self.dates("a couple trip to Coorg")[1], "number_of_travelers"), 2)


class ItineraryEditTests(SimpleTestCase):
    def state(self, **more):
        values = {"trip_duration": 3, "number_of_travelers": 2, "origin": "Bengaluru", "transport_mode": "ride", **more}
        return {key: fact(found) for key, found in values.items()}

    def test_a_paid_stay_is_never_cut(self):
        state = self.state(stay_booked=True, booked_stay_cost=10000)
        plan = build_itinerary(state, PLACE)
        self.assertEqual(plan["budget"]["categories"]["Stay"], 10000)
        edited, reply = edit_itinerary(plan, "Reduce the budget", state)
        self.assertEqual((edited or plan)["budget"]["categories"]["Stay"], 10000)
        self.assertIn("already booked", reply)

    def test_a_stated_budget_changes_the_target_only(self):
        state = self.state()
        plan = build_itinerary(state, PLACE)
        expected, stay = plan["budget"]["expected"], plan["budget"]["categories"]["Stay"]
        state["budget"], state["budget_scope"] = fact(5000), fact("per_person")
        edited, reply = edit_itinerary(plan, "Budget ₹5,000 each", state)
        self.assertEqual((edited["budget"]["expected"], edited["budget"]["categories"]["Stay"]), (expected, stay))
        self.assertEqual((edited["budget"]["target"], edited["budget"]["over_budget"]), (10000, expected - 10000))  # 5,000 x 2 people
        self.assertIn("₹10,000", reply)
        cut, _ = edit_itinerary(edited, "Make it cheaper", state)
        # One room for two nights at 1,000 is 2,000; 25% off is 1,500 (the floor is 600 x 2 = 1,200).
        self.assertEqual((stay, cut["budget"]["categories"]["Stay"]), (2000, 1500))

    def test_a_later_start_changes_only_the_day_named(self):
        plan = build_itinerary(self.state(), PLACE)
        first = deepcopy(plan["days"][0])
        edited, reply = edit_itinerary(plan, "Make day 3 start at 8", self.state())
        self.assertEqual(edited["days"][0], first)
        self.assertIn("After 08:00", edited["days"][2]["items"][0]["period"])
        self.assertIn("Updated day 3", reply)
        self.assertIsNone(edit_itinerary(plan, "Make day 2 start at 8", self.state())[0])  # day 2 has no journey to move

    def test_breaks_are_not_counted_twice(self):
        self.assertNotIn("plus breaks", hours_text(6.5))  # the 6.5 hours already hold them; the plan lists its breaks separately


class TollVehicleAndForecastWordTests(SimpleTestCase):
    def test_known_leg_tolls_are_kept_as_at_least(self):
        known = lambda amount: {"tolls": {"status": "estimated", "amount": amount, "currency": "INR"}}
        state = {"transport_mode": fact("roadtrip"), "trip_duration": fact(3)}
        tolls = legs_tolls([known("600"), known("700"), {"tolls": {"status": "not_reported"}}])
        budget = calculate_budget(state, {"route_tolls": tolls}, route_distance_km=500)
        self.assertEqual(budget["categories"]["Tolls"], 1300)  # 600 + 700
        self.assertIn("at least", next(item["formula"] for item in budget["line_items"] if item["category"] == "Tolls"))
        self.assertIsNone(legs_tolls([{"tolls": {"status": "not_reported"}}, {}]))
        self.assertEqual(legs_tolls([known("600"), known("700")])["status"], "estimated")

    def test_an_electric_vehicle_burns_no_petrol(self):
        state = {"transport_mode": fact("ride"), "trip_duration": fact(3), "vehicle_electric": fact(True)}
        budget = calculate_budget(state, {"distance_km": 300})
        self.assertEqual(budget["categories"]["Fuel"], 0)
        self.assertIn("Charging is not included", " ".join(budget["assumptions"]))

    def test_no_road_between_two_places_does_not_block_the_next_question(self):
        with self.assertRaises(ProviderError) as road:
            GoogleRoutes().normalize({"routes": []}, {"mode": "ride"})
        with self.assertRaises(ProviderError) as flight:
            AeroDataBoxStatus().normalize([], {"number": "6E123", "date": "2026-12-20"})
        with self.assertRaises(ProviderError) as air:
            safety.GoogleAirQuality().normalize({}, {})
        self.assertEqual([(found.exception.code, found.exception.retry_after) for found in (road, flight, air)],
                         [("no_route", 1), ("flight_not_found", 1), ("no_air_quality_index", 1)])

    def test_the_forecast_is_named_only_when_there_is_one(self):
        none = travel_advisor._feasibility_message(2000, travel_advisor._empty_weather(), "roadtrip", 4)["reasons"]
        self.assertNotIn("forecast look", " ".join(none))
        self.assertIn("not been checked", " ".join(none))
        live = travel_advisor._feasibility_message(2000, {"status": "live"}, "roadtrip", 4)["reasons"]
        self.assertIn("forecast", " ".join(live))
        self.assertNotIn("udget", " ".join(travel_advisor._feasibility_message(0, {"status": "live"}, "roadtrip", 4)["reasons"]))

    def test_dates_outside_the_forecast_are_not_called_an_outage(self):
        today = timezone.localdate()
        with patch("apps.mobility.services.travel_advisor.verified_intelligence.weather_snapshot", side_effect=AssertionError("must not be asked")):
            for start, end in ((8, 12), (12, 14), (40, 43)):
                found = travel_advisor._weather({"latitude": 12, "longitude": 75}, today + timedelta(days=start), today + timedelta(days=end), [])
                # The last day is day 12: ten days' forecast (today and nine more) reaches it 9 days before.
                self.assertEqual(found["status"], "seasonal_only")
                self.assertIn(f"{today + timedelta(days=end - 9):%d %b %Y}", found["summary"])

    def test_a_ride_there_and_back_is_compared_with_both_ways(self):
        self.assertEqual(planned_km(SimpleNamespace(itinerary={"route": {"distance_km_one_way": 250}})), 500)
        self.assertEqual(planned_km(SimpleNamespace(itinerary={"route": {"distance_km_one_way": None, "distance_km_total": 640}})), 640)


class SavedTripTests(planner.TravelPlannerTests):
    """Reuses the planner's isolated setup; its own tests are not run twice."""

    def test_a_per_person_budget_is_saved_for_the_whole_trip(self):
        session = self.chosen()
        session = send_message(session.id, self.user, "4 people, budget 12000 per person")
        plan = save_plan(session)
        self.assertEqual(plan.budget, 48000)  # 12,000 x 4
        session.delete()  # one conversation a plan
        plan.refresh_from_db()
        again = new_session(self.user, plan)
        self.assertEqual((value(again.state, "budget"), value(again.state, "budget_scope")), (12000, "per_person"))  # still 48,000, not 192,000
        plan.budget = 60000
        plan.save()
        again.delete()
        plan.refresh_from_db()
        changed = new_session(self.user, plan)
        self.assertEqual((value(changed.state, "budget"), value(changed.state, "budget_scope")), (60000, "whole_trip"))

    def test_a_new_budget_or_vehicle_keeps_the_edited_days(self):
        session = self.chosen()
        session = send_message(session.id, self.user, "Make day 2 relaxed")
        plan = save_plan(session)
        titles = [[item["title"] for item in day["items"]] for day in plan.itinerary["days"]]
        bike = BikeProfile.objects.create(user=self.user, display_name="Thirsty", model_name="Thirsty", expected_mileage_kmpl=20, is_primary=False)
        for change in ({"budget": "9000"}, {"vehicle_profile": bike.pk}):
            with self.subTest(change=change):
                response = self.client.patch(f"/api/mobility/travel-plans/{plan.pk}/", change, content_type="application/json")
                self.assertEqual(response.status_code, 200, response.content)
                plan.refresh_from_db(); session.refresh_from_db()
                for itinerary in (plan.itinerary, session.itinerary):
                    self.assertEqual([[item["title"] for item in day["items"]] for day in itinerary["days"]], titles)
                    self.assertEqual(itinerary["budget"]["target"], 9000)
                    self.assertEqual(sum(itinerary["budget"]["categories"].values()), itinerary["budget"]["expected"])
                    self.assertEqual(sum(day["estimated_cost"] for day in itinerary["days"]), itinerary["budget"]["expected"])
        fuel = next(item for item in plan.itinerary["budget"]["line_items"] if item["category"] == "Fuel")
        self.assertIn("÷ 20", fuel["formula"])
        self.assertEqual(plan.itinerary["bike"]["profile"], "Thirsty")

    def test_a_plan_without_its_distance_keeps_the_fuel_it_had(self):
        session = self.chosen()
        plan = save_plan(session)
        session.refresh_from_db()
        fuel = session.itinerary["budget"]["categories"]["Fuel"]
        expected = session.itinerary["budget"]["expected"]
        session.itinerary["route"].update(distance_km_one_way=None, distance_km_total=None)  # what a manual edit of the days leaves
        session.save()
        bike = BikeProfile.objects.create(user=self.user, display_name="Thirsty", model_name="Thirsty", expected_mileage_kmpl=20, is_primary=False)
        for change in ({"budget": "1000"}, {"vehicle_profile": bike.pk}):  # nobody knows the distance, so no 250 km is made up
            with self.subTest(change=change):
                response = self.client.patch(f"/api/mobility/travel-plans/{plan.pk}/", change, content_type="application/json")
                self.assertEqual(response.status_code, 200, response.content)
                session.refresh_from_db()
                budget = session.itinerary["budget"]
                self.assertEqual((budget["categories"]["Fuel"], budget["expected"], budget["target"], budget["over_budget"]), (fuel, expected, 1000, expected - 1000))

    def test_a_vehicle_that_does_not_fit_the_transport_is_dropped(self):
        BikeProfile.objects.create(user=self.user, display_name="Shine", model_name="Shine", vehicle_type="motorcycle", expected_mileage_kmpl=55, fuel_tank_capacity_l=10, is_primary=True)
        session = new_session(self.user)
        session.state["transport_mode"] = fact("ride")
        vehicle_state(session)
        self.assertEqual(value(session.state, "vehicle_mileage"), 55)
        session.state["transport_mode"] = fact("roadtrip")
        vehicle_state(session)
        for key in ("vehicle_profile", "vehicle_mileage", "vehicle_name", "vehicle_tank_litres", "vehicle_condition"):
            self.assertNotIn(key, session.state)
        car = BikeProfile.objects.create(user=self.user, display_name="Nexon EV", model_name="Nexon EV", vehicle_type="car", fuel_type="electric", is_primary=False)
        session.state["vehicle_profile"] = fact(car.pk)
        vehicle_state(session)
        self.assertTrue(value(session.state, "vehicle_electric"))

    def test_advice_is_about_the_chosen_vehicle(self):
        first = BikeProfile.objects.create(user=self.user, display_name="Shine", model_name="Shine", is_primary=True)
        second = BikeProfile.objects.create(user=self.user, display_name="Classic", model_name="Classic", is_primary=False)
        for bike, due in ((first, date(2027, 2, 1)), (second, date(2027, 6, 1))):
            BikeServiceRecord.objects.create(user=self.user, bike_profile=bike, bike_name=bike.display_name, service_date=date(2026, 6, 1), next_service_date=due)
        for bike, due in ((second, "2027-06-01"), (first, "2027-02-01")):
            advice = travel_advisor.build_advice(self.user, "", self.today, self.today, 0, "ride", bike)["bike_readiness"]
            self.assertEqual((advice["bike_name"], str(advice["next_service_date"])), (bike.display_name, due))

    def test_a_small_budget_is_not_told_a_900_rupee_room_fits(self):
        # 3,000 for 5 days is 600 a day; 42% of that is 252 a night.
        advice = travel_advisor._stay_advice(self.user, 600, 5)
        self.assertEqual(advice["recommended_room_cap"], 252)
        self.assertIn("less than", advice["notes"])
        self.assertEqual(travel_advisor._stay_advice(self.user, 5000, 5)["recommended_room_cap"], 2100)

    def test_trip_steps_open_the_forecast_only_when_the_last_day_is_inside(self):
        plan = TravelPlan.objects.create(user=self.user, title="Coorg", destination="Coorg", status="planned", start_date=self.today + timedelta(days=8),
                                         end_date=self.today + timedelta(days=12))
        step = next(step for step in next_steps(plan, self.today) if step["kind"] == "weather")
        self.assertIn(f"{self.today + timedelta(days=3):%d %b %Y}", step["detail"])
        self.assertNotIn("inside the forecast", step["detail"])

    def test_more_alerts_than_alfred_reads_are_not_hidden(self):
        point = {"features": [{"geometry": {"coordinates": [75.74, 12.42]}, "properties": {"kind": "overnight"}}]}
        plan = TravelPlan.objects.create(user=self.user, title="Coorg", destination="Coorg", status="planned", start_date=self.today + timedelta(days=1),
                                         end_date=self.today + timedelta(days=2), itinerary={"map": point})
        from xml.etree import ElementTree
        for listed, told in ((6, False), (7, True)):
            xml = lambda url, params=None: ElementTree.fromstring(feed(*range(1, listed + 1)) if "rss" in url else "<alert><status>Test</status></alert>")
            with self.subTest(listed=listed), patch.object(safety, "_xml", xml):
                raw, _ = safety.SachetAlerts().fetch({"latitude": 12.42, "longitude": 75.74, "state": "Karnataka"})
                with patch("apps.mobility.services.travel.cache.query", return_value=SimpleNamespace(success=True, payload={**raw, "aqi": 100}, retrieved_at="")):
                    text = " ".join(step["detail"] for step in next_steps(plan, self.today) if step["kind"] == "official_alert")
                self.assertEqual("1 more" in text, told)


for name in [name for name in dir(planner.TravelPlannerTests) if name.startswith("test_")]:
    setattr(SavedTripTests, name, None)
