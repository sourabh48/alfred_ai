"""ALFRED on Telegram: only a code-linked private chat is answered, never with money, documents or saved history."""
import inspect
import json
import os
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import telegram_bot
from apps.budgets.models import Budget
from apps.expenses.models import BankAccount, Expense
from apps.mobility.models import TravelPlan

TOKEN = {"ALFRED_TELEGRAM_BOT_TOKEN": "123456789:" + "A" * 35}


class TelegramBotTests(TestCase):
    def setUp(self):
        cache.clear()
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-telegram-synthetic-")),
                                                  **TOKEN}))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-telegram-owner", password="synthetic-pass-123")
        self.other = users.create_user("synthetic-telegram-other", password="synthetic-pass-123")

    def linked(self, user=None, chat=111):
        self.assertTrue(telegram_bot.reply_to(chat, "/link " + telegram_bot.new_code(user or self.owner)).startswith("Linked."))
        return chat

    def test_only_a_chat_linked_with_a_fresh_code_is_answered(self):
        self.assertIn("not linked", telegram_bot.reply_to(111, "/trip"))
        code = telegram_bot.new_code(self.owner)
        self.assertTrue(telegram_bot.reply_to(111, f"/link {code}").startswith("Linked."))
        self.assertIn("expired", telegram_bot.reply_to(222, f"/link {code}"))  # one use only
        for _ in range(5):
            telegram_bot.reply_to(333, "/link 00000000")
        self.assertIn("Too many", telegram_bot.reply_to(333, "/link " + telegram_bot.new_code(self.other)))
        self.assertEqual(telegram_bot.links_for(self.owner), ["111"])
        self.assertIn("Unlinked", telegram_bot.reply_to(111, "/unlink"))
        self.assertIn("not linked", telegram_bot.reply_to(111, "/trip"))

    def test_each_chat_sees_only_its_own_persons_trip_and_follow_ups(self):
        today = timezone.localdate()
        TravelPlan.objects.create(user=self.other, title="Synthetic Other Trip", start_date=today + timedelta(days=1), status="planned")
        TravelPlan.objects.create(user=self.owner, title="Synthetic Hills", destination="Synthetic Valley",
                                  start_date=today + timedelta(days=5), status="planned")
        chat = self.linked()
        reply = telegram_bot.reply_to(chat, "/trip")
        self.assertIn("Synthetic Hills to Synthetic Valley", reply)
        self.assertNotIn("Other", reply)
        self.assertEqual(telegram_bot.reply_to(chat, "/followups"), "No career follow-ups are due.")

    def test_money_notices_never_reach_telegram(self):
        today = timezone.localdate()
        account = BankAccount.objects.create(user=self.owner, account_number="SYNTG01", account_type="savings", current_balance="50000.00", currency="INR")
        Expense.objects.create(user=self.owner, bank_account=account, amount="12000.50", category="Groceries", transaction_date=today,
                               direction="debit", currency="INR")
        Budget.objects.create(user=self.owner, month=today.strftime("%b %Y"), base_budget="10000.00", inflation_adjusted="10000.00", currency="INR")
        reply = telegram_bot.reply_to(self.linked(), "/notices")
        for private in ("₹", "12,000", "50000", "budget", "SYNTG01"):
            self.assertNotIn(private, reply)
        self.assertIn("Google Maps", reply)  # a non-money notice still comes through

    def test_questions_are_public_only_and_never_use_saved_history(self):
        chat = self.linked()
        with patch("apps.ml_engine.services.web_lookup.search") as search:
            self.assertIn("looks personal", telegram_bot.reply_to(chat, "my account 123456789012 balance"))
        search.assert_not_called()
        web = [{"ref": "web-1", "classification": "public_web_result", "url": "https://en.wikipedia.org/wiki/Lima", "data": {"title": "Lima"}}]
        with override_settings(ALFRED_ASSISTANT_AUTO_WEB=True), patch("apps.ml_engine.services.web_lookup.search", return_value=web), \
                patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner.reason", return_value="Lima [web-1].") as reason, \
                patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner.use_quick_model"), \
                patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner.__init__", return_value=None):
            reply = telegram_bot.reply_to(chat, "What is the capital of Peru?")
        self.assertEqual(reply, "Lima [web-1].\n\nSources:\nhttps://en.wikipedia.org/wiki/Lima")
        self.assertEqual(set(reason.call_args.args[0]), {"query", "sources", "response_style"})  # no memories, history or records

    def test_polling_answers_private_chats_once_and_ignores_groups(self):
        chat = self.linked()
        updates = [{"update_id": 7, "message": {"chat": {"id": chat, "type": "private"}, "text": "/help"}},
                   {"update_id": 8, "message": {"chat": {"id": -5, "type": "group"}, "text": "/trip"}}]
        calls = []

        def call(method, body, **kwargs):
            calls.append((method, body))
            return updates if method == "getUpdates" else {}
        with patch.object(telegram_bot, "_call", side_effect=call):
            self.assertEqual(telegram_bot.poll_once(wait=0), 1)
            self.assertLess(inspect.signature(telegram_bot.poll_once).parameters["wait"].default, 5)  # public_http reads for 5 s at most
            updates = []
            telegram_bot.poll_once(wait=0)
        sent = [body for method, body in calls if method == "sendMessage"]
        self.assertEqual([body["chat_id"] for body in sent], [chat])
        self.assertEqual(calls[-1], ("getUpdates", {"offset": 9, "timeout": 0, "allowed_updates": ["message"]}))

    def test_a_failed_send_does_not_log_the_token(self):
        updates = [{"update_id": 1, "message": {"chat": {"id": 5, "type": "private"}, "text": "/help"}}]
        with patch.object(telegram_bot, "_call", side_effect=lambda method, body, **k: updates if method == "getUpdates" else 1 / 0), \
                self.assertLogs("alfred_ai.services.telegram_bot", "WARNING") as logs:
            telegram_bot.poll_once(wait=0)
        self.assertNotIn(TOKEN["ALFRED_TELEGRAM_BOT_TOKEN"], "\n".join(logs.output))

    def test_settings_gives_a_code_only_when_a_bot_is_set_up(self):
        self.client.force_login(self.owner)
        data = self.client.post("/api/settings/telegram/", json.dumps({"action": "code"}), content_type="application/json").json()
        self.assertRegex(data["code"], r"^\d{8}$")
        with patch.dict(os.environ, {"ALFRED_TELEGRAM_BOT_TOKEN": "not-a-token"}):
            data = self.client.post("/api/settings/telegram/", json.dumps({"action": "code"}), content_type="application/json").json()
        self.assertFalse(data["configured"]); self.assertIsNone(data["code"])
        self.linked()
        self.assertEqual(self.client.get("/api/settings/telegram/").json()["linked"], 1)
        self.client.post("/api/settings/telegram/", json.dumps({"action": "unlink"}), content_type="application/json")
        self.assertEqual(telegram_bot.links_for(self.owner), [])
        self.assertEqual(self.client.post("/api/settings/telegram/", "{}", content_type="application/json").status_code, 400)


