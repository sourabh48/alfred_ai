"""ALFRED 3.0 life (L3-LIFE): the home before a trip, and events the person makes. Synthetic food, trips and costs."""
from datetime import date
from unittest.mock import patch

from apps.budgets.models import SavingsGoal
from apps.ml_engine.services import household, kitchen, life_events, meals, task_bots
from apps.ml_engine.services.everyday import add_to_list
from apps.mobility.models import TravelPlan
from tests.test_household import thing
from tests.test_kitchen import item, part, recipe
from tests.test_l3_shopping import VaultCase

TODAY = date(2027, 2, 25)


class BeforeTripTests(VaultCase):
    today = TODAY

    def setUp(self):
        super().setUp()
        self.trip = TravelPlan.objects.create(user=self.owner, title="Synthetic coast", destination="Synthetic town", status="planned", start_date=date(2027, 2, 27), end_date=date(2027, 3, 2),
                                              itinerary={"packing": ["Rain jacket", "Synthetic torch", "Sun cream"]})

    def keep(self, service, action, fields):
        service.change(self.owner, action, fields, household.load(self.owner)["revision"])

    def read(self, status=200):
        response = self.client.get(f"/api/ai/before-trip/{self.trip.pk}/")
        self.assertEqual(response.status_code, status)
        return response.json()

    def test_food_that_ends_by_the_last_day_is_used_first(self):
        for name, best in (("Milk", "2027-02-26"), ("Curd", "2027-03-02"), ("Paneer", "2027-03-03"), ("Bread", "2027-02-24"), ("Rice", ""), ("Cream", "2027-03-01")):
            self.keep(kitchen, "save_item", item(name=name, quantity="0" if name == "Cream" else "2", unit="packet", best_before=best))
        self.keep(kitchen, "save_recipe", recipe(part("Curd", "1", "packet"), part("Milk", "1", "packet"), name="Synthetic kadhi"))
        self.keep(kitchen, "save_recipe", recipe(part("Milk", "1", "packet"), part("Peanut", "10"), name="Peanut shake"))
        self.keep(kitchen, "save_recipe", recipe(part("Paneer", "1", "packet"), name="Keeps"))
        with household.editing(self.owner) as data:
            data["card"] = {"allergies": "peanuts"}
        found = self.read()
        self.assertEqual([(row["name"], row["when"]) for row in found["food"]], [("Bread", "past"), ("Milk", "before"), ("Curd", "away")])  # Paneer lasts one day longer; there is no cream
        self.assertEqual(found["food"][2]["text"], "2 packets, best before 02 Mar 2027")
        self.assertEqual((found["ideas"], found["undated"]), ([{"name": "Synthetic kadhi", "uses": ["Curd", "Milk"]}], 1))

    def test_what_not_to_buy_is_what_is_there_or_only_for_a_meal_while_away(self):
        self.keep(kitchen, "save_item", item(name="Milk", quantity="1", unit="l", best_before="2027-03-01"))
        self.keep(kitchen, "save_recipe", recipe(part("Prawns", "200"), part("Onion", "2", "piece"), name="Curry"))
        self.keep(kitchen, "save_recipe", recipe(part("Onion", "2", "piece"), name="Salad"))
        ids = {row["name"]: key for key, row in household.load(self.owner)["recipes"].items()}
        for name, on in (("Curry", "2027-02-27"), ("Salad", "2027-03-03")):
            self.keep(kitchen, "plan_meal", {"on": on, "recipe": ids[name], "servings": "4"})
        add_to_list(self.owner, "shopping", ["Milk", "Prawns (200 g)", "Onions", "Soap"])
        found = self.read()
        self.assertEqual({row["name"]: row["why"] for row in found["skip"]}, {"Milk": "you still have 1 litre, best before 01 Mar 2027", "Prawns (200 g)": "only for a meal planned while you are away"})
        self.assertEqual(found["meals"], [{"on": "2027-02-27", "name": "Curry"}])

    def test_packing_things_already_at_home_are_shown_only_here(self):
        self.keep(household, "save_thing", thing(name="Torch", place="Blue box"))
        self.keep(household, "save_thing", thing(name="Creamer", place="Kitchen"))
        found = self.read()
        self.assertEqual(found["pack"], [{"name": "Synthetic torch", "things": [{"name": "Torch", "place": "Blue box"}]}])
        self.assertNotIn("Blue box", str(task_bots.household(self.owner, TODAY)))
        tools = self.client.get(f"/api/mobility/travel-plans/{self.trip.pk}/tools/")
        self.assertNotIn("Blue box", tools.content.decode())

    def test_only_the_owners_coming_trip_with_both_dates(self):
        self.assertTrue(self.read()["show"])
        for change in ({"start_date": date(2027, 2, 24)}, {"end_date": None}, {"start_date": None}, {"status": "completed"}):
            with self.subTest(change=change):
                TravelPlan.objects.filter(pk=self.trip.pk).update(**{"start_date": date(2027, 2, 27), "end_date": date(2027, 3, 2), "status": "planned", **change})
                self.assertEqual(self.read(), {"show": False})
        self.client.force_login(self.other)
        self.read(404)
        self.client.logout()
        self.assertIn(self.client.get(f"/api/ai/before-trip/{self.trip.pk}/").status_code, (401, 403))


