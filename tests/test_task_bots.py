"""Proactive travel steps and in-app task bots on synthetic records only; nothing changes before Confirm."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.career.models import CareerJobAnalysis
from apps.expenses.models import Expense
from apps.investments.models import Investment
from apps.loans.models import Loan
from apps.mobility.models import BikeDocument, BikeProfile, BikeServiceRecord, TravelPlan, TravelPlanningSession, TravelResearchSession
from apps.mobility.services.travel import proactive, reminders
from apps.ml_engine.services import task_bots
from apps.reports.models import OperationalLog
from apps.reports.services import operational_logging_service
from alfred_ai import native_tasks
from tests import test_travel_planner as planner_fixtures

URL = "/api/ai/bots/"


def financial_rows():
    return [list(model.objects.order_by("pk").values()) for model in (Expense, Loan, Investment)]


class Fixtures(TestCase):
    def setUp(self):
        self.enterContext(patch("apps.mobility.services.travel.providers.base.request", side_effect=AssertionError("No network in bot tests")))
        self.dispatch = self.enterContext(patch("apps.mobility.services.travel_research.dispatch"))
        self.today = timezone.localdate()
        self.user = get_user_model().objects.create_user("synthetic-bot-owner", password="Test12345!", city="Bengaluru")
        self.other = get_user_model().objects.create_user("synthetic-bot-other", password="Test12345!")
        self.client.force_login(self.user)

    def trip(self, days=5, user=None, **fields):
        user = user or self.user
        plan = TravelPlan.objects.create(user=user, title="Synthetic Coorg ride", destination="Coorg", status="planned",
            start_date=self.today + timedelta(days=days), end_date=self.today + timedelta(days=days + 2), transport_mode="ride", **fields)
        TravelPlanningSession.objects.create(user=user, plan=plan, title=plan.title, state={})
        return TravelPlan.objects.select_related("planning_session").get(pk=plan.pk)

    def post(self, **data):
        return self.client.post(URL, data, content_type="application/json")


class ProactiveTravelTests(Fixtures):
    def test_saved_trip_gets_next_steps_from_its_own_records(self):
        plan = self.trip(days=5)
        kinds = {step["kind"]: step for step in proactive.next_steps(plan, self.today)}
        self.assertEqual(set(kinds), {"weather", "stay", "packing", "reminder"})
        self.assertEqual(kinds["weather"]["action"], {"type": "recheck"})
        self.assertIn("never books", kinds["stay"]["detail"])
        self.assertTrue(all(link["url"].startswith("https://") for link in kinds["stay"]["links"]))
        self.assertEqual(kinds["reminder"]["action"]["local_time"], f"{plan.start_date - timedelta(days=1)}T18:00")
        self.assertTrue(kinds["reminder"]["action"]["enable"])
        self.assertNotIn(reminders.KEY, TravelPlan.objects.get(pk=plan.pk).planning_state)  # read-only

    def test_far_trip_waits_for_forecast_window_and_closed_trips_get_nothing(self):
        plan = self.trip(days=25)
        weather = next(step for step in proactive.next_steps(plan, self.today) if step["kind"] == "weather")
        self.assertEqual(weather["title"], "Weather check opens later")
        self.assertIsNone(weather["action"])
        # Google forecasts ten days, today included: the last day of the trip comes into view nine days before it.
        self.assertEqual(weather["due_on"], str(plan.end_date - timedelta(days=9)))
        plan.status = "cancelled"
        self.assertEqual(proactive.next_steps(plan, self.today), [])

    def test_changes_from_a_recheck_and_bike_records_are_flagged(self):
        bike = BikeProfile.objects.create(user=self.user, display_name="Synthetic bike", model_name="Synthetic 350")
        BikeServiceRecord.objects.create(user=self.user, bike_profile=bike, bike_name="Synthetic bike", service_date=self.today - timedelta(days=200),
                                         next_service_date=self.today + timedelta(days=3))
        plan = self.trip(days=5, vehicle_profile=bike)
        TravelResearchSession.objects.create(session=plan.planning_session, recheck=True, status="ready", completed_at=timezone.now(),
                                             changes=["Coorg: forecast rain changed from 2 to 40 mm across the trip."])
        steps = proactive.next_steps(plan, self.today)
        self.assertIn("forecast rain changed from 2 to 40 mm", next(s for s in steps if s["kind"] == "changed")["detail"])
        self.assertTrue(any("service due" in s["detail"].lower() for s in steps if s["kind"] == "vehicle"))
        self.assertNotIn("weather", {s["kind"] for s in steps})  # a check from today is current

    def test_trip_ideas_use_the_next_free_weekend_and_say_what_is_unchecked(self):
        saturday = self.today + timedelta(days=(5 - self.today.weekday()) % 7 or 7)
        TravelPlan.objects.create(user=self.user, title="Busy", status="planned", start_date=saturday, end_date=saturday + timedelta(days=1))
        result = proactive.trip_ideas(self.user, self.today)
        self.assertEqual(result["free_dates"]["start"], str(saturday + timedelta(days=7)))
        self.assertTrue(result["ideas"])
        self.assertTrue(all(idea["source_freshness"] == "STATIC_REFERENCE" for idea in result["ideas"]))
        self.assertIn("not checked", result["note"])
        self.assertEqual(proactive.trip_ideas(self.other, self.today)["ideas"], [])  # no home city, no guess

    def test_weekend_ideas_step_aside_once_the_open_trip_shows_its_own_places(self):
        """Owner check 2026-11-19: the same place appeared in "Suggested for you" and in the trip's own cards."""
        from apps.mobility.services.travel_conversation import new_session
        session = new_session(self.user)
        path = f"/api/mobility/planner/suggestions/?session={session.pk}"
        self.assertTrue(self.client.get(path).json()["trip_ideas"]["ideas"])
        session.candidates = [{"name": "Synthetic shortlist place"}]
        session.save(update_fields=["candidates"])
        self.assertEqual(self.client.get(path).json()["trip_ideas"]["ideas"], [])

    def test_suggestions_endpoint_is_owner_only_and_not_cached(self):
        plan = self.trip(days=5)
        response = self.client.get(f"/api/mobility/planner/suggestions/?session={plan.planning_session.pk}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store, private")
        self.assertTrue(response.json()["next_steps"])
        self.assertEqual(self.client.get("/api/mobility/planner/suggestions/").json()["next_steps"], response.json()["next_steps"])
        other = self.trip(days=5, user=self.other)
        self.assertEqual(self.client.get(f"/api/mobility/planner/suggestions/?session={other.planning_session.pk}").status_code, 404)
        self.assertEqual(self.client.get("/api/mobility/planner/suggestions/?session=x").status_code, 400)


