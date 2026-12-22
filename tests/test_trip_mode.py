"""APP2-010: trip mode shows today's plan, the next leg and nearby stops only while a trip is under way and the person
turned it on; the phone's position lives only in memory (latest one), and nothing about it is saved."""
from datetime import date, timedelta
from unittest.mock import patch

from apps.integrations.models import VerifiedExternalInsight
from apps.mobility.models import TravelPlan, TravelProviderRequest
from apps.mobility.services.travel.providers.places import GooglePlacesNearby
from apps.mobility.services.travel.providers.routing import GoogleRouteMatrix
from alfred_ai.services import trip_mode
from tests.test_mobile_devices import PhoneCase

TODAY = date(2027, 2, 10)
PLACES = {"places": [
    {"id": "f1", "displayName": {"text": "Synthetic Fuel Near"}, "location": {"latitude": 27.59, "longitude": 91.87},
     "primaryType": "gas_station", "googleMapsUri": "https://maps.google.com/?cid=1"},
    {"id": "f2", "displayName": {"text": "Synthetic Fuel Far"}, "location": {"latitude": 27.70, "longitude": 91.87},
     "primaryType": "gas_station", "googleMapsUri": "https://maps.google.com/?cid=2"},
    {"id": "r1", "displayName": {"text": "Synthetic Dhaba"}, "location": {"latitude": 27.60, "longitude": 91.88},
     "primaryType": "restaurant", "googleMapsUri": "https://maps.google.com/?cid=3"},
    {"id": "t1", "displayName": {"text": "Synthetic Rest Stop"}, "location": {"latitude": 27.61, "longitude": 91.86},
     "primaryType": "rest_stop", "googleMapsUri": "https://maps.google.com/?cid=4"}]}
# Google found roads to the first three stops only (the order is fuel, rest, food); the dhaba keeps its straight-line distance.
MATRIX = [{"originIndex": 0, "destinationIndex": 0, "distanceMeters": 3400, "condition": "ROUTE_EXISTS"},
          {"originIndex": 0, "destinationIndex": 1, "distanceMeters": 15800, "condition": "ROUTE_EXISTS"},
          {"originIndex": 0, "destinationIndex": 2, "distanceMeters": 5100, "condition": "ROUTE_EXISTS"},
          {"originIndex": 0, "destinationIndex": 3, "condition": "ROUTE_NOT_FOUND"}]


