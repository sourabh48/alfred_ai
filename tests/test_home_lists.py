"""3.0 home lists (chores, staff pay, medicines, rent, donations and the rest). Synthetic people and amounts; expected values worked out by hand."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.ml_engine.services import home_lists, household, task_bots
from apps.ml_engine.services.chat_reminders import ReminderError
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/home-lists/"
TODAY = date(2027, 3, 10)


def values(key, **given):
    """The list's own form as the page sends it: every field, with its starting value unless given."""
    return {**{spec["name"]: spec["start"] for spec in home_lists.LISTS[key]["fields"]}, **given}


def entry(kind, on="", **given):
    return {"id": f"{kind}{on}", "kind": kind, "on": on, "note": "", "amount": "", **given}


def lines(key, log=(), rows=None, today=TODAY, **given):
    row = {**values(key, **given), "log": list(log)}
    return [line for line in home_lists.LISTS[key]["say"](row, today, rows or [row]) if line]


class HomeListMathsTests(SimpleTestCase):
    def test_a_turn_passes_on_and_the_next_time_follows_the_last(self):
        given = {"name": "Dishes", "people": "Asha, Ben", "next_on": "2027-03-01", "every": "1", "unit": "weeks"}
        self.assertEqual(lines("chores", **given), ["Next 1 Mar 2027", "Every week", "Not done yet", "Asha's turn"])
        self.assertEqual(lines("chores", [entry("done", "2027-03-03")], **given), ["Next 10 Mar 2027", "Every week", "Last done 3 Mar 2027", "Ben's turn"])

    def test_months_end_on_a_real_day(self):
        self.assertEqual(home_lists.step(date(2027, 1, 31), 1, "months"), date(2027, 2, 28))
        self.assertEqual(home_lists.step(date(2028, 2, 29), 1, "years"), date(2029, 2, 28))
        self.assertEqual(home_lists.step(date(2027, 12, 31), 2, "months"), date(2028, 2, 29))

    def test_deliveries_add_up_and_the_bill_is_checked_against_the_ticks(self):
        ticks = [entry("came", f"2027-03-0{day}", quantity=quantity, price="30.50") for day, quantity in ((1, "1"), (2, "2"), (3, "0.5"))]  # 3.5 x 30.50 = 106.75
        given = {"name": "Milk", "price": "32", "quantity": "1"}
        self.assertEqual(lines("deliveries", ticks, **given), ["March: 3 days, 3.5 in all, ₹106.75"])
        self.assertIn("March bill ₹120.00: ₹13.25 more than your ticks (₹106.75)", lines("deliveries", [*ticks, entry("bill", "2027-03-09", amount="120.00")], **given))
        self.assertIn("March bill ₹106.75: the same as your ticks", lines("deliveries", [*ticks, entry("bill", "2027-03-09", amount="106.75")], **given))

    def test_the_next_cylinder_is_the_average_of_earlier_gaps(self):
        self.assertIn("after two deliveries", lines("gas", [entry("came", "2027-01-01")], name="Provider")[0])
        came = [entry("came", day) for day in ("2027-01-01", "2027-01-31", "2027-03-06")]  # gaps of 30 and 34 days
        self.assertEqual(lines("gas", came, name="Provider"), ["Lasts about 32 days (from 2 earlier refills); next around 7 Apr 2027"])

    def test_a_festival_keeps_last_years_spending_apart(self):
        log = [entry("spent", "2026-10-20", amount="5000.00"), entry("spent", "2027-10-01", amount="1200.50")]
        self.assertEqual(lines("festivals", log, name="Diwali", on="2027-10-29", budget="6000.00"), ["29 Oct 2027", "₹1,200.50 spent of ₹6,000.00; ₹4,799.50 left", "2026: ₹5,000.00"])

    def test_spending_in_december_counts_for_a_festival_in_january(self):
        log = [entry("spent", "2026-12-20", amount="5000.00"), entry("spent", "2027-01-20", amount="250.00"), entry("spent", "2026-01-10", amount="4000.00")]
        self.assertEqual(lines("festivals", log, name="Pongal", on="2027-01-14", budget="6000.00"), ["14 Jan 2027", "₹5,250.00 spent of ₹6,000.00; ₹750.00 left", "2026: ₹4,000.00"])

    def test_half_a_paisa_is_rounded_up(self):
        self.assertIn("March: 1 day, 0.5 in all, ₹32.63", lines("deliveries", [entry("came", "2027-03-01", quantity="0.5", price="65.25")], name="Milk", price="65.25"))  # 32.625
        coin = {**values("gold", name="Coin", grams="0.5", purity="999"), "log": [entry("rate", "2027-03-01", amount="65.25")]}
        self.assertEqual(str(home_lists.gold_value(coin, [coin])[0]), "32.63")

    def test_of_two_gold_rates_on_one_day_the_one_added_last_counts(self):
        coin = {**values("gold", name="Coin", grams="1", purity="999"), "log": [entry("rate", "2027-03-01", amount="9900.00"), entry("rate", "2027-03-01", amount="10000.00")]}
        self.assertEqual(home_lists.gold_value(coin, [coin])[0], 10000)  # as text "9900.00" is the larger
        first = {**coin, "log": [entry("rate", "2027-03-01", amount="9800.00", at="2027-03-01T12:00:00+00:00")]}
        last = {**coin, "log": [entry("rate", "2027-03-01", amount="9700.00", at="2027-03-01T10:00:00+00:00")]}
        self.assertEqual(home_lists.gold_value(last, [first, last])[0], 9800)
        added = {"on": "2027-03-01", "amount": "1.00"}
        home_lists.LISTS["gold"]["logs"]["rate"]["check"](coin, added)
        self.assertIn("at", added)

    def test_a_birthday_on_29_february_and_an_unknown_year(self):
        self.assertEqual(lines("birthdays", name="Asha", on="2000-02-29", relation="Sister")[:2], ["29 Feb 2028", "turns 28"])
        self.assertEqual(lines("birthdays", name="Asha", on="2001-02-28", year_known="no"), ["28 Feb 2028"])

    def test_staff_pay_counts_cuts_advances_and_bonus(self):
        log = [entry("month", "2027-03-31", amount="8000.00"), entry("bonus", "2027-03-05", amount="500.00"), entry("leave", "2027-03-02", days="2", amount="400.00"),
               entry("advance", "2027-03-06", amount="1000.00"), entry("pay", "2027-03-09", amount="5000.00")]
        self.assertEqual(lines("staff", log, name="Worker", amount="8000.00"), ["₹8,000.00 a month", "Still to pay ₹2,100.00", "2 days off this month"])
        self.assertIn("Paid ahead ₹1,000.00", lines("staff", log[3:4], name="Worker", amount="8000.00"))

    def test_medicine_runs_out_on_the_day_the_count_ends(self):
        given = {"name": "Tablet", "who": "Me", "per_day": "2", "stock": "15", "stock_on": "2027-03-08"}  # 7 whole days
        self.assertIn("Lasts until 15 Mar 2027", lines("medicines", **given))
        self.assertIn("Lasts until 20 Mar 2027", lines("medicines", [entry("bought", "2027-03-09", quantity="10")], **given))  # 25 / 2 = 12 days
        self.assertIn("How long it lasts is not known", lines("medicines", name="Tablet", who="Me")[-1])
        blank = {**given, "stock": ""}  # not counted is not used up
        self.assertIn("How long it lasts is not known", lines("medicines", **blank)[-1])
        self.assertEqual(home_lists.LISTS["medicines"]["due"]({**values("medicines", **blank), "log": []}, TODAY)[0][0], None)
        self.assertIn("Used up 8 Mar 2027", lines("medicines", **{**given, "stock": "0"}))

    def test_pension_certificate_window_by_age_and_after_it_is_sent(self):
        window = lambda born, today, *log: home_lists.certificate_window({"born_on": born, "log": log}, today)
        self.assertEqual(window("1960-05-05", TODAY), (date(2027, 11, 1), date(2027, 11, 30)))
        self.assertEqual(window("1947-05-05", TODAY), (date(2027, 10, 1), date(2027, 11, 30)))
        self.assertEqual(window("1947-12-05", TODAY), (date(2027, 11, 1), date(2027, 11, 30)))  # 80 only in December
        self.assertEqual(window("1960-05-05", date(2027, 11, 20), entry("done", "2027-11-05")), (date(2028, 11, 1), date(2028, 11, 30)))

    def test_a_childs_vaccines_follow_the_official_ages_and_only_the_next_visit_is_due(self):
        child = {**values("vaccines", name="A child", born_on="2027-01-31"), "log": []}
        ages = {key: home_lists.step(date(2027, 1, 31), *visit[2]) for key, visit in home_lists.VACCINES.items()}
        self.assertEqual(ages, {"birth": date(2027, 1, 31), "w6": date(2027, 3, 14), "w10": date(2027, 4, 11), "w14": date(2027, 5, 9), "m9": date(2027, 10, 31),
                                "m16": date(2028, 5, 31), "y5": date(2032, 1, 31), "y10": date(2037, 1, 31), "y16": date(2043, 1, 31)})
        due = home_lists.LISTS["vaccines"]["due"]
        self.assertEqual(due(child, TODAY)[0][0], date(2027, 1, 31))  # not ticked, so still asked for
        child["log"].append(entry("given", "2027-01-31", visit="birth"))
        self.assertEqual(due(child, TODAY)[0][0], date(2027, 3, 14))
        self.assertIn("Next: 6 weeks, from 14 Mar 2027: OPV-1", lines("vaccines", child["log"], born_on="2027-01-31")[0])
        older = {**child, "born_on": "2015-06-01", "log": []}  # eleven years old, nothing ticked: one line, not eight reminders
        self.assertEqual(due(older, TODAY)[0][0], date(2031, 6, 1))
        self.assertIn("at birth, 6 weeks, 10 weeks, 14 weeks, 9 to 12 months, 16 to 24 months, 5 to 6 years, 10 years. Check", lines("vaccines", born_on="2015-06-01")[1])
        grown = lines("vaccines", [entry("given", "2027-01-01", visit=key) for key in home_lists.VACCINES], born_on="2005-01-01")
        self.assertEqual(grown, ["No visit left on this schedule"])
        self.assertEqual(due({**child, "born_on": "2005-01-01"}, TODAY), [])
        with self.assertRaisesRegex(ReminderError, "already ticked"):
            home_lists._vaccine_once(child, {"on": "2027-02-01", "visit": "birth"})
        with self.assertRaisesRegex(ReminderError, "before the date of birth"):
            home_lists._vaccine_once(child, {"on": "2027-01-30", "visit": "w6"})

    def test_a_chore_reminder_says_whose_turn_it_is(self):
        row = {**values("chores", name="Dishes", people="Asha, Ravi", next_on="2027-03-09"), "log": [entry("done", "2027-03-02")]}
        self.assertEqual(home_lists.LISTS["chores"]["due"](row, TODAY)[0][1], "Dishes is due: Ravi's turn")

    def test_a_habit_counts_in_a_row_and_forgives_one_late_day(self):
        row = {**values("habits", name="Read"), "log": [entry("done", f"2027-03-{day:02d}") for day in (1, 5, 6, 8, 9)]}
        self.assertEqual(home_lists.in_a_row(row, TODAY), 4)  # the 7th was missed once; the 2nd to 4th end the row
        self.assertEqual(home_lists.in_a_row({**row, "log": []}, TODAY), 0)

    def test_rent_by_financial_year_and_what_is_due(self):
        log = [entry("paid", "2026-04-02", for_month="2026-04-01", amount="10000.00"), entry("paid", "2026-04-05", for_month="2026-03-01", amount="9000.00")]
        given = {"name": "Flat", "amount": "10000.00", "rent_day": "31", "ends_on": "2027-05-01"}
        self.assertIn("₹10,000.00 in 2026-27", lines("rent", log, **given))
        due = home_lists._rent_due({**values("rent", **given), "log": log}, date(2027, 2, 10))
        self.assertIn((date(2027, 2, 28), "Rent for Flat is due", 3), due)

    def test_donations_total_by_financial_year_and_currencies_stay_apart(self):
        rows = [{**values("donations", name="Trust", on=on, amount=amount, currency=currency, receipt="R1", share=share), "log": []}
                for on, amount, currency, share in (("2027-03-31", "1000.00", "INR", "50"), ("2027-04-01", "300.00", "INR", "100"), ("2027-03-01", "20.00", "USD", "50"))]
        self.assertEqual(home_lists._donation_totals(rows, TODAY), ["2027-28: ₹300.00 given (1 receipt; 100% on the receipt: ₹300.00)",
                                                                   "2026-27: ₹1,000.00 and $20.00 given (2 receipts; 50% on the receipt: ₹1,000.00 and $20.00)"])
        cash = lambda on, amount: str(lines("donations", name="Trust", on=on, amount=amount, how="cash"))
        self.assertIn("Cash above ₹2,000 does not count for 80G (section 133(5) of the Income-tax Act, 2025; read on 31 Dec 2026)", cash("2026-04-01", "2000.01"))
        self.assertIn("Cash above ₹2,000 does not count for 80G (section 80G(5D) of the Income-tax Act, 1961; read on 31 Dec 2026)", cash("2026-03-31", "2000.01"))
        self.assertNotIn("Cash above ₹2,000", cash("2027-03-01", "2000.00"))

    def test_gold_uses_the_newest_rate_of_the_same_purity(self):
        ring = {**values("gold", name="Ring", grams="4.5", purity="916"), "log": [entry("rate", "2027-03-01", amount="9000.00")]}
        chain = {**values("gold", name="Chain", grams="10", purity="916"), "log": [entry("rate", "2027-03-05", amount="9100.10")]}
        coin = {**values("gold", name="Coin", grams="10", purity="999"), "log": []}
        self.assertEqual(home_lists.gold_value(ring, [ring, chain, coin])[0], 4095045 / home_lists.Decimal(100))  # 4.5 x 9,100.10
        self.assertIsNone(home_lists.gold_value(coin, [ring, chain, coin]))
        self.assertIn("About ₹1,31,951.45 for 2 of 3.", home_lists._gold_totals([ring, chain, coin], TODAY)[0])  # 40,950.45 + 91,001.00

    def test_turnover_near_the_gst_limit(self):
        rows = [{**values("invoices", name="Client", on="2027-01-01", amount="1700000.00"), "log": []}, {**values("invoices", name="Client", on="2026-03-31", amount="900000.00", paid_on="2026-04-01"), "log": []}]
        said = home_lists._turnover(rows, TODAY)
        self.assertEqual(said[:2], ["Invoiced in 2026-27: ₹17,00,000.00", "Not paid yet: ₹17,00,000.00"])
        self.assertIn("85% of ₹20,00,000.00 (services in most states): close to the limit", said)
        self.assertIn("170% of ₹10,00,000.00 (services in Manipur, Mizoram, Nagaland and Tripura): over the limit, ask a tax adviser about registering", said)
        self.assertIn("leaflet of 27 July 2019, read on 31 Dec 2026", home_lists.LISTS["invoices"]["copy"])
        old = [{**rows[0], "on": "2026-03-20", "amount": "7000.00"}]  # nothing invoiced this year, last year's is still open
        self.assertEqual(home_lists._turnover(old, TODAY), ["Not paid yet: ₹7,000.00"])


class HomeListStoreTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-home-lists-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-list-owner"), users.create_user("synthetic-list-other")
        self.client.force_login(self.owner)

    def send(self, action, revision=None, **fields):
        revision = self.client.get(URL).json()["revision"] if revision is None else revision
        return self.client.post(URL, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")

    def rows(self, key, client=None):
        return next(item for item in (client or self.client).get(URL).json()["lists"] if item["key"] == key)["rows"]

    def sample(self, key):
        """A valid entry of any list, so a new list is covered as soon as it exists."""
        fill = {"text": "Synthetic", "long": "Synthetic", "day": "2027-03-01", "money": "100.00", "number": "2", "whole": "2", "upi": "synthetic@bank"}
        return {spec["name"]: spec["start"] or (fill[spec["kind"]] if spec["required"] or spec["kind"] in ("money", "number", "upi") else "") for spec in home_lists.LISTS[key]["fields"]}

    def test_every_list_saves_shows_records_takes_back_and_removes(self):
        for key, spec in home_lists.LISTS.items():
            with self.subTest(key):
                self.assertEqual(self.send("save", list=key, values=self.sample(key)).status_code, 200)
                row = self.rows(key)[0]
                for kind, log in spec["logs"].items():
                    given = {item["name"]: "2027-03-02" if item["kind"] == "day" else item["start"] if item["kind"] == "choice" else {"money": "50.00", "number": "1"}.get(item["kind"], "Synthetic") for item in log["fields"]}
                    reply = self.send("log", list=key, id=row["id"], kind=kind, values=given)
                    self.assertEqual(reply.status_code, 200, reply.content)
                shown = self.rows(key)[0]
                self.assertEqual(len(shown["log"]), len(spec["logs"]))
                self.assertTrue(shown["lines"])
                for record in shown["log"]:
                    self.assertEqual(self.send("unlog", list=key, id=row["id"], entry=record["id"]).status_code, 200)
                self.assertEqual(self.send("save", list=key, id=row["id"], values=self.sample(key)).status_code, 200)
                self.assertEqual(self.send("remove", list=key, id=row["id"]).status_code, 200)
                self.assertEqual(self.rows(key), [])
        home_lists.due_items(self.owner, TODAY)

    def test_bad_input_changes_nothing(self):
        good = self.sample("staff")
        for fields in ({"list": "nothing", "values": good}, {"list": "staff", "values": {**good, "extra": "x"}}, {"list": "staff", "values": {**good, "amount": "-5"}}, {"list": "staff", "values": {**good, "name": ""}},
                       {"list": "staff", "values": {**good, "currency": "XXX"}}, {"list": "staff", "values": {**good, "upi": "not an id"}}, {"list": ["staff"], "values": good}, {"list": "staff", "id": "gone", "values": good},
                       {"list": "staff", "values": {**good, "name": 7}}, {"list": "staff"}, {"list": "chores", "values": {**self.sample("chores"), "every": "0"}}, {"list": "chores", "values": {**self.sample("chores"), "every": "1.5"}}):
            with self.subTest(fields):
                self.assertEqual(self.send("save", **fields).status_code, 400)
        self.assertEqual(self.rows("staff"), [])
        self.assertEqual(self.send("save", revision=99, list="staff", values=good).status_code, 409)

    def test_the_currency_stays_while_amounts_are_recorded(self):
        given = values("festivals", name="Diwali", on="2027-10-29")
        self.send("save", list="festivals", values=given)
        row, = self.rows("festivals")
        self.assertEqual(self.send("save", list="festivals", id=row["id"], values={**given, "currency": "USD"}).status_code, 200)
        self.send("log", list="festivals", id=row["id"], kind="spent", values={"on": "2027-03-01", "amount": "5000", "note": ""})
        refused = self.send("save", list="festivals", id=row["id"], values=given)
        self.assertEqual((refused.status_code, self.rows("festivals")[0]["values"]["currency"]), (400, "USD"))
        self.assertIn("another currency", refused.json()["detail"])

    def test_one_day_is_ticked_once_and_not_while_paused(self):
        self.send("save", list="deliveries", values={**self.sample("deliveries"), "paused_from": "2027-03-05", "paused_to": "2027-03-06"})
        row = self.rows("deliveries")[0]
        tick = lambda day: self.send("log", list="deliveries", id=row["id"], kind="came", values={"on": day, "quantity": ""})
        self.assertEqual([tick(day).status_code for day in ("2027-03-04", "2027-03-04", "2027-03-05", "2027-03-07")], [200, 400, 400, 200])

    def test_another_person_sees_and_changes_nothing(self):
        self.send("save", list="staff", values=self.sample("staff"))
        row = self.rows("staff")[0]
        self.client.force_login(self.other)
        self.assertEqual(self.rows("staff"), [])
        self.assertEqual(self.send("remove", list="staff", id=row["id"]).status_code, 400)
        self.assertEqual(self.client.get(f"/household/print/staff/?id={row['id']}").status_code, 404)
        self.assertEqual(self.client.get(f"{URL}staff/{row['id']}/code/").status_code, 400)
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    def test_private_lists_never_name_anything_in_a_reminder(self):
        today = timezone.localdate()
        for key in ("visits", "school", "medicines", "chores"):
            given = {**self.sample(key), "name": "Secret name"}
            given.update({name: today.isoformat() for name in ("next_on", "on", "stock_on") if name in given})
            given.update({"per_day": "2", "stock": "2"} if key == "medicines" else {})
            self.send("save", list=key, values=given)
        items = home_lists.due_items(self.owner, today)
        self.assertEqual({item["title"] for item in items}, {"Doctor and vaccines: something is due", "School: something is due", "Medicines: something is due", "Secret name is due"})
        private = [item for item in items if item["title"] != "Secret name is due"]
        self.assertNotIn("Secret", str(private))
        self.assertTrue({item["id"] for item in items} <= {item["id"] for item in task_bots.household(self.owner, today)})

    def test_a_list_reaches_the_linked_family_only_while_its_owner_shares_that_one_list(self):
        from django.test import Client
        from apps.family.models import FamilyAccountLink
        family = Client()
        family.force_login(self.other)
        seen = lambda key: next(item for item in family.get(URL).json()["lists"] if item["key"] == key)["family"]
        for key in ("chores", "medicines", "gold"):
            self.send("save", list=key, values={**self.sample(key), "name": f"Synthetic {key}", "note": "Synthetic note"})
        self.assertEqual(self.send("share", list="chores", on=True).status_code, 200)
        self.assertEqual(seen("chores"), [])  # not linked
        link = FamilyAccountLink.objects.create(created_by=self.owner, linked_user=self.other, status="accepted", share_profile_summary=False, expires_at=timezone.now() + timedelta(days=7))
        self.assertEqual([(row["who"], [line["title"] for line in row["rows"]]) for row in seen("chores")], [("Family member", ["Synthetic chores"])])
        text = family.get(URL).content.decode()
        for hidden in ("Synthetic medicines", "Synthetic gold", "Synthetic note"):
            self.assertNotIn(hidden, text)
        identity = self.rows("chores")[0]["id"]
        self.assertNotIn(identity, text)
        body = {"action": "remove", "fields": {"list": "chores", "id": identity}, "revision": family.get(URL).json()["revision"]}
        self.assertEqual(family.post(URL, body, content_type="application/json").status_code, 400)
        self.assertEqual(home_lists.due_items(self.other, date(2030, 1, 1)), [])  # the owner's reminders stay the owner's
        for on in ("yes", 1, None):
            self.assertEqual(self.send("share", list="medicines", on=on).status_code, 400)
        self.assertEqual(self.send("share", list="chores", on=False).status_code, 200)
        self.assertEqual(seen("chores"), [])
        self.send("share", list="chores", on=True)
        FamilyAccountLink.objects.filter(pk=link.pk).update(status="revoked")
        self.assertEqual(seen("chores"), [])

    def test_the_forecast_is_said_for_plants_and_never_moves_the_reminder(self):
        self.send("save", list="plants", values=self.sample("plants"))
        totals = lambda: next(item for item in self.client.get(URL).json()["lists"] if item["key"] == "plants")["totals"]
        due = home_lists.due_items(self.owner, date(2027, 3, 20))
        day = {"ok": True, "city": "Synthetic city", "rain_mm": 12.5, "high": 31.0, "risks": []}
        for changed, start in (({}, ["12.5 mm of rain is forecast in Synthetic city today"]), ({"rain_mm": 0, "high": 41.0, "risks": ["heat"]}, ["Up to 41 °C is forecast"]), ({"rain_mm": 1}, []), ({"ok": False}, [])):
            with patch("alfred_ai.services.daily_digest.weather", return_value={**day, **changed}):
                said = totals()
            self.assertEqual([line[:len(wanted)] for line, wanted in zip(said, start, strict=True)], start)
        self.assertEqual(home_lists.due_items(self.owner, date(2027, 3, 20)), due)

    def test_chores_and_plants_answer_in_chat_and_a_private_list_is_not_read_out(self):
        from apps.ml_engine.services import everyday
        today = timezone.localdate()
        for key, given in (("chores", {"name": "Dishes", "people": "Asha, Ravi", "next_on": today.isoformat()}), ("plants", {"name": "Money plant: water", "next_on": today.isoformat()}),
                           ("plants", {"name": "Tulsi: water", "next_on": "2099-01-01"}), ("medicines", {"name": "Synthetic tablet"})):
            self.send("save", list=key, values={**self.sample(key), **given})
        ask = lambda text: everyday.run(self.owner, text)
        self.assertEqual(ask("Whose turn is it to do the dishes?"), "Dishes: Asha's turn.")
        self.assertIn("Dishes is due: Asha's turn", ask("what is due at home"))
        self.assertIn("Ticked: Dishes, done today.", ask("mark the dishes as done"))
        self.assertEqual(ask("mark dishes done"), "Dishes is already ticked for today.")
        self.assertEqual(ask("whose turn is it for dishes"), "Dishes: Ravi's turn.")
        self.assertIn("Ticked: Money plant: water", ask("I watered the money plant"))
        self.assertIn("Money plant: water", ask("show my plants"))
        self.assertNotIn("Synthetic tablet", ask("show my medicines"))
        self.assertEqual(ask("I watered the synthetic garden"), None)
        self.assertEqual(ask("I finished my synthetic report"), None)
        self.assertEqual(sum(len(row["log"]) for key in ("chores", "plants") for row in self.rows(key)), 2)

    def test_printed_sheets_and_payment_codes(self):
        self.send("save", list="staff", values={**self.sample("staff"), "name": "Synthetic worker", "amount": "8000.00"})
        staff = self.rows("staff")[0]
        self.assertFalse(staff["pay"])
        self.send("log", list="staff", id=staff["id"], kind="month", values={"on": "2027-03-01", "amount": "8000.00"})
        self.assertEqual(self.send("log", list="staff", id=staff["id"], kind="month", values={"on": "2027-03-20", "amount": "8000.00"}).status_code, 400)
        code = self.client.get(f"{URL}staff/{staff['id']}/code/").json()
        self.assertIn("am=8000.00", code["link"])
        page = self.client.get(f"/household/print/staff/?id={staff['id']}").content.decode()
        self.assertIn("Still to pay at the end of the month: <strong>₹8,000.00</strong>", page)
        today = timezone.localdate()
        self.send("save", list="rent", values={**self.sample("rent"), "other": "Synthetic landlord", "amount": "9000.00"})
        rent = self.rows("rent")[0]
        self.assertTrue(rent["pay"])
        self.send("log", list="rent", id=rent["id"], kind="paid", values={"for_month": today.isoformat(), "on": today.isoformat(), "amount": "9000.00"})
        self.assertFalse(self.rows("rent")[0]["pay"])
        page = self.client.get(f"/household/print/rent/?id={rent['id']}").content.decode()
        self.assertIn("Received ₹9,000.00", page)
        self.assertIn("Landlord: Synthetic landlord", page)
        self.assertEqual(self.client.get("/household/print/rent/?id=none").status_code, 404)

    def test_the_lists_have_a_size_limit(self):
        with patch.object(home_lists, "SIZE", 10):
            self.assertIn("full", self.send("save", list="plants", values=self.sample("plants")).json()["detail"])
        self.assertEqual(self.rows("plants"), [])

    def test_accounts_in_the_records_are_offered_for_the_nominee_check(self):
        from apps.expenses.models import BankAccount
        BankAccount.objects.create(user=self.owner, bank_name="Synthetic Bank", account_number="0001", account_type="savings")
        found = lambda: next(item for item in self.client.get(URL).json()["lists"] if item["key"] == "nominees")["suggestions"]
        self.assertEqual(len(found()), 1)
        self.send("save", list="nominees", values={**self.sample("nominees"), "name": found()[0]})
        self.assertEqual(found(), [])
