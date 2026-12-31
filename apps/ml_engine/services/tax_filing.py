"""Income tax filing helper (ALFRED 3.0: L3-ITR): the AIS and Form 26AS beside ALFRED's own records, and what is left to do.

The person downloads both files and files the return themselves; ALFRED never signs in to the portal. The lines read are kept in
their encrypted list, the files are not. A figure that was not read for certain is shown as not checked and never compared.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from alfred_ai.services.currency import money_text

from . import tax_statements
from .chat_reminders import ReminderError
from .household import LEAD, _words, editing, load
from .tax_policy import FINANCE_ACT_2026_SOURCE, SUPPORTED_YEARS, policy_coverage

URL = "/tax-optimizer/#taxFiling"
YEARS_KEPT = 4
NEAR = Decimal("1")  # AIS prints whole rupees
FORMS = {"ais": "AIS", "26as": "Form 26AS"}
WHO = {"none": "No business income", "business": "Business or professional income, no tax audit", "audit": "Accounts that need a tax audit"}
KINDS = {"salary": "Salary", "interest": "Interest", "dividend": "Dividends", "sale": "Shares and funds sold"}
DUE = {"none": (7, 31), "business": (8, 31), "audit": (10, 31)}
SOURCE = {"name": "Finance Act, 2026, in the Gazette of India", "url": FINANCE_ACT_2026_SOURCE, "read_on": "2026-12-31"}
STEPS = {"download": "Download your AIS and Form 26AS from the income tax portal and add both here.", "form16": "Get Form 16 from your employer, and the interest certificates from your banks.",
         "compare": "Look at every difference below. If the AIS is wrong, give feedback in the AIS on the portal.", "regime": "Choose the old or the new rules under Your figures.",
         "pay": "Pay any tax that is still left on the portal, before you file.", "file": "File the return on the income tax portal. ALFRED never signs in or files for you.",
         "verify": "Verify the return on the portal. Until then it does not count as filed."}
_NOISE = _words("ltd limited pvt private co company bank banking of the and india corporation corp plc branch")
_INTEREST = re.compile(r"\bINT(?:EREST)?\b|\bINT\W?(?:PD|CR|PAID|CREDIT)\b", re.I)
_DIVIDEND = re.compile(r"\bDIV(?:IDEND)?S?\b|DIVIDEND|\bDIV\d", re.I)
_REFUND = re.compile(r"refund|revers|income\s*tax|\bIT\s?dep", re.I)  # interest on a tax refund is not from a bank


def dates(year, who="none"):
    """The filing dates of one tax year, or {} when its law was not read."""
    if year not in SUPPORTED_YEARS:
        return {}
    end = int(year[:4]) + 1
    return {"due": date(end, *DUE[who]), "late": date(end, 12, 31), "revise": date(end + 1, 3, 31)}


def _name(text):
    words = _words(text)
    return frozenset(words - _NOISE or words)


def _entries(data):
    """The kept lines as the sums use them: without the AIS annexure that repeats an employer's salary, and with a taxed sale of land kept
    by an earlier version as the shares it is not."""
    who = lambda row: {row["tan"], _name(row["source"])} - {""}
    paid = set().union(*(who(row) for row in data["entries"] if row["kind"] == "salary"))
    return [{**row, "kind": "other", "rows": []} if row["kind"] == "sale" and row["from"] != "sft" else row for row in data["entries"] if "Ann" not in row["code"] or not who(row) & paid]


def _tax_deducted(files):
    """Tax deducted for each deductor (by TAN) in both files, side by side."""
    sums = {}
    for form, data in files.items():
        for row in data["entries"]:
            if row["from"] == "sft" or not row["tan"]:
                continue
            place = sums.setdefault(row["tan"], {"name": row["source"], "sure": True, "waiting": 0})
            place["sure"] &= row["sure"]
            place["waiting"] += row.get("waiting", 0)
            paid, tax = place.get(form, (Decimal("0"), Decimal("0")))
            place[form] = (paid + Decimal(row["amount"]), tax + Decimal(row["tax"] or 0))
    out = []
    for tan, row in sorted(sums.items(), key=lambda pair: pair[1]["name"]):
        ais, form = row.get("ais"), row.get("26as")
        if not row["sure"]:
            state, why = "unsure", "Not read for certain. Compare this one yourself."
        elif len(files) < 2:
            state, why = "waiting", f"Add your {FORMS['26as' if 'ais' in files else 'ais']} to check it."
        elif not ais or not form:
            state, why = "missing", f"Only in the {FORMS['ais' if ais else '26as']}. Ask the deductor whether it was reported with your PAN."
        elif all(abs(a - b) <= NEAR for a, b in zip(ais, form)):
            state, why = "match", "The same in both files."
        else:
            state, why = "different", "The two files do not agree. Ask the deductor, and compare with your certificate."
        if row["waiting"]:
            why += f" Entries not marked final in Form 26AS yet: {row['waiting']}."
        show = lambda pair: f"{money_text(pair[1])} on {money_text(pair[0])}" if pair and row["sure"] else "" if not pair else "not certain"
        out.append({"name": row["name"], "ais": show(ais), "26as": show(form), "state": state, "why": why})
    return out


def _reported(files):
    """Income by kind and payer. One payment can stand in the AIS twice (as tax deducted and as a bank report) and again in Form
    26AS, so each payer's figure is the largest of the three and never their sum. The
    two files can spell a name differently, so a deductor is known by its TAN first. A bank report has no TAN: `ask` names the
    deductors it may repeat when the names overlap and the amounts do not settle it."""
    found, by_tan = {}, {}
    for form, data in files.items():
        for row in data["entries"]:
            if row["kind"] not in KINDS:
                continue
            for name, amount in ([(sale["name"], Decimal(sale["amount"])) for sale in row["rows"]] if row["kind"] == "sale" and row["rows"] else [(row["source"], Decimal(row["amount"]))]):
                words = _name(name) if row["kind"] == "sale" or not row["tan"] else by_tan.setdefault(row["tan"], _name(name))
                place = found.setdefault((row["kind"], words), {"name": name, "sure": True, "sums": {}, "tax": {}})
                place["sure"] &= row["sure"]
                place["sums"][form, row["from"]] = place["sums"].get((form, row["from"]), Decimal("0")) + amount
                place["tax"][form] = place["tax"].get(form, Decimal("0")) + Decimal(row["tax"] or 0)
    reported = lambda row: {source for _, source in row["sums"]} == {"sft"}
    for (kind, words), row in list(found.items()):
        if kind not in ("interest", "dividend") or not reported(row):
            continue
        same = [other for (what, theirs), other in found.items() if what == kind and not any(source == "sft" for _, source in other["sums"]) and (words <= theirs or theirs <= words)]
        if same and row["sure"] and all(other["sure"] for other in same) and abs(sum(max(other["sums"].values()) for other in same) - max(row["sums"].values())) <= NEAR:
            del found[kind, words]
        elif same:
            row["ask"] = " and ".join(other["name"] for other in same)
    return [{"kind": kind, "words": words, "name": row["name"], "sure": row["sure"], "ask": row.get("ask", ""), "amount": max(row["sums"].values()), "tax": max(row["tax"].values())} for (kind, words), row in found.items()]


def _recorded(user, year, employers):
    """[{kind, name, text, amount}] in rupees from the person's own statements and holdings between 1 April and 31 March."""
    from apps.career.services.income_intelligence import SALARY_ACCOUNT_RE, SALARY_KEYWORDS, is_never_pay
    from apps.expenses.models import Expense
    from apps.investments.models import InvestmentInstalment
    start, end = date(int(year[:4]), 4, 1), date(int(year[:4]) + 1, 3, 31)
    rows, credited = [], []
    for item in Expense.objects.filter(user=user, direction="credit", transaction_date__range=(start, end)).in_rupee_totals().select_related("bank_account").order_by("transaction_date", "id"):
        text = " ".join(value for value in (item.merchant, item.company_name, item.counterparty, item.description, item.raw_description) if value)
        bank = item.bank_account.bank_name if item.bank_account else ""
        if _REFUND.search(text):
            continue
        if _DIVIDEND.search(text):
            kind, name = "dividend", item.merchant or "Dividend in your bank"
        elif _INTEREST.search(text):
            kind, name = "interest", bank or item.merchant or "Interest in your bank"
        elif not is_never_pay(item) and (any(word in SALARY_ACCOUNT_RE.sub(" ", text.upper()) for word in SALARY_KEYWORDS) or any(words <= _words(text) for words in employers)):
            kind, name = "salary", item.merchant or "Salary in your bank"
        else:
            continue
        credited.append((kind, item.amount, item.transaction_date))
        rows.append({"kind": kind, "name": name, "text": _words(f"{text} {bank}"), "amount": item.amount})
    for paid in InvestmentInstalment.objects.filter(user=user, amount__lt=0, cost__isnull=False, paid_on__range=(start, end)).select_related("investment").order_by("paid_on", "id"):
        holding, amount = paid.investment, -paid.amount
        if holding.currency not in (None, "", "INR"):
            continue
        kind = "sale" if paid.cost else "interest" if holding.asset_type in holding.FIXED_INCOME else "dividend"
        if any(kind == was and amount == seen and abs((paid.paid_on - on).days) <= 5 for was, seen, on in credited):
            continue  # the same payment is already there as the bank's credit
        rows.append({"kind": kind, "name": holding.asset_name, "text": _words(holding.asset_name if kind == "sale" else f"{holding.asset_name} {holding.institution}"), "amount": amount})
    return rows


