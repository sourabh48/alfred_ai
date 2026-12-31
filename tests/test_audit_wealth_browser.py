"""INV-01 to INV-04, INV-10, LOAN-07 and LOAN-10 (audit 2026-12-30) on the real pages."""
from datetime import date, timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from tests import test_user_data_browser as pages


class WealthAuditBrowserTests(pages.UserDataBrowserTests):
    def open(self, path):
        self.browser.get(self.live_server_url + path)
        self.settle_page()

    def fill(self, **values):
        for element, value in values.items():
            self.browser.execute_script("const e=document.getElementById(arguments[0]); e.value=arguments[1]; e.dispatchEvent(new Event('change',{bubbles:true}))", element, value)

    def test_a_share_saved_after_a_fund_does_not_keep_the_funds_code(self):
        from apps.investments.models import Investment
        self.login()
        self.open("/investments/#tab-add")
        self.fill(investmentName="Synthetic picked fund", investmentType="mutual_fund", investmentInvested="100", investmentCurrent="110",
                  investmentUnits="1.2345", investmentFundCode="123456")
        self.memory_click('#investmentForm button[type="submit"]')
        self.wait.until(lambda _: Investment.objects.filter(asset_name="Synthetic picked fund").exists() and self.active_requests == 0)
        self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('investmentName').value === ''"))
        self.fill(investmentName="Synthetic plain share", investmentType="equity", investmentInvested="100", investmentCurrent="110", investmentUnits="2.12345678")
        self.memory_click('#investmentForm button[type="submit"]')
        self.wait.until(lambda _: Investment.objects.filter(asset_name="Synthetic plain share").exists() and self.active_requests == 0)
        self.assertEqual(Investment.objects.get(asset_name="Synthetic picked fund").amfi_scheme_code, "123456")
        self.assertFalse(Investment.objects.get(asset_name="Synthetic plain share").amfi_scheme_code)
        self.assertEqual([self.browser.execute_script("return riskWords(arguments[0])", level) for level in ("VERY HIGH", "MODERATE", "UNKNOWN")],
                         ["Very high", "Medium", "Not known yet"])

    def test_a_second_equal_payment_on_one_day_is_explained(self):
        from apps.investments.models import Investment
        day = timezone.localdate() - timedelta(days=400)
        fund = Investment.objects.create(user=self.scenario["user"], asset_type="mutual_fund", asset_name="Synthetic paid fund", currency="INR",
                                         invested_amount=200, current_value=220)
        fund.instalments.create(user=self.scenario["user"], paid_on=day, amount=100)
        self.login()
        self.open("/investments/#tab-holdings")
        box = f'[data-instalments="{fund.pk}"]'
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, box))
        self.browser.execute_script("""const f=document.querySelector(arguments[0]+' [data-instalments-form]'); f.closest('details').open=true;
            f.elements.paid_on.value=arguments[1]; f.elements.amount.value='100'; f.requestSubmit();""", box, day.isoformat())
        self.wait.until(lambda _: "save one payment for both together" in self.text(f"{box} [data-instalments-status]", self.By.CSS_SELECTOR))
        self.assertEqual(fund.instalments.count(), 1)

    def test_the_card_payment_day_is_saved_and_a_loan_waiting_to_close_can_get_a_corrected_letter(self):
        from apps.expenses.models import BankAccount
        from apps.loans.models import CreditCardStatement, Loan
        user, today = self.scenario["user"], timezone.localdate()
        card = BankAccount.objects.create(user=user, bank_name="Synthetic Card", account_number="0001", account_type="credit")
        statement = CreditCardStatement.objects.create(user=user, card=card, statement_date=today - timedelta(days=30), due_date=today - timedelta(days=10),
                                                       statement_balance=1000, minimum_due=100)
        waiting = Loan.objects.create(user=user, loan_type="personal", lender="Synthetic Waiting Bank", loan_account_number="SYNTH-1", principal=1000,
                                      remaining_balance=500, interest_rate=12, emi=100, tenure_months=12, start_date=date(2026, 1, 1),
                                      verified_at=timezone.now(), status="foreclosure_pending", is_active=False)
        self.login()
        self.open("/loans/")
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, f"cardPaidOn{statement.pk}"))
        self.fill(**{f"cardPay{statement.pk}": "1000", f"cardPaidOn{statement.pk}": (today - timedelta(days=5)).isoformat()})
        self.browser.execute_script("document.querySelector(arguments[0]).click()", f'[data-card-pay="{statement.pk}"]')
        self.wait.until(lambda _: "Paid in full, late" in self.browser.execute_script("return document.getElementById('creditCardTable')?.textContent || ''"))
        statement.refresh_from_db()
        self.assertEqual((statement.amount_paid, statement.paid_on), (1000, today - timedelta(days=5)))
        button = self.browser.execute_script("return document.querySelector(arguments[0])?.textContent", f'[data-do="prepareForeclosure"][data-id="{waiting.pk}"]')
        self.assertIn("Send a corrected letter", button or "")

    def test_the_owner_says_whether_a_closed_loan_is_for_the_same_home(self):
        from apps.loans.models import Loan
        user = self.scenario["user"]
        terms = dict(user=user, loan_type="home", principal=4000000, interest_rate=8, emi=40000, tenure_months=240, home_purchase_price=5000000)
        old = Loan.objects.create(lender="Synthetic Old Home Bank", start_date=date(2018, 1, 1), closed_on=date(2026, 5, 1), remaining_balance=0,
                                  status="foreclosed", closure_reason="foreclosed", is_active=False, **terms)
        Loan.objects.create(lender="Synthetic New Home Bank", start_date=date(2026, 4, 20), remaining_balance=3000000, **terms)
        self.login()
        self.open("/loans/")
        self.wait.until(lambda _: "same home as on your Synthetic New Home Bank loan" in self.text("[data-home-question]", self.By.CSS_SELECTOR))
        for button, answer in (("setHomeSame", "same"), ("setHomeSold", "own")):  # after the first answer one button takes it back
            self.memory_click(f'[data-do="{button}"][data-id="{old.pk}"]')
            self.wait.until(lambda _: Loan.objects.get(pk=old.pk).home_check == answer and self.active_requests == 0)
            self.wait.until(lambda _: not self.browser.find_elements(self.By.CSS_SELECTOR, "[data-home-question]"))
        self.assertEqual(Loan.objects.get(pk=old.pk).closure_reason, "foreclosed")

    def test_the_import_page_asks_which_fund_a_row_belongs_to(self):
        from apps.investments.models import Investment
        from apps.investments.services.import_review import stage_investment_document
        user = self.scenario["user"]
        Investment.objects.create(user=user, asset_type="mutual_fund", asset_name="Focused fund I bought", currency="INR", invested_amount=50000,
                                  current_value=50000, amfi_scheme_code="123456", units=1000)
        document = stage_investment_document(user=user, upload_file=SimpleUploadedFile("synthetic.pdf", b"%PDF-1.4 synthetic"), parsed=dict(
            broker="Synthetic", confidence=.9, extracted_text="Synthetic", investments=[dict(asset_name="Synthetic Focused Fund - Direct Plan - Growth",
                asset_type="mutual_fund", institution="Synthetic Mutual Fund", account_number="12345678/90", invested_amount="50000", current_value="50000",
                monthly_sip="0", annual_return_rate="0", currency="INR", units="1000", amfi_scheme_code="123456", value_date="2026-11-30")]))
        self.login()
        self.open(f"/investments/import-uploads/{document.pk}/review/")
        self.assertIn("it would be counted twice", self.text("[data-same-fund]", self.By.CSS_SELECTOR))
        self.assertEqual(self.browser.find_element(self.By.ID, "investmentReviewAction0").get_attribute("value"), "")
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, 'button[value="confirm"]').is_enabled())
        self.assertNotIn("% sure", self.text("main", self.By.TAG_NAME))


for name in dir(pages.UserDataBrowserTests):  # only the base's helpers are wanted here, not its tests again
    if name.startswith("test_"):
        setattr(WealthAuditBrowserTests, name, None)


def load_tests(loader, tests, pattern):  # nor the imported base class
    return loader.loadTestsFromTestCase(WealthAuditBrowserTests)


for _name in dir(pages.UserDataBrowserTests):  # only the page helpers are wanted, not every test a second time
    if _name.startswith("test"):
        setattr(WealthAuditBrowserTests, _name, None)
