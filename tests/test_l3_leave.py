"""ALFRED 3.0 when to leave (L3-LEAVE). Synthetic calendar, routes and forecast; nothing reaches the network."""
import json
import os
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import google_sync
from apps.integrations.models import VerifiedExternalInsight
from apps.ml_engine.services import household, leave_now
from apps.mobility.models import TravelProviderRequest
from apps.mobility.services.travel.providers import routing
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/leave/"
START, PLACE = "Synthetic Start 12, Synthetic City", "Synthetic Clinic 34, Synthetic City"


def at(text):
    return datetime.fromisoformat(f"{text}:00+00:00")


def event(identity, begins, place=PLACE, **more):
    return {"id": identity, "title": f"Synthetic {identity}", "begins": at(begins), "ends": None, "all_day": False, "private": False, "place": place, **more}


class LeaveTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(prefix="alfred-leave-synthetic-"))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=folder))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": folder, "TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic"}))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(timezone.override("UTC"))
        cache.clear()
        leave_now._times.clear()
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-leaver"), users.create_user("synthetic-stayer")
        self.client.force_login(self.owner)
        self.events = [event("dentist", "2027-02-28T10:00")]
        self.enterContext(patch.object(google_sync, "calendar_events", side_effect=lambda user, first, days: self.events if user == self.owner else []))
        self.enterContext(patch.object(google_sync, "status", return_value={"reads_calendar": True}))
        self.seconds, self.asked = "1201s", []  # 20 minutes and a second: said as 21
        self.enterContext(patch.object(routing, "request_json", self.google))
        self.sky = {"ok": True, "city": "Synthetic City", "rain_mm": 4}
        self.enterContext(patch("alfred_ai.services.daily_digest.weather", side_effect=lambda user: self.sky))
        self.push = self.enterContext(patch("alfred_ai.services.web_push.send", return_value=1))

    def google(self, method, url, **kwargs):
        self.asked.append(kwargs["json"])
        return {"routes": [{"duration": self.seconds}] if self.seconds else []}, "hash"

    def turn_on(self, mode="car", start=START):
        leave_now.change(self.owner, "save", {"on": True, "start": start, "mode": mode}, household.load(self.owner)["revision"])

    def home(self, now):
        return [(row["title"], row["detail"]) for row in leave_now.items(self.owner, at(now))]

    def test_it_says_when_to_leave_and_tells_the_devices_once_without_the_place(self):
        self.assertEqual(leave_now.sweep(at("2027-02-28T08:00")), 0)
        self.assertEqual((self.asked, self.home("2027-02-28T08:00")), ([], []))  # off until it is turned on
        self.turn_on()
        leave_now.sweep(at("2027-02-28T08:00"))
        self.assertEqual(self.home("2027-02-28T08:00"), [("Leave by 09:39 for Synthetic dentist at 10:00", "21 minutes by car, without traffic, from the start you typed. Rain is forecast in Synthetic City: take an umbrella.")])
        self.assertEqual(leave_now.items(self.owner, at("2027-02-28T08:00"))[0]["id"], "leave:dentist:2027-02-28")
        self.push.assert_not_called()
        for now in ("2027-02-28T09:28", "2027-02-28T09:29", "2027-02-28T09:30", "2027-02-28T09:45"):
            leave_now.sweep(at(now))
        self.push.assert_called_once()
        words = self.push.call_args.args[1:3]
        self.assertEqual(words, ("Leave in 10 minutes; take an umbrella", "For your event at 10:00. The travel time leaves out traffic, so go earlier if roads are busy. Open ALFRED for the details."))
        self.assertEqual(self.home("2027-02-28T10:00"), [])
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.asked[0], {"origin": {"address": START}, "destination": {"address": PLACE}, "travelMode": "DRIVE"})

    def test_the_traffic_warning_is_only_for_the_road(self):
        for mode, warned in (("motorbike", True), ("walk", False), ("transit", False)):
            cache.clear()
            self.push.reset_mock()
            self.turn_on(mode)
            leave_now.sweep(at("2027-02-28T09:35"))
            self.assertEqual("leaves out traffic" in self.push.call_args.args[2], warned, mode)

    def test_the_addresses_stay_out_of_the_database_and_the_cache_is_sealed(self):
        self.turn_on()
        leave_now.sweep(at("2027-02-28T08:00"))
        logged = list(TravelProviderRequest.objects.values_list("parameters", "cache_key", "network_call"))
        self.assertEqual(logged, [({}, "leave", True)])
        self.assertFalse(VerifiedExternalInsight.objects.exists())
        kept = cache.get(leave_now._key(self.owner))
        for word in ("dentist", "Clinic", "Start"):
            self.assertNotIn(word, kept)

    def test_an_unknown_travel_time_is_said_and_no_device_is_told_to_leave(self):
        self.seconds, self.sky = "", {"ok": False}
        self.turn_on("walk")
        leave_now.sweep(at("2027-02-28T09:55"))
        self.assertEqual(self.home("2027-02-28T09:55"), [("Synthetic dentist at 10:00: travel time not known", f"Google gave no travel time to {PLACE}. Check the route yourself. The forecast could not be read.")])
        self.push.assert_not_called()

    def test_only_timed_events_with_a_real_place_in_the_next_twelve_hours_count(self):
        self.sky = {"ok": True, "city": "Synthetic City", "rain_mm": 0.9}
        self.events = [event("begun", "2027-02-28T19:00"), event("call", "2027-02-28T21:00", "https://meet.example/x"), event("nowhere", "2027-02-28T21:00", ""),
                       event("fair", "2027-02-28T21:00", all_day=True), event("night", "2027-03-01T00:30"), event("far", "2027-03-01T08:01")]
        self.turn_on("transit")
        leave_now.sweep(at("2027-02-28T20:00"))
        self.assertEqual(self.home("2027-02-28T20:00"), [("Leave by 00:09 for Synthetic night at 00:30", "21 minutes by public transport, from the start you typed.")])
        self.assertEqual((self.asked[0]["travelMode"], self.asked[0]["arrivalTime"]), ("TRANSIT", "2027-03-01T00:30:00Z"))

    def test_one_event_can_be_left_out_and_put_back(self):
        soon = timezone.now() + timedelta(hours=2)
        self.events = [{**self.events[0], "begins": soon}]
        self.turn_on()
        shown = self.client.get(URL).json()["events"][0]
        self.assertEqual((shown["id"], shown["off"]), ("dentist", False))
        send = lambda action, fields: self.client.post(URL, {"action": action, "fields": fields, "revision": household.load(self.owner)["revision"]}, content_type="application/json")
        reply = send("event", {"id": "dentist", "off": True}).json()["events"][0]
        self.assertEqual((reply["off"], reply["detail"]), (True, "Left out by you."))
        self.assertEqual(leave_now.items(self.owner), [])
        leave_now.sweep(soon - timedelta(minutes=22))
        self.push.assert_not_called()
        self.assertFalse(send("event", {"id": "dentist", "off": False}).json()["events"][0]["off"])
        for action, fields in (("event", {"id": "", "off": True}), ("event", {"id": "x", "off": 1}), ("save", {"on": True, "start": "", "mode": "car"}), ("save", {"on": True, "start": "x", "mode": "plane"}),
                               ("save", {"on": True, "start": "x" * 201, "mode": "car"}), ("save", {"on": 1, "start": "x", "mode": "car"}), ("wipe", {}), ("save", [])):
            self.assertEqual(send(action, fields).status_code, 400, (action, fields))

    def test_it_is_each_persons_own_and_a_missing_permission_is_said(self):
        self.turn_on()
        leave_now.sweep(at("2027-02-28T08:00"))
        self.assertEqual(leave_now.items(self.other, at("2027-02-28T08:00")), [])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["start"], "")
        self.client.force_login(self.owner)
        with patch.object(google_sync, "status", return_value={"reads_calendar": False}):
            self.assertIn("Allow ALFRED to read your Google Calendar", self.client.get(URL).json()["problem"])
        self.turn_on()
        with patch.object(google_sync, "calendar_events", side_effect=google_sync.SyncError("Could not reach Google Calendar just now.")):
            self.assertEqual(self.client.get(URL).json()["problem"], "Could not reach Google Calendar just now.")
            self.assertEqual(leave_now.sweep(), 0)

    def test_home_lists_it_and_the_wall_shows_a_guest_no_words(self):
        soon = timezone.localtime().replace(hour=23, minute=59)
        self.events = [{**self.events[0], "begins": soon}]
        self.turn_on()
        with patch.object(leave_now, "AHEAD", timedelta(days=1)):
            leave_now.look(self.owner)
        guest = self.client.get("/api/display/?parts=today").json()["parts"]["today"]
        self.assertIn("Time to leave for an event", [row["text"] for row in guest["rows"]])
        self.assertNotIn("dentist", json.dumps(guest))
        self.assertIn("Leave by", json.dumps(self.client.get("/api/display/?parts=today&details=1").json()))
