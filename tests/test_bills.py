"""ALFRED 3.0 bills. Synthetic billers, numbers and addresses only."""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import briefing
from apps.expenses.models import BankAccount, Expense
from apps.loans.models import CreditCardStatement, Loan
from apps.ml_engine.services import bills, everyday, instant_answers, money_alerts, task_bots
from apps.ml_engine.services.chat_reminders import ReminderError
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/bills/"
TODAY = date(2027, 1, 20)


def bill(**fields):
    return {"name": "Synthetic Power", "kind": "electricity", "amount": "1840.50", "currency": "INR", "due_on": "2027-01-31", "repeat": "1", "late_fee": "25", "upi": "", "reference": "", "note": "", **fields}


class BillsTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-bills-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-bill-owner"), users.create_user("synthetic-bill-other")
        self.client.force_login(self.owner)

    def send(self, action, fields, revision=None):
        revision = self.client.get(URL).json()["revision"] if revision is None else revision
        return self.client.post(URL, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")

    def row(self):
        return self.client.get(URL).json()["bills"][0]

    def test_a_month_end_bill_goes_to_february_and_back_and_a_payment_can_be_undone(self):
        identity = self.send("save_bill", bill()).json()["bills"][0]["id"]
        for on, due in (("2027-01-30", "2027-02-28"), ("2027-02-27", "2027-03-31")):
            answer = self.send("pay_bill", {"id": identity, "amount": "1840.50", "on": on})
            self.assertEqual((answer.status_code, answer.json()["bills"][0]["due_on"], answer.json()["bills"][0]["amount"]), (200, due, ""))  # the next amount is unknown, not zero
        undone = self.send("unpay_bill", {"id": identity}).json()["bills"][0]
        self.assertEqual((undone["due_on"], len(undone["paid"])), ("2027-02-28", 1))
        self.assertEqual(Expense.objects.count(), 0)  # paying a bill here never writes a spend

    def test_a_bill_with_payments_keeps_its_currency(self):
        identity = self.send("save_bill", bill()).json()["bills"][0]["id"]
        self.assertEqual(self.send("save_bill", {"id": identity, **bill(currency="USD")}).status_code, 200)  # nothing paid yet
        self.send("pay_bill", {"id": identity, "amount": "20", "on": "2027-01-30"})
        refused = self.send("save_bill", {"id": identity, **bill(currency="INR")})
        self.assertEqual((refused.status_code, self.row()["currency"]), (400, "USD"))
        self.assertIn("another currency", refused.json()["detail"])

    def test_a_bill_the_cash_does_not_cover_raises_the_shortfall_alert(self):
        """Critic C-26: only EMIs were counted."""
        today = timezone.localdate()
        BankAccount.objects.create(user=self.owner, account_number="SYN-B9", currency="INR", current_balance="1000")
        self.send("save_bill", bill(due_on=(today + timedelta(days=3)).isoformat()))
        self.send("save_bill", bill(name="Synthetic Water", amount="", due_on=(today + timedelta(days=4)).isoformat()))
        alert, = money_alerts.shortfall(self.owner, today)
        for text in ("Synthetic Power ₹1,840.50", "No amount is entered for the Synthetic Water bill", "₹1,000.00", "not a forecast"):
            self.assertIn(text, alert["body"])
        self.assertEqual(money_alerts.shortfall(self.other, today), [])
        card = BankAccount.objects.create(user=self.owner, account_number="SYN-C9", bank_name="Synthetic Bank", currency="INR", account_type="credit", current_balance="-7000")
        CreditCardStatement.objects.create(user=self.owner, card=card, statement_date=today - timedelta(days=15), due_date=today + timedelta(days=2), statement_balance="7000", minimum_due="350", amount_paid="1000")
        self.send("save_bill", bill(name="Synthetic Bank card", amount="6000", due_on=(today + timedelta(days=2)).isoformat()))  # the same money again
        body = money_alerts.shortfall(self.owner, today)[0]["body"]
        self.assertIn("Card payments: Synthetic Bank card ₹6,000.00 due", body)
        self.assertIn("Together that is ₹7,840.50.", body)
        from apps.ml_engine.services.affordability import facts
        self.assertEqual((facts(self.owner, today)["owed"], facts(self.owner, today)["bills"]["total"]), (7000, Decimal("1840.50")))  # card debt once, never the statement too
        card.delete()
        self.send("remove_bill", {"id": next(row["id"] for row in self.client.get(URL).json()["bills"] if row["name"] == "Synthetic Bank card")})
        BankAccount.objects.update(current_balance="5000")
        self.assertEqual(money_alerts.shortfall(self.owner, today), [])

    def test_another_banks_card_bill_is_counted_and_a_counted_card_is_not_counted_twice(self):
        """Any name with "card", "loan", "emi" or "rent" in it was left out: 90,000 due on 50,000 of cash raised no alert."""
        from apps.ml_engine.services.affordability import facts
        today = timezone.localdate()
        BankAccount.objects.create(user=self.owner, account_number="SYN-B8", currency="INR", current_balance="50000")
        first = BankAccount.objects.create(user=self.owner, account_number="SYN-C8", bank_name="First Bank", currency="INR", account_type="credit", current_balance="-7000")
        CreditCardStatement.objects.create(user=self.owner, card=first, statement_date=today - timedelta(days=15), due_date=today + timedelta(days=2), statement_balance="7000", minimum_due="350")
        due = (today + timedelta(days=3)).isoformat()
        self.send("save_bill", bill(name="Second Bank credit card", kind="other", amount="90000", due_on=due))
        for name in ("First Bank credit card", "Credit card"):  # the card already counted, by its bank or as the only one there is
            self.send("save_bill", bill(name=name, kind="other", amount="7000", due_on=due))
        alert, = money_alerts.shortfall(self.owner, today)
        self.assertIn("Together that is ₹97,000.00.", alert["body"])
        found = facts(self.owner, today)
        self.assertEqual((found["owed"], found["bills"]["total"]), (7000, 90000))
        self.assertIn("Second Bank credit card bill is counted", " ".join(found["notes"]))
        BankAccount.objects.create(user=self.owner, account_number="SYN-C7", bank_name="Third Bank", currency="INR", account_type="credit", current_balance="-100")
        self.assertEqual(facts(self.owner, today)["bills"]["total"], 97000)  # "Credit card" may now be either one
        self.owner.rent_or_emi = "20000"; self.owner.save()
        Loan.objects.create(user=self.owner, lender="First Bank", loan_type="personal", principal="100000", remaining_balance="90000", interest_rate=12, emi="5000", start_date=today - timedelta(days=100))
        for name, counted in (("House rent", 0), ("Furniture rent", 700), ("Loan EMI", 0), ("Personal loan", 0), ("Car loan EMI", 700)):
            with self.subTest(name=name):
                self.assertEqual(self.only(bill(name=name, kind="other", amount="700", due_on=due), today), counted)

    def only(self, fields, today):
        from apps.ml_engine.services.affordability import facts
        for row in self.client.get(URL).json()["bills"]:
            self.send("remove_bill", {"id": row["id"]})
        self.send("save_bill", fields)
        return facts(self.owner, today)["bills"]["total"]

    def test_a_monthly_bill_paid_under_the_companys_name_is_in_the_costs_already(self):
        """An "Electricity" bill paid to BESCOM came off twice in "in 12 months" answers."""
        from apps.ml_engine.services.affordability import facts
        today = timezone.localdate()
        month, due = today.replace(day=1), today + timedelta(days=9)
        def pay(amount, months=(1, 2), day=None, merchant="BESCOM", category="utilities"):
            Expense.objects.filter(user=self.owner).delete()
            start = month
            for back in range(1, max(months) + 1):
                start = (start - timedelta(days=1)).replace(day=1)
                if back in months:
                    Expense.objects.create(user=self.owner, amount=amount, currency="INR", direction="debit", merchant=merchant, category=category, description="Synthetic",
                                           transaction_date=start.replace(day=min(day or due.day, 28)))
        monthly = bill(name="Electricity", amount="1800", due_on=due.isoformat())
        def total(**payment):
            pay(**payment)
            return self.only(monthly, today)
        self.assertEqual(total(amount="1650"), 0)
        self.assertIn("BESCOM", " ".join(facts(self.owner, today, 12)["notes"]))
        self.assertEqual(facts(self.owner, today, 12)["bills"]["total"], 0)
        self.assertEqual(total(amount="1650", months=(1,), merchant="City Power Supply"), 0)  # its own kind in the words: one is enough
        far = (due.day + 14) % 28 + 1
        for weak in ({"amount": "6000"}, {"amount": "1650", "months": (1,)}, {"amount": "1650", "day": far}, {"amount": "1650", "category": "food"}, {"amount": "1650", "merchant": "City Water Board"}):
            with self.subTest(weak=weak):
                self.assertEqual(total(**weak), 1800)

    def test_a_shortfall_is_told_once_until_it_is_clearly_worse_or_new(self):
        """Paying one small bill sent the same alert again."""
        today = timezone.localdate()
        BankAccount.objects.create(user=self.owner, account_number="SYN-B7", currency="INR", current_balance="10000")
        due = (today + timedelta(days=3)).isoformat()
        self.send("save_bill", bill(name="Synthetic School", kind="other", amount="66000", due_on=due, repeat="0"))
        self.send("save_bill", bill(name="Synthetic Phone", kind="mobile", amount="300", due_on=due, repeat="0"))
        told = [alert["id"] for alert in money_alerts.shortfall(self.owner, today)]
        fresh = lambda day=today: money_alerts.unseen(money_alerts.shortfall(self.owner, day), told, day)
        self.assertEqual(fresh(), [])
        phone = next(row["id"] for row in self.client.get(URL).json()["bills"] if row["name"] == "Synthetic Phone")
        self.send("pay_bill", {"id": phone, "amount": "300", "on": today.isoformat()})
        self.assertEqual(fresh(), [])
        self.assertEqual(fresh(today + timedelta(days=4)), [])  # nor once it is overdue: the same shortfall
        self.send("save_bill", bill(name="Synthetic Fees", kind="other", amount="1000", due_on=due, repeat="0"))
        self.assertEqual(fresh(), [])
        self.send("save_bill", bill(name="Synthetic Tax", kind="other", amount="40000", due_on=due, repeat="0"))
        self.assertEqual(len(fresh()), 1)
        self.assertEqual(len(fresh(today + timedelta(days=4))), 1)  # worse, and now overdue
        self.assertEqual(len(money_alerts.unseen(money_alerts.shortfall(self.owner, today), ["shortfall:12:2027-01-02,bill:ab:2027-01-02"], today)), 1)  # an id from an older version

    def test_a_bill_that_does_not_repeat_closes_once(self):
        identity = self.send("save_bill", bill(repeat="0")).json()["bills"][0]["id"]
        self.assertFalse(self.send("pay_bill", {"id": identity, "amount": "10", "on": "2027-01-21"}).json()["bills"][0]["open"])
        self.assertEqual(self.send("pay_bill", {"id": identity, "amount": "10", "on": "2027-01-21"}).status_code, 400)
        self.assertEqual(bills.due_items(self.owner, TODAY, 30), [])

    def test_bad_fields_old_pages_and_other_people_change_nothing(self):
        identity = self.send("save_bill", bill()).json()["bills"][0]["id"]
        self.assertEqual(self.send("save_bill", bill(), revision=0).status_code, 409)
        for action, fields in (("save_bill", bill(name="")), ("save_bill", bill(amount="-1")), ("save_bill", bill(due_on="")), ("save_bill", bill(repeat="5")), ("save_bill", bill(kind="rent")),
                               ("save_bill", bill(currency="ZZZ")), ("save_bill", bill(upi="not an id")), ("save_bill", {**bill(), "paid": []}), ("pay_bill", {"id": identity, "amount": "", "on": "2027-01-20"}),
                               ("pay_bill", {"id": identity}), ("unpay_bill", {"id": identity}), ("remove_bill", {}), ("drop_bill", {"id": identity}), ("save_bill", [])):
            with self.subTest(action=action, fields=fields):
                self.assertEqual(self.send(action, fields).status_code, 400)
        self.assertEqual(len(self.client.get(URL).json()["bills"]), 1)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["bills"], [])
        self.assertEqual(self.send("remove_bill", {"id": identity}).status_code, 400)
        self.assertEqual(self.client.get(f"{URL}{identity}/code/").status_code, 400)
        self.client.logout()
        for url in (URL, f"{URL}{identity}/code/"):
            self.assertIn(self.client.get(url).status_code, (401, 403))

    def test_totals_keep_currencies_apart_and_name_unknown_amounts(self):
        today = timezone.localdate()
        soon, far = (today + timedelta(days=5)).isoformat(), (today + timedelta(days=60)).isoformat()
        for fields in (bill(due_on=soon, amount="0.10"), bill(due_on=soon, amount="0.20"), bill(due_on=soon, amount="12", currency="USD"), bill(due_on=soon, amount=""), bill(due_on=far, amount="999")):
            self.send("save_bill", fields)
        page = self.client.get(URL).json()
        self.assertEqual((page["unknown"], len(page["totals"])), (1, 2))
        self.assertIn("0.30", page["totals"][0])

    def test_the_upi_code_needs_an_amount_in_rupees_and_a_checked_address(self):
        identity = self.send("save_bill", bill(upi="synthetic.power@examplebank", name='Synthetic "><b>Power')).json()["bills"][0]["id"]
        link = self.row()["upi_link"]
        self.assertTrue(link.startswith("upi://pay?pa=synthetic.power@examplebank&pn=Synthetic%20%22%3E%3Cb"), link)
        self.assertIn("&am=1840.50&cu=INR", link)
        svg = self.client.get(f"{URL}{identity}/code/").json()["svg"]
        self.assertIn("<svg", svg)
        self.assertNotIn("<b>", svg)
        for changed in (bill(upi="synthetic.power@examplebank", amount=""), bill(upi="synthetic.power@examplebank", currency="USD"), bill()):
            self.send("save_bill", {**changed, "id": identity})
            self.assertEqual((self.row()["upi_link"], self.client.get(f"{URL}{identity}/code/").status_code), ("", 400))

    def test_a_matching_bank_entry_is_only_a_question(self):
        self.send("save_bill", bill(due_on=TODAY.isoformat()))
        spend = dict(user=self.owner, direction="debit", currency="INR", transaction_date=TODAY - timedelta(days=2), merchant="Synthetic Power Ltd")
        Expense.objects.create(**spend, amount="1840.51")
        self.assertIsNone(bills.page(self.owner, TODAY)["bills"][0]["seen_paid"])
        Expense.objects.create(**spend, amount="1840.50")
        row = bills.page(self.owner, TODAY)["bills"][0]
        self.assertEqual((row["seen_paid"], row["paid"]), ({"on": "2027-01-18", "to": "Synthetic Power Ltd"}, []))

    def test_due_bills_join_the_emis_but_not_the_shortfall_sum_and_a_locked_vault_hides_no_emi(self):
        Loan.objects.create(user=self.owner, lender="Synthetic Bank", loan_type="personal", principal="100000", remaining_balance="50000", emi="5000", interest_rate=10, tenure_months=24,
                            start_date=date(2026, 1, 25), verification_status="confirmed")
        self.send("save_bill", bill(due_on="2027-01-22"))
        self.send("save_bill", bill(name="Synthetic Water", kind="water", due_on="2027-01-10", amount=""))
        self.send("save_bill", bill(name="Synthetic Later", due_on="2027-03-10"))
        kinds = [item["id"].split(":")[0] for item in task_bots.bills_due(self.owner, TODAY)]
        self.assertEqual(kinds, ["loan", "bill", "bill"])
        titles = [item["title"] for item in bills.due_items(self.owner, TODAY)]
        self.assertEqual(titles[0], "Synthetic Water: amount not entered, was due 10 Jan")
        self.assertIn("late fee", bills.due_items(self.owner, TODAY)[1]["detail"])
        money_alerts.shortfall(self.owner, TODAY)  # reads instalments only: a bill's id is no loan number
        emis = task_bots.emis_due(self.owner, TODAY)
        with patch.object(bills, "load", side_effect=RuntimeError("synthetic lock")), self.assertLogs(task_bots.logger, "WARNING"):
            self.assertEqual(task_bots.bills_due(self.owner, TODAY), emis)

    def test_what_is_due_answers_with_saved_bills_and_says_so_when_there_are_none(self):
        self.assertIn("no saved bill [bills] is due", instant_answers._bills(self.owner, TODAY, "bills_due")["answer"])
        self.send("save_bill", bill(due_on="2027-01-22"))
        answer = instant_answers._bills(self.owner, TODAY, "bills_due")
        self.assertIn("Synthetic Power", answer["answer"])
        self.assertEqual([source["ref"] for source in answer["sources"]], ["bills"])
        self.assertIn("No EMI is due", instant_answers._bills(self.owner, TODAY, "next_emi")["answer"])

    def test_a_card_statement_is_due_until_it_is_paid_and_only_the_latest_counts(self):
        card = BankAccount.objects.create(user=self.owner, account_number="5550002222", bank_name="Synthetic Bank", account_type="Credit Card", currency="INR")
        make = lambda statement, due, **fields: CreditCardStatement.objects.create(user=self.owner, card=card, statement_date=statement, due_date=due, **{"statement_balance": "9000", "minimum_due": "450", **fields})
        make(date(2026, 12, 5), date(2026, 12, 25))
        self.assertEqual(len(task_bots.cards_due(self.owner, TODAY)), 1)  # nothing newer: still open and late
        now = make(date(2027, 1, 5), date(2027, 1, 22))
        item, = task_bots.cards_due(self.owner, TODAY)
        self.assertEqual((item["id"], item["title"]), (f"card:{now.pk}:2027-01-22", "Synthetic Bank card: ₹9,000.00, due 22 Jan"))
        self.assertIn("At least ₹450.00", item["detail"])
        self.assertIn("Synthetic Bank card", instant_answers._bills(self.owner, TODAY, "bills_due")["answer"])
        self.assertIn("Synthetic Bank card", " ".join(line["text"] for line in briefing.build(self.owner, TODAY)))
        self.assertEqual(task_bots.cards_due(self.other, TODAY), [])
        CreditCardStatement.objects.filter(pk=now.pk).update(amount_paid="500")
        self.assertIn("₹8,500.00", task_bots.cards_due(self.owner, TODAY)[0]["title"])
        CreditCardStatement.objects.filter(pk=now.pk).update(amount_paid="9000")
        self.assertEqual(task_bots.cards_due(self.owner, TODAY), [])
        self.assertEqual(money_alerts.shortfall(self.owner, TODAY), [])

    def test_everyday_sentences_add_ask_and_tick_off_only_saved_bills(self):
        say = lambda text: everyday.do(self.owner, text)
        due = timezone.localdate() + timedelta(days=9)
        self.assertIsNone(bills.run(self.owner, "paid the electricity bill", TODAY))  # no saved bill: the spend card answers as before
        self.assertIn("Saved. Electricity: ₹1,840", say(f"Alfred, add my electricity bill of 1,840 due {due:%d %B}"))
        self.assertEqual(self.row()["due_on"], due.isoformat())
        self.assertIn("₹1,840", say("when is my electricity bill due?"))
        self.assertIn("Marked as paid", say("paid the electricity bill"))
        self.assertIsNone(bills.run(self.owner, "paid the electricity bill", TODAY))
        self.send("save_bill", bill(name="Synthetic Power Home")); self.send("save_bill", bill(name="Synthetic Power Shop"))
        self.assertIn("Which one?", say("I just paid my synthetic power bill"))
        self.assertEqual(sum(len(row["paid"]) for row in self.client.get(URL).json()["bills"]), 1)

    def test_next_months_bill_said_in_chat_updates_the_saved_one_only_when_the_person_says_so(self):
        identity = self.send("save_bill", bill(upi="synthetic@examplebank")).json()["bills"][0]["id"]
        self.send("pay_bill", {"id": identity, "amount": "1840.50", "on": "2027-01-20"})
        before = bills.load(self.owner)["bills"]
        say = lambda text: bills.run(self.owner, text, TODAY)
        answer = say("add my electricity bill of 1,910 due 28 February")
        self.assertIn("Nothing was saved", answer)
        self.assertIn("Synthetic Power", answer)
        self.assertEqual(bills.load(self.owner)["bills"], before)
        self.assertIn("Synthetic Power: ₹1,910", say("update my electricity bill to 1,910 due 27 February"))
        row, = self.client.get(URL).json()["bills"]
        self.assertEqual((row["id"], row["amount"], row["due_on"], row["repeat"], row["upi"], len(row["paid"])), (identity, "1910.00", "2027-02-27", "1", "synthetic@examplebank", 1))
        self.assertIn("Saved.", say("add another electricity bill of 500 due 5 February"))
        self.assertEqual(len(bills.load(self.owner)["bills"]), 2)
        self.assertIn("Which one?", say("update my electricity bill to 1 due 5 February"))
        self.assertIn("no saved water bill", say("update my water bill to 300 due 5 February"))
        self.send("save_bill", bill(name="Synthetic Fibre", kind="broadband", currency="USD", amount="20"))
        self.assertIn("not in rupees", say("update my synthetic fibre bill to 900 due 5 February"))
        self.assertIn("Saved.", bills.run(self.other, "add my electricity bill of 300 due 5 February", TODAY))  # the other person's list is their own

    def test_changing_how_often_a_bill_comes_never_hides_or_repeats_a_payment(self):
        last = self.send("save_bill", bill(name="Synthetic last")).json()["bills"][0]["id"]
        self.send("pay_bill", {"id": last, "amount": "1840.50", "on": "2027-01-20"})
        self.send("save_bill", {"id": last, **bill(name="Synthetic last", due_on="2027-02-28", amount="900", repeat="0")})  # one more, then it ends
        self.assertTrue(self.row()["open"])
        self.send("pay_bill", {"id": last, "amount": "900", "on": "2027-02-20"})
        self.assertFalse(self.row()["open"])
        self.send("save_bill", {"id": last, **bill(name="Synthetic last", due_on="2027-02-28", amount="900", repeat="1")})  # it does come again
        self.assertEqual((self.row()["open"], self.row()["due_on"], self.row()["amount"]), (True, "2027-03-31", ""))  # a bill of the 31st

    def test_an_undone_payment_brings_back_its_own_day_of_the_month(self):
        identity = self.send("save_bill", bill()).json()["bills"][0]["id"]
        pay = lambda: self.send("pay_bill", {"id": identity, "amount": "5", "on": "2027-01-20"})
        pay()
        self.send("save_bill", {"id": identity, **bill(due_on="2027-03-02")})
        self.send("unpay_bill", {"id": identity})
        self.assertEqual(pay().json()["bills"][0]["due_on"], "2027-02-28")

    def test_a_bill_said_after_its_day_is_late_and_not_a_year_away(self):
        for when, due in (("5 january", "05 Jan 2027"), ("5 march", "05 Mar 2027"), ("5 january 2028", "05 Jan 2028"), ("on friday", "22 Jan 2027"), ("31 march", "31 Mar 2027")):
            with self.subTest(when=when):
                self.assertIn(f"due {due}", bills.run(self.owner, f"add another water bill of 500 due {when}", TODAY))

    def test_names_in_indian_scripts_are_told_apart(self):
        for name in ("तेल", "तिल"):
            self.send("save_bill", bill(name=name, kind="other"))
        self.assertIn("Marked as paid: तेल", bills.run(self.owner, "paid the तेल bill", TODAY))

    def test_a_file_is_read_and_not_kept_and_a_wrong_one_is_refused(self):
        text = b"BESCOM electricity bill\nConsumer No: 1234567890\nBill amount Rs. 1,840.00\nDue date: 05/02/2027\n"
        with patch("django.utils.timezone.localdate", return_value=TODAY):
            answer = self.client.post(f"{URL}read/", {"file": SimpleUploadedFile("synthetic-bill.txt", text)})
        self.assertEqual((answer.status_code, answer.json()["fields"]["amount"], answer.json()["fields"]["due_on"]), (200, "1840.00", "2027-02-05"), answer.content)
        self.assertEqual(self.client.get(URL).json()["bills"], [])
        for payload in ({"file": SimpleUploadedFile("synthetic.exe", b"MZ")}, {"text": "  "}, {}):
            self.assertEqual(self.client.post(f"{URL}read/", payload).status_code, 400)
        self.client.logout()
        self.assertIn(self.client.post(f"{URL}read/", {"text": "x"}).status_code, (401, 403))

    def test_a_file_the_reader_gives_up_on_is_said_plainly(self):
        from alfred_ai.services.upload_limits import UploadTimeout
        for problem, words in ((RuntimeError("synthetic"), "Type the bill in instead"), (UploadTimeout(), "takes longer to read")):
            with self.subTest(problem=problem), patch("apps.ml_engine.api.household.extract_document_text", side_effect=problem):
                answer = self.client.post(f"{URL}read/", {"file": SimpleUploadedFile("synthetic-bill.pdf", b"%PDF-1.4 broken")})
                self.assertEqual(answer.status_code, 400)
                self.assertIn(words, answer.json()["detail"])


