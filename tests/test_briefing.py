"""ASSIST2-003: today's briefing is read only, links each line to its page, and says when a part cannot be read."""
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from alfred_ai.services.briefing import as_text, build
from apps.loans.models import Loan

TODAY = date(2027, 3, 10)


class BriefingTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-briefing-owner", password="unused-synthetic-pass-1")
        other = users.create_user("synthetic-briefing-other", password="unused-synthetic-pass-1")
        common = dict(loan_type="personal", principal="100000", interest_rate="12", tenure_months=24, remaining_balance="60000")
        Loan.objects.create(user=self.owner, lender="Synthetic Bank", emi="5000", start_date=date(2026, 1, 13), **common)
        Loan.objects.create(user=other, lender="Not Yours Bank", emi="7000", start_date=date(2026, 1, 12), **common)

    def test_lines_come_from_the_owners_records_with_links_and_write_nothing(self):
        before = list(Loan.objects.order_by("id").values())
        lines = build(self.owner, TODAY)
        due = [line for line in lines if line["section"] == "Due this week"]
        self.assertEqual(len(due), 1)
        self.assertIn("Synthetic Bank", due[0]["text"])
        self.assertIn("13 Mar", due[0]["text"])
        self.assertEqual(due[0]["url"], "/loans/")
        self.assertNotIn("Not Yours", as_text(lines))
        self.assertTrue(all(line["url"].startswith("/") for line in lines))
        self.assertEqual(list(Loan.objects.order_by("id").values()), before)

    def test_a_part_that_cannot_be_read_says_so(self):
        from apps.ml_engine.services import task_bots
        broken = dict(task_bots.BOTS, value_alerts=("Value alerts", 1, lambda user, today: 1 / 0, ""))
        with patch.object(task_bots, "BOTS", broken), self.assertLogs("alfred_ai.services.briefing", "ERROR"):
            lines = build(self.owner, TODAY)
        self.assertIn({"section": "Value alert", "text": "Value alerts could not be read just now.", "url": "/settings/diagnostics/"}, lines)
        self.assertTrue(any(line["section"] == "Due this week" for line in lines))

    def test_money_due_comes_first_and_the_last_line_says_how_many_are_left_out(self):
        from apps.ml_engine.services import task_bots
        many = [{"id": f"r{n}", "title": f"Synthetic reminder {n}", "detail": "", "url": "/ai/insights/#chatReminders"} for n in range(13)]
        with patch.object(task_bots, "BOTS", dict(task_bots.BOTS, chat_reminders=("Your reminders", 1, lambda user, today: many, ""))):
            lines = build(self.owner, TODAY)
        self.assertIn("Synthetic Bank", lines[0]["text"])
        self.assertEqual(len(lines), 12)
        self.assertEqual(lines[-1], {"section": "Not shown", "text": "3 more: Reminder 3.", "url": "/ai/insights/#chatReminders"})

    def test_a_vehicle_paper_that_expired_after_it_was_saved_is_in_the_briefing(self):
        from apps.mobility.models import BikeDocument
        for user, name in ((self.owner, "Synthetic Falcon"), (Loan.objects.exclude(user=self.owner).get().user, "Not Yours Bike")):
            BikeDocument.objects.create(user=user, bike_name=name, document_type="insurance", expiry_date=date(2027, 3, 1))
        line, = [line for line in build(self.owner, TODAY) if line["url"] == "/bike-service/"]
        self.assertIn("Synthetic Falcon insurance expired 01 Mar 2027", line["text"])

    def test_home_reads_the_briefing_aloud_and_links_to_its_page(self):
        self.client.force_login(self.owner)
        with patch("django.utils.timezone.localdate", return_value=TODAY):
            home = self.client.get("/")
            response = self.client.get("/briefing/")
        self.assertContains(home, 'id="homeBriefingRead"')
        self.assertContains(home, 'href="/briefing/"')
        self.assertContains(response, 'id="homeBriefing"')
        self.assertContains(response, "Due this week:")
        self.assertIn("Due this week: EMI", response.context["briefing"])


