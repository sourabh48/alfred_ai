"""ALFRED 3.0 assistant (L3-ASSIST): what is next today, announcements to an open display, and the household benchmark. Synthetic only."""
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import google_sync
from apps.ml_engine.services import alarm_clock, announcements, day_ahead, everyday
from apps.ml_engine.services.chat_reminders import ReminderError
from scripts import benchmark_household
from tests.test_persistent_memory import SyntheticEmbeddings


def at(text):
    return datetime.fromisoformat(f"{text}:00+00:00")


def event(title, begins, ends=None, **more):
    return {"id": title, "title": title, "begins": begins, "ends": ends, "all_day": False, "private": False, "place": "", **more}


class Fixtures(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(prefix="alfred-assist-synthetic-"))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(Path(folder) / "vault")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": folder}))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch.object(alarm_clock, "_sound"))
        cache.clear()
        for state in (announcements._open, announcements._said, alarm_clock._waiting, alarm_clock._ringing, alarm_clock._stale):
            state.clear()
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-asker"), users.create_user("synthetic-neighbour")


class NextTodayTests(Fixtures):
    def setUp(self):
        super().setUp()
        self.enterContext(timezone.override("UTC"))
        self.reads, self.events = True, []
        self.enterContext(patch.object(google_sync, "status", side_effect=lambda user: {"reads_calendar": self.reads}))
        self.enterContext(patch.object(google_sync, "calendar_events", side_effect=lambda user, first: self.events if user == self.owner else []))

    def ask(self, text="What's next today?", now="2027-01-31T10:00", user=None):
        return everyday.run(user or self.owner, text, at(now))

    def test_the_rest_of_the_day_in_order_with_what_is_on_now(self):
        self.events = [event("Synthetic stand-up", at("2027-01-31T09:45"), at("2027-01-31T10:15")), event("Synthetic breakfast", at("2027-01-31T08:00"), at("2027-01-31T08:30")),
                       event("Synthetic dentist", at("2027-01-31T15:05"), at("2027-01-31T15:30")), event("Synthetic fair", date(2027, 1, 30), date(2027, 1, 31), all_day=True)]
        self.ask("remind me to call the plumber at 6 pm")
        self.ask("set an alarm for 6 am tomorrow")  # 1 February: another day
        self.ask("set a timer for 10 minutes")
        said = self.ask()
        self.assertEqual(said, "Now, until 10:15 am: Synthetic stand-up. Next: Synthetic dentist at 3:05 pm, in 5 hours 5 minutes. Then: call the plumber at 6:00 pm. All day: Synthetic fair.")
        self.assertEqual(self.ask("when is my next meeting"), "Now, until 10:15 am: Synthetic stand-up. Next: Synthetic dentist at 3:05 pm, in 5 hours 5 minutes. All day: Synthetic fair.")
        self.assertEqual(self.ask(now="2027-01-31T23:30"), "All day: Synthetic fair.")
        self.assertEqual(self.ask(user=self.other), "Nothing more is planned for today.")  # nobody else's day

    def test_what_is_due_today_is_named_from_the_same_list_as_home(self):
        rows = [{"id": "bill:a:2027-01-31", "title": "Synthetic bill", "detail": "", "url": ""}, {"id": "bill:b:2027-02-01", "title": "Later bill", "detail": "", "url": ""}]
        with patch("alfred_ai.services.home_today._sources", return_value=(("Bills", lambda user, today: rows), ("Papers", lambda user, today: 1 / 0))):
            with self.assertLogs(day_ahead.LOGGER, "WARNING"):
                self.assertEqual(self.ask(), "Due today: Synthetic bill. Papers could not be read just now.")

    def test_a_calendar_that_is_missing_or_fails_is_said(self):
        self.reads = False
        self.assertEqual(self.ask(), "Nothing more is planned for today. Your Google Calendar is not connected, so its events are not counted.")
        self.reads = True
        with patch.object(google_sync, "calendar_events", side_effect=google_sync.SyncError("private words")), self.assertLogs(day_ahead.LOGGER, "WARNING") as log:
            self.assertEqual(self.ask(), "Nothing more is planned for today. Your Google Calendar could not be read just now.")
        self.assertNotIn("private words", str(log.output))

    def test_only_questions_about_the_day_are_taken(self):
        for text in ("what's next today", "what is on today", "what do I have today", "what's my schedule today", "what's next on my calendar", "Hey Alfred, what's left for today?"):
            with self.subTest(text=text):
                self.assertTrue(day_ahead.ASKED.match(everyday._command(text)))
        for text in ("what's today", "what's next", "what is next in the story", "what's on my shopping list", "what is due today", "what's the date today"):
            with self.subTest(text=text):
                self.assertIsNone(day_ahead.run(self.owner, everyday._command(text), at("2027-01-31T10:00")))


