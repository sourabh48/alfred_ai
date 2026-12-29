"""ALFRED 3.0 stated preferences, decision cards and their history. Synthetic people and figures only."""
import os
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from alfred_ai.services import web_push
from alfred_ai.services.currency import money_text
from apps.expenses.models import BankAccount, Expense
from apps.loans.models import Loan, LoanClosureDocument, LoanForeclosureSnapshot
from apps.ml_engine.services import bills, decisions, household, kitchen, preferences, task_bots
from apps.ml_engine.services.affordability import affordability_answer
from apps.ml_engine.services.hybrid_intelligence import hybrid_answer
from apps.reports.models import OperationalLog
from tests.test_persistent_memory import SyntheticEmbeddings

EMPTY = {"suggestions": "", "diet": "", "avoid": "", "reserve": "", "caution": "", "quiet": None}


class Fixtures(TestCase):
    url = "/api/ai/preferences/"

    def setUp(self):
        cache.clear()
        root = Path(self.enterContext(TemporaryDirectory(prefix="alfred-decisions-synthetic-")))
        self.enterContext(patch.dict(os.environ, {"ALFRED_DATA_DIR": str(root)}))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root / "vault")))
        self.enterContext(patch("apps.ml_engine.services.persistent_memory.OllamaEmbeddings", return_value=SyntheticEmbeddings()))
        users = get_user_model().objects
        self.owner = users.create_user("synthetic-decider", country="India", monthly_income="80000", rent_or_emi="20000")
        self.other = users.create_user("synthetic-decider-other", country="India")
        self.client.force_login(self.owner)

    def send(self, action, fields, revision=None, url=None):
        url = url or self.url
        revision = self.client.get(url).json()["revision"] if revision is None else revision
        return self.client.post(url, {"action": action, "fields": fields, "revision": revision}, content_type="application/json")


class PreferenceTests(Fixtures):
    def test_only_what_was_said_is_kept_with_its_day_and_only_for_that_person(self):
        self.assertEqual(set(self.client.get(self.url).json()["preferences"].values()), {None})
        self.assertEqual(preferences.known(self.owner), {})
        with patch("django.utils.timezone.localdate", return_value=timezone.localdate() - timedelta(days=9)):
            earlier = timezone.localdate().isoformat()
            self.send("save", EMPTY | {"caution": "careful", "reserve": "5,000", "avoid": "Mushrooms, brinjal, mushrooms", "quiet": [22, 7]})
        data = self.send("save", EMPTY | {"caution": "careful", "reserve": "6000", "avoid": "", "quiet": [22, 7]}).json()["preferences"]
        today = timezone.localdate().isoformat()
        self.assertEqual(data["caution"], {"value": "careful", "on": earlier})  # unchanged, so it keeps its day
        self.assertEqual(data["reserve"], {"value": "6000.00", "on": today})
        self.assertEqual((data["avoid"], data["diet"], data["quiet"]), (None, None, {"value": [22, 7], "on": earlier}))
        self.assertEqual(preferences.known(self.owner), {"caution": "careful", "reserve": Decimal("6000.00")})
        self.assertEqual(web_push.status(self.owner)["quiet"], [22, 7])  # one place for quiet hours
        self.client.force_login(self.other)
        self.assertEqual(set(self.client.get(self.url).json()["preferences"].values()), {None})

    def test_a_wrong_value_or_an_older_page_changes_nothing(self):
        self.send("save", EMPTY | {"diet": "vegan"})
        for wrong in ({"diet": "synthetic"}, {"reserve": "-1"}, {"quiet": [5, 5]}, {"quiet": "22-7"}, {"extra": 1}, {"suggestions": None}, {"avoid": 5}):
            with self.subTest(wrong=wrong):
                self.assertEqual(self.send("save", EMPTY | {"caution": "bold"} | wrong).status_code, 400)
        self.assertEqual(self.send("save", EMPTY, revision=0).status_code, 409)
        self.assertEqual(self.send("save", "text").status_code, 400)
        self.assertEqual(preferences.known(self.owner), {"diet": "vegan"})

    def test_remove_my_data_forgets_them(self):
        from apps.users.services import clear_user_fed_data
        self.send("save", EMPTY | {"caution": "bold", "quiet": [22, 7]})
        clear_user_fed_data(self.owner)
        self.assertEqual(set(self.client.get(self.url).json()["preferences"].values()), {None})

    def test_diet_and_foods_to_avoid_are_hard_rules_on_whole_words(self):
        clash = lambda stated, *foods: [food for food, _ in preferences.food_conflicts(stated, foods)]
        self.assertEqual(clash({}, "chicken", "milk"), [])  # nothing stated, nothing assumed
        self.assertEqual(clash({"diet": "vegetarian"}, "Boneless chicken", "eggs", "eggplant", "paneer"), ["Boneless chicken", "eggs"])
        self.assertEqual(clash({"diet": "vegan"}, "milk", "coconut milk", "peanut butter", "ghee"), ["milk", "ghee"])
        self.assertEqual(clash({"diet": "jain"}, "onions", "rice", "Sweet potatoes", "radishes"), ["onions", "Sweet potatoes", "radishes"])
        self.assertEqual(clash({"diet": "vegetarian"}, "anchovies", "turkeys", "eggplants"), ["anchovies", "turkeys"])
        self.assertEqual(clash({"avoid": ["cherries"]}, "Cherry"), ["Cherry"])
        self.assertEqual(preferences.food_conflicts({"avoid": ["mushrooms"]}, ["Button mushroom"]), [("Button mushroom", "you avoid mushrooms")])

    def test_an_unreadable_vault_reads_as_nothing_said(self):
        with patch.object(preferences, "load", side_effect=RuntimeError("synthetic")), self.assertLogs(preferences.logger, "WARNING"):
            self.assertEqual(preferences.known(self.owner), {})


