"""ALFRED 3.0 week plan and guests (L3-PLAN, L3-GUESTS). Synthetic food and people; every amount is worked out by hand."""
from datetime import date, timedelta
from decimal import Decimal
from time import perf_counter
from unittest.mock import patch

from apps.ml_engine.services import household, kitchen, meals, task_bots
from apps.ml_engine.services.chat_reminders import listing_raw
from tests.test_kitchen import KitchenTests as _Kitchen, item, part, recipe

TODAY = date(2027, 1, 30)  # the plan crosses a month end


def party(**fields):
    return {"name": "Synthetic dinner", "on": "2027-02-01", "at": "20:00", "people": "8", "guests": [], "budget": "", "currency": "INR", "costs": [], **fields}


class FoodTests(_Kitchen):
    """Uses the kitchen's own helpers; its tests are not run again."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch("apps.ml_engine.services.kitchen.timezone.localdate", return_value=TODAY))
        self.enterContext(patch("apps.ml_engine.api.household.timezone.localdate", return_value=TODAY))

    def dish(self, *ingredients, **fields):
        return self.add_recipe(*ingredients, **fields)["id"]

    def plan(self, identity, on="2027-01-31", servings="4", status=200):
        return self.send("plan_meal", {"on": on, "recipe": identity, "servings": servings}, status=status)

    def buy(self, page):
        return {row["name"]: row["amount"] for row in page["plan"]["buy"]}

    def shopping(self):
        return sorted(row["text"] for row in listing_raw(self.owner).values() if row["kind"] == "list")

    def test_the_shortfall_is_planned_plus_spare_minus_usable_stock(self):
        self.stock(name="Rice", quantity="0.5", unit="kg"); self.stock(name="Oil", quantity="1", unit="l")
        rice = self.dish(part("Rice", "300"), part("Onion", "3", "piece"), part("Oil", "50", "ml"), part("Salt"), name="Pulao")
        self.plan(rice, "2027-01-31"); page = self.plan(rice, "2027-02-02", "8")
        # Rice 300 + 600 - 500 = 400 g; onions 3 + 6 = 9; oil 150 ml of 1 litre is there
        self.assertEqual(self.buy(page), {"Onion": "9 pieces", "Rice": "400 g", "Salt": "as needed"})
        self.assertEqual(page["plan"]["buy"][1]["why"], "planned 900 g, 500 g of it from your pantry")
        self.assertEqual([day["on"] for day in page["plan"]["days"]], ["2027-01-31", "2027-02-02"])
        page = self.send("spare", {"percent": "10"})  # rice 990 - 500 = 490; onions 9.9, so 10
        self.assertEqual(self.buy(page), {"Onion": "10 pieces", "Rice": "490 g", "Salt": "as needed"})
        self.assertEqual({row["name"]: row["quantity"] for row in page["pantry"]}, {"Rice": "0.5", "Oil": "1"})  # planning takes nothing out
        self.stock(name="Onions", quantity="50", unit="piece")
        self.assertEqual(self.buy(self.client.get("/api/ai/kitchen/").json()), {"Rice": "490 g", "Salt": "as needed"})  # never below zero

    def test_units_that_do_not_convert_are_asked_and_never_added_up(self):
        self.stock(name="Rice", quantity="500", unit="g")
        cups, grams = self.dish(part("Rice", "2", "cup"), name="Cups"), self.dish(part("Rice", "800"), name="Grams")
        self.plan(cups, "2027-01-30"); page = self.plan(grams)["plan"]
        self.assertEqual([(row["name"], row["amount"]) for row in page["buy"]], [("Rice", "300 g")])
        self.assertEqual([(row["amount"], row["why"]) for row in page["check"]], [("2 cups", "you have 500 g; ALFRED cannot compare that")])
        self.send("remove_item", {"id": next(iter(household.load(self.owner)["pantry"]))})
        self.assertEqual(self.buy(self.client.get("/api/ai/kitchen/").json()), {"Rice": "2 cups + 800 g"})  # nothing there: both are bought, side by side

    def test_food_past_its_date_by_the_meal_is_not_counted_and_the_earliest_dish_gets_the_stock(self):
        self.stock(name="Curd", quantity="500", unit="g", best_before="2027-01-31")
        raita = self.dish(part("Curd", "400"), name="Raita")
        self.assertEqual(self.buy(self.plan(raita, "2027-01-31")), {})
        page = self.plan(raita, "2027-02-01")
        self.assertEqual((self.buy(page), page["plan"]["buy"][0]["why"]), ({"Curd": "400 g"}, "planned 800 g, 400 g of it from your pantry; the 100 g you have is past its date by 01 Feb"))

    def test_allergies_and_food_choices_cannot_be_planned(self):
        with household.editing(self.owner) as data:
            data["card"], data["preferences"] = {"allergies": "Peanuts"}, {"diet": {"value": "vegetarian", "on": "2027-01-01"}}
        nut, meat, rice = self.dish(part("Peanut oil"), name="Fry"), self.dish(part("Chicken"), name="Curry"), self.dish(part("Rice", "100"), name="Rice bowl")
        self.assertEqual(self.plan(nut, status=400)["detail"], "Fry was not planned: your emergency card names peanuts (in Peanut oil).")
        self.assertIn("Chicken (not Vegetarian)", self.plan(meat, status=400)["detail"])
        page = self.plan(rice)["plan"]
        self.assertEqual(([row["name"] for row in page["ideas"]], sorted(row["name"] for row in page["left_out"])), (["Rice bowl"], ["Curry", "Fry"]))
        with household.editing(self.owner) as data:
            data["card"]["allergies"] = "Rice"
        page = self.client.get("/api/ai/kitchen/").json()["plan"]  # an allergy written later stops the meal and its shopping
        self.assertEqual((page["buy"], page["days"][0]["meals"][0]["why"]), ([], "your emergency card names rice (in Rice)"))

    def test_points_show_their_parts_and_food_that_ends_soon_comes_first(self):
        self.stock(name="Milk", quantity="1", unit="l", best_before="2027-02-03"); self.stock(name="Rice", quantity="1", unit="kg")
        self.dish(part("Milk", "500", "ml"), part("Saffron"), name="Kheer", cook_minutes="40", prep_minutes="10", taste="4")
        self.dish(part("Rice", "100"), part("Dal", "50"), part("Ghee"), name="Khichdi", cook_minutes="", prep_minutes="10", taste="5")
        ideas = self.client.get("/api/ai/kitchen/").json()["plan"]["ideas"]
        # Kheer: 24 + 25 + 13 (half of 25, 12.5) + 5 + 10. Khichdi: 30 + 0 + 8 (a third, 8.33) + 0 + 10.
        self.assertEqual([(row["name"], row["score"], [entry["points"] for entry in row["parts"]]) for row in ideas], [("Kheer", 77, [24, 25, 13, 5, 10]), ("Khichdi", 48, [30, 0, 8, 0, 10])])
        self.assertEqual([entry["why"] for entry in ideas[0]["parts"]][1:3], ["Milk by 03 Feb", "1 of 2 ingredients"])
        page = self.plan(ideas[0]["id"], servings="8")["plan"]  # it uses up the milk, so nothing is left to end soon
        self.assertEqual([entry["points"] for entry in next(row for row in page["ideas"] if row["name"] == "Kheer")["parts"]], [24, 0, 13, 5, 0])

    def test_one_button_lists_the_shortfall_and_a_new_amount_replaces_the_old(self):
        dish = self.dish(part("Onion", "3", "piece"), part("Salt"), name="Pulao")
        self.send("shop_plan", {"until": "2027-02-12"}, status=400)  # nothing planned
        self.plan(dish)
        page = self.send("shop_plan", {"until": "2027-02-12"})
        self.assertEqual((self.shopping(), all(row["listed"] for row in page["plan"]["buy"])), (["Onion (3 pieces)", "Salt"], True))
        self.plan(dish, "2027-02-05")
        self.send("shop_plan", {"until": "2027-01-31"})
        self.assertEqual(self.shopping(), ["Onion (3 pieces)", "Salt"])
        self.send("shop_plan", {"until": "2027-02-12"})
        self.assertEqual(self.shopping(), ["Onion (6 pieces)", "Salt"])
        self.assertEqual(self.say("remove onion from my shopping list"), "Taken off your shopping list: Onion (6 pieces).")

    def test_only_cooked_it_takes_stock_and_closes_the_meal(self):
        milk = self.stock()["id"]
        dish = self.dish(part("Milk", "500", "ml"), name="Kheer")
        meal = self.plan(dish)["plan"]["days"][0]["meals"][0]["id"]
        self.send("cooked", {"recipe": dish, "take": [{"id": milk, "amount": "9"}], "meal": meal}, status=400)  # refused as a whole
        self.assertFalse(household.load(self.owner)["plan"]["meals"][meal]["cooked"])
        page = self.send("cooked", {"recipe": dish, "take": [{"id": milk, "amount": "0.5"}], "meal": meal})
        self.assertEqual((page["pantry"][0]["quantity"], page["plan"]["days"][0]["meals"][0]["cooked"], page["plan"]["buy"]), ("1.5", True, []))
        self.send("cooked", {"recipe": dish, "take": [], "meal": meal}, status=400)  # a second click takes nothing twice
        other = self.plan(dish, "2027-02-01")["plan"]["days"][1]["meals"][0]["id"]
        self.assertEqual(self.send("cooked", {"recipe": dish, "take": [], "meal": other})["pantry"][0]["quantity"], "1.5")  # cooked with bought food

    def test_past_meals_wait_for_an_answer_and_a_removed_recipe_leaves_the_plan(self):
        dish = self.dish(part("Milk", "500", "ml"), name="Kheer")
        self.plan(dish, "2027-01-30")
        page = meals.page(household.load(self.owner), date(2027, 2, 1), [], set())
        self.assertEqual(([row["name"] for row in page["late"]], page["days"], page["buy"]), (["Kheer"], [], []))
        self.send("save_party", party()); identity = next(iter(household.load(self.owner)["parties"]))
        self.send("party_menu", {"id": identity, "menu": [dish]})
        page = self.send("remove_recipe", {"id": dish})
        self.assertEqual((page["plan"]["days"], page["plan"]["parties"][0]["dishes"]), ([], []))

    def test_a_party_menu_amounts_shopping_budget_and_times(self):
        self.stock(name="Milk", quantity="1", unit="l")
        kheer = self.dish(part("Milk", "500", "ml"), part("Cardamom", "1", "tsp", True), name="Kheer", prep_minutes="10", cook_minutes="40")
        rice = self.dish(part("Rice", "400"), name="Rice", prep_minutes="15", cook_minutes="20")
        nuts, plain = self.dish(part("Cashew nuts", "50"), name="Korma"), self.dish(part("Cucumber", "2", "piece"), name="Salad", cook_minutes="")
        self.plan(kheer, "2027-01-31")  # takes half a litre of the milk before the party
        page = self.send("save_party", party(guests=[{"name": "Synthetic guest", "diet": "vegan", "allergies": "nuts"}], budget="1000", costs=[{"name": "Flowers", "amount": "300.50"}, {"name": "Gas", "amount": "900"}]))
        event = page["plan"]["parties"][0]
        self.assertEqual(sorted(row["name"] for row in event["cannot"]), ["Kheer", "Korma"])
        self.assertEqual((event["spent_text"], event["left_text"], event["over"]), ("₹1,200.50", "₹200.50 over the budget", True))
        refused = self.send("party_menu", {"id": event["id"], "menu": [nuts]}, status=400)["detail"]
        self.assertEqual(refused, "Korma cannot be on this menu: Synthetic guest must not have nuts (in Cashew nuts).")
        self.send("save_party", {"id": event["id"], **party(budget="1200.50")})
        event = self.send("party_menu", {"id": event["id"], "menu": [kheer, rice, plain, kheer]})["plan"]["parties"][0]
        # Twice the servings: milk 1000 ml, spice 1 tsp x 1.75; half a litre of milk is left after Sunday
        self.assertEqual({row["name"]: row["amount"] for row in event["buy"]}, {"Milk": "500 ml", "Cardamom": "1.75 tsp", "Rice": "800 g", "Cucumber": "4 pieces"})
        self.assertEqual([(step["at"], step["text"]) for step in event["steps"]], [("19:10", "Prepare Kheer"), ("19:20", "Start cooking Kheer"), ("19:25", "Prepare Rice"), ("19:40", "Start cooking Rice"), ("20:00", "Serve")])
        self.assertEqual((event["untimed"], event["left_text"]), (["Salad"], "₹1,200.50 left"))
        self.assertEqual(self.buy({"plan": {"buy": page["plan"]["buy"]}}), {"Cardamom": "1 tsp"})

    def test_one_person_prepares_dishes_in_turn_even_across_midnight(self):
        dishes = [{"name": name, "prep_minutes": prep, "cook_minutes": cook} for name, prep, cook in (("A", 30, 60), ("B", 30, 60), ("C", 20, 0), ("D", "", 5))]
        steps, untimed = meals._timeline({"on": "2027-02-01", "at": "01:00"}, dishes)
        self.assertEqual([(step["on"], step["at"], step["text"]) for step in steps], [("2027-01-31", "23:00", "Prepare B"), ("2027-01-31", "23:30", "Prepare A"), ("2027-02-01", "00:00", "Start cooking A"),
                                                                                      ("2027-02-01", "00:00", "Start cooking B"), ("2027-02-01", "00:40", "Prepare C"), ("2027-02-01", "01:00", "Serve")])
        self.assertEqual(untimed, ["D"])

    def test_guests_details_are_deleted_the_day_after_and_never_put_in_a_notice(self):
        self.send("save_party", party(guests=[{"name": "Synthetic secret guest", "diet": "", "allergies": "nuts"}]))
        self.assertNotIn("secret", str(task_bots.household(self.owner, date(2027, 2, 1))))
        self.assertEqual(len(household.load(self.owner)["parties"]), 1)
        task_bots.household(self.owner, date(2027, 2, 2))
        self.assertEqual(household.load(self.owner)["parties"], {})

    def test_bad_fields_and_other_people_change_nothing(self):
        dish = self.dish()
        meal = self.plan(dish)["plan"]["days"][0]["meals"][0]["id"]
        self.send("save_party", party()); event = next(iter(household.load(self.owner)["parties"]))
        before = household.load(self.owner)
        guest = {"name": "G", "diet": "", "allergies": ""}
        for action, fields in (("plan_meal", {"on": "2027-01-29", "recipe": dish, "servings": "2"}), ("plan_meal", {"on": "2027-02-13", "recipe": dish, "servings": "2"}), ("plan_meal", {"on": "2027-01-31", "recipe": "none", "servings": "2"}),
                               ("plan_meal", {"on": "2027-01-31", "recipe": [dish], "servings": "2"}), ("plan_meal", {"on": "2027-01-31", "recipe": dish, "servings": "0"}), ("plan_meal", {"on": "2027-02-30", "recipe": dish, "servings": "2"}),
                               ("spare", {"percent": "11"}), ("spare", {"percent": 10}), ("drop_meal", {}), ("drop_meal", {"id": "x"}), ("shop_plan", {"until": "soon"}), ("shop_plan", {}),
                               ("save_party", party(on="2027-01-29")), ("save_party", party(at="25:00")), ("save_party", party(people="0")), ("save_party", party(people="1", guests=[guest, guest])), ("save_party", party(budget="-5")),
                               ("save_party", party(currency="XXX")), ("save_party", party(currency=["INR"])), ("save_party", party(guests=[{**guest, "diet": "stones"}])), ("save_party", party(guests=["G"])), ("save_party", party(guests=[guest] * 21, people="50")),
                               ("save_party", party(costs=[{"name": "", "amount": "1"}])), ("save_party", {**party(), "owner": 1}), ("party_menu", {"id": event, "menu": ["x"]}), ("party_menu", {"id": event, "menu": [[]]}), ("remove_party", {"id": meal})):
            with self.subTest(action=action, fields=fields):
                self.send(action, fields, status=400)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get("/api/ai/kitchen/").json()["plan"]["parties"], [])
        for action, fields in (("drop_meal", {"id": meal}), ("remove_party", {"id": event}), ("party_menu", {"id": event, "menu": []}), ("save_party", {"id": event, **party()}), ("plan_meal", {"on": "2027-01-31", "recipe": dish, "servings": "2"})):
            self.send(action, fields, status=400)
        self.assertEqual(household.load(self.owner), before)
        with patch.dict(meals.LIMITS, meals=1, parties=1):
            self.client.force_login(self.owner)
            self.plan(dish, status=400); self.send("save_party", party(), status=400)

    def test_full_lists_open_in_seconds_and_fit(self):
        food = {"name": "", "quantity": "1", "unit": "kg", "place": "", "best_before": "2027-02-01", "opened_on": "", "low_at": "", "history": []}
        with household.editing(self.owner) as data:
            data["pantry"] = {str(n): {**food, "name": f"Synthetic food number {n}"} for n in range(kitchen.LIMITS["pantry"])}
            data["recipes"] = {str(n): kitchen._recipe(recipe(*[part(f"Synthetic missing {n} {m}", "1") for m in range(40)], name=f"Dish {n}")) for n in range(kitchen.LIMITS["recipes"])}
            data["plan"] = {"meals": {str(n): {"on": "2027-02-05", "recipe": str(n), "servings": 5, "cooked": False} for n in range(meals.LIMITS["meals"])}}
            guests = [{"name": f"Guest {n}", "diet": "vegan", "allergies": f"shellfish{n}, sesame"} for n in range(meals.LIMITS["guests"])]
            data["parties"] = {str(n): {**party(people=50), "guests": guests, "menu": [str(m) for m in range(meals.LIMITS["menu"])]} for n in range(meals.LIMITS["parties"])}
        started = perf_counter()
        page = kitchen.page(self.owner, TODAY)
        self.assertLess(perf_counter() - started, 8)
        self.assertEqual((len(page["plan"]["parties"]), page["plan"]["buy"][0]["amount"]), (5, "67 g"))


for name in [name for name in dir(_Kitchen) if name.startswith("test_") and name not in FoodTests.__dict__]:
    setattr(FoodTests, name, None)
del _Kitchen, name
