"""Home: plain figures from the canonical baseline, first-run steps and a read-only attention list."""
import os
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.budgets.models import Budget
from apps.career.models import CareerProfile
from apps.expenses.models import BankAccount, Expense


class HomePageTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-home", password="synthetic-pass-123")
        self.client.force_login(self.user)

    def home(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        return response

    @staticmethod
    def today(page):
        """Every row of "For you today", in order, also those behind "Show more"."""
        return page.context["rows"] + page.context["more"]

    def test_new_account_sees_what_to_add_instead_of_zero_figures(self):
        CareerProfile.objects.create(user=self.user, role="Profile pending", experience_years=0, skills="")  # Career's placeholder
        response = self.home()
        self.assertEqual([tile["amount"] for tile in response.context["glance"]], [None, None, None, None])
        # The Command Centre shows three of the four tiles (this month's spending lives on Money overview) and net worth.
        self.assertContains(response, "Not added yet", count=3)
        self.assertIsNone(response.context["net_worth"])
        self.assertContains(response, "Not known yet")
        self.assertContains(response, "0 of 6 done.")
        self.assertEqual({row["action"] for row in self.today(response)}, {"Add key", "Set up sign-in"})  # this account manages ALFRED

    def test_missing_keys_are_asked_for_only_while_missing_and_maps_from_everyone(self):
        keys = {"TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic-google", "ALFRED_GOOGLE_CLIENT_ID": "synthetic-id", "ALFRED_GOOGLE_CLIENT_SECRET": "synthetic-secret"}
        # Once sign-in is set up, only provider-verified people get in (owner decision 2026-11-19).
        self.user.email_identities.create(provider="google", subject="g-home-1", email="home1@example.org")
        with patch.dict(os.environ, keys):
            calm = self.home()
            self.assertEqual(self.today(calm), [])
            self.assertContains(calm, "Nothing needs you right now.")  # UI2-003: the section stays first, saying so
        other = get_user_model().objects.create_user("synthetic-home-2", password="synthetic-pass-123")
        other.email_identities.create(provider="google", subject="g-home-2", email="home2@example.org")
        self.client.force_login(other)
        # Every person may add their own Maps key (owner decision 2026-11-19); sign-in setup is asked only of the manager.
        page = self.home().content.decode()
        self.assertIn("Add your Google Maps Platform key", page)
        self.assertNotIn("Sign-in is not set up", page)
        with patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-home-keys-synthetic-"))}):
            from alfred_ai.services import personal_keys
            personal_keys.save(other, {"TRAVEL_GOOGLE_MAPS_API_KEY": "synthetic-own-maps-key"})
            self.assertNotContains(self.home(), "Add your Google Maps Platform key")

    def test_figures_are_the_canonical_ones_and_reading_home_writes_nothing(self):
        self.user.monthly_income, self.user.monthly_income_basis = 100000, "monthly"
        self.user.save()
        today = timezone.localdate()
        account = BankAccount.objects.create(user=self.user, account_number="SYNHOME01", account_type="savings", current_balance="150000.00", currency="INR")
        BankAccount.objects.create(user=self.user, account_number="SYNHOME02", account_type="credit", current_balance="-30000.00", currency="INR")
        Expense.objects.create(user=self.user, bank_account=account, amount="12000.50", category="Groceries", transaction_date=today,
                               direction="debit", currency="INR")
        Budget.objects.create(user=self.user, month=today.strftime("%b %Y"), base_budget="10000.00", inflation_adjusted="10000.00", currency="INR")
        before = [list(model.objects.values()) for model in (BankAccount, Expense, Budget)]
        response = self.home()
        amounts = [tile["amount"] for tile in response.context["glance"]]
        self.assertEqual(amounts, [150000.0, 30000.0, 12000.5, 87999.5])  # 100,000 - 0 EMI - 12,000.50
        self.assertEqual([(row["tone"], row["spent"], row["limit"]) for row in self.today(response) if row.get("spent") is not None],
                         [("danger", 12000.5, 10000)])
        self.assertContains(response, "over this month&#x27;s budget")
        # The spoken briefing reads the same figures and notices the page shows.
        briefing = self.client.get("/api/ai/briefing/").json()["text"]
        self.assertIn("Money in your bank accounts: ₹1,50,000.00.", briefing)
        self.assertIn("You have spent ₹12,000.50 of ₹10,000.00: over this month's budget.", briefing)
        self.assertEqual([list(model.objects.values()) for model in (BankAccount, Expense, Budget)], before)

    def test_briefing_names_the_next_trip_and_skips_past_or_cancelled_ones(self):
        from datetime import timedelta
        from apps.mobility.models import TravelPlan
        today = timezone.localdate()
        TravelPlan.objects.create(user=self.user, title="Synthetic Old Ride", start_date=today - timedelta(days=3), status="planned")
        TravelPlan.objects.create(user=self.user, title="Synthetic Dropped Trip", start_date=today + timedelta(days=2), status="cancelled")
        TravelPlan.objects.create(user=self.user, title="Synthetic Hills", start_date=today + timedelta(days=9), status="planned")
        briefing = self.client.get("/api/ai/briefing/").json()["text"]
        self.assertIn(f"Your next trip, Synthetic Hills, starts on {today + timedelta(days=9):%A %d %B}.", briefing)
        self.assertNotIn("Old Ride", briefing); self.assertNotIn("Dropped", briefing)
        self.assertNotIn("₹", briefing)  # nothing added yet: no figure is read out as zero

    def test_budget_in_another_currency_is_not_compared_in_rupees(self):
        today = timezone.localdate()
        Budget.objects.create(user=self.user, month=today.strftime("%b %Y"), base_budget="1.00", inflation_adjusted="1.00", currency="USD")
        self.assertEqual([row for row in self.today(self.home()) if row.get("spent") is not None], [])

    def test_command_centre_reads_in_importance_order_and_the_score_moved_to_money_overview(self):
        from datetime import timedelta
        from apps.budgets.models import SavingsGoal
        from apps.loans.models import Loan
        from apps.mobility.models import BikeDocument
        today = timezone.localdate()
        start = today - timedelta(days=50)  # its next instalment falls on this day of the month: within 30 days
        Loan.objects.create(user=self.user, loan_type="personal", lender="Synthetic Lender", principal="120000.00", interest_rate=10,
                            emi="10000.00", tenure_months=12, start_date=start, currency="INR")
        SavingsGoal.objects.create(user=self.user, name="Synthetic Bike Fund", target_amount="50000.00", saved_amount="12500.00",
                                   target_date=today + timedelta(days=200), currency="INR")
        BikeDocument.objects.create(user=self.user, bike_name="Synthetic Bike", document_type="puc", expiry_date=today + timedelta(days=10))
        page = self.home()
        html = page.content.decode()
        order = ["homeGreeting", "homeGlanceTitle", "homeTodayTitle", "homeAssistantTitle", "homeMailTitle", "homeGoalsTitle", "homeMoneyTitle", "homeStatus"]
        positions = [html.index(f'id="{name}"') for name in order]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn('id="healthScoreRing"', html)  # detail, one click away
        self.assertIn('href="/dashboard/"', html)
        self.assertContains(self.client.get("/dashboard/"), 'id="healthScoreRing"')
        loan, papers = [next(row for row in self.today(page) if row["key"].startswith(kind)) for kind in ("loan:", "doc:")]
        self.assertIn("EMI ₹10,000.00 to", loan["title"])
        self.assertIn(loan["group"], ("today", "soon"))
        goal = page.context["goals"][0]
        self.assertEqual((goal["percent"], goal["saved"], goal["target"]), (25, "₹12,500.00", "₹50,000.00"))
        self.assertContains(page, "25.0% saved")
        due = today + timedelta(days=10)
        self.assertEqual((papers["title"], papers["why"], papers["group"]), (f"Synthetic Bike PUC expires {due:%d %b %Y}", f"In 10 days, {due.day} {due:%b}", "soon"))

    def test_net_worth_shows_only_when_assets_and_debts_are_known(self):
        self.user.monthly_income, self.user.monthly_income_basis = 50000, "monthly"
        self.user.save()
        BankAccount.objects.create(user=self.user, account_number="SYNHOME03", account_type="savings", current_balance="90000.00", currency="INR")
        BankAccount.objects.create(user=self.user, account_number="SYNHOME04", account_type="credit", current_balance="-15000.00", currency="INR")
        response = self.home()
        self.assertEqual(response.context["net_worth"], 75000.0)
        self.assertContains(response, 'data-inr="75000.0"')

    def test_a_waiting_review_shows_once_and_what_was_handled_today_is_counted(self):
        from apps.ml_engine.services import task_bots
        self.assertContains(self.client.get("/automations/"), "none prepared today yet")
        items = [task_bots._item("dup:1", "Synthetic duplicate", "Two entries look the same.", "/expenses/")]
        with patch.dict(task_bots.BOTS, {"duplicates": ("Possible duplicates", 1, lambda user, today: items, "test")}):
            first = task_bots.run(self.user, "duplicates")
            task_bots.run(self.user, "daily_review")  # it only repeats the first item of the others
            self.assertEqual([row["title"] for row in self.today(self.home()) if row.get("review")], ["Possible duplicates: Synthetic duplicate"])
            task_bots.dismiss(self.user, first["proposal_id"])
            items.append(task_bots._item("dup:2", "Synthetic second", "Another pair.", "/expenses/"))
            task_bots.run(self.user, "duplicates")
            self.assertEqual(self.client.get("/automations/").context["automations"]["today"], {"handled": 1, "total": 3})

    def test_each_item_is_listed_once_with_its_reason_and_what_needs_an_ok_comes_first(self):
        from datetime import timedelta
        from apps.loans.models import Loan
        from apps.ml_engine.services import task_bots
        from apps.mobility.models import BikeDocument
        today = timezone.localdate()
        Loan.objects.create(user=self.user, loan_type="personal", lender="Synthetic Lender", principal="120000.00", interest_rate=10, emi="10000.00",
                            tenure_months=12, start_date=today, currency="INR")  # its day of the month is today
        papers = BikeDocument.objects.create(user=self.user, bike_name="Synthetic Bike", document_type="puc", expiry_date=today - timedelta(days=2))
        BikeDocument.objects.create(user=self.user, bike_name="Synthetic Bike", document_type="insurance", expiry_date=today + timedelta(days=5))
        step = task_bots._item("spend:7", "Synthetic Shop", "₹10 with no category.", "/expenses/", {"type": "categorise", "expense_id": 7, "category": "food", "label": "Food"})
        with patch.dict(task_bots.BOTS, {"categories": ("Uncategorised spends", 1, lambda user, today: [step], "test")}):
            for bot in ("bills_due", "paperwork", "categories", "daily_review"):
                self.assertIsNotNone(task_bots.run(self.user, bot))
            page = self.home()
        rows = [row for row in self.today(page) if not row["key"].startswith("setup:")]
        self.assertEqual([(row["group"], row["why"]) for row in rows], [("ok", "Needs your OK"), ("overdue", f"Overdue since {papers.expiry_date.day} {papers.expiry_date:%b}"),
                         ("today", "Due today"), ("soon", f"In 5 days, {today + timedelta(days=5):%-d %b}" if os.name != "nt" else f"In 5 days, {today + timedelta(days=5):%#d %b}")])
        for once in ("Synthetic Bike PUC", "EMI ₹10,000.00", "Synthetic Shop"):  # the reviews, the notices and the papers count repeat none of them
            self.assertEqual(page.content.decode().count(f">{once}"), 1, once)
        self.assertContains(page, "File under Food")
        self.assertNotContains(page, "Vehicle documents expired")

    def test_one_block_that_fails_says_so_and_the_others_still_show(self):
        with patch("alfred_ai.views._home_goals", side_effect=RuntimeError("synthetic")), self.assertLogs("alfred.health", "ERROR"):
            page = self.home()
        self.assertContains(page, "Goals could not be read just now. Your records are unchanged.")
        self.assertContains(page, 'id="homeMoneyFreshness"')
        with patch("apps.ml_engine.services.task_bots.paperwork", side_effect=RuntimeError("synthetic")), self.assertLogs("alfred_ai.services.home_today", "ERROR"):
            self.assertIn("Vehicle papers and service could not be read just now", [row["title"] for row in self.today(self.home())])

    def test_only_blocks_that_changed_come_back_and_only_the_signed_in_persons(self):
        from apps.budgets.models import SavingsGoal
        found = self.client.get("/api/home/blocks/?glance=x&today=x&money=x&goals=x&status=x&setup=x").json()["blocks"]
        self.assertEqual(set(found), {"glance", "today", "money", "goals", "status", "setup"})
        versions = {name: block["version"] for name, block in found.items()}
        self.assertEqual(self.client.get("/api/home/blocks/", versions).json(), {"blocks": {}})
        SavingsGoal.objects.create(user=self.user, name="Synthetic Fund", target_amount="50000.00", saved_amount="500.00", currency="INR")
        changed = self.client.get("/api/home/blocks/", versions).json()["blocks"]
        self.assertEqual(set(changed), {"goals", "setup"})  # and "Budgets and goals" is done in Get started
        self.assertIn("Synthetic Fund", changed["goals"]["html"])
        self.assertEqual(self.client.get("/api/home/blocks/?nothing=x").json(), {"blocks": {}})
        self.client.force_login(get_user_model().objects.create_user("synthetic-home-3", password="synthetic-pass-123"))
        self.assertNotIn("Synthetic Fund", self.client.get("/api/home/blocks/?goals=x").json()["blocks"]["goals"]["html"])
        self.client.logout()
        self.assertEqual(self.client.get("/api/home/blocks/?goals=x").status_code, 302)

    def test_automations_show_last_finish_and_say_never_or_missed_honestly(self):
        import time
        from django.core.cache import cache
        self.addCleanup(cache.clear)
        cache.set("native:daily:task-bots:success", time.time() - 600, timeout=None)
        cache.set("native:daily:nightly-training:success", time.time() - 30 * 3600, timeout=None)
        cache.set("native:daily:cloud-backup:running", 1)
        rows = {row["key"]: row["state"] for row in self.client.get("/automations/").context["automations"]["rows"]}
        self.assertEqual(rows, {"task-bots": "active", "brain-finetune": "never", "nightly-training": "missed", "cloud-backup": "running",
                                "research-desk": "never", "retrieval-quality": "never"})
        page = self.client.get("/automations/")
        self.assertContains(page, "Not finished on this PC yet")
        self.assertContains(page, 'id="taskBotsList"')
        self.assertContains(page, "Missed")

    def test_a_job_that_failed_or_did_nothing_is_not_shown_as_active(self):
        import time
        from django.core.cache import cache
        self.addCleanup(cache.clear)
        for problem, state, text in (("not_set_up", "setup", "Not set up"), ("monthly_limit", "waiting", "Waiting"), ("failed", "failed", "Failed")):
            with self.subTest(problem=problem):
                cache.set("native:daily:cloud-backup:success", time.time() - 600, timeout=None)  # yesterday's good run stays as the date
                cache.set("native:daily:cloud-backup:problem", problem, timeout=None)
                page = self.client.get("/automations/")
                row = next(row for row in page.context["automations"]["rows"] if row["key"] == "cloud-backup")
                self.assertEqual(row["state"], state)
                self.assertContains(page, f'<span class="cc-pill cc-pill-{state}">{text}</span>', html=True)

    def test_nightly_training_row_follows_the_trainers_own_status(self):
        """Audit 2026-12-22: the row said Active while the training of ALFRED's own model had stopped for days."""
        import os
        import time
        from django.core.cache import cache
        from alfred_ai.services import ollama_keeper
        self.addCleanup(cache.clear)
        cache.set("native:daily:brain-finetune:success", time.time() - 600, timeout=None)
        now = timezone.now().isoformat()
        for status, state, finished in (({"state": "ready", "at": now}, "active", True), ({"state": "failed", "at": now}, "failed", False),
                                        ({"state": "training", "at": now, "pid": os.getpid()}, "running", False),
                                        ({"state": "training", "at": now, "pid": 2147483647}, "failed", False)):
            with self.subTest(status=status), patch.object(ollama_keeper, "_training_status", return_value=status):
                row = next(row for row in self.client.get("/automations/").context["automations"]["rows"] if row["key"] == "brain-finetune")
                self.assertEqual((row["state"], row["last"] is not None), (state, finished))

    def test_mail_card_without_a_mailbox_explains_how_to_connect(self):
        page = self.home()
        self.assertEqual(page.context["mail"], [])
        self.assertContains(page, "No mailbox connected.")
        self.assertContains(page, 'href="/settings/#settingsMailbox"')

    def test_briefing_page_lists_every_line_and_reads_the_same_text(self):
        from datetime import timedelta
        from apps.loans.models import Loan
        today = timezone.localdate()
        Loan.objects.create(user=self.user, loan_type="personal", lender="Synthetic Brief Bank", principal="50000.00", interest_rate=10,
                            emi="4500.00", tenure_months=12, start_date=today - timedelta(days=363), currency="INR")
        page = self.client.get("/briefing/")
        self.assertEqual(page.status_code, 200)
        lines = page.context["briefing_lines"]
        self.assertTrue(any("Synthetic Brief Bank" in line["text"] for line in lines))
        for line in lines:
            self.assertContains(page, f'href="{line["url"]}"')
        self.assertIn("Synthetic Brief Bank", page.context["briefing"])
        self.assertContains(self.home(), 'href="/briefing/"')

    def test_ui2_003_empty_sections_say_so_instead_of_showing_zeros(self):
        page = self.home()
        for text in ("No savings goals yet.", "The chart appears after two complete months of transactions.", "No background job has run yet"):
            self.assertContains(page, text)

    def test_home_opens_when_the_private_vault_cannot_be_read_and_says_reminders_are_unknown(self):
        from apps.ml_engine.services.memory_key import MemoryStorageUnavailable

        with patch("apps.ml_engine.services.chat_reminders.listing_raw",
                   side_effect=MemoryStorageUnavailable("Private memory requires Windows user-bound key protection.")):
            response = self.home()
        self.assertIn("reminder:unreadable", [row["key"] for row in self.today(response)])
        self.assertContains(response, "Your chat reminders could not be read")


class ModulesAndNotificationsTests(TestCase):
    """Every module page names its module in a breadcrumb; the bell lists only the signed-in person's own items."""

    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-modules", password="synthetic-pass-123")
        self.client.force_login(self.user)

    def test_module_breadcrumb_names_group_and_page_and_the_command_centre_has_none(self):
        from alfred_ai.context_processors import module_for
        self.assertEqual(module_for("/loans/")["label"], "Loans and cards")
        self.assertEqual(module_for("/settings/diagnostics/")["label"], "App health")  # the longer prefix wins over /settings/
        self.assertIsNone(module_for("/"))
        page = self.client.get("/loans/")
        self.assertContains(page, 'class="module-bar" aria-label="Breadcrumb" data-module="loans"')
        self.assertContains(page, '<li aria-current="page">Loans and cards</li>', html=False)
        self.assertContains(page, 'data-module="loans"', count=2)  # body and breadcrumb
        self.assertNotContains(self.client.get("/"), 'class="module-bar"')

    def test_finance_pages_say_when_your_own_records_last_changed_and_other_pages_do_not(self):
        from apps.loans.models import Loan
        self.assertContains(self.client.get("/loans/"), "No records yet")
        other = get_user_model().objects.create_user("synthetic-other-fresh", password="synthetic-pass-123")
        Loan.objects.create(user=other, loan_type="personal", lender="Synthetic Other", principal="1000.00", interest_rate=10,
                            emi="100.00", tenure_months=12, start_date=timezone.localdate(), currency="INR")
        self.assertContains(self.client.get("/loans/"), "No records yet")  # someone else's loan changes nothing here
        loan = Loan.objects.create(user=self.user, loan_type="personal", lender="Synthetic Fresh", principal="1000.00",
                                   interest_rate=10, emi="100.00", tenure_months=12, start_date=timezone.localdate(), currency="INR")
        page = self.client.get("/loans/")
        self.assertContains(page, "Your records last changed")
        self.assertContains(page, f'datetime="{timezone.localtime(loan.updated_at).isoformat()}"')
        self.assertNotContains(self.client.get("/career/"), "data-freshness")

    def test_budgets_never_say_no_records_when_a_plan_exists_without_a_change_time(self):
        from apps.budgets.models import Budget
        self.assertContains(self.client.get("/budgets/"), "No records yet")
        Budget.objects.create(user=self.user, month="Dec 2026", base_budget=30000, inflation_adjusted=30000)
        response = self.client.get("/budgets/")
        self.assertNotContains(response, "No records yet")
        self.assertNotContains(response, "data-freshness")

    def test_notifications_list_attention_and_due_items_with_a_count_and_need_sign_in(self):
        from datetime import timedelta
        from apps.loans.models import Loan
        due = timezone.localdate() + timedelta(days=1)
        other = get_user_model().objects.create_user("synthetic-other", password="synthetic-pass-123")
        with patch("apps.ml_engine.services.task_bots.bills_due", return_value=[
                {"id": f"loan:1:{due.isoformat()}", "title": "EMI to Synthetic Bank", "detail": "Estimated", "url": "/loans/"}]):
            response = self.client.get("/api/notifications/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Due soon")
        self.assertContains(response, "EMI to Synthetic Bank")
        self.assertContains(response, "Tomorrow")
        self.assertEqual(int(response["X-Alfred-Count"]), len(response.context["attention"]) + 1)
        self.client.logout()
        self.assertEqual(self.client.get("/api/notifications/").status_code, 302)
        self.client.force_login(other)
        self.assertNotContains(self.client.get("/api/notifications/"), "EMI to Synthetic Bank")
        self.assertFalse(Loan.objects.exists())  # reading writes nothing

    def test_the_next_trip_is_your_own_and_not_a_cancelled_one(self):
        from datetime import timedelta
        from apps.mobility.models import TravelPlan
        other = get_user_model().objects.create_user("synthetic-traveller", password="synthetic-pass-123")
        start = timezone.localdate() + timedelta(days=9)
        TravelPlan.objects.create(user=self.user, title="Synthetic coast trip", destination="Synthetic Coast", start_date=start)
        TravelPlan.objects.create(user=self.user, title="Old trip", destination="Gone", start_date=start, status="cancelled")
        TravelPlan.objects.create(user=other, title="Not mine", destination="Elsewhere", start_date=timezone.localdate())
        page = self.client.get("/")
        trips = [(row["title"], row["group"]) for row in page.context["rows"] + page.context["more"] if row["key"].startswith("trip:")]
        self.assertEqual(trips, [("Trip: Synthetic Coast", "soon")])


class CommandCentreHudTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("synthetic-hud", password="synthetic-pass-123")

    def test_hud_reads_meters_and_own_activity_only_and_needs_sign_in(self):
        import time
        from django.core.cache import cache
        from apps.expenses.models import StatementUpload
        from alfred_ai.services import hud
        self.assertEqual(self.client.get("/api/home/hud/").status_code, 302)
        other = get_user_model().objects.create_user("synthetic-hud-other", password="synthetic-pass-123")
        StatementUpload.objects.create(user=other, file_name="other.pdf", parser_status="parsed")
        StatementUpload.objects.create(user=self.user, file_name="own.pdf", parser_status="needs_review")
        cache.set("native:daily:research-desk:success", time.time() - 120, 600)
        self.addCleanup(cache.delete, "native:daily:research-desk:success")
        self.client.force_login(self.user)
        with patch("alfred_ai.services.hud._engine", return_value=(False, None, [])):
            data = self.client.get("/api/home/hud/?activity=1").json()
        self.assertEqual((data["pc"]["engine"], data["pc"]["gpu_gb"]), (False, None))  # engine down: no GPU figure at all
        self.assertTrue(data["pc"]["disk"] is None or 0 <= data["pc"]["disk"] <= 100)
        texts = [row["text"] for row in data["activity"]]
        self.assertEqual(texts, ["Bank statement read, waiting for your check", "Research desk finished"])  # newest first, own files only
        self.assertNotIn("activity", self.client.get("/api/home/hud/").json())  # the log is read only when asked for
        self.assertEqual(hud.cpu_percent((100, 300, 100), (150, 400, 150)), 67)  # 150 ticks passed, 50 of them idle
        self.assertIsNone(hud.cpu_percent((1, 2, 3), (1, 2, 3)))  # no time passed: a dash, not 0%


class ChartFigureTests(TestCase):
    """The figures behind the charts are the server's: shares of the full total and changes between complete months."""

    def buckets(self, **months):
        from decimal import Decimal
        return {tuple(map(int, key[1:].split("_"))): {name: Decimal(str(value)) for name in ("income", "expense", "loan", "outflow")}
                for key, value in months.items()}

    def test_trends_leave_out_the_running_month_and_compare_neighbouring_months_only(self):
        from datetime import date
        from apps.expenses.services.financial_intelligence import month_trends
        trends = month_trends(self.buckets(m2026_10=100, m2026_11=150, m2026_12=5), date(2026, 12, 22))
        self.assertEqual(trends["labels"], ["Oct 2026", "Nov 2026"])
        self.assertEqual(trends["expense"], {"values": [100.0, 150.0], "change": {"percent": 50.0, "month": "Nov 2026", "against": "Oct 2026"}})
        self.assertIsNone(month_trends(self.buckets(m2026_8=100, m2026_11=150), date(2026, 12, 22))["expense"]["change"])  # a gap
        self.assertIsNone(month_trends(self.buckets(m2026_10=0, m2026_11=150), date(2026, 12, 22))["income"]["change"])  # nothing to compare with
        self.assertEqual(month_trends({}, date(2026, 12, 22))["income"], {"values": [], "change": None})
        self.assertEqual(month_trends(self.buckets(m2025_12=200, m2026_1=100), date(2026, 2, 1))["loan"]["change"]["percent"], -50.0)  # across a year

    def test_category_shares_are_of_every_debit_not_only_the_listed_ones(self):
        from decimal import Decimal
        from apps.expenses.services.financial_intelligence import _category_shares
        got = _category_shares([{"amount": 60.0}, {"amount": 20.0}], Decimal("100"))
        self.assertEqual(got, {"category_total": 100.0, "category_rest": 20.0, "category_shares": [60.0, 20.0], "category_rest_share": 20.0})
        self.assertEqual(_category_shares([], 0)["category_rest_share"], 0.0)

    def test_gain_percent_is_of_the_amount_invested_and_unknown_without_one(self):
        from decimal import Decimal
        from apps.investments.models import Investment
        from apps.investments.serializers import InvestmentSerializer
        read = lambda put, worth: InvestmentSerializer(Investment(invested_amount=Decimal(put), current_value=Decimal(worth))).data["gain_loss_percent"]
        self.assertEqual((read("8000", "6000"), read("0", "500")), (Decimal("-25.0"), None))


class HomeBriefTests(TestCase):
    """Home brief (owner 2026-12-22): reconciled money, honest engine and PC readings, a private activity log."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear(); self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_user("synthetic-brief", password="synthetic-pass-123", monthly_income=100000, monthly_income_basis="monthly")
        self.client.force_login(self.user)

    def records(self):
        from datetime import timedelta
        from apps.loans.models import Loan
        today = timezone.localdate()
        account = BankAccount.objects.create(user=self.user, account_number="SYNBRIEF1", account_type="savings", current_balance="150000.00", currency="INR")
        BankAccount.objects.create(user=self.user, account_number="SYNBRIEF2", account_type="credit", current_balance="-30000.00", currency="INR")
        Expense.objects.create(user=self.user, bank_account=account, amount="12000.50", category="Groceries", merchant="Synthetic Secret Shop",
                               transaction_date=today, direction="debit", currency="INR")
        Loan.objects.create(user=self.user, loan_type="personal", lender="Synthetic Secret Lender", principal="120000.00", interest_rate=10, emi="10000.00",
                            tenure_months=12, start_date=today - timedelta(days=50), currency="INR")

    def test_net_worth_is_what_you_own_minus_what_you_owe_row_by_row(self):
        from decimal import Decimal
        self.records()
        page = self.client.get("/")
        money = page.context["money"]
        total = lambda rows: sum(Decimal(str(row["amount"])) for row in rows)
        self.assertTrue(money["adds_up"])
        self.assertEqual(total(money["assets"]) - total(money["liabilities"]), Decimal(str(money["net_worth"])))
        self.assertEqual(page.context["net_worth"], money["net_worth"])  # the headline and the breakdown are one figure
        figures = {item["label"]: item for item in money["figures"]}
        self.assertEqual((figures["Income a month"]["amount"], figures["EMIs a month"]["amount"]), (100000.0, 10000.0))
        self.assertEqual({row["label"]: row["amount"] for row in money["liabilities"]}["Credit card liability"], 30000.0)
        self.assertEqual(figures["Money out"]["period"], f"{timezone.localdate():%B %Y}, so far")
        self.assertIsNone(money["chart"])  # one running month is no trend
        self.assertContains(page, "after two complete months")

    def test_running_loans_left_out_of_what_you_owe_are_named_not_shown_as_nothing_owed(self):
        """Owner screenshot 2026-12-22: "What you owe" said zero beside two loan EMIs."""
        from apps.loans.models import Loan
        today = timezone.localdate()
        base = dict(user=self.user, loan_type="personal", principal="120000.00", interest_rate=10, emi="10000.00", tenure_months=12, start_date=today, currency="INR")
        zero = Loan.objects.create(lender="Synthetic zero balance", remaining_balance="0.00", **base)
        Loan.objects.create(lender="Synthetic unconfirmed", auto_detected=True, verification_status="needs_review", **base)
        page = self.client.get("/")
        self.assertEqual(page.context["money"]["uncounted"], 2)
        owed = page.context["glance"][1]
        self.assertIsNone(owed["amount"])
        self.assertIn("2 running loans are not counted yet", owed["missing"])
        self.assertContains(page, "2 running loans are not counted in what you owe")
        zero.remaining_balance = "50000.00"; zero.save()
        page = self.client.get("/")
        owed = page.context["glance"][1]
        self.assertEqual((page.context["money"]["uncounted"], float(owed["amount"]), owed["note"]), (1, 50000.0, "1 running loan is not counted yet"))
        for loan in Loan.objects.all():
            loan.status, loan.is_active = "closed", False
            loan.save()
        self.assertNotContains(self.client.get("/"), "not counted")

    def test_figures_that_do_not_add_up_show_no_total(self):
        self.records()
        with patch("alfred_ai.services.home_money.adds_up", return_value=False), self.assertLogs("alfred_ai.services.home_money", "ERROR"):
            page = self.client.get("/")
        self.assertIsNone(page.context["net_worth"])
        self.assertContains(page, "These figures do not add up")
        self.assertNotContains(page, 'id="homeSheet"')
        from alfred_ai.services.home_money import adds_up
        sheet = {"assets": [{"amount": 10.1}, {"amount": 0.2}], "liabilities": [{"amount": 0.3}], "total_assets": 10.3, "total_liabilities": 0.3, "net_worth": 10.0}
        self.assertTrue(adds_up(sheet))
        for wrong in ({"net_worth": 10.01}, {"total_assets": 11.3, "net_worth": 11.0}, {"liabilities": []}):
            self.assertFalse(adds_up({**sheet, **wrong}), wrong)

    def test_a_failing_finance_service_shows_no_figures_and_home_still_opens(self):
        self.records()
        with patch("apps.expenses.services.financial_intelligence.build_financial_intelligence", side_effect=RuntimeError("synthetic")), \
                self.assertLogs("alfred_ai.services.home_money", "ERROR"):
            page = self.client.get("/")
        self.assertContains(page, "could not be read just now, so none are shown")
        self.assertNotContains(page, 'class="home-figures"')

    def test_old_records_are_called_old(self):
        from datetime import timedelta
        account = BankAccount.objects.create(user=self.user, account_number="SYNBRIEF3", account_type="savings", current_balance="5000.00", currency="INR")
        for back in (100, 135, 170):
            Expense.objects.create(user=self.user, bank_account=account, amount="1000.00", category="Rent", direction="debit", currency="INR",
                                   transaction_date=timezone.localdate() - timedelta(days=back))
        page = self.client.get("/")
        self.assertTrue(page.context["money"]["old"])
        self.assertContains(page, f"Your newest transactions are from {page.context['money']['month']}")
        self.assertNotIn("so far", {item["label"]: item for item in page.context["money"]["figures"]}["Money out"]["period"])
        self.assertGreater(len(page.context["money"]["chart"]["labels"]), 1)

    def test_notes_carry_their_reason_and_only_speak_of_known_figures(self):
        from alfred_ai.services.home_money import noticed
        base = {"metric_states": {key: {"status": "observed"} for key in ("liquid_runway_months", "liquid_cash", "loan_dti")}, "liquid_runway_months": 2.0,
                "liquid_cash": 20000.0, "essential_monthly_outflow": 10000.0, "loan_dti": 45.0, "recurring_emi_burden": 45000.0, "monthly_income": 100000.0}
        charts = {"trends": {"outflow": {"values": [100.0, 150.0], "change": {"percent": 50.0, "month": "Nov 2026", "against": "Oct 2026"}}},
                  "category_labels": ["Rent"], "category_shares": [60.0], "category_values": [60.0], "category_total": 100.0}
        found = noticed({"baseline": base, "charts": charts, "summary": {"history_review_required": 500}})
        self.assertEqual(len(found), 5)
        self.assertTrue(all(item["why"] and item["url"] and "₹" in item["why"] for item in found))
        self.assertIn("50% higher in Nov 2026 than in Oct 2026", found[2]["text"])
        base["metric_states"] = {}
        self.assertEqual(noticed({"baseline": base, "charts": {"category_labels": []}, "summary": {}}), [])

    def test_spending_advice_never_contradicts_the_habit_cards(self):
        from apps.expenses.services.financial_intelligence import _humanize_behavior_signature
        from apps.ml_engine.behavior.behavior_signature import behavior_signature
        from apps.ml_engine.behavior.insight_generator import insight_generator
        from apps.ml_engine.behavior.personalizer import personalizer
        cases = (([200000, 201000, 199000], "Very steady", "Small gap", [], "is steady from month to month"),
                 ([100000, 250000, 250000, 250000, 260000, 250000], "Mostly steady", "Large gap", [], "at least one was far from the rest"),
                 ([10000, 90000, 20000, 95000], "High swings", "Very large gap", ["Your spending changes a lot from month to month."], "Set a fixed monthly budget"))
        for months, change, gap, insights, strategy in cases:
            with self.subTest(change):
                signature = behavior_signature.generate_signature(months, [1])
                cards = _humanize_behavior_signature(signature)
                self.assertEqual((cards["volatility"]["label"], cards["spike_factor"]["label"]), (change, gap))
                self.assertEqual(insight_generator.generate_insights(signature, {}), insights)
                self.assertIn(strategy, personalizer.suggest_savings_strategy(signature))

    def test_a_low_cushion_and_an_unfinished_month_are_each_said_once(self):
        from datetime import timedelta
        account = BankAccount.objects.create(user=self.user, account_number="SYNBRIEF4", account_type="savings", current_balance="500.00", currency="INR")
        for back in (0, 35, 70):
            Expense.objects.create(user=self.user, bank_account=account, amount="1000.00", category="Rent", direction="debit", currency="INR",
                                   transaction_date=timezone.localdate() - timedelta(days=back))
        money = self.client.get("/").context["money"]
        out = next(item for item in money["figures"] if item["label"] == "Money out")
        self.assertIn("so far", out["period"])
        self.assertIsNone((out["trend"] or {}).get("change"))
        self.assertTrue(any("bank money covers" in item["text"] for item in money["noticed"]))
        self.assertNotIn("Emergency cushion", [item["label"] for item in money["figures"]])

    def test_a_dead_engine_and_unread_meters_are_unknown_never_zero_or_working(self):
        with patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner._request", side_effect=OSError("synthetic")), \
                patch("alfred_ai.services.gpu_meter.read", return_value={"use": None, "used_gb": None, "total_gb": None}):
            data = self.client.get("/api/home/hud/").json()
        self.assertEqual({key: data["pc"][key] for key in ("engine", "gpu_gb", "loaded", "gpu", "vram_used_gb")},
                         {"engine": False, "gpu_gb": None, "loaded": [], "gpu": None, "vram_used_gb": None})
        self.assertNotIn("activity", data); self.assertNotIn("chats", data)  # read only when asked for
        with patch("apps.ml_engine.services.hybrid_intelligence.OllamaReasoner._request", return_value={"models": [{"name": "synthetic:4b", "size_vram": 3 * 2**30}]}):
            pc = self.client.get("/api/home/hud/").json()["pc"]
        self.assertEqual((pc["engine"], pc["gpu_gb"], pc["loaded"]), (True, 3.0, ["synthetic:4b"]))

    def test_graphics_use_is_the_busiest_engine_of_a_card(self):
        from alfred_ai.services import gpu_meter
        name = "pid_{}_luid_0x00000000_0x00010e5e_phys_0_eng_{}_engtype_3D"
        self.assertEqual(gpu_meter.busiest([(name.format(1, 0), 30.0), (name.format(2, 0), 25.0), (name.format(1, 3), 40.0)]), ("luid_0x00000000_0x00010e5e_phys_0", 55))
        self.assertEqual(gpu_meter.busiest([]), (None, None))
        with patch.object(gpu_meter.sys, "platform", "linux"):
            self.assertEqual(gpu_meter.read(), {"use": None, "used_gb": None, "total_gb": None})

    def test_answer_speed_is_the_middle_of_real_calls_or_unknown(self):
        from django.conf import settings
        from alfred_ai.services import hud
        from apps.ml_engine.services import ai_speed
        with patch.object(ai_speed, "calls", return_value=[]):
            empty = hud.ai_health()
        self.assertEqual((empty["first_answer_s"], empty["words_speed"], empty["jobs_never"]), (None, None, empty["jobs"]))
        rows = [{"model": settings.ALFRED_MEMORY_OLLAMA_MODEL, "first_token_ms": ms} for ms in (500, 1500, 9000)] + [{"model": "another:1b", "first_token_ms": 1}]
        with patch.object(ai_speed, "calls", return_value=rows), patch.object(ai_speed, "speed", return_value=20.0):
            self.assertEqual((hud.ai_health()["first_answer_s"], hud.ai_health()["words_speed"]), (1.5, 20.0))

    def test_activity_names_no_amount_shop_or_lender_and_is_the_owners_own(self):
        import json
        from apps.reports.services import operational_logging_service
        self.records()
        operational_logging_service.log(user=self.user, module="travel", event_type="synthetic", severity="error", message="Synthetic Secret Failure")
        rows = self.client.get("/api/home/hud/?activity=1").json()["activity"]
        self.assertEqual({row["text"] for row in rows}, {"1 transaction added", "Loan added", "Something failed in travel"})
        self.assertNotRegex(json.dumps(rows, ensure_ascii=False), r"Secret|₹|12000|10000")
        self.client.force_login(get_user_model().objects.create_user("synthetic-brief-2", password="synthetic-pass-123"))
        self.assertEqual(self.client.get("/api/home/hud/?activity=1").json()["activity"], [])

    def test_a_missed_background_job_is_named_in_the_status_line_and_the_bell(self):
        import time
        from django.core.cache import cache
        from alfred_ai.views import AUTOMATIONS
        cache.set(f"native:daily:{AUTOMATIONS[0][0]}:success", time.time() - 30 * 86400, 3600)
        self.assertContains(self.client.get("/"), f"{AUTOMATIONS[0][1]} missed the last run, usually because the PC was off.")
        warning = [item for item in self.client.get("/api/notifications/").context["attention"] if item.get("area") == "System"]
        self.assertEqual([item["text"] for item in warning], ["1 background job missed the last run, usually because the PC was off."])

    def test_a_failed_job_is_named_and_training_that_only_started_is_not_called_finished(self):
        import os
        import time
        from django.core.cache import cache
        from alfred_ai.services import hud, ollama_keeper
        cache.set("native:daily:cloud-backup:problem", "failed", 3600)
        cache.set("native:daily:brain-finetune:success", time.time(), 3600)  # the daily job has started the trainer, no more than that
        with patch.object(ollama_keeper, "_training_status", return_value={"state": "training", "at": timezone.now().isoformat(), "pid": os.getpid()}):
            self.assertContains(self.client.get("/"), "Encrypted backup failed on the last run.")
            warning = [item["text"] for item in self.client.get("/api/notifications/").context["attention"] if item.get("area") == "System"]
            texts = [row["text"] for row in hud.activity(self.user)]
            self.assertEqual(hud.ai_health()["jobs_failed"], 1)
        self.assertEqual(warning, ["1 background job failed on the last run."])
        self.assertIn("Nightly training is running now", texts)
        self.assertNotIn("Nightly training finished", texts)
