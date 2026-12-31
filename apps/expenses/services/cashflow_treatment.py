from __future__ import annotations

from dataclasses import dataclass, replace
from collections import Counter, defaultdict, deque
from datetime import date, timedelta
from decimal import Decimal
import re

from django.db.models import Q
from django.utils import timezone

from apps.expenses.money import expense_money, money_float


CASHFLOW_REVIEW_AMOUNT_THRESHOLD = 50000.0
SUSPICIOUS_OTHER_DEBIT_TERMS = (
    "SELF CHQ",
    "SELF CHEQUE",
    "LOAN",
    "REPAYMENT",
    "FINCORP",
    "POONAWALLA",
    "SLICE",
    "FORECLOS",
    "CLOSURE",
    "SETTLEMENT",
)
LINK_FIELDS = ("user", "bank_account", "amount", "currency", "direction", "category", "classification", "transaction_date", "merchant", "description",
               "raw_description", "counterparty", "company_name", "external_reference", "transaction_fingerprint")
REFUND_RE = re.compile(r"REFUND|REVERSAL|REVERSED")
# Tax given back, and what an investment pays out, is money earned although the text also names a refund or a broker.
TAX_REFUND_RE = re.compile(r"\bTAX\W*REFUND|ITD\W*TAX")
EARNED_RE = re.compile(r"DIVIDEND|IDCW|\bINTEREST\b|CASHBACK")
CARD_BILL_RE = re.compile(r"BILL\W?PAY|BILLDESK|\bCRED\b|\bCARD|\bCC\b|AUTOPAY")
OWN_ACCOUNT_RE = re.compile(r"\bSELF\W*(?:TRANSFER|TRF|TPT)|\b(?:TO|FROM)\W+SELF\b|\bOWN\W+A(?:CC|/C)")
BANK_TRANSFER_RE = re.compile(r"\b(?:NEFT|RTGS|IMPS)\s*(?:CR|DR)\s*-\s*[^-]*-\s*([^-]{3,120})-")
REFUND_DAYS = 180
CARD_POSTING_DAYS = 5
CARD_DUE_DAYS = 30  # a bill paid this soon after a refund was worked out before it
NO_SHOP_WORDS = {"UPI", "NEFT", "IMPS", "RTGS", "ACH", "NACH", "POS", "CR", "DR", "CREDIT", "CREDITED", "DEBIT", "TXN", "TRANSACTION", "PAYMENT", "PAYMENTS", "CARD",
                 "BANK", "REF", "NO", "NUMBER", "ID", "FROM", "TO", "BY", "OF", "FOR", "THE", "AMOUNT", "FAILED", "ORDER", "PURCHASE", "MERCHANT", "ONLINE", "RRN", "UTR"}
CARD_ISSUERS = {"HDFC": "HDFC", "ICICI": "ICICI", "SBI": "SBI", "STATE BANK OF INDIA": "SBI", "AXIS": "AXIS", "KOTAK": "KOTAK", "BANK OF BARODA": "BOB", "BOB": "BOB",
                "ONECARD": "ONECARD", "ONE CARD": "ONECARD", "AMEX": "AMEX", "AMERICAN EXPRESS": "AMEX", "RBL": "RBL", "INDUSIND": "INDUSIND", "IDFC": "IDFC",
                "YES BANK": "YES", "FEDERAL": "FEDERAL", "AU BANK": "AU", "AU SMALL": "AU", "HSBC": "HSBC", "CITI": "CITI", "CITIBANK": "CITI",
                "STANDARD CHARTERED": "SCB"}
ISSUER_RE = re.compile(rf"\b({'|'.join(sorted(CARD_ISSUERS, key=len, reverse=True))})\b(\W*(?:BANK\W*)?(?:CREDIT\W*CARD|CARD|CC)\b)?")
MASKED_NUMBER_RE = re.compile(r"[X*]{2,}\W?(\d{4})\b")


@dataclass(frozen=True)
class CashflowTreatment:
    bucket: str
    reason: str
    counts_income: bool = False
    counts_direct_expense: bool = False
    counts_cashflow_outflow: bool = False
    counts_debt_service: bool = False
    counts_credit_card_payment: bool = False
    counts_investment: bool = False
    counts_transfer: bool = False
    requires_review: bool = False


