"""PERF-01: pairing by day and amount finds exactly the pairs the old full comparison found."""
from datetime import date, timedelta
from decimal import Decimal
from random import Random
from types import SimpleNamespace

from django.test import SimpleTestCase

from apps.expenses.services.financial_relationships import _detect_self_transfers, _looks_like_transfer, _normalize_reference, _normalize_text


def every_pair_compared(expenses):
    """The rule as it was before 30 December 2026: each transfer debit against each transfer credit."""
    debits = [item for item in expenses if item.direction == "debit" and _looks_like_transfer(item)]
    credits = [item for item in expenses if item.direction == "credit" and _looks_like_transfer(item)]
    used, pairs = set(), []
    for debit in sorted(debits, key=lambda item: (item.transaction_date, item.id), reverse=True):
        best, best_score = None, 0.0
        for credit in credits:
            if credit.id in used or abs((debit.transaction_date - credit.transaction_date).days) > 2 or abs(float(debit.amount) - float(credit.amount)) > 1:
                continue
            score = 0.56
            if _normalize_reference(debit.external_reference) and _normalize_reference(debit.external_reference) == _normalize_reference(credit.external_reference):
                score += 0.22
            if debit.bank_account_id and credit.bank_account_id and debit.bank_account_id != credit.bank_account_id:
                score += 0.12
            name = _normalize_text(debit.counterparty or debit.merchant)
            if name and name == _normalize_text(credit.counterparty or credit.merchant):
                score += 0.08
            if score > best_score:
                best, best_score = credit, score
        if best is not None and best_score >= 0.72:
            used.add(best.id)
            pairs.append([debit.id, best.id])
    return pairs


def made_up_rows(random, debits, credits, *, days, amounts):
    rows = [SimpleNamespace(
        id=number, direction="debit" if number <= debits else "credit", transaction_date=date(2026, 1, 1) + timedelta(days=random.randrange(days)),
        amount=Decimal(random.randrange(amounts * 4)) / 4, bank_account_id=random.choice([None, 1, 2, 3]),
        external_reference=random.choice(["", "", f"UTR{random.randrange(30):010}"]), transaction_fingerprint=str(number),
        merchant=random.choice(["Asha", "Ravi", ""]), counterparty="", description="", company_name="",
        raw_description=random.choice(["NEFT OWN", "UPI", "IMPS", "GROCERY"])) for number in range(1, debits + credits + 1)]
    random.shuffle(rows)
    return rows


class TransferPairTests(SimpleTestCase):
    def test_the_same_pairs_are_found_as_when_every_row_is_compared(self):
        found = 0
        for seed in range(60):  # few days and amounts, so many rows compete for one partner
            random = Random(seed)
            rows = made_up_rows(random, 60, 50, days=random.choice([4, 15, 60]), amounts=random.choice([3, 12, 60]))
            expected = every_pair_compared(rows)
            found += len(expected)
            self.assertEqual([event["transaction_ids"] for event in _detect_self_transfers(rows)], expected, seed)
        self.assertGreater(found, 300)
