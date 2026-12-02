"""UI2-004: the one money format the server writes, which Alfred.formatCurrency matches in the browser."""
from django.test import SimpleTestCase

from alfred_ai.services.currency import money_text


class MoneyTextTests(SimpleTestCase):
    def test_indian_grouping_sign_first_half_up_paise(self):
        for value, code, expected in (
            ("1234567.891", "INR", "₹12,34,567.89"), ("-500", None, "-₹500.00"), ("0.005", "INR", "₹0.01"),
            ("-0.001", "INR", "₹0.00"), ("999", "", "₹999.00"), ("100000", "INR", "₹1,00,000.00"),
            ("1000000", "USD", "$10,00,000.00"), ("99.5", "GBP", "£99.50"), ("12.3", "EUR", "€12.30"), ("7", "AED", "AED 7.00"),
        ):
            with self.subTest(value=value, code=code):
                self.assertEqual(money_text(value, code), expected)

    def test_assistant_and_home_text_use_it(self):
        from apps.ml_engine.services import assistant_actions, task_bots
        self.assertEqual(task_bots._amount(1234567, "INR"), "₹12,34,567.00")
        self.assertEqual(assistant_actions._money(1234567, "USD"), "$12,34,567.00")