CARD_PAYMENT = CashflowTreatment(
    bucket="credit_card_payment",
    reason="credit_card_settlement_separate_from_direct_expense",
    counts_cashflow_outflow=True,
    counts_credit_card_payment=True,
    counts_debt_service=True,
)


def classify_cashflow(expense) -> CashflowTreatment:
    """What one transaction's own fields say. For totals use cashflow_rows, which also reads the person's other records."""
    direction = _normalized(getattr(expense, "direction", ""))
    category = _normalized(getattr(expense, "category", ""))
    classification = _normalized(getattr(expense, "classification", ""))

    if direction == "credit":
        if category == "income":
            return CashflowTreatment(
                bucket="income",
                reason="credit_income_category",
                counts_income=True,
            )
        if category == "transfer":
            return CashflowTreatment(
                bucket="transfer_in",
                reason="credit_transfer_excluded_from_income",
                counts_transfer=True,
            )
        return CashflowTreatment(
            bucket="other_credit",
            reason="credit_not_confirmed_as_income",
        )

    if category == "transfer":
        return CashflowTreatment(
            bucket="transfer_out",
            reason="debit_transfer_excluded_from_spend",
            counts_transfer=True,
        )
    if category == "credit_card":
        return CARD_PAYMENT
    if category == "investment":
        return CashflowTreatment(
            bucket="investment",
            reason="investment_flow_separate_from_direct_expense",
            counts_cashflow_outflow=True,
            counts_investment=True,
        )
    if category == "loan" or classification == "loan":
        return CashflowTreatment(
            bucket="loan",
            reason="loan_or_emi_debit",
            counts_cashflow_outflow=True,
            counts_debt_service=True,
        )
    if _requires_other_debit_review(expense, category=category, classification=classification):
        return CashflowTreatment(
            bucket="review_required",
            reason="large_or_loan_like_other_debit_requires_review",
            requires_review=True,
        )
    if classification == "expense":
        return CashflowTreatment(
            bucket="expense",
            reason="direct_expense",
            counts_income=False,
            counts_direct_expense=True,
            counts_cashflow_outflow=True,
        )
    return CashflowTreatment(
        bucket="other",
        reason="uncategorized_cashflow_outflow",
        counts_cashflow_outflow=True,
    )


def cashflow_rows(expenses):
    """[(transaction, treatment, amount that counts)] for one person's transactions, so no payment counts twice.

    Text alone cannot tell a client's payment from money moved between two own accounts, or a card bill from a second
    payment for the same shopping. The person's other records can, so they are read here even for one week of rows.
    """
    expenses = list(expenses)
    treatments, counted = _links(next((item.user_id for item in expenses if item.pk), None))
    return [(item, treatments.get(item.pk) or classify_cashflow(item), counted.get(item.pk, _amount(item))) for item in expenses]


def _links(user_id) -> tuple[dict, dict]:
    """By transaction id: treatments that other records change, and amounts already counted elsewhere taken off."""
    treatments: dict[int, CashflowTreatment] = {}
    counted: dict[int, Decimal] = {}
    if user_id is None:
        return treatments, counted
    from apps.expenses.models import BankAccount, Expense

    rows = Expense.objects.filter(user_id=user_id, transaction_date__lte=timezone.localdate()).only(*LINK_FIELDS).order_by("transaction_date", "id")
    cards = set(BankAccount.objects.filter(user_id=user_id, account_type="credit").values_list("pk", flat=True))
    refunds = _sort_income(rows, cards, treatments, user_id)
    _take_off_refunds(rows, refunds, treatments, counted)
    if cards:
        _take_off_recorded_card_spending(rows, cards, treatments, counted)
    return treatments, counted


