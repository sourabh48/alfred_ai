"""Audit 2026-12-30: BIKE-02 mileage from full tanks, BIKE-03 records of a removed vehicle, L11 the average."""
from datetime import date, datetime, timedelta, timezone as utc

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.mobility.models import (BikeConditionSnapshot, BikeDocument, BikeIssueReport, BikeProfile, BikeServiceRecord, FuelRefillLog, TravelPlan,
                                  TripLog)
from apps.mobility.services.bike_service_intelligence import bike_service_intelligence


class VehicleRecordTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("vehicle_audit", password="Test12345!")
        self.client.force_login(self.user)
        self.bike = self.vehicle("Shine", "KA01AB1111", is_primary=True)

    def vehicle(self, name, number="", **fields):
        return BikeProfile.objects.create(user=self.user, display_name=name, model_name=name, vehicle_number=number, **fields)

    def fill(self, day, km, litres, full=True, bike=None, **fields):
        bike = bike or self.bike
        return FuelRefillLog.objects.create(user=self.user, bike_profile=bike, bike_name=bike.display_name, vehicle_number=bike.vehicle_number,
                                            refill_date=date(2026, 6, day), trip_meter_km=km, fuel_liters=litres, is_full_tank=full, **fields)

    def summary(self):
        return bike_service_intelligence._build_dashboard_uncached(self.user)["summary"]

    def mileages(self):
        rows = self.client.get("/api/mobility/bike-refills/").json()
        return {row["id"]: row["actual_mileage_kmpl"] for row in (rows["results"] if isinstance(rows, dict) else rows)}

    def test_a_top_up_waits_for_the_next_full_tank(self):
        top_up = self.fill(1, 80, 2, full=False)
        self.assertEqual(self.mileages(), {top_up.id: None})  # 80 km on 2 litres says nothing: the tank was not full
        self.assertEqual(self.summary()["average_actual_mileage_kmpl"], 0)
        full = self.fill(2, 120, 3)
        # 80 + 120 = 200 km on 2 + 3 = 5 litres: 200 / 5 = 40 km/l, never 80 / 2 or 120 / 3.
        self.assertEqual(self.mileages(), {top_up.id: None, full.id: 40})
        summary = self.summary()
        self.assertEqual((summary["latest_actual_mileage_kmpl"], summary["average_actual_mileage_kmpl"]), (40, 40))
        trend = bike_service_intelligence._build_dashboard_uncached(self.user)["charts"]["mileage_trend"]
        self.assertEqual(trend["actual_values"], [40])

    def test_a_top_up_without_kilometres_leaves_the_tank_unknown(self):
        self.fill(1, 0, 2, full=False)
        full = self.fill(2, 120, 3)
        self.assertIsNone(self.mileages()[full.id])  # the distance on the 2 litres was never written down
        after = self.fill(3, 100, 2)
        self.assertEqual(self.mileages()[after.id], 50)  # 100 / 2: a full tank starts again

    def test_the_average_weighs_every_litre(self):
        self.fill(1, 100, 2)
        self.fill(2, 400, 10)
        self.assertEqual(self.summary()["average_actual_mileage_kmpl"], 41.67)  # 500 km / 12 l, not the mean of 50 and 40

    def test_another_vehicles_top_up_is_not_added(self):
        other = self.vehicle("Splendor")
        self.fill(1, 30, 9, full=False, bike=other)
        full = self.fill(2, 120, 3)
        self.assertEqual(self.mileages()[full.id], 40)

    def test_a_removed_vehicles_records_do_not_join_the_one_that_stays(self):
        sold = self.vehicle("Splendor", "KA01AB2222")
        self.keep_records(self.bike, 8000, 500)
        self.keep_records(sold, 60000, 9000)
        self.assertEqual(self.client.delete(f"/api/mobility/bikes/{sold.id}/").status_code, 204)
        for count, summary in enumerate((self.summary(), bike_service_intelligence._risk_snapshot_uncached(self.user)["summary"])):
            with self.subTest(source=count):
                self.assertEqual(summary["service_count"], 1)
                self.assertEqual(summary["open_faults"], 1)
                self.assertEqual(summary["critical_faults"], 0)
        summary = self.summary()
        self.assertEqual(summary["total_service_cost"], 500)
        self.assertEqual(summary["refill_count"], 1)
        self.assertEqual(summary["trip_distance_total"], 10)
        self.assertEqual(summary["insurance_expiry"], "2030-01-01")
        self.assertEqual(summary["latest_condition_score"], 80)
        # Next service at 10,000 km and the bike at 8,000: 2,000 km left, not overdue at 60,000.
        for payload in (bike_service_intelligence._build_dashboard_uncached(self.user), bike_service_intelligence._risk_snapshot_uncached(self.user)):
            self.assertIn("2,000 km left before the next service.", [task["note"] for task in payload["pending_tasks"]])
        self.assertEqual(BikeServiceRecord.objects.filter(user=self.user).count(), 2)  # nothing recorded was lost

    def test_records_kept_without_a_vehicle_count_for_an_only_vehicle_they_name(self):
        for name, number, cost in (("shine", "", 100), ("Old name", "ka01ab1111", 20), ("Splendor", "", 3000), ("Shine", "KA09ZZ9999", 4000)):
            BikeServiceRecord.objects.create(user=self.user, bike_name=name, vehicle_number=number, service_date=date(2026, 5, 1), cost=cost)
        self.assertEqual(self.summary()["total_service_cost"], 120)  # 100 by its name and 20 by its number

    def keep_records(self, bike, km, cost):
        named = dict(user=self.user, bike_profile=bike, bike_name=bike.display_name, vehicle_number=bike.vehicle_number)
        BikeServiceRecord.objects.create(**named, service_date=date(2026, 5, 1), odometer_km=km, cost=cost, next_service_km=km + 2000)
        FuelRefillLog.objects.create(**named, refill_date=date(2026, 5, 1), odometer_km=km, trip_meter_km=100, fuel_liters=2)
        BikeConditionSnapshot.objects.create(**named, captured_at=datetime(2026, 5, 1, tzinfo=utc.utc) + timedelta(days=km // 8000), odometer_km=km,
                                             overall_score=80 if bike == self.bike else 20)
        BikeDocument.objects.create(**named, document_type="insurance", expiry_date=date(2030, 1, 1) if bike == self.bike else date(2027, 1, 1))
        BikeIssueReport.objects.create(user=self.user, bike_profile=bike, title="Noise", symptom="A noise", severity="low" if bike == self.bike else "critical")
        plan = TravelPlan.objects.create(user=self.user, title=bike.display_name, vehicle_profile=bike)
        TripLog.objects.create(user=self.user, travel_plan=plan, title="Ride", log_date=date(2026, 5, 2), distance_km=10 if bike == self.bike else 900)
