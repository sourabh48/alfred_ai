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

    def test_home_shows_the_briefing_and_reads_it_aloud(self):
        self.client.force_login(self.owner)
        with patch("django.utils.timezone.localdate", return_value=TODAY):
            response = self.client.get("/")
        self.assertContains(response, 'id="homeBriefing"')
        self.assertContains(response, "Due this week:")
        self.assertIn("Due this week: EMI", response.context["briefing"])
