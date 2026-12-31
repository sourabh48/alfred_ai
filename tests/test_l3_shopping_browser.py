"""L3-SHOP on the real Shopping page. Synthetic shops and prices."""
from apps.expenses.models import Expense
from apps.ml_engine.services import household
from tests.test_l3_food_browser import L3Pages


class ShoppingBrowserTests(L3Pages):
    def test_two_choices_are_added_priced_and_compared(self):
        Expense.objects.create(user=self.owner, amount="18000", transaction_date=self.today, direction="debit", classification="expense", merchant="Synthetic kettle", currency="INR")
        self.login()
        self.open("/household/shopping/")
        self.shows("buyItems", "Nothing here yet.")
        self.memory_click("#buySummary")
        self.fill(buyName="Synthetic <b>kettle</b>", buyWhy="want", buyTarget="18000")
        self.browser.execute_script("document.getElementById('buyName').value='Synthetic kettle'")
        self.memory_click("#buyForm button[type=submit]")
        self.shows("buyItems", "Synthetic kettle")
        for name, delivery, life in (("Shop <b>one</b>", "0", "10"), ("Shop two", "500", "5")):
            self.memory_click('#buyItems [data-act="option"]:not([data-option])')
            self.fill(optionName=name, optionDelivery=delivery, optionLife=life)
            self.memory_click("#optionForm button[type=submit]")
            self.shows("buyItems", name)
        self.memory_click('#buyItems li:nth-child(1) [data-act="price"]')
        self.fill(priceAmount="30000", priceSource="Synthetic shop window")
        self.memory_click("#priceForm button[type=submit]")
        self.shows("buyItems", "₹30,000.00 in total")
        self.memory_click('#buyItems li:nth-child(2) [data-act="price"]')
        self.memory_click("#recordList [data-ref]")
        self.shows("buyItems", "Shop <b>one</b> costs the least for each year you would use it. It is not the cheapest to buy.")
        self.assertIn("Target reached", self.text("buyItems"))
        self.assertIn("(From your own records)", self.text("buyItems"))
        self.memory_click('#buyItems [data-act="option"][data-option]')
        self.browser.execute_script("document.getElementById('priceCard').hidden=false; document.getElementById('priceTitle').textContent='A price'")
        self.audit("shopping")
        for _ in range(2):
            self.memory_click('#buyItems [data-act="remove_buy"]')
        self.shows("buyItems", "Nothing here yet.")
        self.assertEqual(household.load(self.owner)["buys"], {})


def load_tests(loader, tests, pattern):  # not the imported base class
    return loader.loadTestsFromTestCase(ShoppingBrowserTests)
