from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import logging

from django.db import transaction
from django.db.utils import OperationalError
from django.utils import timezone

from alfred_ai.services import record_parser_learning
from apps.loans.services import loan_foreclosure_service, loan_intelligence_service
from apps.reports.models import SystemTicket
from apps.reports.services import operational_logging_service, reporting_service

from ..models import BankAccount, Expense, StatementTransactionEvidence, StatementUpload
from ..money import expense_money, identity_values
from .statement_import import clean_statement_file_name, clean_statement_text, StatementParseResult, parse_bank_statement, returned_payments, summarize_transactions
from alfred_ai.services.upload_limits import BACKGROUND_PARSER_SECONDS, parser_budget
from .transaction_intelligence import (
    build_user_merchant_profiles,
    _normalize_account_number,
    duplicate_finder,
    enrich_imported_expense,
    newer_balance_recorded,
    remember_transaction_profile,
    resolve_bank_account,
    sync_account_balance,
)


STATEMENT_ACCOUNT_TYPE_MAP = {
    "bank_statement": "savings",
    "credit_card_statement": "credit",
    "loan_statement": "other",
    "investment_statement": "investment",
    "other_statement": "other",
}

STATEMENT_RETRY_MEDIUM_THRESHOLD = 3
STATEMENT_RETRY_HIGH_THRESHOLD = 6

logger = logging.getLogger(__name__)


@dataclass
class StatementLifecycleResult:
    upload: StatementUpload
    bank_account: object | None
    imported_transactions: list
    created_expenses: list[Expense]
    skipped_count: int
    loan_detection: dict
    new_import_count: int
    total_imported_count: int

    @property
    def summary(self) -> dict:
        return summarize_transactions(self.imported_transactions)


def apply_parsed_statement_upload(*, user, parsed: StatementParseResult, statement_kind: str, statement_file=None, existing_upload: StatementUpload | None = None) -> StatementLifecycleResult:
    from .statement_review import stage_statement
    return stage_statement(user=user, parsed=parsed, statement_kind=statement_kind,
                           statement_file=statement_file, existing_upload=existing_upload)


