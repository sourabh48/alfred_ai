"""L3-ITR: the AIS and Form 26AS reader and the filing checklist. Every file, name, PAN and TAN here is made up; no real one was tried."""
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from apps.expenses.models import BankAccount, Expense
from apps.investments.models import Investment
from apps.ml_engine.services import household, tax_filing, task_bots
from tests import pdf_maker
from tests.test_persistent_memory import SyntheticEmbeddings

URL = "/api/ai/tax-filing/"
DETAIL = {"tds": ("SR. NO.", "QUARTER", "DATE OF PAYMENT/CREDIT", "AMOUNT PAID/CREDITED", "TDS DEDUCTED", "TDS DEPOSITED", "STATUS"),
          "sft": ("SR. NO.", "REPORTED ON", "ACCOUNT NUMBER", "INTEREST AMOUNT", "STATUS"), "div": ("SR. NO.", "REPORTED ON", "DIVIDEND AMOUNT", "STATUS"),
          "sale": ("SR. NO.", "DATE OF SALE", "SECURITY NAME", "CLASS", "QUANTITY", "PRICE", "SALES CONSIDERATION", "COST OF ACQUISITION", "UNIT FMV", "FMV", "STATUS")}


def pdf(rows, **how):
    """rows: [(cells)], each cell (x, text)."""
    with pdf_maker.open() as document:
        page, y = document.new_page(1000, 700), 30
        for cells in rows:
            if y > 660:
                page, y = document.new_page(1000, 700), 30
            for x, text in cells:
                page.insert_text((x, y), text, 7)
            y += 13 * max((text.count("\n") + 1 for _, text in cells), default=1)
        return document.tobytes(**how)


def spread(cells, start=40):
    return [(start + number * int(900 / len(cells)), text) for number, text in enumerate(cells)]


def ais(entries, year="2025-26", after="2026-27", pan="ABCPE1234F"):
    rows = [[(30, "Annual Information Statement (AIS)")], [(30, "Financial Year"), (150, year), (260, "Assessment Year"), (380, after)],
            [(30, "Permanent Account Number (PAN)"), (260, pan)]]
    for number, (code, what, source, count, amount, kind, details) in enumerate(entries, 1):
        rows += [[(30, "SR. NO."), (80, "INFORMATION CODE"), (200, "INFORMATION DESCRIPTION"), (460, "INFORMATION SOURCE"), (780, "COUNT"), (860, "AMOUNT")],
                 [(30, str(number)), (80, code), (200, what), (460, source), (780, str(count)), (860, amount)], spread(DETAIL[kind], 50), *(spread(line, 50) for line in details)]
    return pdf(rows)


def tds(number, day, *amounts, status="Active"):
    return (str(number), "Q1(Apr-Jun)", day, *amounts, status)


FILLER = [[(30, f"Synthetic filler line number {number} with ordinary words, so the page is long enough to read")] for number in range(20)]
SALARY = ("TDS-192", "Salary received (Section 192)", "SYNTHETIC EMPLOYER PRIVATE\nLIMITED (MUMS12345A)", 2, "12,00,000", "tds",
          [tds(1, "30/06/2025", "6,00,000", "45,000", "45,000"), tds(2, "30/09/2025", "6,00,000", "45,000", "45,000"), tds(3, "30/09/2025", "9,99,999", "1,000", "1,000", status="Inactive")])
FD = ("TDS-194A", "Interest other than Interest on\nsecurities received (Section 194A)", "SYNTHBANK LIMITED (MUMS54321B)", 1, "50,000", "tds", [tds(1, "31/03/2026", "50,000", "5,000", "5,000")])
SAVINGS = ("SFT-016(TD)", "Interest income (SFT-016) - Term Deposit", "SYNTHBANK LIMITED (AAACS1234B.AZ123)", 1, "50,000", "sft", [("1", "10/05/2026", "XXXX1234", "50,000", "Active")])
DIVIDEND = ("SFT-015", "Dividend income (SFT-015)", "ZEDCORP LIMITED (AAACZ1234Z.AB123)", 1, "800", "div", [("1", "10/05/2026", "800", "Active")])
SALE = ("SFT-017(LES)", "Sale of listed equity share (Depository) (SFT-017)", "SYNTHETIC DEPOSITORY (AAACD1234D.AC123)", 2, "31,500", "sale",
        [("1", "12/08/2025", "QUUXCO LTD EQ", "Listed Equity Share", "10", "2,000.0000", "20,000", "0", "0.0000", "0", "Active"), ("2", "13/08/2025", "BLORPCO LTD EQ", "Listed Equity Share", "5", "2,300", "11,500", "9,000", "0", "0", "Active")])
