import json
from datetime import date, datetime, timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from apps.mobility.models import BikeConditionSnapshot, BikeIssueReport, BikeProfile, BikeServiceRecord, FuelRefillLog, TravelPlan, TripLog
from apps.mobility.services.bike_catalog import build_profile_payload, catalog_coverage_summary


class MobilityVehicleDashboardTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username="mobility_user", password="Pass12345!")
        self.client = Client()
        self.client.force_login(self.user)

    def test_vehicle_profile_patch_keeps_manual_spec_overrides(self):
        profile = BikeProfile.objects.create(
            user=self.user,
            display_name="Hunter 350",
            make="Royal Enfield",
            model_name="Hunter 350",
            vehicle_type="motorcycle",
            bike_class="roadster",
            expected_mileage_kmpl=36,
            service_interval_km=5000,
            service_interval_days=180,
        )

        response = self.client.patch(
            f"/api/mobility/bikes/{profile.id}/",
            data=json.dumps(
                {
                    "display_name": "Hunter 350 City Ride",
                    "vehicle_number": "WB12AB1234",
                    "expected_mileage_kmpl": 41.5,
                    "fuel_tank_capacity_l": 13.5,
                    "service_interval_km": 6200,
                    "service_interval_days": 210,
                    "optimal_cruising_speed_kmph": 78,
                    "is_primary": True,
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        profile.refresh_from_db()
        self.assertEqual(profile.display_name, "Hunter 350 City Ride")
        self.assertEqual(profile.vehicle_number, "WB12AB1234")
        self.assertAlmostEqual(profile.expected_mileage_kmpl, 41.5)
        self.assertAlmostEqual(profile.fuel_tank_capacity_l, 13.5)
        self.assertEqual(profile.service_interval_km, 6200)
        self.assertEqual(profile.service_interval_days, 210)
        self.assertEqual(profile.optimal_cruising_speed_kmph, 78)

    def test_vehicle_profile_create_accepts_single_make_field_and_catalog_match(self):
        response = self.client.post(
            "/api/mobility/bikes/",
            data=json.dumps(
                {
                    "vehicle_type": "motorcycle",
                    "display_name": "Hunter 350",
                    "make": "Royal Enfield",
                    "model_name": "Hunter 350",
                    "bike_class": "retro",
                    "usage_pattern": "personal",
                    "vehicle_number": "KA01AB1234",
                    "is_primary": True,
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload["make"], "Royal Enfield")
        self.assertEqual(payload["model_name"], "Hunter 350")
        self.assertEqual(payload["catalog_key"], "royal-enfield-hunter-350")
        self.assertEqual(payload["verification_status"], "official")
        self.assertTrue(payload["official_source_url"])

    def test_refill_log_create_returns_actual_mileage(self):
        profile = BikeProfile.objects.create(
            user=self.user,
            display_name="Pulsar N160",
            model_name="Pulsar N160",
            vehicle_type="motorcycle",
            bike_class="roadster",
        )

        response = self.client.post(
            "/api/mobility/bike-refills/",
            data=json.dumps(
                {
                    "bike_profile": profile.id,
                    "refill_date": "2026-03-10",
                    "trip_meter_km": 245,
                    "fuel_liters": 5,
                    "total_cost": 540,
                    "is_full_tank": True,
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload["bike_profile"], profile.id)
        self.assertAlmostEqual(payload["actual_mileage_kmpl"], 49.0, places=2)

    def test_bike_service_dashboard_returns_actual_vs_optimal_mileage_trend(self):
        profile = BikeProfile.objects.create(
            user=self.user,
            display_name="Activa 125",
            model_name="Activa 125",
            vehicle_type="scooter",
            bike_class="scooter",
            expected_mileage_kmpl=50,
            official_source_name="Honda",
            official_source_url="https://www.honda2wheelersindia.com/activa125",
            is_primary=True,
        )
        BikeServiceRecord.objects.create(
            user=self.user,
            bike_profile=profile,
            bike_name=profile.display_name,
            service_date=date(2026, 1, 10),
            odometer_km=1200,
            service_type="routine",
            cost=900,
        )
        BikeServiceRecord.objects.create(
            user=self.user,
            bike_profile=profile,
            bike_name=profile.display_name,
            service_date=date(2026, 2, 20),
            odometer_km=1850,
            service_type="routine",
            cost=1100,
        )
        BikeConditionSnapshot.objects.create(
            user=self.user,
            bike_profile=profile,
            bike_name=profile.display_name,
            captured_at=timezone.make_aware(datetime(2026, 3, 5, 9, 30)),
            odometer_km=1960,
            overall_status="good",
            engine_status="good",
            brake_status="watch",
            tyre_status="good",
            battery_status="good",
            body_status="good",
        )
        FuelRefillLog.objects.create(
            user=self.user,
            bike_profile=profile,
            bike_name=profile.display_name,
            refill_date=date(2026, 2, 10),
            trip_meter_km=210,
            fuel_liters=4.5,
            total_cost=480,
            is_full_tank=True,
        )
        FuelRefillLog.objects.create(
            user=self.user,
            bike_profile=profile,
            bike_name=profile.display_name,
            refill_date=date(2026, 3, 1),
            trip_meter_km=232,
            fuel_liters=4.0,
            total_cost=430,
            is_full_tank=True,
        )

        response = self.client.get("/api/mobility/bike-service-dashboard/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        mileage_trend = payload["charts"]["mileage_trend"]
        self.assertEqual(mileage_trend["actual_values"], [46.67, 58.0])
        self.assertEqual(mileage_trend["optimal_values"], [50, 50])
        self.assertEqual(mileage_trend["source_name"], "Honda")
        self.assertEqual(payload["summary"]["refill_count"], 2)
        self.assertAlmostEqual(payload["summary"]["average_actual_mileage_kmpl"], 52, places=2)  # 210 + 232 km on 4.5 + 4 litres

    def test_bike_service_dashboard_exposes_route_aware_wear_and_cost_pressure(self):
        today = timezone.localdate()
        profile = BikeProfile.objects.create(
            user=self.user,
            display_name="Hunter 350",
            model_name="Hunter 350",
            vehicle_type="motorcycle",
            bike_class="retro",
            expected_mileage_kmpl=36,
            service_interval_km=5000,
            is_primary=True,
        )
        BikeServiceRecord.objects.create(
            user=self.user,
            bike_profile=profile,
            bike_name=profile.display_name,
            service_date=today - timedelta(days=30),
            odometer_km=4000,
            service_type="routine",
            cost=2200,
        )
        plan = TravelPlan.objects.create(
            user=self.user,
            vehicle_profile=profile,
            title="Hill Ride",
            destination="Coorg",
            start_date=today - timedelta(days=6),
            end_date=today - timedelta(days=4),
            budget=9000,
            transport_mode="ride",
        )
        TripLog.objects.create(
            user=self.user,
            travel_plan=plan,
            log_date=today - timedelta(days=5),
            title="Rain highway ghat ride",
            location_name="Coorg ghat",
            notes="Broken road, rain, hill descent and highway return.",
            distance_km=720,
            spend_amount=3400,
        )

        response = self.client.get("/api/mobility/bike-service-dashboard/")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["route_wear"]["recent_distance_km"], 720)
        self.assertGreater(payload["route_wear"]["wear_index"], 0)
        self.assertIn(payload["route_wear"]["wear_status"], {"watch", "high"})
        self.assertGreater(payload["summary"]["route_adjusted_service_cost"], payload["summary"]["projected_next_service_cost"])
        self.assertGreaterEqual(payload["summary"]["route_service_buffer"], 800)
        self.assertEqual(payload["route_wear"]["signals"]["rain_route_logs"], 1)
        self.assertEqual(payload["route_wear"]["signals"]["hill_route_logs"], 1)
        self.assertTrue(payload["route_wear"]["maintenance_guidance"]["actions"])
        self.assertTrue(payload["route_wear"]["service_cost_guidance"]["cost_factors"])
        action_labels = [item["label"] for item in payload["route_wear"]["maintenance_guidance"]["actions"]]
        self.assertIn("Rough-Road Inspection", action_labels)
        self.assertLess(payload["route_wear"]["maintenance_guidance"]["recommended_interval_km"], profile.service_interval_km)

    def test_catalog_endpoint_filters_models_by_vehicle_type(self):
        response = self.client.get("/api/mobility/bike-models/catalog/?vehicle_type=car")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["results"])
        self.assertTrue(all(item["vehicle_type"] == "car" for item in payload["results"]))
        self.assertFalse(any(item["vehicle_type"] == "motorcycle" for item in payload["results"]))

    def test_catalog_endpoint_filters_models_by_make_for_brand_first_picker(self):
        response = self.client.get("/api/mobility/bike-models/catalog/?vehicle_type=motorcycle&make=Royal%20Enfield")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["results"])
        self.assertTrue(all(item["vehicle_type"] == "motorcycle" for item in payload["results"]))
        self.assertTrue(all(item["make"] == "Royal Enfield" for item in payload["results"]))
        self.assertTrue(any(item["display_name"] == "Royal Enfield Hunter 350" for item in payload["results"]))
        self.assertFalse(any(item["make"] == "Honda" for item in payload["results"]))
        self.assertIn("manufacturers", payload)
        self.assertTrue(any(item["make"] == "Royal Enfield" and item["model_count"] >= 1 for item in payload["manufacturers"]))

        alias_response = self.client.get("/api/mobility/bike-models/catalog/?vehicle_type=scooter&brand=Ola")
        self.assertEqual(alias_response.status_code, 200)
        alias_payload = alias_response.json()
        self.assertTrue(alias_payload["results"])
        self.assertTrue(all(item["make"] == "Ola" and item["vehicle_type"] == "scooter" for item in alias_payload["results"]))

    def test_catalog_and_profile_payload_cover_new_manufacturers_and_model_guidance(self):
        catalog_payload = self.client.get("/api/mobility/bike-models/catalog/").json()
        all_models = catalog_payload["results"]
        coverage = catalog_payload["coverage"]
        manufacturers = catalog_payload["manufacturers"]
        motorcycles = self.client.get("/api/mobility/bike-models/catalog/?vehicle_type=motorcycle").json()["results"]
        cars = self.client.get("/api/mobility/bike-models/catalog/?vehicle_type=car").json()["results"]

        self.assertTrue(any(item["display_name"] == "KTM Duke 200" for item in motorcycles))
        self.assertTrue(any(item["display_name"] == "Toyota Urban Cruiser Hyryder" for item in cars))
        self.assertTrue(any(item["display_name"] == "MG Comet EV" for item in cars))
        self.assertTrue(any(item["display_name"] == "Honda City" for item in cars))
        self.assertTrue(any(item["display_name"] == "Maruti Suzuki Ertiga" for item in cars))
        self.assertTrue(any(item["display_name"] == "Skoda Kushaq" for item in cars))
        self.assertTrue(any(item["display_name"] == "Volkswagen Taigun" for item in cars))
        self.assertTrue(any(item["display_name"] == "Renault Kiger" for item in cars))
        self.assertTrue(any(item["display_name"] == "Nissan Magnite" for item in cars))
        self.assertTrue(any(item["display_name"] == "BYD ATTO 3" for item in cars))
        self.assertTrue(any(item["display_name"] == "Triumph Speed 400" for item in motorcycles))
        self.assertTrue(any(item["display_name"] == "Ultraviolette F77" for item in motorcycles))
        for display_name in [
            "Maruti Suzuki Alto K10",
            "Hyundai Verna",
            "Kia Syros EV",
            "MG Windsor EV",
            "Royal Enfield Guerrilla 450",
            "Honda Shine 125",
            "River Indie",
            "VIDA VX2 Plus",
            "Aprilia SR 160",
            "Suzuki e-ACCESS",
        ]:
            self.assertTrue(any(item["display_name"] == display_name for item in all_models), display_name)
        self.assertTrue(all(item["official_source_url"] for item in all_models))
        self.assertTrue(all(item["source_checked_on"] for item in all_models))
        self.assertTrue(all(item["maintenance_guidance"] for item in all_models))
        self.assertEqual(len(manufacturers), coverage["manufacturer_count"])
        self.assertTrue(all(item["model_count"] >= 1 for item in manufacturers))
        self.assertEqual(coverage["completion_status"], "complete_current_scope")
        self.assertGreaterEqual(coverage["model_count"], 115)
        self.assertEqual(coverage["official_source_coverage_pct"], 100)
        self.assertEqual(coverage["source_checked_coverage_pct"], 100)
        self.assertEqual(coverage["source_refresh"]["last_checked_on"], "2026-07-31")
        self.assertEqual(coverage["source_refresh"]["source_checked_count"], coverage["model_count"])
        self.assertEqual(coverage, catalog_coverage_summary())

        payload = build_profile_payload("Hunter 350", make="Royal Enfield")
        guidance_labels = [item["label"] for item in payload["maintenance_guidance"]]
        self.assertIn("Rear-Shock And Tyre Wear Review", guidance_labels)

        scooters = self.client.get("/api/mobility/bike-models/catalog/?vehicle_type=scooter").json()["results"]
        self.assertTrue(any(item["display_name"] == "Ola S1 Pro" for item in scooters))
        self.assertTrue(any(item["display_name"] == "Simple One" for item in scooters))
        self.assertEqual(next(item for item in scooters if item["display_name"] == "Ola S1 Pro")["fuel_type"], "electric")


class VehicleProfileLabelTests(TestCase):
    """BIKE-01: the page shows how a profile was matched, and a class estimate is not read as a model fault."""

    def setUp(self):
        self.user = get_user_model().objects.create_user("bike01_labels", password="synthetic-pass-123")
        self.client = Client()
        self.client.force_login(self.user)

    def refill(self, profile, km, litres):
        FuelRefillLog.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name,
                                     refill_date=timezone.localdate(), trip_meter_km=km, fuel_liters=litres, total_cost=400)

    def dashboard(self):
        response = self.client.get("/api/mobility/bike-service-dashboard/")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_catalog_matched_profile_reports_its_match_to_the_page(self):
        profile = BikeProfile.objects.create(user=self.user, display_name="Hunter 350", model_name="Hunter 350",
                                             make="Royal Enfield", bike_class="retro", verification_status="official", is_primary=True)
        payload = self.dashboard()["bike_profile"]
        self.assertEqual(payload["verification_status_code"], "official")
        self.assertEqual(payload["verification_status_label"], "Official Catalog Match")
        self.assertEqual(payload["id"], profile.id)

    def test_unmatched_vehicle_benchmark_gap_is_not_called_a_fault(self):
        profile = BikeProfile.objects.create(user=self.user, display_name="Workshop Special", model_name="Workshop Special",
                                             bike_class="commuter", expected_mileage_kmpl=60, verification_status="custom", is_primary=True)
        self.refill(profile, 120, 4)
        observations = self.dashboard()["observations"]
        self.assertFalse(any("less than the" in line for line in observations), observations)
        self.assertTrue(any("only a typical value" in line for line in observations), observations)

    def test_catalog_matched_vehicle_still_reports_below_benchmark_mileage(self):
        profile = BikeProfile.objects.create(user=self.user, display_name="Hunter 350", model_name="Hunter 350",
                                             bike_class="retro", expected_mileage_kmpl=36, verification_status="official", is_primary=True)
        self.refill(profile, 100, 4)
        observations = self.dashboard()["observations"]
        self.assertTrue(any("less than the" in line for line in observations), observations)

    def test_summary_marks_an_unmatched_vehicles_benchmark_as_an_estimate(self):
        BikeProfile.objects.create(user=self.user, display_name="Workshop Special", model_name="Workshop Special",
                                   expected_mileage_kmpl=60, verification_status="custom", is_primary=True)
        self.assertTrue(self.dashboard()["summary"]["benchmark_is_estimate"])
        BikeProfile.objects.filter(user=self.user).update(verification_status="official")
        from django.core.cache import cache
        cache.clear()
        self.assertFalse(self.dashboard()["summary"]["benchmark_is_estimate"])

    def test_trip_warning_calls_an_interval_due_date_an_estimate(self):
        from apps.mobility.services.travel.bike import bike_context
        profile = BikeProfile.objects.create(user=self.user, display_name="Workshop Special", model_name="Workshop Special",
                                             service_interval_days=180, verification_status="custom")
        BikeServiceRecord.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name,
                                         service_date=timezone.localdate() - timedelta(days=200), cost=1000)
        warnings = bike_context(profile)["warnings"]
        self.assertFalse(any(line.startswith("Recorded service due") for line in warnings), warnings)
        self.assertTrue(any("estimated due by" in line for line in warnings), warnings)
        BikeServiceRecord.objects.filter(user=self.user).update(next_service_date=timezone.localdate() - timedelta(days=1))
        self.assertTrue(any(line.startswith("Recorded service due") for line in bike_context(profile)["warnings"]))

    def test_part_insights_label_general_windows_not_manufacturer_schedules(self):
        # BIKE-03/05: PART_RULES windows are general rules of thumb, so every card says so.
        profile = BikeProfile.objects.create(user=self.user, display_name="Synthetic Ride", model_name="Synthetic Ride",
            vehicle_type="motorcycle", bike_class="roadster", is_primary=True)
        BikeServiceRecord.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name,
            service_date=date(2026, 1, 10), odometer_km=1200, service_type="routine", cost=900, notes="Engine oil change")
        insights = self.client.get("/api/mobility/bike-service-dashboard/").json()["part_insights"]
        oil = next(item for item in insights if item["label"] == "Engine Oil")
        self.assertEqual(oil["window_basis"], "General 4,000 km or 180 days window, not your manufacturer's schedule. Check the owner's manual.")
        self.assertTrue(all(item["window_basis"] for item in insights))

    def ride(self):
        return BikeProfile.objects.create(user=self.user, display_name="Synthetic Ride", model_name="Synthetic Ride",
                                          vehicle_type="motorcycle", bike_class="roadster", is_primary=True)

    def service(self, profile, day, **fields):
        return BikeServiceRecord.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name, service_date=day, **fields)

    def test_an_accessory_or_puncture_does_not_hide_the_next_service_but_a_routine_service_does(self):
        from django.core.cache import cache
        from apps.ml_engine.services.task_bots import paperwork
        from apps.mobility.services.bike_service_intelligence import bike_service_intelligence
        from apps.mobility.services.travel.bike import bike_context
        today, profile = timezone.localdate(), self.ride()
        due = today + timedelta(days=5)
        self.service(profile, today - timedelta(days=60), service_type="routine", next_service_date=due, odometer_km=1000)
        self.service(profile, today - timedelta(days=3), service_type="tyres", odometer_km=2000)
        data = self.dashboard()
        self.assertEqual((data["summary"]["next_service_date"], data["bike_profile"]["next_service_date"]), (due.isoformat(), due.isoformat()))
        for tasks in (data["pending_tasks"], bike_service_intelligence.risk_snapshot(self.user)["pending_tasks"]):
            self.assertIn("Synthetic Ride scheduled service", [item["title"] for item in tasks])
        self.assertTrue(any(line.startswith("Recorded service due") for line in bike_context(profile, end_date=due.isoformat())["warnings"]))
        self.assertIn("Synthetic Ride service due", str(paperwork(self.user, today)))
        self.service(profile, today - timedelta(days=1), service_type="routine", odometer_km=2100)
        cache.clear()
        self.assertEqual(self.dashboard()["summary"]["next_service_date"], "")
        self.assertNotIn("Synthetic Ride service due", str(paperwork(self.user, today)))

    def test_a_bill_without_an_odometer_reading_is_not_counted_as_zero_kilometres(self):
        from apps.mobility.services.travel.bike import bike_context
        today, profile = timezone.localdate(), self.ride()
        self.service(profile, today - timedelta(days=130), service_type="routine", notes="Engine oil change")  # stored as 0 km
        FuelRefillLog.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name, refill_date=today, odometer_km=20000)
        oil = next(item for item in self.dashboard()["part_insights"] if item["label"] == "Engine Oil")
        self.assertEqual((oil["km_since_service"], oil["status"]), (None, "watch"))  # by its age; 20,000 km would have made it due
        profile.service_interval_km = 3000
        self.assertFalse(any("mileage" in line for line in bike_context(profile, distance_km=100)["warnings"]))

    def test_maintenance_estimates_are_checked_against_the_services_that_followed(self):
        other = get_user_model().objects.create_user("synthetic_other_rider")
        BikeServiceRecord.objects.create(user=other, bike_name="Foreign", service_date=date(2026, 1, 1), service_type="routine", cost=99999, notes="Engine oil change")
        profile = self.ride()
        self.service(profile, date(2026, 1, 1), odometer_km=1000, cost=1000, notes="Engine oil change", next_service_date=date(2026, 5, 1))
        self.service(profile, date(2026, 5, 11), odometer_km=4500, cost=1200, notes="Engine oil change", next_service_date=date(2026, 9, 1))
        self.service(profile, date(2026, 8, 20), odometer_km=8000, cost=1400, notes="Engine oil change")
        for day, title in ((datetime(2026, 2, 1), "Oil leak"), (datetime(2025, 12, 1), "Smoke before any record")):
            BikeIssueReport.objects.create(user=self.user, bike_profile=profile, title=title, system="engine", symptom="x", status="resolved",
                                           reported_at=timezone.make_aware(day))
        data = self.dashboard()
        self.assertEqual(data["service_history_summary"]["track_record"], [
            "Dates: over 2 services, the work was done 11 days from the due date on average, 1 late and 1 early.",
            "Costs: over 2 services, the average of the earlier bills was off by ₹250, and simply repeating the last bill by ₹200. Too few services to judge it yet."])
        parts = {item["label"]: item["own_record"] for item in data["part_insights"]}
        self.assertEqual(parts["Engine Oil"], "Your records: this part was serviced 101 to 130 days apart (3,500 km). "
                                              "Faults after this part was serviced: 1 sooner than the usual time, 0 later.")
        self.assertEqual(parts["Battery And Charging"], "")

    def test_service_distance_uses_the_highest_recorded_odometer(self):
        """Audit 2026-12-22 (R3): an older condition snapshot hid the kilometres a later refill had recorded."""
        from apps.mobility.models import BikeConditionSnapshot, FuelRefillLog
        from apps.mobility.services.bike_service_intelligence import bike_service_intelligence
        profile = BikeProfile.objects.create(user=self.user, display_name="Synthetic Ride", model_name="Synthetic Ride",
            vehicle_type="motorcycle", bike_class="roadster", is_primary=True)
        BikeServiceRecord.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name, next_service_km=6000,
            service_date=timezone.localdate(), odometer_km=1000, service_type="routine", cost=900, notes="Engine oil change")
        BikeConditionSnapshot.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name, odometer_km=1500)
        FuelRefillLog.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name, refill_date=timezone.localdate(), odometer_km=5900)
        data = self.client.get("/api/mobility/bike-service-dashboard/").json()
        oil = next(item for item in data["part_insights"] if item["label"] == "Engine Oil")
        self.assertIn("4900 km since the last logged part-specific service.", str(oil))
        for tasks in (data["pending_tasks"], bike_service_intelligence.risk_snapshot(self.user)["pending_tasks"]):
            task = next(item for item in tasks if item["title"] == "Next service by distance")
            self.assertEqual((task["priority"], task["note"]), ("high", "100 km left before the next service."))

    def test_equally_urgent_tasks_start_with_the_earlier_date(self):
        from apps.mobility.models import BikeDocument
        from apps.mobility.services.bike_service_intelligence import bike_service_intelligence
        today = timezone.localdate()
        profile = BikeProfile.objects.create(user=self.user, display_name="Synthetic Ride", model_name="Synthetic Ride",
            vehicle_type="motorcycle", bike_class="roadster", is_primary=True)
        BikeServiceRecord.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name, service_date=today, odometer_km=1000,
            service_type="routine", cost=900, next_service_date=today + timedelta(days=20))
        BikeDocument.objects.create(user=self.user, bike_profile=profile, bike_name=profile.display_name, document_type="insurance", expiry_date=today + timedelta(days=12))
        tasks = bike_service_intelligence.risk_snapshot(self.user)["pending_tasks"]
        self.assertEqual([item["title"] for item in tasks if item["due_at"]][:2], ["Insurance renewal", "Synthetic Ride scheduled service"])
