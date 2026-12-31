"""L3-REWARDS: points, typed reward rules and the best card for a planned purchase. Synthetic cards only."""
from datetime import date, timedelta

from django.utils import timezone

from apps.expenses.models import BankAccount
from apps.loans.models import CreditCardStatement
from apps.ml_engine.services import card_rewards, household, task_bots
from tests.test_household import HouseholdTests

URL = "/api/ai/card-rewards/"


class CardRewardTests(HouseholdTests):
    def setUp(self):
        super().setUp()
        card = lambda user, name, number, **more: BankAccount.objects.create(user=user, bank_name=name, account_number=number, account_type="credit", **{"currency": "INR", "current_balance": "0", **more})
        self.one, self.two, self.abroad = card(self.owner, "Synthetic One", "SYN-1"), card(self.owner, "Synthetic Two", "SYN-2"), card(self.owner, "Synthetic Dollar", "SYN-3", currency="USD")
        self.theirs = card(self.other, "Not yours", "SYN-4")

    def send(self, action, revision=None, **fields):
        revision = self.client.get(URL).json()["revision"] if revision is None else revision
        return self.client.post(URL, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")

    def points(self, card, **fields):
        return self.send("save_points", card=str(card.pk), **{"points": "1200", "value": "0.25", "points_on": "2027-01-31", "expires_on": "", **fields})

    def rule(self, card, **fields):
        return self.send("save_rule", card=str(card.pk), **{"spend": "other", "back": "2", "per": "150", "cap": "", "on": "2027-01-31", **fields})

    def ask(self, amount="10000", spend="dining"):
        return self.client.get(URL, {"amount": amount, "spend": spend})

    def test_the_best_card_is_named_with_the_sums_and_full_parts_only(self):
        self.assertIn("No card can be named", self.ask().json()["text"])
        for card, value in ((self.one, "0.25"), (self.two, "0.2")):
            self.points(card, value=value)
            self.assertEqual(self.rule(card).status_code, 200)
        self.rule(self.two, spend="dining", back="10", per="200", cap="300")
        found = self.ask().json()
        # One: floor(10000 / 150) = 66 x 2 = 132 x 0.25 = 33.00. Two: 50 x 10 = 500, held at 300 x 0.2 = 60.00
        self.assertEqual([(row["name"].split(" (")[0].split(" •")[0][:13], row["value"], row["best"]) for row in found["cards"]], [("Synthetic Two", "60.00", True), ("Synthetic One", "33.00", False)])
        self.assertIn("66 full parts × 2 = 132 points × ₹0.25 = ₹33.00", found["cards"][1]["steps"])
        self.assertIn("held at 300 by the monthly limit × ₹0.2 = ₹60.00", found["cards"][0]["steps"])
        self.assertIn("only on something you were buying anyway", found["reminder"])
        self.assertIn("from the terms of 31 Jan 2027", str(found["cards"][0]["notes"]))
        other = self.ask(spend="fuel").json()["cards"]
        self.assertEqual([(row["value"], "Rule for everything else" in str(row["notes"])) for row in other], [("33.00", True), ("26.40", True)])
        self.assertIn("none gives anything back", self.ask(amount="149").json()["text"])

    def test_a_card_that_carries_a_balance_is_left_out_and_an_unknown_value_is_not_ranked(self):
        self.points(self.one); self.rule(self.one)
        self.points(self.two, value=""); self.rule(self.two, back="50")
        found = self.ask().json()
        self.assertEqual([row["value"] for row in found["cards"]], ["33.00", None])
        self.assertIn("type what one point is worth", str(found["cards"][1]["notes"]))
        self.assertIn("cannot tell whether this card carries a balance", str(found["cards"][0]["notes"]))
        today = timezone.localdate()
        CreditCardStatement.objects.create(user=self.owner, card=self.one, statement_date=today - timedelta(days=40), due_date=today - timedelta(days=20), statement_balance="5000", minimum_due="250", amount_paid="250")
        found = self.ask().json()
        self.assertTrue(found["text"].startswith("No card can be named"))
        self.assertIn("carries an unpaid balance", str(found["cards"]))

    def test_an_old_statement_says_its_age(self):
        self.points(self.one); self.rule(self.one)
        today = timezone.localdate()
        row = CreditCardStatement.objects.create(user=self.owner, card=self.one, statement_date=today - timedelta(days=45), due_date=today - timedelta(days=25), statement_balance="5000", minimum_due="250", amount_paid="5000")
        self.assertNotIn("days ago", str(self.ask().json()["cards"]))
        row.statement_date, row.due_date = today - timedelta(days=300), today - timedelta(days=280); row.save()
        found = self.ask().json()["cards"][0]
        self.assertEqual(found["value"], "33.00")
        self.assertIn("300 days ago, so this may have changed", str(found["notes"]))

    def test_rules_are_replaced_removed_and_private_and_bad_input_is_refused(self):
        self.rule(self.one)
        cards = self.rule(self.one, back="4").json()["cards"]
        self.assertEqual([[rule["text"] for rule in card["rules"]] for card in cards], [["4 points for every ₹150"], []])  # the dollar card is not offered
        self.assertEqual(self.send("remove_rule", card=str(self.one.pk), spend="other").json()["cards"][0]["rules"], [])
        self.assertEqual(self.send("remove_rule", card=str(self.one.pk), spend="other").status_code, 400)
        for reply in (self.rule(self.theirs), self.rule(self.abroad), self.rule(self.one, spend="boats"), self.rule(self.one, per="0"), self.rule(self.one, back="-1"), self.rule(self.one, on=""), self.points(self.one, points="NaN"),
                      self.points(self.one, value="1e3"), self.points(self.one, points_on="soon"), self.points(self.one, extra="1"), self.ask(amount="-5"), self.ask(amount="abc"), self.ask(spend="boats"), self.ask(spend="")):
            self.assertEqual(reply.status_code, 400)
        self.points(self.one)
        self.assertEqual(self.send("save_points", revision=0, card=str(self.one.pk), points="1", value="", points_on="2027-01-31", expires_on="").status_code, 409)
        self.client.force_login(self.other)
        self.assertEqual([card["points"] for card in self.client.get(URL).json()["cards"]], [""])

    def test_points_about_to_expire_are_told_once_a_month_ahead_and_a_removed_card_is_forgotten(self):
        self.points(self.one, expires_on="2027-03-31")
        titles = lambda day: [(item["title"], item["detail"]) for item in task_bots.household(self.owner, day) if "points" in item["title"]]
        self.assertEqual((titles(date(2027, 2, 28)), titles(date(2027, 4, 1))), ([], []))
        (title, detail), = titles(date(2027, 3, 1))
        self.assertTrue(title.startswith("1,200 points on Synthetic One") and title.endswith("expire 31 Mar 2027"))
        self.assertIn("Worth about ₹300.00", detail)
        self.assertIn("2027-03-31", str(household.page(self.owner, date(2027, 3, 1))["endings"]))
        key = str(self.one.pk)
        self.one.delete()
        self.assertEqual(titles(date(2027, 3, 1)), [])
        self.rule(self.two)
        self.assertNotIn(key, household.load(self.owner)["rewards"])
        self.assertEqual(card_rewards.page(self.other, date(2027, 3, 1))["cards"][0]["rules"], [])


for _name in dir(HouseholdTests):  # only its setup is wanted
    if _name.startswith("test"):
        setattr(CardRewardTests, _name, None)
del HouseholdTests