TOTALS = ("Sr. No.", "Name of Deductor", "TAN of Deductor", "Total Amount Paid/ Credited", "Total Tax Deducted", "Total TDS Deposited")


def form26as(deductors, extra=(), pan="ABCPE1234F"):
    rows = [[(30, "Form 26AS")], [(30, "Annual Tax Statement")], [(30, "Permanent Account Number (PAN)"), (260, pan), (400, "Financial Year"), (500, "2025-26"), (600, "Assessment Year"), (720, "2026-27")],
            [(30, "PART-I - Details of Tax Deducted at Source")]]
    for number, (name, tan, totals, lines) in enumerate(deductors, 1):
        rows += [spread(TOTALS), spread((str(number), name, tan, *totals))]
        rows += [spread((str(index), section, day, status, "15-Jul-2025", "-", *amounts), 50) for index, (section, day, status, *amounts) in enumerate(lines, 1)]
    return pdf([*rows, *extra])


EMPLOYER_26 = ("SYNTHETIC EMPLOYER PRIVATE LIMITED", "MUMS12345A", ("1200000.00", "90000.00", "90000.00"),
               [("192", "30-Jun-2025", "F", "600000.00", "45000.00", "45000.00"), ("192", "30-Sep-2025", "U", "600000.00", "45000.00", "45000.00")])
BANK_26 = ("SYNTHBANK LIMITED", "MUMS54321B", ("50000.00", "4000.00", "4000.00"), [("194A", "31-Mar-2026", "F", "50000.00", "4000.00", "4000.00")])


class TaxFilingTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-tax-synthetic-")))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        self.enterContext(patch("apps.ml_engine.api.household.timezone.localdate", return_value=date(2026, 7, 10)))
        users = get_user_model().objects
        self.owner, self.other = users.create_user("synthetic-tax-owner"), users.create_user("synthetic-tax-other")
        self.client.force_login(self.owner)

    def upload(self, data, name="synthetic.pdf", **extra):
        return self.client.post(f"{URL}read/", {"file": SimpleUploadedFile(name, data, "application/pdf"), **extra})

    def send(self, action, revision=None, **fields):
        revision = self.client.get(URL).json()["revision"] if revision is None else revision
        return self.client.post(URL, {"action": action, "fields": {"year": "2025-26", **fields}, "revision": revision}, content_type="application/json")

    def credit(self, amount, text, day=date(2025, 6, 30), user=None, **more):
        return Expense.objects.create(user=user or self.owner, amount=amount, direction="credit", merchant=text, category="income", transaction_date=day, currency="INR", **more)

    def test_both_files_are_compared_with_each_other_and_with_the_records(self):
        bank = BankAccount.objects.create(user=self.owner, bank_name="Synthbank", account_number="SYN-T1", currency="INR")
        for month in range(4, 8):
            self.credit("270000", "SALARY SYNTHETIC EMPLOYER", date(2025, month, 28))  # 10,80,000 reached the bank; 12,00,000 - 90,000 = 11,10,000
        self.credit("45000", "FD INT PD", date(2026, 3, 31), bank_account=bank)  # 50,000 less 5,000 of tax
        self.credit("800", "ACH ZEDCORP DIVIDEND")
        self.credit("77", "Interest refund by income tax dept")  # not a bank's interest
        self.credit("150", "INT PD OTHERBANK")
        self.credit("9999", "INT PD SYNTHBANK", date(2026, 4, 1))  # next tax year
        self.credit("9999", "INT PD SYNTHBANK", user=self.other)
        share = Investment.objects.create(user=self.owner, asset_type="equity", asset_name="Blorpco Ltd", currency="INR", invested_amount=0, current_value=0)
        share.instalments.create(user=self.owner, paid_on=date(2025, 8, 13), amount="-11480", cost="9000")
        self.assertEqual(self.upload(ais([SALARY, FD, SAVINGS, DIVIDEND, SALE])).status_code, 200)
        answer = self.upload(form26as([EMPLOYER_26, BANK_26])).json()
        self.assertEqual(answer["kept"], {"form": "Form 26AS", "year": "2025-26"})
        year, = answer["years"]
        self.assertEqual([(file["form"], file["entries"]) for file in year["files"]], [("ais", 5), ("26as", 2)])
        self.assertEqual(year["notes"], [])
        tax = {row["name"]: row for row in year["tax"]}
        self.assertEqual({name: row["state"] for name, row in tax.items()}, {"SYNTHETIC EMPLOYER PRIVATE LIMITED": "match", "SYNTHBANK LIMITED": "different"})
        self.assertIn("not marked final in Form 26AS yet: 1.", tax["SYNTHETIC EMPLOYER PRIVATE LIMITED"]["why"])
        self.assertEqual((tax["SYNTHBANK LIMITED"]["ais"], tax["SYNTHBANK LIMITED"]["26as"]), ("₹5,000.00 on ₹50,000.00", "₹4,000.00 on ₹50,000.00"))
        income = {(row["kind"], row["name"]): row for row in year["income"]}
        salary = income["Salary", "SYNTHETIC EMPLOYER PRIVATE LIMITED"]
        self.assertEqual((salary["state"], salary["mine"]), ("different", "₹10,80,000.00"))
        self.assertIn("₹30,000.00 less reached your records", salary["why"])
        interest = income["Interest", "SYNTHBANK LIMITED"]  # listed twice in the AIS and once in 26AS: still 50,000
        self.assertEqual((interest["reported"], interest["state"]), ("₹50,000.00", "match"))
        self.assertEqual(income["Dividends", "ZEDCORP LIMITED"]["state"], "match")
        self.assertEqual((income["Shares and funds sold", "QUUXCO LTD EQ"]["state"], income["Shares and funds sold", "BLORPCO LTD EQ"]["state"]), ("missing", "different"))
        self.assertEqual((income["Interest", "INT PD OTHERBANK"]["reported"], income["Interest", "INT PD OTHERBANK"]["state"]), ("", "missing"))
        self.assertEqual(len(income), 6)
        figures = year["figures"]
        self.assertEqual((Decimal(figures["income"]), Decimal(figures["deducted"])), (1250800, 94000))  # 12,00,000 + 50,000 + 800; 90,000 + 4,000 from 26AS
        self.assertEqual([(sale["sold"], sale["sale_value"], sale["cost"], sale["equity"]) for sale in figures["sales"]], [("2025-08-12", "20000", "", True), ("2025-08-13", "11500", "9000", True)])

    def test_a_total_its_rows_do_not_add_up_to_is_never_called_right(self):
        wrong = (*SALARY[:4], "12,00,500", *SALARY[5:])
        year, = self.upload(ais([wrong, FD])).json()["years"]
        self.assertEqual([row["state"] for row in year["income"] if row["kind"] == "Salary"], ["unsure"])
        self.assertNotIn("12,00,500", str(year["income"]))
        self.assertIn("not read for certain", year["figures"]["why"])
        broken = ("SFT-016(SB)", "Interest income (SFT-016) - Savings", "OTHERBANK LIMITED (AAACO1234O.AZ123)", "?", "not printed", "sft", [])
        year, = self.upload(ais([SALARY, broken])).json()["years"]
        self.assertIn("1 entry in the AIS could not be read", year["notes"][0])
        self.assertIn("does not add up", year["figures"]["why"])
        year, = self.upload(form26as([("SYNTHBANK LIMITED", "MUMS54321B", ("50000.00", "4000.00", "4000.00"), [("194A", "31-Mar-2026", "F", "40000.00", "4000.00", "4000.00")])],
                                      [[(30, "PART-IV - Details of Tax Deducted at Source on Sale of Property")], spread(("1", "AAAA1", "SOMEONE", "100.00"))])).json()["years"]
        self.assertEqual({row["name"]: row["state"] for row in year["tax"]}["SYNTHBANK LIMITED"], "unsure")
        self.assertTrue(any("Form 26AS" in note for note in year["notes"]))

    def test_an_unknown_layout_is_refused_and_nothing_is_kept(self):
        for rows, words in (([[(30, "Bank statement")]], "does not recognise the layout"), ([[(30, "Form No. 168 Annual Information Statement")]], "does not recognise the layout"),
                            ([[(30, "Annual Information Statement")], [(30, "Financial Year"), (200, "2025-26")], [(30, "SR. NO."), (100, "INFORMATION CODE")]], "could not read any entry")):
            answer = self.upload(pdf(rows + FILLER))
            self.assertEqual(answer.status_code, 400)
            self.assertIn(words, answer.json()["detail"])
        self.assertIn("which year", self.upload(ais([DIVIDEND], year="unknown", after="unknown")).json()["detail"])
        self.assertEqual(self.upload(b"text", name="ais.txt").status_code, 400)
        self.assertEqual(self.client.get(URL).json()["years"][0]["files"], [])

    def test_a_locked_file_asks_for_its_password(self):
        locked = pdf_maker.again(ais([DIVIDEND]), password="synthetic-pass")
        self.assertIn("password", self.upload(locked).json()["detail"])
        self.assertEqual(self.upload(locked, pdf_password="synthetic-pass").status_code, 200)

    def test_lists_are_private_and_changes_are_checked(self):
        self.upload(ais([DIVIDEND], pan="ABCPE1234F"))
        self.upload(form26as([BANK_26], pan="ABCPE9999F"))
        self.assertIn("different PANs", str(self.client.get(URL).json()["years"][0]["notes"]))
        self.assertEqual(self.send("remove_file", form="ais", revision=0).status_code, 409)
        for action, fields in (("step", {"step": "nope", "done": True}), ("step", {"step": "file", "done": "yes"}), ("who", {"who": "x"}), ("remove_file", {"form": "x"}), ("erase", {}), ("who", {"year": "2019-20", "who": "none"}), ("who", {"year": 5})):
            self.assertEqual(self.send(action, **fields).status_code, 400, (action, fields))
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(URL).json()["years"][0]["files"], [])
        self.client.force_login(self.owner)
        self.send("remove_file", form="26as")
        self.assertEqual([file["form"] for file in self.send("step", step="form16", done=True).json()["years"][0]["files"]], ["ais"])
        self.client.logout()
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    def test_the_filing_dates_follow_the_income_and_the_reminder_stops_when_filed(self):
        self.assertEqual(tax_filing.dates("2025-26"), {"due": date(2026, 7, 31), "late": date(2026, 12, 31), "revise": date(2027, 3, 31)})
        self.assertEqual((tax_filing.dates("2026-27", "business")["due"], tax_filing.dates("2026-27", "audit")["due"], tax_filing.dates("2024-25")), (date(2027, 8, 31), date(2027, 10, 31), {}))
        self.assertEqual(tax_filing.due_items(self.owner, date(2026, 7, 10)), [])  # nothing started here: no reminder
        self.send("step", step="download", done=True)
        titles = lambda day: [item["title"] for item in tax_filing.due_items(self.owner, day)]
        self.assertEqual((titles(date(2026, 6, 30)), titles(date(2026, 7, 1)), titles(date(2026, 8, 1))), ([], ["Income tax return for 2025-26: file by 31 Jul 2026"], []))
        self.assertEqual((titles(date(2026, 12, 31)), titles(date(2027, 1, 1))), (["Income tax return for 2025-26: last day to file late 31 Dec 2026"], []))
        self.assertTrue(any(item["title"].startswith("Income tax return") for item in task_bots.household(self.owner, date(2026, 7, 31))))
        self.send("who", who="business")
        self.assertEqual(titles(date(2026, 8, 1)), ["Income tax return for 2025-26: file by 31 Aug 2026"])
        self.send("step", step="file", done=True)
        self.assertEqual(titles(date(2026, 8, 1)), [])

    def test_a_name_spelled_differently_in_the_two_files_is_counted_once(self):
        self.upload(ais([(*SALARY[:2], "SYNTHETIC EMP PVT LTD MUMBAI (MUMS12345A)", *SALARY[3:])]))
        year, = self.upload(form26as([EMPLOYER_26])).json()["years"]
        self.assertEqual((Decimal(year["figures"]["income"]), len(year["income"]), len(year["tax"])), (1200000, 1, 1))

    def test_the_salary_annexure_repeats_the_salary_and_is_not_added(self):
        annexure = ("TDS-Ann.II-SAL", "Salary (TDS Annexure II)", *SALARY[2:])
        year, = self.upload(ais([SALARY, annexure])).json()["years"]
        self.assertEqual((Decimal(year["figures"]["income"]), Decimal(year["figures"]["deducted"])), (1200000, 90000))  # not 1,80,000
        year, = self.upload(form26as([EMPLOYER_26])).json()["years"]
        self.assertEqual([(row["state"], row["ais"]) for row in year["tax"]], [("match", "₹90,000.00 on ₹12,00,000.00")])
        self.assertEqual([file["entries"] for file in year["files"]], [2, 1])
        year, = self.upload(ais([(*annexure[:2], "SECOND EMPLOYER LIMITED (PUNS12345A)", *annexure[3:]), SALARY])).json()["years"]
        self.assertIn("only in the yearly salary annexure", year["figures"]["why"])

    def test_tax_on_a_land_sale_is_no_share_sale_and_an_older_saved_one_still_opens(self):
        land = ("TDS-194IA", "Sale of land or building (Section 194IA)", "SYNTHETIC BUYER (MUMS99999C)", 1, "60,00,000", "tds", [tds(1, "30/06/2025", "60,00,000", "60,000", "60,000")])
        year, = self.upload(ais([SALARY, land])).json()["years"]
        self.assertEqual([row["kind"] for row in year["income"]], ["Salary"])
        self.assertEqual((Decimal(year["figures"]["income"]), Decimal(year["figures"]["deducted"]), year["figures"]["left_out"], year["figures"]["sales"]), (1200000, 150000, [land[1]], []))  # 90,000 + 60,000
        with household.editing(self.owner) as data:
            entry = next(row for row in data["tax"]["2025-26"]["files"]["ais"]["entries"] if row["code"] == "TDS-194IA")
            entry.update(kind="sale", rows=[{"on": "2025-06-30", "amount": "6000000"}])  # as it was kept before
        year, = self.client.get(URL).json()["years"]
        self.assertEqual((Decimal(year["figures"]["income"]), year["figures"]["sales"]), (1200000, []))
        self.assertEqual(self.send("remove_file", form="ais").json()["years"][0]["files"], [])

    def test_interest_under_two_names_is_counted_once_or_asked_about(self):
        taxed = ("TDS-194A", FD[1], "STATE BANK OF INDIA THANE (MUMS54321B)", *FD[3:])
        plain = lambda amount: ("SFT-016(TD)", "Interest income (SFT-016) - Term Deposit", "STATE BANK OF INDIA (AAACS1234B.AZ123)", 1, amount, "sft", [("1", "10/05/2026", "XXXX1234", amount, "Active")])
        year, = self.upload(ais([SALARY, taxed, plain("50,000")])).json()["years"]
        self.assertEqual((Decimal(year["figures"]["income"]), sum(row["kind"] == "Interest" for row in year["income"])), (1250000, 1))
        year, = self.upload(ais([SALARY, taxed, plain("53,000")])).json()["years"]  # the 3,000 more can be a savings account or a mistake
        self.assertIn("may be in the AIS twice", year["figures"]["why"])
        self.assertIn("may be the same money as from STATE BANK OF INDIA THANE", str(year["income"]))

    def test_two_banks_with_shared_words_are_kept_apart(self):
        entry = lambda name, amount: ("SFT-016(SB)", "Interest income (SFT-016) - Savings", f"{name} (AAACS1234B.AZ123)", 1, amount, "sft", [("1", "10/05/2026", "XXXX1234", amount, "Active")])
        self.credit("300", "INT PD STATE BANK OF INDIA")
        self.credit("200", "INT PD BANK OF INDIA")
        year, = self.upload(ais([entry("BANK OF INDIA", "200"), entry("STATE BANK OF INDIA", "300")])).json()["years"]
        self.assertEqual([(row["name"], row["state"]) for row in year["income"]], [("BANK OF INDIA", "match"), ("STATE BANK OF INDIA", "match")])
