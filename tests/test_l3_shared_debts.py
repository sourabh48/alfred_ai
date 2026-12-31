"""L3-FIN: every debt together, and one monthly amount between debts and goals. Synthetic people and figures; the sums are worked out by hand."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase
from django.utils import timezone

from apps.budgets.models import SavingsGoal
from apps.expenses.models import BankAccount, Expense
from apps.loans.models import CreditCardStatement
from apps.loans.services.debt_strategies import _avalanche, _simulate
from apps.ml_engine.services import debt_decisions, decisions
from tests.test_decisions import DecisionFixtures, pick

FREE = {"loan_type": "home", "rate_type": "floating"}  # no charge for paying early, by the RBI rule


class ChargeTests(SimpleTestCase):
    loan = {"name": "A", "balance": Decimal("1000"), "rate": Decimal("12"), "emi": Decimal("500")}

    def test_a_charge_and_a_lock_in_are_taken_into_the_months(self):
        run = lambda **more: _simulate([{**self.loan, **more}], date(2027, 1, 1), budget=Decimal("1000"), order=_avalanche)
        # Free: 1000 + 10 - 1000 = 10, then 10.10. Charged 4.72%: 500 / 1.0472 = 477.46 off the debt and 22.54 of charge.
        self.assertEqual((run()["total_interest"], run()["fees"], run()["months"]), (Decimal("10.10"), 0, 2))
        charged = run(charge=Decimal("0.0472"))
        self.assertEqual((charged["total_interest"], charged["fees"], charged["total_paid"]), (Decimal("10.33"), Decimal("22.54"), Decimal("1032.87")))
        # Locked until month 2: 510 is left, 5.10 of interest, all paid in month 2.
        self.assertEqual((run(opens=2)["total_interest"], run(opens=2)["months"]), (Decimal("15.10"), 2))


class SharedDebtTests(DecisionFixtures):
    def debts(self, amount="500"):
        return decisions.build(self.owner, {"kind": "debts", "amount": amount})

    def split(self, amount="1000"):
        return decisions.build(self.owner, {"kind": "split", "amount": amount})

    def small(self, **extra):
        return self.loan(**{"remaining_balance": "1000", "principal": "5000", "emi": "500", **FREE, **extra})

    def goal(self, name="Synthetic trip", target="1200", days=0, **extra):
        today = timezone.localdate()
        month = today.year * 12 + today.month - 1 + days
        return SavingsGoal.objects.create(user=self.owner, name=name, target_amount=target, saved_amount="0", currency="INR", target_date=date(month // 12, month % 12 + 1, 28) if days else None, **extra)

    def carried(self, apr="36", **extra):
        today = timezone.localdate()
        card = BankAccount.objects.create(user=self.owner, account_number="SYN-CC", bank_name="Synthetic Card", currency="INR", account_type="credit", current_balance="-5000")
        CreditCardStatement.objects.create(user=self.owner, card=card, apr=apr, **{"statement_date": today - timedelta(days=40), "due_date": today - timedelta(days=20), "statement_balance": "5250", "minimum_due": "1000", "amount_paid": "1000", **extra})
        return card

    def whole(self, *cards):
        for card in cards:
            self.assertEqual(card["options"][0]["key"], "nothing")
            for option in card["options"]:
                self.assertEqual(set(option), {"key", "title", "cost", "time", "risk", "left", "undo"})
                self.assertTrue(all(option.values()), option)

    def test_paying_more_is_worth_it_only_when_it_beats_the_charge(self):
        loan = self.small()
        card = self.debts()
        # EMIs alone 10 + 5.10 + 0.15 = 15.25; with 500 more 10.10
        self.assertEqual((card["recommended"], pick(card, "nothing")["cost"], pick(card, "avalanche")["cost"]), ("avalanche", "₹15.25 interest still to pay", "₹10.10 interest still to pay"))
        self.assertIn("It saves ₹5.15", card["recommendation"])
        self.assertEqual(len(card["options"]), 2)  # one debt has one order
        loan.rate_type = "fixed"; loan.save()
        charged = self.debts()
        self.assertEqual(charged["recommended"], "nothing")  # 15.25 - 10.33 - 22.54 is a loss
        self.assertIn("₹22.54 of charges", pick(charged, "avalanche")["cost"])
        self.whole(card, charged)

    def test_an_unpaid_card_joins_the_loans_and_goes_first(self):
        self.small(remaining_balance="100000", emi="5000")
        self.carried()
        card = self.debts("4000")
        self.assertEqual(card["recommended"], "avalanche")
        self.assertIn("Synthetic Card", card["recommendation"])
        self.assertIn("₹5,000.00 at 36% a year plus tax", str(card["inputs"]))
        rows, *_ = debt_decisions.debts(self.owner, timezone.localdate())
        self.assertEqual([row["rate"] for row in rows if row["card"]], [Decimal("42.48")])  # 36% and 18% tax on it
        CreditCardStatement.objects.update(due_date=timezone.localdate() + timedelta(days=5))
        rows, _, _, notes, _ = debt_decisions.debts(self.owner, timezone.localdate())
        self.assertEqual([row["card"] for row in rows], [False])  # not due yet: pay it in full, it is no debt
        self.assertIn("in full by", str(notes))
        self.whole(card)

    def test_what_is_not_known_is_named_and_nothing_is_recommended(self):
        self.small()
        self.carried(apr=None)
        card = self.debts()
        self.assertIsNone(card["recommended"])
        self.assertIn("interest rate (APR) of", str(card["missing"]))
        self.assertIsNone(self.split()["recommended"])
        CreditCardStatement.objects.all().delete()
        self.assertIn("The latest statement of", str(self.debts()["missing"]))
        type(self.owner).objects.filter(pk=self.owner.pk).update(monthly_income="0")
        self.owner.refresh_from_db()
        BankAccount.objects.filter(account_type="credit").delete()
        blind = self.debts("")
        self.assertIsNone(blind["recommended"])
        self.assertIn("Your monthly income in rupees", str(blind["missing"]))
        self.whole(card, blind)

    def test_an_unknown_balance_and_an_amount_that_never_ends_the_card_recommend_nothing(self):
        card = self.carried(minimum_due="100", amount_paid="100")  # 5,150 left: 182.31 of interest a month against 110 paid
        card.current_balance = None; card.save()
        both = self.split("10"), self.debts("10")
        self.assertEqual([row["recommended"] for row in both], [None, None])
        self.assertIn("What you owe on Synthetic Card", str(both[0]["missing"]))
        self.whole(*both)

    def test_the_minimum_due_is_taken_off_what_is_left_unless_spending_holds_it(self):
        self.small(emi="5000", remaining_balance="100000")
        self.carried()
        card = self.debts("")  # 80,000 - 20,000 rent - 5,000 EMI - 1,000 minimum
        self.assertIn("Pay ₹54,000.00 more a month", card["options"][1]["title"])
        self.assertIn("- card minimum dues ₹1,000.00 = ₹54,000.00.", str(card["calculation"]))
        self.assertIn("share what is left", self.split("")["question"])
        self.assertEqual(pick(self.split(""), "debts")["left"], "₹0.00 a month")
        self.assertIn("Only ₹54,000.00 is left", self.split("54001")["recommendation"])
        facts = {"card_bills": Decimal("400")}
        self.assertEqual((debt_decisions._minimums_left(facts, Decimal("1000")), debt_decisions._minimums_left(facts, Decimal("300"))), (600, 0))
        last = timezone.localdate().replace(day=1) - timedelta(days=5)
        Expense.objects.create(user=self.owner, amount="3000", direction="debit", category="credit_card", merchant="CREDIT CARD BILL PAYMENT", transaction_date=last, currency="INR", bank_account=self.bank)
        self.assertIn("Pay ₹52,000.00 more a month", self.debts("")["options"][1]["title"])  # the 3,000 paid is in the usual costs and covers the minimum

    def test_a_nil_balance_against_an_unpaid_statement_is_named_not_counted(self):
        self.small()
        card = self.carried()
        card.current_balance = "0"; card.save()
        for found in (self.debts(), self.split()):
            self.assertIsNone(found["recommended"])
            self.assertIn("its balance here is nothing, but its last statement shows ₹4,250.00 unpaid", str(found["missing"]))  # 5,250 - 1,000

    def test_an_old_statement_says_its_age(self):
        today = timezone.localdate()
        self.small()
        self.carried(statement_date=today - timedelta(days=45))
        self.assertNotIn("Its last statement here is from", str(self.debts()["assumptions"]))
        CreditCardStatement.objects.update(statement_date=today - timedelta(days=200))
        self.assertIn("200 days ago", str(self.debts()["assumptions"]))

    def test_too_much_a_thin_cushion_and_no_debt_all_end_in_do_nothing(self):
        self.assertIn("nothing to pay off early", self.debts()["recommendation"])
        self.small()
        self.assertIn("Not this much. Only ₹59,500.00", self.debts("60000")["recommendation"])  # 80,000 - 20,000 rent - 500 EMI
        self.assertIn("₹59,500.00 more a month", self.debts("")["options"][1]["title"])
        self.bank.current_balance = "100000"; self.bank.save()
        self.assertIn("Build your 6-month cushion first", self.debts()["recommendation"])
        self.assertIn("3 months of it fills", self.split("10000")["recommendation"])  # 6 x 20,500 - 1,00,000 = 23,000
        self.assertTrue(all(card["recommended"] == "nothing" for card in (self.debts("60000"), self.debts(), self.split("10000"))))

    def test_one_amount_is_shared_between_debts_and_every_goal(self):
        self.small()
        self.goal(days=3)  # 1,200 in 3 months: 400 a month
        self.goal(name="Someday", target="300")
        card = self.split("1000")
        self.assertEqual([option["key"] for option in card["options"]], ["nothing", "debts", "goals", "half"])
        self.assertEqual((card["recommended"], pick(card, "goals")["title"]), ("goals", "Goals first: ₹600.00 to debts, ₹400.00 to goals"))
        self.assertIn("₹600.00 a month still goes to your debts", card["recommendation"])
        # Debts first: the debt is gone in month 1 (1010 of 1500), so months 2 and 3 bring 2,000 for the trip: still on time
        self.assertEqual(pick(card, "debts")["risk"], "Every goal with a date is on time")
        self.assertIn("1 month until every debt is gone", pick(card, "debts")["time"])
        short = self.split("300")
        self.assertIn("cannot meet every date: Synthetic trip", short["recommendation"])
        self.assertIn("Misses the date of Synthetic trip", pick(short, "goals")["risk"])
        self.whole(card, short)

    def test_the_cheapest_plan_that_meets_every_date_wins_and_a_charge_can_rule_debts_out(self):
        loan = self.small(remaining_balance="5000")
        self.goal(days=9, target="900")
        # 1,500 a month ends the debt in month 4 and leaves six months for the goal's 900: on time, with the least interest
        card = self.split()
        self.assertEqual(card["recommended"], "debts")
        self.assertIn("every goal with a date is still on time", card["recommendation"])
        loan.rate_type, loan.remaining_balance = "fixed", "1000"; loan.save()  # 5.15 of interest saved against 22.54 of charge
        charged = self.split("500")
        self.assertEqual((charged["recommended"], [option["key"] for option in charged["options"]]), ("goals", ["nothing", "goals"]))
        self.assertIn("Paying these debts early saves nothing after the charges", str(charged["calculation"]))
        SavingsGoal.objects.all().delete()
        self.assertEqual(self.split("500")["recommended"], "nothing")
        self.whole(card, charged)

    def test_debts_alone_goals_alone_and_neither(self):
        self.assertIn("no debt and no open goal", self.split()["recommendation"])
        goal = self.goal()
        only = self.split()
        self.assertEqual((only["recommended"], [option["key"] for option in only["options"]], pick(only, "goals")["time"]), ("goals", ["nothing", "goals"], "every goal in 2 months"))
        self.small()
        both = self.split()
        self.assertEqual(both["recommended"], "debts")  # the goal has no date, so the interest comes first
        self.assertIn("so they can wait", both["recommendation"])
        goal.delete()
        self.assertEqual([option["key"] for option in self.split()["options"]], ["nothing", "debts"])
        self.whole(only, both)

    def test_a_change_of_income_rate_or_charge_marks_the_card(self):
        loan = self.small()
        self.goal(days=6)
        for kind in ("debts", "split"):
            self.assertEqual(self.send("ask", {"kind": kind, "amount": "500"}).status_code, 200)
        changed = lambda: {row["asked"]["kind"]: row["changed"] for row in self.client.get(self.url).json()["cards"]}
        self.assertEqual(changed(), {"debts": [], "split": []})
        loan.interest_rate = 13; loan.save()
        name = decisions._name(loan)
        name = name[:1].upper() + name[1:]
        self.assertEqual(changed(), {"debts": [name], "split": [name]})
        loan.interest_rate, loan.rate_type = 12, "fixed"; loan.save()  # the same rate, but now a charge
        self.assertEqual(changed(), {"debts": [name], "split": [name]})
        loan.rate_type = "floating"; loan.save()
        type(self.owner).objects.filter(pk=self.owner.pk).update(monthly_income="90000")
        self.assertEqual(changed(), {"debts": ["Income a month"], "split": ["Income a month"]})

    def test_wrong_fields_are_refused_and_other_peoples_debts_never_appear(self):
        for fields in ({"kind": "debts"}, {"kind": "debts", "amount": "-5"}, {"kind": "split", "amount": "abc"}, {"kind": "split", "amount": "5", "loan": ""}):
            self.assertEqual(self.send("ask", fields).status_code, 400)
        loan = self.small(lender="Not yours")
        type(loan).objects.filter(pk=loan.pk).update(user=self.other)
        SavingsGoal.objects.create(user=self.other, name="Not yours", target_amount="5", saved_amount="0", currency="INR")
        self.assertNotIn("Not yours", str((self.debts(), self.split())))


del DecisionFixtures