def _post_reviewed_statement_upload(*, user, parsed: StatementParseResult, statement_kind: str, existing_upload: StatementUpload, analysed: dict | None = None) -> StatementLifecycleResult:
    _validate_transaction_money(parsed)
    # Retries re-apply saved corrections, so check here rather than only at parsing.
    parsed.bank_name = clean_statement_text(parsed.bank_name)
    parsed.account_holder = clean_statement_text(parsed.account_holder)
    parsed.account_number = clean_statement_text(parsed.account_number)
    latest_closing = parsed.transactions[-1].closing_balance if parsed.transactions else None
    if statement_kind == "loan_statement":
        latest_closing = None  # the amount owed, not cash: the loan itself records it
    with transaction.atomic():
        known = BankAccount.objects.filter(user=user, account_number=_normalize_account_number(parsed.account_number)).first()
        if parsed.transactions and newer_balance_recorded(known, parsed.transactions[-1].transaction_date):
            latest_closing = None
        bank_account = resolve_bank_account(
            user=user,
            bank_name=parsed.bank_name,
            account_holder=parsed.account_holder,
            account_number=parsed.account_number,
            account_type=STATEMENT_ACCOUNT_TYPE_MAP.get(statement_kind, "other"),
            current_balance=latest_closing,
        )
        upload = _save_upload_metadata(
            user=user,
            statement_file=None,
            parsed=parsed,
            statement_kind=statement_kind,
            bank_account=bank_account,
            existing_upload=existing_upload,
        )
        imported_transactions, skipped_count = _import_statement_transactions(
            user=user,
            upload=upload,
            bank_account=bank_account,
            parsed=parsed,
            analysed=analysed,
        )
        sync_account_balance(bank_account, latest_closing)
        _record_card_dues(user, bank_account, (parsed.loan_hints or {}).get("card_statement"))
        upload.imported_count = Expense.objects.filter(statement_upload=upload).count()
        upload.save(update_fields=["imported_count"])
        # Keep the reviewed upload and receipt even when every row is a duplicate.
    created_expenses = list(Expense.objects.filter(statement_upload=upload).order_by("transaction_date", "id"))
    loan_detection = {
        "detected_loans": 0,
        "updated_loans": 0,
        "new_payments": 0,
        "review_payments": 0,
    }
    foreclosure_resolutions: list = []

    if created_expenses and not (upload.extracted_payload or {}).get("import_review"):
        # Statement confirmation does not approve separate loan postings or closures.
        try:
            loan_detection = loan_intelligence_service.detect_loan_payments(user, expenses=created_expenses)
        except OperationalError:
            logger.warning("Loan detection skipped after statement import because the database was locked.", exc_info=True)
        try:
            foreclosure_resolutions = loan_foreclosure_service.reconcile_pending_foreclosures(user=user, expenses=created_expenses)
        except OperationalError:
            logger.warning("Foreclosure reconciliation skipped after statement import because the database was locked.", exc_info=True)

    if foreclosure_resolutions:
        operational_logging_service.log(
            user=user,
            module="loans",
            category="document",
            scope="loan_closure_document",
            event_type="foreclosure_reconciled_from_statement",
            severity="info",
            document_id=foreclosure_resolutions[0].closure_document_id,
            file_name=foreclosure_resolutions[0].closure_document.file_name,
            message=f"{len(foreclosure_resolutions)} pending foreclosure document(s) were reconciled after statement import.",
            payload={
                "resolved_snapshot_ids": [item.id for item in foreclosure_resolutions],
                "loan_ids": [item.loan_id for item in foreclosure_resolutions],
            },
        )
    if not created_expenses or upload.parser_status != "parsed":
        operational_logging_service.log(
            user=user,
            module="expenses",
            category="document",
            scope="statement_document",
            event_type="metadata_only_import" if not created_expenses else "review_import",
            severity="warning" if not created_expenses else "info",
            document_id=upload.id,
            file_name=upload.file_name,
            message=(
                "Statement upload saved without imported transactions. Metadata was retained for review."
                if not created_expenses
                else "Statement upload completed with parser review flags still attached."
            ),
            payload={
                "parser_status": upload.parser_status,
                "parse_confidence": upload.parse_confidence,
                "bank_name": upload.bank_name,
                "account_number": upload.account_number,
                "parser_notes": parsed.parser_notes,
                "imported_count": len(created_expenses),
            },
        )

    return StatementLifecycleResult(
        upload=upload,
        bank_account=bank_account,
        imported_transactions=imported_transactions,
        created_expenses=created_expenses,
        skipped_count=skipped_count,
        loan_detection=loan_detection,
        new_import_count=len(imported_transactions),
        total_imported_count=len(created_expenses),
    )


def _record_card_dues(user, card, printed) -> None:
    """The reviewed card statement's own due date and totals, so ALFRED can remind the owner; one already recorded stays as it is."""
    from apps.loans.models import CreditCardStatement
    if not printed or card is None or card.account_type != "credit":
        return
    CreditCardStatement.objects.get_or_create(card=card, statement_date=printed["statement_date"], defaults={
        "user": user, **{field: printed[field] for field in ("due_date", "statement_balance", "minimum_due", "apr")}})


def queue_statement_retry(upload: StatementUpload, *, reason: str = "") -> StatementUpload:
    from .statement_review import StatementReviewConflict
    payload = dict(upload.extracted_payload or {})
    review = payload.get('import_review', {})
    if review.get('state') == 'pending' and review.get('revision', 0):
        raise StatementReviewConflict('The edited preview is preserved. Finish reviewing it before retrying.')
    retry_state = dict(payload.get("background_retry") or {})
    ocr_progress = dict(payload.get("ocr_progress") or {})
    retry_state.update(
        {
            "state": "queued",
            "queued_at": timezone.now().isoformat(),
            "retry_count": int(retry_state.get("retry_count") or 0),
            "reason": reason or retry_state.get("reason", ""),
            "processed_pages": int(ocr_progress.get("processed_pages") or 0),
            "total_pages": int(ocr_progress.get("total_pages") or 0),
        }
    )
    payload["background_retry"] = retry_state
    if not StatementUpload.objects.filter(pk=upload.pk, user=upload.user, extracted_payload=upload.extracted_payload).update(extracted_payload=payload):
        raise StatementReviewConflict('The preview changed before queueing its retry.')
    upload.extracted_payload = payload
    return upload


