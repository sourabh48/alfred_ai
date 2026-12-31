"""ALFRED 3.0 recall, leaked password and scheme checks (L3-SAFE, L3-BREACH, L3-SCHEME). The network is faked; ages worked out by hand."""
import json
from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase

from alfred_ai.services.public_http import PublicHTTPError, PublicResponse
from apps.ml_engine.services import breach, household, recalls, schemes
from apps.ml_engine.services.chat_reminders import ReminderError
from tests.test_l3_law import ConsumerTests

ENDING = "A" * 35


def notice(**fields):
    return {"Title": "Synthco Recalls Fridges Due to Fire Hazard", "RecallDate": "2025-01-10T00:00:00", "Description": "Models SY-1.", "URL": "https://www.cpsc.gov/Recalls/2025/x", "Products": [{"Name": "Fridge", "Model": ""}],
            "Hazards": [{"Name": "Fire"}], "Remedies": [{"Name": "Refund"}], **fields}


class RecallAndBreachTests(ConsumerTests):
    def recall(self, answer, status=200, **details):
        thing = self.fridge(**details)
        with patch.object(recalls, "request", side_effect=answer if isinstance(answer, Exception) else None, return_value=PublicResponse(json.dumps(answer).encode() if not isinstance(answer, Exception) else b"", "application/json")) as sent:
            response = self.client.post("/api/ai/recalls/", {"thing": thing}, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content)
        return response.json(), sent

    def test_only_the_brand_is_sent_and_the_model_is_compared_here(self):
        found, sent = self.recall([notice(RecallDate="2026-05-01T00:00:00"), notice(Description="Models sx 100 and SY-1", URL="https://evil.example/x"), notice(Title="Resynthcoat paint recalled")])
        self.assertEqual(sent.call_args.kwargs["params"], {"format": "json", "RecallTitle": "Synthco"})
        self.assertNotIn("SX-100", repr(sent.call_args))
        self.assertEqual([(row["yours"], row["on"]) for row in found["notices"]], [(True, "2025-01-10"), (False, "2026-05-01")])
        self.assertEqual((found["count"], found["notices"][0]["url"], found["notices"][0]["hazard"]), (2, "https://www.cpsc.gov/Recalls", "Fire"))
        self.assertIn("not available for India", found["india"])

    def test_an_empty_answer_is_never_called_safe_and_a_failure_is_said(self):
        found, _ = self.recall([])
        self.assertEqual(found["count"], 0)
        self.assertIn("not available for India", found["india"])
        self.assertNotIn("no recalls", json.dumps(found).lower())
        for answer in (PublicHTTPError("timeout"), {"error": 1}, ["x"]):
            self.assertIn("nothing was checked", self.recall(answer, 400)[0]["detail"])

    def test_a_thing_needs_a_brand_and_must_be_ones_own(self):
        self.assertIn("Add the brand", self.recall([], 400, brand="")[0]["detail"])
        thing = next(iter(household.load(self.owner)["things"]))
        self.client.force_login(self.other)
        with patch.object(recalls, "request", side_effect=AssertionError("went online")):
            for body in ({"thing": thing}, {"thing": []}, {}, {"thing": thing, "x": 1}, []):
                self.assertEqual(self.client.post("/api/ai/recalls/", json.dumps(body), content_type="application/json").status_code, 400)

    def test_five_characters_leave_with_padding_asked_and_padding_is_dropped(self):
        lines = f"{ENDING}:42\r\n{'B' * 35}:0\r\n".encode()
        with patch.object(breach, "request", return_value=PublicResponse(lines, "text/plain")) as sent:
            response = self.client.post("/api/ai/password-check/", {"prefix": "21BD1"}, content_type="application/json")
        self.assertEqual(response.json(), {"endings": {ENDING: 42}})
        self.assertEqual((sent.call_args.args, sent.call_args.kwargs["headers"]), (("GET", "https://api.pwnedpasswords.com/range/21BD1"), {"Add-Padding": "true"}))
        with patch.object(breach, "request", side_effect=AssertionError("went online")):
            for prefix in ("21BD", "21BD10", "21bd1", "hello", "21BD1\n", "../..", 21, None):
                self.assertEqual(self.client.post("/api/ai/password-check/", {"prefix": prefix}, content_type="application/json").status_code, 400)
            self.assertEqual(self.client.post("/api/ai/password-check/", {"password": "synthetic"}, content_type="application/json").status_code, 400)
        for answer in ({"side_effect": PublicHTTPError("timeout")}, {"return_value": PublicResponse(b"<html>", "text/plain")}):
            with patch.object(breach, "request", **answer):
                self.assertIn("nothing is known", self.client.post("/api/ai/password-check/", {"prefix": "21BD1"}, content_type="application/json").json()["detail"])

    def test_scheme_answers_are_not_kept_and_bad_ones_are_refused(self):
        before = household.load(self.owner)
        good = answers(born_on="1990-05-05", account="yes")
        response = self.client.post("/api/ai/schemes/", good, content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(all(row["url"].split("/")[2].endswith(".gov.in") and row["read"] == "2026-12-31" and row["dated"] for row in response.json()["schemes"]))
        self.assertEqual(household.load(self.owner), before)
        for body in ([], {}, {**good, "x": ""}, {**good, "account": "maybe"}, {**good, "account": None}, {**good, "born_on": "2026-02-30"}, {**good, "born_on": "2199-01-01"}, {**good, "income": "-5"}, {**good, "income": "lots"}):
            self.assertEqual(self.client.post("/api/ai/schemes/", json.dumps(body), content_type="application/json").status_code, 400, body)


def answers(**fields):
    return {**dict.fromkeys([*schemes.YES_NO, *schemes.DATES, "income"], ""), **fields}


class SchemeRuleTests(SimpleTestCase):
    TODAY = date(2026, 12, 31)

    def state(self, name, today=TODAY, **fields):
        return next(row["state"] for row in schemes.check(answers(**fields), today)["schemes"] if row["name"].startswith(name))

    def test_ages_at_their_edges(self):
        pension = {"account": "yes", "taxpayer": "no"}
        self.assertEqual([self.state("Atal", born_on=day, **pension) for day in ("1986-01-01", "1985-12-31", "2008-12-31", "2009-01-01")], ["may", "no", "may", "no"])
        self.assertEqual([self.state("Atal", today, born_on="2008-02-29", **pension) for today in (date(2026, 2, 28), date(2026, 3, 1))], ["no", "may"])
        # Turned 50 on 2 July 2026: 182 days ago, 183 to go. On 30 June 2026: 184 days ago, 181 to go, so 51 is nearer.
        self.assertEqual([self.state("Pradhan Mantri Jeevan", born_on=day, account="yes") for day in ("1976-07-02", "1976-06-30")], ["may", "no"])
        self.assertEqual([self.state("Pradhan Mantri Suraksha", born_on=day, account="yes") for day in ("1956-07-02", "1956-06-30")], ["may", "no"])
        self.assertEqual([self.state("Sukanya", girl_born_on=day, two_girls="no") for day in ("2017-01-01", "2016-12-31")], ["may", "no"])

    def test_unknown_stays_unknown_and_one_no_is_enough(self):
        self.assertEqual({row["state"] for row in schemes.check(answers(), self.TODAY)["schemes"]}, {"unknown"})
        self.assertEqual(self.state("Atal", born_on="1990-01-01", account="yes"), "unknown")
        self.assertEqual(self.state("Atal", taxpayer="yes"), "no")
        worker = {"born_on": "1990-01-01", "unorganised": "yes", "covered": "no", "taxpayer": "no"}
        self.assertEqual([self.state("Pradhan Mantri Shram", income=income, **worker) for income in ("15,000", "15000.01", "0", "")], ["may", "no", "may", "unknown"])
        self.assertEqual([self.state("PM-KISAN", land="yes", excluded=answer) for answer in ("no", "yes", "")], ["may", "no", "unknown"])
        with self.assertRaises(ReminderError):
            schemes.check(answers(girl_born_on="2027-01-01"), self.TODAY)


for _name in dir(ConsumerTests):  # only its helpers are wanted, not its tests a second time
    if _name.startswith("test"):
        setattr(RecallAndBreachTests, _name, None)


def load_tests(loader, tests, pattern):
    return loader.suiteClass([loader.loadTestsFromTestCase(case) for case in (RecallAndBreachTests, SchemeRuleTests)])
