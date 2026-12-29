"""ALFRED 3.0 household list, weekly review and scam check. Synthetic people, places and messages only."""
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.loans.models import Loan
from apps.mobility.models import BikeDocument
from apps.ml_engine.services import everyday, household, scam_check, task_bots
from apps.ml_engine.services.chat_reminders import ReminderError
from apps.reports.models import OperationalLog
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/household/"
TODAY = date(2027, 3, 10)


def thing(**fields):
    return {"name": "Synthetic fridge", "place": "", "bought_on": "", "ends_on": "", "ending": "warranty", "note": "", **fields}


def money(**fields):
    return {"person": "Synthetic Asha", "direction": "lent", "amount": "1500.50", "currency": "INR", "given_on": "2027-03-01", "due_on": "", "note": "", **fields}


class HouseholdTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-household-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-house-owner"), users.create_user("synthetic-house-other")
        self.client.force_login(self.owner)

    def send(self, action, fields, revision=None):
        revision = self.client.get(URL).json()["revision"] if revision is None else revision
        return self.client.post(URL, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")

    def test_a_list_at_its_stated_limit_still_saves(self):
        with household.editing(self.owner) as data:
            for number in range(household.LIMITS["things"]):
                data["things"][f"{number:012d}"] = thing(name=f"Synthetic thing {number}", place="Top shelf in the hall", note="n" * 100)
        self.assertEqual(self.send("save_card", {name: "" for name in household.CARD}).status_code, 200)
        self.assertEqual(len(household.load(self.owner)["things"]), household.LIMITS["things"])

    def test_all_lists_at_their_limits_fit_together_and_repayments_have_a_limit(self):
        with household.editing(self.owner) as data:
            data["things"]["synthetic"] = {**thing(), "note": "n" * 12_000_000}  # what every list at its own limit adds up to
        saved = self.send("save_money", money(amount="100000")).json()
        with household.editing(self.owner) as data:
            data["money"][saved["money"][0]["id"]]["paid"] = [{"amount": "1.00", "on": "2027-03-02"}] * household.PAID
        reply = self.send("repay_money", {"id": saved["money"][0]["id"], "amount": "1", "on": "2027-03-03"})
        self.assertEqual(reply.status_code, 400)
        self.assertIn("up to 120 repayments", reply.json()["detail"])

    def test_a_thing_is_saved_changed_and_removed_and_only_its_owner_sees_it(self):
        saved = self.send("save_thing", thing(place="Kitchen", ends_on="2027-04-01")).json()
        row = saved["things"][0]
        self.assertEqual((row["name"], row["place"]), ("Synthetic fridge", "Kitchen"))
        self.assertEqual(self.send("save_thing", {**thing(place="Hall"), "id": row["id"]}).json()["things"][0]["place"], "Hall")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["things"], [])
        self.assertEqual(self.send("remove_thing", {"id": row["id"]}).status_code, 400)
        self.client.force_login(self.owner)
        self.assertEqual(self.send("remove_thing", {"id": row["id"]}).json()["things"], [])

    def test_a_change_made_from_an_old_page_is_refused_and_bad_fields_save_nothing(self):
        self.send("save_thing", thing())
        self.assertEqual(self.send("save_thing", thing(name="Second"), revision=0).status_code, 409)
        for action, fields in (("save_thing", thing(name=" ")), ("save_thing", thing(ends_on="soon")), ("save_thing", {**thing(), "owner": 2}), ("save_thing", thing(bought_on="2027-02-01", ends_on="2027-01-01")),
                               ("save_money", money(amount="-5")), ("save_money", money(amount="1.234")), ("save_money", money(amount="NaN")), ("save_money", money(currency="ZZZ")),
                               ("save_money", money(due_on="2027-02-01")), ("drop_money", {}), ("save_card", {"blood_group": "O+"}), ("save_thing", [])):
            with self.subTest(action=action, fields=fields):
                self.assertEqual(self.send(action, fields).status_code, 400)
        self.assertEqual(len(self.client.get(URL).json()["things"]), 1)
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    def test_part_payments_are_exact_and_never_more_than_is_open(self):
        identity = self.send("save_money", money()).json()["money"][0]["id"]
        for amount in ("0.10", "0.20"):
            page = self.send("repay_money", {"id": identity, "amount": amount, "on": "2027-03-05"}).json()
        self.assertEqual((page["money"][0]["left"], page["totals"]), ("1500.20", [{"direction": "lent", "text": "₹1,500.20"}]))
        refused = self.send("repay_money", {"id": identity, "amount": "1500.21", "on": "2027-03-05"})
        self.assertEqual((refused.status_code, refused.json()["detail"]), (400, "Only ₹1,500.20 is still open."))
        self.assertEqual(self.send("save_money", {**money(amount="0.29"), "id": identity}).status_code, 400)
        self.assertEqual(self.send("repay_money", {"id": identity, "amount": "1500.20", "on": "2027-03-06"}).json()["totals"], [])

    def test_the_daily_check_lists_what_ends_soon_and_never_where_it_is_kept(self):
        for fields in (thing(name="Fridge", place="Secret place", ends_on="2027-04-01"), thing(name="Ended warranty", ends_on="2027-03-01"), thing(name="Far", ends_on="2027-06-30"),
                       thing(name="Passport", ending="expiry", ends_on="2027-08-01"), thing(name="Club card", ending="expiry", ends_on="2027-03-01")):
            self.send("save_thing", fields)
        for fields in (money(due_on="2027-03-12"), money(person="Synthetic Ravi", direction="borrowed", due_on="2027-03-05"), money(person="Later", due_on="2027-05-01"), money(person="No date")):
            self.send("save_money", fields)
        items = task_bots.household(self.owner, TODAY)
        self.assertEqual(sorted(item["title"] for item in items), ["Club card expired 01 Mar 2027", "Fridge warranty ends 01 Apr 2027", "Passport expires 01 Aug 2027",
                                                                   "Synthetic Asha owes you ₹1,500.50", "You owe Synthetic Ravi ₹1,500.50"])
        self.assertNotIn("Secret place", str(items))
        self.assertEqual(task_bots.household(self.other, TODAY), [])

    def test_vehicle_registration_and_licence_are_flagged_and_an_invoice_is_not(self):
        soon = TODAY + timedelta(days=5)
        for kind in ("registration", "license", "insurance", "invoice"):
            BikeDocument.objects.create(user=self.owner, bike_name="Synthetic bike", document_type=kind, expiry_date=soon)
        BikeDocument.objects.create(user=self.owner, bike_name="Synthetic bike", document_type="puc", expiry_date=TODAY - timedelta(days=400))
        BikeDocument.objects.create(user=self.owner, bike_name="Synthetic bike", document_type="puc", expiry_date=TODAY + timedelta(days=200))
        self.assertEqual(sorted(item["title"] for item in task_bots.paperwork(self.owner, TODAY)),
                         [f"Synthetic bike {name} expires 15 Mar 2027" for name in ("RC", "insurance", "license")])
        self.assertEqual(len(self.client.get(URL).json()["endings"]), 4)

    def test_a_review_never_copies_words_of_the_private_list_into_the_plain_log(self):
        today = timezone.localdate()
        saved = self.send("save_thing", thing(name="Synthetic private paper", ending="expiry", ends_on=today.isoformat())).json()
        plain = lambda: json.dumps(list(OperationalLog.objects.values_list("payload", "message")), default=str)
        task_bots.run(self.owner, "household", today)
        task_bots.run(self.owner, "daily_review", today)
        self.assertNotIn("private paper", plain())
        shown = {proposal["bot"]: proposal for proposal in task_bots.pending(self.owner)}
        self.assertIn("Synthetic private paper expire", shown["household"]["items"][0]["title"])
        self.assertIn("Household: Synthetic private paper expire", shown["daily_review"]["items"][0]["title"])
        self.assertEqual(task_bots.pending(self.other), [])
        # A row from before this change, kept after its list was replaced, for an account that is switched off now.
        old = OperationalLog.objects.filter(payload__bot="household").first()
        item = {"id": "thing:synthetic:2027-01-01", "title": "Old private paper", "detail": "Old private paper", "url": "/household/", "action": None}
        old_row = OperationalLog.objects.create(user=self.other, module="assistant", scope=task_bots.SCOPE, event_type=task_bots.SUPERSEDED,
                                                message="", payload={**{k: v for k, v in old.payload.items() if k != "read_live"}, "items": [item]})
        odd = [OperationalLog.objects.create(user=self.other, module="assistant", scope=task_bots.SCOPE, event_type=task_bots.SUPERSEDED, message="",
                                             payload={"bot": bot, "items": items})
               for bot, items in (("household", [{"title": "Old private paper"}]), ("daily_review", ["Old private paper"]), ("household", 7), ("household", [{"id": "thing:x"}]))]
        get_user_model().objects.filter(pk=self.other.pk).update(is_active=False)
        with patch.object(task_bots, "BOTS", {"household": task_bots.BOTS["household"]}):
            self.assertEqual(task_bots.run_scheduled(today)["failed"], 0)  # the third row cannot be read at all; the others are still cleaned
        self.assertNotIn("private paper", plain())
        self.assertEqual([OperationalLog.objects.get(pk=row.pk).payload["items"] for row in odd], [[], [], 7, [{"id": "thing:x", "url": None, "action": None}]])
        old_row.refresh_from_db()
        self.assertEqual(old_row.payload["items"][0]["id"], item["id"])
        proposal = shown["household"]
        self.assertEqual(task_bots.confirm(self.owner, proposal["proposal_id"], [proposal["items"][0]["id"]], proposal["fingerprint"], today)["applied"], [])
        task_bots.run(self.owner, "daily_review", today)
        self.send("remove_thing", {"id": saved["things"][0]["id"]})
        self.assertEqual(task_bots.pending(self.owner), [])

    def test_chat_remembers_where_things_are_and_leaves_other_sentences_alone(self):
        self.assertEqual(everyday.run(self.owner, "Hey Alfred, I kept my passport in the top drawer."), "Noted. Passport: in the top drawer.")
        self.assertEqual(everyday.run(self.owner, "I've stored the spare keys under the stairs"), "Noted. Spare keys: under the stairs.")
        self.assertEqual(everyday.run(self.owner, "remember I put my Passport in the blue bag"), "Noted. Passport: in the blue bag.")
        self.assertEqual(everyday.run(self.owner, "where is my passport?"), "Passport: in the blue bag.")
        self.assertEqual(everyday.run(self.owner, "where did I keep the spare key"), "Spare keys: under the stairs.")
        self.assertIn("You have not told me where your drill is.", everyday.run(self.owner, "where did I keep my drill?"))
        self.assertIn("You have not told me", everyday.run(self.other, "where did I keep my passport?"))
        for text in ("I put my house on rent", "I kept my savings in the bank", "where is my money going", "where is Goa", "how much do I owe", "how much do I owe on my loans", "what do I owe the bank"):
            with self.subTest(text=text):
                self.assertIsNone(everyday.run(self.owner, text))
        self.assertEqual(len(household.load(self.owner)["things"]), 2)

    def test_a_setting_or_habit_is_not_saved_as_a_place(self):
        for text in ("I keep my phone on silent at night", "I keep my laptop on charge", "I keep my phone in airplane mode", "I kept the flat on rent"):
            with self.subTest(text=text):
                self.assertIsNone(everyday.run(self.owner, text))
        self.assertEqual(household.load(self.owner)["things"], {})
        self.assertEqual(everyday.run(self.owner, "I keep my phone on the charging table"), "Noted. Phone: on the charging table.")

    def test_a_name_without_letters_does_not_answer_every_question(self):
        self.send("save_thing", thing(name="\U0001F511", place="Red box"))
        self.send("save_thing", thing(name="चाबी", place="Drawer"))
        self.assertIsNone(everyday.run(self.owner, "where is my passport?"))
        self.assertEqual(everyday.run(self.owner, "where is my चाबी"), "चाबी: Drawer.")
        self.assertIsNone(everyday.run(self.owner, "where is my चोबा"))

    def test_a_comma_is_never_read_away_and_a_mistyped_year_is_refused(self):
        for amount, saved in (("1,00,000", "100000.00"), ("1,234,567.50", "1234567.50"), ("1250.5", "1250.50")):
            self.assertEqual(household._amount(amount), saved)
        for amount in ("12,50", "1,2,3", "1_000", "1e3", "5 lakh", ""):
            with self.subTest(amount=amount), self.assertRaises(ReminderError):
                household._amount(amount)
        for day in ("0026-01-31", "0001-01-01", "9999-12-31"):  # "26" typed into the year of a date box is year 26
            with self.subTest(day=day):
                self.assertEqual(self.send("save_money", money(given_on=day)).status_code, 400)

    def test_chat_answers_who_owes_whom(self):
        self.assertEqual(everyday.run(self.owner, "who owes me money?"), "Your household list has nobody who owes you money.")
        self.send("save_money", money())
        self.send("save_money", money(person="Ravi", direction="borrowed", amount="200"))
        self.assertEqual(everyday.run(self.owner, "How much does Asha owe me?"), "Synthetic Asha owes you ₹1,500.50.")
        self.assertEqual(everyday.run(self.owner, "how much do I owe Ravi"), "You owe Ravi ₹200.00.")

    def test_the_printed_sheets_hold_no_amounts_or_numbers_and_only_the_owners_records(self):
        self.send("save_card", {"blood_group": "O+", "allergies": "<b>Synthetic</b>", "conditions": "", "medicines": "", "contacts": "", "notes": ""})
        self.send("save_thing", thing(name="Will", place="Steel cupboard"))
        Loan.objects.create(user=self.owner, loan_type="home", lender="Synthetic Bank", principal=Decimal("4321000"), interest_rate=8, emi=Decimal("40000"), start_date=date(2024, 1, 5))
        card = self.client.get("/household/print/card/")
        self.assertContains(card, "&lt;b&gt;Synthetic&lt;/b&gt;")
        self.assertEqual(card["Cache-Control"], "no-store")
        sheet = self.client.get("/household/print/family/")
        self.assertContains(sheet, "Synthetic Bank (Home Loan)")
        self.assertContains(sheet, "Will: Steel cupboard")
        for number in ("4321000", "43,21,000", "40000", "40,000"):
            self.assertNotContains(sheet, number)
        self.assertEqual(self.client.get("/household/print/other/").status_code, 404)
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get("/household/print/family/"), "Synthetic Bank")

    def test_removing_my_data_empties_the_household_list(self):
        from apps.ml_engine.services.chat_reminders import _store
        self.send("save_thing", thing())
        _store().clear_everyday(self.owner)
        self.assertEqual(household.load(self.owner)["things"], {})

    def test_home_the_briefing_and_the_weekly_review_show_what_is_due(self):
        due = (timezone.localdate() + timedelta(days=2)).isoformat()
        self.send("save_thing", thing(name="Synthetic toaster", ends_on=due))
        self.assertContains(self.client.get("/"), "Synthetic toaster warranty ends")
        page = self.client.get("/briefing/")
        self.assertContains(page, "Papers, warranties, kitchen and money due back")
        self.assertEqual(sum("Synthetic toaster" in line["text"] for line in page.context["briefing_lines"]), 1)
        self.assertContains(self.client.get("/household/"), "Is this a scam?")

    def test_a_vault_that_cannot_be_opened_says_so_and_home_still_opens(self):
        with patch.object(household, "load", side_effect=RuntimeError("synthetic")), patch.object(household, "editing", side_effect=RuntimeError("synthetic")):
            self.assertEqual(self.client.get(URL).status_code, 503)
            self.assertEqual(self.client.post(URL, {"action": "save_thing", "fields": thing(), "revision": 0}, content_type="application/json").status_code, 503)
            self.assertEqual(self.client.get("/").status_code, 200)
            self.assertContains(self.client.get("/household/print/card/"), "cannot be opened right now")

    def test_a_locked_vault_never_breaks_the_chat_or_pretends_something_was_set(self):
        from alfred_ai.services.mobile_chat import MobileError, ask
        with patch("apps.ml_engine.api.memory.memory_store", side_effect=RuntimeError("synthetic")):
            reply = self.client.post("/api/ai/actions/propose/", {"text": "wake me at 6"}, content_type="application/json")
            self.assertEqual(reply.status_code, 503)
            self.assertIn("Nothing was changed", reply.json()["detail"])
            with patch("alfred_ai.services.mobile_chat._limit"), self.assertRaises(MobileError) as refused:
                ask(self.owner, {"id": "synthetic-phone"}, {"query": "wake me at 6"}, lambda: None)
            self.assertEqual(refused.exception.status, 503)

    def test_the_list_has_a_limit(self):
        with patch.dict(household.LIMITS, things=1):
            self.send("save_thing", thing())
            self.assertEqual(self.send("save_thing", thing(name="Second")).status_code, 400)
            with self.assertRaises(ReminderError):
                everyday.run(self.owner, "I kept my drill in the shed")


