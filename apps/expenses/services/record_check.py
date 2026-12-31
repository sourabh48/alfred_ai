"""Record check: read a stored statement again with today's reader and show what the saved records say differently.

Reading changes nothing. A correction is made only for the parts the owner ticks, and the values it replaces are kept
with the upload. Records the statement does not have are shown and never removed.
"""
from collections import Counter, defaultdict
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
import json

from django.db import transaction
from django.utils import timezone

from ..models import Expense, StatementUpload
from ..money import expense_money
from ..serializers import ExpenseSerializer
from .statement_import import classify_transaction_text, parse_bank_statement, returned_payments
from .statement_lifecycle import _import_statement_transactions

DAYS = 3  # an older reader could take the value date; the running balance still says which row it is


class RecordCheckError(ValueError):
    pass


def _adds_up(rows):
    """Every printed balance follows from the one before it, so amounts, directions and order were read correctly."""
    if any(row.closing_balance is None for row in rows):
        return False
    return all(expense_money(before.closing_balance) + (1 if row.direction == "credit" else -1) * expense_money(row.amount)
               == expense_money(row.closing_balance) for before, row in zip(rows, rows[1:]))


def _pair(records, rows):
    """(record, statement row) pairs, surest rule first; each record and each row is used once."""
    records, rows, pairs = list(records), list(rows), []
    value = lambda item: expense_money(item.amount)
    balance = lambda item: None if item.closing_balance is None else expense_money(item.closing_balance)
    rules = (
        lambda item: (item.transaction_date, value(item), item.direction, balance(item)),
        lambda item: (item.transaction_date, value(item), item.direction, item.external_reference) if item.external_reference else None,
        lambda item: (value(item), balance(item)) if balance(item) is not None else None,
    )
    for number, rule in enumerate(rules):
        waiting = defaultdict(list)
        for record in records:
            waiting[rule(record)].append(record)
        waiting.pop(None, None)
        left = []
        for row in rows:
            near = [record for record in waiting.get(rule(row), ()) if number < 2 or abs((record.transaction_date - row.transaction_date).days) <= DAYS]
            if near:
                record = min(near, key=lambda item: abs((item.transaction_date - row.transaction_date).days))
                waiting[rule(row)].remove(record)
                records.remove(record)
                pairs.append((record, row))
            else:
                left.append(row)
        rows = left
    return pairs, records, rows


def _read(upload):
    if not upload.bank_account_id:
        raise RecordCheckError("Nothing was imported from this statement yet.")
    if not upload.original_file or not upload.original_file.storage.exists(upload.original_file.name):
        raise RecordCheckError("The original file is no longer stored, so there is nothing to check against.")
    with upload.original_file.open("rb") as source:
        parsed = parse_bank_statement(source, user=upload.user, enable_isolated_ocr=False)
    if parsed.statement_kind not in ("bank_statement", "credit_card_statement"):
        raise RecordCheckError("Only a bank or card statement can be checked.")
    if not parsed.transactions or parsed.preview_only:
        raise RecordCheckError("ALFRED cannot read this file completely, so it is not used to correct anything.")
    return parsed


