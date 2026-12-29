"""APP2-012: money alerts by push on synthetic records. Each alert type fires on its case and stays quiet on normal data;
quiet hours hold pushes; a tap opens the question in the chat; no record changes."""
import os
from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from alfred_ai.services import web_push
from alfred_ai.services.public_http import PublicResponse
from apps.expenses.models import BankAccount, Expense
from apps.loans.models import Loan
from apps.ml_engine.services import money_alerts
from tests.test_web_push import decrypt, device


class MoneyAlertTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": self.enterContext(TemporaryDirectory(prefix="alfred-money-alerts-synthetic-"))}))
        self.sent = []
        self.enterContext(patch("alfred_ai.services.public_http.request", side_effect=lambda method, url, data=None, **_: (
            self.sent.append(data), PublicResponse(b"", "", 201))[1]))
        users = get_user_model().objects
        self.user, self.other = users.create_user("alerts-synthetic"), users.create_user("alerts-other")
        self.today = timezone.localdate()

    def spend(self, amount, days_ago=0, merchant="Synthetic Grocer", category="food", user=None, currency="INR"):
        return Expense.objects.create(user=user or self.user, amount=Decimal(amount), category=category, currency=currency, merchant=merchant,
                                      transaction_date=self.today - timedelta(days=days_ago), description="Synthetic spend")

    def kinds(self, user=None):
        return [alert["id"].split(":")[0] for alert in money_alerts.collect(user or self.user, self.today)]

    def test_each_alert_fires_on_its_case_and_stays_quiet_on_normal_data(self):
        for days in (95, 65, 35):
            self.spend("499.00", days, "Synthetic Stream", "entertainment")
        for days in (10, 20, 40):
            self.spend("500.00", days)
        self.spend("499.00", 0, "Synthetic Stream", "entertainment")
        self.spend("600.00")
        Loan.objects.create(user=self.user, lender="Synthetic Bank", principal=Decimal("100000"), interest_rate=9.5, emi=Decimal("40000.00"),
                            currency="INR", start_date=(self.today + timedelta(days=3)).replace(year=self.today.year - 1))
        BankAccount.objects.create(user=self.user, account_number="SYN-1", currency="INR", current_balance="150000.00")
        before = Expense.objects.count()
        self.assertEqual(self.kinds(), [])  # normal: steady subscription, usual grocery spend, enough cash
        self.spend("600.00")  # same account, day, amount and merchant, no bank reference
        self.spend("2000.00", merchant="Synthetic Grocer")
        self.spend("649.00", 0, "Synthetic Stream", "entertainment")
        BankAccount.objects.filter(user=self.user).update(current_balance="10000.00")
        alerts = {alert["id"].split(":")[0]: alert for alert in money_alerts.collect(self.user, self.today)}
        self.assertEqual(sorted(alerts), ["duplicate", "price", "shortfall", "unusual"])
        self.assertIn("2 x ₹600.00 at Synthetic Grocer", alerts["duplicate"]["body"])
        self.assertIn("₹2,000.00 at Synthetic Grocer", alerts["unusual"]["body"])
        self.assertIn("up from ₹499.00", alerts["price"]["body"])
        self.assertIn("₹40,000.00", alerts["shortfall"]["body"])
        self.assertIn("estimate", alerts["shortfall"]["title"])
        self.assertEqual(self.kinds(self.other), [])  # never another person's records
        self.assertEqual(Expense.objects.count(), before + 3)  # alerts change no record

    def test_unusual_spend_minimum_follows_each_currency(self):
        for days in (10, 20, 40):
            self.spend("10.00", days, "Synthetic Diner", currency="USD")
            self.spend("1.00", days, "Synthetic Kiosk", "shopping", currency="USD")
        self.spend("50.00", 0, "Synthetic Diner", currency="USD")  # five times usual, over the dollar minimum
        self.spend("5.00", 0, "Synthetic Kiosk", "shopping", currency="USD")  # five times usual, but under it
        alerts = money_alerts.unusual(self.user, self.today)
        self.assertEqual(len(alerts), 1)
        self.assertIn("Synthetic Diner", alerts[0]["body"])

    def test_an_estimated_loan_is_no_bill_and_no_shortfall(self):
        """Audit 2026-12-22: a loan ALFRED had only guessed raised EMI reminders and a shortfall alert."""
        from apps.ml_engine.services.task_bots import bills_due
        loan = Loan.objects.create(user=self.user, lender="Synthetic Bank", principal=Decimal("100000"), interest_rate=9.5, emi=Decimal("40000.00"),
                                   currency="INR", start_date=(self.today + timedelta(days=3)).replace(year=self.today.year - 1),
                                   verification_status="estimated")
        BankAccount.objects.create(user=self.user, account_number="SYN-1", currency="INR", current_balance="10000.00")
        self.assertEqual((bills_due(self.user, self.today), self.kinds()), ([], []))
        Loan.objects.filter(pk=loan.pk).update(verification_status="confirmed")
        self.assertEqual((len(bills_due(self.user, self.today)), self.kinds()), (1, ["shortfall"]))

    def test_unknown_cash_is_not_a_shortfall(self):
        Loan.objects.create(user=self.user, lender="Synthetic Bank", principal=Decimal("100000"), interest_rate=9.5, emi=Decimal("40000.00"),
                            currency="INR", start_date=(self.today + timedelta(days=3)).replace(year=self.today.year - 1))
        self.assertEqual(self.kinds(), [])

    def test_alerts_push_once_open_the_chat_and_quiet_hours_hold_every_push_but_security(self):
        key, phone = device()
        web_push.subscribe(self.user, phone, "Synthetic Pixel", phone=True)
        self.spend("600.00", 1)
        self.client.force_login(self.user)
        url = "/api/settings/web-push/"
        self.assertEqual(self.client.post(url, {"action": "alerts", "alerts": True, "sunday": False, "quiet": [5, 5]},
                                          content_type="application/json").status_code, 400)
        data = self.client.post(url, {"action": "alerts", "alerts": True, "sunday": False, "quiet": None}, content_type="application/json").json()
        self.assertEqual((data["alerts"], data["quiet"]), (True, None))
        self.spend("600.00", 1)  # now a duplicate pair: new since alerts were turned on
        self.assertEqual(web_push.push_due(), 1)
        self.assertEqual(web_push.push_due(), 0)  # once
        shown = decrypt(self.sent[-1], key, phone)
        ask = money_alerts.duplicates(self.user, self.today)[0]["ask"]
        self.assertEqual((shown["title"], shown["url"]), ("Possible duplicate charge", "/m/#ask=" + quote(ask)))
        hour = timezone.localtime().hour
        self.client.post(url, {"action": "alerts", "alerts": True, "sunday": False, "quiet": [hour, (hour + 1) % 24]}, content_type="application/json")
        self.assertEqual(web_push.send(self.user, "Synthetic briefing", "Synthetic step"), 0)  # held
        self.assertEqual(self.client.get(url).json()["held"], 1)
        self.assertEqual(web_push.send(self.user, "ALFRED security", "Synthetic sign-in", urgent=True), 1)
        self.assertEqual(web_push.push_due(), 0)  # still quiet
        self.client.post(url, {"action": "alerts", "alerts": True, "sunday": False, "quiet": [(hour + 2) % 24, (hour + 3) % 24]},
                         content_type="application/json")
        self.assertEqual(web_push.push_due(), 1)  # released when quiet hours end
        self.assertEqual(decrypt(self.sent[-1], key, phone)["title"], "Synthetic briefing")
        self.assertEqual(self.client.get(url).json()["held"], 0)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).json()["alerts"], False)  # another person's settings are their own

    def test_charges_already_there_when_alerts_are_turned_on_do_not_alert(self):
        web_push.subscribe(self.user, device()[1], "Computer")
        self.spend("600.00"); self.spend("600.00")
        web_push.set_alerts(self.user, True, False, None)
        self.assertEqual(web_push.push_due(), 0)

    def test_only_answer_me_sends_no_alert_and_switching_back_brings_no_old_one(self):
        web_push.subscribe(self.user, device()[1], "Computer")
        web_push.set_alerts(self.user, True, True, None)
        self.spend("600.00"); self.spend("600.00")
        now = timezone.localtime()
        sunday = (now + timedelta(days=(6 - now.weekday()) % 7)).replace(hour=18, minute=0)  # the summary's hour
        with patch("apps.ml_engine.services.preferences.known", return_value={"suggestions": "answers"}), patch.object(web_push.timezone, "localtime", return_value=sunday):
            self.assertEqual(web_push.push_due(), 0)
        with patch.object(web_push.timezone, "localtime", return_value=sunday + timedelta(hours=1)):
            self.assertEqual(web_push.push_due(), 0)

    def test_sunday_summary_once_at_the_briefing_hour_and_a_computer_opens_ask_alfred(self):
        key, laptop = device()
        web_push.subscribe(self.user, laptop, "Computer")
        now = timezone.localtime()
        sunday = (now + timedelta(days=(6 - now.weekday()) % 7)).replace(hour=18, minute=0)
        self.today = sunday.date()
        self.spend("1200.50", 1)
        web_push.set_alerts(self.user, False, True, None)
        with patch.object(web_push.timezone, "localtime", return_value=sunday - timedelta(hours=1)):
            self.assertEqual(web_push.push_due(), 0)  # 17:00: not yet
        with patch.object(web_push.timezone, "localtime", return_value=sunday):
            self.assertEqual(web_push.push_due(), 1)
            self.assertEqual(web_push.push_due(), 0)
        shown = decrypt(self.sent[-1], key, laptop)
        self.assertEqual(shown["title"], "Your week in money")
        self.assertIn("Spent ₹1,200.50 in the last 7 days", shown["body"])
        self.assertTrue(shown["url"].startswith("/ai/insights/?scope=finance#ask=How%20did%20my%20spending"))
