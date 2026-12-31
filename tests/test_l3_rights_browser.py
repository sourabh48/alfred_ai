"""The Rights and safety page: a complaint and its letter, a recall, a leaked password and the schemes. Both themes, wide and phone width."""
import hashlib
import json
from unittest.mock import patch

from alfred_ai.services.public_http import PublicResponse
from apps.ml_engine.services import breach, household, recalls
from tests import test_l3_know_browser as know
from tests.test_household import thing
from tests.test_l3_rights import notice

SECRET = "synthetic-leaked-word"


class RightsBrowserTests(know.KnowledgeBrowserTests):
    def setUp(self):
        super().setUp()
        household.change(self.owner, "save_thing", {**thing(name="Synthetic fridge", bought_on="2025-06-01", ends_on="2026-06-01", ending="warranty"), "brand": "Synthco", "model": "SY-1", "serial": "", "price": "25000", "currency": "INR", "document": ""}, 0)
        self.login()
        self.browser.get(self.live_server_url + "/rights/")
        self.wait.until(lambda _: "No complaints." in self.text("complaintList"))

    def choose(self, element):
        self.browser.execute_script("const e=document.getElementById(arguments[0]); e.selectedIndex=1; e.dispatchEvent(new Event('change',{bubbles:true}))", element)

    def test_a_complaint_and_its_letter(self):
        self.memory_click("#complaintSummary")
        self.choose("complaintThing")
        self.fill(complaintSeller="Synthetic <i>Shop</i>", complaintProblem="It stopped cooling", complaintHappened="2026-02-10")
        self.memory_click("#evidence-bill")
        self.memory_click("#complaintForm button[type=submit]")
        self.wait.until(lambda _: "Synthetic fridge, Synthetic <i>Shop</i>" in self.text("complaintList"))
        self.assertIn("Bought on 1 June 2025.", self.text("complaintList"))
        self.memory_click('[data-act="write_letter"]')
        self.wait.until(lambda _: "The draft is ready" in self.text("rightsStatus"))
        self.memory_click('[data-act="edit"]')
        self.assertIn("I bought Synthetic fridge Synthco SY-1", self.browser.execute_script("return document.getElementById('complaintLetter').value"))
        self.look("rights-complaints", "complaintList", "complaintForm")
        self.browser.get(self.live_server_url + self.browser.execute_script("return document.querySelector('a[href^=\"/rights/letter/\"]').getAttribute('href')"))
        self.assertIn("The customer care or grievance officer\nSynthetic <i>Shop</i>", self.browser.find_element(self.By.TAG_NAME, "main").text)
        self.browser.save_screenshot(str(self.artifacts / "rights-letter.png"))

    def test_a_recall_and_a_leaked_password(self):
        code = hashlib.sha1(SECRET.encode()).hexdigest().upper()
        self.enterContext(patch.object(recalls, "request", return_value=PublicResponse(json.dumps([notice(Title="Synthco Recalls <b>Fridges</b>")]).encode(), "application/json")))
        asked = self.enterContext(patch.object(breach, "request", return_value=PublicResponse(f"{code[5:]}:1234\r\n{'0' * 35}:0".encode(), "text/plain")))
        self.choose("recallThing")
        self.memory_click("#recallForm button[type=submit]")
        self.wait.until(lambda _: "Synthco Recalls <b>Fridges</b>" in self.text("recallResult"))
        self.assertIn("also names your model", self.text("recallResult"))
        self.assertIn("not available for India", self.text("recallResult"))

        self.browser.execute_script("window.sentBodies=[]; const real=window.fetch; window.fetch=(url, options)=>{ sentBodies.push(String(url)+(options?.body||'')); return real(url, options); }")
        self.fill(leakPassword=SECRET)
        self.memory_click("#leakForm button[type=submit]")
        self.wait.until(lambda _: "in known leaks, 1,234 times" in self.text("leakResult"))
        sent = self.browser.execute_script("return sentBodies.join(' ')")
        self.assertIn(code[:5], sent)
        self.assertNotIn(SECRET, sent)
        self.assertNotIn(code[5:], sent)
        self.assertTrue(asked.call_args.args[1].endswith("/range/" + code[:5]))
        self.assertEqual(self.browser.execute_script("return document.getElementById('leakPassword').value"), "")
        self.fill(leakPassword="another synthetic word")
        self.memory_click("#leakForm button[type=submit]")
        self.wait.until(lambda _: "That does not make it strong or safe" in self.text("leakResult"))
        self.look("rights-checks", "recallResult", "recallForm", "leakForm", "leakResult")

    def test_the_schemes(self):
        self.browser.execute_script("document.querySelectorAll('details').forEach(e => e.open = true)")
        self.fill(schemeBorn="1990-01-01")
        self.browser.execute_script("document.getElementById('scheme-account').value='yes'")
        self.memory_click("#schemeForm button[type=submit]")
        self.wait.until(lambda _: "You may qualify" in self.text("schemeResult"))
        self.assertIn("read on 31 Dec 2026", self.text("schemeResult"))
        self.look("rights-schemes", "schemeResult", "schemeForm")


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(RightsBrowserTests)


for _name in dir(know.KnowledgeBrowserTests):  # only the page helpers are wanted, not every test a second time
    if _name.startswith("test"):
        setattr(RightsBrowserTests, _name, None)
