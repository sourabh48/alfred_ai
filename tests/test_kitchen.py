"""ALFRED 3.0 kitchen: pantry movements, recipe scaling, allergy warnings and kitchen sentences. Synthetic food only."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.ml_engine.services import everyday, household, kitchen, task_bots
from apps.ml_engine.services.chat_reminders import ReminderError
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/kitchen/"


def item(**fields):
    return {"name": "Milk", "quantity": "2", "unit": "l", "place": "", "best_before": "", "opened_on": "", "low_at": "", **fields}


def move(identity, kind, amount, unit="l", **fields):
    return {"id": identity, "kind": kind, "amount": amount, "unit": unit, "cause": "", "best_before": "", **fields}


def part(name, quantity="", unit="g", spice=False):
    return {"name": name, "quantity": quantity, "unit": unit, "spice": spice}


def recipe(*ingredients, **fields):
    return {"name": "Synthetic kheer", "servings": "4", "ingredients": list(ingredients) or [part("Milk", "500", "ml")], "steps": ["Boil the milk."], "prep_minutes": "", "cook_minutes": "40",
            "allergens": "", "notes": "", "taste": "", **fields}


class KitchenRules(SimpleTestCase):
    def test_only_weights_and_volumes_convert_and_exactly(self):
        for number, unit, to, expected in (("1", "g", "kg", "0.001"), ("0.35", "l", "ml", "350"), ("2.5", "kg", "g", "2500"), ("3", "cup", "cup", "3")):
            self.assertEqual(kitchen.convert(Decimal(number), unit, to), Decimal(expected))
        for unit, to in (("g", "ml"), ("cup", "ml"), ("piece", "g"), ("tsp", "tbsp")):
            self.assertIsNone(kitchen.convert(Decimal(1), unit, to))

    def test_scaling_rounds_to_what_can_be_measured_and_spices_move_less(self):
        cases = (("500", "g", False, 4, 6, "750"), ("3", "piece", False, 4, 6, "5"), ("1", "piece", False, 4, 6, "1.5"), ("1", "piece", False, 4, 1, "0.5"), ("4.5", "piece", False, 3, 5, "8"),
                 ("1", "tsp", True, 4, 8, "1.75"), ("1", "tsp", False, 4, 8, "2"), ("8", "g", True, 4, 2, "5"), ("0.333", "kg", False, 3, 3, "0.333"), ("100", "g", False, 3, 1, "33"), ("0.1", "tsp", False, 4, 1, "0.25"))
        for number, unit, spice, base, servings, expected in cases:
            with self.subTest(number=number, unit=unit, servings=servings):
                self.assertEqual(kitchen.scale(Decimal(number), unit, spice, base, servings), Decimal(expected))

    def test_an_allergy_word_is_found_in_ingredients_and_stated_allergens(self):
        def found(allergies, *names, allergens=""):
            return kitchen._allergies({"allergies": allergies}, {"ingredients": [{"name": name} for name in names], "allergens": allergens})
        self.assertEqual(found("Nuts, shellfish", "Peanut oil", "Rice"), "nuts (in Peanut oil)")
        for allergies, name in (("allergic to berries", "Strawberry"), ("Eggs", "egg"), ("milk", "Buttermilk"), ("tomato", "Tomatoes"), ("chilli", "Red chillies"), ("दूध", "दूध")):
            self.assertTrue(found(allergies, name), (allergies, name))
        self.assertIn("gluten", found("gluten", "Atta", allergens="Gluten"))
        for allergies, name in (("No known allergies", "Notes of the and Rice"), ("", "Peanut"), ("rice", "Turmeric"), ("None", "Nutmeg")):
            self.assertEqual(found(allergies, name), "", (allergies, name))


class KitchenTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-kitchen-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-kitchen-owner"), users.create_user("synthetic-kitchen-other")
        self.client.force_login(self.owner)

    def send(self, action, fields, revision=None, status=200):
        revision = self.client.get(URL).json()["revision"] if revision is None else revision
        response = self.client.post(URL, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content[:300])
        return response.json()

    def stock(self, **fields):
        page = self.send("save_item", item(**fields))
        return next(row for row in page["pantry"] if row["name"] == item(**fields)["name"])

    def add_recipe(self, *ingredients, **fields):
        name = recipe(*ingredients, **fields)["name"]
        return next(row for row in self.send("save_recipe", recipe(*ingredients, **fields))["recipes"] if row["name"] == name)

    def say(self, text, user=None):
        return everyday.run(user or self.owner, text)

    def test_quantities_change_only_by_movements_and_never_go_below_zero(self):
        identity = self.stock(best_before="2099-01-05")["id"]
        self.assertEqual(self.send("move_item", move(identity, "used", "350", "ml"))["pantry"][0]["quantity"], "1.65")
        refused = self.send("move_item", move(identity, "used", "1.651"), status=400)
        self.assertEqual(refused["detail"], "Only 1.65 litres of Milk is in your list. Correct the amount first if there is more.")
        row = self.send("move_item", move(identity, "bought", "1", best_before="2099-01-09"))["pantry"][0]
        self.assertEqual((row["quantity"], row["best_before"]), ("2.65", "2099-01-05"))  # the older milk is still there
        self.send("move_item", move(identity, "wasted", "0.65"), status=400)  # no cause
        row = self.send("move_item", move(identity, "wasted", "0.65", cause="went bad"))["pantry"][0]
        self.assertEqual([entry["text"] for entry in row["history"][:2]], ["Wasted 0.65 litres (went bad)", "Bought 1 litre"])
        row = self.send("move_item", move(identity, "corrected", "0"))["pantry"][0]
        self.assertEqual((row["quantity"], row["best_before"]), ("0", ""))
        self.send("save_item", {"id": identity, **{key: value for key, value in item(quantity="9").items() if key != "unit"}}, status=400)  # no silent change of amount
        for _ in range(12):
            row = self.send("move_item", move(identity, "bought", "1"))["pantry"][0]
        self.assertEqual((row["quantity"], len(row["history"])), ("12", kitchen.HISTORY))

    def test_bad_fields_old_pages_and_other_people_change_nothing(self):
        identity = self.stock()["id"]
        for action, fields in (("save_item", item(name="Rice", quantity="-1")), ("save_item", item(name="Rice", quantity="NaN")), ("save_item", item(name="Rice", unit="stone")), ("save_item", item(name="milks")),
                               ("save_item", {**item(name="Rice"), "owner": 2}), ("save_item", item(name="Rice", low_at="0")), ("move_item", move(identity, "used", "1", "kg")), ("move_item", move(identity, "stolen", "1")),
                               ("move_item", move("nobody", "used", "1")), ("remove_item", {}), ("save_recipe", recipe(part("Milk", "1.2345"))), ("save_recipe", recipe(servings="0")), ("save_recipe", recipe(servings="")),
                               ("save_recipe", recipe(taste="6")), ("save_recipe", {**recipe(), "ingredients": []}), ("save_recipe", {**recipe(), "ingredients": ["Milk"]}), ("save_recipe", {**recipe(), "steps": [5]}),
                               ("cooked", {"recipe": "none", "take": []}), ("shop", {"names": []}), ("shop", {"names": [3]}), ("burn", {}), ("save_item", [])):
            with self.subTest(action=action, fields=fields):
                self.send(action, fields, status=400)
        self.send("remove_item", {"id": identity}, revision=0, status=409)
        self.client.force_login(self.other)
        self.assertEqual((self.client.get(URL).json()["pantry"], kitchen.due_items(self.other, timezone.localdate())), ([], []))
        self.send("remove_item", {"id": identity}, status=400)
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))
        self.assertEqual([row["quantity"] for row in household.load(self.owner)["pantry"].values()], ["2"])

    def test_low_stock_and_dates_are_in_the_daily_check_and_one_tap_lists_them(self):
        today = date(2027, 3, 10)
        for fields in (item(quantity="0.2", low_at="0.5", place="Secret shelf"), item(name="Rice", quantity="1", unit="kg", low_at="1"), item(name="Curd", quantity="1", unit="packet", best_before="2027-03-13"),
                       item(name="Paneer", quantity="200", unit="g", best_before="2027-03-08"), item(name="Jam", quantity="1", unit="bottle", best_before="2027-03-14"), item(name="Old bread", quantity="0", unit="packet", best_before="2027-03-01")):
            self.send("save_item", fields)
        items = task_bots.household(self.owner, today)
        self.assertEqual(sorted(row["title"] for row in items), ["Best before 08 Mar 2027: Paneer", "Best before 13 Mar 2027: Curd", "Running low: Milk"])
        self.assertNotIn("Secret shelf", str(items))
        self.assertEqual(len({row["id"] for row in items}), 3)
        page = self.send("shop", {"names": ["Milk", "Salt and pepper"]})
        self.assertEqual([row["name"] for row in page["pantry"] if row["listed"]], ["Milk"])
        self.assertEqual(self.say("what's on my shopping list"), "Your shopping list: Milk, Salt and pepper.")

    def test_what_can_i_cook_names_what_is_missing_and_never_guesses(self):
        self.stock(); self.stock(name="Onions", quantity="3", unit="piece"); self.stock(name="Ghee", quantity="1", unit="bottle"); self.stock(name="Coconut milk", quantity="1", unit="tin")
        self.stock(name="Curd", quantity="1", unit="kg", best_before="2020-01-01")
        self.add_recipe(part("Onion", "5", "piece"), part("Saffron"), name="Far")
        self.add_recipe(part("Milk", "500", "ml"), part("Ghee", "2", "tbsp"), part("Curd", "100"), name="Unsure")
        self.add_recipe(part("milk", "500", "ml"), part("Onion", "3", "piece"), part("Ghee"), name="Now")
        rows = self.client.get(URL).json()["recipes"]
        self.assertEqual([(row["name"], row["missing"], row["check"]) for row in rows], [("Now", [], []), ("Unsure", [], ["Ghee", "Curd"]), ("Far", ["Onion", "Saffron"], [])])
        plan = self.client.get(URL, {"recipe": rows[0]["id"], "servings": 8}).json()
        self.assertEqual([(line["text"], line["state"]) for line in plan["lines"]], [("1000 ml", "have"), ("6 pieces", "missing"), ("as needed", "have")])
        self.assertEqual(plan["lines"][1]["why"], "you have only 3 pieces")
        self.assertEqual({row["name"]: row["amount"] for row in plan["take"]}, {"Milk": "1", "Onions": "3", "Ghee": ""})  # an amount nobody wrote is asked, not guessed
        for query in ({"recipe": "none"}, {"recipe": rows[0]["id"], "servings": "0"}, {"recipe": rows[0]["id"], "servings": "many"}):
            self.assertEqual(self.client.get(URL, query).status_code, 400)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL, {"recipe": rows[0]["id"]}).status_code, 400)

    def test_cooked_it_takes_exactly_the_confirmed_list_or_nothing(self):
        milk, rice = self.stock()["id"], self.stock(name="Rice", quantity="1", unit="kg")["id"]
        dish = self.add_recipe(part("Milk", "500", "ml"), part("Rice", "0.5", "g"))["id"]
        self.client.get(URL, {"recipe": dish})
        take = self.client.get(URL, {"recipe": dish}).json()["take"]
        self.assertEqual([(row["name"], row["amount"], row["left"]) for row in take], [("Milk", "0.5", "2 litres"), ("Rice", "0.0005", "1 kg")])
        self.send("cooked", {"recipe": dish, "take": [{"id": milk, "amount": "1"}, {"id": rice, "amount": "5"}]}, status=400)
        self.send("cooked", {"recipe": dish, "take": []}, status=400)
        self.assertEqual({row["quantity"] for row in household.load(self.owner)["pantry"].values()}, {"2", "1"})
        page = self.send("cooked", {"recipe": dish, "take": [{"id": milk, "amount": "0.75"}, {"id": rice, "amount": "0.0005"}]})
        self.assertEqual([(row["text"], row["history"][0]["text"]) for row in page["pantry"]], [("1.25 litres", "Used 0.75 litres (Synthetic kheer)"), ("0.9995 kg", "Used 0.0005 kg (Synthetic kheer)")])

    def test_the_emergency_cards_allergies_warn_on_the_list_and_the_recipe(self):
        with household.editing(self.owner) as data:
            data["card"] = {"allergies": "Milk"}
        self.add_recipe(part("Rice", "100"), name="Zebra rice")
        self.add_recipe(part("Milk", "1", "l"), name="Alpha kheer")
        rows = self.client.get(URL).json()["recipes"]
        self.assertEqual([(row["name"], row["allergy"]) for row in rows], [("Zebra rice", ""), ("Alpha kheer", "milk (in Milk)")])  # a warned recipe is never first
        self.assertEqual(self.client.get(URL, {"recipe": rows[1]["id"]}).json()["allergy"], "milk (in Milk)")

    def test_the_persons_food_choices_are_named_apart_from_allergies(self):
        """Critic C-24: the diet and foods to avoid from Settings were never used."""
        with household.editing(self.owner) as data:
            data["card"] = {"allergies": "Milk"}
            data["preferences"] = {"diet": {"value": "vegetarian", "on": "2027-01-01"}, "avoid": {"value": ["mushrooms"], "on": "2027-01-01"}}
        for name, food in (("Alpha curry", "Chicken"), ("Beta kheer", "Milk"), ("Gamma soup", "Button mushroom"), ("Zebra rice", "Rice")):
            self.add_recipe(part(food, "100"), name=name)
        rows = self.client.get(URL).json()["recipes"]
        self.assertEqual([(row["name"], row["allergy"], row["choice"]) for row in rows], [
            ("Zebra rice", "", ""), ("Alpha curry", "", "Chicken (not Vegetarian)"), ("Gamma soup", "", "Button mushroom (you avoid mushrooms)"), ("Beta kheer", "milk (in Milk)", "")])
        self.assertEqual(self.client.get(URL, {"recipe": rows[1]["id"]}).json()["choice"], "Chicken (not Vegetarian)")

    def test_kitchen_sentences(self):
        self.assertEqual(self.say("what is running low?"), "Your kitchen list is empty. Say \"I bought 2 litres of milk\" to start it.")
        self.assertIsNone(self.say("do we have milk"))
        self.assertEqual(self.say("do we have any milk in the fridge?"), "I do not see milk in your kitchen list.")
        self.assertEqual(self.say("Hey Alfred, I bought 2 litres of milk."), "Noted. In your kitchen now: Milk: 2 litres.")
        self.assertEqual(self.say("we've just bought half a kilo of rice, 500ml milk and a dozen eggs today"), "Noted. In your kitchen now: Rice: 0.5 kg; Milk: 2.5 litres; Eggs: 12 pieces.")
        self.assertEqual(self.say("I bought 6 eggs"), "Noted. In your kitchen now: Eggs: 18 pieces.")
        for text in ("do we have milk", "how much milk do we have left?", "is there any milk at home", "are we out of milk", "do I have some milk", "how much milk is left"):
            with self.subTest(text=text):
                self.assertEqual(self.say(text), "Milk: 2.5 litres.")
        self.assertEqual(self.say("what are we running low on"), "Nothing in your kitchen list is below the amount you set.")
        with household.editing(self.owner) as data:
            next(row for row in data["pantry"].values() if row["name"] == "Rice").update(quantity="0")
        self.assertEqual(self.say("what is running low"), "Running low: Rice (none left).")
        self.assertEqual(self.say("do we have rice"), "Rice: none left.")
        with self.assertRaisesMessage(ReminderError, "Milk is kept in litres. Give the amount in litres."):
            self.say("I bought 2 packets of milk")
        self.assertIsNone(self.say("do we have milk", self.other))

    def test_names_in_indian_scripts_are_told_apart(self):
        self.stock(name="तेल", quantity="2")  # oil
        self.stock(name="तिल", quantity="5", unit="g")  # sesame
        self.assertIn("5 g", self.say("do we have तिल"))
        warned = kitchen._allergies({"allergies": "तिल"}, {"ingredients": [{"name": "तेल"}], "allergens": ""})
        self.assertEqual(warned, "")

    def test_other_sentences_are_left_alone(self):
        self.say("I bought 2 litres of milk")
        before = household.load(self.owner)["pantry"]
        for text in ("I bought 2 litres of milk for 120", "I bought milk for ₹60", "I bought 10 shares of Synthetic Ltd", "I bought 5 litres of petrol", "I bought 10 g of gold", "I bought 3 shirts", "I bought a car", "I bought apples",
                     "I bought 2 kg rice yesterday", "I bought 2 litres of milk and a shirt", "do we have enough money", "do I have money for milk", "do we have milk powder", "how much did I spend on milk", "how many days until Diwali",
                     "do I have a trip to Goa", "is there a meeting today", "how much do I owe", "what is running in the background"):
            with self.subTest(text=text):
                self.assertIsNone(kitchen.run(self.owner, everyday._command(text)))
        self.assertEqual(household.load(self.owner)["pantry"], before)

    def test_the_page_opens_full_lists_save_and_a_locked_vault_says_so(self):
        self.assertContains(self.client.get("/household/kitchen/"), "ALFRED only matches words")
        with patch.dict(kitchen.LIMITS, pantry=1, recipes=1):
            self.stock(); self.add_recipe()
            self.send("save_item", item(name="Second"), status=400)
            self.send("save_recipe", recipe(name="Second"), status=400)
            with self.assertRaises(ReminderError):
                self.say("I bought 1 kg of rice")
        with patch.object(kitchen, "load", side_effect=RuntimeError("synthetic")), patch.object(kitchen, "editing", side_effect=RuntimeError("synthetic")):
            self.assertEqual((self.client.get(URL).status_code, self.client.get(URL, {"recipe": "x"}).status_code), (503, 503))
            self.assertEqual(self.client.post(URL, {"action": "save_item", "fields": item(), "revision": 0}, content_type="application/json").status_code, 503)

    def test_full_lists_still_open_in_seconds(self):
        food = {"name": "", "quantity": "1", "unit": "kg", "place": "", "best_before": "", "opened_on": "", "low_at": "", "history": []}
        with household.editing(self.owner) as data:
            data["pantry"] = {str(n): {**food, "name": f"Synthetic food number {n}"} for n in range(kitchen.LIMITS["pantry"])}
            data["recipes"] = {str(n): kitchen._recipe(recipe(*[part(f"Synthetic missing {n} {m}", "1") for m in range(40)], name=f"Dish {n}")) for n in range(kitchen.LIMITS["recipes"])}
        started = perf_counter()
        self.assertEqual(len(kitchen.page(self.owner, date(2027, 3, 10))["recipes"][0]["missing"]), 40)
        self.assertLess(perf_counter() - started, 5)  # it took 14 seconds, after every click

    def test_full_lists_fit_in_the_vault(self):
        entry = {"name": "x" * 60, "quantity": "999999.123", "unit": "piece", "place": "x" * 80, "best_before": "2027-03-10", "opened_on": "2027-03-10", "low_at": "1",
                 "history": [{"on": "2027-03-10", "kind": "wasted", "amount": "999999.123", "unit": "piece", "note": "x" * 80}] * kitchen.HISTORY}
        dish = {**kitchen._recipe(recipe(*[part("x" * 60, "1")] * 40)), "steps": ["x" * 300] * 30, "notes": "x" * 500}
        with household.editing(self.owner) as data:
            data["pantry"] = {str(n): entry for n in range(kitchen.LIMITS["pantry"])}
            data["recipes"] = {str(n): dish for n in range(kitchen.LIMITS["recipes"])}
        self.assertEqual(len(household.load(self.owner)["recipes"]), kitchen.LIMITS["recipes"])