class TripModeTests(PhoneCase):
    def setUp(self):
        super().setUp()
        itinerary = {"days": [
            {"day": 1, "date": "2027-02-09", "title": "Arrive in Dirang", "items": [{"title": "Guwahati → Dirang", "type": "travel"}]},
            {"day": 2, "date": "2027-02-10", "title": "Explore Dirang", "items": [{"title": "Dirang monastery", "type": "activity"}]},
            {"day": 3, "date": "2027-02-11", "title": "Arrive in Tawang", "items": [
                {"title": "Dirang → Tawang", "type": "travel", "duration": "About 140 km, 5 hours", "period": "Travel in daylight"}]}],
            "weather": {"summary": "Cold and clear"}}
        self.plan = TravelPlan.objects.create(user=self.owner, title="Synthetic Tawang ride", destination="Tawang", status="confirmed",
                                              start_date=TODAY - timedelta(days=1), end_date=TODAY + timedelta(days=1), itinerary=itinerary)
        _, started, secret, _, _ = self.pair()
        self.access = self.finish(started, secret)["access"]
        self.enterContext(patch("django.utils.timezone.localdate", return_value=TODAY))
        self.enterContext(patch.object(GooglePlacesNearby, "unavailable_reason", return_value=""))
        self.fetch = self.enterContext(patch.object(GooglePlacesNearby, "fetch", return_value=(PLACES, "hash")))  # request_json's pair
        self.enterContext(patch.object(GoogleRouteMatrix, "unavailable_reason", return_value=""))
        self.matrix = self.enterContext(patch.object(GoogleRouteMatrix, "fetch", return_value=(MATRIX, "hash")))
        self.addCleanup(trip_mode._on.clear)

    def trip(self, **body):
        return self.edge("POST", "/api/m/trip/", body, token=self.access)

    def test_a_trip_day_shows_the_next_leg_and_the_nearest_stops_without_saving_the_position(self):
        card = self.trip(action="show").json()
        self.assertEqual((card["active"], card["on"], card["day"], card["plan"]), (True, False, "Day 2: Explore Dirang", ["Dirang monastery"]))
        self.assertEqual(card["next_leg"], "Next ride on 2027-02-11: Dirang → Tawang")
        self.assertIn("No current forecast", card["weather"])  # a summary with no live check is not shown as current
        self.assertEqual(self.trip(action="where", lat=27.58, lon=91.86).status_code, 409)  # off: no location taken
        self.assertEqual(self.trip(action="on").json()["on"], True)
        card = self.trip(action="where", lat=27.58, lon=91.86).json()
        self.assertEqual([(s["kind"], s["name"], s["km"], s["road"]) for s in card["stops"]],
                         [("Fuel", "Synthetic Fuel Near", 3.4, True), ("Fuel", "Synthetic Fuel Far", 15.8, True),
                          ("Rest stop or toilet", "Synthetic Rest Stop", 5.1, True), ("Food", "Synthetic Dhaba", 3.0, False)])
        self.assertIn("straight-line otherwise", card["stops_note"])
        sent = self.matrix.call_args.args[0]
        self.assertEqual((sent["mode"], len(sent["ends"])), ("ride", 4))  # one matrix call for every stop, the trip's own mode
        self.assertEqual(self.trip(action="where", lat=27.581, lon=91.861).status_code, 200)  # moved under 5 km: no new call
        self.fetch.assert_called_once()
        self.assertEqual(trip_mode._on[self.owner.pk]["position"], (27.581, 91.861))  # only the latest one
        self.matrix.assert_called_once()
        calls = list(TravelProviderRequest.objects.order_by("id"))
        self.assertEqual([(c.provider, c.parameters) for c in calls], [("google_places_nearby", {}), ("google_route_matrix", {})])  # counted without where the phone was
        self.assertFalse(VerifiedExternalInsight.objects.exists())
        self.assertNotIn("27.58", str(list(TravelProviderRequest.objects.values())))
        self.assertEqual(self.trip(action="off").json()["on"], False)
        self.assertNotIn(self.owner.pk, trip_mode._on)
        self.assertEqual(self.trip(action="where", lat=27.58, lon=91.86).status_code, 409)

    def test_a_riding_day_shows_todays_leg_and_trip_mode_needs_a_trip_under_way(self):
        with patch("django.utils.timezone.localdate", return_value=TODAY + timedelta(days=1)):
            card = self.trip(action="show").json()
        self.assertEqual(card["next_leg"], "Today: Dirang → Tawang. About 140 km, 5 hours Travel in daylight")
        self.assertEqual(self.trip(action="where", lat=91, lon=0).status_code, 400)
        self.assertEqual(self.trip(action="where", lat="27", lon=91).status_code, 400)
        self.trip(action="on")
        self.plan.status = "cancelled"
        self.plan.save()
        self.assertEqual(self.trip(action="show").json(), {"active": False, "on": False,
                                                          "message": "Trip mode works only while one of your saved trips is under way."})
        self.assertNotIn(self.owner.pk, trip_mode._on)  # the trip ended, so trip mode did too
        self.assertEqual(self.trip(action="on").status_code, 409)
        self.fetch.assert_not_called()

    def test_stops_keep_straight_line_distances_when_google_routes_fails(self):
        self.matrix.side_effect = RuntimeError("outage")
        self.trip(action="on")
        card = self.trip(action="where", lat=27.58, lon=91.86).json()
        self.assertEqual(len(card["stops"]), 4)
        self.assertFalse(any(s["road"] for s in card["stops"]))
        self.assertEqual(card["stops_note"], "Powered by Google. Straight-line distance; hours as listed on Google Maps.")
        self.assertEqual(list(TravelProviderRequest.objects.values_list("status", flat=True).order_by("id")), ["ok", "failed"])
