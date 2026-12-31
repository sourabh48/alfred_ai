"""Audit 2026-12-30, SEC-05: a file from a phone is opened only by the separate reader with its time and memory limits, and this
PC's own trouble never makes the phone drop the file."""
import base64
from io import BytesIO
import sys
from unittest.mock import patch

import fitz
from django.test import override_settings

from alfred_ai.services import bounded_parser, pocket_documents, upload_limits
from alfred_ai.services.mobile_devices import MobileError
from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches
from tests import test_mobile_devices as phones


class PhoneFileTests(phones.PhoneCase):
    png, send = phones.MobileUploadTests.png, phones.MobileUploadTests.send

    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(MEDIA_ROOT=self.root / "media", ALFRED_ABUSE_THROTTLE_DIR=str(self.root / "limits")))
        self.enterContext(_offline_fixture_patches())
        self.enterContext(patch("alfred_ai.services.mobile_uploads.scan", return_value="clean"))
        _, started, secret, _, _ = self.pair()
        self.access = self.finish(started, secret)["access"]

    def kept(self):
        return self.client.get("/api/settings/phone-files/").json()["files"]

    def test_a_small_file_that_unpacks_to_a_huge_one_is_refused_and_never_opened_in_the_web_server(self):
        with fitz.open() as pdf:
            picture = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 400, 400), 0)
            picture.clear_with(255)  # a new picture holds whatever was in memory, which may not pack small
            pdf.new_page().insert_image(fitz.Rect(0, 0, 400, 400), pixmap=picture)
            packed = pdf.tobytes(deflate=True)  # 400 x 400 pixels x 3 colours = 480,000 bytes, stored in a few thousand
        self.assertLess(len(packed), 20_000)
        with override_settings(ALFRED_UPLOAD_EXPANDED_BYTES=240_000), \
                patch.object(upload_limits, "check_document_resources", side_effect=AssertionError("opened in the web server")), \
                patch.object(fitz, "open", side_effect=AssertionError("opened in the web server")):
            refused = self.send(packed, name="synthetic.pdf")
        self.assertEqual(refused.status_code, 413, refused.content)
        self.assertEqual(self.kept(), [])

    def test_trouble_on_the_pc_keeps_the_file_and_the_next_try_succeeds(self):
        raw = self.png()
        for number, trouble in enumerate((upload_limits.UploadTimeout(), upload_limits.UploadReaderStopped(),
                                          upload_limits.UploadProtectionUnavailable(), OSError("synthetic: no memory"))):
            name = f"photo-{number}.png"
            with self.subTest(trouble=type(trouble).__name__):
                with patch.object(bounded_parser, "run_bounded_parser", side_effect=trouble):
                    busy = self.send(raw + bytes([number]), name=name)
                self.assertEqual(busy.status_code, 503)  # the phone deletes its copy only on 400, 413 and 422
                self.assertIn("stays on your phone", busy.json()["detail"])
                self.assertEqual(self.send(raw + bytes([number]), name=name).json()["state"], "received")

    def test_a_reader_that_died_is_not_called_a_file_that_is_too_large(self):
        with patch.object(bounded_parser, "ocr_command", return_value=[sys.executable, "-c", "raise SystemExit(3)"]), \
                self.assertRaises(upload_limits.UploadReaderStopped):
            bounded_parser.run_bounded_parser("check", self.png(), "photo.png")

    def test_a_file_that_is_no_picture_and_a_locked_statement_are_refused_with_the_reason(self):
        self.assertEqual(self.send(b"synthetic text, not a picture", name="photo.png").status_code, 422)
        with fitz.open() as pdf:
            pdf.new_page()
            locked = pdf.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="synthetic", owner_pw="synthetic")
        reply = self.send(locked, name="statement.pdf")
        self.assertEqual(reply.status_code, 422)
        self.assertIn("locked with a password", reply.json()["detail"])

    def test_a_statement_is_read_by_the_separate_reader(self):
        with fitz.open() as pdf:
            pdf.new_page().insert_text((40, 40), "Synthetic bank statement")
            raw = pdf.tobytes()
        used, real = [], bounded_parser.run_bounded_parser

        def seen(kind, *args, **options):
            used.append(kind)
            return real(kind, *args, **options)
        with patch.object(bounded_parser, "run_bounded_parser", side_effect=seen):
            self.assertEqual(self.send(raw, name="april.pdf", kind="statement").status_code, 200)
        self.assertEqual(used[:2], ["check", "statement"])


class PocketDocumentTests(phones.TestCase):
    def test_a_page_or_photo_beyond_the_pixel_limit_is_not_drawn(self):
        """A 72 x 72 point page at 130 dots an inch is 130 x 130 = 16,900 pixels."""
        with fitz.open() as pdf:
            pdf.new_page(width=72, height=72)
            page = pdf.tobytes()
        from PIL import Image
        photo = BytesIO()
        Image.new("RGB", (130, 130)).save(photo, "PNG")
        for data, name in ((page, "a.pdf"), (photo.getvalue(), "a.png")):
            with self.subTest(name=name):
                with override_settings(ALFRED_UPLOAD_IMAGE_PIXELS=16_900):
                    self.assertTrue(base64.b64decode(pocket_documents._pages(data, name)[0]["data"]))
                with override_settings(ALFRED_UPLOAD_IMAGE_PIXELS=16_899), self.assertRaises(MobileError):
                    pocket_documents._pages(data, name)
