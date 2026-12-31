"""FIN2-003: credit card dues. The minimum due is never full payment; missed and revolving cards come first."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.expenses.models import BankAccount
from apps.loans.models import CreditCardStatement
from apps.loans.services.credit_cards import assess, balance_transfer

TODAY = date(2027, 3, 20)


def statement(*, total="50000", minimum="2500", paid="0", due=date(2027, 3, 15), apr="42", late="1000", days=50, paid_on=None):
    return SimpleNamespace(statement_balance=Decimal(total), minimum_due=Decimal(minimum), amount_paid=Decimal(paid), due_date=due,
                           apr=None if apr is None else Decimal(apr), late_fee=None if late is None else Decimal(late),
                           interest_free_days=days, unbilled_spend=None, paid_on=paid_on)


class CreditCardFixtureTests(SimpleTestCase):
    def test_paid_in_full_costs_nothing(self):
        result = assess(statement(paid="50000", paid_on=date(2027, 3, 14)), today=TODAY)
        self.assertEqual((result["status"], result["cost_estimate"], result["left"]), ("paid_in_full", Decimal("0"), Decimal("0.00")))

    def test_the_minimum_due_is_never_full_payment(self):
        before = assess(statement(paid="2500", due=date(2027, 3, 25)), today=TODAY)
        self.assertEqual((before["status"], before["left"]), ("minimum_paid", Decimal("47500.00")))
        self.assertIn("not the full amount", before["text"])
        after = assess(statement(paid="2500"), today=TODAY)
        # Revolving: interest on the whole statement, 50,000 x 42% / 12 = 1,750, plus 18% GST (315).
        self.assertEqual((after["status"], after["interest_estimate"], after["gst_on_interest"], after["cost_estimate"]),
                         ("revolving", Decimal("1750.00"), Decimal("315.00"), Decimal("2065.00")))
        self.assertIsNone(after["late_fee"])

    def test_a_missed_payment_adds_the_late_fee_and_gst(self):
        result = assess(statement(paid="1000"), today=TODAY)
        self.assertEqual((result["status"], result["late_fee"], result["gst_on_late_fee"], result["cost_estimate"]),
                         ("missed", Decimal("1000.00"), Decimal("180.00"), Decimal("3245.00")))
        self.assertLess(result["rank"], assess(statement(paid="2500"), today=TODAY)["rank"])

    def test_unrecorded_rate_and_fee_stay_unknown(self):
        result = assess(statement(paid="0", apr=None, late=None, days=None), today=TODAY)
        self.assertEqual((result["status"], result["interest_estimate"], result["cost_estimate"]), ("missed", None, None))
        self.assertEqual(result["missing"], ["interest rate (APR)", "late fee", "interest-free days"])
        self.assertEqual(assess(statement(due=date(2027, 3, 24)), today=TODAY)["status"], "due_soon")
        self.assertEqual(assess(statement(due=date(2027, 4, 24)), today=TODAY)["status"], "upcoming")

    def test_balance_transfer_comparison(self):
        flat = balance_transfer("12000", card_apr="0", monthly_payment="1000", fee_percent="0", promo_rate="0", promo_months="0")
        self.assertEqual([(item["months"], item["total_cost"]) for item in flat["options"]], [(12, Decimal("0")), (12, Decimal("0.00"))])
        result = balance_transfer("100000", card_apr="42", monthly_payment="10000", fee_percent="2", promo_rate="0", promo_months="12")
        keep, move = result["options"]
        # Fee 2,000 plus 18% GST (360) is added to the moved balance; at 0% for 12 months it clears in 11 months with no interest.
        self.assertEqual((result["fee"], result["gst_on_fee"], move["months"], move["total_cost"]), (Decimal("2000.00"), Decimal("360.00"), 11, Decimal("2360.00")))
        self.assertGreater(keep["total_cost"], move["total_cost"])
        self.assertEqual(result["better"], "Move it with a balance transfer")
        never = balance_transfer("100000", card_apr="42", monthly_payment="1000", fee_percent="0", promo_rate="42", promo_months="0")
        self.assertEqual([item["status"] for item in never["options"]], ["never_repaid", "never_repaid"])
        with self.assertRaises(ValueError):
            balance_transfer("0", card_apr="42", monthly_payment="1000", fee_percent="0", promo_rate="0", promo_months="0")


class CreditCardApiTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user("fin2_card_owner", password="unused-synthetic-pass-1")
        other = User.objects.create_user("fin2_card_other", password="unused-synthetic-pass-1")
        self.card = BankAccount.objects.create(user=self.owner, bank_name="Synthetic Card", account_number="CARD1111", account_type="credit",
                                               current_balance="-50000", currency="INR")
        self.second = BankAccount.objects.create(user=self.owner, bank_name="Another Card", account_number="CARD2222", account_type="credit", currency="INR")
        self.savings = BankAccount.objects.create(user=self.owner, bank_name="Savings", account_number="SAV1", account_type="savings")
        self.foreign = BankAccount.objects.create(user=other, bank_name="Not yours", account_number="CARD9999", account_type="credit")
        self.client.force_login(self.owner)

    def post(self, **body):
        base = {"card": self.card.pk, "statement_date": "2026-01-01", "due_date": "2026-01-20", "statement_balance": "50000", "minimum_due": "2500", "apr": "42",
                "late_fee": "1000"}
        return self.client.post("/api/loans/cards/statements/", {**base, **body}, content_type="application/json")

    def test_statements_are_owner_cards_only_and_validated(self):
        self.assertEqual(self.post().status_code, 201)
        for body in ({"card": self.foreign.pk}, {"card": self.savings.pk}, {"minimum_due": "60000"}, {"due_date": "2025-12-01"}, {}, {"apr": "150"}):
            with self.subTest(body=body):
                self.assertEqual(self.post(**body).status_code, 400)  # {} repeats the first statement's date

    def test_overview_puts_missed_cards_first_reads_only_and_transfer_compares(self):
        missed = self.post(amount_paid="100").json()["id"]
        self.post(card=self.second.pk, amount_paid="50000")
        before = list(CreditCardStatement.objects.order_by("id").values())
        data = self.client.get("/api/loans/cards/").json()
        self.assertEqual([(row["name"].split()[0], row["statement"]["status"]) for row in data["cards"]], [("Synthetic", "missed"), ("Another", "paid_in_full")])
        self.assertEqual([flag["status"] for flag in data["flags"]], ["missed"])
        self.assertEqual(data["cards"][0]["statement"]["cost_estimate"], "3245.00")
        response = self.client.get(f"/api/loans/cards/statements/{missed}/balance-transfer/", {"monthly_payment": "10000", "fee_percent": "2", "promo_months": "12"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["fee"], "998.00")  # 2% of the 49,900 still owed
        self.assertEqual(list(CreditCardStatement.objects.order_by("id").values()), before)
        self.assertEqual(self.client.get(f"/api/loans/cards/statements/{missed}/balance-transfer/", {"monthly_payment": "-1"}).status_code, 400)
        self.client.force_login(get_user_model().objects.get(username="fin2_card_other"))
        self.assertEqual(self.client.get(f"/api/loans/cards/statements/{missed}/balance-transfer/", {"monthly_payment": "1"}).status_code, 404)
        self.assertEqual(self.client.get(f"/api/loans/cards/statements/{missed}/").status_code, 404)
        self.assertEqual(self.client.get("/api/loans/cards/").json()["cards"], [{"card": self.foreign.pk, "name": self.foreign.display_name, "currency": None,
                                                                               "closed": False, "balance_on_account": None, "statement": None}])