def pick(card, key):
    return next(option for option in card["options"] if option["key"] == key)


class DecisionFixtures(Fixtures):
    url = "/api/ai/decisions/"

    def setUp(self):
        super().setUp()
        self.bank = BankAccount.objects.create(user=self.owner, account_number="SYN-D1", currency="INR", current_balance="150000.00")

    def loan(self, **extra):
        return Loan.objects.create(user=self.owner, **{"lender": "Synthetic Bank", "loan_type": "personal", "principal": "300000", "remaining_balance": "200000",
                                   "emi": "10000", "interest_rate": 12, "tenure_months": 36, "start_date": date(2026, 1, 5), "verification_status": "confirmed"} | extra)

    def card(self, **asked):
        return decisions.build(self.owner, {"kind": "afford", "what": "phone", "amount": "30000", "months": 0} | asked)

    def advice(self, **asked):
        return self.card(**{"kind": "prepay", "loan": "", "amount": "", "expected": ""} | asked)

    def ask(self, **fields):
        return self.send("ask", {"kind": "afford", "what": "phone", "amount": "60,000", "months": ""} | fields).json()["cards"][0]


class DecisionCardTests(DecisionFixtures):
    def test_now_later_or_not_at_all_with_nothing_always_among_the_options(self):
        now = self.card()  # 1,50,000 - 30,000 = 1,20,000 = six months of the 20,000 rent
        self.assertEqual((now["recommended"], pick(now, "now")["left"], pick(now, "nothing")["left"]), ("now", "₹1,20,000.00", "₹1,50,000.00"))
        later = self.card(amount="60000")  # 30,000 short, and 80,000 - 20,000 is spare each month
        self.assertEqual((later["recommended"], pick(later, "later")["time"], pick(later, "later")["left"]), ("later", "1 month", "₹1,50,000.00"))
        self.assertIn("Only 4.5 months", pick(later, "now")["risk"])
        dated = self.card(amount="60000", months=2)
        self.assertEqual((dated["recommended"], pick(dated, "later")["left"]), ("later", "₹2,10,000.00"))
        self.assertEqual(self.card(amount="900000", months=1)["recommended"], "nothing")
        get_user_model().objects.filter(pk=self.owner.pk).update(monthly_income="0")
        self.owner.refresh_from_db()
        unknown = self.card(amount="160000")
        self.assertEqual(unknown["recommended"], "nothing")
        self.assertIn("loan or card debt", unknown["recommendation"])
        self.assertIn("Your monthly income in rupees. Check the amount and its currency in Settings.", unknown["missing"])
        for card in (now, later, dated, unknown):
            self.assertEqual(card["options"][0]["key"], "nothing")
            for option in card["options"]:
                self.assertEqual(set(option), {"key", "title", "cost", "time", "risk", "left", "undo"})
                self.assertTrue(all(option.values()))

    def test_card_debt_and_the_money_kept_free_count(self):
        BankAccount.objects.create(user=self.owner, account_number="SYN-D2", nickname="Synthetic Card", currency="INR", account_type="credit", current_balance="-10000")
        owing = self.card()
        self.assertEqual((owing["recommended"], pick(owing, "now")["left"]), ("later", "₹1,10,000.00"))
        self.assertIn("Free money: ₹1,50,000.00 in the bank - ₹10,000.00 owed on cards = ₹1,40,000.00.", owing["calculation"])
        BankAccount.objects.filter(account_number="SYN-D2").delete()
        self.send("save", EMPTY | {"reserve": "5000"}, url=PreferenceTests.url)
        kept = self.card()  # the safe level is now 6 × 25,000
        self.assertEqual(kept["recommended"], "later")
        self.assertIn("₹1,50,000.00.", next(line for line in kept["calculation"] if line.startswith("Safe level")))

    def test_a_missing_figure_is_named_and_never_filled_in(self):
        BankAccount.objects.create(user=self.owner, account_number="SYN-D2", nickname="Synthetic Card", currency="INR", account_type="credit", current_balance=None)
        unknown = self.card()
        self.assertEqual((unknown["recommended"], unknown["recommendation"], pick(unknown, "now")["left"]), (None, decisions.NOT_ENOUGH, "Not known"))
        self.assertIn("Synthetic Card", unknown["missing"][0])
        BankAccount.objects.filter(user=self.owner).delete()
        empty = self.card()
        self.assertEqual((empty["recommended"], empty["inputs"][0]["value"]), (None, None))
        self.assertIn("bank balance", empty["missing"][0])
        self.assertEqual(self.advice()["recommended"], None)
        self.assertIn("confirmed rupee loan", " ".join(self.advice()["missing"]))

    def test_prepaying_keeps_the_cushion_and_shows_the_interest_sum(self):
        loan = self.loan()  # 20,000 rent + 10,000 EMI, so the safe level is 1,80,000
        self.assertEqual(self.advice()["recommended"], "nothing")
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="230000.00")
        card = self.advice()  # 50,000 is above the safe level: the amount and its assumed 4% + 18% GST charge fit in it
        self.assertEqual((card["recommended"], pick(card, "prepay")["left"], pick(card, "prepay")["title"]), ("prepay", "₹1,80,000.01", "Prepay ₹47,746.37"))
        self.assertIn("after an assumed charge", card["recommendation"])
        self.assertIn("foreclosure statement", " ".join(card["missing"]))
        self.assertEqual(self.advice(amount="60000")["recommended"], "nothing")  # below the cushion
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="150000.00")
        self.assertIn("does not cover", self.advice(amount="190000")["recommendation"])
        Loan.objects.filter(pk=loan.pk).update(verification_status="estimated")
        self.assertIsNone(self.advice()["recommended"])

    def test_an_assumed_return_never_decides_alone(self):
        self.loan()
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="230000.00")
        self.assertEqual(self.advice(expected="3")["recommended"], "prepay")
        unset = self.advice(expected="20")
        self.assertIsNone(unset["recommended"])
        self.assertIn("How careful you are", " ".join(unset["missing"]))
        self.assertIn("can be lower, or a loss", pick(unset, "invest")["risk"])
        for caution, expected in (("careful", "prepay"), ("bold", "invest")):
            self.send("save", EMPTY | {"caution": caution}, url=PreferenceTests.url)
            self.assertEqual(self.advice(expected="20")["recommended"], expected)
        self.assertIn("not certain", self.advice(expected="20")["recommendation"])

    def test_a_dearer_loan_is_pointed_out(self):
        cheap = self.loan(interest_rate=9, loan_type="home", emi="2000")
        self.loan(lender="Costly Bank", interest_rate=18, emi="2000")
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="250000.00")
        card = self.advice(loan=str(cheap.pk))
        self.assertEqual(card["recommended"], "nothing")
        self.assertIn("Costly Bank charges 18% a year against 9% here, so clear that one first", card["recommendation"])
        self.assertIn("Costly", self.advice()["question"])


    def test_loans_and_recommendations_give_the_same_answer(self):
        """Critic C-30: Recommendations said prepay while the foreclosure plan on Loans said do not."""
        loan = self.loan()
        document = LoanClosureDocument.objects.create(loan=loan, file_name="synthetic.pdf", uploaded_file="synthetic.pdf", verification_status="verified")
        quote = LoanForeclosureSnapshot.objects.create(loan=loan, closure_document=document, document_type="foreclosure_statement", statement_date=timezone.localdate(),
                                                       outstanding_principal="200000")
        costly = self.loan(lender="Costly Bank", interest_rate=18, emi="2000", verification_status="estimated")

        def both(cash="260000", charge="0", tax="0", lock_in=None, dearer=False):
            BankAccount.objects.filter(pk=self.bank.pk).update(current_balance=cash)
            LoanForeclosureSnapshot.objects.filter(pk=quote.pk).update(foreclosure_charges=charge, taxes_gst=tax)
            Loan.objects.filter(pk=loan.pk).update(lock_in_months=lock_in)
            Loan.objects.filter(pk=costly.pk).update(verification_status="confirmed" if dearer else "estimated")
            plan = self.client.get(f"/api/loans/{loan.pk}/foreclosure-plan/", {"saving": "20000"}).json()["recommendation"]
            return plan["plan"], self.advice(loan=str(loan.pk))

        for expected, case in (("save_and_close", {}), ("prepay_part_now", {"charge": "20000", "tax": "3600"}), ("do_not_foreclose", {"charge": "80000", "tax": "14400"}),
                               ("wait_for_lock_in", {"lock_in": 120}), ("clear_another_first", {"dearer": True}), ("build_emergency_fund_first", {"cash": "90000"})):
            with self.subTest(expected=expected):
                plan, card = both(**case)
                self.assertEqual((plan, card["recommended"]), (expected, "prepay" if expected in ("save_and_close", "prepay_part_now") else "nothing"), card["recommendation"])
        for charge in range(0, 100001, 5000):  # the edge between yes and no is the same on both pages
            plan, card = both(charge=str(charge))
            self.assertEqual(plan in ("save_and_close", "prepay_part_now"), card["recommended"] == "prepay", (charge, plan, card["recommendation"]))
        self.assertIn("would cost more than", both(charge="80000")[1]["recommendation"])
        self.assertIn("lock-in", both(lock_in=120)[1]["recommendation"])

    def test_a_floating_home_loan_is_judged_without_a_charge_on_both_pages(self):
        """RBI: no charge on a person for prepaying a floating-rate home loan; other floating loans given from 1 January 2026."""
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="260000.00")
        loan = self.loan(loan_type="home", rate_type="floating", start_date=date(2025, 1, 5))
        ask = lambda **query: self.client.get(f"/api/loans/{loan.pk}/foreclosure-plan/", {"saving": "20000"} | query).json()
        fees, card = ask()["fees"], self.advice(loan=str(loan.pk))
        self.assertEqual((fees["basis"], Decimal(fees["percent"]), card["recommended"]), ("rule", 0, "prepay"))
        for text in (fees["source"], next(row for row in card["inputs"] if row["name"] == "Charge for prepaying")["from"]):
            self.assertIn("RBI", text)
        self.assertIn("no charge", card["recommendation"])
        self.assertEqual(ask(fee_percent="2")["fees"]["basis"], "estimated")  # a rate the person entered comes first
        for change, expected in (({"loan_type": "personal"}, 4), ({"start_date": date(2026, 1, 1)}, 0), ({"loan_type": "business"}, 4), ({"loan_type": "home", "rate_type": "fixed"}, 4), ({"rate_type": ""}, 4)):
            Loan.objects.filter(pk=loan.pk).update(**change)
            with self.subTest(change=change):
                self.assertEqual(Decimal(ask()["fees"]["percent"]), expected)
        self.assertIn("rate type", " ".join(ask()["missing"]))  # a home loan with no rate type: asked for, with the reason
        self.assertIn("floating", ask()["fees"]["source"])
        self.assertIn("fixed or floating", " ".join(self.advice(loan=str(loan.pk))["missing"]))
        document = LoanClosureDocument.objects.create(loan=loan, file_name="synthetic.pdf", uploaded_file="synthetic.pdf", verification_status="verified")
        LoanForeclosureSnapshot.objects.create(loan=loan, closure_document=document, document_type="foreclosure_statement", statement_date=timezone.localdate(),
                                               outstanding_principal="200000", foreclosure_charges="2000")
        Loan.objects.filter(pk=loan.pk).update(rate_type="floating")
        self.assertEqual((ask()["fees"]["basis"], Decimal(ask()["fees"]["percent"])), ("verified", 1))  # the lender's own statement comes first

    def test_every_page_measures_the_safety_cushion_after_card_debt(self):
        """The planner said 1.7 months while the calculator on the same page, Home, Budgets and Risk left the card out."""
        from alfred_ai.services import home_money
        from apps.budgets.services.budget_intelligence import budget_intelligence_service
        from apps.budgets.services.financial_profile import build_profile
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        from apps.investments.services.beginner_guide import _not_ready
        from apps.risk.services.risk_intelligence import risk_intelligence
        loan = self.loan()  # 30,000 of essential costs a month
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="190000.00")
        card = BankAccount.objects.create(user=self.owner, account_number="SYN-D4", nickname="Synthetic Card", currency="INR", account_type="credit", current_balance="-139000")
        cache.clear()
        plan = self.client.get(f"/api/loans/{loan.pk}/foreclosure-plan/", {"saving": "20000"}).json()
        calculator = self.client.get(f"/api/loans/{loan.pk}/prepayment/", {"amount": "1000"}).json()["liquidity"]
        scenario = self.client.get("/api/loans/scenarios/", {"kind": "prepay_home_or_keep_cash", "loan": loan.pk, "amount": "1000"}).json()
        base = resolve_canonical_financial_baseline(self.owner)
        self.assertEqual((plan["emergency"]["runway_months"], calculator["status"], str(calculator["cash_after"])), ("1.7", "thin", "50000.0"))
        self.assertEqual(scenario["assumptions"]["liquid_cash"], "51000.00", scenario)
        self.assertEqual((base["liquid_runway_months"], base["liquid_cash"]), (1.7, 190000))
        self.assertIn("1.7 months", _not_ready(self.owner)[0])
        self.assertIn("₹51,000", " ".join(budget_intelligence_service._generate_budget_recommendations(self.owner, 80000, 30000, 50000, {})))
        profile = build_profile({**base, "sample_months": 3}, {}, [], [], today=timezone.localdate())["ratios"]
        self.assertEqual(str(profile["emergency_months"]["value"]), "1.7")
        note = next(row for row in home_money.money_panel(self.owner)["noticed"] if row.get("key") == "cushion")
        self.assertIn("1.7 months", note["text"]); self.assertIn("card", note["why"])
        BankAccount.objects.filter(pk=card.pk).update(current_balance=None)
        cache.clear()
        base = resolve_canonical_financial_baseline(self.owner)
        self.assertEqual((base["metric_states"]["liquid_runway_months"]["status"], base["unknown_cards"]), ("unavailable", [card.display_name]))
        self.assertEqual(self.client.get(f"/api/loans/{loan.pk}/prepayment/", {"amount": "1000"}).json()["liquidity"]["status"], "unknown")
        self.assertIsNone(risk_intelligence.build_outlook(self.owner)["module_signals"]["emergency_months"])

    def test_net_worth_in_chat_names_a_card_it_cannot_count(self):
        from apps.ml_engine.services.instant_answers import _baseline
        self.assertNotIn("does not know what you owe", _baseline(self.owner, "net_worth")["answer"])
        BankAccount.objects.create(user=self.owner, account_number="SYN-D5", nickname="Synthetic Card", currency="INR", account_type="credit", current_balance=None)
        cache.clear()
        for kind in ("net_worth", "owed"):
            answer = _baseline(self.owner, kind)["answer"]
            self.assertIn("does not know what you owe on Synthetic Card", answer)

    def test_money_kept_free_each_month_is_still_held_later(self):
        """Critic C-29: it was taken off each month and never counted as held."""
        self.send("save", EMPTY | {"reserve": "5000"}, url=PreferenceTests.url)
        self.assertEqual(pick(self.card(amount="60000", months=2), "later")["left"], "₹2,10,000.00")  # 1,50,000 + 2 × 60,000 - 60,000
        answer = affordability_answer(self.owner, "Can I afford ₹60,000 in 2 months?")["answer"]
        self.assertIn("₹1,50,000 + 2 × ₹60,000 = ₹2,70,000", answer)
        self.assertIn("(₹1,50,000)", answer)  # and the cushion still holds six months of it

    def test_unpaid_bills_are_counted_once_and_named(self):
        """Critic C-26. An unknown amount, another currency, and a bill the monthly costs already hold are said, not counted."""
        today = timezone.localdate()
        blank = {"name": "Synthetic Tax", "kind": "other", "amount": "40000", "currency": "INR", "due_on": (today + timedelta(days=5)).isoformat(), "repeat": "0",
                 "late_fee": "", "upi": "", "reference": "", "note": ""}
        with patch("apps.ml_engine.services.bills._seen_paid", return_value={}):
            for change in ({}, {"name": "Synthetic Water", "amount": ""}, {"name": "Synthetic Cloud", "currency": "USD"}, {"name": "Later Fees", "due_on": (today + timedelta(days=50)).isoformat()},
                           {"name": "Synthetic Power", "amount": "1800", "repeat": "1"}, {"name": "House rent", "amount": "20000", "repeat": "1"}):
                self.assertEqual(self.send("save_bill", blank | change, url="/api/ai/bills/").status_code, 200)
            Expense.objects.create(user=self.owner, amount="1750", direction="debit", currency="INR", merchant="SYNTHETIC POWER LTD", category="utilities",
                                   transaction_date=today.replace(day=1) - timedelta(days=10))
            card, answer = self.card(), affordability_answer(self.owner, "Can I afford a phone for 30000?")["answer"]
            later = self.card(months=2)
        self.assertEqual((card["recommended"], pick(card, "now")["left"]), ("later", "₹80,000.00"))  # 1,50,000 - 40,000 - 30,000
        self.assertIn("- ₹40,000.00 of unpaid bills = ₹1,10,000.00", " ".join(card["calculation"]))
        for text in (answer, " ".join(card["calculation"] + card["assumptions"])):
            for part in ("Synthetic Tax ₹40,000.00", "No amount is entered for the Synthetic Water bill", "Synthetic Cloud bill is in USD", "Synthetic Power bill is not counted again", "House rent bill is not counted again"):
                self.assertIn(part, text)
            self.assertNotIn("Later Fees", text)
        self.assertIn("Later Fees", " ".join(later["calculation"]))
        self.assertEqual(bills.unpaid(self.other, today, today + timedelta(days=60))["total"], 0)


