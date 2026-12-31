"""TEST-03 (audit 2026-12-30): one loan case per planner worked out month by month on paper. No figure comes from ALFRED's own functions."""
from datetime import date
from decimal import Decimal as D

from django.test import SimpleTestCase

from apps.loans.services.debt_strategies import compare as strategies
from apps.loans.services.foreclosure_planner import plan
from apps.loans.services.prepayment import simulate
from apps.loans.services.scenarios import compare as scenario

START = date(2027, 1, 1)


class HandWorkedPlannerTests(SimpleTestCase):
    def test_prepayment(self):
        # 1,00,000 at 12% (1% a month), EMI 40,000: interest 1,000 -> 61,000; 610 -> 21,610; 216.10 -> last payment 21,826.10. Interest 1,826.10.
        # After prepaying 20,000: 800 -> 40,800; 408 -> 1,208; 12.08 -> last payment 1,220.08. Interest 1,220.08, so 606.02 saved, same 3 months.
        result = simulate(balance="100000", emi="40000", annual_rate="12", amount="20000")
        self.assertEqual((result["baseline"]["months"], result["baseline"]["total_interest"]), (3, D("1826.10")))
        self.assertEqual((result["after"]["months"], result["after"]["total_interest"]), (3, D("1220.08")))
        self.assertEqual((result["interest_saved"], result["months_saved"]), (D("606.02"), 0))

    def test_debt_strategies(self):
        # A: 60,000 at 2% a month, EMI 20,000. B: 30,000 at 1%, EMI 10,000. 10,000 extra, so 40,000 a month.
        # Avalanche (extra to A): A 61,200-30,000=31,200; 624 -> 1,824; 36.48 -> 0. B 300 -> 20,300; 203 -> 10,503; 105.03 -> 0.
        #   Interest 1,200+624+36.48 + 300+203+105.03 = 2,468.51.
        # Snowball (extra to B): A 41,200; 824 -> 22,024 - 9,597 left over from B = 12,427; 248.54 -> 0. B 10,300; 103 -> 403, cleared by the extra.
        #   Interest 1,200+824+248.54 + 300+103 = 2,675.54.
        # Fund (extra kept): A 41,200; 22,024; 440.48 -> 2,464.48. B 20,300; 10,503; 105.03 -> 608.03. The fund of 30,000 clears both in month 3
        #   and 26,927.49 is left. Interest 1,200+824+440.48 + 300+203+105.03 = 3,072.51.
        loans = [{"name": "A", "balance": "60000", "rate": "24", "emi": "20000"}, {"name": "B", "balance": "30000", "rate": "12", "emi": "10000"}]
        rows = {item["key"]: item for item in strategies(loans, start=START, monthly_extra="10000")["strategies"]}
        for key, interest in (("avalanche", "2468.51"), ("snowball", "2675.54"), ("foreclosure_fund", "3072.51")):
            with self.subTest(key=key):
                self.assertEqual((rows[key]["total_interest"], rows[key]["months"]), (interest, 3))
        self.assertEqual(rows["avalanche"]["total_paid"], "92468.51")
        self.assertEqual(rows["snowball"]["order"], [{"name": "B", "month": "2027-02"}, {"name": "A", "month": "2027-03"}])
        self.assertEqual(rows["foreclosure_fund"]["fund_left"], "26927.49")

    def test_foreclosure_planner(self):
        # 1,00,000 at 12%, EMI 20,000. Left: 81,000; 61,810; 42,428.10; 22,852.38; 3,080.90; 0.
        # Interest 1,000 + 810 + 618.10 + 424.28 + 228.52 + 30.81 = 3,111.71 over 6 months.
        # Saving 30,000 a month: month 2 has 60,000 against 61,810; month 3 has 90,000 against 42,428.10 + 2% (848.56) + 18% GST (152.74).
        # Closed in month 3 with 46,570.60 left. Interest 2,428.10, so 683.61 avoided for a 1,001.30 charge: 317.69 worse than keeping the EMI.
        result = plan({"name": "Synthetic", "balance": "100000", "rate": "12", "emi": "20000"}, start=START, savings=["30000"],
                      terms={"basis": "estimated", "percent": D("2"), "gst_percent": D("18"), "source": "synthetic"})
        self.assertEqual((result["keep_emi"]["interest"], result["keep_emi"]["closes"]), (D("3111.71"), "2027-06"))
        option = result["options"][0]
        self.assertEqual((option["months"], option["interest"], option["fee"], option["net_saving"], option["left_after_closing"]),
                         (3, D("2428.10"), D("1001.30"), D("-317.69"), D("46570.60")))
        self.assertEqual(result["recommendation"]["plan"], "do_not_foreclose")

    def test_scenarios(self):
        # EMI on 1,00,000 at 1% for 12 months = 1,000 x 1.01^12 / (1.01^12 - 1) = 1,126.825 / 0.126825 = 8,884.88.
        loan, _ = scenario("new_loan_or_pay", {"amount": "100000", "rate": "12", "months": "12"})["options"]
        self.assertEqual((loan["monthly_cash_flow"], loan["months"]), (D("-8884.88"), 12))
        # Consolidating 60,000 at 24% and 30,000 at 12% (EMIs 20,000 and 10,000), kept: A 1,200; 824; 440.48; 49.29. B 300; 203; 105.03; 6.08.
        # A leaves 41,200; 22,024; 2,464.48; 0. B leaves 20,300; 10,503; 608.03; 0. Interest 2,513.77 + 614.11 = 3,127.88 in 4 months.
        loans = [{"id": 1, "name": "A", "balance": "60000", "rate": "24", "emi": "20000"}, {"id": 2, "name": "B", "balance": "30000", "rate": "12", "emi": "10000"}]
        keep, merged = scenario("consolidate_or_keep", {"rate": "0", "months": "10", "fee_percent": "1"}, loans=loans)["options"]
        self.assertEqual((keep["total_interest"], keep["months"]), (D("3127.88"), 4))
        self.assertEqual((merged["fees"], merged["total_repaid"], merged["monthly_cash_flow"]), (D("900.00"), D("90900.00"), D("-9090.00")))