class AnnouncementTests(Fixtures):
    def say(self, text, user=None):
        return everyday.run(user or self.owner, text)

    def poll(self, name=None, user=None):
        self.client.force_login(user or self.owner)
        return self.client.get("/api/display/", {"parts": "", **({} if name is None else {"name": name})}).json()["announcement"]

    def test_it_reaches_the_chosen_display_of_the_same_person_only(self):
        self.assertIsNone(self.poll("Kitchen"))
        self.poll("Hall")
        self.poll("Kitchen", self.other)
        self.assertIn('Announced on Kitchen: "dinner is ready"', self.say("Announce on the kitchen display: dinner is ready!"))
        self.assertEqual(self.poll("Kitchen")["text"], "Dinner is ready")
        self.assertEqual((self.poll("Hall"), self.poll("Kitchen", self.other)), (None, None))
        for text in ("announce in the hall that <b>dinner</b> is ready", "tell the hall display <b>dinner</b> is ready", "announce <b>dinner</b> is ready in the hall"):
            with self.subTest(text=text):
                self.assertIn("Announced on Hall", self.say(text))
                self.assertEqual(self.poll("Hall")["text"], "<b>dinner</b> is ready")  # escaped by the page, which writes it as text
        self.client.logout()
        self.assertEqual(self.client.get("/api/display/?parts=&name=Hall").status_code, 401)

    def test_an_unclear_or_closed_display_is_asked_about_and_nothing_is_said(self):
        with self.assertRaisesMessage(ReminderError, "No wall display is open."):
            self.say("announce dinner is ready")
        self.poll()  # a display nobody named
        self.assertIn("Announced on Wall display", self.say("announce dinner is ready in the garden"))
        self.assertEqual(self.poll()["text"], "Dinner is ready in the garden")  # no display called garden: the words stay whole
        self.poll("Kitchen")
        for text, reason in (("announce dinner is ready", "Say which display"), ("announce on the garden display: dinner", "That display is not open now. Open now: Kitchen, Wall display."),
                             ("tell the garden display dinner", "not open now"), ("announce on the kitchen display: ...", "Say what to announce"), ("announce on kitchen: " + "a" * 201, "under 200")):
            with self.subTest(text=text), self.assertRaisesMessage(ReminderError, reason):
                self.say(text)
        self.assertIsNone(self.poll("Kitchen"))
        self.assertIsNone(self.say("tell me about display screens"))

    def test_an_announcement_ends_and_a_display_that_stopped_asking_is_closed(self):
        now = timezone.now()
        self.poll("Kitchen")
        self.say("announce dinner is ready")
        with patch("django.utils.timezone.now", return_value=now + timedelta(minutes=2, seconds=5)):
            self.assertEqual(announcements.displays(self.owner), {})
            self.assertIsNone(announcements.seen(self.owner, "Kitchen"))


class HouseholdBenchmarkTests(Fixtures):
    def test_all_fifty_tasks_are_answered_rightly_on_made_up_data(self):
        # No task may need the model: the same sum once came back as a spend card from it.
        with patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner", side_effect=AssertionError("The model was asked")):
            rows = benchmark_household.measure()
        self.assertEqual(len(rows), 50)
        self.assertEqual([(row["task"], row["answer"]) for row in rows if not row["ok"]], [])
        found = benchmark_household.summary(rows, [])
        self.assertEqual((found["tasks"], found["right"], found["blocked_addresses"]), (50, 50, []))
        self.assertGreater(found["slowest_ms"], 0)
        self.assertIn("nothing about being better", found["not_measured"])