@parser_budget(seconds=BACKGROUND_PARSER_SECONDS)
def retry_statement_upload(upload: StatementUpload, *, ocr_page_limit: int = 8) -> StatementLifecycleResult | None:
    from .statement_review import StatementReviewConflict
    if not upload.original_file:
        return None

    payload = dict(upload.extracted_payload or {})
    review = payload.get('import_review', {})
    if review.get('state') == 'pending' and review.get('revision', 0):
        raise StatementReviewConflict('The edited preview is preserved. Finish reviewing it before retrying.')
    retry_state = dict(payload.get("background_retry") or {})
    retry_state["state"] = "running"
    retry_state["last_attempt_at"] = timezone.now().isoformat()
    retry_state["retry_count"] = int(retry_state.get("retry_count") or 0) + 1
    payload["background_retry"] = retry_state
    if not StatementUpload.objects.filter(pk=upload.pk, user=upload.user, extracted_payload=upload.extracted_payload).update(extracted_payload=payload):
        raise StatementReviewConflict('The preview changed before retrying.')
    upload.extracted_payload = payload

    upload.original_file.open("rb")
    try:
        parsed = parse_bank_statement(
            upload.original_file,
            user=upload.user,
            ocr_page_limit=ocr_page_limit,
            preview_page_limit=min(2, ocr_page_limit),
            enable_isolated_ocr=True,
        )
    finally:
        upload.original_file.close()

    _apply_saved_corrections(parsed, upload.extracted_payload or {})
    result = apply_parsed_statement_upload(
        user=upload.user,
        parsed=parsed,
        # A file that was still unread got "other_statement"; the text that is now read says what it is.
        statement_kind=(parsed.statement_kind if upload.source == "other_statement" else upload.source) or "bank_statement",
        existing_upload=upload,
    )

    refreshed_payload = dict(result.upload.extracted_payload or {})
    refreshed_retry_state = dict(refreshed_payload.get("background_retry") or {})
    refreshed_retry_state["retry_count"] = retry_state["retry_count"]
    refreshed_retry_state["last_attempt_at"] = retry_state["last_attempt_at"]
    refreshed_retry_state["ocr_page_limit"] = ocr_page_limit
    if parsed.preview_only:
        refreshed_retry_state["state"] = "queued"
        refreshed_retry_state["resolution"] = "partial_ocr_import" if result.new_import_count else "metadata_improved"
        refreshed_retry_state["processed_pages"] = int(parsed.processed_page_count or 0)
        refreshed_retry_state["total_pages"] = int(parsed.total_page_count or 0)
    elif result.new_import_count or result.upload.parser_status == "parsed":
        refreshed_retry_state["state"] = "resolved"
        refreshed_retry_state["resolution"] = "transactions_imported" if result.new_import_count else "metadata_improved"
    elif retry_state["retry_count"] >= 6:
        refreshed_retry_state["state"] = "exhausted"
    else:
        refreshed_retry_state["state"] = "queued"
    refreshed_payload["background_retry"] = refreshed_retry_state
    if not StatementUpload.objects.filter(pk=result.upload.pk, extracted_payload=result.upload.extracted_payload).update(extracted_payload=refreshed_payload):
        raise StatementReviewConflict('The preview changed after parsing.')
    result.upload.extracted_payload = refreshed_payload
    record_parser_learning(
        user=upload.user,
        scope="statement_document",
        filename=result.upload.file_name,
        detected_type=result.upload.source or parsed.statement_kind or "bank_statement",
        text=parsed.source_text,
        field_names=[key for key, value in refreshed_payload.items() if value not in ("", None, 0, [], {})],
        parser_status=result.upload.parser_status,
        confidence=result.upload.parse_confidence,
        from_retry=True,
        accepted_fields=list((refreshed_payload.get("accepted_corrections") or {}).keys()),
        resolution=refreshed_retry_state.get("resolution", ""),
    )
    if not parsed.transactions and int(result.upload.imported_count or 0) == 0:
        _create_statement_retry_ticket_if_needed(
            upload=result.upload,
            retry_state=refreshed_retry_state,
            ocr_page_limit=ocr_page_limit,
        )
    return result


