from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.mobility.models import BikeDocument, BikeProfile


class VehiclePapersTests(TestCase):
    def test_a_paper_that_expired_after_upload_is_not_called_valid(self):
        user = get_user_model().objects.create_user("vehicle-papers")
        bike = BikeProfile.objects.create(user=user, display_name="Sample Bike", vehicle_number="KA01XX0001", is_primary=True)
        for kind, days in (("puc", -4), ("insurance", 1), ("registration", 900)):
            # Saved while it was still valid; the date has moved on since.
            BikeDocument.objects.create(user=user, bike_profile=bike, bike_name=bike.display_name, vehicle_number=bike.vehicle_number, document_type=kind,
                document_number="X1", expiry_date=timezone.localdate() + timedelta(days), verification_status="valid", verification_notes="Valid for another 80 day(s). Source document uploaded.")
        self.client.force_login(user)
        payload = self.client.get("/api/mobility/bike-service-dashboard/").json()
        summary = payload["summary"]
        self.assertEqual((summary["expired_documents"], summary["expiring_documents"], summary["valid_documents"]), (1, 1, 1))
        self.assertEqual(payload["bike_profile"]["puc_status"], "Expired")
        notes = {row["document_type"]: row["note"] for row in payload["document_compliance"]}
        self.assertEqual(notes["puc"], "Expired 4 days ago. Source document uploaded.")
        self.assertEqual(notes["insurance"], "Expires in 1 day. Source document uploaded.")
        self.assertEqual({row["verification_status"] for row in payload["bike_documents"]}, {"expired", "expiring_soon", "valid"})