def _why(kind, amount, tax, mine):
    if mine is None:
        return "missing", {"salary": "ALFRED has no bank credit that says salary for this year. Add the statements of that account.", "sale": "Not among your sales in Investments. Add it there, or check that it is yours."}.get(
            kind, "Not in your statements. Add the statement it was paid into, or check that it is yours.")
    if abs(amount - mine) <= NEAR:
        return "match", "The same as your records."
    if tax and abs(amount - tax - mine) <= NEAR:
        return "match", f"The same as your records after {money_text(tax)} of tax was deducted."
    gap = amount - tax - mine
    if gap < 0:
        return "different", f"Your records hold {money_text(-gap)} more than this, after tax. Check whether something was not reported; you still have to declare it."
    return "different", f"{money_text(gap)} less reached your records, after tax. " + ("PF and other cuts from pay often explain this; compare with Form 16." if kind == "salary" else
                        "Charges can explain a little of it; a larger gap can be a missing entry." if kind == "sale" else "A statement may be missing, or the interest was added to a deposit." if kind == "interest" else "A statement may be missing.")


def _payer(item, reported):
    """Which reported payer a recorded amount belongs to: the one that shares most words, so State Bank of India is not Bank of India."""
    def fits(row):
        if row["kind"] != item["kind"]:
            return False
        own = item["text"] - _NOISE
        return row["kind"] == "salary" or row["words"] <= item["text"] or (row["kind"] == "sale" and bool(own) and own <= row["words"])
    return max(filter(fits, reported), key=lambda row: len(_words(row["name"]) & item["text"]), default=None)


