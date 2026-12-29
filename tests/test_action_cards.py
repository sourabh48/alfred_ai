"""APP2-007: "add 250 lunch", "plan a weekend in X" and "draft a reply to the recruiter" become action cards on synthetic data;
nothing is written until the exact card is approved, money needs a fresh passkey on the phone, and nothing is ever sent."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from apps.career.models import CareerJobAnalysis, CareerResume
from apps.expenses.models import Expense
from apps.ml_engine.services import action_cards
from apps.mobility.models import TravelPlan
from apps.reports.models import OperationalLog

TODAY = date(2026, 12, 3)  # a Thursday
MESSAGE = ("Hi, I am a recruiter at Synthetic Corp. We have a Backend Engineer opening. What is your notice period? "
           "Can we schedule a call this week? Please share your bank account number.")


class ActionCardTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner, self.other = users.create_user("cards-synthetic"), users.create_user("cards-other")
        self.client.force_login(self.owner)
        self.enterContext(patch("apps.ml_engine.services.action_cards._home", return_value="INR"))

    def propose(self, text):
        # The API passes its own localdate() (a date patch in the service never applied: this failed once the real day moved on).
        with patch("apps.ml_engine.api.assistant_actions.timezone") as clock:
            clock.localdate.return_value = TODAY
            response = self.client.post("/api/ai/actions/propose/", {"text": text}, content_type="application/json")
        return response.json()

    def approve(self, proposal):
        return self.client.post("/api/ai/actions/confirm/", {**{k: proposal[k] for k in ("proposal_id", "action", "fields")}, "confirmed": True},
                                content_type="application/json")

    def test_add_250_lunch_is_a_draft_until_approved_then_saved_once(self):
        card = self.propose("add 250 lunch")["proposal"]
        self.assertEqual((card["action"], card["fields"]["amount"], card["fields"]["description"], card["fields"]["date"]),
                         ("add_expense", "250.00", "lunch", "2026-12-03"))
        self.assertIn("₹250.00", card["summary"])
        self.assertEqual(card["fields"]["category"], "food")  # 2026-12-04 owner's phone: "lunch" was filed under other
        self.assertFalse(Expense.objects.exists())  # nothing written by the card
        edited = {**card, "fields": {**card["fields"], "amount": "2500.00"}}
        self.assertEqual(self.approve(edited).status_code, 400)  # the approved values are the reviewed ones
        self.assertEqual(self.approve(card).json()["link_text"], "Open Expenses")
        self.assertEqual(self.approve(card).json()["already_applied"], True)
        spend, = Expense.objects.all()
        self.assertEqual((spend.user, spend.amount, spend.direction, spend.classification, spend.transaction_date),
                         (self.owner, Decimal("250.00"), "debit", "expense", TODAY))
        yesterday = self.propose("spent ₹1,200.50 on fuel yesterday")["proposal"]["fields"]
        self.assertEqual((yesterday["amount"], yesterday["description"], yesterday["date"]), ("1200.50", "fuel", "2026-12-02"))
        self.assertIn("under ₹10,00,000", self.propose("add 1000000 house")["detail"])
        # Audit V13 (2026-12-09): these went to the month-spend answer, or kept "spent on" in the words.
        for text in ("Add an expense of 250 rupees for coffee today", "Log ₹250 spent on coffee"):
            fields = self.propose(text)["proposal"]["fields"]
            self.assertEqual((fields["amount"], fields["description"], fields["date"]), ("250.00", "coffee", "2026-12-03"), text)

    def test_money_lent_is_a_private_note_saved_once_after_confirm(self):
        from apps.ml_engine.services import household
        with TemporaryDirectory(prefix="alfred-lent-synthetic-") as root, override_settings(ALFRED_MEMORY_DIR=str(Path(root) / "vault")):
            card = self.propose("I lent Synthetic Asha 500 for lunch yesterday")["proposal"]
            self.assertEqual(household.load(self.owner)["money"], {})
            self.assertEqual(self.approve(card).status_code, 201)
            self.assertTrue(self.approve(card).json()["already_applied"])
            row, = household.load(self.owner)["money"].values()
            self.assertEqual(row, {"person": "Synthetic Asha", "direction": "lent", "amount": "500.00", "currency": "INR", "given_on": "2026-12-02", "due_on": "", "note": "lunch", "paid": []})
            self.assertEqual(household.load(self.other)["money"], {})
            self.assertFalse(Expense.objects.exists())
            self.assertNotIn("Asha", str(list(OperationalLog.objects.values())))  # who owes money stays in the vault
            card = self.propose("I lent Synthetic Asha 700")["proposal"]
            with patch("apps.ml_engine.services.household._store", side_effect=RuntimeError("synthetic")):
                self.assertEqual(self.approve(card).status_code, 503)  # said plainly, and the same card still works
            self.assertEqual(self.approve(card).status_code, 201)

    def test_plan_a_weekend_starts_a_trip_plan_for_the_coming_weekend_and_books_nothing(self):
        card = self.propose("plan a weekend in Coorg")["proposal"]
        self.assertEqual(card["fields"], {"destination": "Coorg", "start_date": "2026-12-05", "end_date": "2026-12-06"})
        self.assertFalse(TravelPlan.objects.exists())
        self.assertEqual(self.approve(card).status_code, 201)
        plan, = TravelPlan.objects.all()
        self.assertEqual((plan.user, plan.title, plan.destination), (self.owner, "Weekend in Coorg", "Coorg"))
        self.assertIn("Nothing is booked", plan.notes)
        self.assertEqual(self.approve(self.propose("plan a weekend in Coorg")["proposal"]).status_code, 409)  # the same weekend twice
        self.assertEqual(action_cards._weekend(date(2026, 12, 5)), (date(2026, 12, 12), date(2026, 12, 13)))  # on a Saturday: the next
        self.assertEqual(action_cards._weekend(date(2026, 12, 6)), (date(2026, 12, 12), date(2026, 12, 13)))

    def test_a_recruiter_reply_is_drafted_from_the_saved_message_and_never_sent(self):
        self.assertIn("No saved recruiter message", self.propose("draft a reply to the recruiter")["detail"])
        CareerResume.objects.create(user=self.owner, uploaded_file=SimpleUploadedFile("cv.txt", b"cv"), file_name="cv.txt", parser_status="parsed",
                                    extracted_text="Backend Engineer. Cut API latency by 40% with Django and SQL.",
                                    extracted_payload={"role": "Backend Engineer", "experience_years": 5, "skills": ["Python", "Django"]})
        job = CareerJobAnalysis.objects.create(user=self.owner, job_url="https://jobs.example.test/1", job_title="Backend Engineer",
                                               company="Synthetic Corp", extracted_payload={"source_kind": "recruiter_message", "intake_message_text": MESSAGE})
        CareerJobAnalysis.objects.create(user=self.other, job_url="https://jobs.example.test/2", job_title="Not yours", company="Other Corp",
                                         extracted_payload={"source_kind": "recruiter_message", "intake_message_text": MESSAGE})
        self.assertIn("No saved recruiter message from Other", self.propose("draft a reply to the recruiter at Other")["detail"])
        card = self.propose("draft a reply to the recruiter at synthetic")["proposal"]
        self.assertEqual(card["fields"], {"job": job.pk})
        self.assertIn("Subject: Re: Backend Engineer at Synthetic Corp", card["summary"])
        self.assertIn("Do not send it by email", card["summary"])  # the bank-account ask is flagged, never answered
        with patch("apps.career.services.career_mail.deliver", side_effect=AssertionError("nothing is sent")):
            receipt = self.approve(card).json()
        self.assertEqual((receipt["url"], receipt["link_text"]), ("/career/", "Open Career"))

    def test_the_phone_needs_a_passkey_for_an_added_spend_only(self):
        from alfred_ai.services.mobile_chat import ask
        from apps.ml_engine.services.assistant_actions import MONEY_ACTIONS
        self.assertEqual(MONEY_ACTIONS, ("create_savings_goal", "update_savings_goal", "add_expense"))
        device = {"id": "synthetic-phone"}
        with patch("alfred_ai.services.mobile_chat._limit"):
            spend = ask(self.owner, device, {"query": "add 250 lunch"}, lambda: None)["proposal"]
            trip = ask(self.owner, device, {"query": "plan a weekend in Coorg"}, lambda: None)["proposal"]
        self.assertEqual((spend["needs_passkey"], trip["needs_passkey"]), (True, False))
        self.assertFalse(Expense.objects.exists())

    def test_a_lakh_is_never_read_as_one_rupee_and_a_foreign_home_never_takes_rupees(self):
        amount = lambda text: self.propose(text)["proposal"]["fields"]["amount"]
        for text, expected in (("paid 1.5 lakh for bike", "150000.00"), ("add ₹2k lunch", "2000.00"), ("spent 3 thousand on shoes", "3000.00"), ("paid rs 1,250.50 for cake", "1250.50")):
            with self.subTest(text=text):
                self.assertEqual(amount(text), expected)
        self.assertIn("under ₹10,00,000", self.propose("paid 1 crore for a house")["detail"])
        with patch("apps.ml_engine.services.action_cards._home", return_value="USD"):
            self.assertIn("other currencies", self.propose("add ₹250 lunch")["detail"])
            self.assertEqual(self.propose("add 40 dollars lunch")["proposal"]["fields"], {"amount": "40.00", "description": "lunch", "category": "food", "date": "2026-12-03", "currency": "USD"})

    def test_ordinary_questions_are_not_cards(self):
        for text in ("how much did I spend on lunch?", "add a savings goal Synthetic bike of 1000", "plan my retirement"):
            self.assertNotEqual((action_cards.propose(self.owner, text, TODAY) or {}).get("action"), "add_expense", text)
        self.assertIsNone(action_cards.propose(self.owner, "what should I do this weekend in Coorg?", TODAY))
