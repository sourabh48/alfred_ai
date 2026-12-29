"""ALFRED 3.0 voice notes. Synthetic people, places and words only."""
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.loans.models import Loan
from apps.ml_engine.services import activity_log, everyday, household, voice_notes
from apps.ml_engine.services.chat_reminders import ReminderError, listing, listing_raw
from apps.mobility.models import TravelPlan
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/voice-notes/"


class VoiceNotesTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-notes-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-notes-owner"), users.create_user("synthetic-notes-other")
        self.client.force_login(self.owner)

    def send(self, action, fields, revision=None):
        revision = self.client.get(URL).json()["revision"] if revision is None else revision
        return self.client.post(URL, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")

    def note(self, text, link="auto"):
        return self.send("save_note", {"text": text, "link": link}).json()["notes"][0]

    def fill(self):
        self.trip = TravelPlan.objects.create(user=self.owner, title="Synthetic break", destination="Goa, India")
        self.loan = Loan.objects.create(user=self.owner, loan_type="car", lender="Synthetic Bank", principal=Decimal("1000"), interest_rate=8, emi=Decimal("10"), start_date=date(2024, 1, 5))
        with household.editing(self.owner) as data:
            data["things"] = {"a": {"name": "Fridge", "place": "", "bought_on": "", "ends_on": "", "ending": "warranty", "note": ""},
                              "b": {"name": "Will", "place": "", "bought_on": "", "ends_on": "", "ending": "expiry", "note": ""}}
            data["money"] = {key: {"person": "Asha Synthetic", "direction": "lent", "amount": "5", "currency": "INR", "given_on": "2027-01-01", "due_on": "", "note": "", "paid": []} for key in "cd"}
            data["bills"] = {"e": {"name": "Broadband"}, "f": {}}

    def test_a_note_is_saved_changed_and_removed_and_only_its_owner_sees_it(self):
        row = self.note("  The plumber\n comes on Friday ")
        self.assertEqual((row["text"], row["link"], row["offers"]), ("The plumber comes on Friday", None, []))
        changed = self.send("save_note", {"id": row["id"], "text": "The plumber comes on Monday", "link": ""}).json()["notes"]
        self.assertEqual([item["text"] for item in changed], ["The plumber comes on Monday"])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["notes"], [])
        self.assertEqual(self.send("remove_note", {"id": row["id"]}).status_code, 400)
        self.assertIsNone(everyday.run(self.other, "what did I note about the plumber?"))
        self.client.force_login(self.owner)
        self.assertEqual(self.send("remove_note", {"id": row["id"]}).json()["notes"], [])
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    def test_bad_fields_old_pages_and_full_lists_save_nothing(self):
        trip = TravelPlan.objects.create(user=self.other, title="Private synthetic trip")
        row = self.note("First synthetic note")
        self.assertEqual(self.send("save_note", {"text": "Second", "link": ""}, revision=0).status_code, 409)
        for action, fields in (("save_note", {"text": " ", "link": ""}), ("save_note", {"text": "x" * 1001, "link": ""}), ("save_note", {"text": "x"}), ("save_note", {"text": "x", "link": 5}),
                               ("save_note", {"text": "x", "link": f"trip:{trip.pk}"}), ("link_note", {"id": row["id"], "link": "thing:none"}), ("link_note", {"link": ""}), ("save_note", {"text": "x", "link": "", "audio": "UklGRg=="}),
                               ("remove_note", {}), ("remove_note", {"id": ["x"]}), ("drop", {"id": row["id"]}), ("save_note", []),
                               ("remind", {"text": "x", "on": "", "at": ""}), ("remind", {"text": "x", "on": "2020-01-01", "at": ""}), ("remind", {"text": "x", "on": "2020-01-01", "at": "10:00"}), ("remind", {"text": "x", "on": "2099-01-01", "at": "late"})):
            with self.subTest(action=action, fields=fields):
                self.assertEqual(self.send(action, fields).status_code, 400)
        with patch.object(voice_notes, "LIMIT", 1):
            self.assertEqual(self.send("save_note", {"text": "Second", "link": ""}).status_code, 400)
            with self.assertRaises(ReminderError):
                everyday.run(self.owner, "take a note: second")
        self.assertEqual(len(self.client.get(URL).json()["notes"]), 1)
        self.assertNotIn("Private synthetic trip", self.client.get(URL).content.decode())
        self.assertEqual(listing_raw(self.owner), {})

    def test_one_clear_name_is_linked_and_two_are_offered(self):
        self.fill()
        for text, label in (("Book the ferry in goa", "Trip: Synthetic break"), ("Ask Synthetic Bank for the letter", "Loan: Synthetic Bank (Car Loan)"), ("the car loan papers are due", "Loan: Synthetic Bank (Car Loan)"),
                            ("The fridge's door is loose", "Thing: Fridge"), ("Asha prefers tea", "Person: Asha Synthetic"), ("Broadband was slow", "Bill: Broadband")):
            with self.subTest(text=text):
                self.assertEqual(self.note(text)["link"]["label"], label)
        for text in ("I will call them", "Goan curry recipe", "A bankable idea", "Nothing at all"):
            with self.subTest(text=text):
                row = self.note(text)
                self.assertEqual((row["link"], row["offers"]), (None, []))
        both = self.note("Take Asha to Goa")
        self.assertEqual((both["link"], [offer["label"] for offer in both["offers"]]), (None, ["Trip: Synthetic break", "Person: Asha Synthetic"]))
        chosen = self.send("link_note", {"id": both["id"], "link": both["offers"][1]["ref"]}).json()["notes"][0]
        self.assertEqual((chosen["link"]["label"], chosen["offers"]), ("Person: Asha Synthetic", []))
        cleared = self.send("link_note", {"id": both["id"], "link": ""}).json()["notes"][0]
        self.assertEqual((cleared["link"], cleared["offers"]), (None, []))  # a refused link is not suggested again

    def test_names_in_indian_scripts_match_whole_words_only(self):
        TravelPlan.objects.create(user=self.owner, title="गोवा")
        with household.editing(self.owner) as data:
            data["bills"] = {"a": {"name": "राम"}}
        self.assertEqual(self.note("कल गोवा जाना है।")["link"]["label"], "Trip: गोवा")
        self.assertEqual(self.note("रामू को फोन करो")["offers"], [])

    def test_a_removed_or_closed_record_never_breaks_a_saved_link(self):
        self.fill()
        row = self.note("Goa ferry")
        self.trip.delete()
        self.loan.status = "closed"; self.loan.save()
        shown = self.client.get(URL).json()["notes"][0]
        self.assertEqual(shown["link"]["label"], "Something you have since removed")
        self.assertEqual(self.send("save_note", {"id": row["id"], "text": "Goa boat", "link": shown["link"]["ref"]}).status_code, 200)
        self.assertIsNone(self.note("Synthetic Bank called")["link"])

    def test_a_reminder_starts_with_the_day_in_the_note_and_is_saved_only_when_sent(self):
        now = timezone.localtime()
        soon = (now + timedelta(days=1)).date().isoformat()
        self.assertEqual(self.note("call the plumber tomorrow at 6 pm")["remind"], {"text": "call the plumber", "on": soon, "at": "18:00"})
        self.assertEqual(self.note("pay the plumber tomorrow")["remind"], {"text": "pay the plumber", "on": soon, "at": ""})
        for text in ("The plumber was kind", "pay rent every month on the 5th", "swim every day at 7 am", "ring in 99999999999999999999 hours", "."):
            with self.subTest(text=text):
                self.assertEqual(self.note(text)["remind"], {"text": text, "on": "", "at": ""})
        with household.editing(self.owner) as data:  # written a week ago: that "tomorrow" is over
            for row in data["voice"].values():
                row["at"] = (now - timedelta(days=7)).isoformat()
        self.assertEqual({row["remind"]["on"] for row in self.client.get(URL).json()["notes"]}, {""})
        self.assertEqual(listing_raw(self.owner), {})
        self.assertEqual(self.send("remind", {"text": "call the plumber", "on": soon, "at": "18:00"}).status_code, 200)
        self.assertEqual(self.send("remind", {"text": "pay the plumber", "on": soon, "at": ""}).status_code, 200)
        rows = listing(self.owner)["items"]
        self.assertCountEqual([(row["kind"], row["text"]) for row in rows], [("reminder", "call the plumber"), ("reminder", "pay the plumber")])
        alarm = next(row for row in listing_raw(self.owner).values() if row["kind"] == "alarm")
        self.assertEqual(f"{timezone.localtime(datetime.fromisoformat(alarm['at'])):%Y-%m-%d %H:%M}", f"{soon} 18:00")

    def test_save_pressed_twice_keeps_one_reminder(self):
        soon = (timezone.localdate() + timedelta(days=1)).isoformat()
        for at in ("18:00", ""):
            for _ in range(2):
                self.assertEqual(self.send("remind", {"text": "call the plumber", "on": soon, "at": at}).status_code, 200)
        self.assertCountEqual([row["kind"] for row in listing_raw(self.owner).values()], ["alarm", "reminder"])

    def test_chat_takes_and_finds_notes(self):
        self.fill()
        self.assertEqual(everyday.run(self.owner, "Hey Alfred, take a note: the plumber's number is on the fridge. Is it 555?"), "Noted, and linked to Thing: Fridge.")
        self.assertEqual(self.client.get(URL).json()["notes"][0]["text"], "the plumber's number is on the fridge. Is it 555?")
        self.assertEqual(everyday.run(self.owner, "Take a note. Asha goes to Goa"), "Noted. It could be about Trip: Synthetic break or Person: Asha Synthetic: choose on your Voice notes page.")
        for text, kept in (("make a note of the gate code", "the gate code"), ("note down that paint is dry", "paint is dry"), ("Voice note: buy rope", "buy rope"), ("take a note " + "long " * 150, ("long " * 150).strip())):
            with self.subTest(text=text[:40]):
                self.assertIn("Noted", everyday.run(self.owner, text))
                self.assertEqual(self.client.get(URL).json()["notes"][0]["text"], kept)
        with self.assertRaisesMessage(ReminderError, "Say the note in one go"):
            everyday.run(self.owner, "Take a note.")
        self.assertIn("you noted: \"the plumber's number", everyday.run(self.owner, "What did I note about the plumber?"))
        self.assertIn("Asha goes to Goa", everyday.run(self.owner, "show my voice notes about Asha"))
        self.assertEqual(everyday.run(self.owner, "find my voice notes about zebras"), "You have no voice note about zebras.")
        self.assertIsNone(everyday.run(self.owner, "what did I note about zebras"))  # may be in the notes folder
        self.assertNotIn("plumber", str(activity_log.review(self.owner)))

    def test_other_sentences_are_left_alone(self):
        for text in ("what do my notes say about the boiler?", "remember that I like tea", "note that I like tea", "write a note to my landlord about the leak", "make a note for my boss about the delay",
                     "take notes from this document", "what is a promissory note", "show my notes", "what did I spend on notebooks", "add a note to my trip", None):
            with self.subTest(text=text):
                self.assertIsNone(voice_notes.run(self.owner, text))
        everyday.run(self.owner, "add take a note: pens to my shopping list")
        self.assertEqual(household.load(self.owner)["voice"], {})

    def test_a_full_list_opens_quickly(self):
        self.fill()
        with household.editing(self.owner) as data:
            data["voice"] = {f"{n:012x}": {"text": ("in tomorrow at synthetic words " * 33)[:1000], "link": "auto", "at": timezone.now().isoformat()} for n in range(200)}
            data["things"].update({f"t{n}": {**data["things"]["a"], "name": f"Synthetic thing {n}"} for n in range(300)})
        started = time.perf_counter()
        self.assertEqual(len(self.client.get(URL).json()["notes"]), 200)
        self.assertLess(time.perf_counter() - started, 3)

    def test_the_page_opens_and_a_vault_that_cannot_be_opened_says_so(self):
        self.assertContains(self.client.get("/household/notes/"), "throws the recording away")
        with patch.object(household, "load", side_effect=RuntimeError("synthetic")), patch.object(household, "editing", side_effect=RuntimeError("synthetic")):
            self.assertEqual(self.client.get(URL).status_code, 503)
            self.assertEqual(self.client.post(URL, {"action": "save_note", "fields": {"text": "x", "link": ""}, "revision": 0}, content_type="application/json").status_code, 503)
