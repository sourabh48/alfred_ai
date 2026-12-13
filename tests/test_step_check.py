"""The local model's written sums are worked out again exactly; correct chains and rounding are left alone (2026-12-13)."""
from django.test import SimpleTestCase

from apps.ml_engine.services.step_check import correct


class StepCheckTests(SimpleTestCase):
    def test_a_wrong_step_is_fixed_and_carried_through_to_the_answer(self):
        self.assertEqual(correct("10% of 2,500 = 260. 2,500 + 260 = 2,760. Each pays 2,760 ÷ 4 = 690.\nAnswer: ₹690"),
                         ("10% of 2,500 = 250. 2,500 + 250 = 2,750. Each pays 2,750 ÷ 4 = 687.50.\nAnswer: ₹687.50", 1))
        self.assertEqual(correct("5 × 86 = 86 + 86 = 172; 172 + 86 = 268. Answer: 268 km"),
                         ("5 × 86 = 86 + 86 = 172; 172 + 86 = 258. Answer: 258 km", 1))
        self.assertEqual(correct("Rent ₹5,607 + ₹9,620 = ₹15,327 in all"), ("Rent ₹5,607 + ₹9,620 = ₹15,227 in all", 1))
        self.assertEqual(correct("1,20,000 x 2 = 2,40,001, so 2,40,001 / 3 = 80,000"), ("1,20,000 x 2 = 2,40,000, so 2,40,000 / 3 = 80,000", 1))

    def test_right_chains_rounding_and_words_are_left_alone(self):
        for text in ("Add: 1,120.9 + 224.18 = (1,120 + 224) + (0.9 + 0.18) = 1,344 + 1.08 = 1,345.08. Total: 11,209 + 1,345.08 = 12,554.08.",
                     "826 × 5 = 826 + 826 = 1,652; 1,652 + 826 = 2,478. Total: 2,478 + 52 = 2,530.",  # adding up in steps
                     "Step 1: 6 ÷ 1/3 = 18. Step 2: 18 ÷ 1/5 = 90.",  # a fraction written together is one number
                     "2/3 * 10 = 6.67 and 45,000 / 3,500 = 13 weeks",  # rounded to the last digit, or up to whole weeks
                     "Rest of July: 31 - 5 = 26. Aug +31 = 57. On 2026-12-13 = today.", "No sums here.", ""):
            self.assertEqual(correct(text), (text, 0))
        many = "1 + 1 = 3. 2 + 2 = 5. 3 + 3 = 7. Answer: 7"
        self.assertEqual(correct(many), (many, 0))  # three wrong steps: more likely misread than miscounted
