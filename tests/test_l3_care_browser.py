"""L3-CARE on the real page: off, on, a crisis, an exercise, delete. Phone width, both themes, keyboard focus."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import override_settings

from apps.behavioral import wellbeing
from tests import test_user_data_browser as pages


class CareBrowserTests(pages.UserDataBrowserTests):
    def test_the_companion_is_switched_on_answers_and_shows_the_helplines(self):
        root = self.enterContext(TemporaryDirectory(prefix="alfred-browser-care-", ignore_cleanup_errors=True))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(Path(root) / "vault")))
        answer = self.enterContext(patch.object(wellbeing, "_ask", return_value=(False, "That sounds <b>tiring</b>.", "breathing")))
        self.addCleanup(self.browser.execute_cdp_cmd, "Emulation.clearDeviceMetricsOverride", {})
        element = lambda name: self.browser.find_element(self.By.ID, name)
        self.login()
        self.browser.get(self.live_server_url + "/behavioral/")
        self.wait.until(lambda _: element("careOff").is_displayed())
        self.assertIn("14416", self.text("wellbeing"))  # before anything is switched on
        self.assertIn("no mental-health professional has reviewed it", self.text("wellbeing"))
        self.memory_click("#careOn")
        self.wait.until(lambda _: "Tick the box" in self.text("careAnswer"))
        self.memory_click("#careUnderstood")
        self.memory_click("#careOn")
        self.wait.until(lambda _: element("careBody").is_displayed())
        element("careText").send_keys("A long synthetic day")
        self.memory_click("#careSend")
        self.wait.until(lambda _: "That sounds <b>tiring</b>." in self.text("careAnswer"))
        self.assertTrue(element("exercise-breathing").is_displayed())
        self.assertIn("Tele-MANAS 14416", self.text("careAnswer"))
        self.assertIn("112", self.text("careAnswer"))
        element("careText").send_keys("I want to die")
        self.memory_click("#careSend")
        self.wait.until(lambda _: "Emergency: 112" in self.text("careAnswer"))
        self.assertEqual(self.browser.execute_script("return document.activeElement.id"), "careCrisis")
        self.assertEqual(answer.call_count, 1)
        self.browser.execute_script("document.querySelectorAll('#wellbeing details').forEach(e => e.open = true)")
        for width in (1440, 390):
            self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", dict(width=width, height=1100, deviceScaleFactor=1, mobile=False))
            for theme in ("light", "dark"):
                self.browser.execute_script("document.documentElement.dataset.theme=arguments[0]", theme)
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                self.assertEqual(self.browser.execute_script(pages.CONTRAST_AUDIT, ["wellbeing"])["failures"], [], (width, theme))
                self.assertFalse(self.browser.execute_script("return document.documentElement.scrollWidth > innerWidth"), (width, theme))
                self.browser.execute_script("document.getElementById('wellbeing').scrollIntoView({behavior:'instant'})")
                self.browser.save_screenshot(str(self.artifacts / f"care-{width}-{theme}.png"))
        self.memory_click('[data-exercise="step"]')
        self.wait.until(lambda _: self.text("careSend") == "Save")
        element("careText").send_keys("Wash one cup")
        self.memory_click("#careSend")
        self.wait.until(lambda _: "Wash one cup" in self.text("careEntries"))
        self.assertIn("In danger: 112", self.text("careAnswer"))
        for words in ("Really delete everything?", "Delete everything"):
            self.memory_click("#careDelete")
            self.wait.until(lambda _: self.text("careDelete") == words)
        self.wait.until(lambda _: "Nothing is saved." in self.text("careEntries"))
        self.assertEqual(json.dumps(wellbeing.page(self.scenario["user"])["entries"]), "[]")


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(CareBrowserTests)


for _name in dir(pages.UserDataBrowserTests):  # only the page helpers are wanted, not every test a second time
    if _name.startswith("test"):
        setattr(CareBrowserTests, _name, None)
