"""L3-LIFE on the real Travel and Budgets pages. Synthetic food, trips and costs."""
from datetime import timedelta

from apps.budgets.models import SavingsGoal
from apps.ml_engine.services import household, kitchen
from apps.ml_engine.services.everyday import add_to_list
from apps.mobility.models import TravelPlan
from apps.mobility.services.travel_conversation import new_session
from tests.test_household import thing
from tests.test_kitchen import item
from tests.test_l3_food_browser import L3Pages


class LifeBrowserTests(L3Pages):
    def test_the_home_before_a_trip_is_shown_with_that_trip_only(self):
        day = lambda n: self.today + timedelta(days=n)
        self.save(kitchen, "save_item", item(name="Curd <b>x</b>", quantity="1", unit="packet", best_before=day(4).isoformat()))
        self.save(household, "save_thing", thing(name="Torch", place="Blue <i>box</i>"))
        add_to_list(self.owner, "shopping", ["Curd <b>x</b>"])
        plan = TravelPlan.objects.create(user=self.owner, title="Synthetic coast", destination="Goa", status="planned", start_date=day(3), end_date=day(5), itinerary={"packing": ["Torch"]})
        over = TravelPlan.objects.create(user=self.owner, title="Synthetic past", destination="Goa", status="planned", start_date=day(-5), end_date=day(-3))
        self.login()
        self.open(f"/mobility/?session={new_session(self.owner, plan).pk}")
        self.shows("tripHomeBody", "Curd <b>x</b>: 1 packet, best before")
        for text in ("ends while you are away", "you still have 1 packet", "Torch: Torch, kept in Blue <i>box</i>"):
            self.assertIn(text, self.text("tripHomeBody"))
        self.audit("before-trip")
        self.browser.execute_script("window.TravelTripTools.show(arguments[0])", over.pk)
        self.wait.until(lambda _: "No bookings recorded" in self.text("tripBookingsList"))
        self.assert_hidden(self.By.ID, "tripHome")

    def test_an_event_is_made_costed_and_ticked_off(self):
        goal = SavingsGoal.objects.create(user=self.owner, name="Move fund", target_amount="50000", saved_amount="10000")
        self.login()
        self.open("/budgets/#tab-savings-goals")
        self.shows("eventList", "Nothing here yet.")
        self.memory_click("#eventSummary")
        self.wait.until(lambda _: "Move fund" in self.text("eventGoal"))
        self.fill(eventName="Synthetic <b>move</b>", eventGoal=str(goal.pk))
        self.memory_click("#eventForm button[type=submit]")
        self.shows("eventList", "Synthetic <b>move</b>")
        self.memory_click("#eventList summary")
        self.browser.execute_script("const f=document.querySelector('[data-add=add_cost]'); f.elements.name.value='Truck'; f.elements.amount.value='30000'; f.requestSubmit()")
        self.shows("eventList", "₹20,000.00 still to save")
        self.browser.execute_script("const f=document.querySelector('[data-add=add_step]'); f.elements.text.value='Pack <i>books</i>'; f.requestSubmit()")
        self.shows("eventList", "Pack <i>books</i>")
        self.assertTrue(self.browser.execute_script("return document.querySelector('#eventList details').open"))  # a change does not close it
        self.memory_click("#eventList [data-step]")
        self.shows("eventList", "1 of 1 done")
        self.audit("life-events")
        for _ in range(2):
            self.memory_click('#eventList [data-event="remove_event"]')
        self.shows("eventList", "Nothing here yet.")


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(LifeBrowserTests)