class LifeEventTests(VaultCase):
    url, today = "/api/ai/events/", date(2027, 1, 31)

    def event(self, **fields):
        return {"kind": "moving", "name": "Synthetic move", "on": "2027-06-30", "currency": "INR", "goal": "", **fields}

    def test_costs_are_added_up_and_compared_with_the_linked_goal(self):
        goal = SavingsGoal.objects.create(user=self.owner, name="Move fund", target_amount="50000", saved_amount="10000")
        identity = self.send("save_event", self.event(goal=str(goal.pk)))["events"][0]["id"]
        self.assertEqual(self.client.get(self.url).json()["events"][0]["saving"], "Your goal Move fund has ₹10,000.00 saved. Add costs to compare.")
        self.send("add_cost", {"id": identity, "name": "Truck", "amount": "20,000.50"})
        row = self.send("add_cost", {"id": identity, "name": "Deposit", "amount": "40000"})["events"][0]
        # 60000.50 - 10000 = 50000.50 over five months (31 January to 30 June) = 10000.10
        self.assertEqual((row["total"], row["days"]), ("₹60,000.50", 150))
        self.assertEqual(row["saving"], "Your goal Move fund has ₹10,000.00 saved: ₹50,000.50 still to save, ₹10,000.10 a month until 30 Jun 2027. The goal itself is set to ₹50,000.00.")
        row = self.send("add_cost", {"id": identity, "name": "Painter", "amount": ""})["events"][0]
        self.assertEqual((row["total"], row["unknown"], row["costs"][2]["text"]), ("at least ₹60,000.50", ["Painter"], "not known"))
        self.assertIn("at least ₹50,000.50 still to save, at least ₹10,000.10 a month", row["saving"])
        SavingsGoal.objects.update(saved_amount="70000", target_amount="60000.50")
        self.assertEqual(self.client.get(self.url).json()["events"][0]["saving"], "Your goal Move fund has ₹70,000.00 saved: enough for the costs you know so far.")
        SavingsGoal.objects.update(currency="USD")
        self.assertIn("in another currency, so ALFRED does not compare them", self.client.get(self.url).json()["events"][0]["saving"])
        goal.refresh_from_db(); self.assertEqual(str(goal.saved_amount), "70000.00")
        goal.delete()
        self.assertEqual(self.client.get(self.url).json()["events"][0]["saving"], "The savings goal you linked is no longer there.")

    def test_the_checklist_keeps_its_order_and_what_is_done(self):
        identity = self.send("save_event", self.event(on=""))["events"][0]["id"]
        for text in ("Zebra boxes", "Address change"):
            row = self.send("add_step", {"id": identity, "text": text})["events"][0]
        row = self.send("set_step", {"id": identity, "step": row["steps"][1]["id"], "done": True})["events"][0]
        self.assertEqual([(step["text"], step["done"]) for step in row["steps"]], [("Zebra boxes", False), ("Address change", True)])
        row = self.send("save_event", {"id": identity, **self.event(name="New name", on="")})["events"][0]
        self.assertEqual((row["name"], row["days"], len(row["steps"])), ("New name", None, 2))
        self.assertEqual(len(self.send("remove_step", {"id": identity, "step": row["steps"][0]["id"]})["events"][0]["steps"]), 1)

    def test_an_event_is_never_offered_or_sent_as_a_notice(self):
        self.assertEqual(self.client.get(self.url).json()["events"], [])
        self.send("save_event", self.event(kind="child", name="Synthetic private", on="2027-01-31"))
        self.assertNotIn("Synthetic private", str(task_bots.household(self.owner, self.today)))

    def test_bad_fields_limits_and_other_people_change_nothing(self):
        mine, theirs = (SavingsGoal.objects.create(user=user, name="Goal", target_amount="1") for user in (self.owner, self.other))
        identity = self.send("save_event", self.event(goal=str(mine.pk)))["events"][0]["id"]
        row = self.send("add_cost", {"id": identity, "name": "Truck", "amount": "5"})["events"][0]
        step = self.send("add_step", {"id": identity, "text": "Pack"})["events"][0]["steps"][0]["id"]
        for action, fields in (("save_event", self.event(kind="birthday")), ("save_event", self.event(kind=["child"])), ("save_event", self.event(name="")), ("save_event", self.event(on="2027-02-29")), ("save_event", self.event(goal=str(theirs.pk))), ("save_event", self.event(goal=1)),
                               ("save_event", self.event(goal=str(mine.pk))), ("save_event", {"id": identity, **self.event(currency="USD")}), ("save_event", {**self.event(), "costs": []}), ("add_cost", {"id": identity, "name": "x", "amount": "-1"}), ("add_cost", {"id": identity, "name": "", "amount": "1"}),
                               ("add_cost", {"id": identity, "name": "x"}), ("remove_cost", {"id": identity, "cost": step}), ("remove_cost", {"id": identity, "cost": ["x"]}), ("set_step", {"id": identity, "step": step, "done": "yes"}), ("set_step", {"id": identity, "step": "x", "done": True}), ("add_step", {"id": identity, "text": "x" * 161}),
                               ("remove_event", {"id": "x"}), ("remove_event", {"id": identity, "x": 1}), ("guess", {})):
            with self.subTest(action=action, fields=fields):
                self.send(action, fields, status=400)
        self.send("remove_event", {"id": identity}, status=409, revision=0)
        before = household.load(self.owner)
        with patch.dict(life_events.LIMITS, events=1, costs=1, steps=1):
            self.send("save_event", self.event(), status=400); self.send("add_cost", {"id": identity, "name": "x", "amount": ""}, status=400); self.send("add_step", {"id": identity, "text": "x"}, status=400)
        self.client.force_login(self.other)
        found = self.client.get(self.url).json()
        self.assertEqual((found["events"], [goal["id"] for goal in found["goals"]]), ([], [str(theirs.pk)]))
        for action, fields in (("remove_event", {"id": identity}), ("add_step", {"id": identity, "text": "x"}), ("remove_cost", {"id": identity, "cost": row["costs"][0]["id"]})):
            self.send(action, fields, status=400)
        self.assertEqual(household.load(self.owner), before)
        self.client.logout()
        self.assertIn(self.client.get(self.url).status_code, (401, 403))
        self.client.force_login(self.owner)
        self.assertEqual(self.send("remove_event", {"id": identity})["events"], [])

    def test_every_list_of_this_group_at_its_limit_fits_together(self):
        words, line = "x" * 60, {"id": "x" * 12, "name": "x" * 80, "amount": "999999999999.00"}
        with household.editing(self.owner) as data:
            data["events"] = {str(n): {**self.event(name="x" * 80), "costs": [line] * 40, "steps": [{"id": "x" * 12, "text": "x" * 160, "done": False}] * 40} for n in range(20)}
            data["commutes"] = {str(n): {"name": words, "vehicle": "1", "km": "10", "times": 20, "minutes": 30, "tolls": "1.00", "parking": "1.00", "wear": "1", "currency": "INR",
                                         "fares": {str(m): {"mode": "bus", "fare": "1.00", "per": "ride", "on": "2027-01-01", "source": "x" * 100, "minutes": 5} for m in range(8)}} for n in range(20)}
            data["buys"] = {str(n): {"name": words, "why": "need", "target": "", "currency": "INR", "options": {str(m): {"name": "x" * 80, "delivery": "0.00", "warranty": "0.00", "warranty_months": 5, "life_years": 5, "added": f"2027-01-01T0{m}:00"} for m in range(6)},
                                     "prices": {str(m): {"option": "0", "on": "2027-01-01", "price": "999999999999.00", "source": "x" * 100, "trust": "record", "ref": "x" * 40, "added": "2027-01-01T00:00:00.000000"} for m in range(60)}} for n in range(40)}
            data["parties"] = {str(n): {"name": words, "on": "2027-02-01", "at": "20:00", "people": 100, "guests": [{"name": words, "diet": "", "allergies": "x" * 200}] * meals.LIMITS["guests"], "menu": [], "budget": "", "currency": "INR", "costs": []} for n in range(meals.LIMITS["parties"])}
        self.assertEqual(len(self.client.get(self.url).json()["events"]), 20)
