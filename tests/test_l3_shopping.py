"""ALFRED 3.0 shopping decisions and price watch (L3-SHOP). Synthetic shops, prices and accounts, worked out by hand."""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.expenses.models import BankAccount, Expense
from apps.ml_engine.services import household, price_watch, task_bots
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/shopping/"
TODAY = date(2027, 3, 1)  # thirty days back is 30 January


class VaultCase(TestCase):
    """Two people with their own private vaults, and one day for every clock the page reads."""
    url, today, services = URL, TODAY, ()

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-l3-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch("django.utils.timezone.localdate", return_value=self.today))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-l3-owner"), users.create_user("synthetic-l3-other")
        self.client.force_login(self.owner)

    def send(self, action, fields, status=200, revision=None):
        revision = self.client.get(self.url).json()["revision"] if revision is None else revision
        response = self.client.post(self.url, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content[:300])
        return response.json()


def buy(**fields):
    return {"name": "Washing machine", "why": "replacement", "target": "", "currency": "INR", **fields}


def option(**fields):
    return {"name": "Synthetic A", "delivery": "0", "warranty": "", "warranty_months": "24", "life_years": "10", **fields}


class ShoppingTests(VaultCase):
    def item(self, **fields):
        return self.send("save_buy", buy(**fields))["items"][0]["id"]

    def choice(self, identity, **fields):
        page = self.send("save_option", {"id": identity, **option(**fields)})
        return next(row["id"] for row in page["items"][0]["options"] if row["name"] == option(**fields)["name"])

    def price(self, identity, choice, amount, on="2027-02-20", source="Synthetic shop", **more):
        return self.send("add_price", {"id": identity, "option": choice, "on": on, "price": amount, "source": source}, **more)

    def test_choices_are_compared_on_total_cost_and_life_not_on_price(self):
        identity = self.item()
        a, b = self.choice(identity), self.choice(identity, name="Synthetic B", delivery="500", warranty="1500", life_years="5")
        self.price(identity, a, "30,000")
        item = self.price(identity, b, "18000")["items"][0]
        # A: 30000 / 10 = 3000 a year. B: 18000 + 500 + 1500 = 20000 / 5 = 4000 a year.
        self.assertEqual([(row["total_text"], row["yearly_text"]) for row in item["options"]], [("₹30,000.00", "₹3,000.00"), ("₹20,000.00", "₹4,000.00")])
        self.assertEqual((item["best"], item["verdict"]), (a, "Synthetic A costs the least for each year you would use it. It is not the cheapest to buy."))
        item = self.send("save_option", {"id": identity, "option": a, **option(life_years="")})["items"][0]
        self.assertEqual((item["best"], item["missing"]), (b, ["Synthetic A: years it should last"]))
        self.assertIn("in total. How long each one lasts is not known", item["verdict"])
        item = self.send("save_option", {"id": identity, "option": b, **option(name="Synthetic B", delivery="", life_years="5")})["items"][0]
        self.assertEqual((item["best"], item["verdict"], item["options"][1]["total_text"], item["options"][1]["yearly_text"]), (None, "", "at least ₹18,000.00", "at least ₹3,600.00"))

    def test_lowest_so_far_needs_five_prices_of_the_same_choice(self):
        identity = self.item()
        a, b = self.choice(identity), self.choice(identity, name="Synthetic B")
        for day, amount in ((1, "100"), (2, "90"), (3, "95"), (4, "99")):
            item = self.price(identity, a, amount, f"2027-02-0{day}")["items"][0]
        self.price(identity, b, "1")
        self.assertEqual(item["options"][0]["history"], "4 of the 5 prices ALFRED needs before it can say what is low.")
        item = self.price(identity, a, "96", "2027-02-05")["items"][0]
        self.assertEqual(item["options"][0]["history"], "Lowest so far was ₹90.00 on 02 Feb 2027, of the 5 prices you recorded since 01 Feb 2027.")
        item = self.price(identity, a, "90", "2027-02-06")["items"][0]
        self.assertEqual(item["options"][0]["history"], "Lowest so far, of the 6 prices you recorded since 01 Feb 2027.")
        self.assertEqual(self.price(identity, a, "90", "2027-02-06", status=400)["detail"], "This price is already recorded.")

    def test_a_target_is_reached_only_by_the_newest_recorded_price_of_the_last_month(self):
        identity = self.item(target="20000")
        a = self.choice(identity)
        self.price(identity, a, "19000", "2027-01-29")  # 31 days old
        self.assertEqual(price_watch.due_items(self.owner, TODAY), [])
        self.price(identity, a, "20000", "2027-01-30")
        notice = task_bots.household(self.owner, TODAY)[0]
        self.assertEqual(notice["title"], "Washing machine: ₹20,000.00, within your target of ₹20,000.00")
        self.assertIn("30 Jan 2027, from Synthetic shop. ALFRED does not check shops", notice["detail"])
        self.assertTrue(self.client.get(URL).json()["items"][0]["hit"])
        self.price(identity, a, "20000.01", "2027-01-30")  # it went up again the same day: the one added last counts
        self.assertEqual(price_watch.due_items(self.owner, TODAY), [])

    def test_a_price_from_the_persons_own_records_keeps_its_date_and_source(self):
        spend = dict(direction="debit", merchant="SYNTHETIC WASHING MACHINE STORE", classification="expense")
        paid = Expense.objects.create(user=self.owner, amount="21000", transaction_date=TODAY - timedelta(days=4), currency=None, **spend)
        Expense.objects.create(user=self.owner, amount="99", transaction_date=TODAY, currency="USD", **spend)
        Expense.objects.create(user=self.owner, amount="98", transaction_date=TODAY, **{**spend, "direction": "credit"})
        Expense.objects.create(user=self.other, amount="97", transaction_date=TODAY, **spend)
        household.change(self.owner, "save_thing", {"name": "Old washing machine", "place": "", "bought_on": "2019-05-05", "ends_on": "", "ending": "warranty", "note": "", "brand": "", "model": "", "serial": "", "price": "15000", "currency": "INR", "document": ""},
                         household.load(self.owner)["revision"])
        identity = self.item(); a = self.choice(identity)
        found = self.client.get(URL).json()["items"][0]["records"]
        self.assertEqual([(row["on"], row["text"], row["source"]) for row in found], [("2027-02-25", "₹21,000.00", "Payment: SYNTHETIC WASHING MACHINE STORE"), ("2019-05-05", "₹15,000.00", "Household list: Old washing machine")])
        item = self.send("take_price", {"id": identity, "option": a, "ref": f"spend:{paid.pk}"})["items"][0]
        self.assertEqual((item["prices"][0]["trust"], item["prices"][0]["on"], len(item["records"])), ("From your own records", "2027-02-25", 1))
        self.send("take_price", {"id": identity, "option": a, "ref": f"spend:{paid.pk}"}, status=400)  # used already
        self.send("take_price", {"id": identity, "option": a, "ref": "spend:1", "price": "1"}, status=400)

    def test_what_fits_comes_from_the_canonical_figures(self):
        identity = self.item(why="want"); a = self.choice(identity, delivery="1000")
        item = self.price(identity, a, "9000")["items"][0]
        self.assertTrue(item["afford"]["missing"])
        self.assertIn("For Synthetic A at ₹10,000.00: Not enough information to recommend anything yet.", item["afford"]["text"])
        figures = {"cash": Decimal(200000), "owed": Decimal(0), "owed_on": "", "unknown_cards": [], "bills": {"total": Decimal(0), "text": "", "notes": []}, "most": Decimal(200000), "free": Decimal(200000), "essentials": Decimal(30000),
                   "income": Decimal(50000), "income_from": "", "goals": Decimal(0), "reserve": Decimal(0), "need": Decimal(30000), "cushion": Decimal(180000), "spare": Decimal(20000), "cash_fix": "", "notes": []}
        with patch.object(price_watch.affordability, "facts", return_value=figures):  # 200000 - 10000 = 190000, above 6 x 30000
            self.assertIn("You can pay this now", self.client.get(URL).json()["items"][0]["afford"]["text"])
        self.assertEqual(BankAccount.objects.count(), 0)
        identity = next(row["id"] for row in self.send("save_buy", buy(name="Abroad", currency="USD"))["items"] if row["name"] == "Abroad")
        page = self.send("save_option", {"id": identity, **option()})
        choice = page["items"][0]["options"][0]["id"]
        self.assertEqual(self.price(identity, choice, "10")["items"][0]["afford"]["text"], "ALFRED works out what you can afford in rupees only.")

    def test_bad_fields_limits_and_other_people_change_nothing(self):
        identity = self.item(); a = self.choice(identity); self.price(identity, a, "100")
        good = {"id": identity, "option": a, "on": "2027-02-20", "price": "5", "source": "S"}
        for action, fields in (("save_buy", buy(name="")), ("save_buy", buy(why="gift")), ("save_buy", buy(why=["need"])), ("save_buy", buy(target="0")), ("save_buy", buy(currency="XXX")), ("save_buy", {"id": identity, **buy(currency="USD")}), ("save_buy", {**buy(), "best": 1}),
                               ("save_option", {"id": identity, **option(delivery="-1")}), ("save_option", {"id": identity, **option(life_years="0")}), ("save_option", {"id": identity, "option": "x", **option()}), ("save_option", option()),
                               ("add_price", {**good, "on": "2027-03-02"}), ("add_price", {**good, "on": "2027-02-29"}), ("add_price", {**good, "price": "12,50"}), ("add_price", {**good, "source": ""}), ("add_price", {**good, "trust": "record"}), ("add_price", {**good, "option": "x"}),
                               ("remove_price", {"id": identity, "price": "x"}), ("remove_price", {"id": identity}), ("remove_option", {"id": identity}), ("remove_buy", {"id": "x"}), ("remove_buy", {"id": identity, "x": 1}), ("buy", {}), ("save_buy", [])):
            with self.subTest(action=action, fields=fields):
                self.send(action, fields, status=400)
        self.send("remove_buy", {"id": identity}, status=409, revision=0)
        before = household.load(self.owner)
        with patch.dict(price_watch.LIMITS, buys=1, options=1, prices=1):
            self.send("save_buy", buy(name="Second"), status=400); self.send("save_option", {"id": identity, **option(name="Second")}, status=400); self.price(identity, a, "7", status=400)
        self.client.force_login(self.other)
        self.assertEqual((self.client.get(URL).json()["items"], price_watch.due_items(self.other, TODAY)), ([], []))
        for action, fields in (("add_price", good), ("remove_buy", {"id": identity}), ("save_buy", {"id": identity, **buy()})):
            self.send(action, fields, status=400)
        self.assertEqual(household.load(self.owner), before)
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))
        self.client.force_login(self.owner)
        item = self.send("remove_option", {"id": identity, "option": a})["items"][0]
        self.assertEqual((item["options"], item["prices"]), ([], []))
        self.assertEqual(self.send("remove_buy", {"id": identity})["items"], [])

    def test_full_lists_fit_in_the_vault(self):
        with household.editing(self.owner) as data:
            data["buys"] = {str(n): {**buy(name="x" * 60), "options": {str(m): {**option(name="x" * 80), "life_years": 5, "warranty_months": 5, "added": f"2027-01-01T0{m}:00"} for m in range(6)},
                                     "prices": {str(m): {"option": "0", "on": "2027-01-01", "price": "999999999999.00", "source": "x" * 100, "trust": "record", "ref": "x" * 40, "added": f"2027-01-01T00:{m}"} for m in range(60)}} for n in range(40)}
        self.assertEqual(len(self.client.get(URL).json()["items"]), 40)
