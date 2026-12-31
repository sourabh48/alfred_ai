"""L3-COMMUTE on the real Vehicles page. A synthetic scooter and fares; Google is faked."""
from unittest.mock import patch

from apps.mobility.models import BikeProfile
from apps.mobility.services.travel import trip_tools
from tests.test_l3_food_browser import L3Pages


class CommuteBrowserTests(L3Pages):
    def test_a_regular_trip_is_compared_with_a_fare_and_public_transport(self):
        scooter = BikeProfile.objects.create(user=self.owner, display_name="Synthetic <b>scooter</b>", model_name="S", vehicle_type="scooter")
        found = {"routes": [{"minutes": 45, "fare": {"amount": "25.00", "currency": "INR"}, "steps": [{"mode": "TRANSIT", "line": "M1", "vehicle": "Metro"}]}], "stale": False, "note": "Check the operator.", "attribution": "Powered by Google"}
        self.enterContext(patch.object(trip_tools, "transit", return_value=found))
        self.login()
        self.open("/bike-service/#tab-regular-trips")
        self.shows("commuteList", "No regular trip yet.")
        self.memory_click("#commuteSummary")
        self.fill(commuteName="To work", commuteVehicle=str(scooter.pk), commuteKm="10", commuteTimes="20", commuteMinutes="30", commuteTolls="0", commuteParking="2000", commuteWear="1")
        self.memory_click("#commuteForm button[type=submit]")
        self.shows("commuteList", "Synthetic <b>scooter</b>: at least ₹2,400.00 a month")
        self.memory_click('#commuteList [data-commute="fare"]')
        self.fill(fareAmount="40", fareMode="bus", fareSource="Synthetic ticket")
        self.browser.execute_script("document.querySelector('#fareCard details').open=true")
        self.fill(transitFrom="Synthetic Road", transitTo="Synthetic Park")
        self.memory_click("#commuteTransit button[type=submit]")
        self.shows("transitResult", "M1: ₹25.00 one way, ₹1,000.00 a month")
        self.audit("commute")
        self.memory_click("#fareForm button[type=submit]")
        self.shows("commuteList", "Bus costs less: at least ₹800.00 a month less than your own vehicle.")
        for _ in range(2):
            self.memory_click('#commuteList [data-commute="remove_trip"]')
        self.shows("commuteList", "No regular trip yet.")


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(CommuteBrowserTests)
