"""DATA-04, DATA-10, AI-27, AI-28, AI-29, AI-33: slow home calls hold no database lock and run once, a told index watch can be
marked as read, and a request is only read as what it says."""
from datetime import date
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings

from apps.ml_engine.services import assistant_actions, chat_reminders, home_control, standing_permissions, task_bots
from tests.test_persistent_memory import SyntheticEmbeddings

TODAY = date(2027, 3, 10)  # a Wednesday
PLUG = {"entity_id": "switch.tv_plug", "state": "off", "attributes": {"friendly_name": "TV Plug"}}


class ActionTests(TestCase):
    def setUp(self):
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=self.enterContext(TemporaryDirectory(prefix="alfred-actions-synthetic-"))))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch.object(home_control, "connection", return_value={"url": "http://127.0.0.1:1", "token": "x"}))
        self.owner = get_user_model().objects.create_user("synthetic-actions")
        self.level, self.depths, self.switched, self.during = len(connection.savepoint_ids), [], 0, None
        self.states = [PLUG]
        self.enterContext(patch.object(home_control, "_call", self.home))

    def home(self, _saved, method, _path, body=None):
        self.depths.append(len(connection.savepoint_ids) - self.level)  # 0: no transaction of ALFRED's own is open
        if method == "GET":
            return self.states
        self.switched += 1
        if self.during:
            self.during()
        return []

    def card(self, text="turn on the tv plug"):
        return assistant_actions.prepare(self.owner, text, TODAY)

    def confirm(self, card):
        return assistant_actions.confirm(self.owner, card["proposal_id"], card["action"], card["fields"])

    def test_home_assistant_is_called_outside_any_transaction_and_once(self):
        card, seen = self.card(), []

        def second_tap():
            for act in (lambda: self.confirm(card), lambda: assistant_actions.cancel(self.owner, card["proposal_id"])):
                with self.assertRaises(assistant_actions.ActionConflict) as caught:
                    act()
                seen.append(str(caught.exception))
        self.during = second_tap
        self.assertEqual(self.confirm(card)["message"], "Turned on TV Plug.")
        self.assertEqual(set(self.depths), {0})
        self.assertTrue(all("already being done" in text for text in seen) and len(seen) == 2, seen)
        self.assertTrue(self.confirm(card)["already_applied"])
        self.assertEqual(self.switched, 1)

    def test_a_failed_switch_can_be_tried_again_with_the_same_card(self):
        card = self.card()
        self.during = lambda: (_ for _ in ()).throw(home_control.HomeError("Home Assistant is not answering on your home network."))
        with self.assertRaisesRegex(assistant_actions.ActionConflict, "not answering"):
            self.confirm(card)
        self.during = None
        self.assertEqual(self.confirm(card)["message"], "Turned on TV Plug.")

    def test_a_relay_that_may_open_a_door_is_never_switched_but_its_light_is(self):
        named = lambda entity, name: {"entity_id": entity, "state": "off", "attributes": {"friendly_name": name}}
        for entity, name, may in (("switch.front_door", "Front Door", False), ("switch.relay_4", "Shop shutter", False),
                                  ("light.front_door", "Front Door Light", True), ("switch.tv_plug", "TV Plug", True)):
            self.assertEqual(home_control.allowed(named(entity, name)), may, name)

    def test_cutting_expenses_is_not_a_device(self):
        self.assertIsNone(assistant_actions.propose(self.owner, "Cut my monthly expenses by 10%", TODAY, smart=False))
        with self.assertRaises(assistant_actions.ActionError):
            assistant_actions.propose(self.owner, "turn on the kitchen light", TODAY, smart=False)

    def test_what_the_model_read_is_always_shown_before_it_runs(self):
        standing_permissions.remember(self.owner, "home_switch", {"entity_id": "switch.tv_plug"}, "Turned on TV Plug.")
        with patch("apps.ml_engine.services.smart_actions.understand", return_value="turn on the tv plug"):
            guessed = self.card("make it a film evening please")
        self.assertIsNone(standing_permissions.run(self.owner, guessed))
        self.assertEqual(self.switched, 0)
        self.assertEqual(standing_permissions.run(self.owner, self.card())["message"], "Turned on TV Plug.")

    def test_next_friday_is_the_one_in_the_next_week(self):
        # 10 March 2027 is a Wednesday: this week's Friday is the 12th, next week's is the 19th.
        for text, due in (("remind me next friday to call mum", "2027-03-19"), ("remind me to call mum next friday", "2027-03-19"),
                          ("remind me on friday to call mum", "2027-03-12"), ("remind me to call mum next week", "2027-03-17")):
            fields = chat_reminders.propose(self.owner, text, TODAY)["fields"]
            self.assertEqual((fields["text"], fields["due"]), ("call mum", due), text)

    def test_a_told_index_watch_stays_until_it_is_marked_as_read(self):
        def watch(level):
            chat_reminders.apply(self.owner, "add_watch", {"index": "nifty", "below": level}, TODAY)
        watch("22000.00")
        with patch.object(chat_reminders, "latest_close", return_value=(Decimal("21980.15"), TODAY)):
            first = task_bots.run(self.owner, "market_watches", TODAY, trigger="schedule")
            self.assertEqual(len(first["items"]), 1)
            task_bots.run(self.owner, "market_watches", TODAY, trigger="schedule")  # nothing new: the unread notice stays
            watch("21990.00")
            both = task_bots.run(self.owner, "market_watches", TODAY, trigger="schedule")
        self.assertEqual(len(both["items"]), 2)
        waiting = task_bots.pending(self.owner)
        self.assertEqual([proposal["proposal_id"] for proposal in waiting], [both["proposal_id"]])
        done = task_bots.confirm(self.owner, both["proposal_id"], [item["id"] for item in both["items"]], both["fingerprint"], TODAY)
        self.assertIn("Marked as reviewed", done["message"])
        self.assertEqual(task_bots.pending(self.owner), [])

    def test_a_routine_with_a_device_nobody_has_is_refused_when_it_is_saved(self):
        from apps.ml_engine.services import routines
        with self.assertRaisesRegex(chat_reminders.ReminderError, "cut the disco ball"):
            routines.propose(self.owner, 'when I say "party time", cut the disco ball')
