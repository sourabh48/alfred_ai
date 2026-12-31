"""ALFRED 3.0 consumer help (L3-LAW). Synthetic purchases only; dates worked out by hand."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.ml_engine.services import consumer, household
from tests.test_household import thing
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/complaints/"


def complaint(**fields):
    return {"thing": "", "item": "Synthetic fridge", "seller": "Synthetic Shop", "problem": "It stopped cooling.\nTwice.", "happened_on": "2026-02-10", "wish": "refund", "follow_on": "2026-03-01",
            "evidence": ["photos", "bill"], "letter": "", "closed": False, **fields}


class ConsumerTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-law-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-law-owner"), users.create_user("synthetic-law-other")
        self.client.force_login(self.owner)

    def act(self, action, fields, status=200):
        response = self.client.post(URL, {"action": action, "fields": fields, "revision": self.client.get(URL).json()["revision"]}, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def fridge(self, **fields):
        details = {"brand": "Synthco", "model": "SX-100", "serial": "S1", "price": "25000", "currency": "INR", "document": ""}
        household.change(self.owner, "save_thing", {**thing(name="Synthetic fridge", bought_on="2025-06-01", ends_on="2026-06-01", ending="warranty"), **details, **fields}, household.load(self.owner)["revision"])
        return next(iter(household.load(self.owner)["things"]))

    def test_the_letter_uses_the_purchase_record_and_marks_what_is_missing(self):
        self.act("save", complaint(thing=self.fridge()))
        with patch("django.utils.timezone.localdate", return_value=date(2026, 2, 12)):
            row = self.act("write_letter", {"id": self.client.get(URL).json()["complaints"][0]["id"]})["complaints"][0]
        for words in ("Synthetic Shop", "Date: 12 February 2026", "Synthetic fridge Synthco SX-100 from you on 1 June 2025", "25,000", "serial number is S1", "On 10 February 2026, this went wrong: It stopped cooling.\nTwice.",
                      "At that time the warranty was valid until 1 June 2026", "refund what I paid and reply in writing by 1 March 2026", "- Bill, invoice or order confirmation\n- Photos", "[Your name]", "[number]"):
            self.assertIn(words, row["letter"])
        self.assertNotIn("Section", row["letter"])  # no law is quoted that ALFRED does not hold
        sheet = self.client.get(f"/rights/letter/{row['id']}/")
        self.assertContains(sheet, "not legal advice")
        self.assertIn("no-store", sheet["Cache-Control"])
        bare = consumer.letter({**complaint(follow_on="", happened_on="", evidence=[])}, None, date(2026, 2, 12))
        for words in ("on [date] for [amount]", "by [date]", "This went wrong: It"):
            self.assertIn(words, bare)
        self.assertNotIn("warranty", bare)

    def test_the_two_year_date_and_what_the_list_knows(self):
        self.assertEqual([consumer.two_years(date.fromisoformat(day)).isoformat() for day in ("2024-02-29", "2026-02-28", "2026-12-31")], ["2026-02-28", "2028-02-28", "2028-12-31"])
        self.act("save", complaint(thing=self.fridge(price="", currency="")))
        row = consumer.page(self.owner, date(2026, 6, 2))["complaints"][0]
        self.assertEqual(row["record"], ["Bought on 1 June 2025.", "The price is not in your list.", "Your list says the warranty ended on 1 June 2026."])
        self.assertEqual((row["until"], row["late"]), ("2028-02-10", False))
        self.assertIn("runs until 1 June 2026", consumer.page(self.owner, date(2026, 6, 1))["complaints"][0]["record"][2])
        self.assertEqual(len(row["missing"]), 6)
        self.assertTrue(consumer.page(self.owner, date(2028, 2, 11))["complaints"][0]["late"])
        for old, new in (({"id": row["thing"]}, []),):
            household.change(self.owner, "remove_thing", old, household.load(self.owner)["revision"])
            self.assertEqual(self.act("save", {**complaint(thing=row["thing"]), "id": row["id"]})["complaints"][0]["record"], new)

    def test_follow_up_and_the_limit_are_reminded_until_it_is_closed(self):
        self.act("save", complaint())
        titles = lambda *day: [item["title"] for item in consumer.due_items(self.owner, date(*day))]
        self.assertEqual(titles(2026, 2, 28), [])
        self.assertEqual(titles(2026, 3, 1), ["Follow up on your complaint about Synthetic fridge"])
        self.assertEqual(len(titles(2027, 12, 11)), 1)  # 61 days before 10 February 2028
        self.assertIn("end on 10 Feb 2028", titles(2027, 12, 12)[1])
        self.assertEqual(len(titles(2028, 2, 11)), 1)
        self.act("save", {**complaint(closed=True), "id": self.client.get(URL).json()["complaints"][0]["id"]})
        self.assertEqual(titles(2027, 12, 12), [])

    def test_the_page_says_what_it_is_and_gives_sources(self):
        page = self.client.get("/rights/").content.decode()
        for words in ("information, not legal advice", "consumerhelpline.gov.in", "e-jagriti.gov.in", "indiacode.nic.in", "two years", "read on 2026-12-31"):
            self.assertIn(words, page)

    def test_bad_input_limits_and_owners(self):
        for fields in ({"item": " "}, {"seller": 5}, {"problem": ""}, {"problem": "x" * 1001}, {"happened_on": "2026-02-30"}, {"wish": []}, {"wish": "sue"}, {"evidence": "bill"}, {"evidence": [[]]}, {"closed": 1}, {"letter": "x" * 3001}, {"thing": "gone"}, {"thing": []}, {"extra": 1}):
            with self.subTest(fields=fields):
                self.act("save", complaint(**fields), 400)
        identity = self.act("save", complaint())["complaints"][0]["id"]
        self.assertEqual(self.client.get(f"/rights/letter/{identity}/").status_code, 404)  # no letter yet
        with patch.object(consumer, "LIMIT", 1):
            self.act("save", complaint(), 400)
        for action, fields in (("file", {"id": identity}), ("remove", {}), ("write_letter", {}), ("remove", {"id": []})):
            self.act(action, fields, 400)
        self.act("write_letter", {"id": identity})
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["complaints"], [])
        self.assertEqual(self.client.get(f"/rights/letter/{identity}/").status_code, 404)
        self.act("remove", {"id": identity}, 400)

    def test_a_full_vault_says_so_and_loses_nothing(self):
        self.act("save", complaint())
        with patch("apps.ml_engine.services.persistent_memory.MemoryStore._write_sync_state", side_effect=ValueError()):
            self.assertIn("lists are full", self.act("save", complaint(item="Second"), 400)["detail"])
        self.assertEqual([row["item"] for row in self.client.get(URL).json()["complaints"]], ["Synthetic fridge"])