class TaskBotTests(Fixtures):
    def spend(self, amount, days_ago=1, category="food"):
        return Expense.objects.create(user=self.user, amount=Decimal(amount), category=category, currency="INR",
                                      transaction_date=self.today - timedelta(days=days_ago), description="Synthetic spend")

    def test_weekly_money_review_is_decimal_exact_deduplicated_and_superseded(self):
        self.spend("1200.50"); self.spend("99.50", category="travel"); self.spend("10.00", days_ago=9); self.spend("5.25", category="other")
        first = self.post(operation="run", bot="money_review").json()["proposal"]
        self.assertEqual(first["items"][0]["title"], "Spent ₹1,305.25 in the last 7 days")
        self.assertIn("The 7 days before: ₹10.00", first["items"][0]["detail"])
        self.assertEqual(first["items"][1]["id"], "uncategorised")
        self.assertEqual(self.post(operation="run", bot="money_review").json()["proposal"]["proposal_id"], first["proposal_id"])
        self.spend("1.00")
        second = self.post(operation="run", bot="money_review").json()["proposal"]
        self.assertNotEqual(second["proposal_id"], first["proposal_id"])
        self.assertEqual([p["proposal_id"] for p in self.client.get(URL).json()["proposals"]], [second["proposal_id"]])

    def test_confirm_marks_reviewed_and_rejects_stale_tampered_or_repeated_reviews(self):
        self.spend("50.00")
        before = financial_rows()
        proposal = task_bots.run(self.user, "money_review", self.today)
        confirm = dict(operation="confirm", proposal_id=proposal["proposal_id"], item_ids=[proposal["items"][0]["id"]],
                       fingerprint=proposal["fingerprint"], confirmed=True)
        self.assertEqual(self.post(**{**confirm, "confirmed": False}).status_code, 400)
        self.assertEqual(self.post(**{**confirm, "fingerprint": "0" * 64}).status_code, 400)
        self.assertEqual(self.post(**{**confirm, "item_ids": ["invented"]}).status_code, 400)
        self.assertEqual(self.post(**{**confirm, "extra": 1}).status_code, 400)
        self.spend("7.00")  # the records the review depends on changed
        self.assertEqual(self.post(**confirm).status_code, 409)
        stale = OperationalLog.objects.get(payload__proposal_id=proposal["proposal_id"])
        self.assertEqual(stale.event_type, task_bots.PENDING)
        fresh = task_bots.run(self.user, "money_review", self.today)
        confirm.update(proposal_id=fresh["proposal_id"], item_ids=[fresh["items"][0]["id"]], fingerprint=fresh["fingerprint"])
        response = self.post(**confirm)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("Nothing else changed", response.json()["message"])
        self.assertEqual(self.post(**confirm).status_code, 409)
        self.assertEqual(financial_rows()[1:], before[1:])
        self.assertEqual(len(financial_rows()[0]), len(before[0]) + 1)  # only the test's own new spend

    def test_travel_prep_reminder_applies_once_only_after_confirm(self):
        plan = self.trip(days=5)
        proposal = self.post(operation="run", bot="travel_prep").json()["proposal"]
        item = next(item for item in proposal["items"] if item["action"] and item["action"]["type"] == "reminder")
        self.assertNotIn(reminders.KEY, TravelPlan.objects.get(pk=plan.pk).planning_state)
        self.assertEqual(self.client.get(f"/mobility/?session={plan.planning_session.pk}").status_code, 200)
        response = self.post(operation="confirm", proposal_id=proposal["proposal_id"], item_ids=[item["id"]],
                             fingerprint=proposal["fingerprint"], confirmed=True)
        self.assertEqual(response.status_code, 200, response.content)
        policy = reminders.reminder_payload(plan.planning_session)
        self.assertTrue(policy["enabled"])
        self.assertEqual([(r["local_time"], r["status"]) for r in policy["reminders"]], [(f"{plan.start_date - timedelta(days=1)}T18:00", "scheduled")])
        self.dispatch.assert_not_called()  # the recheck item was not chosen

    def test_travel_prep_recheck_queues_research_when_chosen(self):
        plan = self.trip(days=5)
        proposal = task_bots.run(self.user, "travel_prep", self.today)
        item = next(item for item in proposal["items"] if item["action"] and item["action"]["type"] == "recheck")
        task_bots.confirm(self.user, proposal["proposal_id"], [item["id"]], proposal["fingerprint"], self.today)
        self.assertTrue(TravelResearchSession.objects.filter(session=plan.planning_session, recheck=True).exists())

    def test_bills_bot_completes_a_lender_name_the_bank_cut_off(self):
        from apps.loans.services.loan_intelligence import full_lender_name
        loan = Loan.objects.create(user=self.user, lender="Bajaj Housing Financ", principal=Decimal("100000"), interest_rate=9.5,
                                   emi=Decimal("4321.00"), currency="INR", start_date=(self.today + timedelta(days=3)).replace(year=self.today.year - 1))
        self.assertIn("to Bajaj Housing Finance around", task_bots.run(self.user, "bills_due", self.today)["items"][0]["title"])
        loan.refresh_from_db()
        self.assertEqual(loan.lender, "Bajaj Housing Financ", "the stored record is never rewritten")
        for name, shown in (("BAJAJ HOUSING FINANC", "Bajaj Housing Finance"), ("Bajaj", "Bajaj"), ("Bajaj Fin", "Bajaj Fin"),
                            ("Tata Capital", "Tata Capital"), ("Synthetic Lender", "Synthetic Lender"), ("", "")):
            with self.subTest(name=name):
                self.assertEqual(full_lender_name(name), shown)

    def test_bills_paperwork_and_career_bots_read_only_their_owner_records(self):
        Loan.objects.create(user=self.user, lender="Synthetic Bank", principal=Decimal("100000"), interest_rate=9.5, emi=Decimal("4321.00"),
                            currency="INR", start_date=(self.today + timedelta(days=3)).replace(year=self.today.year - 1))
        Loan.objects.create(user=self.other, lender="Other Bank", principal=Decimal("1"), interest_rate=1, emi=Decimal("1"),
                            start_date=self.today.replace(year=self.today.year - 1))
        bills = task_bots.run(self.user, "bills_due", self.today)
        self.assertEqual(len(bills["items"]), 1)
        self.assertIn("EMI ₹4,321.00 to Synthetic Bank", bills["items"][0]["title"])
        self.assertIn("never pays", bills["items"][0]["detail"])
        BikeDocument.objects.create(user=self.user, bike_name="Synthetic bike", document_type="insurance", expiry_date=self.today + timedelta(days=10))
        BikeDocument.objects.create(user=self.user, bike_name="Synthetic bike", document_type="puc", expiry_date=self.today + timedelta(days=200))
        papers = task_bots.run(self.user, "paperwork", self.today)
        self.assertEqual([item["title"] for item in papers["items"]], [f"Synthetic bike insurance expires {self.today + timedelta(days=10):%d %b %Y}"])
        applied = (self.today - timedelta(days=30)).isoformat()
        CareerJobAnalysis.objects.create(user=self.user, job_title="Synthetic Analyst", company="Example Co",
            extracted_payload={"application": {"stage": "applied", "history": [{"stage": "applied", "on": applied}], "follow_ups": []}})
        career = task_bots.run(self.user, "career_follow_ups", self.today)
        self.assertEqual(career["items"][0]["title"], "Follow up: Synthetic Analyst at Example Co")
        self.assertIn("nothing is sent", career["items"][0]["detail"])
        self.assertIsNone(task_bots.run(self.other, "career_follow_ups", self.today))

    def test_fund_review_reports_drops_and_abstains_when_prices_are_missing(self):
        Investment.objects.create(user=self.user, asset_name="Synthetic Flexi Cap", amfi_scheme_code="100001", currency="INR",
                                  invested_amount=Decimal("1000"), current_value=Decimal("1000"))
        navs = ["100"] * 18 + ["90", "80"]  # enough fresh daily prices for a signal; the parser gives real dates
        history = {"series": [{"scheme_code": "100001", "nav_date": self.today - timedelta(days=len(navs) - index), "nav": Decimal(nav)}
                              for index, nav in enumerate(navs)]}
        target = "apps.investments.services.portfolio_intelligence.portfolio_intelligence_service._get_amfi_history_report"
        with patch(target, return_value=history):
            proposal = task_bots.run(self.user, "fund_review", self.today)
        self.assertEqual(proposal["items"][0]["title"], "Synthetic Flexi Cap: Check")
        self.assertIn("never buys or sells", proposal["items"][0]["detail"])
        with patch(target, side_effect=OSError("offline")):
            response = self.post(operation="run", bot="fund_review")
        self.assertEqual(response.status_code, 400)
        self.assertIn("not available", response.json()["detail"])

    def test_owner_isolation_and_audit_redaction(self):
        self.spend("10.00")
        proposal = task_bots.run(self.user, "money_review", self.today)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["proposals"], [])
        self.assertEqual(self.post(operation="dismiss", proposal_id=proposal["proposal_id"]).status_code, 400)
        self.assertEqual(self.post(operation="run", bot="shell").status_code, 400)
        record = OperationalLog.objects.get(payload__proposal_id=proposal["proposal_id"])
        self.assertEqual(set(operational_logging_service.serialize(record)["payload"]), {"bot", "state", "for_date"})
        self.client.force_login(self.user)
        self.assertEqual(self.post(operation="dismiss", proposal_id=proposal["proposal_id"]).status_code, 200)
        self.assertEqual(self.client.get(URL).json()["proposals"], [])
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    def test_daily_schedule_runs_each_bot_once_per_cadence_and_survives_one_failure(self):
        self.spend("10.00")
        self.trip(days=5)
        with patch.dict(task_bots.BOTS, fund_review=("Fund review", 1, lambda user, today: 1 / 0, "")):
            first = native_tasks.DAILY_JOBS["task-bots"]()
        self.assertGreaterEqual(first["failed"], 1)
        self.assertTrue(task_bots.pending(self.user))
        self.assertTrue(all(p["proposal_id"] for p in task_bots.pending(self.user)))
        with patch.object(task_bots, "run", wraps=task_bots.run) as again:
            task_bots.run_scheduled(self.today)
        self.assertNotIn("money_review", {call.args[1] for call in again.call_args_list if call.args[0] == self.user})
        self.assertEqual(task_bots.run_scheduled(self.today + timedelta(days=7))["status"], "completed")


