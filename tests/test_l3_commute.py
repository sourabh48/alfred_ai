"""ALFRED 3.0 commute costs (L3-COMMUTE). A synthetic scooter, fares and roads, worked out by hand."""
from datetime import date
from unittest.mock import patch

from apps.ml_engine.services import commute, household
from apps.mobility.models import BikeProfile, BikeServiceRecord, FuelRefillLog
from apps.mobility.services.travel import trip_tools
from tests.test_l3_shopping import VaultCase


def fare(identity, **fields):
    return {"id": identity, "mode": "bus", "fare": "40", "per": "ride", "on": "2027-02-20", "source": "Synthetic ticket", "minutes": "50", **fields}


class CommuteTests(VaultCase):
    url = "/api/ai/commute/"

    def setUp(self):
        super().setUp()
        self.scooter = BikeProfile.objects.create(user=self.owner, display_name="Synthetic scooter", model_name="S", vehicle_type="scooter")

    def trip(self, **fields):
        return {"name": "To work", "vehicle": str(self.scooter.pk), "km": "10", "times": "20", "minutes": "30", "tolls": "30", "parking": "500", "wear": "", "currency": "INR", **fields}

    def ridden(self):
        mine = dict(user=self.owner, bike_profile=self.scooter, bike_name="Synthetic scooter")
        for day, cost in ((1, 900), (20, 1050)):
            FuelRefillLog.objects.create(refill_date=date(2027, 1, day), trip_meter_km=400, fuel_liters=10, total_cost=cost, odometer_km=12500 if day == 20 else 12100, **mine)
        BikeServiceRecord.objects.create(service_date=date(2026, 1, 1), odometer_km=10000, cost=900, **mine)
        BikeServiceRecord.objects.create(service_date=date(2026, 9, 1), odometer_km=12000, cost=1000, **mine)
        BikeServiceRecord.objects.create(service_date=date(2026, 9, 2), odometer_km=12001, cost=5000, service_type="accessory", **mine)

    def save(self, **fields):
        return self.send("save_trip", self.trip(**fields))["trips"][0]

    def test_a_month_on_the_own_vehicle_against_fares(self):
        self.ridden(); row = self.save()
        # 10 km x 2 x 20 = 400 km. Fuel: 800 km on 20 litres is 40 km a litre at 105 = 2.625 a km = 1050. Wear: 1000 over 2500 km = 0.4 a km = 160.
        self.assertEqual((row["km_month"], [part["text"] for part in row["parts"]], row["own_text"], row["own_time"]), ("400", ["₹1,050.00", "₹160.00", "₹600.00", "₹500.00"], "₹2,310.00", "20 hours a month"))
        self.assertEqual(row["parts"][0]["how"], "₹105.00 a litre at your refill on 20 Jan 2027, and 40.0 km a litre over your last 2 full tanks")
        self.send("save_fare", fare(row["id"], mode="cab", fare="150", on="2026-11-30"))
        shown = self.send("save_fare", fare(row["id"]))["trips"][0]
        self.assertEqual([(option["name"], option["text"], option["time"], option["stale"]) for option in shown["options"]], [("Bus", "₹1,600.00", "33.3 hours a month", False), ("Cab", "₹6,000.00", "33.3 hours a month", True)])
        self.assertEqual(shown["verdict"], "Bus costs less: ₹710.00 a month less than your own vehicle.")
        shown = self.send("remove_fare", {"id": row["id"], "fare": shown["options"][0]["id"]})["trips"][0]
        self.assertEqual(shown["verdict"], "Your own vehicle costs less: ₹3,690.00 a month less than cab.")
        shown = self.send("save_fare", fare(row["id"], mode="metro", fare="2310", per="month"))["trips"][0]
        self.assertEqual(shown["verdict"], "Metro costs the same as your own vehicle.")

    def test_what_is_not_known_is_named_and_decides_nothing_it_cannot(self):
        row = self.save(tolls="")
        self.assertEqual((row["own_text"], row["missing"]), ("at least ₹500.00", ["Fuel", "Wear, service and repairs", "Tolls"]))
        shown = self.send("save_fare", fare(row["id"]))["trips"][0]
        self.assertEqual(shown["verdict"], "ALFRED cannot say which costs less until it knows: fuel, wear, service and repairs, tolls.")
        self.ridden()  # 1050 + 160 + 500 = 1710 and no tolls: a bus for 1600 is cheaper whatever they are
        self.assertEqual(self.client.get(self.url).json()["trips"][0]["verdict"], "Bus costs less: at least ₹110.00 a month less than your own vehicle.")
        shown = self.send("save_trip", {"id": row["id"], **self.trip(tolls="0", parking="0", wear="1.25")})["trips"][0]
        self.assertEqual(([part["text"] for part in shown["parts"]], shown["own_text"], len(shown["options"])), (["₹1,050.00", "₹500.00", "₹0.00", "₹0.00"], "₹1,550.00", 1))

    def test_a_repair_without_a_reading_counts_by_its_day_and_one_without_a_cost_makes_it_at_least(self):
        self.ridden(); self.save()
        mine = dict(user=self.owner, bike_profile=self.scooter, bike_name="Synthetic scooter")
        BikeServiceRecord.objects.create(service_date=date(2026, 10, 1), cost=6000, **mine)
        BikeServiceRecord.objects.create(service_date=date(2025, 10, 1), cost=4000, **mine)  # before the first reading
        shown = lambda: self.client.get(self.url).json()["trips"][0]
        row = shown()  # (1,000 + 6,000) / 2,500 km x 400 km = 1,120; with 1,050 + 600 + 500
        self.assertEqual((row["parts"][1]["text"], row["own_text"], row["missing"]), ("₹1,120.00", "₹3,270.00", []))
        BikeServiceRecord.objects.create(service_date=date(2026, 11, 1), odometer_km=12200, **mine)
        row = shown()
        self.assertEqual((row["parts"][1]["text"], row["own_text"], row["missing"]), ("at least ₹1,120.00", "at least ₹3,270.00", ["the cost of 1 service"]))
        self.assertIn("not counting 1 without a cost in this currency", row["parts"][1]["how"])
        shown = self.send("save_fare", fare(row["id"], fare="100"))["trips"][0]  # 4,000 a month
        self.assertEqual(shown["verdict"], "ALFRED cannot say which costs less until it knows: the cost of 1 service.")

    def test_records_of_another_vehicle_or_currency_are_not_used(self):
        self.ridden()
        car = BikeProfile.objects.create(user=self.owner, display_name="Synthetic car", model_name="C", vehicle_type="car")
        self.assertEqual(self.save(vehicle=str(car.pk))["missing"], ["Fuel", "Wear, service and repairs"])
        FuelRefillLog.objects.update(currency="USD")
        row = next(row for row in self.send("save_trip", self.trip(name="By scooter"))["trips"] if row["name"] == "By scooter")
        self.assertEqual(row["missing"], ["Fuel"])
        self.scooter.delete()
        row = next(row for row in self.client.get(self.url).json()["trips"] if row["name"] == "By scooter")
        self.assertEqual((row["vehicle_name"], row["missing"]), ("", ["Fuel", "Wear, service and repairs"]))

    def test_googles_answer_is_worked_out_for_one_look_and_not_saved(self):
        row = self.save(); before = household.load(self.owner)
        step = {"mode": "TRANSIT", "line": "M1", "vehicle": "Metro"}
        routes = [{"minutes": 45, "fare": {"amount": "25.00", "currency": "INR"}, "steps": [{"mode": "WALK"}, step]}, {"minutes": 50, "fare": None, "steps": [step]}, {"minutes": 40, "fare": {"amount": "2.00", "currency": "USD"}, "steps": [step]}]
        with patch.object(trip_tools, "transit", return_value={"routes": routes, "stale": False, "note": "Check the operator.", "attribution": "Powered by Google"}) as asked:
            found = self.client.post(self.url + "transit/", {"id": row["id"], "origin": "Synthetic Road", "destination": "Synthetic Park"}, content_type="application/json").json()
        self.assertEqual(asked.call_args.args, ("Synthetic Road", "Synthetic Park"))
        self.assertEqual([route["cost"] for route in found["routes"]], ["₹25.00 one way, ₹1,000.00 a month", "Google gives no fare", "$2.00 one way, in another currency than this trip, so no month is worked out"])
        self.assertEqual((found["routes"][0]["time"], found["on"]), ("30 hours a month", "2027-03-01"))
        self.assertEqual(household.load(self.owner), before)
        with patch.object(trip_tools, "transit", side_effect=ValueError("Add your Google Maps key in Settings to see public transport.")):
            refused = self.client.post(self.url + "transit/", {"id": row["id"], "origin": "A", "destination": "B"}, content_type="application/json")
        self.assertEqual((refused.status_code, refused.json()["detail"]), (400, "Add your Google Maps key in Settings to see public transport."))

    def test_bad_fields_limits_and_other_people_change_nothing(self):
        row = self.save(); identity = row["id"]
        theirs = BikeProfile.objects.create(user=self.other, display_name="Synthetic other", model_name="O")
        self.send("save_fare", fare(identity))
        for action, fields in (("save_trip", self.trip(vehicle=str(theirs.pk))), ("save_trip", self.trip(km="0")), ("save_trip", self.trip(km="NaN")), ("save_trip", self.trip(times="")), ("save_trip", self.trip(times="201")), ("save_trip", self.trip(tolls="-1")),
                               ("save_trip", self.trip(wear="0")), ("save_trip", self.trip(currency=["INR"])), ("save_trip", {"id": identity, **self.trip(currency="USD")}), ("save_trip", {**self.trip(), "x": 1}), ("save_fare", fare(identity, mode="plane")),
                               ("save_fare", fare(identity, fare="0")), ("save_fare", fare(identity, on="2027-03-02")), ("save_fare", fare(identity, on="2027-02-29")), ("save_fare", fare(identity, source="")), ("save_fare", fare("x")), ("remove_fare", {"id": identity}), ("remove_trip", {}), ("ride", {})):
            with self.subTest(action=action, fields=fields):
                self.send(action, fields, status=400)
        before = household.load(self.owner)
        with patch.dict(commute.LIMITS, commutes=1, fares=1):
            self.send("save_trip", self.trip(), status=400); self.send("save_fare", fare(identity), status=400)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).json()["trips"], [])
        for action, fields in (("remove_trip", {"id": identity}), ("save_fare", fare(identity))):
            self.send(action, fields, status=400)
        self.assertEqual(self.client.post(self.url + "transit/", {"id": identity, "origin": "A", "destination": "B"}, content_type="application/json").status_code, 400)
        self.assertEqual(household.load(self.owner), before)
        self.client.logout()
        self.assertIn(self.client.post(self.url + "transit/", {}, content_type="application/json").status_code, (401, 403))
        self.client.force_login(self.owner)
        self.assertEqual(self.send("remove_trip", {"id": identity})["trips"], [])