class ScamCheckTests(SimpleTestCase):
    def titles(self, text):
        return {sign["title"] for sign in scam_check.check(text)["signs"]}

    def test_known_tricks_are_named(self):
        cases = {"This is CBI. Your Aadhaar is linked to money laundering, stay on the video call": "Threat of arrest",
                 "You are under digital arrest": "Threat of arrest", "Do not tell anyone, just share the OTP you got now": "Asks for an OTP, PIN or password",
                 "Scan this QR code to receive your refund of Rs 2000": "Says you must approve or scan to receive money", "Install AnyDesk so our engineer can help": "Asks you to install a remote or unknown app",
                 "Guaranteed returns of 5% weekly": "Promises sure or very high profit", "Like YouTube videos and earn Rs 5000 a day": "Pays for easy tasks",
                 "Congratulations! You have won Rs 25 lakh": "You won something you never entered", "Verify at http://sbi-kyc-update.xyz/login": "Link that borrows a known name",
                 "Open http://203.0.113.9/pay": "Link to a bare number address", "Visit https://xn--sb-lka.com": "Link with look-alike letters",
                 "Update KYC at http://sbi.co.in@evil-site.example/kyc": "Link that hides where it goes", "See https://www.sbi.co.in:login@evil-site.example": "Link that hides where it goes",
                 "Pay at https://sbimf.com.evil-site.xyz": "Link that borrows a known name",
                 **dict.fromkeys(("just send me the OTP", "Don't worry just send me the OTP", "he asked for my OTP", "caller wanted my OTP", "The caller is asking for my UPI PIN",
                                  "I got a call and he asked me for the CVV"), "Asks for an OTP, PIN or password")}
        for text, title in cases.items():
            with self.subTest(text=text):
                self.assertIn(title, self.titles(text))
                self.assertEqual(scam_check.check(text)["level"], "high")

    def test_ordinary_bank_messages_are_not_called_scams_and_nothing_is_called_safe(self):
        for text in ("Rs 450.00 debited from a/c XX1234 at SYNTHETIC STORE on 10-Mar. Not you? Call the number on your card.",
                     "123456 is your OTP. Do not share it with anyone. The bank never asks you to share your OTP.", "Your statement is ready at https://www.onlinesbi.sbi",
                     "See https://www.hdfcbank.com/offers or https://netbanking.hdfc.bank.in", "Lunch at one tomorrow?", "File your return at https://www.incometax.gov.in",
                     "Never share your OTP", "Bank staff will not ask for your OTP or PIN", "If anyone asked for your OTP, call us", "Nobody from the bank asks for my OTP", "Beware of callers asking for OTP",
                     "SBI asks you not to share your OTP", "You will be asked for an OTP at login", "I asked for my password reset", "The courier asked for my PIN code", "https://medium.com/@name/post",
                     "Write to info@sbilife.co.in or see https://www.sbimf.com", "https://hdfcsky.com/a", "https://www.amazon.co.uk/dp/1"):
            with self.subTest(text=text):
                result = scam_check.check(text)
                self.assertEqual((result["level"], result["signs"]), ("none", []))
                self.assertIn("does not prove it is safe", result["summary"])

    def test_one_weak_sign_is_only_a_caution(self):
        self.assertEqual(scam_check.check("Your electricity will be disconnected, power connection cut off")["level"], "some")

    def test_chat_checks_a_pasted_message_and_ignores_other_questions(self):
        self.assertIn("Do not pay, tap", scam_check.asked("Is this a scam: you have won Rs 10 lakh, claim now"))
        for text in ("is this a good fund", "is this scam?", "check this", None, "what is a scam"):
            self.assertIsNone(scam_check.asked(text))

    def test_a_long_hostile_text_is_checked_quickly(self):
        import time
        started = time.perf_counter()
        for text in ("share " * 2000, "a." * 5000, "account " * 1200, "won you " * 1200, "scan " * 2000, "asked my " * 550, "he asks " * 620):
            scam_check.check(text)
        self.assertLess(time.perf_counter() - started, 2)