class RecheckRouteChangeTests(TestCase):
    setUp, ready, chosen = (getattr(planner_fixtures.TravelPlannerTests, name) for name in ("setUp", "ready", "chosen"))

    def test_recheck_reports_a_changed_route_distance(self):
        from apps.mobility.services.travel_research import queue_research, run_research
        session = self.chosen()
        name = session.candidates[0]["name"]
        session.candidates[0]["distance_km"] = (session.candidates[0].get("distance_km") or 100) + 150
        session.save(update_fields=["candidates"])
        run = queue_research(session, recheck=True)
        run_research(run.id)
        run.refresh_from_db()
        self.assertTrue(any(change.startswith(f"{name}: route distance changed") for change in run.changes), run.changes)


class MoreBotsTests(Fixtures):
    """Auto-categorise acts only on Confirm; the other five bots only read the owner's records."""

    def row(self, merchant, amount, days_ago=1, category="other", user=None, **fields):
        fields.setdefault("currency", "INR")
        return Expense.objects.create(user=user or self.user, merchant=merchant, amount=Decimal(amount), category=category,
                                      transaction_date=self.today - timedelta(days=days_ago), **fields)

    def test_categorise_files_a_spend_only_after_confirm_and_skips_unclear_merchants(self):
        for days in (40, 50):
            self.row("Synthetic Cafe", "120.00", days, category="food")
        self.row("Synthetic Mixed", "10.00", 40, category="food"); self.row("Synthetic Mixed", "10.00", 41, category="shopping")
        self.row("Synthetic Cafe", "99.00", 40, category="other", user=self.other)  # another owner's history never counts
        target = self.row("synthetic cafe ", "130.00")
        self.row("Synthetic Mixed", "12.00")
        proposal = task_bots.run(self.user, "categorise", self.today)
        self.assertEqual([item["action"]["expense_id"] for item in proposal["items"]], [target.pk])
        self.assertEqual(Expense.objects.get(pk=target.pk).category, "other")  # nothing changes before Confirm
        item = proposal["items"][0]
        response = self.post(operation="confirm", proposal_id=proposal["proposal_id"], item_ids=[item["id"]],
                             fingerprint=proposal["fingerprint"], confirmed=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("filed under Food", response.json()["message"])
        target.refresh_from_db()
        self.assertEqual((target.category, target.amount), ("food", Decimal("130.00")))
        self.assertIsNone(task_bots.run(self.user, "categorise", self.today))

    def test_categorise_confirm_refuses_a_spend_changed_after_the_review(self):
        for days in (40, 50):
            self.row("Synthetic Cafe", "120.00", days, category="food")
        target = self.row("Synthetic Cafe", "130.00")
        proposal = task_bots.run(self.user, "categorise", self.today)
        Expense.objects.filter(pk=target.pk).update(category="travel")
        response = self.post(operation="confirm", proposal_id=proposal["proposal_id"], item_ids=[proposal["items"][0]["id"]],
                             fingerprint=proposal["fingerprint"], confirmed=True)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(Expense.objects.get(pk=target.pk).category, "travel")

    def test_budget_pace_warns_only_when_spending_runs_ahead(self):
        from datetime import date
        from apps.budgets.models import Budget
        day = date(2026, 11, 10)  # a third of the month has gone
        Budget.objects.create(user=self.user, month="Nov 2026", base_budget=Decimal("3000"), inflation_adjusted=Decimal("3000"), currency="INR")
        Expense.objects.create(user=self.user, amount=Decimal("900.00"), category="food", currency="INR", transaction_date=date(2026, 11, 5))
        self.assertIsNone(task_bots.run(self.user, "budget_pace", day))  # 30% used, on pace
        Expense.objects.create(user=self.user, amount=Decimal("600.00"), category="food", currency="INR", transaction_date=date(2026, 11, 6))
        item = task_bots.run(self.user, "budget_pace", day)["items"][0]
        self.assertEqual(item["title"], "Budget: ₹1,500.00 of ₹3,000.00 spent (50%)")
        self.assertIn("About ₹71.43 a day keeps you inside it.", item["detail"])  # 1,500 over the 21 days left

    def test_goals_subscriptions_duplicates_and_statements_are_read_only(self):
        from apps.budgets.models import SavingsGoal
        from apps.expenses.models import BankAccount, StatementUpload
        SavingsGoal.objects.create(user=self.user, name="Synthetic bike fund", target_amount=Decimal("1000"), saved_amount=Decimal("400"),
                                   target_date=self.today + timedelta(days=45), currency="INR")
        SavingsGoal.objects.create(user=self.user, name="Synthetic old goal", target_amount=Decimal("500"), saved_amount=Decimal("100"),
                                   target_date=self.today - timedelta(days=3), currency="INR")
        SavingsGoal.objects.create(user=self.user, name="Synthetic far goal", target_amount=Decimal("500"), target_date=self.today + timedelta(days=400))
        for days in (5, 35, 65):
            self.row("Synthetic Stream", "199.00", days, category="subscription")
            self.row("Synthetic Landlord", "20000.00", days, category="rent")  # recurs, but is not a forgotten subscription
            self.row("Synthetic Lender EMI", "10000.00", days, category="loan", classification="loan")
            self.row("Synthetic Legacy Club", "99.00", days, category="subscription", currency=None)
        for days in (5, 35, 65):
            self.row("Synthetic Varying", "100.00" if days != 35 else "300.00", days)
        self.row("Synthetic Twice", "45.00", 2); self.row("Synthetic Twice", "45.00", 2)
        self.row("Synthetic Two refs", "45.00", 3, external_reference="A1"); self.row("Synthetic Two refs", "45.00", 3, external_reference="B2")
        account = BankAccount.objects.create(user=self.user, nickname="Synthetic Savings", account_number="TEST-BOT-1")
        upload = StatementUpload.objects.create(user=self.user, bank_account=account, file_name="synthetic.pdf")
        self.row("Synthetic Statement Row", "1.00", 50, bank_account=account, statement_upload=upload)
        before = financial_rows()
        titles = {bot: [item["title"] for item in (task_bots.run(self.user, bot, self.today) or {"items": []})["items"]]
                  for bot in ("goal_check", "subscriptions", "duplicates", "statements_due")}
        self.assertEqual(len(titles["goal_check"]), 2)
        self.assertIn("Synthetic old goal: target date", titles["goal_check"][0])
        self.assertTrue(titles["goal_check"][1].startswith("Synthetic bike fund: ₹"))
        self.assertEqual(titles["subscriptions"], ["Synthetic Legacy Club: about ₹99.00 every month", "Synthetic Stream: about ₹199.00 every month"])
        self.assertEqual(titles["duplicates"], [f"2 x ₹45.00 at Synthetic Twice on {self.today - timedelta(days=2):%d %b}"])
        self.assertEqual(titles["statements_due"], ["Upload a new statement for Synthetic Savings " + account.masked_account_number])
        self.assertEqual(financial_rows(), before)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["proposals"], [])