def _sort_income(rows, cards, treatments, user_id) -> list:
    """Statement import files every bank credit as income. Say which are not, and return the refunds."""
    from apps.career.services.income_intelligence import SALARY_KEYWORDS, is_never_pay
    from apps.expenses.models import BankAccount
    from apps.expenses.services.financial_relationships import _detect_loan_disbursements, _detect_self_transfers
    from apps.loans.models import Loan

    not_income = CashflowTreatment(bucket="other_credit", reason="refund_loan_or_investment_money_returned")
    moved_in = CashflowTreatment(bucket="transfer_in", reason="between_own_accounts", counts_transfer=True)
    moved_out = CashflowTreatment(bucket="transfer_out", reason="between_own_accounts", counts_transfer=True)
    refunds, unexplained = [], []
    account_holders = BankAccount.objects.filter(user_id=user_id).values_list("account_holder", flat=True)
    user = rows.model._meta.get_field("user").related_model.objects.get(pk=user_id)
    own_names = {_name(value) for value in (user.get_full_name(), *account_holders) if len(value.split()) > 1}  # many share a first name

    for item in rows.filter(direction="credit", category="income"):
        text = _text(item)
        if REFUND_RE.search(text) and not TAX_REFUND_RE.search(text):
            treatments[item.pk] = not_income
            refunds.append(item)
        elif item.bank_account_id in cards:
            treatments[item.pk] = moved_in  # paying a card is not earning
        elif TAX_REFUND_RE.search(text) or EARNED_RE.search(text):
            continue
        elif is_never_pay(item):
            treatments[item.pk] = not_income
        elif any(word in text for word in SALARY_KEYWORDS):
            continue
        elif _between_own_accounts(item, own_names):
            treatments[item.pk] = moved_in
        else:
            unexplained.append(item)

    # A payment filed as rent or groceries stays that: only one nobody has filed yet is read as a transfer.
    named = Q()
    for word in (" DR", "SELF", "OWN A"):
        named |= Q(raw_description__icontains=word)
    for item in rows.filter(named, direction="debit", category="other").exclude(classification="loan"):
        if _between_own_accounts(item, own_names):
            treatments[item.pk] = moved_out
    if not unexplained:
        return refunds

    near = rows.filter(direction="debit", amount__in={item.amount for item in unexplained}).exclude(bank_account_id__in=cards)
    debits = {item.pk: item for item in near}
    for event in _detect_self_transfers([*debits.values(), *unexplained]):
        debit_id, credit_id = event["transaction_ids"]
        treatments[credit_id] = moved_in
        if debits[debit_id].category == "other" and debits[debit_id].classification != "loan":
            treatments[debit_id] = moved_out
    left = [item for item in unexplained if item.pk not in treatments]
    loans = list(Loan.objects.filter(user_id=user_id)) if left else []
    for event in _detect_loan_disbursements(expenses=left, loans=loans, excluded_transaction_ids=set()):
        treatments[event["transaction_ids"][0]] = replace(not_income, reason="looks_like_loan_money", requires_review=True)
    return refunds


def _take_off_refunds(rows, refunds, treatments, counted) -> None:
    """A refund takes back the payment it belongs to. With no such payment on record nothing was counted, so nothing comes off."""
    if not refunds:
        return
    names = {name for item in refunds for name in (item.merchant, _shop(item).title()) if name}
    left, by_reference, by_shop, by_amount = {}, defaultdict(list), defaultdict(list), defaultdict(list)
    for item in rows.filter(Q(amount__in={item.amount for item in refunds}) | Q(merchant__in=names), direction="debit"):
        left[item.pk] = _amount(item)
        by_reference[_currency(item), item.external_reference].append(item)
        by_shop[_currency(item), _shop(item)].append(item)
        if (treatments.get(item.pk) or classify_cashflow(item)).bucket in {"expense", "other"}:
            by_amount[_currency(item), item.bank_account_id, left[item.pk]].append(item)
    for refund in refunds:
        currency, amount, shop, best = _currency(refund), _amount(refund), _shop(refund), None
        words = _shop_words(refund)
        near = [(item, True, False) for item in by_reference[currency, refund.external_reference]] if refund.external_reference else []
        near += [(item, False, True) for item in by_shop[currency, shop]] if words else []
        for item in by_amount[currency, refund.bank_account_id, amount]:
            # The amount alone is enough only when the refund names no shop; otherwise the payment must name it too, perhaps longer or shorter.
            bought_at = _shop_words(item) if words else words
            if left[item.pk] == amount and (not words or bought_at and (words <= bought_at or bought_at <= words)):
                near.append((item, False, bool(words)))
        for item, same_reference, same_shop in near:
            days = (refund.transaction_date - item.transaction_date).days
            if 0 <= days <= REFUND_DAYS and left[item.pk] >= amount:
                key = (same_reference, same_shop and left[item.pk] == amount, same_shop, -days, item.pk)
                best = max(best, (key, item), key=lambda pair: pair[0]) if best else (key, item)
        if best:
            item = best[1]
            counted[item.pk] = left[item.pk] = left[item.pk] - amount
            if (treatments.get(item.pk) or classify_cashflow(item)).bucket in {"expense", "other"}:
                by_amount[currency, item.bank_account_id, left[item.pk]].append(item)


