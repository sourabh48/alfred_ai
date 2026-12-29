"""Files a person really picks by mistake: locked, empty, damaged, picture-only and wrongly named PDFs, on every page that
takes one. Each must get a clear answer, never a server error, and must change no record. Synthetic files only."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from apps.career.models import CareerProfile, CareerResume
from apps.expenses.models import BankAccount, Expense, StatementUpload
from apps.investments.models import Investment, InvestmentImportDocument
from apps.loans.models import Loan, LoanImportDocument
from apps.mobility.models import BikeDocument, BikeProfile, BikeServiceRecord
from tests.test_persistent_memory import SyntheticEmbeddings

PAGES = {  # page: (address, the file's field, other fields, the model that keeps the file)
    "statement": ("/api/expenses/import-statement/", "statement", {}, StatementUpload),
    "loan": ("/api/loans/import-pdf/", "file", {}, LoanImportDocument),
    "investment": ("/api/investments/import-pdf/", "file", {}, InvestmentImportDocument),
    "vehicle": ("/api/mobility/bike-documents/upload/", "document_file", {}, BikeDocument),
    "cv": ("/api/career/resumes/upload/", "resume", {}, CareerResume),
}
RECORDS = (BankAccount, Expense, Loan, Investment, BikeServiceRecord)


def text_pdf():
    writer, out, words = PdfWriter(), BytesIO(), DecodedStreamObject()
    page = writer.add_blank_page(595, 842)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    words.set_data(b"BT /F1 12 Tf 72 720 Td (Synthetic Bank statement of account 01 Mar 2027 to 31 Mar 2027) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(words)
    writer.write(out)
    return out.getvalue()


def locked_pdf():
    writer, out = PdfWriter(clone_from=BytesIO(text_pdf())), BytesIO()
    writer.encrypt("synthetic-password")
    writer.write(out)
    return out.getvalue()


def picture_pdf():
    out = BytesIO()
    Image.new("RGB", (400, 560), "lightgrey").save(out, "PDF")
    return out.getvalue()


FILES = {"locked": locked_pdf, "empty": lambda: b"", "damaged": lambda: text_pdf()[:300], "damaged in the middle": lambda: text_pdf().replace(b"obj", b"0bj"),
         "picture only": picture_pdf, "a web page": lambda: b"<!doctype html><html><body>Please sign in</body></html>"}


class BrokenFileTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-broken-files-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault"), MEDIA_ROOT=str(root / "media")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.user = get_user_model().objects.create_user("synthetic-broken-files")
        self.client.force_login(self.user)
        self.client.raise_request_exception = False
        self.bike = BikeProfile.objects.create(user=self.user, display_name="Synthetic Bike", vehicle_number="KA01AA0001")

    def send(self, page, name, body):
        address, field, more, _ = PAGES[page]
        if page == "vehicle":
            more = {"bike_profile_id": self.bike.pk}
        return self.client.post(address, {field: SimpleUploadedFile(name, body, "application/pdf"), **more})

    def test_every_page_answers_clearly_and_saves_nothing_from_a_broken_file(self):
        for page, (_, _, _, keeps) in PAGES.items():
            for kind, make in FILES.items():
                with self.subTest(page=page, file=kind):
                    before = keeps.objects.count()
                    reply = self.send(page, "synthetic.pdf", make())
                    said = str(reply.json()) if reply["Content-Type"].startswith("application/json") else reply.content[:300]
                    self.assertLess(reply.status_code, 500, said)
                    self.assertEqual([model.objects.count() for model in RECORDS], [0] * len(RECORDS))
                    if reply.status_code >= 400:
                        self.assertEqual(keeps.objects.count(), before)
                    if kind == "locked":
                        self.assertIn("password", said)
                    if page == "statement" and reply.status_code == 201 and not reply.json()["entries_found"]:
                        self.assertIn("No entries could be read", said)

    def test_a_statement_is_read_again_only_with_a_real_page_count(self):
        upload = StatementUpload.objects.create(user=self.user)
        for pages in ("many", "-1", "0.5", "501", "9999999", [3], "\u0663"):
            reply = self.client.post(f"/api/expenses/uploads/{upload.pk}/retry/", {"ocr_page_limit": pages}, content_type="application/json")
            self.assertEqual((reply.status_code, "whole number" in str(reply.json())), (400, True), pages)
