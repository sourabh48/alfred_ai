"""ALFRED 3.0 planned power and water cuts (L3-OUTAGE): saved by the person, read from a pasted notice, shown until the day is over."""
from datetime import date, timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import briefing
from apps.ml_engine.services import household, outages
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/outages/"
CUT = {"kind": "power", "on": "2027-02-28", "from": "10:00", "to": "17:00", "area": "Synthetic Layout", "note": ""}


class OutageTests(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory(prefix="alfred-outage-synthetic-"))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=folder))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        cache.clear()
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-cut-owner"), users.create_user("synthetic-cut-other")
        self.client.force_login(self.owner)

    def send(self, action, fields):
        return self.client.post(URL, {"action": action, "fields": fields, "revision": household.load(self.owner)["revision"]}, content_type="application/json")

    def titles(self, day, user=None):
        return [(item["title"], item["detail"]) for item in outages.due_items(user or self.owner, date.fromisoformat(day))]

    def test_a_cut_shows_from_a_week_before_until_its_day_is_over(self):
        self.assertEqual(self.send("save", CUT).status_code, 200)
        said = [("Planned power cut on 28 Feb, 10:00 to 17:00", "Synthetic Layout. Charge phones and lights before it.")]
        self.assertEqual([self.titles(day) for day in ("2027-02-20", "2027-02-21", "2027-02-28", "2027-03-01")], [[], said, said, []])
        self.assertEqual(self.titles("2027-02-28", self.other), [])
        self.send("save", {**CUT, "kind": "water", "from": "", "to": "", "area": ""})
        self.assertEqual(self.titles("2027-02-28")[0], ("Planned water cut on 28 Feb, time not given", "Store water before it."))

    def test_home_the_briefing_and_the_wall_have_it(self):
        today = timezone.localdate()
        self.send("save", {**CUT, "on": today.isoformat()})
        title = f"Planned power cut on {today:%d %b}, 10:00 to 17:00"
        self.assertIn(title, self.client.get("/").content.decode())
        self.assertTrue(any(line["section"] == "Household" and line["text"].startswith(title) for line in briefing.build(self.owner, today)))
        self.assertNotIn("Synthetic Layout", str(briefing.build(self.owner, today, leaves_pc=True)))
        guest = self.client.get("/api/display/?parts=today")
        self.assertIn("Planned cut", guest.content.decode())
        self.assertNotIn("Synthetic Layout", guest.content.decode())

    def test_a_cut_is_changed_and_removed_and_wrong_input_saves_nothing(self):
        self.send("save", CUT)
        key = next(iter(household.load(self.owner)["outages"]["cuts"]))
        self.send("save", {**CUT, "id": key, "to": "18:30"})
        self.assertEqual(household.load(self.owner)["outages"]["cuts"][key]["to"], "18:30")
        for fields in ({**CUT, "kind": "gas"}, {**CUT, "on": "2027-02-29"}, {**CUT, "on": ""}, {**CUT, "from": "25:00"}, {**CUT, "from": "9"}, {**CUT, "from": ""}, {**CUT, "area": "x" * 121},
                       {**CUT, "id": "nothing"}, {**CUT, "more": 1}, {**CUT, "from": 5}, {**CUT, "kind": []}):
            self.assertEqual(self.send("save", fields).status_code, 400, fields)
        for action, fields in (("remove", {"id": "nothing"}), ("remove", {}), ("wipe", {}), ("save", [])):
            self.assertEqual(self.send(action, fields).status_code, 400, (action, fields))
        self.assertEqual(self.client.post(URL, {"action": "remove", "fields": {"id": key}, "revision": 0}, content_type="application/json").status_code, 409)
        self.assertEqual(self.send("remove", {"id": key}).json()["cuts"], [])

    def test_only_a_plain_https_page_is_kept_as_a_link(self):
        self.assertEqual(self.send("links", {"power": "https://power.example.org/cuts?area=1", "water": ""}).json()["links"], {"power": "https://power.example.org/cuts?area=1", "water": ""})
        for link in ("http://power.example.org", "javascript:alert(1)", "https://user:pw@power.example.org", "https://localhost", 'https://a.example/"x', "power.example.org", "https://[bad"):
            self.assertEqual(self.send("links", {"power": link, "water": ""}).status_code, 400, link)

    def test_a_pasted_notice_fills_only_what_it_says_clearly(self):
        today = date(2027, 2, 20)
        cases = (("BESCOM: power supply will be interrupted on 28.02.2027 from 10.00 a.m. to 5.00 p.m. in Synthetic Layout", ("power", "2027-02-28", "10:00", "17:00"), []),
                 ("Water supply shutdown on 1st March 2027, 09:00 hrs to 21:30 hrs", ("water", "2027-03-01", "09:00", "21:30"), []),
                 ("No electricity tomorrow 2 to 5 pm", ("power", "2027-02-21", "14:00", "17:00"), []),
                 ("Power cut 28/02/2027 10 am to 5 pm and 01/03/2027 10 am to 5 pm", ("power", "", "10:00", "17:00"), ["the day"]),
                 ("Electricity and water works on 28-02-2027, 5 to 6 areas", ("", "2027-02-28", "", ""), ["which supply", "the time"]),
                 ("Power was cut on 28/02/2026 from 10 to 5 pm", ("power", "", "10:00", "17:00"), ["the day"]))
        for text, wanted, missing in cases:
            found = outages.read(text, today)
            self.assertEqual((tuple(found["fields"].values()), found["missing"]), (wanted, missing), text)
        self.assertEqual(self.client.post(f"{URL}read/", {"text": " "}, content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post(f"{URL}read/", {"text": 5}, content_type="application/json").status_code, 400)

    def test_old_cuts_leave_the_list_and_it_has_a_limit(self):
        today = timezone.localdate()
        self.send("save", {**CUT, "on": (today - timedelta(days=31)).isoformat()})
        self.send("save", {**CUT, "on": today.isoformat()})
        self.assertEqual(len(household.load(self.owner)["outages"]["cuts"]), 1)
        with patch.object(outages, "LIMIT", 1):
            self.assertIn("holds up to 1", self.send("save", {**CUT, "on": today.isoformat()}).json()["detail"])
