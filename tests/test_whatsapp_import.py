"""WhatsApp chat-export import (owner decision 2026-12-03): synthetic Android and iPhone exports, local model only."""
import io
import os
import zipfile
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from alfred_ai.services import whatsapp_import as chats

ANDROID = """03/12/2026, 09:15 - Messages and calls are end-to-end encrypted. No one outside of this chat can read them.
03/12/2026, 09:16 - Synthetic Asha: Electricity bill is Rs 1,240 this month
please pay by 15th Dec
03/12/2026, 21:05 - Synthetic Ravi: Ok, will do tomorrow
13/12/2026, 08:00 - Synthetic Asha: <Media omitted>
"""
IPHONE = "‎[12/3/26, 9:16:05 AM] Synthetic Asha: Dinner on Friday?\n[12/3/26, 9:17:44 PM] Synthetic Ravi: Yes, booked for 8\nsee you there\n[12/13/26, 10:00:00 AM] Synthetic Asha: ₹500 for the cake\n"


class WhatsAppImportTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-wa-import-synthetic-"))}))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-wa-owner", password="synthetic-pass-123")
        self.other = users.create_user("synthetic-wa-other", password="synthetic-pass-123")

    def test_android_export_parses_day_first_with_multi_line_messages_and_skips_notices(self):
        messages = chats.parse(ANDROID)
        self.assertEqual([(m["at"], m["sender"]) for m in messages], [("2026-12-03T09:16:00", "Synthetic Asha"), ("2026-12-03T21:05:00", "Synthetic Ravi"),
                                                                       ("2026-12-13T08:00:00", "Synthetic Asha")])
        self.assertEqual(messages[0]["text"], "Electricity bill is Rs 1,240 this month\nplease pay by 15th Dec")

    def test_iphone_export_parses_month_first_with_am_pm_and_direction_marks(self):
        messages = chats.parse(IPHONE)
        self.assertEqual([m["at"] for m in messages], ["2026-12-03T09:16:05", "2026-12-03T21:17:44", "2026-12-13T10:00:00"])
        self.assertEqual(messages[1]["text"], "Yes, booked for 8\nsee you there")
        with self.assertRaisesRegex(chats.ChatImportError, "not a WhatsApp chat export"):
            chats.parse("hello\nworld")

    def test_a_chat_longer_than_the_limit_keeps_its_newest_messages(self):
        whole = chats.parse(ANDROID)
        with patch.object(chats, "MAX_MESSAGES", 1):
            self.assertEqual(chats.parse(ANDROID), whole[-1:])

        first = chats.import_chat(self.owner, "WhatsApp Chat with Synthetic Asha.txt", ANDROID.encode())
        self.assertEqual((first["title"], first["added"], first["skipped"]), ("Synthetic Asha", 3, 0))
        more = ANDROID + "14/12/2026, 07:30 - Synthetic Ravi: Paid it\n"
        again = chats.import_chat(self.owner, "WhatsApp Chat with Synthetic Asha.txt", more.encode())
        self.assertEqual((again["added"], again["skipped"], again["total"]), (1, 3, 4))
        stored = next(chats._folder(self.owner).glob("*.json")).read_text(encoding="utf-8")
        self.assertNotIn("Electricity", stored)
        self.assertEqual(chats.chats(self.other), [])
        with self.assertRaises(chats.ChatImportError):
            chats.delete(self.other, first["id"])
        self.assertEqual(chats.delete(self.owner, first["id"]), [])

    def test_zip_exports_are_read_and_oversized_files_refused(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("WhatsApp Chat - Synthetic Family.txt", IPHONE)
        self.assertEqual(chats.import_chat(self.owner, "WhatsApp Chat - Synthetic Family.zip", buffer.getvalue())["title"], "Synthetic Family")
        with self.assertRaisesRegex(chats.ChatImportError, "larger than 5 MB"):
            chats.import_chat(self.owner, "big.txt", b"x" * (chats.MAX_BYTES + 1))

    def test_summary_uses_only_the_local_model_and_lists_money_dates_and_requests(self):
        chat = chats.import_chat(self.owner, "WhatsApp Chat with Synthetic Asha.txt", ANDROID.encode())
        local = Mock(model="synthetic-local-model")
        local.reason.return_value = "Summary: the bill is due."
        with patch("apps.ml_engine.services.web_lookup.search") as web:
            result = chats.summarise(self.owner, chat["id"], local=local)
        web.assert_not_called()
        request = local.reason.call_args.args[0]
        self.assertEqual(request["response_style"], "chat_summary")
        self.assertIn("[1] 2026-12-03 09:16 Synthetic Asha: Electricity bill is Rs 1,240 this month please pay by 15th Dec", request["sources"][0]["data"]["messages"])
        self.assertEqual((result["summary"], result["model"], result["covers"]), ("Summary: the bill is due.", "synthetic-local-model", "messages 1 to 3 of 3"))
        self.assertEqual({(c["n"], c["kind"]) for c in result["candidates"]}, {(1, "money"), (1, "date"), (1, "task"), (2, "date")})
        from apps.ml_engine.services.hybrid_intelligence import SKILLS
        self.assertIn("chat_summary", SKILLS)  # never routed to Gemini

    def test_upload_api_and_share_target_wait_for_confirmation(self):
        self.client.force_login(self.owner)
        upload = SimpleUploadedFile("WhatsApp Chat with Synthetic Asha.txt", ANDROID.encode(), content_type="text/plain")
        data = self.client.post("/api/whatsapp-chats/", {"chat": upload}).json()
        self.assertEqual(data["imported"]["added"], 3)
        planted = SimpleUploadedFile("WhatsApp Chat - Planted.txt", IPHONE.encode(), content_type="text/plain")  # audit 2026-12-22 (S11)
        self.assertEqual(self.client.post("/whatsapp-share/", {"chat": planted}, headers={"Sec-Fetch-Site": "same-site"}).status_code, 403)
        self.assertEqual(self.client.get("/api/whatsapp-chats/").json()["shared"], "")
        shared = SimpleUploadedFile("WhatsApp Chat - Synthetic Family.txt", IPHONE.encode(), content_type="text/plain")
        response = self.client.post("/whatsapp-share/", {"chat": shared})
        self.assertEqual(response["Location"], "/documents/#whatsappChats")
        listing = self.client.get("/api/whatsapp-chats/").json()
        self.assertEqual((listing["shared"], len(listing["chats"])), ("Synthetic Family", 1))  # held, not imported
        confirmed = self.client.post("/api/whatsapp-chats/", {"action": "import_shared"}, content_type="application/json").json()
        self.assertEqual((confirmed["imported"]["added"], confirmed["shared"], len(confirmed["chats"])), (3, "", 2))
        self.client.force_login(self.other)
        self.assertEqual(self.client.get("/api/whatsapp-chats/").json()["chats"], [])


class ChatToReminderTests(TestCase):
    """ASSIST2-023: an item found in a chat becomes a reminder only when the person saves it, with words and day checked."""

    def setUp(self):
        import datetime
        from pathlib import Path
        from django.test import override_settings
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-wa-remind-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(root)}))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.today = datetime.date(2026, 12, 3)
        self.enterContext(patch("django.utils.timezone.localdate", return_value=self.today))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-wa-remind", password="synthetic-pass-123")
        self.other = users.create_user("synthetic-wa-remind-other", password="synthetic-pass-123")

    def test_saved_only_with_valid_words_and_day_and_only_for_the_owner(self):
        from apps.ml_engine.services import chat_reminders
        self.client.force_login(self.owner)
        post = lambda body: self.client.post("/api/whatsapp-chats/", {"action": "remind", **body}, content_type="application/json")
        self.assertEqual(post({"text": "Pay the synthetic electricity bill", "due": "2026-12-02"}).status_code, 400)  # past
        self.assertEqual(post({"text": "x" * 201, "due": "2026-12-05"}).status_code, 400)
        self.assertEqual(post({"text": "Pay the bill", "due": "2028-01-01"}).status_code, 400)  # over a year ahead
        self.assertEqual(post({"text": "Pay the bill", "due": "soon"}).status_code, 400)
        self.assertEqual(chat_reminders.listing(self.owner)["items"], [])
        response = post({"text": "  Pay the synthetic   electricity bill ", "due": "2026-12-05"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Saved", response.json()["reminder"]["message"])
        self.assertEqual([(i["text"], i["when"]) for i in chat_reminders.listing(self.owner)["items"]],
                         [("Pay the synthetic electricity bill", "On 05 Dec 2026")])
        self.assertEqual(chat_reminders.listing(self.other)["items"], [])

    def test_a_money_item_becomes_a_spend_only_when_saved_with_valid_values_and_only_for_the_owner(self):
        from decimal import Decimal
        from apps.expenses.models import Expense
        from alfred_ai.services import whatsapp_import
        found = whatsapp_import.candidates([{"at": "2026-12-01T10:00:00", "sender": "Synthetic Friend", "text": "Paid Rs. 1,250.50 for the synthetic dinner"}])
        self.assertEqual([(c["kind"], c.get("amount")) for c in found if c["kind"] == "money"], [("money", "1250.50")])
        self.client.force_login(self.owner)
        post = lambda body: self.client.post("/api/whatsapp-chats/", {"action": "spend", **body}, content_type="application/json")
        good = {"description": "Synthetic dinner", "amount": "1250.50", "day": "2026-12-01"}
        for bad in ({"amount": "0"}, {"amount": "-5"}, {"amount": "12.345"}, {"amount": "NaN"}, {"amount": "1000000"},
                    {"day": "2026-12-04"}, {"day": "2025-11-01"}, {"day": "soon"}, {"description": ""}, {"description": "x" * 121}):
            self.assertEqual(post({**good, **bad}).status_code, 400, bad)
        self.assertFalse(Expense.objects.exists())  # nothing is saved by itself or from a bad form
        response = post(good)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Added", response.json()["spend"]["message"])
        spend = Expense.objects.get()
        self.assertEqual((spend.user, spend.amount, spend.transaction_date.isoformat(), spend.direction, spend.description),
                         (self.owner, Decimal("1250.50"), "2026-12-01", "debit", "Synthetic dinner"))