class TodayCardTests(TestCase):
    """APP2-005: what changed since yesterday, the same card on Home and the phone, and a briefing push whose tap opens a
    chat that ALFRED answers from the same records."""
    setUp = BriefingTests.setUp

    def test_yesterdays_records_join_the_briefing_each_currency_apart_and_an_empty_day_adds_nothing(self):
        from datetime import timedelta
        from apps.expenses.models import Expense
        self.assertEqual([line for line in build(self.owner, TODAY) if line["section"] == "Since yesterday"], [])
        day = TODAY - timedelta(days=1)
        for amount, direction, currency in (("120.50", "debit", "INR"), ("79.50", "debit", "INR"), ("50000", "credit", "INR"), ("20", "debit", "USD")):
            Expense.objects.create(user=self.owner, amount=amount, direction=direction, currency=currency, category="food",
                                   transaction_date=day, description="Synthetic")
        Expense.objects.create(user=self.owner, amount="999", currency="INR", category="food", transaction_date=TODAY - timedelta(days=2), description="Synthetic")
        line, = [line for line in build(self.owner, TODAY) if line["section"] == "Since yesterday"]
        self.assertEqual(line["text"], "Recorded for 09 Mar. 1 credit ₹50,000.00; 2 spends ₹200.00; 1 spend $20.00.")

    def test_own_transfers_and_card_payments_are_not_spending_or_money_received(self):
        """Critic C-09: a transfer to one's own account and a card payment were counted as spends."""
        from datetime import timedelta
        from apps.expenses.models import Expense
        def add(amount, category, direction="debit"):
            Expense.objects.create(user=self.owner, amount=amount, direction=direction, currency="INR", category=category,
                                   transaction_date=TODAY - timedelta(days=1), description="Synthetic")
        shown = lambda: [line["text"] for line in build(self.owner, TODAY) if line["section"] == "Since yesterday"]
        add("100000", "transfer"); add("40000", "credit_card"); add("100000", "transfer", "credit")
        self.assertEqual(shown(), [])
        add("500", "food")
        self.assertEqual(shown(), ["Recorded for 09 Mar. 1 spend ₹500.00."])
        add("70000", "income", "credit")
        self.assertEqual(shown(), ["Recorded for 09 Mar. 1 credit ₹70,000.00; 1 spend ₹500.00."])

    def test_the_phone_today_card_matches_home(self):
        # /api/m/home/ sends build(user) as section and text (its own test is in test_mobile_devices); Home's briefing page uses the same build.
        self.client.force_login(self.owner)
        with patch("django.utils.timezone.localdate", return_value=TODAY):
            home = self.client.get("/briefing/").context["briefing_lines"]
            phone = build(self.owner)
        self.assertTrue(home)
        self.assertEqual(phone, home)

    def test_the_briefing_question_is_answered_from_the_same_lines_and_the_push_opens_it(self):
        import os
        from tempfile import TemporaryDirectory
        from urllib.parse import quote
        from apps.ml_engine.services.instant_answers import instant_answer
        from alfred_ai.services import web_push
        from alfred_ai.services.public_http import PublicResponse
        from tests.test_web_push import decrypt, device
        reply = instant_answer(self.owner, web_push.BRIEFING_QUESTION, TODAY)
        self.assertEqual((reply["provider"], reply["grounding"]), ("local_evidence", "instant_briefing"))
        self.assertIn(as_text(build(self.owner, TODAY)), reply["answer"])
        self.assertNotIn("Not Yours", reply["answer"])
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-today-synthetic-"))}))
        sent = self.enterContext(patch("alfred_ai.services.public_http.request", return_value=PublicResponse(b"", "", 201)))
        key, phone = device()
        web_push.subscribe(self.owner, phone, "Synthetic Pixel", phone=True)
        from django.utils import timezone
        web_push.set_hour(self.owner, timezone.localtime().hour)  # the stand-in for "the set time"
        with patch("alfred_ai.services.briefing.build", return_value=[{"section": "Review", "text": "Synthetic step", "url": "/"}]):
            self.assertEqual(web_push.push_due(), 1)
        shown = decrypt(sent.call_args.kwargs["data"], key, phone)
        self.assertTrue(shown["title"].startswith("ALFRED briefing for"))
        self.assertEqual(shown["url"], "/m/#ask=" + quote(web_push.BRIEFING_QUESTION))


class TripOutlookTests(TestCase):
    """ASSIST2-003: the next trip's saved forecast and permit reference, only for the owner, with no provider call."""

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.models import TravelPlan
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-outlook-owner", password="unused-synthetic-pass-1")
        other = users.create_user("synthetic-outlook-other", password="unused-synthetic-pass-1")
        now = timezone.now()
        self.itinerary = {"weather": {"summary": "Synthetic: clear mornings, 4 to 15 °C", "confidence": "LIKELY"},
                          "weather_result": {"success": True, "stale": False, "retrieved_at": now.isoformat(),
                                             "expires_at": (now + timedelta(hours=6)).isoformat()}}
        start = TODAY + timedelta(days=5)
        self.plan = TravelPlan.objects.create(user=self.owner, title="Synthetic Tawang ride", destination="Tawang",
                                              start_date=start, end_date=start + timedelta(days=4), itinerary=self.itinerary)
        TravelPlan.objects.create(user=other, title="Not yours", destination="Leh", start_date=start, itinerary=self.itinerary)

    def outlook(self):
        with patch("apps.mobility.services.travel.cache.query", side_effect=AssertionError("no provider call")):
            return [line for line in build(self.owner, TODAY) if line["text"].startswith(("Synthetic Tawang ride: Weather in", "Synthetic Tawang ride: Permit for"))]

    def test_saved_forecast_and_permit_reference_reach_the_briefing(self):
        lines = {("Weather in Tawang" if ": Weather in Tawang." in line["text"] else "Permit for Tawang"): line for line in self.outlook()}
        self.assertEqual(len(lines), 2)
        self.assertIn("Synthetic: clear mornings, 4 to 15 °C (forecast saved", lines["Weather in Tawang"]["text"])
        self.assertIn("Inner Line Permit", lines["Permit for Tawang"]["text"])
        self.assertIn("not a live check", lines["Permit for Tawang"]["text"])
        self.assertTrue(all(line["section"] == "Trip" and line["url"].startswith("/mobility/") for line in lines.values()))
        self.assertNotIn("Leh", as_text(build(self.owner, TODAY)))

    def test_an_expired_forecast_is_not_shown_as_current(self):
        self.plan.itinerary = {**self.itinerary, "weather_result": {**self.itinerary["weather_result"], "expires_at": "2020-01-01T00:00:00+00:00"}}
        self.plan.save()
        weather = [line["text"] for line in self.outlook() if "Weather in" in line["text"]]
        self.assertEqual(len(weather), 1)
        self.assertIn("No current forecast is saved", weather[0])
        self.assertNotIn("clear mornings", weather[0])

    def test_far_trips_get_no_forecast_line_and_places_without_a_permit_get_none(self):
        from datetime import timedelta
        self.plan.start_date, self.plan.destination = TODAY + timedelta(days=20), "Synthetic Beach"
        self.plan.save()
        self.assertEqual(self.outlook(), [])