class DecisionHistoryTests(DecisionFixtures):
    def test_advice_choice_and_outcome_are_kept_for_that_person_only(self):
        kept = self.ask()
        self.assertEqual((kept["state"], kept["card"]["recommended"], kept["changed"]), ("open", "later", []))
        self.assertEqual(self.send("done", {"id": kept["id"], "outcome": "x"}).status_code, 400)  # nothing chosen yet
        self.assertEqual(self.send("choose", {"id": kept["id"], "option": "gamble"}).status_code, 400)
        self.send("choose", {"id": kept["id"], "option": "now"})
        done = self.send("done", {"id": kept["id"], "outcome": "Bought it in a sale"}).json()["cards"][0]
        self.assertEqual((done["choice"], done["state"], done["outcome"], done["card"]["recommended"]), ("now", "done", "Bought it in a sale", "later"))
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).json()["cards"], [])
        self.assertEqual(self.send("remove", {"id": kept["id"]}).status_code, 400)
        self.client.force_login(self.owner)
        self.assertEqual(self.send("remove", {"id": kept["id"]}).json()["cards"], [])
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.current_balance, Decimal("150000.00"))  # nothing here moves money

    def test_changed_records_mark_a_card_and_an_older_page_cannot_undo_a_choice(self):
        kept = self.ask()
        old = self.client.get(self.url).json()["revision"]
        self.send("choose", {"id": kept["id"], "option": "later"})
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="500000.00")
        self.assertEqual(self.client.get(self.url).json()["cards"][0]["changed"], ["Money in the bank"])
        for action, fields in (("recalculate", {"id": kept["id"]}), ("dismiss", {"id": kept["id"]})):
            self.assertEqual(self.send(action, fields, revision=old).status_code, 409)
        fresh, before = self.send("recalculate", {"id": kept["id"]}).json()["cards"]
        self.assertEqual((fresh["card"]["recommended"], fresh["choice"], fresh["changed"]), ("now", "", []))
        self.assertEqual((before["choice"], before["card"]["recommended"], before["replaced_by"]), ("later", "later", fresh["id"]))
        self.assertEqual(self.send("recalculate", {"id": before["id"]}).status_code, 400)
        self.assertEqual(self.send("dismiss", {"id": fresh["id"]}).json()["cards"][0]["state"], "dismissed")

    def test_wrong_fields_change_nothing(self):
        stranger = Loan.objects.create(user=self.other, principal="1000", remaining_balance="1000", emi="100", interest_rate=9, tenure_months=12,
                                       start_date=date(2026, 1, 5), verification_status="confirmed")
        for fields in ({"kind": "afford"}, {"kind": ["afford"]}, "text", {"kind": "afford", "what": "x", "amount": "-5", "months": ""}, {"kind": "afford", "what": "x", "amount": "5", "months": "1.5"},
                       {"kind": "prepay", "loan": str(stranger.pk), "amount": "", "expected": ""}, {"kind": "prepay", "loan": "", "amount": "", "expected": "31"},
                       {"kind": "prepay", "loan": "", "amount": "", "expected": "NaN"}):
            with self.subTest(fields=fields):
                self.assertEqual(self.send("ask", fields).status_code, 400)
        self.assertEqual(self.client.get(self.url).json()["cards"], [])