def _income(user, year, files):
    reported = _reported(files)
    mine, out = _recorded(user, year, [row["words"] for row in reported if row["kind"] == "salary"]), []
    pay = [row for row in reported if row["kind"] == "salary"]
    if len(pay) > 1:  # a bank credit seldom says which employer paid it
        reported = [row for row in reported if row["kind"] != "salary"] + [{"kind": "salary", "words": frozenset(), "name": " and ".join(row["name"] for row in pay), "sure": all(row["sure"] for row in pay),
                                                                             "amount": sum(row["amount"] for row in pay), "tax": sum(row["tax"] for row in pay)}]
    owner = [_payer(item, reported) for item in mine]
    for row in sorted(reported, key=lambda row: (list(KINDS).index(row["kind"]), row["name"])):
        same = [item for item, payer in zip(mine, owner) if payer is row]
        total = sum((item["amount"] for item in same), Decimal("0")) if same else None
        state, why = _why(row["kind"], row["amount"], row["tax"], total) if row["sure"] else ("unsure", "Not read for certain, so it was not compared. Look at the file yourself.")
        if row["sure"] and row.get("ask"):
            state, why = "unsure", f"This may be the same money as from {row['ask']}, reported twice. Compare the entries in the AIS."
        out.append({"kind": KINDS[row["kind"]], "name": row["name"], "reported": money_text(row["amount"]) if row["sure"] else "not certain", "mine": "" if total is None else money_text(total), "state": state, "why": why})
    left = {}
    for item in (item for item, payer in zip(mine, owner) if payer is None):
        left[item["kind"], item["name"]] = left.get((item["kind"], item["name"]), Decimal("0")) + item["amount"]
    for (kind, name), total in sorted(left.items(), key=lambda pair: (list(KINDS).index(pair[0][0]), pair[0][1])):
        out.append({"kind": KINDS[kind], "name": name, "reported": "", "mine": money_text(total), "state": "missing",
                    "why": "Only in your records. Declare it even though the statement does not show it."})
    return out


def _figures(year, files):
    """What the forms on the same page can start from: yearly income at slab rates, tax deducted and the sales. Never a partial sum."""
    entries = [row for data in files.values() for row in data["entries"]]
    if year not in SUPPORTED_YEARS:
        return {"why": f"ALFRED has checked tax rules only for {' and '.join(SUPPORTED_YEARS)}, so it does not work out the tax for {year}."}
    if "ais" not in files:
        return {"why": "Add your AIS to work out the tax from it."}
    if not all(row["sure"] for row in entries) or any(data["unread"] for data in files.values()):
        return {"why": "Some lines were not read for certain, so ALFRED does not add up your income from these files."}
    if any("Ann" in row["code"] for row in entries):
        return {"why": "One employer is only in the yearly salary annexure of the AIS, which ALFRED does not add up. Type your figures yourself."}
    reported = _reported(files)
    if asked := [row["name"] for row in reported if row["ask"]]:
        return {"why": f"The money from {' and '.join(asked)} may be in the AIS twice, so ALFRED does not add up your income from these files."}
    income = {kind: sum((row["amount"] for row in reported if row["kind"] == kind), Decimal("0")) for kind in KINDS}
    if 0 < income["salary"] < 75000:
        return {"why": "Your pay is less than the standard deduction, which the form above does not handle together with other income. Type your figures yourself."}
    if not income["salary"]:
        return {"why": "The AIS shows no salary, and the form above is for people with a salary. Work this one out on the portal."}
    source = files.get("26as") or files["ais"]
    others = sorted({row["what"] for row in entries if row["kind"] == "other" and row["from"] == "tds"})
    return {"why": "", "income": str(income["salary"] + income["interest"] + income["dividend"]), "deducted": str(sum((Decimal(row["tax"] or 0) for row in source["entries"]), Decimal("0"))),
            "left_out": others, "sales": [{"sold": sale["on"], "sale_value": sale["amount"], "cost": sale["cost"], "equity": sale["equity"], "name": sale["name"]}
                                            for row in files["ais"]["entries"] if row["kind"] == "sale" for sale in row["rows"]]}