@transaction.atomic
def delete_statement_upload(upload: StatementUpload) -> None:
    bank_account = BankAccount.objects.filter(pk=upload.bank_account_id).first()
    _hand_over_shared_rows(upload)
    newest = lambda: Expense.objects.filter(bank_account=bank_account, closing_balance__isnull=False).order_by("-transaction_date", "-id").first()
    last = newest() if bank_account else None
    # Only the balance this statement set goes with it. One typed by hand, or set by a later statement, stays.
    set_balance = last is not None and last.statement_upload_id == upload.pk and last.closing_balance == bank_account.current_balance
    Expense.objects.filter(statement_upload=upload).delete()
    upload.delete()
    if not set_balance:
        return
    last = newest()
    if last is not None:
        sync_account_balance(bank_account, last.closing_balance)
    else:
        bank_account.current_balance = None
        bank_account.last_synced_at = timezone.now()
        bank_account.save(update_fields=["current_balance", "last_synced_at"])


def _hand_over_shared_rows(upload: StatementUpload) -> None:
    """A statement that overlaps this one skipped the days it shares with it. Those rows stay, now under that statement."""
    from .record_check import _pair
    from .statement_review import _parsed
    rows = list(Expense.objects.filter(statement_upload=upload).order_by("transaction_date", "id"))
    for other in StatementUpload.objects.filter(user=upload.user, bank_account_id=upload.bank_account_id, bank_account__isnull=False).exclude(pk=upload.pk).order_by("pk"):
        review = (other.extracted_payload or {}).get("import_review") or {}
        if not rows or review.get("state") != "confirmed":
            continue
        skipped = _pair(Expense.objects.filter(statement_upload=other), _parsed(review["candidate"]).transactions)[2]
        pairs, rows, _ = _pair(rows, skipped)
        shared = [record.pk for record, _ in pairs]
        if shared:
            Expense.objects.filter(pk__in=shared).update(statement_upload=other)
            StatementTransactionEvidence.objects.filter(expense_id__in=shared).update(statement_upload=other)
            other.imported_count = Expense.objects.filter(statement_upload=other).count()
            other.save(update_fields=["imported_count"])


def _statement_retry_severity(retry_count: int) -> str:
    if retry_count >= STATEMENT_RETRY_HIGH_THRESHOLD:
        return "high"
    if retry_count >= STATEMENT_RETRY_MEDIUM_THRESHOLD:
        return "medium"
    return "low"


def _create_statement_retry_ticket_if_needed(*, upload: StatementUpload, retry_state: dict, ocr_page_limit: int) -> None:
    retry_count = int(retry_state.get("retry_count") or 0)
    title = f"statement_document retry {retry_count} still needs review"
    if SystemTicket.objects.filter(user=upload.user, module="expenses", title=title).exists():
        return

    severity = _statement_retry_severity(retry_count)
    ticket = reporting_service.create_system_ticket(
        user=upload.user,
        module="expenses",
        title=title,
        summary=(
            f"Statement retry {retry_count} still did not populate structured transactions for {upload.file_name}. "
            f"Parser status is {upload.parser_status} at {round(float(upload.parse_confidence or 0) * 100)}% confidence."
        ),
        context_payload={
            "severity": severity,
            "requires_developer": severity == "high",
            "retry_sub_ticket": True,
            "retry_count": retry_count,
            "document_scope": "statement_document",
            "document_id": upload.id,
            "file_name": upload.file_name,
            "parser_status": upload.parser_status,
            "parse_confidence": round(float(upload.parse_confidence or 0), 4),
            "ocr_page_limit": ocr_page_limit,
            "background_retry": retry_state,
            "bank_name": upload.bank_name,
            "account_number": upload.account_number,
            "imported_count": int(upload.imported_count or 0),
            "unresolved_reason": "no_transactions_imported_after_retry",
        },
    )
    operational_logging_service.log(
        user=upload.user,
        module="expenses",
        category="document",
        scope="statement_document",
        event_type="retry_ticket_created",
        severity="error" if severity == "high" else "warning",
        document_id=upload.id,
        file_name=upload.file_name,
        message=f"Created retry ticket {ticket.id} after statement retry {retry_count} stayed unresolved.",
        payload={
            "ticket_id": ticket.id,
            "ticket_status": ticket.status,
            "ticket_severity": ticket.severity,
            "handled_by": ticket.handled_by,
            "retry_count": retry_count,
            "ocr_page_limit": ocr_page_limit,
        },
    )


