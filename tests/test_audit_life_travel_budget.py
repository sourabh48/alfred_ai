"""Audit 2026-12-30, TRAVEL-01 and TRAVEL-06: a trip message's budget is read right or left unknown."""
from django.test import SimpleTestCase

from apps.mobility.services.travel.understanding import clean
from apps.mobility.services.travel_conversation import extract
from apps.mobility.services.travel_discovery import value

# message, budget in rupees, scope. Every figure is worked out by hand: 1 thousand (k) = 1,000; 1 lakh (L) = 1,00,000; 1 crore = 1,00,00,000.
WHOLE, EACH = "whole_trip", "per_person"
BUDGETS = [
    ("Goa beach trip under 20000 for 4 people", 20000, WHOLE),        # "beach" is not "each"
    ("around 300 km, budget 30000", 30000, WHOLE),                    # 300 is a distance
    ("budget 1,20,000", 120000, WHOLE),
    ("budget of 1.2 lakh", 120000, WHOLE),
    ("budget 1.2L", 120000, WHOLE),
    ("₹2L for Ladakh", 200000, WHOLE),
    ("2 lakhs", 200000, WHOLE),
    ("1.5 lacs total", 150000, WHOLE),
    ("1.1 lakh", 110000, WHOLE),
    ("₹15k", 15000, WHOLE),
    ("Rs. 12,000/-", 12000, WHOLE),
    ("INR 45,000", 45000, WHOLE),
    ("0.2 crore budget", 2000000, WHOLE),
    ("budget 10-15k", 15000, WHOLE),                                  # a range: the most they will spend
    ("₹20,000 to ₹25,000", 25000, WHOLE),
    ("1-2 lakh", 200000, WHOLE),
    ("₹5000 per person", 5000, EACH),
    ("5k each for 4 people", 5000, EACH),
    ("₹6,000 a head", 6000, EACH),
    ("300 km each day, budget 20000", 20000, WHOLE),                  # each day, not each person
    ("change the budget to 30000", 30000, WHOLE),
    ("₹20000 - 24 Dec to 27 Dec", 20000, WHOLE),
    ("trek at 10k ft, budget 8000", 8000, WHOLE),
    ("₹500 rent per day, budget 9000", 9000, WHOLE),
]
UNKNOWN = [
    "under 200 km a day", "around 25 December", "around 25/12", "around 2026-12-25", "around 25-27 december", "under 3 to 5 days",
    "around 12 people", "hotel under ₹2000 per night", "₹3000 a day", "₹1500 per person per day", "increase the budget by ₹5000",
    "under 500 dollars", "a 10k ft pass", "around 2 l petrol", "budget 20", "thunder 2000",
]


class TripBudgetTests(SimpleTestCase):
    def test_budgets_are_read_as_written(self):
        for text, amount, scope in BUDGETS:
            with self.subTest(text=text):
                state, _ = extract({}, text)
                self.assertEqual((value(state, "budget"), value(state, "budget_scope")), (float(amount), scope))

    def test_what_is_not_a_budget_stays_unknown(self):
        for text in UNKNOWN:
            with self.subTest(text=text):
                self.assertIsNone(value(extract({}, text)[0], "budget"))
                numbers = [300, 200, 25, 27, 2026, 12, 2000, 3000, 1500, 500, 10000, 20, 200000]
                self.assertFalse([n for n in numbers if text not in ("thunder 2000", "increase the budget by ₹5000")
                                  and "budget" in clean({"budget_rupees": n}, text)])  # nor may the local model claim one

    def test_a_range_says_which_figure_was_used(self):
        self.assertIn("top of your range, ₹15,000", " ".join(extract({}, "budget 10-15k")[1]))

    def test_a_booking_date_is_not_a_price(self):
        for text, cost in (("Hotel booked for 24 Dec", None), ("hotel booked for 24/12", None), ("hotel booked for 2 rooms", None),
                           ("hotel booked for 24 Dec for 8000", 8000.0), ("hotel booked for around 8000", 8000.0),
                           ("hotel booked at ₹2500 per night", None), ("booked the stay for 1.2L", 120000.0),
                           ("hotel booked for 24 Dec, budget 20000", None)):
            with self.subTest(text=text):
                state, _ = extract({}, text)
                self.assertTrue(value(state, "stay_booked"))
                self.assertEqual(value(state, "booked_stay_cost"), cost)
                self.assertEqual(value(state, "budget"), 20000.0 if "budget" in text else None)
