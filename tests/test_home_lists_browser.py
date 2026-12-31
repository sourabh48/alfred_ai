"""3.0 home lists on the real page. Synthetic entries only."""
from django.utils import timezone

from tests import test_user_data_browser as pages


class HomeListsBrowserTests(pages.UserDataBrowserTests):
    def run_js(self, script, *args):
        return self.browser.execute_script(script, *args)

    def body(self):
        return self.run_js("return document.getElementById('listCard').innerText")

    def test_add_record_take_back_and_switch_lists(self):
        self.login()
        self.browser.get(self.live_server_url + "/household/lists/#staff")
        self.settle_page()
        self.wait.until(lambda _: "Home staff" in self.body())
        self.run_js("document.getElementById('rowBox').open = true; const f = document.getElementById('rowForm'); f.elements.name.value = 'Synthetic worker'; f.elements.amount.value = '8000'; f.elements.upi.value = 'synthetic@bank'; f.requestSubmit();")
        self.wait.until(lambda _: "Nothing to pay" in self.body())
        self.run_js("document.querySelector('[data-act=log][data-kind=month]').click()")
        self.assertEqual(self.run_js("const f = document.getElementById('logForm').elements; return [f.on.value, f.amount.value]"), [timezone.localdate().isoformat(), "8000.00"])
        self.run_js("document.getElementById('logForm').requestSubmit()")
        self.wait.until(lambda _: "Still to pay ₹8,000.00" in self.body())
        self.run_js("document.querySelector('[data-act=pay]').click()")
        self.wait.until(lambda _: self.run_js("return Boolean(document.querySelector('#listExtra svg'))"))
        self.run_js("document.querySelector('[data-act=unlog]').click()")
        self.wait.until(lambda _: "Nothing to pay" in self.body())
        self.assertTrue(self.run_js("return document.getElementById('listExtra').hidden"))
        from django.contrib.auth import get_user_model
        from apps.family.models import FamilyAccountLink
        from apps.ml_engine.services import home_lists, household
        relative = get_user_model().objects.create_user("synthetic-relative")
        FamilyAccountLink.objects.create(created_by=relative, linked_user=self.scenario["user"], status="accepted", expires_at=timezone.now())
        values = {spec["name"]: spec["start"] for spec in home_lists.LISTS["staff"]["fields"]}
        home_lists.change(relative, "save", {"list": "staff", "values": {**values, "name": "<i>Synthetic gardener</i>", "amount": "900.00"}}, household.load(relative)["revision"])
        home_lists.change(relative, "share", {"list": "staff", "on": True}, household.load(relative)["revision"])
        self.browser.refresh()
        self.wait.until(lambda _: "<i>Synthetic gardener</i>" in self.text("listFamily"))
        self.assertEqual(self.run_js("return document.querySelectorAll('#listFamily button').length"), 0)
        self.run_js("document.getElementById('listShareOn').click()")
        self.wait.until(lambda _: "Your family can read this list now." in self.text("listsStatus"))
        self.assertIn("staff", household.load(self.scenario["user"])["sharing"])
        for width in (1440, 390):
            self.browser.set_window_size(width, 1000)
            self.assertLessEqual(self.run_js("return document.documentElement.scrollWidth - document.documentElement.clientWidth"), 1)
            self.browser.save_screenshot(f"artifacts/browser/home-lists-{width}.png")
        self.run_js("location.hash = 'habits'")
        self.wait.until(lambda _: "Habits and learning" in self.body())
        self.run_js("document.getElementById('rowBox').open = true; const f = document.getElementById('rowForm'); f.elements.name.value = '<b>Read</b>'; f.requestSubmit();")
        self.wait.until(lambda _: "<b>Read</b>" in self.body())  # shown as typed, never as markup
        self.run_js("document.querySelector('[data-act=log]').click()")
        self.wait.until(lambda _: "Last done" in self.body())
        for _ in range(2):
            self.run_js("document.querySelector('[data-act=remove]').click()")
        self.wait.until(lambda _: "Nothing here yet" in self.body())


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(HomeListsBrowserTests)


for _name in dir(pages.UserDataBrowserTests):  # only the page helpers are wanted, not every test a second time
    if _name.startswith("test"):
        setattr(HomeListsBrowserTests, _name, None)