def _save_upload_metadata(*, user, statement_file, parsed: StatementParseResult, statement_kind: str, bank_account, existing_upload: StatementUpload | None) -> StatementUpload:
    payload = _statement_payload(parsed, statement_kind, existing_upload.extracted_payload if existing_upload else None)
    if existing_upload is not None:
        upload = existing_upload
        upload.bank_account = bank_account
        upload.source = statement_kind
        upload.bank_name = parsed.bank_name
        upload.account_holder = parsed.account_holder
        upload.account_number = parsed.account_number
        upload.institution_name = parsed.bank_name
        upload.statement_start = parsed.statement_start
        upload.statement_end = parsed.statement_end
        upload.parser_status = parsed.parser_status
        upload.parse_confidence = parsed.confidence
        upload.extracted_payload = payload
        upload.save(
            update_fields=[
                "bank_account",
                "source",
                "bank_name",
                "account_holder",
                "account_number",
                "institution_name",
                "statement_start",
                "statement_end",
                "parser_status",
                "parse_confidence",
                "extracted_payload",
            ]
        )
        return upload

    return StatementUpload.objects.create(
        user=user,
        bank_account=bank_account,
        source=statement_kind,
        original_file=statement_file,
        file_name=clean_statement_file_name(getattr(statement_file, "name", "statement.pdf")),
        bank_name=parsed.bank_name,
        account_holder=parsed.account_holder,
        account_number=parsed.account_number,
        institution_name=parsed.bank_name,
        statement_start=parsed.statement_start,
        statement_end=parsed.statement_end,
        parser_status=parsed.parser_status,
        parse_confidence=parsed.confidence,
        extracted_payload=payload,
    )


def _statement_payload(parsed: StatementParseResult, statement_kind: str, existing_payload=None) -> dict:
    payload = dict(existing_payload or {})
    payload.update(
        {
            "statement_kind": statement_kind,
            "loan_hints": parsed.loan_hints,
            "parser_notes": parsed.parser_notes,
            "raw_text_excerpt": _compact_statement_excerpt(parsed),
            "preview_only": bool(parsed.preview_only),
            "preview_transaction_count": int(parsed.preview_transaction_count or 0),
            "ocr_progress": {
                "processed_pages": int(parsed.processed_page_count or 0),
                "total_pages": int(parsed.total_page_count or 0),
                "is_partial": bool(parsed.preview_only),
            },
        }
    )
    return payload


def _compact_statement_excerpt(parsed: StatementParseResult) -> str:
    source_text = str(parsed.source_text or "").strip()
    if not source_text:
        return ""

    preserve_transaction_rows = bool(parsed.transactions or parsed.preview_transaction_count)
    line_limit = 22 if preserve_transaction_rows else 12
    char_limit = 1200 if preserve_transaction_rows else 640
    interesting_tokens = (
        "STATEMENT FROM",
        "STATEMENT OF ACCOUNT",
        "ACCOUNT NO",
        "ACCOUNT NUMBER",
        "ACCOUNT HOLDER",
        "CUST ID",
        "VALUE DT",
        "CLOSING BALANCE",
        "DATE NARRATION",
        "HDFC",
        "ICICI",
        "AXIS",
        "SBI",
    )

    compact_lines: list[str] = []
    seen: set[str] = set()
    for raw_line in source_text.splitlines():
        line = " ".join(str(raw_line or "").split())
        if len(line) < 3:
            continue
        if line in seen:
            continue
        if not preserve_transaction_rows and not any(token in line.upper() for token in interesting_tokens):
            continue
        seen.add(line)
        compact_lines.append(line[:220])
        if len(compact_lines) >= line_limit:
            break

    excerpt = "\n".join(compact_lines).strip()
    return excerpt[:char_limit]


def _validate_transaction_money(parsed):
    for item in parsed.transactions:
        if item.amount is None:
            raise ValueError("Statement transaction amount is required.")
        expense_money(item.amount)
        if item.closing_balance is not None:
            expense_money(item.closing_balance)


def _new_rows(user, bank_account, items) -> list[tuple]:
    """(place in the file, row, fingerprint) of each row that is not recorded yet."""
    transaction_dates = {item.transaction_date for item in items}
    existing_expenses = Expense.objects.filter(
        user=user,
        bank_account_id=bank_account.pk if bank_account else None,
        source="bank_statement",
        transaction_date__in=transaction_dates,
    ).values(
        "transaction_fingerprint",
        "transaction_date",
        "amount",
        "direction",
        "external_reference",
        "raw_description",
        "transaction_identity",
        "closing_balance",
    )
    find_duplicate = duplicate_finder(existing_expenses, bank_account, items)
    found = [(position, item, *find_duplicate(item)) for position, item in enumerate(items)]
    return [(position, item, fingerprint) for position, item, fingerprint, duplicate in found if not duplicate]


