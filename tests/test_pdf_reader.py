"""ALFRED's own PDF reader (alfred_ai/services/pdf_reader.py), and PDFs that open only with a password."""
from io import BytesIO
import threading
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from pypdf import PdfReader, PdfWriter
from pypdf.generic import IndirectObject, NameObject, NumberObject

from alfred_ai.services import bounded_parser
from alfred_ai.services.pdf_reader import Pdf, PdfNeedsPassword, PdfUnreadable, unlocked
from alfred_ai.services.upload_limits import UploadLimitExceeded, check_document_resources
from apps.loans.models import LoanImportDocument
from tests import pdf_maker


def made(*texts, turn=0, **page):
    with pdf_maker.open() as document:
        sheet = document.new_page(**page)
        for point, text, *how in texts:
            sheet.insert_text(point, text, **(how[0] if how else {}))
        sheet.set_rotation(turn)
        return document.tobytes()


class ReaderTests(SimpleTestCase):
    def test_columns_side_by_side_share_a_row_only_in_reading_order(self):
        raw = made(((340, 60), "Date 2026-09-18"), ((40, 60), "Invoice INV-90812"), ((40, 90), "Total 12,345.50"))
        with Pdf(raw) as pdf:
            self.assertEqual(pdf.text(0), "Invoice INV-90812\nDate 2026-09-18\nTotal 12,345.50")
            self.assertEqual(pdf.text(0, sort=True), "Invoice INV-90812 Date 2026-09-18\nTotal 12,345.50")

    def test_columns_lined_up_with_spaces_keep_their_place(self):
        line = f"{'01/04/26':<12}{'INTEREST PAID':<35}{'':>16}{'12.00':>16}{'1,262.00':>16}"
        with Pdf(made(((30, 70), line, {"fontname": "cour", "fontsize": 9}), width=1100)) as pdf:
            self.assertEqual(pdf.text(0), line)

    def test_lines_right_under_each_other_are_one_block_and_a_cell_beside_them_is_another(self):
        raw = made(((40, 60), "First line\nsecond line"), ((300, 73.2), "Side"), ((40, 200), "Far below"))
        with Pdf(raw) as pdf:
            self.assertEqual(sorted(pdf.blocks(0)), ["Far below", "First line\nsecond line", "Side"])
            self.assertEqual(pdf.blocks(0)[-1], "Far below")

    def test_a_turned_page_reads_and_measures_as_it_is_shown(self):
        texts = ((60, 80), "Invoice INV-90812\nTotal 12,345.50"), ((60, 300), "Date 2026-09-18")
        for turn, size in ((0, (595, 842)), (90, (842, 595)), (180, (595, 842)), (270, (842, 595))):
            with self.subTest(turn=turn), Pdf(made(*texts, turn=turn)) as pdf:
                self.assertEqual(pdf.size(0), size)
                self.assertEqual(sorted(pdf.text(0).splitlines()), ["Date 2026-09-18", "Invoice INV-90812", "Total 12,345.50"])
                self.assertEqual(pdf.image(0, 0.5).size, (round(size[0] / 2 + 0.01), round(size[1] / 2)))

    def test_what_was_typed_into_a_form_is_read_and_drawn(self):
        from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject
        name, box = NameObject, lambda *sides: ArrayObject(FloatObject(side) for side in sides)
        writer = PdfWriter(clone_from=PdfReader(BytesIO(made(((40, 60), "Name")))))
        look = DecodedStreamObject()
        look.set_data(b"BT /F 12 Tf 2 6 Td (Synthetic Owner) Tj ET")
        font = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"), name("/BaseFont"): name("/Helvetica")})
        look.update({name("/Type"): name("/XObject"), name("/Subtype"): name("/Form"), name("/BBox"): box(0, 0, 180, 20),
                     name("/Resources"): DictionaryObject({name("/Font"): DictionaryObject({name("/F"): font})})})
        field = DictionaryObject({name("/Type"): name("/Annot"), name("/Subtype"): name("/Widget"), name("/Rect"): box(120, 770, 300, 790),
                                  name("/F"): NumberObject(4), name("/AP"): DictionaryObject({name("/N"): writer._add_object(look)})})
        writer.pages[0][name("/Annots")] = ArrayObject([writer._add_object(field)])
        out = BytesIO(); writer.write(out)
        with Pdf(out.getvalue()) as pdf:
            self.assertIn("Synthetic Owner", pdf.text(0))
            self.assertLess(min(pdf.image(0, 1).crop((120, 52, 300, 72)).convert("L").getdata()), 100)  # and it shows in the picture

    def test_damaged_files_and_wrong_passwords_are_told_apart(self):
        locked = pdf_maker.again(made(((40, 60), "Synthetic")), password="right")
        for raw, password, error in ((b"%PDF-1.7 synthetic garbage", None, PdfUnreadable), (locked, None, PdfNeedsPassword), (locked, "wrong", PdfNeedsPassword)):
            with self.subTest(password=password), self.assertRaises(error) as caught:
                Pdf(raw, password)
            self.assertIs(type(caught.exception), error)

    def test_an_opened_copy_needs_no_password_and_is_the_same_each_time(self):
        locked = pdf_maker.again(made(((40, 60), "Synthetic")), password="pässword")
        copies = {unlocked(locked, "pässword") for _ in range(3)}
        self.assertEqual(len(copies), 1)  # duplicate uploads are found by the file's fingerprint
        with Pdf(copies.pop()) as pdf:
            self.assertEqual(pdf.text(0), "Synthetic")

    def test_several_threads_may_read_at_once(self):
        raw, found = made(((40, 60), "Synthetic")), []

        def read():
            for _ in range(20):
                with Pdf(raw) as pdf:
                    found.append((pdf.text(0), pdf.image(0, 0.2).size))
        threads = [threading.Thread(target=read) for _ in range(6)]
        [thread.start() for thread in threads]; [thread.join() for thread in threads]
        self.assertEqual((len(found), set(found)), (120, {("Synthetic", (119, 169))}))