class ReadBillTests(SimpleTestCase):
    def read(self, text):
        found = bills.read(text, TODAY)
        return found["fields"], found["missing"]

    def test_common_layouts(self):
        for text, name, kind, amount, due, fee in (
                ("Tata Power\nUnits consumed 212 kWh\nTotal amount payable: ₹ 2,345.67\nDue Date : 02-Feb-2027\nAmount payable after due date ₹2,395.67", "Tata Power", "electricity", "2345.67", "2027-02-02", "50.00"),
                ("Dear customer, your Airtel broadband bill of Rs 942.82 is due on 28 Jan 2027. Total due Rs 942.82", "Airtel", "broadband", "942.82", "2027-01-28", ""),
                ("Synthetic Jal Nigam water charges\nPay by 1st February 2027\nNet payable Rs. 310\nLate fee Rs. 15", "Water bill", "water", "310.00", "2027-02-01", "15.00")):
            with self.subTest(name=name):
                fields, missing = self.read(text)
                self.assertEqual((fields["name"], fields["kind"], fields["amount"], fields["due_on"], fields["late_fee"], missing), (name, kind, amount, due, fee, []))

    def test_an_unclear_or_contradicting_bill_leaves_the_field_empty(self):
        for text, missing in (("Electricity bill. Amount due Rs 500. Amount due Rs 700. Due date 31/01/2027", ["amount"]), ("Electricity bill amount Rs 500. Due date 31/01/2027 or due date 05/02/2027", ["due date"]),
                              ("Electricity bill amount Rs 500. Due date 31/01/2017", ["due date"]), ("Hello there", ["biller", "amount", "due date"])):
            with self.subTest(text=text):
                self.assertEqual(self.read(text)[1], missing)

    def test_zero_fees_credits_and_other_currencies(self):
        due = " Due date 31/01/2027"
        for text, amount, currency, fee in (
                ("Amount payable Rs 1,840.50 Late fee Rs 0.00", "1840.50", "INR", ""), ("Amount payable Rs 500 Amount payable after due date Rs 0.00", "500.00", "INR", ""),
                ("Amount payable: -250.00", "", "INR", ""), ("Amount payable Rs 250.00 CR", "", "INR", ""), ("Amount payable Rs. -250.00", "", "INR", ""),
                ("Total due: $45.00", "45.00", "USD", ""), ("Total due USD 45.00", "45.00", "USD", ""), ("Amount payable: 45.00 EUR Late fee 5.00 EUR", "45.00", "EUR", "5.00"),
                ("Total due AED 45.00", "", "INR", ""), ("Total due A$45.00", "", "INR", ""), ("Total due $45.00 (about Rs 3,800.00)", "", "INR", ""),
                ("Amount payable Rs 99,99,99,99,99,99,999.00", "", "INR", "")):
            with self.subTest(text=text):
                fields = self.read(text + due)[0]
                self.assertEqual((fields["amount"], fields["currency"], fields["late_fee"], fields["due_on"]), (amount, currency, fee, "2027-01-31"))

    def test_the_amount_after_a_printed_date_is_the_late_one(self):
        fields, missing = self.read("Electricity bill. Amount due before 31/01/2027 Rs 700.00. Amount payable after 31/01/2027 Rs 725.00")
        self.assertEqual((fields["amount"], fields["late_fee"], fields["due_on"], missing), ("700.00", "25.00", "2027-01-31", []))

    def test_a_payment_address_in_a_message_is_never_copied_and_a_threat_is_flagged(self):
        found = bills.read("Dear customer your electricity power will be disconnected tonight at 9.30 pm because your last bill was not updated. Pay Rs 500 immediately to synthetic@examplebank or call 9000000000 and share the OTP", TODAY)
        self.assertEqual(found["fields"]["upi"], "")
        self.assertTrue(found["warning"])

    def test_nothing_to_read_is_said(self):
        with self.assertRaises(ReminderError):
            bills.read("", TODAY)
