"""ALFRED 3.0 wall display: private words stay on the server until asked for. Synthetic people, places and amounts only."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import wall_display
from apps.budgets.models import Budget
from apps.expenses.models import Expense
from apps.loans.models import Loan
from apps.ml_engine.services import alarm_clock, everyday, household
from apps.mobility.models import BikeDocument, TravelPlan
from tests.test_household import money, thing
from tests.test_persistent_memory import SyntheticEmbeddings

ALL = "/api/display/?parts=" + ",".join(wall_display.PARTS)
HOLIDAYS = {"holidays": [{"date": "2026-01-01", "name": "Synthetic past day", "national": True}, {"date": "2999-01-01", "name": "Synthetic local day", "english": "", "national": False},
                         {"date": "2999-01-02", "name": "Synthetic festival", "english": "", "national": True}], "attribution": "Synthetic calendar"}
# Each stands for one thing a guest must not read: amount, lender, vehicle, health, place, person, employer, plans, own words.
SECRETS = ("12,34", "Zebra", "Falcon", "insulin", "Attic", "Asha", "Quokka", "Honeymoon", "biopsy", "calm tea", "₹")


class WallDisplayTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-wall-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch("apps.mobility.services.travel.trip_tools.holidays", return_value=HOLIDAYS))
        cache.clear()
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-wall-owner"), users.create_user("synthetic-wall-other")
        self.client.force_login(self.owner)

    def fill(self):
        today = timezone.localdate()
        Loan.objects.create(user=self.owner, lender="Zebra Bank", loan_type="personal", principal="500000", emi="12345.00", interest_rate="10",
                            start_date=today - timedelta(days=360), currency="INR")
        Budget.objects.create(user=self.owner, month=today.strftime("%b %Y"), base_budget="1234", inflation_adjusted="1234", currency="INR")
        Expense.objects.create(user=self.owner, amount="1234.50", category="Health", merchant="Quokka clinic", transaction_date=today, direction="debit", currency="INR")
        BikeDocument.objects.create(user=self.owner, bike_name="Falcon", document_type="insurance", document_title="Falcon policy", expiry_date=today)
        TravelPlan.objects.create(user=self.owner, title="Honeymoon", destination="Synthetic Hills", start_date=today + timedelta(days=9), status="planned")
        day = today.isoformat()
        household.change(self.owner, "save_thing", thing(name="insulin box", place="Attic", ends_on=day, ending="expiry"), 0)
        household.change(self.owner, "save_money", money(person="Asha", amount="1234", given_on=day, due_on=day), 1)
        household.change(self.owner, "save_card", {**dict.fromkeys(household.CARD, ""), "conditions": "biopsy"}, 2)
        everyday.run(self.owner, "remind me to take insulin at 11:59 pm")
        everyday.run(self.owner, "set a 20 minute calm tea timer")
        everyday.run(self.owner, "add insulin and milk to my shopping list")
        everyday.run(self.owner, "add book the biopsy to my to-do list")

    def test_a_guest_reads_kinds_dates_and_counts_but_no_private_word(self):
        self.fill()
        response = self.client.get(ALL)
        self.assertEqual(response["Cache-Control"], "no-store, private")
        for secret in SECRETS:
            self.assertNotIn(secret.lower(), str(response.json()).lower())
        parts = response.json()["parts"]
        self.assertFalse(response.json()["details"])
        self.assertIn({"text": "Vehicle paper", "why": "Due today", "tone": "warning"}, parts["today"]["rows"])
        self.assertIn({"text": "Household date", "why": "Due today", "tone": "warning"}, parts["today"]["rows"])
        self.assertGreaterEqual(parts["today"]["private"], 2)  # the money owed and the budget
        self.assertEqual(parts["soon"]["private"], 1)  # the instalment; the trip has its own card
        self.assertEqual((parts["trip"]["trip"]["place"], parts["trip"]["trip"]["days"]), ("Synthetic Hills", 9))
        self.assertEqual({row["text"] for row in parts["alarms"]["rows"]}, {"Reminder", "Timer"})
        self.assertEqual([(row["count"], row["items"]) for row in parts["lists"]["lists"]], [(2, []), (1, [])])
        self.assertIsNone(parts["briefing"]["lines"])
        self.assertEqual([row["text"] for row in parts["holidays"]["rows"]], ["Synthetic festival"] * 2)  # both years answer alike here

    def test_a_tap_shows_the_words_but_never_the_place_or_the_emergency_card(self):
        self.fill()
        shown = str(self.client.get(ALL + "&details=1").json())
        for word in ("₹12,345.00", "Zebra Bank", "Falcon", "insulin box", "Asha owes you", "Honeymoon", "calm tea", "milk", "You have spent ₹1,234.50 of ₹1,234.00"):
            self.assertIn(word, shown)
        self.assertNotIn("Attic", shown)
        self.assertEqual(shown.count("biopsy"), 1)  # the to-do line; the card's condition is never read
        for asked in ("details=0", "details=yes", "details="):
            self.assertFalse(self.client.get(f"{ALL}&{asked}").json()["details"])

    def test_an_unknown_kind_of_item_is_counted_not_named(self):
        new = dict(key="brandnew:1", group="today", why="Secret why", title="Secret title", detail="", url="/", tone="", day=timezone.localdate())
        with patch("alfred_ai.views.today_list", return_value={"rows": [new], "more": []}):
            self.assertEqual(self.client.get("/api/display/?parts=today").json()["parts"]["today"], {"rows": [], "more": 0, "private": 1})

    def test_a_guest_reads_that_a_bill_is_due_but_not_whose(self):
        from apps.ml_engine.services import bills
        with patch.object(bills, "load", return_value={"bills": {"synthetic": {"name": "Zebra Power", "kind": "electricity", "amount": "1840.00", "currency": "INR", "due_on": timezone.localdate().isoformat(),
                                                                               "repeat": "0", "late_fee": "", "upi": "", "reference": "", "note": "", "paid": []}}}):
            shown = self.client.get("/api/display/?parts=today,soon")
        self.assertIn("Bill", [row["text"] for part in shown.json()["parts"].values() for row in part["rows"]])
        self.assertNotIn("Zebra", shown.content.decode())

    def test_alike_items_are_one_line_for_a_guest(self):
        step = lambda n: dict(key=f"travel:{n}", group="soon", why="Coming up", title=f"Secret {n}", detail="", url="/", tone="", day=None)
        with patch("alfred_ai.views.today_list", return_value={"rows": [step(1), step(2)], "more": [step(3)]}):
            self.assertEqual(self.client.get("/api/display/?parts=soon").json()["parts"]["soon"], {"rows": [{"text": "Trip step (3)", "why": "", "tone": ""}], "more": 0, "private": 0})

    def test_another_person_sees_nothing_and_a_signed_out_page_gets_a_plain_401(self):
        self.fill()
        self.client.force_login(self.other)
        parts = self.client.get(ALL + "&details=1").json()["parts"]
        self.assertEqual((parts["trip"]["trip"], parts["alarms"]["rows"], [row["count"] for row in parts["lists"]["lists"]], parts["soon"]["rows"]), (None, [], [0, 0], []))
        self.assertFalse([word for word in SECRETS if word in str(parts)])
        self.client.logout()
        ended = self.client.get(ALL)
        self.assertEqual((ended.status_code, ended.json()), (401, {"detail": "Sign in again."}))
        self.assertRedirects(self.client.get("/display/"), "/login/?next=/display/", fetch_redirect_response=False)

    def test_one_broken_part_says_so_without_its_message_and_the_others_still_answer(self):
        TravelPlan.objects.create(user=self.owner, title="Synthetic", destination="Synthetic Hills", start_date=timezone.localdate(), status="planned")
        with patch("apps.ml_engine.services.chat_reminders.listing_raw", side_effect=RuntimeError("Zebra Bank")), self.assertLogs("alfred_ai.services.wall_display", "WARNING") as logs:
            parts = self.client.get("/api/display/?parts=alarms,trip,nonsense").json()["parts"]
        self.assertEqual(set(parts), {"alarms", "trip"})
        self.assertIn("could not be read", parts["alarms"]["error"])
        self.assertNotIn("Zebra", str(logs.output) + str(parts))
        with patch("apps.mobility.services.travel.trip_tools.holidays", side_effect=ValueError("Connect a synthetic calendar.")):
            cache.clear()
            self.assertEqual(self.client.get("/api/display/?parts=holidays").json()["parts"]["holidays"], {"error": "Connect a synthetic calendar."})

    def test_the_page_holds_no_record_and_a_ringing_alarm_is_not_named_on_it(self):
        self.fill()
        page = self.client.get("/display/")
        self.assertContains(page, "?names=hide")
        self.assertFalse([word for word in SECRETS + (self.owner.username,) if word in page.content.decode()])
        self.assertNotContains(page, "notifyDrawer")
        self.assertContains(self.client.get("/settings/"), 'href="/display/"')
        row = {"id": "a", "kind": "alarm", "text": "take insulin", "at": timezone.now().isoformat(), "days": [], "reminder": True}
        with patch.object(alarm_clock, "ringing", return_value=[row]):
            self.assertEqual(self.client.get("/api/ai/alarms/?names=hide").json()["ringing"][0]["name"], "Reminder")
            self.assertEqual(self.client.get("/api/ai/alarms/").json()["ringing"][0]["name"], "take insulin")
