"""Reads the text of an Annual Information Statement (AIS) or Form 26AS PDF by fixed rules (ALFRED 3.0: L3-ITR).

Built against synthetic files only; no real AIS or 26AS was tried. So nothing is taken on trust: an entry counts as read only when
its own detail rows add up to the total printed for it, and every entry that could not be read is counted and said.
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from .chat_reminders import ReminderError

MAX_ENTRIES, MAX_SALES = 200, 1000
_AMOUNT = r"-?\d[\d,]*(?:\.\d{1,2})?"
_TAN = r"[A-Z]{4}\d{5}[A-Z]"
CODE = r"(?:TDS|TCS|SFT|EXC)-[^\s()]+(?:\(\w+\))?"
AIS_ENTRY = re.compile(rf"^\s*\d{{1,3}}\s+(?P<code>{CODE})\s+(?P<rest>\S.*)$")
AIS_TOTAL = re.compile(rf"\s(?P<count>\d{{1,5}})\s+(?P<amount>{_AMOUNT})\s*$")
AIS_ROW = re.compile(r"^\s*\d{1,4}\s+(?P<rest>.*?(?P<day>\d{2}/\d{2}/\d{4})\s+(?P<tail>.*\S))\s+(?P<status>Active|Inactive)\s*$", re.I)
TOTALS_26 = re.compile(rf"^\s*\d{{1,4}}\s+(?P<name>\S.*?)\s+(?P<tan>{_TAN})\s+(?P<paid>{_AMOUNT})\s+(?P<tax>{_AMOUNT})\s+(?P<kept>{_AMOUNT})\s*$")
ROW_26 = re.compile(rf"^\s*\d{{1,4}}\s+(?P<section>\d{{3}}\S*)\s+(?P<day>\d{{2}}-[A-Za-z]{{3}}-\d{{4}})\s+(?P<status>[A-Z])\s+\d{{2}}-[A-Za-z]{{3}}-\d{{4}}\s+(?:\S*\s+)??(?P<paid>{_AMOUNT})\s+(?P<tax>{_AMOUNT})\s+(?P<kept>{_AMOUNT})\s*$")
PART_26 = re.compile(r"^\s*PART[\s-]*(?P<part>[IVX]+|[A-H]\d?)\b", re.I)
READ_PARTS = {"I": "tds", "II": "tds", "VI": "tcs", "A": "tds", "A1": "tds", "B": "tcs"}  # the other parts hold no tax credit of a salaried person
SECTION_KINDS = {"192": "salary", "193": "interest", "194A": "interest", "194": "dividend", "194K": "dividend"}
KIND_WORDS = (("other", r"\bpurchase"), ("sale", r"\bsale\b"), ("salary", r"\bsalary\b"), ("interest", r"\binterest\b"), ("dividend", r"\bdividend\b|units\s+of\s+(?:a\s+)?mutual\s+fund"))


def _money(text):
    return Decimal(text.replace(",", ""))


def _year(text):
    """The financial year the statement prints. With both years printed, in either order, the earlier one is the financial year."""
    label = re.search(r"\b(Financial|Tax|Assessment)\s+Year\b", text, re.I)
    years = [int(first) for first, second in re.findall(r"\b(20\d\d)\s*-\s*(?:20)?(\d\d)\b", text[label.end():label.end() + 160])[:2] if (int(first) + 1) % 100 == int(second)] if label else []
    if not years:
        raise ReminderError("ALFRED could not read which year this statement is for, so it kept nothing.")
    if len(years) == 2 and abs(years[0] - years[1]) != 1:
        raise ReminderError("The years printed on this statement do not fit together, so ALFRED kept nothing.")
    year = min(years) if len(years) == 2 else years[0] - (label[1].lower() == "assessment")
    return f"{year}-{(year + 1) % 100:02d}"


def _cells(line):
    return [(match.start(), match[0]) for match in re.finditer(r"\S+(?: \S+)*", line)]


def _what_and_source(head, code):
    """The description and the source of an entry. Long ones wrap under their own column, so the gaps between columns decide."""
    first = _cells(head[0])
    at = next((number for number, (_, text) in enumerate(first) if text.endswith(code)), None)
    if at is not None and len(first) == at + 5:
        columns = [[cell] for cell in first[at + 1:at + 3]]
        for line in head[1:]:
            for start, text in _cells(line):
                min(columns, key=lambda column: abs(column[0][0] - start)).append((start, text))
        return [" ".join(text for _, text in column) for column in columns]
    words = " ".join(" ".join(head).split())
    found = re.search(r"(?P<what>\S.*?\((?:Section|SFT)[^)]*\))\s+(?P<source>.+)$", words.split(code, 1)[-1], re.I)
    return (found["what"], found["source"]) if found else (words, words)


def _ais(lines):
    blocks, entries, room = [], [], MAX_SALES
    for line in lines:
        if match := AIS_ENTRY.match(line):
            blocks.append((match["code"], [line], []))
        elif blocks:
            blocks[-1][2 if blocks[-1][2] or re.match(r"\s*SR\.?\s*NO", line, re.I) else 1].append(line)
    for code, head, detail in blocks[:MAX_ENTRIES]:
        head = [line for line in head if line.strip()][:4]
        if not (found := AIS_TOTAL.search(head[0])):
            continue
        what, source = _what_and_source(head, code)
        kind = next((kind for kind, pattern in KIND_WORDS if re.search(pattern, what, re.I)), "other") if "Ann" not in code else "other"  # annexure II repeats the salary
        if kind == "sale" and not code.startswith("SFT"):
            kind = "other"  # tax deducted on a sale of land or a vehicle is no sale of shares, and its rows hold no name or cost
        tan, tds, heading = re.search(_TAN, source), code.startswith(("TDS", "TCS")), " ".join(" ".join(detail[:4]).split()).upper()
        rows, tax = [], Decimal("0")
        for line in detail:
            if not (row := AIS_ROW.match(line)) or row["status"].lower() != "active":
                continue
            numbers = [_money(value) for value in re.findall(r"(?<!\S)-?\d[\d,]*(?:\.\d+)?(?!\S)", row["tail"])]
            at = -3 if tds else -4 if kind == "sale" and "COST OF ACQUISITION" in heading else -1
            if len(numbers) < -at:
                continue
            item = {"on": datetime.strptime(row["day"], "%d/%m/%Y").date().isoformat(), "amount": str(numbers[at])}
            if tds:
                tax += numbers[-2]
            elif kind == "sale":
                item |= {"name": re.split(r"\s{2,}", row["tail"])[0][:80], "cost": str(numbers[-3]) if at == -4 and numbers[-3] else "", "equity": "listed equity" in " ".join(line.split()).lower()}
            rows.append(item)
        amount = _money(found["amount"])
        sure = len(rows) == int(found["count"]) and abs(sum((Decimal(row["amount"]) for row in rows), Decimal("0")) - amount) <= 1  # AIS prints whole rupees
        if kind == "sale" and (room := room - len(rows)) < 0:
            sure = False  # more sales than ALFRED keeps
        entries.append({"kind": kind, "from": "tcs" if code.startswith("TCS") else "tds" if tds else "sft", "code": code, "what": what[:120], "source": re.sub(r"\s*\([^()]*\)\s*$", "", source)[:120],
                        "tan": tan[0] if tan else "", "amount": str(amount), "tax": str(tax) if tds and sure else "", "sure": sure, "rows": rows if kind == "sale" and sure else []})
    printed = len(re.findall(rf"(?<![\w(]){CODE}", "\n".join(lines)))
    return entries, max(printed, len(blocks)) - len(entries)


def _form26as(lines):
    entries, part, unread, current = [], "", 0, None

    def close():
        if not current:
            return
        name, tan, printed, rows = current
        totals = [sum((row[1][n] for row in rows), Decimal("0")) for n in range(3)]
        sure = bool(rows) and totals == printed
        sections = {}
        for section, values, final in rows if sure else [("", printed, True)]:
            paid, tax, _, waiting = sections.get(section, (Decimal("0"), Decimal("0"), Decimal("0"), 0))
            sections[section] = (paid + values[0], tax + values[1], values[2], waiting + (not final))
        for section, (paid, tax, _, waiting) in sections.items():
            entries.append({"kind": SECTION_KINDS.get(section, "other"), "from": READ_PARTS[part], "code": section, "what": f"Section {section}" if section else "Section not read", "source": name[:120],
                            "tan": tan, "amount": str(paid), "tax": str(tax), "sure": sure, "waiting": waiting, "rows": []})

    for line in lines:
        if match := PART_26.match(line):
            close()
            current, part = None, match["part"].upper()
        elif part in READ_PARTS and (match := TOTALS_26.match(line)):
            close()
            current = (match["name"], match["tan"], [_money(match[key]) for key in ("paid", "tax", "kept")], [])
        elif current and (match := ROW_26.match(line)):
            current[3].append((match["section"], [_money(match[key]) for key in ("paid", "tax", "kept")], match["status"] == "F"))
        elif re.match(rf"\s*\d{{1,4}}\s.*\s{_AMOUNT}\s*$", line) and (part not in READ_PARTS or re.search(_TAN, line)):
            unread += 1
    close()
    return entries[:MAX_ENTRIES], unread + max(0, len(entries) - MAX_ENTRIES)


def read(text):
    """{"form", "year", "person", "entries", "unread"}, or a plain refusal when the layout is not one ALFRED knows."""
    lines, flat = text.splitlines(), " ".join(text.split())
    if re.search(r"Annual Information Statement", flat, re.I) and re.search(r"INFORMATION CODE", flat, re.I):
        form, (entries, unread) = "ais", _ais(lines)
    elif re.search(r"Form\s*(?:No\.?\s*)?26\s*AS|Annual Tax Statement", flat, re.I) and re.search(r"TAN of (?:Deductor|Collector)", flat, re.I):
        form, (entries, unread) = "26as", _form26as(lines)
    else:
        raise ReminderError("ALFRED does not recognise the layout of this file as an AIS or a Form 26AS. Nothing was read or kept.")
    if not entries:
        raise ReminderError("ALFRED found the heading but could not read any entry in this file. Nothing was kept, so do not count it as checked.")
    person = re.search(r"\b[A-Z]{3}P[A-Z]\d{4}[A-Z]\b", flat)
    return {"form": form, "year": _year(flat), "person": person[0][-4:] if person else "", "entries": entries, "unread": unread}