def compare(upload, parsed=None):
    """What the stored statement says differently from the saved records."""
    parsed = parsed or _read(upload)
    records = list(Expense.objects.filter(user=upload.user, statement_upload=upload).order_by("transaction_date", "id"))
    if not records:
        raise RecordCheckError("Nothing was imported from this statement yet.")
    pairs, extra, missing = _pair(records, parsed.transactions)
    safe = not parsed.unparsed_rows and _adds_up(parsed.transactions)
    if missing:  # the same entry may have come from another, overlapping statement
        others = Expense.objects.filter(user=upload.user, bank_account=upload.bank_account, source="bank_statement",
            transaction_date__range=(min(row.transaction_date for row in missing) - timedelta(days=DAYS), max(row.transaction_date for row in missing) + timedelta(days=DAYS))).exclude(statement_upload=upload)
        missing = _pair(others, missing)[2]
    returned = {id(parsed.transactions[position]) for position in returned_payments(parsed.transactions)}
    fixes, texts, groups = [], [], {}
    for record, row in pairs:
        fields = {name: getattr(row, name) for name in ("transaction_date", "direction", "closing_balance") if getattr(record, name) != getattr(row, name)}
        if id(row) in returned and record.category != "transfer":
            fields.update(category="transfer", classification="other")
        if fields and safe:
            if "direction" in fields and "category" not in fields:
                fields.update(category=row.category, classification=row.classification)
            fixes.append((record, row, fields))
        if record.raw_description != row.raw_description and row.raw_description in _joined(record.raw_description, row.raw_description):
            texts.append((record, row, {"raw_description": row.raw_description, "external_reference": row.external_reference}))
        if record.category != row.category and "category" not in fields:
            wrong_text = record.raw_description != row.raw_description and record.category == classify_transaction_text(record.raw_description, record.direction)["category"]
            if wrong_text or row.category not in ("other", "transfer"):
                key = f"{record.merchant or 'No name'}|{record.category}|{row.category}"
                groups.setdefault(key, []).append((record, row, {"category": row.category, "classification": row.classification}))
    labels = dict(Expense.CATEGORY_CHOICES)
    categories = [dict(key=sha256(key.encode()).hexdigest()[:16], merchant=rows[0][0].merchant or "No name", rows=rows,
                       old=labels.get(rows[0][0].category, rows[0][0].category), new=labels.get(rows[0][1].category, rows[0][1].category),
                       total=sum(expense_money(item[0].amount) for item in rows)) for key, rows in sorted(groups.items(), key=lambda pair: -len(pair[1]))]
    kind = parsed.statement_kind if upload.source != parsed.statement_kind else ""  # an older reader took a savings account for an investment one
    result = SimpleNamespace(kind=kind, kind_label=dict(StatementUpload.SOURCE_CHOICES).get(kind, ""), fixes=fixes, missing=missing if safe else [], unsafe=not safe,
                             texts=texts, categories=categories, extra=extra, record_count=len(records), row_count=len(parsed.transactions))
    result.token = _token(result)
    return result


def _joined(stored, clean):
    """The clean text when the stored one is that text with a page's letterhead put inside or after it, else ''."""
    start = 0
    while start < min(len(stored), len(clean)) and stored[start] == clean[start]:
        start += 1
    return clean if start >= 12 and len(stored) > len(clean) and stored.endswith(clean[start:].strip()) else ""


def _token(result):
    change = lambda items: [[record.pk, {name: str(value) for name, value in fields.items()}, {name: str(getattr(record, name)) for name in fields}] for record, _, fields in items]
    return sha256(json.dumps([result.kind, change(result.fixes), change(result.texts), [change(group["rows"]) for group in result.categories],
        [[str(row.transaction_date), str(row.amount), row.direction, str(row.closing_balance)] for row in result.missing]]).encode()).hexdigest()


def apply(upload, *, token, parts, categories):
    """Make the ticked changes, if the records are still what the owner was shown."""
    return _apply(upload, _read(upload), token=token, parts=parts, categories=categories)  # reading a PDF takes seconds, and nothing else could be saved meanwhile


@transaction.atomic
def _apply(upload, parsed, *, token, parts, categories):
    upload = StatementUpload.objects.select_for_update().get(pk=upload.pk, user=upload.user)
    result = compare(upload, parsed)
    if token != result.token:
        raise RecordCheckError("Your records changed since this page was opened. Look at the new list and choose again.")
    chosen = defaultdict(dict)
    records = {}
    for items in ([result.fixes] if "fix" in parts else []) + ([result.texts] if "text" in parts else []) + [group["rows"] for group in result.categories if group["key"] in categories]:
        for record, _, fields in items:
            records[record.pk] = record
            chosen[record.pk].update(fields)
    refile = "kind" in parts and bool(result.kind)
    if not chosen and not refile and not ("add" in parts and result.missing):
        raise RecordCheckError("Tick what you want to change.")
    before = []
    for pk, fields in chosen.items():
        record = records[pk]
        before.append({"id": pk, **{name: None if getattr(record, name) is None else str(getattr(record, name)) for name in fields}})
        serializer = ExpenseSerializer(record, data=fields, partial=True, context={"request": SimpleNamespace(user=upload.user)})
        serializer.is_valid(raise_exception=True)
        serializer.save()
    added = 0
    if "add" in parts and result.missing:
        rows = SimpleNamespace(transactions=result.missing)
        added = len(_import_statement_transactions(user=upload.user, upload=upload, bank_account=upload.bank_account, parsed=rows)[0])
        upload.imported_count = Expense.objects.filter(statement_upload=upload).count()
    payload = dict(upload.extracted_payload or {})
    payload["record_checks"] = [*(payload.get("record_checks") or []), {"at": timezone.now().isoformat(), "added": added, "before": before,
                                 **({"source_before": upload.source} if refile else {})}]
    if refile:
        upload.source = result.kind
    upload.extracted_payload = payload
    upload.save(update_fields=["imported_count", "extracted_payload", "source"])
    return {"changed": len(chosen), "added": added}
