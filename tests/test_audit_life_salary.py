"""Audit 2026-12-30, CAREER-02: Indian salary wording is read right or left unknown."""
from datetime import timedelta

from django.test import SimpleTestCase

from apps.career.services.job_intelligence import JobPostingSnapshot, job_intelligence
from apps.integrations.services import verified_intelligence

# wording, yearly low, yearly high in rupees, whether the wording gives the period. Worked out by hand: 1 lakh (L, lac) = 1,00,000;
# 1 crore = 1,00,00,000; k = 1,000; a month's pay x 12, a day's x 260.
SALARIES = [
    ("Rs 12 lacs per annum", 1200000, 1200000, True),
    ("₹12L", 1200000, 1200000, False),
    ("12 LPA", 1200000, 1200000, True),
    ("Monthly salary: ₹50,000", 600000, 600000, True),                # 50,000 x 12
    ("CTC: 12-15 LPA", 1200000, 1500000, True),
    ("CTC 12-15 L", 1200000, 1500000, False),
    ("₹8L - ₹12L p.a.", 800000, 1200000, True),
    ("5-10 Lacs P.A.", 500000, 1000000, True),
    ("6.5 lakh per annum", 650000, 650000, True),
    ("₹3.5 to 6 LPA", 350000, 600000, True),
    ("Annual CTC: ₹12,00,000", 1200000, 1200000, True),
    ("Salary ₹1,20,000 per month", 1440000, 1440000, True),           # 1,20,000 x 12
    ("₹25k-30k per month", 300000, 360000, True),                     # 25,000 x 12 and 30,000 x 12
    ("Rs. 25,000 - 30,000 PM", 300000, 360000, True),
    ("₹45,000/month", 540000, 540000, True),
    ("₹50,000 in hand per month", 600000, 600000, True),
    ("In-hand salary (per month): Rs 40,000", 480000, 480000, True),  # 40,000 x 12
    ("₹1.5 lakh per month", 1800000, 1800000, True),                  # 1,50,000 x 12
    ("₹1.2 Cr CTC", 12000000, 12000000, False),
    ("1 crore per annum", 10000000, 10000000, True),
    ("₹90,000-1.1 lakh per month", 1080000, 1320000, True),           # 90,000 is already rupees: x 12, and 1,10,000 x 12
    ("₹12,00,000 LPA", 1200000, 1200000, True),                       # already rupees; "LPA" only says a year
    ("between 12 and 15 LPA", 1200000, 1500000, True),
    ("Stipend: ₹15,000 monthly", 180000, 180000, True),
    ("₹1,000 per day", 260000, 260000, True),                         # 1,000 x 260
    ("Package 18 lakhs, 6 months notice", 1800000, 1800000, False),
    ("₹50 thousand per month", 600000, 600000, True),
    ("INR 24-30 LPA", 2400000, 3000000, True),
    ("₹10L+ per annum", 1000000, 1000000, True),
    ("between 5.5 and 8 LPA", 550000, 800000, True),
    ("Between Rs. 5.5 and 8 lakhs per annum", 550000, 800000, True),
    ("₹35,000 (gross) per month", 420000, 420000, True),              # 35,000 x 12
    ("₹50,000\nper month", 600000, 600000, True),
    ("₹50,000 per month plus incentives", 600000, 600000, True),
    # A period that belongs to something else is not the pay's: the amount stays as written and its period is not stated.
    ("Salary: ₹3,00,000 + monthly incentives", 300000, 300000, False),            # once 36 lakh
    ("₹3,00,000 CTC\nWeekly off: Sunday", 300000, 300000, False),                 # once 1.56 crore
    ("Salary ₹3,00,000\nWeekly off: Sunday", 300000, 300000, False),
    ("Salary ₹3,00,000\n Weekly off: Sunday", 300000, 300000, False),
    ("Salary: ₹25,000 + daily allowance", 25000, 25000, False),
    ("Salary: ₹25,000 + per day allowance", 25000, 25000, False),
    ("Salary ₹2,40,000 CTC, monthly performance bonus", 240000, 240000, False),
    ("CTC ₹4,50,000 plus annual bonus", 450000, 450000, False),
    ("CTC ₹4,50,000 yearly variable extra", 450000, 450000, False),
    ("5 days weekly | Salary ₹6,00,000", 600000, 600000, False),
    ("6 days weekly Salary: ₹6,00,000", 600000, 600000, False),
    ("Monthly incentives and salary ₹4,00,000 CTC", 400000, 400000, False),
    ("Daily travel allowance. Salary ₹3,60,000", 360000, 360000, False),
]
UNKNOWN = ["CTC: Rs 12", "₹12 per annum", "Rs 4.5 per annum", "₹50 per month", "CTC 3.5 to 6", "Salary: as per market", "₹12 lakh 50 thousand per annum",
           "a tank of 12 L", "Not disclosed"]


class IndianSalaryTests(SimpleTestCase):
    def test_salaries_are_read_as_written(self):
        for text, low, high, stated in SALARIES:
            with self.subTest(text=text):
                pay = job_intelligence._parse_salary_text(text, require_context=True) or job_intelligence._parse_salary_text(text)
                self.assertIsNotNone(pay)
                self.assertEqual((*job_intelligence._annualize_salary_range(pay["salary_min"], pay["salary_max"], pay["period"]), pay["currency"], pay["period_stated"]),
                                 (low, high, "INR", stated))

    def test_what_cannot_be_a_salary_stays_unknown(self):
        for text in UNKNOWN:
            with self.subTest(text=text):
                self.assertIsNone(job_intelligence._parse_salary_text(text))

    def test_a_posting_page_gives_no_tiny_rupee_salary(self):
        page = {"baseSalary": {"currency": "INR", "value": {"minValue": 12, "maxValue": 15, "unitText": "YEAR"}}}
        self.assertEqual(job_intelligence._extract_salary(page, "")[:2], (0.0, 0.0))

    def test_canadian_dollars_are_not_us_dollars(self):
        self.assertEqual(job_intelligence._parse_salary_text("$120,000 CAD per year")["currency"], "CAD")
        self.assertEqual(job_intelligence._parse_salary_text("$120,000 per year")["currency"], "USD")

    def test_a_job_feed_keeps_the_lakhs_beside_the_number(self):
        for text in ("Pay: Rs 12 lacs per annum plus bonus", "Pay: ₹12L per annum"):
            with self.subTest(text=text):
                pay = job_intelligence._parse_salary_text(verified_intelligence._salary_snippet(text))
                self.assertEqual(pay["salary_min"], 1200000)
