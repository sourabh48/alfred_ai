"""ALFRED 3.0 leftovers of the first release: Later for a suggestion, money coming in and one suggestion in the weekly review, the scam of the week."""
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from alfred_ai.services import briefing
from apps.expenses.models import Expense
from apps.ml_engine.services import scam_check, task_bots

URL = "/api/ai/bots/"


class Fixtures(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-weekly"), users.create_user("synthetic-weekly-other")
        self.client.force_login(self.owner)
        self.today = timezone.localdate()

    def record(self, amount, days_ago=1, direction="debit", category="food", currency="INR", merchant="Synthetic Store", user=None, today=None):
        return Expense.objects.create(user=user or self.owner, merchant=merchant, category=category, amount=Decimal(amount), currency=currency, direction=direction,
                                      classification="expense" if direction == "debit" else "", transaction_date=(today or self.today) - timedelta(days=days_ago), source="manual")

    def say(self, level):
        return patch.object(task_bots.preferences, "known", return_value={"suggestions": level} if level else {})


class LaterTests(Fixtures):
    def scheduled(self, day, *bots):
        with patch.object(task_bots, "BOTS", {bot: task_bots.BOTS[bot] for bot in bots or ("duplicates",)}):
            task_bots.run_scheduled(day)
        return self.waiting(day)

    def waiting(self, day):
        with patch("django.utils.timezone.localdate", return_value=day):
            return [proposal["bot"] for proposal in task_bots.pending(self.owner)]

    def test_a_review_put_off_comes_back_after_a_week_or_with_something_new(self):
        day = self.today
        self.record("100"); self.record("100")
        self.assertEqual(self.scheduled(day, "duplicates", "daily_review"), ["daily_review", "duplicates"])
        identity = next(row["proposal_id"] for row in task_bots.pending(self.owner) if row["bot"] == "duplicates")
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(URL, {"operation": "later", "proposal_id": identity}, "application/json").status_code, 400)  # not theirs
        self.client.force_login(self.owner)
        said = self.client.post(URL, {"operation": "later", "proposal_id": identity}, "application/json").json()["message"]
        until = day + timedelta(days=7)
        self.assertEqual(said, f"Put off until {until.day} {until:%B}. It comes back sooner if there is something new in it.")
        self.assertEqual(self.client.get(URL).json()["proposals"], [])  # the daily review does not repeat it either
        self.assertEqual(self.scheduled(day + timedelta(days=6)), [])  # the timer leaves it alone
        self.assertIn("duplicates", self.waiting(until))
        self.record("55", merchant="Synthetic Cafe"); self.record("55", merchant="Synthetic Cafe")
        self.assertIn("duplicates", self.scheduled(day + timedelta(days=1)))  # a new pair

    def test_the_budget_day_count_is_not_something_new_and_asking_shows_it(self):
        shown = {"text": "a"}
        bots = {"budget_pace": ("Budget pace", 1, lambda user, today: [{"id": f"budget:1:{today}", "title": f"Budget {shown['text']}", "detail": f"{today.day} of 31 days", "url": "/budgets/", "action": None}], "Pace.")}
        with patch.object(task_bots, "BOTS", bots):
            task_bots.run(self.owner, "budget_pace", self.today, trigger="schedule")
            task_bots.later(self.owner, task_bots.pending(self.owner)[0]["proposal_id"])
            task_bots.run(self.owner, "budget_pace", self.today + timedelta(days=1), trigger="schedule")
            self.assertEqual(task_bots.pending(self.owner), [])  # only the days moved on
            self.assertIsNotNone(task_bots.run(self.owner, "budget_pace", self.today + timedelta(days=1)))  # they ran the check
            self.assertEqual(len(task_bots.pending(self.owner)), 1)
            task_bots.later(self.owner, task_bots.pending(self.owner)[0]["proposal_id"])
            shown["text"] = "b"
            task_bots.run(self.owner, "budget_pace", self.today + timedelta(days=1), trigger="schedule")
            self.assertEqual([row["items"][0]["title"] for row in task_bots.pending(self.owner)], ["Budget b"])

    def test_an_answered_or_unknown_review_cannot_be_put_off(self):
        self.record("100"); self.record("100")
        found = task_bots.run(self.owner, "duplicates", self.today)
        task_bots.dismiss(self.owner, found["proposal_id"])
        for identity, status in ((found["proposal_id"], 409), ("0" * 32, 400), (None, 400)):
            self.assertEqual(self.client.post(URL, {"operation": "later", "proposal_id": identity}, "application/json").status_code, status)


class WeekTests(Fixtures):
    def part(self, title, today=None):
        return next(([(row["title"], row["detail"]) for row in part["rows"]] for part in briefing.week(self.owner, today or self.today) if part["title"] == title), [])

    def test_money_coming_in_is_kept_by_currency_and_apart_from_spending(self):
        today = date(2026, 3, 3)  # the seven days begin on 25 February
        self.record("50000", 0, "credit", "income", today=today)
        self.record("250.50", 6, "credit", "shopping", today=today)  # a refund on 25 February
        self.record("9000", 7, "credit", "income", today=today)  # 24 February: the week before
        self.record("40", 2, "credit", "income", currency="USD", today=today)
        self.record("7000", 2, "credit", "transfer", today=today)  # own money moved
        self.record("99999", 1, "credit", "income", user=self.other, today=today)
        rows = briefing._money_in(self.owner, today)
        self.assertEqual([(row["title"], row["detail"]) for row in rows], [
            ("Came in: ₹50,250.50 in the last 7 days", "Refunds and other money returned or not yet explained are ₹250.50 of it. The 7 days before: ₹9,000.00."),
            ("Came in: $40.00 in the last 7 days", "Nothing is recorded for the 7 days before.")])

    def test_a_week_without_credits_is_said_and_an_empty_one_is_left_out(self):
        self.assertEqual(briefing._money_in(self.owner, self.today), [])
        self.record("100")
        self.assertEqual([row["title"] for row in briefing._money_in(self.owner, self.today)], ["No money coming in is recorded for the last 7 days"])
        self.assertEqual(self.part("Money")[0][0], "No money coming in is recorded for the last 7 days")

    def test_one_open_suggestion_is_offered_until_it_is_answered_or_put_off(self):
        self.assertEqual(self.part("One suggestion"), [])
        self.record("100"); self.record("100"); self.record("55", merchant="Synthetic Cafe"); self.record("55", merchant="Synthetic Cafe")
        self.assertEqual(len(self.part("One suggestion")), 1)
        self.assertIn("Synthetic Cafe", self.part("One suggestion")[0][0])
        with self.say("answers"):
            self.assertEqual((self.part("One suggestion"), self.part("Scam of the week")), ([], []))
        found = task_bots.run(self.owner, "duplicates", self.today)
        task_bots.later(self.owner, found["proposal_id"])
        self.assertEqual(self.part("One suggestion"), [])

    def test_the_scam_changes_each_monday_and_needs_no_new_claim(self):
        monday = date(2026, 12, 28)
        week = {scam_check.tip(monday + timedelta(days=day))["title"] for day in range(7)}
        self.assertEqual(len(week), 1)
        self.assertNotIn(scam_check.tip(monday + timedelta(days=7))["title"], week)  # 4 January: a new year changes nothing
        self.assertEqual({scam_check.tip(monday + timedelta(weeks=n))["title"] for n in range(12)}, {sign[1] for sign in scam_check.SIGNS})
        self.assertIn("call 1930", self.part("Scam of the week")[0][1])
        page = self.client.get("/briefing/")
        self.assertContains(page, "Scam of the week")
        self.assertContains(page, 'href="/household/#scamCheck"')
