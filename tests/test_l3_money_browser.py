"""The 3.0 money screens in Chrome: tax filing, insurance, electricity, card points and shared debt decisions. Synthetic data only."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import override_settings

from tests import test_user_data_browser as pages
from tests.test_persistent_memory import SyntheticEmbeddings


class MoneyPackBrowserTests(pages.UserDataBrowserTests):
    def setUp(self):
        super().setUp()
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-browser-money-", ignore_cleanup_errors=True)))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(self.root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.addCleanup(self.browser.execute_cdp_cmd, "Emulation.clearDeviceMetricsOverride", {})
        self.owner = self.scenario["user"]

    def open(self, path):
        self.browser.get(self.live_server_url + path)
        self.settle_page()

    def fill(self, **values):
        for element, value in values.items():
            self.browser.execute_script("const e=document.getElementById(arguments[0]); e.value=arguments[1]; e.dispatchEvent(new Event('change',{bubbles:true}))", element, value)

    def has(self, element, *words):
        self.wait.until(lambda _: all(word in self.text(element) for word in words))

    def check_page(self, name, target):
        self.browser.execute_script((Path(__file__).resolve().parents[1] / "artifacts/tools/package/axe.min.js").read_text(encoding="utf-8"))
        for width in (1440, 390):
            self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", dict(width=width, height=1700, deviceScaleFactor=1, mobile=False))
            for theme in ("light", "dark"):
                self.browser.execute_script("document.documentElement.dataset.theme=arguments[0];document.querySelector(arguments[1]).scrollIntoView({behavior:'instant'})", theme, target)
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations.map(v=>[v.id,v.nodes.map(n=>n.target.join(' '))])));")
                self.browser.save_screenshot(str(self.artifacts / f"{name}-{width}-{theme}.png"))
                self.assertEqual(audit, [], (name, width, theme))
                self.assertFalse(self.browser.execute_script("return document.documentElement.scrollWidth > innerWidth"), (name, width, theme))
        self.browser.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})

    def test_tax_files_are_compared_and_fill_the_forms_below(self):
        from tests.test_l3_tax_filing import BANK_26, EMPLOYER_26, SALARY, SALE, ais, form26as
        self.enterContext(patch("apps.ml_engine.api.household.timezone.localdate", return_value=date(2026, 7, 10)))
        for name, data in (("ais.pdf", ais([(*SALARY[:2], "SYNTHETIC <b>EMPLOYER</b> (MUMS12345A)", *SALARY[3:]), SALE])), ("26as.pdf", form26as([EMPLOYER_26, BANK_26]))):
            (self.root / name).write_bytes(data)
        self.login()
        self.open("/tax-optimizer/")
        self.has("taxFilingYears", "File by 31 Jul 2026, in 21 days")
        for name, said in (("ais.pdf", "AIS for 2025-26 read"), ("26as.pdf", "Form 26AS for 2025-26 read")):
            self.browser.find_element(self.By.ID, "taxFile").send_keys(str(self.root / name))
            self.memory_click("#taxFileForm button")
            self.has("taxFilingStatus", said)
        self.has("taxFilingYears", "SYNTHETIC <b>EMPLOYER</b>", "Your records: nothing")
        self.memory_click('[data-step="form16"]')
        self.has("taxFilingStatus", "Saved.")
        self.check_page("tax-filing", "#taxFiling")
        self.memory_click('[data-tax="figures"]')
        self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('taxPolicyCopy').textContent").startswith("FY 2025-26"))
        self.assertEqual(self.browser.execute_script("const f=document.getElementById('taxInputForm');return [Number(f.annual_income.value),Number(f.tax_deducted.value)]"), [1250000, 94000])
        self.memory_click('[data-tax="sales"]')
        self.assertEqual(self.browser.execute_script("return [...document.querySelectorAll('#capitalGainsRows tr')].map(r=>['sold','sale_value','cost','bought'].map(n=>r.querySelector(`[name=${n}]`).value))"),
                         [["2025-08-12", "20000", "", ""], ["2025-08-13", "11500", "9000", ""]])
        self.memory_click('[data-tax="remove"][data-form="ais"]')
        self.memory_click('[data-tax="remove"][data-form="ais"]')
        self.has("taxFilingStatus", "Removed.")

    def test_insurance_policies_and_gaps(self):
        from apps.family.models import Dependent
        Dependent.objects.create(user=self.owner, name="Synthetic <b>Child</b>", age=4, relation="child")
        self.login()
        self.open("/household/")
        self.has("policyList", "No policy saved yet.")
        self.has("policyCheckup", "Health cover", "Synthetic <b>Child</b>")
        self.memory_click("#policySummary")
        self.fill(policyKind="health", policyInsurer="Synthetic Health", policyCover="1000000", policyPremium="18000", policyRenews="2031-03-31")
        for box in range(1, 1 + len(self.browser.find_elements(self.By.CSS_SELECTOR, "[data-covered]"))):
            self.memory_click(f"#policyPeople label:nth-child({box}) input")
        self.memory_click("#policyForm button[type=submit]")
        self.has("policyList", "Health policy from Synthetic Health: ₹10,00,000.00", "Synthetic <b>Child</b>", "Premium ₹18,000.00, every year")
        self.has("policyCheckup", "Everybody on your family list")
        self.has("householdEndings", "Health policy from Synthetic Health")
        self.memory_click('[data-act="edit-policy"]')
        self.assertTrue(self.browser.execute_script("return [...document.querySelectorAll('[data-covered]')].every(box => box.checked)"))
        self.check_page("insurance", "#insurance")

    def test_electricity_units_and_slabs(self):
        self.login()
        self.open("/bills/")
        self.assertTrue(self.browser.find_element(self.By.ID, "billUnits").is_displayed())
        self.fill(billKind="water")
        self.assertFalse(self.browser.find_element(self.By.ID, "billUnits").is_displayed())
        self.fill(readText="Synthetic Power electricity bill. Units consumed: 150. Total amount payable Rs. 1,200.00. Due date 31/01/2031")
        self.memory_click("#readForm button")
        self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('billUnits').value") == "150")
        self.fill(billName="Synthetic <b>Power</b>", billDue="2031-01-31", billRepeat="1")
        self.memory_click("#billSave")
        self.has("energyBills", "Synthetic <b>Power</b>", "150 units, ₹1,200.00: ₹8.00 a unit")
        self.memory_click('[data-act="pay"]')
        self.memory_click("#payForm button[type=submit]")
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, "[data-units]"))
        self.memory_click("#energyBills summary")
        self.browser.execute_script("const f=document.querySelector('[data-slabs]'); f.elements.on.value='2031-01-10'; const u=f.querySelectorAll('[name=upto]'), r=f.querySelectorAll('[name=rate]'); u[0].value='100'; r[0].value='3.5'; r[1].value='6.25'")
        self.memory_click("[data-slabs] button")
        self.has("energyBills", "100 × 3.5 + 50 × 6.25 = ₹662.50")
        self.has("billsStatus", "Slabs saved.")
        self.memory_click("#energyBills summary")
        self.check_page("electricity", "#energy")
        self.browser.execute_script("document.querySelector('[data-units] input').value='160'")
        self.memory_click("[data-units] button")
        self.has("energyBills", "160 units, ₹1,200.00: ₹7.50 a unit")

    def test_card_points_and_the_best_card(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.expenses.models import BankAccount
        from apps.loans.models import CreditCardStatement
        first, second = (BankAccount.objects.create(user=self.owner, bank_name=name, account_number=number, account_type="credit", currency="INR", current_balance="0") for name, number in (("Synthetic <b>One</b>", "SYN-R1"), ("Synthetic Two", "SYN-R2")))
        self.login()
        self.open("/loans/#cardRewards")
        self.has("rewardCards", "Synthetic <b>One</b>", "Nothing saved for this card")
        self.memory_click("#rewardPointsBox summary")
        for card in (first, second):
            self.fill(pointsCard=str(card.pk), pointsNow="1200", pointsValue="0.25" if card is first else "0.5", pointsOn="2031-01-31", pointsExpire="2031-03-31")
            self.memory_click("#rewardPointsForm button")
            self.has("rewardStatus", "Points saved.")
            self.browser.execute_script("document.getElementById('rewardStatus').textContent=''")
        self.memory_click("#rewardRuleBox summary")
        for card, back in ((first, "2"), (second, "3")):
            self.fill(ruleCard=str(card.pk), ruleSpend="other", ruleOn="2031-01-31", ruleBack=back, rulePer="150")
            self.memory_click("#rewardRuleForm button")
            self.has("rewardStatus", "Rule saved.")
            self.browser.execute_script("document.getElementById('rewardStatus').textContent=''")
        self.memory_click("#rewardCompareBox summary")
        self.fill(compareAmount="10000", compareSpend="dining")
        self.memory_click("#rewardCompareForm button")
        self.has("rewardCompareResult", "Synthetic Two", "gives most back: ₹99.00", "only on something you were buying anyway")
        self.check_page("card-rewards", "#cardRewards")
        CreditCardStatement.objects.create(user=self.owner, card=second, statement_date=timezone.localdate() - timedelta(days=40), due_date=timezone.localdate() - timedelta(days=20), statement_balance="5000", minimum_due="250", amount_paid="250")
        self.memory_click("#rewardCompareForm button")
        self.has("rewardCompareResult", "Left out: this card carries an unpaid balance", "gives most back: ₹33.00")

    def test_all_debts_together_and_debts_or_goals(self):
        from apps.budgets.models import SavingsGoal
        from apps.expenses.models import BankAccount
        from apps.loans.models import Loan
        owner = type(self.owner).objects.create_user("debt_viewer", password=pages.PASSWORD, country="India", monthly_income="80000", monthly_income_basis="monthly", rent_or_emi="20000")
        BankAccount.objects.create(user=owner, account_number="SYN-F1", bank_name="Synthetic Bank", currency="INR", current_balance="900000")
        for lender, balance, rate in (("Synthetic <b>Dear</b>", "100000", 15), ("Synthetic Small", "20000", 9)):
            Loan.objects.create(user=owner, lender=lender, loan_type="home", rate_type="floating", principal="300000", remaining_balance=balance, emi="5000", interest_rate=rate, tenure_months=36,
                                start_date=date(2026, 1, 5), verification_status="confirmed", currency="INR")
        SavingsGoal.objects.create(user=owner, name="Synthetic trip", target_amount="60000", saved_amount="0", target_date=date(2031, 1, 31), currency="INR")
        self.login("debt_viewer")
        self.open("/recommendations/")
        self.fill(debtsAmount="10000")
        self.memory_click("#debtsForm button")
        self.has("decisionCards", "How should I pay off all my debts with ₹10,000.00 a month?", "highest interest first", "smallest debt first", "Do nothing extra")
        self.fill(splitAmount="10000")
        self.memory_click("#splitForm button")
        self.has("decisionCards", "between debts and goals?", "Do nothing: keep it in the bank", "Half to each: ₹5,000.00 to debts, ₹5,000.00 to goals")
        self.assertIn("Synthetic <b>Dear</b>", self.browser.execute_script("return document.getElementById('decisionCards').textContent"))
        self.browser.execute_script("document.querySelectorAll('#decisions details').forEach(d=>d.open=true)")
        self.check_page("shared-debts", "#decisions")
        self.memory_click("[data-decision=choose][data-option=half]")
        self.has("decisionStatus", "Your choice is saved.")
        Loan.objects.filter(user=owner, lender="Synthetic Small").update(interest_rate=18)
        self.open("/recommendations/")
        self.has("decisionCards", "Out of date.", "Changed since: Home loan from Synthetic Small")


for _name in dir(pages.UserDataBrowserTests):  # only the page helpers are wanted, not every test a second time
    if _name.startswith("test"):
        setattr(MoneyPackBrowserTests, _name, None)


def load_tests(loader, tests, pattern):  # nor the imported base class
    return loader.loadTestsFromTestCase(MoneyPackBrowserTests)