class StatedCautionTests(DecisionFixtures):
    def test_what_the_person_said_wins_over_the_risk_level_worked_out_for_them(self):
        page = "/api/integrations/recommendations/overview/?investment_amount=10000"
        self.assertIn("worked out from your own records", self.client.get(page).json()["investments"]["recommendations"][0]["match_reason"])
        for caution, level in (("careful", "conservative"), ("bold", "aggressive")):
            self.send("save", EMPTY | {"caution": caution}, url=PreferenceTests.url)
            data = self.client.get(page).json()  # not the cached page from before
            self.assertEqual(data["profile"]["risk_appetite"], level)
            risks = {row["investment"]["risk"] for row in data["investments"]["recommendations"]}
            self.assertEqual("High" in risks, caution == "bold", risks)
            self.assertIn("as you said in Settings", data["investments"]["recommendations"][0]["match_reason"])


class DismissedPrivateItemTests(Fixtures):
    """L3-PRO over the vault lists: the plain log keeps a keyed digest of what was answered, never its words."""

    def setUp(self):
        super().setUp()
        self.day = timezone.localdate()
        soon = (self.day + timedelta(days=5)).isoformat()
        put = lambda module, action, fields: module.change(self.owner, action, fields, household.load(self.owner)["revision"])
        self.put = put
        self.thing = {"name": "Synthetic fridge", "place": "", "bought_on": "", "ends_on": soon, "ending": "warranty", "note": ""}
        self.bill = {"name": "Synthetic Power", "kind": "electricity", "amount": "500", "currency": "INR", "due_on": soon, "repeat": "1", "late_fee": "", "upi": "", "reference": "", "note": ""}
        put(household, "save_thing", self.thing); put(bills, "save_bill", self.bill)
        put(kitchen, "save_item", {"name": "Synthetic milk", "quantity": "1", "unit": "l", "place": "", "best_before": "", "opened_on": "", "low_at": "2"})
        self.key = lambda part: next(iter(household.load(self.owner)[part]))

    def titles(self, days=0):
        found = [task_bots.run(self.owner, bot, self.day + timedelta(days=days), trigger="schedule") for bot in ("household", "bills_due", "daily_review")]
        return sorted(item["title"] for proposal in found if proposal for item in proposal["items"])

    def test_answered_private_items_stay_away_until_their_facts_change(self):
        self.assertEqual(len(self.titles()), 5)  # fridge, milk, bill, and the first of each list again in the daily review
        for proposal in task_bots.pending(self.owner):
            self.assertTrue(proposal["why"].startswith("Daily check: "))
            task_bots.dismiss(self.owner, proposal["proposal_id"])
        self.assertEqual(self.titles(1), [])
        self.put(bills, "save_bill", self.bill | {"id": self.key("bills"), "amount": "900"})
        self.assertEqual([title.split(",")[0] for title in self.titles(1)], ["Bills and EMIs due: Synthetic Power: ₹900.00", "Synthetic Power: ₹900.00"])
        self.put(household, "save_thing", self.thing | {"id": self.key("things"), "name": "Synthetic freezer"})
        self.put(kitchen, "move_item", {"id": self.key("pantry"), "kind": "used", "amount": "0.5", "unit": "l", "cause": "", "best_before": ""})
        again = " ".join(self.titles(1))
        self.assertIn("Synthetic freezer", again)
        self.assertIn("Running low: Synthetic milk", again)
        self.assertNotIn("Synthetic", str(list(OperationalLog.objects.values_list("payload", "message"))))

    def test_an_older_row_without_a_digest_counts_by_id_and_an_odd_one_stops_nothing(self):
        items = [{"id": item["id"], "url": item["url"], "action": None} for item in task_bots.household(self.owner, self.day)]
        for old in (items[:1], 7, ["x", {"title": "x"}], None):
            OperationalLog.objects.create(user=self.owner, module="assistant", scope=task_bots.SCOPE, event_type=task_bots.DISMISSED, message="",
                                          payload={"bot": "household", "items": old, "read_live": True})
        shown = task_bots.run(self.owner, "household", self.day, trigger="schedule")
        self.assertEqual([item["id"] for item in shown["items"]], [items[1]["id"]])


