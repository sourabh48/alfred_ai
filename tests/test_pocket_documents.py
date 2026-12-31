"""APP2-011: "show my bike insurance" on the phone finds the person's own document and shows it view-only after a fresh
passkey; no-store page images only, never another person's; each view is audited and alerts the person."""
import base64
import io
import time
from datetime import date
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from alfred_ai.services import mobile_devices
from apps.mobility.models import BikeDocument
from tests.test_mobile_devices import PhoneCase


def pdf(pages=2):
    from tests import pdf_maker
    with pdf_maker.open() as document:
        for number in range(pages):
            document.new_page().insert_text((72, 72), f"Synthetic policy page {number + 1}")
        return document.tobytes()


def jpeg_with_location():
    out = io.BytesIO()
    exif = Image.Exif()
    exif[0x8825] = {2: (12.0, 58.0, 0.0)}  # GPS latitude
    Image.new("RGB", (40, 30), "white").save(out, "JPEG", exif=exif)
    return out.getvalue()


class PocketDocumentTests(PhoneCase):
    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(MEDIA_ROOT=self.root / "media", ALFRED_ABUSE_THROTTLE_DIR=str(self.root / "limits")))
        common = dict(bike_name="Synthetic Himalayan", vehicle_number="KA01SY1234")
        self.policy = BikeDocument.objects.create(user=self.owner, document_type="insurance", expiry_date=date(2027, 3, 12),
                                                  document_file=SimpleUploadedFile("policy.pdf", pdf()), **common)
        self.puc = BikeDocument.objects.create(user=self.owner, document_type="puc", document_file=SimpleUploadedFile("puc.jpg", jpeg_with_location()), **common)
        self.foreign = BikeDocument.objects.create(user=self.other, document_type="registration", bike_name="Not yours",
                                                   document_file=SimpleUploadedFile("rc.pdf", pdf(1)))
        _, started, secret, _, _ = self.pair()
        self.access = self.finish(started, secret)["access"]
        self.alert.reset_mock()  # pairing alerts too

    def ask(self, query):
        return self.edge("POST", "/api/m/chat/", {"query": query}, token=self.access).json()

    def view(self, identity):
        return self.edge("POST", "/api/m/documents/view/", {"id": identity}, token=self.access)

    def test_the_document_is_found_and_shown_only_after_a_fresh_passkey_as_page_images(self):
        found = self.ask("show my bike insurance")["document"]
        self.assertEqual((found["id"], found["title"], found["detail"]), (self.policy.pk, "Synthetic Himalayan (KA01SY1234): Insurance", "expires 12 Mar 2027"))
        with patch.object(mobile_devices, "_now", return_value=time.time() + 600):
            stale = self.view(self.policy.pk)
        self.assertEqual((stale.status_code, stale.json().get("passkey")), (403, True))
        self.alert.assert_not_called()
        shown = self.view(self.policy.pk)
        self.assertEqual(shown.status_code, 200, shown.content)
        self.assertIn("no-store", shown["Cache-Control"])
        pages = shown.json()["pages"]
        self.assertEqual(len(pages), 2)
        self.assertTrue(all(page["type"] == "image/jpeg" and base64.b64decode(page["data"])[:2] == b"\xff\xd8" for page in pages))
        self.assertNotIn("%PDF", shown.content.decode())  # never the file itself
        self.alert.assert_called_once()
        self.assertIn("viewed Synthetic Himalayan (KA01SY1234): Insurance", self.alert.call_args.args[1])
        device, = self.client.get("/api/settings/mobile-devices/").json()["devices"]
        self.assertIn("document view", [item["action"] for item in device["audit"]])

    def test_a_photo_is_redrawn_without_its_location_and_another_persons_document_is_never_shown(self):
        page, = self.view(self.puc.pk).json()["pages"]
        self.assertNotIn(0x8825, Image.open(io.BytesIO(base64.b64decode(page["data"]))).getexif())
        self.assertEqual(self.view(self.foreign.pk).status_code, 404)
        self.assertEqual(self.ask("show my RC")["answer"],
                         "No Registration / RC document with a file is saved. Add it on your PC under Travel, Bike documents.")
        self.assertEqual(self.view("1").status_code, 400)
        self.assertNotIn("document", self.ask("show me how much I spent this month"))
