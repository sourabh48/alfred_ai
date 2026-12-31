"""ALFRED 3.0 household details, CSV import, subscriptions and memberships. Synthetic things, shops and people only."""
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import telegram_bot
from apps.expenses.models import Expense, StatementUpload
from apps.reports.models import OperationalLog
from apps.ml_engine.services import everyday, household, household_import, memberships, task_bots
from apps.mobility.models import BikeDocument
from tests.test_household import thing
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/household/"


def full(**fields):
    return {**thing(), "brand": "", "model": "", "serial": "", "price": "", "currency": "INR", "document": "", **fields}


def member(**fields):
    return {"name": "Synthetic Tunes", "kind": "subscription", "ends_on": "2027-03-12", "every": "1", "cost": "199", "currency": "INR", "cancel_at": "", "note": "", "charge": "", **fields}


class NextRenewal(SimpleTestCase):
    def test_a_renewal_rolls_forward_and_the_31st_comes_back(self):
        for ends, every, today, expected in (("2027-01-31", "1", date(2027, 2, 1), date(2027, 2, 28)), ("2027-01-31", "1", date(2027, 3, 1), date(2027, 3, 31)), ("2024-02-29", "12", date(2027, 3, 1), date(2028, 2, 29)),
                                             ("2027-03-10", "1", date(2027, 3, 10), date(2027, 3, 10)), ("2027-01-31", "0", date(2027, 3, 1), date(2027, 1, 31)), ("2026-11-30", "3", date(2027, 1, 1), date(2027, 2, 28))):
            self.assertEqual(memberships.next_on({"ends_on": ends, "every": every}, today), expected, (ends, every, today))
        self.assertIsNone(memberships.next_on({"ends_on": "", "every": "1"}, date(2027, 1, 1)))


class HouseholdItemsTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-items-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-items-owner"), users.create_user("synthetic-items-other")
        self.client.force_login(self.owner)

    def page(self):
        return self.client.get(URL).json()

    def send(self, action, fields, revision=None, status=200):
        response = self.client.post(URL, {"action": action, "fields": fields, "revision": self.page()["revision"] if revision is None else revision}, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content[:300])
        return response.json()

    def read(self, text, status=200):
        raw = text if isinstance(text, bytes) else text.encode("utf-8")
        response = self.client.post(URL + "import/", {"file": SimpleUploadedFile("things.csv", raw)})
        self.assertEqual(response.status_code, status, response.content[:300])
        return response.json()

    def test_the_yearly_cost_and_what_is_no_longer_used(self):
        rows = {str(number): {"cost": cost, "currency": currency, "every": every, **used} for number, (cost, currency, every, used) in enumerate((
            ("199.00", "INR", "1", {}), ("1500.00", "INR", "3", {"used": "no"}), ("99.99", "USD", "12", {"used": "yes"}), ("", "", "1", {}), ("5000.00", "INR", "0", {})))}
        self.assertEqual(memberships.yearly_text(rows), "At least ₹8,388.00 and $99.99 a year in all, ₹6,000.00 of it for ones you no longer use. 1 has no cost written.")  # 199 x 12 + 1,500 x 4
        self.assertEqual(memberships.yearly_text({}), "")
        self.assertEqual(memberships.yearly_text({"1": rows["0"]}), "₹2,388.00 a year in all.")
        self.assertEqual(memberships.yearly_text({"1": rows["3"]}), "1 has no cost written.")

    def test_a_row_saved_before_loads_unchanged_with_the_new_details_unknown(self):
        old = thing(name="Old fridge", place="Kitchen", note="Synthetic")
        with household.editing(self.owner) as data:
            data["things"]["old"] = dict(old)
            del data["memberships"]  # a vault from before this part existed
        row = self.page()["things"][0]
        self.assertEqual({name: row[name] for name in old}, old)
        self.assertEqual({row[name] for name in ("brand", "model", "serial", "price", "currency", "document", "price_text", "document_text")}, {""})
        self.assertEqual(household.load(self.owner)["things"]["old"], old)  # looking writes nothing
        self.send("save_thing", {**full(name="Old fridge", brand="Coolco", serial="SN 9"), "id": "old"})
        self.send("save_thing", {**old, "id": "old"})  # a page opened before the update knows nothing of the details and keeps them
        self.assertEqual({name: household.load(self.owner)["things"]["old"][name] for name in ("brand", "serial", "place", "price", "currency")}, {"brand": "Coolco", "serial": "SN 9", "place": "Kitchen", "price": "", "currency": ""})
        everyday.run(self.owner, "I kept my old fridge in the garage")
        self.assertEqual(household.load(self.owner)["things"]["old"]["brand"], "Coolco")

    def test_the_price_is_exact_and_a_bad_detail_saves_nothing(self):
        row = self.send("save_thing", full(price="24,999.50", currency="USD"))["things"][0]
        self.assertEqual((row["price"], row["price_text"]), ("24999.50", "$24,999.50"))
        for fields in (full(price="0"), full(price="1.234"), full(price="12,50"), full(price="10", currency="ZZZ"), full(price="10", currency=""), full(serial="x" * 61), full(brand=5), {**thing(), "price": "10"}, {**full(), "owner": 2}):
            with self.subTest(fields=fields):
                self.send("save_thing", fields, status=400)
        self.assertEqual(len(self.page()["things"]), 1)

    def test_only_the_persons_own_document_can_be_linked(self):
        mine = BikeDocument.objects.create(user=self.owner, bike_name="Synthetic", document_type="other", document_title="Fridge bill")
        theirs = BikeDocument.objects.create(user=self.other, bike_name="Synthetic", document_type="other", document_title="Secret bill")
        statement = StatementUpload.objects.create(user=self.other, source="bank_statement", file_name="secret.pdf")
        self.assertEqual(self.page()["documents"], [{"id": f"vehicle:{mine.pk}", "name": "Fridge bill"}])
        self.assertEqual(self.send("save_thing", full(document=f"vehicle:{mine.pk}"))["things"][0]["document_text"], "Fridge bill")
        refused = {self.send("save_thing", full(document=reference), status=400)["detail"] for reference in (f"vehicle:{theirs.pk}", f"statement:{statement.pk}", "vehicle:99999999", "user:1", "vehicle:", "vehicle:1 or 1", "x")}
        self.assertEqual(refused, {"That document is not in your ALFRED any more. Choose another one."})  # the same words, so nothing tells that it exists
        self.send("import_things", {"rows": [full(document=f"vehicle:{theirs.pk}")]}, status=400)
        mine.delete()
        self.assertEqual(self.page()["things"][0]["document_text"], "a document that is no longer in ALFRED")

    def test_a_csv_is_shown_row_by_row_and_only_ticked_rows_are_added(self):
        self.send("save_thing", full(name="Fridge", brand="Coolco"))
        self.send("save_thing", full(name="Phone", serial="SN-1"))
        seen = self.read("Item;Make;Serial No;Cost;Purchase date;Warranty ends;Expiry;Remarks\r\n"
                         "fridge;;;;;;;\r\nFridge;Otherco;;;;;;\r\nHandset;;sn-1;;;;;\r\n\r\nKettle;;;\"1,500\";03/04/2026;31-03-2028;;Hindi \u0915\u0947\u0924\u0932\u0940\r\nKettle;;;;;;;\r\n"
                         "=HYPERLINK(1);;;;;;;\r\nLamp; @SUM(1);;;;;;\r\nTorch;;;-5;;;;\r\nBad day;;;;40/11/2026;;;\r\n;Nameless;;;;;;\r\nLicence;;;;;;2030-01-02;\r\nBoth;;;;;2030-01-02;2030-01-02;\r\n")
        self.assertEqual([(row["name"], row["state"]) for row in seen["rows"]],
                         [("fridge", "there"), ("Fridge", "new"), ("Handset", "there"), ("Kettle", "new"), ("Kettle", "twice"), ("=HYPERLINK(1)", "bad"), ("Lamp", "bad"), ("Torch", "bad"), ("Bad day", "bad"), ("", "bad"), ("Licence", "new"), ("Both", "bad")])
        self.assertEqual((seen["counts"], seen["rows"][3]["row"]), ({"new": 3, "there": 2, "twice": 1, "bad": 6}, 6))
        self.assertTrue(all("like a formula" in seen["rows"][number]["why"] for number in (5, 6, 7)))
        kettle = seen["rows"][3]["fields"]
        self.assertEqual([kettle[name] for name in ("price", "currency", "bought_on", "ends_on", "ending", "brand")], ["1500.00", "INR", "2026-04-03", "2028-03-31", "warranty", ""])
        self.assertEqual(seen["rows"][10]["fields"]["ending"], "expiry")
        self.assertEqual(len(self.page()["things"]), 2)  # the preview saved nothing
        added = self.send("import_things", {"rows": [kettle]}, revision=seen["revision"])
        self.assertEqual([row["name"] for row in added["things"]], ["Fridge", "Kettle", "Phone"])
        self.send("import_things", {"rows": [kettle]}, revision=seen["revision"], status=409)  # a second press adds nothing
        for rows in ([], "all", [5], [kettle, {**kettle, "name": ""}], [kettle] * 299):
            self.send("import_things", {"rows": rows}, status=400)
        self.assertEqual(len(self.page()["things"]), 3)
        self.client.force_login(self.other)
        self.assertEqual((self.page()["things"], self.read("Name\nFridge\n")["counts"]["new"]), ([], 1))  # nothing says what another person owns

    def test_files_that_cannot_be_used_are_refused_whole(self):
        for text in ("", "Name\n", "Brand\nCoolco\n", "Name\n" + "x\n" * 301, "Name\n" + "x" * household_import.MAX_BYTES, "N\0ame\nx\n", "Name,Bought on\na,13/01/2026\nb,01/13/2026\n", b"PK\x03\x04\x00\x00\x00"):
            with self.subTest(text=text[:20]):
                self.read(text, status=400)
        self.assertEqual(self.read("Name,Bought on\na,01/13/2026\nb,02/03/2026\n")["rows"][1]["fields"]["bought_on"], "2026-02-03")  # this file is month first
        self.assertEqual(self.read("Name\nCaf\u00e9 lamp\n".encode("cp1252"))["rows"][0]["name"], "Caf\u00e9 lamp")
        self.assertEqual(self.client.post(URL + "import/", {}).status_code, 400)
        self.client.logout()
        self.assertIn(self.client.post(URL + "import/", {}).status_code, (401, 403))

    def test_subscriptions_are_saved_listed_and_only_their_owner_sees_them(self):
        saved = self.send("save_membership", member(cancel_at="Account page", ends_on="2099-01-31"))
        row = saved["memberships"][0]
        self.assertEqual((row["cost_text"], row["next_on"], row["cancel_at"]), ("₹199.00", "2099-01-31", "Account page"))
        self.assertEqual([(ending["name"], ending["what"]) for ending in saved["endings"]], [("Synthetic Tunes", "Renews")])
        unknown = self.send("save_membership", {**member(ends_on="", cost="", currency=""), "id": row["id"]})
        self.assertEqual((unknown["memberships"][0]["cost_text"], unknown["memberships"][0]["next_on"], unknown["endings"]), ("", "", []))
        for fields in (member(name=" "), member(every="5"), member(kind="cult"), member(cost="0"), member(cost="NaN"), member(currency="ZZZ"), member(ends_on="soon"), {**member(), "owner": 2}):
            with self.subTest(fields=fields):
                self.send("save_membership", fields, status=400)
        self.client.force_login(self.other)
        self.assertEqual((self.page()["memberships"], self.page()["endings"]), ([], []))
        self.send("remove_membership", {"id": row["id"]}, status=400)
        self.client.force_login(self.owner)
        self.assertEqual(self.send("remove_membership", {"id": row["id"]})["memberships"], [])

    def test_reminders_come_at_a_sensible_time_and_never_say_where_to_cancel(self):
        today = date(2027, 3, 10)
        for fields in (member(cancel_at="Secret page"), member(name="Early", ends_on="2027-03-14"), member(name="Club", kind="membership", every="12", ends_on="2026-04-01", cost=""), member(name="Rent agreement", kind="agreement", every="0", ends_on="2027-04-05"),
                       member(name="Far", every="12", ends_on="2027-06-01"), member(name="Over", every="0", ends_on="2027-03-01"), member(name="No date", ends_on="")):
            self.send("save_membership", fields)
        items = task_bots.household(self.owner, today)
        self.assertEqual(sorted(item["title"] for item in items), ["Club renews 01 Apr 2027", "Rent agreement ends 05 Apr 2027", "Synthetic Tunes renews 12 Mar 2027"])
        self.assertNotIn("Secret page", str(items))
        self.assertEqual(task_bots.household(self.other, today), [])

    def test_a_dismissed_reminder_comes_once_and_the_plain_log_holds_no_words(self):
        today = timezone.localdate()
        self.send("save_membership", member(name="Zebraflix", ends_on=(today + timedelta(days=2)).isoformat()))
        proposal = task_bots.run(self.owner, "household", today, trigger="schedule")
        self.assertIn("Zebraflix renews", proposal["items"][0]["title"])
        self.assertNotIn("Zebraflix", str(list(OperationalLog.objects.values_list("message", "payload"))))
        task_bots.dismiss(self.owner, proposal["proposal_id"])
        for ahead in (0, 1, 2):
            self.assertIsNone(task_bots.run(self.owner, "household", today + timedelta(days=ahead), trigger="schedule"))
        self.assertIsNotNone(task_bots.run(self.owner, "household", memberships.next_on(member(ends_on=(today + timedelta(days=2)).isoformat()), today + timedelta(days=3)), trigger="schedule"))  # the next month is a new renewal

    def test_a_briefing_that_leaves_the_pc_gives_only_a_count_of_household_items(self):
        from alfred_ai.services import briefing
        soon = (timezone.localdate() + timedelta(days=2)).isoformat()
        self.send("save_membership", member(name="Zebraflix", ends_on=soon))
        self.send("save_membership", member(name="Quokka Club", kind="membership", every="0", ends_on=soon))
        self.send("save_thing", thing(name="Yakmixer", ends_on=soon))
        names = ("Zebraflix", "Quokka Club", "Yakmixer")
        here, away = (briefing.as_text(briefing.build(self.owner, leaves_pc=leaves)) for leaves in (False, True))
        for name in names:
            self.assertIn(name, here)
            self.assertNotIn(name, away)
        self.assertIn("3 private items", away)

    def test_steady_charges_are_only_suggested_until_the_person_saves_one(self):
        today = timezone.localdate()
        for user, shop, amounts in ((self.owner, "Synthetic Tunes", ("199.00",) * 3), (self.owner, "Uneven Shop", ("100", "300", "500")), (self.other, "Private Gym", ("999",) * 3)):
            for back, amount in zip((10, 41, 72), amounts):
                Expense.objects.create(user=user, amount=Decimal(amount), currency="INR", direction="debit", classification="expense", category="entertainment", merchant=shop, transaction_date=today - timedelta(days=back))
        page = self.page()
        self.assertEqual([(row["name"], row["cost"], row["every"]) for row in page["suggestions"]], [("Synthetic Tunes", "199.00", "1")])
        self.assertGreater(page["suggestions"][0]["ends_on"], today.isoformat())
        self.assertEqual((page["memberships"], household.load(self.owner)["memberships"]), ([], {}))
        found = page["suggestions"][0]
        saved = self.send("save_membership", member(name="My music", charge=found["charge"], ends_on=found["ends_on"]))
        self.assertEqual((len(saved["memberships"]), saved["suggestions"]), (1, []))
        self.assertEqual(Expense.objects.filter(user=self.owner).count(), 6)