def analyse_new_rows(*, user, bank_account, parsed: StatementParseResult) -> dict[int, dict]:
    """What each new row is filed as, by its place in the file. It reads many records per row, so it runs before the write lock."""
    merchant_profiles = build_user_merchant_profiles(user=user)
    returned = returned_payments(parsed.transactions)
    analysed = {}
    for position, item, _ in _new_rows(user, bank_account, parsed.transactions):
        analysed[position] = enriched = enrich_imported_expense(
            user=user,
            amount=item.amount,
            classification=item.classification,
            category=item.category,
            payment_mode=item.payment_mode,
            merchant=item.merchant,
            description=item.description,
            raw_description=item.raw_description,
            direction=item.direction,
            transaction_date=item.transaction_date,
            external_reference=item.external_reference,
            counterparty=item.counterparty,
            company_name=item.company_name,
            merchant_profiles=merchant_profiles,
        )
        if position in returned:
            enriched.update(category="transfer", classification="other")  # the money came back: neither spending nor income
        else:
            remember_transaction_profile(
                merchant_profiles=merchant_profiles,
                details=enriched,
                direction=enriched["direction"],
            )
    return analysed


@transaction.atomic
def _import_statement_transactions(*, user, upload: StatementUpload, bank_account, parsed: StatementParseResult, analysed: dict | None = None) -> tuple[list, int]:
    _validate_transaction_money(parsed)
    if not parsed.transactions:
        return [], 0

    new_rows = _new_rows(user, bank_account, parsed.transactions)
    if analysed is None:
        analysed = analyse_new_rows(user=user, bank_account=bank_account, parsed=parsed)
    elif {position for position, _, _ in new_rows} != set(analysed):
        from .statement_review import StatementReviewConflict
        raise StatementReviewConflict("The records changed while the statement was being read. Review the current preview before confirming.")
    to_create: list[Expense] = []
    for position, item, fingerprint in new_rows:
        enriched = analysed[position]
        to_create.append(
            Expense(
                user=user,
                bank_account=bank_account,
                statement_upload=upload,
                amount=expense_money(item.amount),
                currency=bank_account.currency if bank_account else None,  # bulk_create skips Expense.save
                classification=enriched["classification"],
                category=enriched["category"],
                payment_mode=enriched["payment_mode"],
                merchant=enriched["merchant"],
                description=enriched["description"],
                raw_description=enriched["raw_description"],
                transaction_date=item.transaction_date,
                direction=enriched["direction"],
                source="bank_statement",
                external_reference=enriched["external_reference"],
                transaction_fingerprint=fingerprint,
                transaction_identity=identity_values(item.amount, item.closing_balance),
                closing_balance=None if item.closing_balance is None else expense_money(item.closing_balance),
                counterparty=enriched["counterparty"],
                company_name=enriched["company_name"],
                ai_summary=enriched["ai_summary"],
                is_emotional=enriched["is_emotional"],
                model_confidence=enriched["model_confidence"],
            )
        )

    Expense.objects.bulk_create(to_create)
    from .statement_evidence import capture_import
    capture_import(to_create)
    return [item for _, item, _ in new_rows], len(parsed.transactions) - len(new_rows)


def _apply_saved_corrections(parsed: StatementParseResult, extracted_payload: dict) -> None:
    corrections = dict((extracted_payload or {}).get("accepted_corrections") or {})
    # A correction saved before validation existed must not replace a good parsed value.
    parsed.bank_name = clean_statement_text(corrections.get("bank_name")) or parsed.bank_name
    parsed.account_holder = clean_statement_text(corrections.get("account_holder")) or parsed.account_holder
    parsed.account_number = clean_statement_text(corrections.get("account_number")) or parsed.account_number
    if corrections.get("statement_kind") in dict(StatementUpload.SOURCE_CHOICES):
        parsed.statement_kind = corrections["statement_kind"]
    for field in ('statement_start', 'statement_end'):
        if corrections.get(field):
            try:
                setattr(parsed, field, date.fromisoformat(str(corrections[field])))
            except ValueError:
                pass
    parsed.parser_notes = " ".join(filter(None, [parsed.parser_notes, corrections.get("review_note", "")])).strip()