def _take_off_recorded_card_spending(rows, cards, treatments, counted) -> None:
    """A card bill counts only for the part whose purchases are not on record; the recorded purchases already count.

    Purchases are held here in full by (card, currency). What the card was refunded pays for them, as a bill does.
    """
    from apps.expenses.models import BankAccount

    accounts = BankAccount.objects.in_bulk({*cards, *rows.filter(direction="debit").order_by().values_list("bank_account_id", flat=True).distinct()} - {None})
    purchases, received, refunded, last_day = defaultdict(deque), [], [], {}
    for item in rows.filter(bank_account_id__in=cards):
        last_day[item.bank_account_id] = item.transaction_date
        if item.direction == "credit":
            (refunded if REFUND_RE.search(_text(item)) else received).append(item)
        elif classify_cashflow(item).counts_cashflow_outflow:
            purchases[item.bank_account_id, _currency(item)].append([item.transaction_date, _amount(item)])
    shows_payments = {item.bank_account_id for item in received}
    received_by_amount = defaultdict(list)
    for item in received:
        received_by_amount[_currency(item), _amount(item)].append(item)

    payments = []  # (day, 0 bill or 1 refund, cards it can belong to, currency, amount, bill)
    bills = rows.filter(direction="debit").filter(Q(category="credit_card") | Q(amount__in={item.amount for item in received}))
    for bill in bills.exclude(bank_account_id__in=cards):
        treatment = treatments.get(bill.pk) or classify_cashflow(bill)
        if not treatment.counts_credit_card_payment and not (
                treatment.bucket in {"expense", "other", "review_required"} and CARD_BILL_RE.search(_text(bill))):
            continue
        currency, amount = _currency(bill), _amount(bill)
        possible = _cards_named(bill, accounts, cards)
        near = [item for item in received_by_amount[currency, amount]
                if item.bank_account_id in possible and -1 <= (item.transaction_date - bill.transaction_date).days <= CARD_POSTING_DAYS]
        match = min(near, key=lambda item: abs((item.transaction_date - bill.transaction_date).days), default=None)
        if match is not None:
            received_by_amount[currency, amount].remove(match)
            treatments[bill.pk] = CARD_PAYMENT
            payments.append((max(bill.transaction_date, match.transaction_date), 0, [match.bank_account_id], currency, amount, bill.pk))
        elif treatment.counts_credit_card_payment:
            # A bill no card shows receiving may still belong to a card whose statement does not reach that day yet.
            # shortcut: a bill that names no card may use up the purchases of the wrong one, until the person can say which card a bill paid
            covers = bill.transaction_date + timedelta(days=CARD_POSTING_DAYS)
            possible = [card for card in possible if card not in shows_payments or last_day[card] <= covers]
            payments.append((bill.transaction_date, 0, possible, currency, amount, bill.pk))
    payments += [(item.transaction_date, 0, [item.bank_account_id], _currency(item), _amount(item), None) for left in received_by_amount.values() for item in left]
    payments += [(item.transaction_date + timedelta(days=CARD_DUE_DAYS), 1, [item.bank_account_id], _currency(item), _amount(item), None) for item in refunded]

    for day, is_refund, possible, currency, amount, bill in sorted(payments, key=lambda item: (item[0], item[1], len(item[2]) > 1, item[5] or 0)):
        until = date.max if is_refund else day  # what the card owes back also pays for later purchases
        while amount > 0:
            oldest = min((purchases[card, currency] for card in possible if purchases[card, currency] and purchases[card, currency][0][0] <= until),
                         key=lambda lots: lots[0][0], default=None)
            if oldest is None:
                break
            taken = min(amount, oldest[0][1])
            amount -= taken
            oldest[0][1] -= taken
            if oldest[0][1] <= 0:
                oldest.popleft()
        if bill is not None:
            counted[bill] = amount