class LimitTests(SimpleTestCase):
    def test_a_missing_page_is_empty_and_the_others_are_still_read(self):
        with pdf_maker.open() as document:
            for word in ("First", "Second", "Third"):
                document.new_page().insert_text((50, 70), word)
            writer = PdfWriter(clone_from=BytesIO(document.tobytes()))
        writer.root_object["/Pages"]["/Kids"][1] = IndirectObject(999, 0, writer)
        out = BytesIO()
        writer.write(out)
        with Pdf(out.getvalue()) as pdf:
            self.assertEqual([pdf.text(index).strip() for index in range(len(pdf))], ["First", "", "Third"])
            self.assertEqual(pdf.image(1).getextrema(), ((255, 255),) * 3)

    def test_scraps_of_a_misread_page_never_beat_its_real_text(self):
        from alfred_ai.services.document_extraction import _text_quality_score as score
        self.assertLess(score("S n e  es"), score("Synthetic statement. Annual maintenance waiver applies."))
        self.assertGreater(score("Opening balance    1,200.00\nClosing balance    900.00"), score("Opening balance 1,200.00\nClosing balance 900.00"))

    def test_a_stream_packed_twice_and_a_fax_picture_count_at_their_real_size(self):
        writer = PdfWriter(clone_from=PdfReader(BytesIO(made(((40, 60), "Synthetic")))))
        from pypdf.generic import DecodedStreamObject
        bomb = DecodedStreamObject(); bomb.set_data(b"0" * 3_000_000)
        writer._add_object(bomb.flate_encode().flate_encode())
        out = BytesIO(); writer.write(out)
        self.assertLess(len(out.getvalue()), 20_000)
        check_document_resources(out.getvalue(), "a.pdf")
        with override_settings(ALFRED_UPLOAD_EXPANDED_BYTES=2_999_999), self.assertRaises(UploadLimitExceeded):
            check_document_resources(out.getvalue(), "a.pdf")
        fax = DecodedStreamObject(); fax.set_data(b"0")
        fax.update({NameObject("/Subtype"): NameObject("/Image"), NameObject("/Filter"): NameObject("/CCITTFaxDecode"),
                    NameObject("/Width"): NumberObject(8000), NameObject("/Height"): NumberObject(4000)})
        writer = PdfWriter(clone_from=PdfReader(BytesIO(made(((40, 60), "Synthetic"))))); writer._add_object(fax)
        out = BytesIO(); writer.write(out)
        with override_settings(ALFRED_UPLOAD_EXPANDED_BYTES=3_999_999), self.assertRaises(UploadLimitExceeded):  # 8000 x 4000 / 8 bits
            check_document_resources(out.getvalue(), "a.pdf")
        with override_settings(ALFRED_UPLOAD_EXPANDED_BYTES=4_100_000):
            check_document_resources(out.getvalue(), "a.pdf")

    def test_the_number_of_objects_is_limited(self):
        with override_settings(ALFRED_UPLOAD_PDF_OBJECTS=3), self.assertRaises(UploadLimitExceeded):
            check_document_resources(made(((40, 60), "Synthetic")), "a.pdf")


class LockedUploadTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-locked-owner")
        self.client.force_login(self.user)
        self.locked = pdf_maker.again(made(((40, 60), "HDFC PERSONAL LOAN\nLoan Number TESTM14F42\nLoan Amount 1000.00\nEMI Amount 100.00\n"
            "Outstanding Amount 500.00\nTenure 10 months\nROI: 10%\nStart Date: 01/01/2025\nCurrency: INR")), password="Synthetic-pass-1")

    def send(self, **fields):
        return self.client.post("/api/loans/import-pdf/", {"file": SimpleUploadedFile("loan.pdf", self.locked, content_type="application/pdf"), **fields})

    def test_the_page_is_asked_for_the_password_and_then_the_file_is_read(self):
        for fields, code in (({}, "pdf_locked"), ({"pdf_password": "wrong"}, "pdf_password_wrong")):
            reply = self.send(**fields)
            self.assertEqual((reply.status_code, reply.json()["code"]), (400, code))
            self.assertFalse(LoanImportDocument.objects.exists())
        with self.assertLogs(level="DEBUG") as logs:
            import logging
            logging.getLogger(__name__).debug("synthetic")
            reply = self.send(pdf_password="Synthetic-pass-1")
        self.assertIn(reply.status_code, (200, 201), reply.content[:300])
        saved = LoanImportDocument.objects.get(user=self.user)
        self.assertIn("TESTM14F42", str(vars(saved)))
        kept = saved.uploaded_file.read()
        with Pdf(kept) as pdf:  # the kept copy opens without the password
            self.assertIn("TESTM14F42", pdf.text(0))
        self.assertNotIn("Synthetic-pass-1", str(vars(saved)) + "\n".join(logs.output) + kept.decode("latin-1"))

    def test_no_view_sees_the_password(self):
        seen = {}

        def view(request, *_, **__):
            from django.http import JsonResponse
            seen.update(request.POST.items(), file=request.FILES["file"].read())
            return JsonResponse({})
        with patch("django.core.handlers.base.BaseHandler.resolve_request", return_value=(view, (), {})):
            self.send(pdf_password="Synthetic-pass-1", note="kept")
        self.assertEqual((seen["note"], "pdf_password" in seen, b"/Encrypt" in seen["file"]), ("kept", False, False))

    def test_the_password_is_never_written_to_a_file(self):
        written, real = [], bounded_parser.subprocess.run

        def run(command, **how):
            from pathlib import Path
            written.extend(path.read_bytes() for path in Path(command[-2]).rglob("*") if path.is_file())
            return real(command, **how)
        with patch.object(bounded_parser.subprocess, "run", side_effect=run):
            self.assertTrue(bounded_parser.unlock_pdf(self.locked, "Synthetic-pass-1").startswith(b"%PDF"))
        self.assertTrue(written)
        self.assertFalse([data for data in written if b"Synthetic-pass-1" in data])

    def test_someone_not_signed_in_starts_no_reader(self):
        self.client.logout()
        with patch.object(bounded_parser, "unlock_pdf", side_effect=AssertionError("read for a stranger")):
            self.assertIn(self.send(pdf_password="Synthetic-pass-1").status_code, (401, 403))