class HourlyBotScheduleTests(Fixtures):
    def spend(self, amount):
        return Expense.objects.create(user=self.user, amount=Decimal(amount), category="food", currency="INR",
                                      transaction_date=self.today - timedelta(days=1), merchant="Synthetic Shop")

    def test_local_daily_bots_refresh_each_run_and_a_dismissed_list_stays_dismissed(self):
        from apps.budgets.models import Budget
        Budget.objects.create(user=self.user, month=self.today.strftime("%b %Y"), base_budget=Decimal("100"),
                              inflation_adjusted=Decimal("100"), currency="INR")
        self.spend("95.00")
        first = task_bots.run_scheduled(self.today)
        pace = [p for p in task_bots.pending(self.user) if p["bot"] == "budget_pace"]
        self.assertEqual(len(pace), 1)
        task_bots.dismiss(self.user, pace[0]["proposal_id"])
        task_bots.run_scheduled(self.today)  # an hour later, nothing changed
        self.assertEqual([p for p in task_bots.pending(self.user) if p["bot"] == "budget_pace"], [])
        self.spend("10.00")  # a new spend the same day
        task_bots.run_scheduled(self.today)
        refreshed = [p for p in task_bots.pending(self.user) if p["bot"] == "budget_pace"]
        self.assertEqual(len(refreshed), 1)
        self.assertIn("₹105.00 of ₹100.00", refreshed[0]["items"][0]["title"])
        self.assertEqual(first["failed"], 0)

    def test_online_fund_bot_and_weekly_bots_keep_their_cadence(self):
        from apps.expenses.models import BankAccount
        account = BankAccount.objects.create(user=self.user, nickname="Synthetic Savings", account_number="TEST-HOURLY-1")
        from apps.expenses.models import StatementUpload
        upload = StatementUpload.objects.create(user=self.user, bank_account=account, file_name="synthetic.pdf")
        Expense.objects.create(user=self.user, bank_account=account, statement_upload=upload, amount=Decimal("1.00"), currency="INR",
                               transaction_date=self.today - timedelta(days=50))  # gives the weekly statements bot a review
        with patch.object(task_bots, "run", wraps=task_bots.run) as first:
            task_bots.run_scheduled(self.today)
        self.assertIn("fund_review", {call.args[1] for call in first.call_args_list if call.args[0] == self.user})
        with patch.object(task_bots, "run", wraps=task_bots.run) as again:
            task_bots.run_scheduled(self.today)
        bots = {call.args[1] for call in again.call_args_list if call.args[0] == self.user}
        self.assertIn("categorise", bots)
        reviewed_weekly = {p["bot"] for p in task_bots.pending(self.user) if task_bots.BOTS[p["bot"]][1] == 7}
        self.assertTrue(reviewed_weekly)
        self.assertFalse(reviewed_weekly & bots)  # a weekly bot that already produced this week's review waits a week