def _cards_named(bill, accounts, cards) -> list:
    """The recorded cards this bill can be for: every one of them, unless its text names a bank or a card number."""
    text = re.sub(r"@\w+", " ", _text(bill))  # a payment handle's bank is the shop's, not the card's
    payer = accounts.get(bill.bank_account_id)
    own_bank, own_number = (_issuers(payer), payer.account_number[-4:]) if payer else (set(), "")
    # The paying account's own bank is often in the text too; it names the card only when "card" follows it.
    # A UPI payment names the bank of whoever is paid ("CRED/AXIS BANK"), so there too only "card" after a bank makes it the card's.
    by_upi = re.search(r"\bUPI\b", text)
    named = {CARD_ISSUERS[found[1]] for found in ISSUER_RE.finditer(text) if found[2] or not by_upi and CARD_ISSUERS[found[1]] not in own_bank}
    numbers = set(MASKED_NUMBER_RE.findall(text)) - {own_number}

    def fits(card):
        number, issuers = card.account_number[-4:], _issuers(card)
        if numbers and number.isdigit() and len(number) == 4:
            return number in numbers
        return not named or not issuers or bool(named & issuers)
    return [pk for pk in sorted(cards) if fits(accounts[pk])]


def _issuers(account) -> set:
    return {CARD_ISSUERS[found[1]] for found in ISSUER_RE.finditer(f"{account.bank_name} {account.nickname}".upper())}


def _between_own_accounts(item, own_names) -> bool:
    text = _text(item)
    other_side = BANK_TRANSFER_RE.search(str(item.raw_description or "").upper())
    return bool(OWN_ACCOUNT_RE.search(text) or (other_side and _name(other_side.group(1)) in own_names))


def _name(value) -> str:
    """Statements wrap inside words, so names are compared without spaces or a title."""
    return "".join(re.findall(r"[A-Z]+", re.sub(r"^\s*(?:MR|MRS|MS)\b", "", str(value or "").upper())))


def _shop(item) -> str:
    return " ".join(re.sub(r"REFUND(?:ED)?|REVERSAL|REVERSED|[^A-Z0-9 ]", " ", str(item.merchant or "").upper()).split())


def _shop_words(item) -> set:
    """The words that name a shop: none for "UPI REVERSAL 123456"."""
    return {word for word in _shop(item).split() if word not in NO_SHOP_WORDS and sum(letter.isdigit() for letter in word) < 4}  # "1MG" is a shop


def _currency(item) -> str:
    return item.currency or "INR"


def _text(item) -> str:
    return " ".join(str(value or "") for value in (item.merchant, item.description, item.raw_description, item.counterparty, item.company_name)).upper()


def recent_full_months(expenses, today, count=3) -> list[tuple[int, int]]:
    """The last whole months (year, month) with money going out on record: what "a usual month" is worked out from on every page.

    A month that shows only a salary has no spending on record. It is unknown, not a month that cost nothing.
    """
    months = {(item.transaction_date.year, item.transaction_date.month) for item in expenses if item.direction == "debit"}
    return sorted(month for month in months if month < (today.year, today.month))[-count:]


def usual_months(expenses, today) -> tuple[list[tuple[int, int]], bool]:
    """The months an average is worked out from, and whether that is only the month still running (part of a month, no usual one)."""
    if months := recent_full_months(expenses, today):
        return months, False
    running = [(today.year, today.month)] if any(
        item.direction == "debit" and (item.transaction_date.year, item.transaction_date.month) == (today.year, today.month) for item in expenses) else []
    return running, bool(running)


def empty_cashflow_bucket() -> dict:
    return {key: Decimal("0") if isinstance(value, float) else value for key, value in {
        "income_total": 0.0,
        "transfer_in_total": 0.0,
        "other_credit_total": 0.0,
        "bank_credit_total": 0.0,
        "expense_total": 0.0,
        "loan_total": 0.0,
        "credit_card_payment_total": 0.0,
        "investment_total": 0.0,
        "transfer_out_total": 0.0,
        "other_total": 0.0,
        "review_required_total": 0.0,
        "unwanted_total": 0.0,
        "bank_debit_total": 0.0,
        "outflow_total": 0.0,
        "count": 0,
    }.items()}


def add_expense_to_cashflow_bucket(bucket: dict, expense, treatment: CashflowTreatment, amount: Decimal) -> None:
    direction = _normalized(getattr(expense, "direction", ""))

    if direction == "credit":
        bucket["bank_credit_total"] += _amount(expense)
    elif direction == "debit":
        bucket["bank_debit_total"] += _amount(expense)

    if treatment.bucket == "income":
        bucket["income_total"] += amount
    elif treatment.bucket == "transfer_in":
        bucket["transfer_in_total"] += amount
    elif treatment.bucket == "other_credit":
        bucket["other_credit_total"] += amount
    elif treatment.bucket == "expense":
        bucket["expense_total"] += amount
    elif treatment.bucket == "loan":
        bucket["loan_total"] += amount
    elif treatment.bucket == "credit_card_payment":
        bucket["credit_card_payment_total"] += amount
    elif treatment.bucket == "investment":
        bucket["investment_total"] += amount
    elif treatment.bucket == "transfer_out":
        bucket["transfer_out_total"] += amount
    elif treatment.bucket == "review_required":
        bucket["review_required_total"] += amount
    else:
        bucket["other_total"] += amount

    if treatment.counts_cashflow_outflow:
        bucket["outflow_total"] += amount
    bucket["count"] += 1


