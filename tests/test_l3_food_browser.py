"""Week plan and guests (L3-PLAN, L3-GUESTS) on the real kitchen page. Synthetic food and people."""
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import override_settings
from django.utils import timezone

from apps.ml_engine.services import household, kitchen
from apps.ml_engine.services.chat_reminders import listing_raw
from tests import test_user_data_browser as pages
from tests.test_kitchen import item, part, recipe


class L3Pages(pages.UserDataBrowserTests):
    """Shared by the L3 page tests: a private vault, form filling and the four accessibility views."""

    def setUp(self):
        super().setUp()
        root = self.enterContext(TemporaryDirectory(prefix="alfred-browser-l3-", ignore_cleanup_errors=True))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(Path(root) / "vault")))
        self.addCleanup(self.browser.execute_cdp_cmd, "Emulation.clearDeviceMetricsOverride", {})
        self.owner, self.today = self.scenario["user"], timezone.localdate()

    def save(self, service, action, fields):
        service.change(self.owner, action, fields, household.load(self.owner)["revision"])

    def open(self, path):
        self.browser.get(self.live_server_url + path)
        self.settle_page()

    def fill(self, **values):
        for element, value in values.items():
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, element))
            self.browser.execute_script("const e=document.getElementById(arguments[0]); e.value=arguments[1]; e.dispatchEvent(new Event('change',{bubbles:true}))", element, value)

    def shows(self, element, text):
        self.wait.until(lambda _: text in self.text(element))

    def audit(self, name):
        """Nothing wider than the screen and no accessibility fault, on a computer and a phone, light and dark."""
        axe = (Path(__file__).resolve().parents[1] / "artifacts/tools/package/axe.min.js").read_text(encoding="utf-8")
        self.browser.execute_script("document.querySelectorAll('main details').forEach(box=>box.open=true)")
        self.browser.execute_script(axe)
        for width in (1440, 390):
            self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", dict(width=width, height=4200, deviceScaleFactor=1, mobile=False))
            for theme in ("light", "dark"):
                self.browser.execute_script("document.documentElement.dataset.theme=arguments[0]", theme)
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                found = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations.map(v=>[v.id,v.nodes.map(n=>n.target.join(' ')+' '+n.failureSummary)])))")
                self.assertEqual(found, [], (width, theme))
                self.assertFalse(self.browser.execute_script("return document.documentElement.scrollWidth > innerWidth"), (width, theme))
                self.browser.save_screenshot(str(self.artifacts / f"{name}-{width}-{theme}.png"))
        self.browser.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})


class FoodBrowserTests(L3Pages):
    def test_a_week_plan_is_made_bought_for_and_cooked(self):
        with household.editing(self.owner) as data:
            data["card"] = {"allergies": "Peanuts"}
        self.save(kitchen, "save_item", item(name="Milk", quantity="1", best_before=(self.today + timedelta(days=3)).isoformat()))
        self.save(kitchen, "save_recipe", recipe(part("Milk", "750", "ml"), part("Rice", "100"), name="Synthetic <b>kheer</b>", prep_minutes="10"))
        self.save(kitchen, "save_recipe", recipe(part("Peanut oil", "1", "tbsp"), name="Fry"))
        self.login()
        self.open("/household/kitchen/#tab-week-plan")
        self.shows("planDays", "Nothing planned yet.")
        self.shows("ideasLeftOut", "Left out: Fry, peanuts (in Peanut oil).")
        self.memory_click('#ideasList [data-act="idea"]')
        self.memory_click("#planForm button[type=submit]")
        self.shows("planDays", "Synthetic <b>kheer</b>")  # shown as text, never markup
        self.shows("buyList", "Rice: 100 g")
        self.fill(planServings="8", planOn=(self.today + timedelta(days=1)).isoformat())
        self.memory_click("#planForm button[type=submit]")
        self.shows("buyList", "Milk: 1.25 litres")  # 750 + 1500 ml, less the litre that is there
        self.memory_click("#buyAdd")
        self.wait.until(lambda _: sorted(row["text"] for row in listing_raw(self.owner).values()) == ["Milk (1.25 litres)", "Rice (300 g)"])
        self.shows("buyList", "On your shopping list")
        self.audit("week-plan")
        self.memory_click('#planDays [data-act="meal-cooked"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "cookedForm").is_displayed())
        self.assertEqual(next(iter(household.load(self.owner)["pantry"].values()))["quantity"], "1")  # asking takes nothing
        self.memory_click("#cookedForm button[type=submit]")
        self.wait.until(lambda _: next(iter(household.load(self.owner)["pantry"].values()))["quantity"] == "0.25")
        self.open("/household/kitchen/#tab-week-plan")
        self.shows("planDays", "Cooked")

    def test_a_dinner_for_guests_keeps_the_wrong_dish_off_the_menu(self):
        self.save(kitchen, "save_recipe", recipe(part("Rice", "200"), name="Rice", prep_minutes="10", cook_minutes="20"))
        self.save(kitchen, "save_recipe", recipe(part("Cashew nuts", "50"), name="Korma"))
        self.login()
        self.open("/household/kitchen/#tab-guests")
        self.memory_click("#partySummary")
        self.fill(partyName="Synthetic dinner", partyOn=(self.today + timedelta(days=2)).isoformat(), partyAt="20:00", partyPeople="8", partyBudget="500")
        self.memory_click("#guestAdd"); self.memory_click("#costAdd")
        self.browser.execute_script("""const put=(box,values)=>Object.entries(values).forEach(([name,value])=>{document.querySelector(`#${box} [data-field=${name}]`).value=value});
            put('partyGuests',{name:'Synthetic guest',allergies:'nuts'}); put('partyCosts',{name:'Flowers',amount:'650'});""")
        self.memory_click("#partyForm button[type=submit]")
        self.shows("partyList", "₹150.00 over the budget")
        self.browser.execute_script("document.querySelector('#partyList details').open=true")
        self.assertIn("Not offered: Korma (Synthetic guest must not have nuts (in Cashew nuts)).", self.text("partyList"))
        self.memory_click("#partyList input[type=checkbox]")
        self.memory_click("#partyList form button[type=submit]")
        self.shows("partyList", "What to buy: 1")
        self.audit("guests")
        self.assertIn("Rice: 400 g", self.text("partyList"))
        self.assertIn("19:30 Prepare Rice (10 min)", self.text("partyList"))
        self.memory_click('#partyList [data-meal="party-shop"]')
        self.wait.until(lambda _: [row["text"] for row in listing_raw(self.owner).values()] == ["Rice (400 g)"])
        for _ in range(2):
            self.memory_click('#partyList [data-act="party-drop"]')
        self.shows("partyList", "No event yet.")
        self.assertEqual(household.load(self.owner)["parties"], {})


for name in [name for name in dir(pages.UserDataBrowserTests) if name.startswith("test_")]:
    setattr(L3Pages, name, None)
del name


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(FoodBrowserTests)
