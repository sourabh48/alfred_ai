"""ASSIST2-025: alarms, timers, timed reminders and lists from chat; what rings, stops, snoozes and is missed. Synthetic only."""
import os
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.ml_engine.services import alarm_clock, everyday
from apps.ml_engine.services.chat_reminders import ReminderError, listing, listing_raw
from apps.ml_engine.services.quick_maths import quick_maths
from tests.test_persistent_memory import SyntheticEmbeddings


def at(day, hour, minute=0):
    return timezone.make_aware(datetime(2027, 3, day, hour, minute))


NOW = at(10, 20, 30)  # Wednesday 10 March 2027, 8:30 in the evening


class QuickMathsTests(SimpleTestCase):
    def test_sums_and_conversions_are_exact_and_other_questions_pass_by(self):
        cases = {"what is 18% of 2,450?": "18% of 2450 = 441", "23 * 45": "23 * 45 = 1,035", "0.1 + 0.2": "0.1 + 0.2 = 0.3", "12 plus 30 times 2": "12 plus 30 times 2 = 72",
                 "calculate (1500 - 250) / 4": "(1500 - 250) / 4 = 312.5", "how much is 15 percent of 2 lakh": "15 percent of 2 lakh = 30,000",
                 "10 / 3": "10 / 3 = 3.3333", "5 minus 8": "5 minus 8 = -3", "5 / 0": "Nothing can be divided by zero.", "12 x 12": "12 x 12 = 144",
                 "convert 5 miles to km": "5 miles is 8.0467 km.", "how many feet in 2 m": "2 m is 6.5617 feet.", "100 f to c": "100 °F is 37.8 °C.",
                 "-40 celsius in fahrenheit": "-40 °C is -40 °F.", "2 acres in square feet": "2 acres is 87,120 square feet.", "60 mph to km/h": "60 mph is 96.5606 km/h."}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(quick_maths(text), expected)
        gst = "18% GST on 500 is 90, which makes 590."
        for text, expected in {"18% gst on 500": gst, "what is 18 percent GST on Rs. 500?": gst, "add 18% gst to 500": gst, "500 + 18% gst": gst,
                               "500 + 18%": "18% on 500 is 90, which makes 590.", "18% GST on ₹1,499.99": "18% GST on 1,499.99 is 269.9982, which makes 1,769.9882.",
                               "20% off 1500": "20% discount on 1,500 is 300, which leaves 1,200.", "15% discount on 2 lakh": "15% discount on 200,000 is 30,000, which leaves 170,000.",
                               "1500 - 10%": "10% on 1,500 is 150, which leaves 1,350.", "10% tip on 850": "10% tip on 850 is 85, which makes 935."}.items():
            with self.subTest(text=text):
                self.assertEqual(quick_maths(text), expected)
        for text in ("500 with 5%", "18% gst", "what is the gst on 500", "8% interest on 500", "18% gst on my last bill", "24/7", "2026-12-13", "what is 5", "5 kg to km", "what is my balance", "9**9**9", "why is 5 + 5 ten", "()", "1 + ", "how many days in 5 weeks", None):
            with self.subTest(text=text):
                self.assertIsNone(quick_maths(text))

    def test_a_number_too_long_to_convert_gives_no_answer_instead_of_an_error(self):
        self.assertIsNone(quick_maths("convert " + "9" * 60 + " km to miles"))
        self.assertIsNone(quick_maths("9" * 60 + " c to f"))

    def test_the_time_is_told(self):
        from apps.ml_engine.services.instant_answers import instant_answer
        with patch("django.utils.timezone.now", return_value=at(10, 20, 30)):
            self.assertEqual(instant_answer(None, "What time is it?")["answer"], "It is 8:30 pm.")


class EverydayTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-everyday-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch.object(alarm_clock, "_sound"))  # no test makes a sound or opens a window
        self.enterContext(patch.object(alarm_clock, "_announce"))
        self.told = self.enterContext(patch.object(alarm_clock, "_tell"))
        for state in (alarm_clock._waiting, alarm_clock._ringing, alarm_clock._stale):
            state.clear()
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-alarm-owner"), users.create_user("synthetic-alarm-other")
        self.client.force_login(self.owner)

    def say(self, text, now=NOW):
        return everyday.run(self.owner, text, now)

    def only(self):
        (row,) = listing_raw(self.owner).values()
        return row, timezone.localtime(datetime.fromisoformat(row["at"]))

    def clear(self):
        from apps.ml_engine.services.chat_reminders import editing
        with editing(self.owner) as items:
            items.clear()

    def test_alarm_wordings_ring_at_the_right_time(self):
        cases = {
            "Hey alfred set a alarm for 5am tomorrow...": (at(11, 5), "", []), "Set an alarm for 5 a.m. tomorrow.": (at(11, 5), "", []),
            "set alarm for 5": (at(11, 5), "", []), "wake me up at 6:30": (at(11, 6, 30), "", []), "alarm at 9 pm": (at(10, 21), "", []),
            "set an alarm for 9": (at(10, 21), "", []), "wake me at half past five tomorrow": (at(11, 5, 30), "", []),
            "wake me up at quarter to six for the flight": (at(11, 5, 45), "flight", []), "set an alarm for 17:45": (at(11, 17, 45), "", []),
            "please set an alarm for 7 in the evening tomorrow": (at(11, 19), "", []), "set an alarm for 5 minutes": None,
            "set an alarm in 20 minutes": (NOW + timedelta(minutes=20), "", []), "set an alarm for noon on friday": (at(12, 12), "", []),
            "set an alarm for 6 am every weekday": (at(11, 6), "", [0, 1, 2, 3, 4]), "alarm at 8 am every saturday and sunday": (at(13, 8), "", [5, 6]),
            "wake me at 7 on mondays": (at(15, 7), "", [0]), "set a gym alarm for 6 am every day": (at(11, 6), "gym", list(range(7))),
            "set an alarm for 5 am on 20 March": (at(20, 5), "", []), "set an alarm for 12 am": (at(11, 0), "", []),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.clear()
                if expected is None:
                    with self.assertRaises(ReminderError):
                        self.say(text)
                    continue
                self.assertIn("larm set for", self.say(text))
                row, moment = self.only()
                self.assertEqual((moment, row["text"], row["days"], row["reminder"]), (*expected, False))

    def test_unclear_or_past_times_save_nothing_and_say_why(self):
        for text in ("set an alarm", "set an alarm for 7 pm today", "wake me up at 7 am every month", "set a timer", "set a timer for 30 hours",
                     "remind me at 6 pm", "set an alarm for 5 am on 31 February"):
            with self.subTest(text=text), self.assertRaises(ReminderError):
                self.say(text)
        self.assertEqual(listing_raw(self.owner), {})

    def test_timed_reminders_and_timers(self):
        cases = {"remind me to call the bank at 6 pm": (at(11, 18), "call the bank"), "remind me at 9 pm to lock the bike": (at(10, 21), "lock the bike"),
                 "remind me in half an hour to check the oven": (at(10, 21), "check the oven"),
                 "remind me tomorrow at 9 to pay the Synthetic bill": (at(11, 9), "pay the Synthetic bill"),
                 "remind me to meet Raj at 5 star hotel at 7 pm tomorrow": (at(11, 19), "meet Raj at 5 star hotel"),
                 "remind me to post the letter on the 20th at 4": (at(20, 16), "post the letter")}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.clear()
                self.assertIn("I will remind you to", self.say(text))
                row, moment = self.only()
                self.assertEqual((moment, row["text"], row["reminder"]), (*expected, True))
        for text, (length, label) in {"set a timer for 10 minutes": (600, ""), "10 minute pasta timer": (600, "pasta"),
                                      "set a timer for an hour and a half": (5400, ""), "timer for 1 hour 20 minutes": (4800, ""),
                                      "start a forty five second timer": (45, "")}.items():
            with self.subTest(text=text):
                self.clear()
                self.assertIn("imer set for", self.say(text))
                row, moment = self.only()
                self.assertEqual((row["kind"], (moment - NOW).total_seconds(), row["text"]), ("timer", length, label))

    def test_other_requests_are_left_to_the_usual_chat(self):
        for text in ("remind me to pay rent on the 5th", "remind me to water plants tomorrow", "remind me on 31 december to pay rent", "remind me in 2 days to call the bank", "add 450 lunch at Swiggy", "what is an alarm clock",
                     "how much did I spend this month?", "turn off the hall light", "stop", "tell me when nifty falls below 22000",
                     "create a savings goal for a fire alarm", "add 500 alarm battery", "buy a kitchen timer", "why did my alarm company charge me 500", "add a savings goal of 1 lakh"):
            with self.subTest(text=text):
                self.assertIsNone(self.say(text))
        self.assertEqual(listing_raw(self.owner), {})

    def test_lists(self):
        self.assertEqual(self.say("add milk, eggs and bread to my shopping list"), "Added to your shopping list: milk, eggs, bread.")
        self.assertIn("Already on", self.say("add Milk to the grocery list"))
        self.assertEqual(self.say("put book the bike service on my to-do list"), "Added to your to-do list: book the bike service.")
        self.assertEqual(self.say("what's on my shopping list?"), "Your shopping list: milk, eggs, bread.")
        self.assertEqual(self.say("remove eggs from my shopping list"), "Taken off your shopping list: eggs.")
        self.assertEqual(self.say("clear my shopping list"), "Cleared 2 things from your shopping list.")
        self.assertEqual(self.say("read my todo list"), "Your to-do list: book the bike service.")
        self.assertEqual(listing(self.other)["items"], [])

    def test_showing_and_cancelling(self):
        self.say("set an alarm for 5 am tomorrow")
        self.say("set an alarm for 7 am tomorrow")
        self.assertIn("2 alarms: 5:00 am tomorrow, Thursday 11 March; 7:00 am", self.say("what alarms do I have"))
        self.assertIn("Which one?", self.say("cancel my alarm"))
        self.assertEqual(self.say("cancel my 5 am alarm"), "Cancelled 1 alarm.")
        self.assertEqual(self.only()[1], at(11, 7))
        self.say("set an alarm for 8 am tomorrow")
        self.assertEqual(self.say("cancel all my alarms"), "Cancelled 2 alarms.")
        self.assertEqual(self.say("show my alarms"), "You have no alarms set.")
        self.say("set a timer for 10 minutes")
        self.assertIn("5 minutes left", self.say("how long is left on my timer", NOW + timedelta(minutes=5)))

    def test_it_rings_once_due_stops_and_stays_private(self):
        self.say("set an alarm for 5 am tomorrow")
        self.assertEqual(alarm_clock.tick(at(11, 4, 59)), at(11, 5))
        self.assertEqual(alarm_clock.ringing(self.owner), [])
        self.assertIsNone(alarm_clock.tick(at(11, 5)))
        self.assertEqual(len(alarm_clock.ringing(self.owner)), 1)
        self.assertEqual(alarm_clock.ringing(self.other), [])
        body = self.client.get("/api/ai/alarms/").json()
        self.assertEqual([(row["name"], row["kind"]) for row in body["ringing"]], [("Alarm", "alarm")])
        self.client.force_login(self.other)
        self.assertEqual(self.client.post("/api/ai/alarms/", {"action": "stop"}, content_type="application/json").json()["ringing"], [])
        self.assertEqual(len(alarm_clock.ringing(self.owner)), 1)  # another person cannot stop it from their account
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post("/api/ai/alarms/", {"action": "nap"}, content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post("/api/ai/alarms/", {"action": "stop"}, content_type="application/json").json(), {"ringing": [], "next": None})
        self.assertEqual(listing_raw(self.owner), {})
        self.client.logout()
        self.assertIn(self.client.get("/api/ai/alarms/").status_code, (401, 403))

    def test_snooze_repeat_and_missed(self):
        self.say("set an alarm for 5 am every day")
        with patch("django.utils.timezone.now", return_value=at(11, 5)):
            alarm_clock.tick()
            self.assertEqual(self.say("snooze for 5 minutes", at(11, 5)), "Snoozed for 5 minutes.")
            self.assertEqual(self.say("snooze", at(11, 5)), "Nothing is ringing.")
        self.assertEqual(self.only()[1], at(11, 5, 5))
        with patch("django.utils.timezone.now", return_value=at(11, 5, 5)):
            alarm_clock.tick()
            self.assertEqual(self.say("stop the alarm", at(11, 5, 5)), "Stopped.")
        self.assertEqual(self.only()[1], at(12, 5))  # daily: back to 5:00 the next morning
        self.clear()
        alarm_clock.changed(self.owner)
        self.say("set an alarm for 5 am tomorrow")
        with patch("django.utils.timezone.now", return_value=at(11, 9)):  # ALFRED was off at 5:00
            alarm_clock.tick()
        self.assertEqual(alarm_clock.ringing(self.owner), [])
        self.assertIn("Missed at 5:00 am", listing(self.owner)["items"][0]["when"])
        self.assertEqual(self.told.call_args.args[1], "Missed: Alarm")

    def test_the_clock_keeps_running_after_a_failed_check_and_stops_when_closed(self):
        import threading
        checked, again = [], threading.Event()
        def tick(now):
            checked.append(now)
            if len(checked) == 1:
                raise RuntimeError("synthetic busy vault")
            again.set()
        with patch.object(alarm_clock, "tick", side_effect=tick), patch.object(alarm_clock, "_arm_wake"), patch.object(alarm_clock, "_keep_awake"), \
                patch.object(alarm_clock, "CHECK_SECONDS", 0.05), self.assertLogs(alarm_clock.logger, "ERROR"):
            thread = alarm_clock.start()
            self.assertTrue(again.wait(10))
            alarm_clock.close(); thread.join(10)
        self.assertFalse(thread.is_alive())

    def test_a_few_minutes_late_is_missed_and_seconds_late_still_rings(self):
        for late, rings in ((90, True), (180, False)):
            with self.subTest(late=late):
                self.clear(); alarm_clock.changed(self.owner)
                self.say("set an alarm for 5 am tomorrow")
                with patch("django.utils.timezone.now", return_value=at(11, 5) + timedelta(seconds=late)):
                    alarm_clock.tick()
                self.assertEqual(bool(alarm_clock.ringing(self.owner)), rings)
                alarm_clock.stop(self.owner)

    def test_it_rings_for_ten_minutes_at_most_and_goes_quiet_when_removed(self):
        self.say("set a timer for 1 minute")
        start = NOW + timedelta(minutes=1)
        for minutes, count in ((0, 1), (9, 1), (10, 0)):
            with patch("django.utils.timezone.now", return_value=start + timedelta(minutes=minutes)):
                alarm_clock.tick()
            self.assertEqual(len(alarm_clock.ringing(self.owner)), count, minutes)
        self.clear()
        self.say("set a timer for 1 minute")
        with patch("django.utils.timezone.now", return_value=start):
            alarm_clock.tick()
            saved = listing(self.owner)
            self.client.post("/api/ai/reminders/", {"action": "remove", "id": saved["items"][0]["id"], "revision": saved["revision"]}, content_type="application/json")
            alarm_clock.tick()
        self.assertEqual(alarm_clock.ringing(self.owner), [])

    def test_the_chat_does_it_at_once_and_says_what_it_did(self):
        done = self.client.post("/api/ai/actions/propose/", {"text": "Hey Alfred, add milk to my shopping list"}, content_type="application/json").json()
        self.assertIsNone(done["proposal"])
        self.assertEqual(done["done"]["message"], "Added to your shopping list: milk.")
        unclear = self.client.post("/api/ai/actions/propose/", {"text": "set an alarm"}, content_type="application/json").json()
        self.assertIn("Say when", unclear["detail"])
        self.assertEqual([row["kind"] for row in self.client.get("/api/ai/reminders/").json()["items"]], ["list"])

    def test_windows_accepts_a_wake_time(self):
        if os.name == "nt":
            import ctypes
            # A PC that cannot wake itself (GitHub's virtual ones) takes the timer and answers 50, "not supported".
            self.assertTrue(alarm_clock._arm_wake(timezone.now() + timedelta(days=300)) or ctypes.get_last_error() == 50, ctypes.get_last_error())
            self.assertTrue(alarm_clock._arm_wake(None))
