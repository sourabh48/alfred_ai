"""The knowledge, publishing, consumer, safety and career parts of 3.0 on the real pages: both themes, wide and phone width."""
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import override_settings

from apps.ml_engine.services import household
from tests import test_user_data_browser as pages


class KnowledgeBrowserTests(pages.UserDataBrowserTests):
    def setUp(self):
        super().setUp()
        root = self.enterContext(TemporaryDirectory(prefix="alfred-browser-know-", ignore_cleanup_errors=True))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(Path(root) / "vault")))
        self.addCleanup(self.browser.execute_cdp_cmd, "Emulation.clearDeviceMetricsOverride", {})
        self.owner = self.scenario["user"]

    def fill(self, **values):
        for element, value in values.items():
            self.browser.execute_script("const e=document.getElementById(arguments[0]); e.value=arguments[1]; e.dispatchEvent(new Event('change',{bubbles:true}))", element, value)

    def look(self, name, *roots):
        for width in (1440, 390):
            self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", dict(width=width, height=1100, deviceScaleFactor=1, mobile=False))
            for theme in ("light", "dark"):
                self.browser.execute_script("document.documentElement.dataset.theme=arguments[0]", theme)
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                self.assertEqual(self.browser.execute_script(pages.CONTRAST_AUDIT, list(roots))["failures"], [], (width, theme))
                self.assertFalse(self.browser.execute_script("return document.documentElement.scrollWidth > innerWidth"), (width, theme))
                self.browser.execute_script("document.getElementById(arguments[0]).scrollIntoView({behavior:'instant'})", roots[0])
                self.browser.save_screenshot(str(self.artifacts / f"{name}-{width}-{theme}.png"))
        self.browser.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})

    def test_notes_link_to_each_other_and_an_article_reuses_them(self):
        self.login()
        self.browser.get(self.live_server_url + "/household/notes/")
        self.wait.until(lambda _: "No notes yet." in self.text("notesList"))
        self.browser.execute_script("document.getElementById('noteMore').open=true")
        self.fill(noteText="Compost needs air and time #garden", noteTitle="Compost", noteCollection="House", noteSource="Synthetic <b>Book</b>", noteSourceUrl="https://example.com/book")
        self.memory_click("#noteSave")
        self.wait.until(lambda _: "Synthetic <b>Book</b>" in self.text("notesList"))
        self.fill(noteText="See [[Compost]] and [[Worms]] #garden #soil")
        self.memory_click("#noteSave")
        self.wait.until(lambda _: "Links to: Compost, Worms (no note with this title yet)" in self.text("notesList"))
        self.assertIn("Linked from: See [[Compost]]", self.text("notesList"))
        self.browser.execute_script("document.getElementById('topicBox').open=true")
        self.assertIn("Tag, 2 notes. Together with", self.text("topicList"))
        self.assertGreater(self.browser.execute_script("return document.querySelector('#topicMap line').getBoundingClientRect().height"), 20)
        self.look("notes-topics", "topicBox", "notesList", "noteForm")
        self.memory_click('[data-topic="#soil"]')
        self.wait.until(lambda _: "Compost needs air" not in self.text("notesList"))
        self.memory_click("#notesList [data-note]")
        self.wait.until(lambda _: self.browser.execute_script("return document.activeElement.textContent").strip().startswith("Compost"))

        self.browser.get(self.live_server_url + "/publishing/")
        self.wait.until(lambda _: "Nothing planned yet." in self.text("planList"))
        self.memory_click("#articleFormTitle")
        self.fill(articleTitle="Why <i>compost</i>", articleIssue="Spring issue", articleDue="2026-02-28", articleBody='"Nobody ever wrote this" is a quote.')
        self.browser.execute_script("document.querySelectorAll('#articleNotes input').forEach(box => box.checked = true)")
        self.memory_click("#articleForm button[type=submit]")
        self.wait.until(lambda _: "0 of 1 quotes have a source" in self.text("planList"))
        self.assertIn("February 2026", self.text("planList"))
        self.memory_click('[data-act="copy"]')
        self.wait.until(lambda _: "not ready to copy" in self.text("deskStatus"))
        self.memory_click('[data-act="lay_out"]')
        self.wait.until(lambda _: "1 of 2 quotes have a source" in self.text("planList"))
        self.assertIn("AI-assisted draft", self.text("planList"))
        self.memory_click('[data-act="edit"]')
        self.look("publishing", "planList", "articleForm")
        self.fill(planBy="issue")
        self.wait.until(lambda _: "Spring issue" in self.text("planList", None).splitlines()[0])
        self.assertEqual(len(household.load(self.owner)["publish"]), 1)


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(KnowledgeBrowserTests)


for _name in dir(pages.UserDataBrowserTests):  # only the page helpers are wanted, not every test a second time
    if _name.startswith("test"):
        setattr(KnowledgeBrowserTests, _name, None)