def summarize_cashflow(expenses) -> dict:
    bucket = empty_cashflow_bucket()
    for expense, treatment, amount in cashflow_rows(expenses):
        add_expense_to_cashflow_bucket(bucket, expense, treatment, amount)
    return bucket


def variable_spend_rows(expenses, *, monthly_housing=0, unlisted_card_bills=False, card_emis=(), treated=None):
    """Yield living costs after the housing amount already reserved in fixed costs.

    Apply that allowance once per calendar month, across all rent payments.
    Excess rent still counts; without a declared allowance, all rent counts.
    Transfers, investments, debt payments and unresolved debits are separate.
    unlisted_card_bills adds the part of each card bill whose purchases are not on record: what a month costs needs it,
    what was bought this week does not. card_emis: (start date, monthly amount, other loans with the same amount) of each card loan already
    in fixed costs, taken off that month's card bills once from the month after it starts, unless the month shows the instalment paid by itself. treated: the cashflow_rows of these transactions, when the caller has them already.
    """
    buckets = {"expense", "other", "credit_card_payment"} if unlisted_card_bills else {"expense", "other"}
    allowance = max(Decimal(str(monthly_housing or 0)), Decimal("0"))
    housing_used = defaultdict(lambda: Decimal("0"))
    treated = cashflow_rows(expenses) if treated is None else treated
    paid_alone = Counter((row.transaction_date.year, row.transaction_date.month, amount) for row, treatment, amount in treated if treatment.bucket == "loan") if card_emis else {}
    emi_left = {}
    for expense, treatment, amount in sorted(treated, key=lambda row: (row[0].transaction_date, row[0].pk or 0)):
        if treatment.bucket not in buckets:
            continue
        if expense.category == "rent":
            key = (expense.transaction_date.year, expense.transaction_date.month)
            covered = min(amount, max(allowance - housing_used[key], Decimal("0")))
            housing_used[key] += covered
            amount -= covered
        elif card_emis and treatment.bucket == "credit_card_payment":
            month = (expense.transaction_date.year, expense.transaction_date.month)
            if month not in emi_left:
                emi_left[month] = sum((emi for start, emi, others in card_emis if (start.year, start.month) < month and paid_alone[*month, emi] <= others), Decimal("0"))
            covered = min(amount, emi_left[month])
            emi_left[month] -= covered
            amount -= covered
        if amount > 0:
            yield expense, amount


def rounded_cashflow_bucket(bucket: dict) -> dict:
    payload = {}
    for key, value in bucket.items():
        if isinstance(value, (float, Decimal)):
            payload[key] = money_float(value)
        else:
            payload[key] = value
    payload["net_total"] = money_float(bucket.get("income_total", 0) - bucket.get("outflow_total", 0))
    payload["transaction_count"] = int(payload.get("count", 0))
    payload["excluded_transfer_total"] = money_float(bucket.get("transfer_in_total", 0) + bucket.get("transfer_out_total", 0))
    return payload


def _requires_other_debit_review(expense, *, category: str, classification: str) -> bool:
    if category != "other" and classification != "other":
        return False
    amount = _amount(expense)
    text = " ".join(
        str(value or "")
        for value in (
            getattr(expense, "merchant", ""),
            getattr(expense, "description", ""),
            getattr(expense, "raw_description", ""),
            getattr(expense, "counterparty", ""),
            getattr(expense, "company_name", ""),
        )
    ).upper()
    if any(term in text for term in SUSPICIOUS_OTHER_DEBIT_TERMS):
        return True
    return amount >= CASHFLOW_REVIEW_AMOUNT_THRESHOLD


def _normalized(value) -> str:
    return str(value or "").strip().lower()


def _amount(expense) -> Decimal:
    return expense_money(getattr(expense, "amount", 0) or 0)
