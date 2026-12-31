"""AI-09, AI-10, AI-11: a figure must be the recorded value of the thing its sentence names, amounts in words and saved trip
details are checked too, and "How I got this" says only what is true."""
from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.ml_engine.services.answer_trace import how
from apps.ml_engine.services.hybrid_intelligence import _cited_web_figures, present_answer


def loan(number, **amounts):
    return {"ref": f"loan-{number}", "classification": "canonical_record", "available": True, "data": {
        "tenure_months": 60, "months_remaining_by_schedule": 17, "start_date": "2024-03-05",
        "amounts": {field: {"amount": value, "currency": None} for field, value in amounts.items()}}}


class RecordFigureTests(SimpleTestCase):
    LOANS = [loan(1, principal="500000.00", emi="12000.00", remaining_balance="210000.00", total_paid="290000.00"),
             loan(2, principal="800000.00", emi="19000.00", remaining_balance=None, total_paid="100000.00")]

    def shown(self, answer):
        return not present_answer({"answer": answer, "sources": self.LOANS, "provider": "ollama"}, "finance")["narrative_withheld"]

    def test_true_sentences_stay(self):
        for answer in ("The EMI is 12,000 and the balance is 2,10,000 [loan-1].",
                       "17 EMIs remain [loan-1], which began on 5 March 2024.",
                       "Loan one [loan-1]:\n- EMI: 12,000\n- Principal: 5,00,000\nLoan two [loan-2]:\n- EMI: 19,000",
                       "You owe 2,10,000 on it [loan-1]. The recorded principal was 5,00,000 [loan-1]."):
            self.assertTrue(self.shown(answer), answer)

    def test_a_recorded_figure_under_the_wrong_name_or_loan_is_withheld(self):
        for answer in ("The EMI is 5,00,000 [loan-1].",                                      # that is the principal
                       "5,00,000 is the EMI [loan-1].",
                       "The first loan has 2,10,000 outstanding [loan-1].\nThe second has 2,10,000 outstanding [loan-2].",  # loan one's balance
                       "The balance is 8,00,000 [loan-2].",                                  # its balance is not recorded
                       "Loan one [loan-1]:\n- EMI: 19,000\nLoan two [loan-2]:\n- EMI: 19,000"):
            self.assertFalse(self.shown(answer), answer)

    def test_each_label_belongs_to_its_own_figure(self):
        for answer in ("Your loan of 500000 has an EMI of 12000 [loan-1].",
                       "12000 is your EMI, 210000 is your balance [loan-1].",
                       "You pay 12000 a month on a principal of 500000 [loan-1].",
                       "You pay 12,000 for a principal of 5,00,000 [loan-1].",
                       "Of the 5,00,000 you borrowed, 2,90,000 is paid so far [loan-1].",
                       "The EMI is Rs. 12,000 and Rs.2,10,000 is outstanding [loan-1].",
                       "You still owe 2.1 lakh [loan-1].",                                   # 2.1 x 1,00,000 = 2,10,000
                       "Your EMI runs for 17 months more [loan-1].", "EMIs remaining: 17 [loan-1]."):
            self.assertTrue(self.shown(answer), answer)
        for answer in ("You pay 5,00,000 for the EMI [loan-1].", "5,00,000 (EMI) [loan-1].", "12000 is your balance, 210000 is your EMI [loan-1].", "The EMI, as recorded, is 5,00,000 [loan-1].",
                       "The EMI is Rs. 5,00,000 [loan-1].", "You pay 210000 a month on a principal of 12000 [loan-1]."):
            self.assertFalse(self.shown(answer), answer)

    def test_figures_joined_to_their_unit_are_seen(self):
        for answer in ("You owe Rs.987654 on it [loan-1].", "You owe Rs987654 on it [loan-1].", "You owe 9lakh on it [loan-1].",
                       "You owe 987654rupees on it [loan-1].", "You owe 210000 lakh on it [loan-1]."):
            self.assertFalse(self.shown(answer), answer)

    def test_a_count_never_stands_for_an_amount(self):
        sources = [{**self.LOANS[0], "data": {**self.LOANS[0]["data"], "missed_payments": 0}}]
        def shown(answer): return not present_answer({"answer": answer, "sources": sources, "provider": "ollama"}, "finance")["narrative_withheld"]
        self.assertFalse(shown("Your remaining balance is 0 [loan-1]."))  # it is 2,10,000; 0 is the missed payments
        self.assertFalse(shown("Your EMI is 17 [loan-1]."))               # 17 is the months left
        for answer in ("You have 0 missed payments [loan-1].", "Missed payments: 0 [loan-1].", "Missed EMI payments: 0 [loan-1].",
                       "Your EMI continues for 17 more monthly payments [loan-1]."):
            self.assertTrue(shown(answer), answer)

    def test_a_heading_before_the_first_reference_may_name_the_currency(self):
        rupees = [{**item, "data": {**item["data"], "amounts": {"emi": {"amount": amount, "currency": "INR"}}}}
                  for item, amount in zip(self.LOANS, ("12000.00", "19000.00"))]
        answer = "Your loans, all in {}:\n- EMI 12,000 [loan-1]\n- EMI 19,000 [loan-2]"
        for currency, withheld in (("INR", False), ("USD", True)):
            result = present_answer({"answer": answer.format(currency), "sources": rupees, "provider": "ollama"}, "finance")
            self.assertEqual(result["narrative_withheld"], withheld, currency)

    def test_amounts_in_words_are_checked(self):
        for answer in ("About five lakh is still outstanding on the loan.", "Around two and a half lakh is left on the loan [loan-1]."):
            self.assertFalse(self.shown(answer), answer)

    def test_a_web_line_is_checked_against_the_source_it_cites(self):
        sources = [{"ref": "web-1", "classification": "public_web_result", "data": {"snippet": "Bank A pays 7.1 percent."}},
                   {"ref": "web-2", "classification": "public_web_result", "data": {"snippet": "Bank B pays 6.5 percent, on up to five lakh."}}]
        answer = "Bank A pays 7.1 percent [web-1].\nBank B pays 6.5 percent on five lakh [web-2].\nBank B pays 7.1 percent [web-2].\nBank A covers ten lakh [web-1]."
        self.assertEqual(_cited_web_figures(answer, sources), "Bank A pays 7.1 percent [web-1].\nBank B pays 6.5 percent on five lakh [web-2].")

    def test_both_ends_of_a_range_have_its_scale(self):
        sources = [{"ref": "web-1", "classification": "public_web_result", "data": {"snippet": "Fees are between 5 and 7 lakh. Take 2 and 9 lakh."}}]
        self.assertEqual(_cited_web_figures("Fees are 5 to 7 lakh [web-1].", sources), "Fees are 5 to 7 lakh [web-1].")
        self.assertEqual(_cited_web_figures("Take 2 lakh [web-1].", sources), "")  # "2 and 9 lakh" is not a range

    def test_a_web_amount_in_words_equals_the_same_amount_in_digits(self):
        for said, source in (("five lakh rupees", "Rs 5 lakh"), ("Rs 5 lakh", "five lakh rupees"), ("5,00,000 rupees", "Rs 5-10 lakh"),
                             ("two and a half crore", "Rs.2.5 crore"), ("Rs.5lakh", "Rs 5,00,000")):
            answer = f"The cover is {said} [web-1]."
            sources = [{"ref": "web-1", "classification": "public_web_result", "data": {"snippet": f"Cover of {source} each."}}]
            self.assertEqual(_cited_web_figures(answer, sources), answer, said)
        sources = [{"ref": "web-1", "classification": "public_web_result", "data": {"snippet": "Cover of Rs 5 lakh each."}}]
        for wrong in ("six lakh rupees", "Rs 5 crore", "Rs.6lakh"):
            self.assertEqual(_cited_web_figures(f"The cover is {wrong} [web-1].", sources), "", wrong)


