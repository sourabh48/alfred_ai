"""L3-COVER: the insurance check-up. Synthetic people, insurers and sums only."""
from datetime import date, timedelta

from django.utils import timezone

from apps.family.models import Dependent
from apps.loans.models import Loan
from apps.ml_engine.services import household, insurance
from apps.mobility.models import BikeDocument, BikeProfile
from tests.test_household import HouseholdTests

URL = "/api/ai/household/"


def policy(**fields):
    return {"kind": "life", "insurer": "Synthetic Life", "cover": "5000000", "premium": "12000", "every": "12", "currency": "INR", "renews_on": "", "nominee": "yes", "covered": ["self"], **fields}


class InsuranceTests(HouseholdTests):
    def setUp(self):
        super().setUp()
        self.owner.country, self.owner.monthly_income, self.owner.monthly_income_basis = "India", "100000", "monthly"
        self.owner.save()

    def save(self, **fields):
        reply = self.send("save_policy", policy(**fields))
        self.assertEqual(reply.status_code, 200, reply.content)
        return reply.json()

    def checks(self, page=None):
        return {row["title"]: row for row in (page or self.client.get(URL).json())["checkup"]}

    def test_life_cover_is_measured_against_income_loans_and_family_with_the_sums(self):
        self.assertEqual(self.checks()["Life cover"]["state"], "ok")  # nobody depends on this person and there is no loan
        Loan.objects.create(user=self.owner, lender="Synthetic Bank", loan_type="home", principal="3000000", remaining_balance="2500000", emi="30000", interest_rate=9, start_date=date(2025, 1, 1),
                            verification_status="confirmed", currency="INR")
        life = self.checks()["Life cover"]
        self.assertEqual(life["text"], "About ₹25,00,000.00 less than your loans.")
        child = Dependent.objects.create(user=self.owner, name="Synthetic Child", age=4, relation="child")
        self.save()
        self.save(insurer="Other money", currency="USD")
        self.save(insurer="Ended", renews_on="2020-01-31")
        self.save(insurer="Child only", covered=[str(child.pk)])
        page = self.client.get(URL).json()
        life = self.checks(page)["Life cover"]
        # 10 x 12,00,000 + 25,00,000 = 1,45,00,000; less 50,00,000 of cover = 95,00,000
        self.assertEqual((life["state"], life["text"]), ("gap", "About ₹95,00,000.00 less than this rule of thumb gives."))
        self.assertIn("Rule of thumb: 10 × ₹12,00,000.00 yearly income + ₹25,00,000.00 of loans = ₹1,45,00,000.00.", life["steps"])
        self.assertTrue(any(step.startswith("Not counted: 2 life policies") for step in life["steps"]))
        self.assertIn("rule of thumb", page["rule"]["text"])
        self.assertEqual(self.checks(page)["Home cover"]["state"], "gap")
        self.assertEqual(self.checks(self.save(cover="9500000", insurer="More"))["Life cover"]["state"], "ok")

    def test_a_loan_in_another_currency_is_named_and_never_called_no_gap(self):
        self.assertIn("No dependant and no loan is recorded", self.checks()["Life cover"]["text"])
        Loan.objects.create(user=self.owner, lender="Synthetic Abroad", loan_type="personal", principal="60000", remaining_balance="50000", emi="1000", interest_rate=5, start_date=date(2025, 1, 1), verification_status="confirmed", currency="USD")
        life = self.checks()["Life cover"]
        self.assertEqual((life["state"], life["text"]), ("unknown", "Your loans in another currency ($50,000.00) are not counted, so ALFRED cannot say whether there is a gap."))
        Dependent.objects.create(user=self.owner, name="Synthetic Child", age=4, relation="child")
        life = self.checks(self.save(cover="12000000"))["Life cover"]  # 10 x 12,00,000 is reached, the dollars are not in it
        self.assertEqual((life["state"], life["text"]), ("unknown", "Your cover reaches this rule of thumb, but $50,000.00 of loans is not counted."))

    def test_an_unknown_income_is_said_and_never_guessed(self):
        Dependent.objects.create(user=self.owner, name="Synthetic Parent", age=70, relation="parent")
        type(self.owner).objects.filter(pk=self.owner.pk).update(monthly_income=0)
        life = self.checks()["Life cover"]
        self.assertEqual(life["state"], "unknown")
        self.assertIn("does not know your income", life["text"])

    def test_health_vehicle_and_nominee_gaps_name_what_is_missing(self):
        child = Dependent.objects.create(user=self.owner, name="Synthetic Child", age=4, relation="child")
        BikeProfile.objects.create(user=self.owner, display_name="Synthetic Falcon", model_name="Falcon")
        covered = BikeProfile.objects.create(user=self.owner, display_name="Synthetic Swift", model_name="Swift")
        BikeDocument.objects.create(user=self.owner, bike_profile=covered, bike_name="Synthetic Swift", document_type="insurance", expiry_date=timezone.localdate())
        checks = self.checks(self.save(kind="health", insurer="Synthetic Health", nominee="unknown"))
        self.assertEqual(checks["Health cover"]["text"], "No running health policy is saved for Synthetic Child.")
        self.assertIn("Synthetic Falcon", checks["Vehicle cover"]["text"])
        self.assertNotIn("Synthetic Swift", checks["Vehicle cover"]["text"])
        self.assertNotIn("Nominee", checks)
        checks = self.checks(self.save(kind="health", covered=[str(child.pk)], nominee="unknown"))
        self.assertEqual(checks["Health cover"]["state"], "ok")
        self.assertIn("Life policy from Quux", self.checks(self.save(insurer="Quux", nominee="no"))["Nominee"]["text"])

    def test_bad_fields_other_peoples_family_and_old_pages_are_refused(self):
        theirs = Dependent.objects.create(user=self.other, name="Not yours", age=9, relation="child")
        for fields in ({"kind": "car"}, {"insurer": " "}, {"cover": "-1"}, {"cover": "1.234"}, {"premium": "NaN"}, {"every": "5"}, {"currency": "ZZZ"}, {"renews_on": "soon"}, {"nominee": "maybe"},
                       {"covered": [str(theirs.pk)]}, {"covered": "self"}, {"covered": [{}]}, {"extra": "1"}):
            with self.subTest(fields=fields):
                self.assertEqual(self.send("save_policy", policy(**fields)).status_code, 400)
        self.assertEqual(self.send("save_policy", policy(), revision=99).status_code, 409)
        identity = self.save()["policies"][0]["id"]
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["policies"], [])
        self.assertEqual(self.send("remove_policy", {"id": identity}).status_code, 400)
        self.client.force_login(self.owner)
        self.assertEqual(self.send("remove_policy", {"id": identity}).json()["policies"], [])

    def test_a_full_list_is_refused(self):
        with household.editing(self.owner) as data:
            data["policies"] = {str(number): policy() for number in range(household.LIMITS["policies"])}
        self.assertEqual(self.send("save_policy", policy()).status_code, 400)

    def test_renewals_join_the_expiry_list_and_the_daily_check(self):
        page = self.save(renews_on="2027-03-31")
        self.assertIn(("Life policy from Synthetic Life", "Renews", "2027-03-31"), [(row["name"], row["what"], row["on"]) for row in page["endings"]])
        titles = lambda day: [row["title"] for row in household.due_items(self.owner, day)]
        self.assertEqual((titles(date(2027, 2, 28)), titles(date(2027, 3, 1)), titles(date(2027, 4, 1))),
                         ([], ["Life policy from Synthetic Life renews 31 Mar 2027"], ["Life policy from Synthetic Life was due to renew 31 Mar 2027"]))
        self.assertEqual(insurance.LEAD, timedelta(days=30))


for _name in dir(HouseholdTests):  # only its setup and helpers are wanted
    if _name.startswith("test"):
        setattr(InsuranceTests, _name, None)
del HouseholdTests