class DecisionChatTests(DecisionFixtures):
    def say(self, text):
        cache.clear()
        return hybrid_answer(None, self.owner, text, scope="general")

    def test_chat_gives_the_cards_answer_and_saves_nothing(self):
        self.assertIn(self.card(amount="60000")["recommendation"], self.say("Can I afford a 60000 phone?")["answer"])
        self.loan()
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="230000.00")
        for text, asked in (("Should I prepay my loan?", {}), ("Should I prepay 50000 on my personal loan or invest at 20%?", {"amount": "50000", "expected": "20"})):
            result, card = self.say(text), self.advice(**asked)
            self.assertEqual((result["provider"], result["grounding"]), ("local_evidence", "canonical_prepay"))
            for line in (card["question"], card["recommendation"], *card["calculation"], *card["missing"]):
                self.assertIn(line, result["answer"])
        self.assertEqual(self.client.get(self.url).json()["cards"], [])

    def test_the_loans_own_rate_is_not_the_return_on_an_investment(self):
        self.loan(interest_rate="8.5")
        BankAccount.objects.filter(pk=self.bank.pk).update(current_balance="230000.00")
        for text, expected in (("Should I prepay my 8.5% personal loan or invest at 10%?", "10"), ("Should I prepay my personal loan at 8.5%?", ""),
                               ("Is it better to invest at 10% or prepay my personal loan at 8.5%?", "10"), ("Should I prepay my personal loan or earn 7% in an FD?", "7")):
            with self.subTest(text=text):
                self.assertIn(" ".join(self.advice(expected=expected)["calculation"]), " ".join(self.say(text)["answer"].split()))
                self.assertEqual("with freed EMIs invested too" in self.say(text)["answer"], bool(expected))

    def test_a_loan_the_person_does_not_have_is_not_answered_with_another_one(self):
        self.loan()
        self.assertIn("no confirmed rupee car loan", self.say("Should I prepay my car loan?")["answer"])
        self.assertIn("personal loan", self.say("Should I prepay my personal loan?")["answer"])

    def test_other_loan_questions_are_left_alone(self):
        for text in ("Should I take a loan close to my home?", "What is my loan balance?", "Prepay rules for loans"):
            self.assertIsNone(decisions.prepay_answer(self.owner, text))