class NoticeBotsTests(Fixtures):
    """The seven notice-only bots read the owner's records and carry no action at all."""

    def items(self, bot, user=None):
        return task_bots.BOTS[bot][2](user or self.user, self.today)

    def test_reconciliation_flags_a_stale_balance_and_a_holding_that_disagrees_with_its_price(self):
        from apps.expenses.models import BankAccount
        account = BankAccount.objects.create(user=self.user, bank_name="Synthetic Bank", account_number="0001", currency="INR",
                                             current_balance=Decimal("1000.00"))
        Expense.objects.create(user=self.user, bank_account=account, amount=Decimal("10"), currency="INR", direction="debit",
                               closing_balance=Decimal("1000.00"), transaction_date=self.today - timedelta(days=5))
        self.assertEqual(self.items("reconciliation"), [])  # the statement balance is still the latest figure
        Expense.objects.create(user=self.user, bank_account=account, amount=Decimal("250.50"), currency="INR", direction="debit",
                               transaction_date=self.today - timedelta(days=2))
        Investment.objects.create(user=self.user, asset_name="Synthetic Fund", currency="INR", units=Decimal("10"), nav=Decimal("12.5"),
                                  current_value=Decimal("100"), invested_amount=Decimal("100"))
        Investment.objects.create(user=self.other, asset_name="Other Fund", currency="INR", units=Decimal("1"), nav=Decimal("2"),
                                  current_value=Decimal("9"), invested_amount=Decimal("9"))
        before = financial_rows()
        balance, holding = self.items("reconciliation")
        self.assertIn("₹749.50", balance["detail"])
        self.assertIn("₹125.00", holding["detail"])
        self.assertEqual((balance["action"], holding["action"], financial_rows()), (None, None, before))
        self.assertEqual(len(self.items("reconciliation", self.other)), 1)

    def test_document_inbox_evidence_and_privacy_bots_report_uploads_without_touching_them(self):
        from apps.expenses.models import StatementUpload
        old = StatementUpload.objects.create(user=self.user, file_name="synthetic-old.pdf", original_file="statement_uploads/synthetic-old.pdf",
                                             parser_status="parsed")
        StatementUpload.objects.filter(pk=old.pk).update(uploaded_at=timezone.now() - timedelta(days=120))
        StatementUpload.objects.create(user=self.user, file_name="synthetic-new.pdf", parser_status="needs_review")
        StatementUpload.objects.create(user=self.user, file_name="synthetic-bad.pdf", parser_status="failed")
        expired = StatementUpload.objects.create(user=self.user, file_name="synthetic-expired.pdf", parser_status="parsed", extracted_payload={
            "import_review": {"state": "pending", "expires_at": (timezone.now() - timedelta(hours=1)).isoformat()}})
        Investment.objects.create(user=self.user, asset_name="Synthetic Stale Fund", amfi_scheme_code="100001", currency="INR", units=Decimal("1"),
                                  nav=Decimal("10"), nav_date=self.today - timedelta(days=30), current_value=Decimal("10"), invested_amount=Decimal("10"))
        Investment.objects.create(user=self.user, asset_name="Synthetic Waiting Fund", amfi_scheme_code="100002", currency="INR", units=Decimal("1"),
                                  current_value=Decimal("10"), invested_amount=Decimal("10"))
        inbox = {item["id"]: item for item in self.items("document_inbox")}
        self.assertIn("2 Finance upload(s) wait", inbox["review:Finance"]["title"])
        self.assertIn("1 Finance upload(s) could not be read", inbox["failed:Finance"]["title"])
        evidence = [item["title"] for item in self.items("evidence_check")]
        self.assertEqual(evidence, ["Synthetic Stale Fund: the price is out of date", "Synthetic Waiting Fund: no AMFI price yet",
                                    "A Finance import review has expired"])
        self.assertIn(f"/expenses/uploads/{expired.pk}/review/", [item["url"] for item in self.items("evidence_check")])
        privacy = self.items("privacy_housekeeping")
        self.assertEqual([item["title"] for item in privacy], ["1 bank statement file(s) older than 90 days are still stored"])
        self.assertIn("never deletes", privacy[0]["detail"])
        self.assertEqual(StatementUpload.objects.filter(user=self.user).exclude(original_file="").count(), 1)
        for bot in ("document_inbox", "evidence_check", "privacy_housekeeping"):
            self.assertEqual(self.items(bot, self.other), [])

    def test_backup_guardian_counts_the_nightly_backup(self):
        """Critic C-08: it said no backup was visible although the nightly one worked."""
        from alfred_ai.services import auto_backup
        def ids(nightly, folder=""):
            with patch.object(auto_backup, "status", return_value=nightly), self.settings(ALFRED_BACKUP_DIR=folder):
                return [item["id"] for item in self.items("backup_guardian")]
        stamp = lambda days: (timezone.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M UTC")
        old = (timezone.localdate() - timedelta(days=20)).isoformat()
        for folder in ("", "synthetic-missing-backups"):
            with self.subTest(folder=folder):
                self.assertEqual(ids({"last_ok": stamp(1), "error": ""}, folder), [])
                self.assertEqual(ids({"last_ok": stamp(1), "last_try": stamp(0), "error": "TimeoutError"}, folder), [])
                self.assertEqual(ids({"last_ok": stamp(20)}, folder), [f"backup:old:{old}"])
                for nightly in ({}, {"last_try": stamp(0), "error": "Not set up"}, {"last_ok": "damaged"}, {"last_ok": 5}):
                    self.assertEqual(ids(nightly, folder), ["backup:none"])

    def test_backup_guardian_reads_only_the_age_of_the_newest_complete_backup(self):
        import json, os, tempfile
        from pathlib import Path
        with self.settings(ALFRED_BACKUP_DIR=""):
            item, = self.items("backup_guardian")
            self.assertEqual((item["id"], item["url"]), ("backup:none", "/settings/#settingsBackupKey"))
            self.assertEqual(self.items("backup_guardian", self.other), [])  # only the person who runs this PC
        with tempfile.TemporaryDirectory() as folder, self.settings(ALFRED_BACKUP_DIR=folder):
            self.assertEqual([item["id"] for item in self.items("backup_guardian")], ["backup:none"])
            unfinished, done = Path(folder, "a", "backup.json"), Path(folder, "b", "backup.json")
            for path, complete in ((unfinished, False), (done, True)):
                path.parent.mkdir(); path.write_text(json.dumps({"complete": complete}), encoding="utf-8")
            self.assertEqual(self.items("backup_guardian"), [])
            stamp = (timezone.now() - timedelta(days=20)).timestamp()
            os.utime(done, (stamp, stamp))
            item, = self.items("backup_guardian")
            self.assertIn("more than 7 days ago", item["detail"])
            self.assertNotIn(folder, json.dumps(item))
            self.assertEqual(sorted(path.name for path in Path(folder).iterdir()), ["a", "b"])
        with self.settings(ALFRED_BACKUP_DIR=os.path.join(tempfile.gettempdir(), "synthetic-missing-backups")):
            self.assertEqual([item["id"] for item in self.items("backup_guardian")], ["backup:none"])

    def test_app_health_reports_blocked_checks_low_disk_and_recent_errors_for_the_operator_only(self):
        operational_logging_service.log(user=self.user, module="expenses", category="api", scope="synthetic", event_type="synthetic_error",
                                        severity="error", message="Synthetic failure")
        blocked = {"blocked_checks": [{"key": "worker", "label": "Background processing", "detail": "No heartbeat.", "manual_task": "Restart ALFRED."}]}
        usage = type("Usage", (), {"free": 1024 ** 3})()
        with self.settings(ALFRED_NATIVE_RUNTIME=True), patch("alfred_ai.services.native_readiness.native_readiness_snapshot", return_value=blocked), \
                patch("shutil.disk_usage", return_value=usage):
            titles = [item["title"] for item in self.items("app_health")]
            self.assertEqual(self.items("app_health", self.other), [])
        self.assertEqual(titles, ["Background processing needs attention", "Less than 5 GB is free on the drive that holds your data",
                                  "1 error(s) in expenses in the last 24 hours"])
        with self.settings(ALFRED_NATIVE_RUNTIME=False), patch("shutil.disk_usage", return_value=type("Usage", (), {"free": 10 ** 12})()):
            item, = self.items("app_health")
        self.assertEqual(item["id"], "errors:expenses:1")
        self.assertIn("Latest: Synthetic failure", item["detail"])

    def test_daily_review_lists_the_first_item_of_the_three_most_pressing_reviews_and_changes_nothing(self):
        from apps.budgets.models import SavingsGoal
        Loan.objects.create(user=self.user, lender="Synthetic Bank", principal=Decimal("100000"), interest_rate=9.5, emi=Decimal("4321.00"),
                            currency="INR", start_date=(self.today + timedelta(days=3)).replace(year=self.today.year - 1))
        SavingsGoal.objects.create(user=self.user, name="Synthetic goal", target_amount=Decimal("1000"), saved_amount=Decimal("100"),
                                   target_date=self.today + timedelta(days=30), currency="INR")
        self.assertEqual(self.items("daily_review"), [])
        with self.settings(ALFRED_BACKUP_DIR=""):
            for bot in ("goal_check", "backup_guardian", "bills_due"):
                task_bots.run(self.user, bot, self.today)
            task_bots.run(self.other, "backup_guardian", self.today)
            before = financial_rows()
            proposal = task_bots.run(self.user, "daily_review", self.today)
            again = task_bots.run(self.user, "daily_review", self.today)
            done = task_bots.confirm(self.user, proposal["proposal_id"], [item["id"] for item in proposal["items"]], proposal["fingerprint"], self.today)
        opened = [task_bots.BOTS[bot][0] for bot in ("bills_due", "backup_guardian", "goal_check") if any(p["bot"] == bot for p in task_bots.pending(self.user))]
        self.assertEqual([item["title"].split(":")[0] for item in proposal["items"]], opened)
        self.assertIn("Backup guardian", opened)
        self.assertEqual(proposal["proposal_id"], again["proposal_id"])
        self.assertEqual((done["applied"], financial_rows()), ([], before))
        self.assertTrue(all(item["action"] is None for item in proposal["items"]))

    def test_every_notice_bot_is_listed_and_daily_review_runs_last(self):
        names = list(task_bots.BOTS)
        self.assertEqual(names[-7:], ["reconciliation", "document_inbox", "backup_guardian", "evidence_check", "app_health",
                                      "privacy_housekeeping", "daily_review"])
        self.assertFalse(task_bots.NETWORK_BOTS & set(names[-7:]))
        self.assertEqual(self.client.get(URL).json()["bots"][-1]["label"], "Daily review")


class SuggestionLevelTests(Fixtures):
    """L3-PRO: the level the person chose, dismissals that hold until the facts change, and why each review is shown."""

    def say(self, level):
        return patch.object(task_bots.preferences, "known", return_value={"suggestions": level} if level else {})

    def spend(self, merchant="Synthetic Store", category="other", amount="100"):
        return Expense.objects.create(user=self.user, merchant=merchant, category=category, amount=amount, direction="debit", classification="expense",
                                      transaction_date=self.today - timedelta(days=1), source="manual")

    def scheduled(self, bot):
        with patch.object(task_bots, "BOTS", {bot: task_bots.BOTS[bot]}):
            task_bots.run_scheduled(self.today)
        return [proposal for proposal in task_bots.pending(self.user) if proposal["bot"] == bot]

    def test_a_dismissed_item_stays_away_until_its_own_facts_change(self):
        self.spend(); self.spend()
        with self.say(None):
            first = self.scheduled("duplicates")
            self.assertEqual(len(first[0]["items"]), 1)
            task_bots.dismiss(self.user, first[0]["proposal_id"])
            self.spend("Synthetic Cafe"); self.spend("Synthetic Cafe")
            second = self.scheduled("duplicates")  # the new pair alone, not the dismissed one again
            self.assertEqual(["Synthetic Cafe" in item["title"] for item in second[0]["items"]], [True])
            self.assertEqual(task_bots.confirm(self.user, second[0]["proposal_id"], [second[0]["items"][0]["id"]], second[0]["fingerprint"], self.today)["applied"], [])
            self.spend()  # a third entry: the facts changed
            self.assertEqual([item["title"][:3] for item in self.scheduled("duplicates")[0]["items"]], ["3 x"])  # and the reviewed pair stays away too

    def test_a_check_the_person_runs_shows_everything_and_the_timer_leaves_it_alone(self):
        self.spend(); self.spend()
        with self.say(None):
            task_bots.dismiss(self.user, self.scheduled("duplicates")[0]["proposal_id"])
            self.assertEqual(self.scheduled("duplicates"), [])
            asked = task_bots.run(self.user, "duplicates", self.today)
            self.assertTrue(asked["why"].startswith("You ran this check: "))
            self.assertEqual([row["proposal_id"] for row in self.scheduled("duplicates")], [asked["proposal_id"]])

    def test_only_answer_me_stops_ideas_but_not_dates(self):
        self.spend(); self.spend()
        with self.say(None):
            self.assertTrue(self.scheduled("duplicates")[0]["why"].startswith("Daily check: "))
        with self.say("answers"):
            self.assertEqual(self.scheduled("duplicates"), [])  # the one already waiting is hidden too
            self.assertIsNotNone(task_bots.run(self.user, "duplicates", self.today))  # asked for, so answered
            BikeProfile.objects.create(user=self.user, display_name="Synthetic bike", model_name="Synthetic 350")
            BikeServiceRecord.objects.create(user=self.user, bike_name="Synthetic bike", service_date=self.today - timedelta(days=200), next_service_date=self.today + timedelta(days=3))
            self.assertEqual(len(self.scheduled("paperwork")), 1)
        self.assertLessEqual(task_bots.ADVICE, set(task_bots.BOTS))

    def test_suggest_things_prepares_no_steps(self):
        for _ in range(2):
            self.spend("Synthetic Cafe", "food")
        self.spend("Synthetic Cafe", amount="55")
        for level, prepared in (("suggestions", False), ("proposals", True), (None, True)):
            with self.subTest(level=level), self.say(level):
                proposal = self.scheduled("categorise")[0]
                self.assertEqual(bool(proposal["items"][0]["action"]), prepared)
        with self.say("suggestions"):
            proposal = self.scheduled("categorise")[0]
            task_bots.confirm(self.user, proposal["proposal_id"], [proposal["items"][0]["id"]], proposal["fingerprint"], self.today)
        self.assertEqual(Expense.objects.filter(category="other").count(), 1)  # nothing was filed
