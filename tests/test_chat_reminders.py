"""ASSIST2-010: reminders and watches asked for in chat are saved only on Confirm, owner-only, and told on their day."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from alfred_ai.services import briefing
from apps.investments.models import Investment
from apps.ml_engine.services import chat_reminders, task_bots
from apps.ml_engine.services.assistant_actions import ActionError, propose
from tests.test_persistent_memory import SyntheticEmbeddings

TODAY = date(2027, 3, 10)  # a Wednesday


class ChatReminderTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-chat-reminders-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch("django.utils.timezone.localdate", return_value=TODAY))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-reminder-owner"), users.create_user("synthetic-reminder-other")
        self.client.force_login(self.owner)

    def ask(self, text, user=None):
        if user:
            self.client.force_login(user)
        response = self.client.post("/api/ai/actions/propose/", {"text": text}, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def confirm(self, proposal):
        return self.client.post("/api/ai/actions/confirm/", {**proposal, "confirmed": True}, content_type="application/json")

    def test_wordings_read_as_the_right_dates(self):
        cases = {"remind me to pay rent on the 5th": ("pay rent", "2027-04-05", None),
                 "Remind me to pay rent every month on the 5th.": ("pay rent", "2027-04-05", 5),
                 "remind me to renew insurance on the 31st of every month": ("renew insurance", "2027-03-31", 31),
                 "remind me to check in on mum tomorrow": ("check in on mum", "2027-03-11", None),
                 "remind me to file the return on 31 July 2027": ("file the return", "2027-07-31", None),
                 "remind me to call the bank in 3 days": ("call the bank", "2027-03-13", None),
                 "remind me to water plants today": ("water plants", "2027-03-10", None),
                 "remind me on 31 december to pay rent": ("pay rent", "2027-12-31", None),
                 "remind me in 2 days to call the bank": ("call the bank", "2027-03-12", None),
                 "remind me tomorrow to check in on mum": ("check in on mum", "2027-03-11", None),
                 "remind me every month on the 5th to pay rent": ("pay rent", "2027-04-05", 5)}
        for text, (task, due, monthly) in cases.items():
            with self.subTest(text=text):
                fields = propose(self.owner, text, TODAY)["fields"]
                self.assertEqual((fields["text"], fields["due"], fields["monthly_day"]), (task, due, monthly))
        for text in ("remind me to pay rent", "remind me to pay rent on 1 January 2020", "remind me to pay on the 45th",
                     "remind me on 1 January 2020 to pay rent", "remind me on the 45th to pay rent"):
            with self.subTest(text=text), self.assertRaises(ActionError):
                propose(self.owner, text, TODAY)

    def test_nothing_is_saved_before_confirm_and_a_confirmed_reminder_is_owner_only(self):
        proposal = self.ask("remind me to pay Synthetic rent every month on the 12th")["proposal"]
        self.assertIn("every month on day 12", proposal["summary"])
        self.assertEqual(chat_reminders.listing(self.owner)["items"], [])
        response = self.confirm(proposal)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["url"], "/ai/insights/#chatReminders")
        self.assertEqual(self.confirm(proposal).json()["already_applied"], True)
        self.assertEqual([item["text"] for item in chat_reminders.listing(self.owner)["items"]], ["pay Synthetic rent"])
        self.assertEqual(chat_reminders.listing(self.other)["items"], [])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get("/api/ai/reminders/").json()["items"], [])

    def test_due_reminders_show_on_home_in_the_briefing_and_can_be_removed(self):
        self.confirm(self.ask("remind me to pay Synthetic rent every month on the 10th")["proposal"])
        self.confirm(self.ask("remind me to post the Synthetic letter on the 20th")["proposal"])
        due = task_bots.chat_reminders(self.owner, TODAY)
        self.assertEqual([item["title"] for item in due], ["Reminder: pay Synthetic rent"])
        self.assertEqual(task_bots.chat_reminders(self.owner, date(2027, 3, 12))[0]["title"], "Reminder: pay Synthetic rent (due 10 Mar)")
        self.assertEqual(task_bots.chat_reminders(self.owner, date(2027, 3, 13)), [])  # monthly: three days, then next month
        self.assertEqual(len(task_bots.chat_reminders(self.owner, date(2027, 3, 25))), 1)  # one-off: until removed
        self.assertIn({"section": "Reminder", "text": "Reminder: pay Synthetic rent. Your monthly reminder.",
                       "url": "/ai/insights/#chatReminders"}, briefing.build(self.owner, TODAY))
        self.assertContains(self.client.get("/"), "Reminder: pay Synthetic rent")
        listing = self.client.get("/api/ai/reminders/").json()
        first = next(item for item in listing["items"] if item["text"] == "pay Synthetic rent")
        stale = self.client.post("/api/ai/reminders/", {"action": "remove", "id": first["id"], "revision": listing["revision"] - 1},
                                 content_type="application/json")
        self.assertEqual(stale.status_code, 409)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post("/api/ai/reminders/", {"action": "remove", "id": first["id"], "revision": 0},
                                          content_type="application/json").status_code, 400)
        self.client.force_login(self.owner)
        left = self.client.post("/api/ai/reminders/", {"action": "remove", "id": first["id"], "revision": listing["revision"]},
                                content_type="application/json").json()
        self.assertEqual([item["text"] for item in left["items"]], ["post the Synthetic letter"])

    def test_index_watch_tells_once_from_the_daily_close(self):
        proposal = self.ask("tell me if Nifty falls below 22,000")["proposal"]
        self.assertEqual((proposal["action"], proposal["fields"]), ("add_watch", {"index": "nifty", "below": "22000.00"}))
        self.confirm(proposal)
        with patch.object(chat_reminders, "latest_close", return_value=(Decimal("22150.40"), TODAY)) as close:
            self.assertEqual(task_bots.market_watches(self.owner, TODAY), [])
        close.assert_called_once_with("nifty")
        with patch.object(chat_reminders, "latest_close", return_value=(Decimal("21980.15"), TODAY)):
            told = task_bots.market_watches(self.owner, TODAY)
            again = task_bots.market_watches(self.owner, TODAY)
        self.assertEqual(len(told), 1)
        self.assertIn("21,980.15", told[0]["detail"])
        self.assertIn("never buys or sells", told[0]["detail"])
        self.assertEqual(again, [])
        self.assertIn("Told you on 2027-03-10", chat_reminders.listing(self.owner)["items"][0]["when"])
        self.assertIn("market_watches", task_bots.NETWORK_BOTS)

    def test_watch_on_a_holding_becomes_its_value_alert_and_other_questions_stay_chat(self):
        row = Investment.objects.create(user=self.owner, asset_name="Synthetic Fund", asset_type="equity", current_value="1000.00", currency="INR")
        Investment.objects.create(user=self.other, asset_name="Other Fund", asset_type="equity", current_value="1000.00", currency="INR")
        proposal = self.ask("tell me when Synthetic Fund goes above 1500")["proposal"]
        self.assertEqual(proposal["fields"], {"id": row.pk, "above": "1500.00"})
        self.assertEqual(self.confirm(proposal).json()["url"], "/investments/#investmentValueAlerts")
        alerts = self.client.get("/api/investments/value-alerts/").json()["items"]
        self.assertEqual((alerts[0]["id"], alerts[0]["above"], alerts[0]["below"]), (row.pk, "1500.00", None))
        self.assertIsNone(self.ask("tell me if Other Fund falls below 10")["proposal"])  # another person's holding is not found
        self.assertIsNone(self.ask("tell me if my rent is above 20000")["proposal"])
