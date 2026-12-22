"""Statements read by their own printed balances: Bank of Baroda (a savings account, often with a loan) and HSBC cards.

Text from a scan or a printed email loses its spaces, so headings are matched with the spaces removed. A row counts only when its
amount follows from the balances the bank printed; anything else is listed for the owner instead of being guessed.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

AMOUNT = r"\d[\d,]*\.\d{2}"
BOB_SECTION = re.compile(r"STATEMENTOFTRANSACT\w{2,6}?IN(SAVINGS|CURRENT|OVERDRAFT|LOAN)ACCOUNT(\d{8,20})")
BOB_PERIOD = re.compile(r"PERIOD(?:FROM)?([A-Z]{3}\d{2},\d{4})(?:-|TO)([A-Z]{3}\d{2},\d{4})")
BOB_ROW = re.compile(rf"^(\d{{2}}-\d{{2}}-\d{{4}})\s*(.*?)\s*({AMOUNT})\s+({AMOUNT})\s*(Cr|Dr)\.?$", re.IGNORECASE)
BOB_BALANCE = re.compile(rf"^\d{{2}}-\d{{2}}-\d{{4}}(OPENING|CLOSING)BALANCE({AMOUNT})(CR|DR)$")
BOB_LOAN = re.compile(rf"^(\d{{2}}-\d{{2}}-\d{{4}})\s+({AMOUNT})\s+({AMOUNT})\s+(\d+)\s*M\s+(\d+(?:\.\d+)?)\s+(\d{{2}}-\d{{2}}-\d{{4}})\s+(\d{{2}}-\d{{2}}-\d{{4}})$")
NARRATION = r"(?:UPI|IMPS|NEFT|RTGS|NACH|ACH|ECS|ATM|POS)/"
HSBC_ROW = re.compile(rf"^(\d{{2}})\s?([A-Z]{{3}})\s+(.+?)\s+({AMOUNT})(\s*CR\b)?(?:\s.*)?$")
HSBC_DUE = re.compile(rf"^(\d{{2}}\s*[A-Z]{{3}}\s*\d{{4}})\s+({AMOUNT})$")


def _squeeze(value: str) -> str:
    return re.sub(r"\s+", "", value).upper()


def _money(value: str) -> Decimal:
    return Decimal(value.replace(",", ""))


def _day(value: str, form: str) -> date | None:
    try:
        return datetime.strptime(value, form).date()
    except ValueError:
        return None


def read_layout(text: str) -> dict | None:
    """The statement as {bank_name, account_number, kind, start, end, rows, unparsed, notes, loan, card}, or None for any other layout.

    Each row is (date, narration, amount, direction, balance after it or None), oldest first."""
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    squeezed = [_squeeze(line) for line in lines]
    whole = "\n".join(squeezed)
    if "HSBC" in whole and "CREDITCARDSTATEMENT" in whole:
        return _hsbc_card(lines, squeezed, whole)
    if "BANKOFBARODA" in whole and BOB_SECTION.search(whole):
        return _bank_of_baroda(lines, squeezed, whole)
    return None


def _plain(values: dict) -> dict:
    """Dates and amounts as text: these facts are stored with the upload as JSON."""
    return {key: value if value is None or isinstance(value, int) else str(value) for key, value in values.items()}


def _tidy(narration: str) -> str:
    # A scan can put the second line of a narration before the first: "ybl/UPI UPI/6678…@" is "UPI/6678…@ybl/UPI".
    swapped = re.match(rf"^(\S+) ({NARRATION}\S*)$", narration, re.IGNORECASE)
    if swapped:
        narration = f"{swapped.group(2)} {swapped.group(1)}"
    if "/" not in narration:
        narration = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", narration)  # "LoanRecoveryFor7461…"
    return re.sub(r"\s*@\s*", "@", narration)


def _bank_of_baroda(lines, squeezed, whole):
    rows, unparsed, notes, lead = [], [], [], []
    section = account = dated = ""
    opening = closing = None
    loan = {}
    for line, tight in zip(lines, squeezed):
        heading = BOB_SECTION.search(tight)
        if heading:
            section, number = heading.groups()
            lead, dated = [], ""
            if section == "LOAN":
                loan["loan_account_number"] = number
            elif account and account != number:
                unparsed.append({"text": line[:300], "reason": "A second account in the same file; upload it separately"})
                section = "OTHER"
            else:
                account = number
            continue
        balance = BOB_BALANCE.match(tight)
        if section == "LOAN":
            terms = BOB_LOAN.match(line)
            if terms:
                loan.update(start_date=_day(terms.group(1), "%d-%m-%Y"), principal=_money(terms.group(2)), emi=_money(terms.group(3)),
                            tenure_months=int(terms.group(4)), interest_rate=Decimal(terms.group(5)), next_due=_day(terms.group(7), "%d-%m-%Y"))
            elif balance and balance.group(1) == "CLOSING":
                loan.update(remaining_balance=_money(balance.group(2)), balance_date=_day(tight[:10], "%d-%m-%Y"))
            continue
        if section not in {"SAVINGS", "CURRENT", "OVERDRAFT"}:
            continue
        if balance:
            value = _money(balance.group(2)) * (-1 if balance.group(3) == "DR" else 1)
            if balance.group(1) == "CLOSING":
                closing = value
            elif opening is None:
                opening = value
            continue
        if dated and re.search(rf"{AMOUNT}\s+{AMOUNT}\s*(?:Cr|Dr)\.?$", line, re.IGNORECASE) and not re.match(r"\d{2}-\d{2}-\d{4}", line):
            line = f"{dated} {line}"  # the date was printed one line above its amounts
        dated = line if re.match(r"\d{2}-\d{2}-\d{4}\s*\S", line) and not re.search(rf"{AMOUNT}\s*(?:Cr|Dr)\.?$", line, re.IGNORECASE) else ""
        if dated:
            continue
        row = BOB_ROW.match(line)
        if row:
            sign = -1 if row.group(5).upper() == "DR" else 1
            rows.append([_day(row.group(1), "%d-%m-%Y"), " ".join([*lead, row.group(2)]).strip(), _money(row.group(3)), _money(row.group(4)) * sign, line])
            lead = []
        elif re.match(NARRATION, line, re.IGNORECASE):
            lead = [line]  # printed above its own date
        elif rows and not lead and re.fullmatch(r"\S{1,30}", line) and re.search(r"[@/\d]", line) \
                and not re.match(r"PAGE\d|HTTPS?:|1800\d", tight):
            rows[-1][1] += f" {line}"  # the rest of a narration printed under its date
    if opening is None or not account:
        return None
    result, before = [], opening
    for day, narration, amount, after, source in rows:
        if day is None or abs(after - before) != amount or not amount:
            unparsed.append({"text": source[:300], "reason": "The amount does not follow from the balance printed before it"})
        else:
            result.append((day, _tidy(narration) or "Bank of Baroda transaction", amount, "credit" if after > before else "debit", after))
        before = after
    if closing is not None and before != closing:
        unparsed.append({"text": f"Closing balance {closing}", "reason": f"The last row that was read ends at {before}; some rows are missing"})
    period = BOB_PERIOD.search(whole)
    if {"principal", "emi", "remaining_balance"} <= loan.keys():
        loan["lender"] = "Bank of Baroda"
        notes.append(f"This file also shows a loan: {loan['remaining_balance']} owed on {loan['balance_date']:%d %b %Y}, EMI {loan['emi']}, "
                     f"{loan['interest_rate']}%, {loan['tenure_months']} months from {loan['start_date']:%d %b %Y}. Confirming this statement does not add it; "
                     "record it on the Loans page.")
    else:
        loan = {}
    return {"bank_name": "Bank of Baroda", "account_number": account, "kind": "bank_statement", "rows": result, "unparsed": unparsed, "notes": notes,
            "start": _day(period.group(1).title(), "%b%d,%Y") if period else None, "end": _day(period.group(2).title(), "%b%d,%Y") if period else None,
            "loan": _plain(loan), "card": {}}


def _hsbc_card(lines, squeezed, whole):
    period = re.search(r"(\d{2}[A-Z]{3}\d{4})TO(\d{2}[A-Z]{3}\d{4})", whole)
    number = re.search(r"\d{2}X{10}\d{4}", whole)
    start, end = (_day(value.title(), "%d%b%Y") for value in period.groups()) if period else (None, None)
    if not start or not end or not number:
        return None
    rows, unparsed, due = [], [], None
    opening = net = None
    for line, tight in zip(lines, squeezed):
        before = re.match(rf"OPENINGBALANCE({AMOUNT})", tight)
        if before and opening is None:
            opening = _money(before.group(1))
            continue
        found = HSBC_DUE.match(line)
        if found and due is None:
            due = (_day(_squeeze(found.group(1)).title(), "%d%b%Y"), _money(found.group(2)))
            continue
        row = HSBC_ROW.match(line)
        if not row:
            continue
        if "NETOUTSTANDINGBALANCE" in tight:
            net = _money(row.group(4))
            continue
        # Rows print no year; it is the one that falls inside the statement period.
        day = next((value for year in (end.year, start.year) if (value := _day(f"{row.group(1)}{row.group(2).title()}{year}", "%d%b%Y"))
                    and start <= value <= end), None)
        if day is None:
            unparsed.append({"text": line[:300], "reason": "The date is outside the statement period"})
            continue
        rows.append((day, row.group(3), _money(row.group(4)), "credit" if row.group(5) else "debit"))
    if opening is None or net is None:
        return None
    rows.sort(key=lambda item: item[0])
    owed = opening + sum(amount if direction == "debit" else -amount for _, _, amount, direction in rows)
    if owed != net:
        unparsed.append({"text": f"Net outstanding balance {net}", "reason": f"The rows that were read add up to {owed}; some rows are missing or misread"})
    # Only the last row carries what is owed, so the card's balance becomes the printed total.
    result = [(*row, net if index == len(rows) - 1 else None) for index, row in enumerate(rows)]
    card, notes = {}, []
    if due and due[0] and due[0] >= end:
        rate = re.search(r"\((\d+(?:\.\d+)?)%P\.?A", whole)
        card = {"statement_date": end, "due_date": due[0], "statement_balance": net, "minimum_due": min(due[1], net), "apr": Decimal(rate.group(1)) if rate else None}
        notes.append(f"Payment due {due[0]:%d %b %Y}: {net} in full, {card['minimum_due']} at least. Confirming also records this under Loans > Credit cards.")
    return {"bank_name": "HSBC", "account_number": number.group(0), "kind": "credit_card_statement", "rows": result, "unparsed": unparsed, "notes": notes,
            "start": start, "end": end, "loan": {}, "card": _plain(card)}
