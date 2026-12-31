"""L3-ENERGY: units, cost per unit and typed slabs on electricity bills. Synthetic billers and figures only."""
from datetime import date

from django.test import SimpleTestCase

from apps.ml_engine.services import bills, household
from tests.test_bills import URL, BillsTests, bill


class ElectricityTests(BillsTests):
    def start(self, **fields):
        return self.send("save_bill", bill(**{"amount": "1200", "units": "150", **fields})).json()["bills"][0]["id"]

    def test_units_follow_the_bill_when_it_is_paid_and_come_back_when_that_is_undone(self):
        identity = self.start()
        self.send("pay_bill", {"id": identity, "amount": "1225", "on": "2027-01-30"})  # 25 of it was a late fee: the cost of a unit is the bill's own
        row = self.row()
        self.assertEqual((row["units"], row["amount"]), ("", ""))
        self.assertEqual([(line["due"], line["units"], line["per_unit"], line["change"]) for line in row["energy"]], [("2027-01-31", "150", "₹8.00", "")])
        self.send("save_bill", {**bill(due_on="2027-02-28", amount="1000", units="120.5"), "id": identity})
        newest, older = self.row()["energy"]
        # 150 - 120.5 = 29.5 fewer, 29.5 / 150 = 19.67%; 1000 / 120.5 = 8.2988
        self.assertEqual((newest["per_unit"], newest["change"], newest["paid"], older["paid"]), ("₹8.30", "29.5 units less (19.7%) than the bill due 31 Jan 2027", False, True))
        self.send("pay_bill", {"id": identity, "amount": "1000", "on": "2027-02-20"})
        self.assertEqual(self.send("unpay_bill", {"id": identity}).json()["bills"][0]["units"], "120.5")

    def test_units_can_be_added_to_a_bill_paid_before_and_unknown_units_stay_unknown(self):
        identity = self.start(units="")
        self.send("pay_bill", {"id": identity, "amount": "1200", "on": "2027-01-30"})
        self.assertEqual([(line["units"], line["per_unit"], line["change"]) for line in self.row()["energy"]], [("", "", "")])
        self.assertEqual(self.send("set_units", {"id": identity, "due": "2027-01-31", "units": "1,200"}).json()["bills"][0]["energy"][0]["per_unit"], "₹1.00")
        for fields in ({"due": "2027-03-31", "units": "5"}, {"due": "2027-01-31", "units": "-5"}, {"due": "2027-01-31", "units": "NaN"}, {"due": "2027-01-31", "units": ""}, {"due": "2027-01-31"}, {"due": [], "units": "5"}):
            self.assertEqual(self.send("set_units", {"id": identity, **fields}).status_code, 400, fields)
        water = self.send("save_bill", bill(name="Synthetic Water", kind="water", units="12")).json()["bills"]
        water = next(row for row in water if row["kind"] == "water")
        self.assertEqual((water["units"], water["energy"]), ("", []))
        self.assertEqual(self.send("set_units", {"id": water["id"], "due": "2027-01-31", "units": "5"}).status_code, 400)

    def test_a_bill_saved_before_units_existed_still_works(self):
        identity = self.start()
        with household.editing(self.owner) as data:
            data["bills"][identity]["paid"] = [{"amount": "900.00", "on": "2026-12-20", "due": "2026-12-31", "asked": "900.00"}]
            del data["bills"][identity]["units"], data["bills"][identity]["slabs"]
        self.assertEqual([line["units"] for line in self.row()["energy"]], ["", ""])
        self.assertEqual(self.send("unpay_bill", {"id": identity}).json()["bills"][0]["due_on"], "2026-12-31")

    def test_slabs_are_only_what_the_person_typed_and_their_sum_is_shown(self):
        identity = self.start()
        rows = [{"upto": "100", "rate": "3.5"}, {"upto": "", "rate": "6.25"}]
        saved = self.send("save_slabs", {"id": identity, "on": "2027-01-10", "rows": rows}).json()["bills"][0]
        # 100 x 3.5 + 50 x 6.25 = 662.50; 1200 - 662.50 = 537.50; 10 x 6.25 = 62.50
        self.assertEqual(saved["energy"][0]["slabs"], "By your slabs: 100 × 3.5 + 50 × 6.25 = ₹662.50; the other ₹537.50 is fixed charges, tax and anything else on the bill. "
                         "The last units cost ₹6.25 each, so 10 fewer would have saved about ₹62.50 before tax.")
        self.send("save_bill", {**bill(amount="1200", units="100"), "id": identity})  # the slabs stay when the bill changes, and exactly 100 units end in the first one
        self.assertIn("100 × 3.5 = ₹350.00", self.row()["energy"][0]["slabs"])
        self.send("save_bill", {**bill(amount="300", units="100"), "id": identity})
        self.assertIn("more than the bill", self.row()["energy"][0]["slabs"])
        self.send("save_slabs", {"id": identity, "on": "2027-01-10", "rows": [{"upto": "80", "rate": "0"}]})
        self.assertIn("stop at 80 units", self.row()["energy"][0]["slabs"])
        for bad in ([{"upto": "", "rate": "1"}, {"upto": "9", "rate": "1"}], [{"upto": "100", "rate": "1"}, {"upto": "100", "rate": "2"}], [{"upto": "0", "rate": "1"}], [{"upto": "5", "rate": ""}], [{"upto": "5"}],
                    [{"upto": "5", "rate": "1"}] * 9, "x"):
            self.assertEqual(self.send("save_slabs", {"id": identity, "on": "2027-01-10", "rows": bad}).status_code, 400, bad)
        self.assertEqual(self.send("save_slabs", {"id": identity, "on": "", "rows": rows}).status_code, 400)
        self.assertEqual(self.send("save_slabs", {"id": identity, "on": "2027-01-10", "rows": []}).json()["bills"][0]["slabs"], {})
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["bills"], [])
        self.assertEqual(self.send("save_slabs", {"id": identity, "on": "2027-01-10", "rows": rows}).status_code, 400)


class UnitsReadTests(SimpleTestCase):
    def test_units_are_read_only_when_the_bill_says_them_once(self):
        head = "Synthetic Power electricity bill\nTotal amount payable: Rs. 1,840.50\nDue date: 31/01/2027\n"
        for line, units in (("Units consumed: 245", "245"), ("Billed Units (kWh) : 1,245.5", "1245.5"), ("Total consumption 98 kWh", "98"), ("Units consumed 245\nBilled units 245", "245"),
                            ("Units consumed 245\nBilled units 250", ""), ("Units consumed  Previous 1234  Present 1479", ""), ("Consumption charges Rs. 1200", ""), ("Units consumed 10/01/2027", ""), ("Slab 0-100 units 3.50", ""),
                            ("Consumption 40% less than last month", ""), ("", "")):
            with self.subTest(line=line):
                self.assertEqual(bills.read(head + line, date(2027, 1, 20))["fields"]["units"], units)
        self.assertEqual(bills.read("Synthetic water bill\nConsumption 40\nAmount payable Rs. 200.00", date(2027, 1, 20))["fields"]["units"], "")


for _name in dir(BillsTests):  # only its setup and helpers are wanted
    if _name.startswith("test"):
        setattr(ElectricityTests, _name, None)
del BillsTests