class TelegramBriefingPushTests(TestCase):
    """ASSIST2-004: off by default; the person switches it on; once a day at their hour, only to their own linked chats."""

    def setUp(self):
        from datetime import date, datetime
        from zoneinfo import ZoneInfo
        from apps.loans.models import Loan
        cache.clear()
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-telegram-push-")), **TOKEN}))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-push-owner", password="unused-synthetic-pass-1")
        self.other = users.create_user("synthetic-push-other", password="unused-synthetic-pass-1")
        common = dict(loan_type="personal", principal="100000", interest_rate="12", tenure_months=24, remaining_balance="60000")
        Loan.objects.create(user=self.owner, lender="Synthetic Push Bank", emi="5000", start_date=date(2026, 1, 13), **common)
        Loan.objects.create(user=self.other, lender="Other Push Bank", emi="7000", start_date=date(2026, 1, 12), **common)
        for user, chat in ((self.owner, 111), (self.owner, 112), (self.other, 222)):
            telegram_bot.reply_to(chat, "/link " + telegram_bot.new_code(user))
        self.at = lambda hour, day=10: patch("django.utils.timezone.localtime",
                                             return_value=datetime(2027, 3, day, hour, 5, tzinfo=ZoneInfo("Asia/Kolkata")))
        self.sent = self.enterContext(patch.object(telegram_bot, "send"))

    def test_off_by_default_sends_nothing(self):
        self.assertEqual(telegram_bot.push_setting(self.owner), {"on": False, "hour": 7})
        with self.at(7):
            self.assertEqual(telegram_bot.push_due(), 0)
        self.sent.assert_not_called()

    def test_on_sends_the_full_briefing_once_at_the_hour_to_the_persons_own_chats(self):
        telegram_bot.set_push(self.owner, True, 7)
        with self.at(6):
            self.assertEqual(telegram_bot.push_due(), 0)
        with self.at(7):
            self.assertEqual(telegram_bot.push_due(), 2)
        self.assertEqual(sorted(call.args[0] for call in self.sent.call_args_list), ["111", "112"])
        text = self.sent.call_args.args[1]
        self.assertTrue(text.startswith("ALFRED briefing for Wednesday 10 March\n"))
        self.assertIn("Synthetic Push Bank", text)
        self.assertNotIn("Other Push Bank", text)
        with self.at(7):
            self.assertEqual(telegram_bot.push_due(), 0)  # once a day
        with self.at(7, day=11):
            self.assertEqual(telegram_bot.push_due(), 2)
        telegram_bot.set_push(self.owner, False)
        with self.at(7, day=12):
            self.assertEqual(telegram_bot.push_due(), 0)

    def test_items_from_the_private_vault_go_out_only_as_a_count(self):
        from datetime import date
        from django.test import override_settings
        from alfred_ai.services.briefing import as_text, build
        from apps.ml_engine.services import bills, chat_reminders, household, task_bots
        from tests.test_bills import bill
        from tests.test_household import thing
        from tests.test_persistent_memory import SyntheticEmbeddings
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=self.enterContext(TemporaryDirectory(prefix="alfred-telegram-vault-"))))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        today = date(2027, 3, 10)
        bills.change(self.owner, "save_bill", bill(name="Synthetic Secret Power", due_on="2027-03-12"), 0)
        household.change(self.owner, "save_thing", thing(name="Synthetic Secret Passport", ends_on="2027-03-15", ending="expiry"), household.load(self.owner)["revision"])
        chat_reminders.apply(self.owner, "add_reminder", {"text": "see the Synthetic Secret Doctor", "due": "2027-03-10", "monthly_day": None}, today)
        review = [{"bot": "household", "items": task_bots.household(self.owner, today)}]
        telegram_bot.set_push(self.owner, True, 7)
        with patch.object(task_bots, "pending", return_value=review), self.at(7):
            here = as_text(build(self.owner, today))
            self.assertEqual(telegram_bot.push_due(), 2)
        text = self.sent.call_args.args[1]
        for word in ("Secret Power", "Secret Passport", "Secret Doctor"):
            self.assertIn(word, here)  # Home and the briefing page keep the words
        self.assertNotIn("Secret", text)
        self.assertNotIn("1,840", text)
        self.assertIn("3 private items: open ALFRED", text)
        self.assertIn("Synthetic Push Bank", text)
        # A long day: the line about what is left out counts and names only the parts that may be sent.
        many = [{"id": f"value:{n}", "title": f"Synthetic alert {n}", "detail": "", "url": "/investments/"} for n in range(14)]
        with patch.object(task_bots, "BOTS", dict(task_bots.BOTS, value_alerts=("Value alerts", 1, lambda user, day: many, ""))), self.at(7, day=11):
            self.assertEqual(telegram_bot.push_due(), 2)
        text = self.sent.call_args.args[1]
        self.assertRegex(text, r"Not shown: \d+ more: Value alert \d+\.\nPrivate: 3 private items: open ALFRED")
        for word in ("Secret", "Household", "Reminder"):
            self.assertNotIn(word, text)

    def test_quiet_hours_move_the_briefing_to_their_end(self):
        from alfred_ai.services import web_push
        telegram_bot.set_push(self.owner, True, 6)
        web_push.set_quiet(self.owner, [22, 8])
        for hour, sent in ((6, 0), (7, 0), (8, 2), (9, 0)):
            with self.subTest(hour=hour), self.at(hour):
                self.assertEqual(telegram_bot.push_due(), sent)

    def test_a_failed_send_is_not_repeated_that_day_and_no_token_means_nothing(self):
        telegram_bot.set_push(self.owner, True, 7)
        self.sent.side_effect = OSError("offline")
        with self.at(7), self.assertLogs("alfred_ai.services.telegram_bot", "WARNING"):
            self.assertEqual(telegram_bot.push_due(), 0)
        self.sent.side_effect = None
        with self.at(7):
            self.assertEqual(telegram_bot.push_due(), 0)
        with patch.dict(os.environ, {"ALFRED_TELEGRAM_BOT_TOKEN": "not-a-token"}), self.at(7, day=11):
            self.assertEqual(telegram_bot.push_due(), 0)

    def test_settings_switch_is_each_persons_own_and_validated(self):
        self.client.force_login(self.owner)
        post = lambda body: self.client.post("/api/settings/telegram/", json.dumps(body), content_type="application/json")
        self.assertEqual(post({"action": "push", "on": True, "hour": 8}).json()["push"], {"on": True, "hour": 8})
        self.assertEqual(telegram_bot.push_setting(self.other), {"on": False, "hour": 7})
        for body in ({"action": "push", "on": "yes"}, {"action": "push", "on": True, "hour": 24}, {"action": "push", "on": True, "hour": True}):
            with self.subTest(body=body):
                self.assertEqual(post(body).status_code, 400)
        self.assertEqual(self.client.get("/api/settings/telegram/").json()["push"], {"on": True, "hour": 8})