class TravelFigureTests(SimpleTestCase):
    SOURCES = [{"ref": "travel-trips", "classification": "owner_saved_trips", "data": {"trips": [
        {"title": "Synthetic Hills", "start_date": "2027-03-05", "end_date": "2027-03-09"}]}},
        {"ref": "bike-service", "classification": "owner_bike_service_history", "data": {"services": [{"odometer_km": 12000, "next_service_km": 15000}]}}]

    def answer(self, text):
        return present_answer({"answer": text, "sources": self.SOURCES, "provider": "ollama"}, "travel", "q", asked="q")["answer"]

    def test_saved_dates_and_distances_stay_and_invented_ones_go(self):
        # 5 to 9 March is 4 nights and 5 days.
        true = ("Synthetic Hills starts on 5 March 2027 and lasts 5 days [travel-trips].\nYour next service is at 15,000 km [bike-service].\n"
                "Carry 2 litres of water.")
        self.assertEqual(self.answer(true), true)
        reply = self.answer(true + "\nIt ends on 12 March 2027 [travel-trips].\nThe last service was at 14,200km [bike-service].")
        self.assertNotIn("12 March", reply)
        self.assertNotIn("14,200", reply)
        self.assertIn("15,000 km", reply)
        self.assertIn("were removed", reply)
        self.assertIn("did not match your saved trips", self.answer("It ends on 12 March 2027 [travel-trips]."))

    def test_counts_days_to_go_and_dates_without_a_reference(self):
        # 21 February to 5 March 2027 is 7 + 5 = 12 days.
        with patch("apps.ml_engine.services.hybrid_intelligence.date", wraps=date) as clock:
            clock.today.return_value = date(2027, 2, 21)
            for true in ("You have 1 saved trip [travel-trips].", "Today is 21 February 2027 and it starts in 12 days [travel-trips].",
                         "On 7 March 2027 you are still in Synthetic Hills [travel-trips].", "Pack on 21 February.\nDay 2 is 6 March.",
                         "Carry 2 litres of water and 30 sachets."):
                self.assertEqual(self.answer(true), true)
            for false in ("You have 4 saved trips [travel-trips].", "It starts in 13 days [travel-trips].", "It ends on 12 March 2027.",
                          "It ends on 2027-03-12.", "It ends on March 12, 2027.", "It ends on 12/03/2027.", "It starts on 5 March 2028."):
                self.assertNotIn(false.split(" [")[0], self.answer(false))
            self.assertNotIn("12 days", self.answer("Synthetic Hills lasts 12 days [travel-trips]."))  # it lasts 5; it starts in 12
            for known in ("Rohtang Pass usually opens by 15 May.", "Synthetic Hills starts in 12 days [travel-trips]."):
                self.assertEqual(self.answer(known), known)
            self.assertNotIn("15 May", self.answer("Synthetic Hills ends on 15 May."))
            with patch.object(self, "SOURCES", []):  # nothing saved: a general answer
                self.assertEqual(self.answer("You can cross Rohtang Pass from 15 May."), "You can cross Rohtang Pass from 15 May.")

    def test_the_number_of_saved_trips_is_exact(self):
        trips = [{"title": f"Synthetic {n}", "start_date": f"2027-03-0{n}", "end_date": f"2027-03-0{n}"} for n in (1, 2, 3)]
        with patch.object(self, "SOURCES", [{**self.SOURCES[0], "data": {"trips": trips}}]):
            for true in ("You have 3 saved trips [travel-trips].", "You have 2 upcoming trips [travel-trips].", "You have 2 trips in March [travel-trips]."):
                self.assertEqual(self.answer(true), true)
            self.assertNotIn("1 saved trip", self.answer("You have 1 saved trip [travel-trips]."))


class TraceTests(SimpleTestCase):
    def test_gemini_steps_name_the_saved_facts_that_went(self):
        fact = {"ref": "a" * 32, "classification": "owner_verified_public_statement"}
        self.assertIn("with 2 saved facts you marked Not private", how({"provider": "gemini", "sources": [fact, fact]})["steps"][0])
        plain = how({"provider": "gemini", "sources": [{"ref": "web-1", "classification": "public_web_result"}]})["steps"][0]
        self.assertIn("Sent the public question and public web or law text. None", plain)

    def test_the_figure_step_says_what_was_checked(self):
        steps = how({"provider": "ollama", "sources": [], "cited_record_figures": True})["steps"]
        self.assertIn("under that name in the record its line cites", steps[-1])