def _year(user, year, row, today):
    files, when = {form: {**row["files"][form], "entries": _entries(row["files"][form])} for form in FORMS if form in row["files"]}, dates(year, row["who"])
    notes = [f"{data['unread']} {'entry' if data['unread'] == 1 else 'entries'} in the {FORMS[form]} could not be read. Look at the file for {'it' if data['unread'] == 1 else 'them'}." for form, data in files.items() if data["unread"]]
    people = {data["person"] for data in files.values() if data["person"]}
    if len(people) > 1:
        notes.append("The two files are for different PANs. Remove the one that is not yours.")
    return {"year": year, "who": row["who"], "dates": {key: day.isoformat() for key, day in when.items()}, "days_left": (when["due"] - today).days if when else None,
            "files": [{"form": form, "name": FORMS[form], "read_on": data["read_on"], "entries": len(row["files"][form]["entries"])} for form, data in files.items()], "notes": notes,
            "steps": [{"id": key, "text": text, "done": key in row["done"]} for key, text in STEPS.items()],
            "tax": _tax_deducted(files), "income": _income(user, year, files) if files else [], "figures": _figures(year, files) if files else {"why": ""}}


def _blank():
    return {"who": "none", "done": [], "files": {}}


def page(user, today):
    data = load(user)
    filing = policy_coverage(today)["filing_year"]
    rows = {**({filing: _blank()} if filing else {}), **data["tax"]}
    return {"revision": data["revision"], "years": [_year(user, year, row, today) for year, row in sorted(rows.items(), reverse=True)], "who": [{"id": key, "name": name} for key, name in WHO.items()], "source": SOURCE}


def _place(data, year):
    if year not in data["tax"] and len(data["tax"]) >= YEARS_KEPT:
        raise ReminderError(f"ALFRED keeps {YEARS_KEPT} tax years. Remove the files of an old one first.")
    return data["tax"].setdefault(year, _blank())


def keep(user, text, today):
    """Read one statement's text and keep its lines, replacing the earlier copy of the same form and year."""
    found = tax_statements.read(text)
    with editing(user) as data:
        _place(data, found["year"])["files"][found["form"]] = {**{key: found[key] for key in ("person", "entries", "unread")}, "read_on": today.isoformat()}
    return {"form": FORMS[found["form"]], "year": found["year"]}


def change(user, action, fields, revision):
    if not isinstance(fields, dict) or type(revision) is not int or not re.fullmatch(r"20\d\d-\d\d", str(fields.get("year"))):
        raise ReminderError("Use the page's own fields.")
    with editing(user, revision) as data:
        if fields["year"] not in data["tax"] and fields["year"] not in SUPPORTED_YEARS:
            raise ReminderError("That tax year is not in your list.")
        row = _place(data, fields["year"])
        if action == "step" and fields.get("step") in STEPS and type(fields.get("done")) is bool:
            row["done"] = [key for key in STEPS if (fields["done"] if key == fields["step"] else key in row["done"])]
        elif action == "who" and fields.get("who") in WHO:
            row["who"] = fields["who"]
        elif action == "remove_file" and fields.get("form") in row["files"]:
            del row["files"][fields["form"]]
        else:
            raise ReminderError("This change is not supported.")
        if row == _blank():
            del data["tax"][fields["year"]]


def due_items(user, today):
    """The next filing date of a year the person started here, until they tick it as filed."""
    from .task_bots import _item
    items = []
    for year, row in load(user)["tax"].items():
        when = dates(year, row["who"])
        if not when or "file" in row["done"]:
            continue
        late = today > when["due"]
        day = when["late"] if late else when["due"]
        if today <= day <= today + LEAD:
            items.append(_item(f"tax:{year}:{day.isoformat()}", f"Income tax return for {year}: {'last day to file late' if late else 'file by'} {day:%d %b %Y}",
                               "A late fee may apply. " * late + "The government sometimes moves this date, so check the portal. ALFRED never files for you.", URL))
    return items
