from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
from typing import Iterable

from django.db import transaction
from django.utils import timezone

from apps.expenses.models import Expense
from apps.loans.models import Loan, LoanClosureDocument, LoanForeclosureSnapshot, LoanPaymentHistory
from apps.loans.money import loan_money


FULL_MATCH_TOLERANCE_FLOOR = Decimal("600.00")
PARTIAL_MATCH_RATIO = Decimal("0.4")
RECONCILIATION_WINDOW_DAYS = 45
SETTLEMENT_COMPONENT_FIELDS = (
    "principal_paid",
    "interest_paid",
    "charges_paid",
    "penalties_paid",
    "tax_paid",
)
SETTLEMENT_FALLBACK_FIELD = "principal_paid"
CLOSING_WORDS = ("FORECLOSURE", "PRE CLOSURE", "CLOSURE", "NO DUE", "FULL AND FINAL")


class ClosureLinkError(ValueError):
    """A message written here for the person (no document text in it), so the page can show the real reason."""


@dataclass
class LoanLinkResult:
    loan: Loan | None
    confidence: float
    notes: str


@dataclass
class ForeclosureProcessingResult:
    loan: Loan
    closure_document: LoanClosureDocument
    snapshot: LoanForeclosureSnapshot
    confirmed: bool
    message: str


class LoanForeclosureService:
    def process_document(
        self,
        *,
        user,
        selected_loan: Loan,
        closure_file,
        parsed: dict,
        requested_closure_amount: float | None = None,
        requested_closure_date: str | None = None,
    ) -> ForeclosureProcessingResult:
        payload = dict(parsed.get("payload") or {})
        if requested_closure_amount is not None:
            payload["accepted_corrections"] = {
                **dict(payload.get("accepted_corrections") or {}),
                "closure_amount": str(requested_closure_amount),
            }
        if requested_closure_date:
            payload["effective_closure_date"] = requested_closure_date
            payload["closure_date"] = requested_closure_date

        link = self.link_document_to_loan(user=user, payload=payload, preferred_loan=selected_loan)
        if link.loan is None:
            raise ClosureLinkError("ALFRED could not match this letter to the selected loan: it found no account number, lender or "
                                   "amount on it that agrees with the loan. Add the loan's account number on the Loans page, or "
                                   "upload the lender's letter that shows it.")
        if link.loan.id != selected_loan.id:
            raise ClosureLinkError(
                f"The uploaded foreclosure document appears to belong to loan #{link.loan.id}, not the currently selected loan."
            )

        verified, verification_note = self._verify_selected_loan(selected_loan, parsed, link)
        accepted_amount = (payload.get("accepted_corrections") or {}).get("closure_amount")
        closure_amount = loan_money(
            accepted_amount if accepted_amount not in (None, "") else
            payload.get("total_amount_payable") or payload.get("closure_amount") or selected_loan.remaining_balance or 0
        )
        closure_date = _parse_date(payload.get("effective_closure_date") or payload.get("closure_date"))

        with transaction.atomic():
            closure_file.seek(0)
            closure_document = LoanClosureDocument.objects.create(
                loan=selected_loan,
                uploaded_file=closure_file,
                file_name=closure_file.name,
                extracted_text=parsed.get("extracted_text") or "",
                extracted_payload={
                    **payload,
                    "parser_notes": parsed.get("parser_notes", ""),
                    "linkage_notes": link.notes,
                },
                parser_status=str(parsed.get("parser_status") or "needs_review"),
                parse_confidence=float(parsed.get("confidence") or 0),
                verification_status="verified" if verified else "rejected",
                verification_notes=verification_note,
                closure_amount=closure_amount,
                closure_date=closure_date,
            )
            snapshot = LoanForeclosureSnapshot.objects.create(
                **self._snapshot_defaults(
                    loan=selected_loan,
                    closure_document=closure_document,
                    payload=payload,
                    classification_confidence=float(parsed.get("confidence") or 0),
                    linkage_confidence=link.confidence,
                    linkage_notes=link.notes,
                )
            )

            if verified:
                self._mark_foreclosure_pending(selected_loan, snapshot)
                confirmed = self.reconcile_snapshot(snapshot)
            else:
                confirmed = False

            closure_document.refresh_from_db()
            snapshot.refresh_from_db()
            selected_loan.refresh_from_db()

        message = (
            f"Foreclosure payment was reconciled for {selected_loan.lender or 'this loan'}, and the loan is now marked foreclosed."
            if confirmed
            else (
                f"Foreclosure letter saved for {selected_loan.lender or 'this loan'}. "
                "The loan remains in liabilities until Alfred finds a full closure-payment match from statements."
                if verified
                else verification_note
            )
        )
        return ForeclosureProcessingResult(
            loan=selected_loan,
            closure_document=closure_document,
            snapshot=snapshot,
            confirmed=confirmed,
            message=message,
        )

    def sync_snapshot_from_document(self, closure_document: LoanClosureDocument) -> LoanForeclosureSnapshot:
        payload = dict(closure_document.extracted_payload or {})
        link = self.link_document_to_loan(
            user=closure_document.loan.user,
            payload=payload,
            preferred_loan=closure_document.loan,
        )
        defaults = self._snapshot_defaults(
            loan=closure_document.loan,
            closure_document=closure_document,
            payload=payload,
            classification_confidence=float(closure_document.parse_confidence or 0),
            linkage_confidence=link.confidence,
            linkage_notes=link.notes,
        )
        snapshot, created = LoanForeclosureSnapshot.objects.get_or_create(
            closure_document=closure_document,
            defaults=defaults,
        )
        if not created:
            for key, value in defaults.items():
                if key in {"matched_emi_transaction_ids", "matched_closure_transaction_ids", "reconciliation_status", "reconciliation_confidence", "matched_payment_total", "reconciliation_notes", "audit_payload"}:
                    continue
                setattr(snapshot, key, value)
            snapshot.audit_payload = {
                **dict(snapshot.audit_payload or {}),
                "document_payload": payload,
                "parser_status": closure_document.parser_status,
            }
            snapshot.save()
        return snapshot

    def link_document_to_loan(self, *, user, payload: dict, preferred_loan: Loan | None = None) -> LoanLinkResult:
        candidates = list(
            Loan.objects.filter(user=user)
            .exclude(status__in=["foreclosed", "closed", "prepaid"])
            .order_by("-updated_at", "-id")
        )
        if preferred_loan and preferred_loan in candidates:
            candidates.remove(preferred_loan)
            candidates.insert(0, preferred_loan)

        best_loan = None
        best_score = 0.0
        best_notes = "No reliable deterministic loan linkage was found."
        for loan in candidates:
            score, notes = self._link_score(loan, payload, user=user, preferred_loan=preferred_loan)
            if score > best_score:
                best_loan = loan
                best_score = score
                best_notes = notes

        return LoanLinkResult(
            loan=best_loan if best_score >= 42 else None,
            confidence=round(min(best_score, 100.0), 1),
            notes=best_notes,
        )

    def reconcile_pending_foreclosures(self, *, user, expenses: Iterable[Expense] | None = None) -> list[LoanForeclosureSnapshot]:
        snapshots = list(
            LoanForeclosureSnapshot.objects.select_related("loan", "closure_document")
            .filter(loan__user=user, loan__status="foreclosure_pending", closure_document__verification_status="verified")
            .order_by("-id")
        )
        resolved: list[LoanForeclosureSnapshot] = []
        newest = {}
        for snapshot in snapshots:
            if newest.setdefault(snapshot.loan_id, snapshot) is not snapshot:
                continue  # a corrected letter replaces the one before it
            if self.reconcile_snapshot(snapshot, expenses=expenses):
                snapshot.refresh_from_db()
                resolved.append(snapshot)
        return resolved

    @transaction.atomic
    def reconcile_snapshot(self, snapshot: LoanForeclosureSnapshot, *, expenses: Iterable[Expense] | None = None) -> bool:
        snapshot = LoanForeclosureSnapshot.objects.select_for_update().get(pk=snapshot.pk)
        loan = Loan.objects.select_for_update().get(pk=snapshot.loan_id)
        snapshot.loan = loan
        if (snapshot.audit_payload or {}).get("settlement_posting", {}).get("finalized_at"):
            return True
        if loan.status in {"foreclosed", "closed", "prepaid"} or snapshot.closure_document.verification_status != "verified":
            return False  # a closed loan stays closed, and a letter ALFRED did not accept closes nothing
        accepted_amount = ((snapshot.audit_payload or {}).get("document_payload", {}).get("accepted_corrections") or {}).get("closure_amount")
        expected = loan_money(accepted_amount if accepted_amount not in (None, "") else snapshot.total_amount_payable or loan.remaining_balance)
        candidate_expenses = list(expenses) if expenses is not None else list(self._expense_queryset_for_snapshot(snapshot))
        if snapshot.document_type == "foreclosure_statement" and snapshot.statement_date:
            # It says what is still to be paid, so an earlier debit cannot be that payment.
            candidate_expenses = [expense for expense in candidate_expenses if expense.transaction_date >= snapshot.statement_date]

        emi_candidates: list[Expense] = []
        closure_candidates: list[tuple[list[Expense], float, str]] = []
        for expense in candidate_expenses:
            relevance_score, relevance_note = self._expense_relevance_score(expense, loan, snapshot)
            if relevance_score < 20:
                continue
            if self._looks_like_emi(expense, loan):
                emi_candidates.append(expense)
            closure_match = self._closure_match_for_expense(expense, loan, expected=expected, relevance_score=relevance_score)
            if closure_match:
                closure_candidates.append(([expense], *closure_match))

        closure_candidates.extend(
            self._aggregate_same_day_candidates(candidate_expenses, loan=loan, snapshot=snapshot, expected=expected)
        )
        closure_candidates.extend(
            self._aggregate_split_payment_candidates(candidate_expenses, loan=loan, snapshot=snapshot, expected=expected)
        )
        closure_candidates.sort(key=lambda item: item[1], reverse=True)

        emi_ids = [expense.id for expense in sorted(emi_candidates, key=lambda item: (item.transaction_date, item.id), reverse=True)[:12]]
        best_group, best_score, best_note = (closure_candidates[0] if closure_candidates else ([], 0.0, "No closure payment candidate matched the document total yet."))
        matched_total = sum((loan_money(item.amount) for item in best_group), Decimal("0.00"))
        partial_floor = expected * PARTIAL_MATCH_RATIO

        if not best_group:
            status = "unmatched"
            confidence = 0.0
            notes = "No loan-linked debit matched the foreclosure amount yet."
        elif expected and self._pays_in_full(best_group, loan, expected):
            status = "full_match"
            confidence = min(0.97, 0.62 + (best_score / 140))
            notes = best_note
        elif expected and partial_floor <= matched_total < expected:
            status = "partial_match"
            confidence = min(0.84, 0.45 + (best_score / 180))
            notes = f"{best_note} Matched debit total is below the document payable amount."
        else:
            status = "mismatch"
            confidence = min(0.76, 0.35 + (best_score / 200))
            notes = f"{best_note} Amount mismatch against the document payable total."

        snapshot.matched_emi_transaction_ids = emi_ids
        snapshot.matched_closure_transaction_ids = [expense.id for expense in best_group]
        snapshot.matched_payment_total = loan_money(matched_total)
        snapshot.reconciliation_status = status
        snapshot.reconciliation_confidence = round(confidence, 3)
        snapshot.reconciliation_notes = notes
        settlement_allocation = self._build_settlement_allocation(
            snapshot,
            matched_expenses=best_group,
            matched_total=matched_total,
            status=status,
            confidence=round(confidence, 3),
        )
        snapshot.audit_payload = {
            **dict(snapshot.audit_payload or {}),
            "last_reconciled_at": timezone.now().isoformat(),
            "expected_total_amount": float(expected),
            "settlement_allocation": settlement_allocation,
        }
        snapshot.save(
            update_fields=[
                "matched_emi_transaction_ids",
                "matched_closure_transaction_ids",
                "matched_payment_total",
                "reconciliation_status",
                "reconciliation_confidence",
                "reconciliation_notes",
                "audit_payload",
                "updated_at",
            ]
        )

        if status == "full_match":
            self._finalize_foreclosure(
                loan,
                snapshot,
                best_group,
                settlement_allocation=settlement_allocation,
            )
            return True

        self._mark_foreclosure_pending(loan, snapshot)
        return False

    def _verify_selected_loan(self, loan: Loan, parsed: dict, link: LoanLinkResult) -> tuple[bool, str]:
        from apps.loans.services.loan_closure_parser import loan_closure_parser

        verified, base_note = loan_closure_parser.verify_document(loan, parsed)
        if not verified:
            return False, base_note
        if link.loan is None:
            return False, "The document looked like a closure letter, but Alfred could not link it to the selected loan deterministically."
        if link.loan.id != loan.id:
            return False, f"The document linked more strongly to loan #{link.loan.id} than the selected loan."
        return True, f"{base_note} {link.notes}".strip()

    def _snapshot_defaults(
        self,
        *,
        loan: Loan,
        closure_document: LoanClosureDocument,
        payload: dict,
        classification_confidence: float,
        linkage_confidence: float,
        linkage_notes: str,
    ) -> dict:
        corrections = payload.get("accepted_corrections") or {}
        if corrections.get("closure_amount") not in (None, ""):
            payable = corrections["closure_amount"]
        else:
            payable = payload.get("total_amount_payable") or payload.get("closure_amount") or closure_document.closure_amount
        return {
            "loan": loan,
            "closure_document": closure_document,
            "document_type": str(payload.get("document_type") or "other")[:40],
            "lender_name": str(payload.get("lender_name") or loan.lender or "")[:120],
            "borrower_name": str(payload.get("borrower_name") or _borrower_name(loan.user) or "")[:180],
            "loan_account_number": str(payload.get("loan_account_number") or loan.loan_account_number or "")[:64],
            "statement_date": _parse_date(payload.get("statement_date")),
            "effective_closure_date": _parse_date(payload.get("effective_closure_date") or payload.get("closure_date")),
            "due_by_date": _parse_date(payload.get("due_by_date")),
            "outstanding_principal": loan_money(payload.get("outstanding_principal")),
            "accrued_interest": loan_money(payload.get("accrued_interest")),
            "foreclosure_charges": loan_money(payload.get("foreclosure_charges")),
            "taxes_gst": loan_money(payload.get("taxes_gst")),
            "overdue_charges": loan_money(payload.get("overdue_charges")),
            "total_amount_payable": loan_money(payable),
            "classification_confidence": classification_confidence,
            "linkage_confidence": linkage_confidence,
            "linkage_notes": linkage_notes,
            "reconciliation_status": "unmatched",
            "reconciliation_confidence": 0,
            "matched_payment_total": 0,
            "matched_emi_transaction_ids": [],
            "matched_closure_transaction_ids": [],
            "reconciliation_notes": "",
            "audit_payload": {
                "document_payload": payload,
                "parser_status": closure_document.parser_status,
            },
        }

    def _link_score(self, loan: Loan, payload: dict, *, user, preferred_loan: Loan | None = None) -> tuple[float, str]:
        score = 0.0
        notes: list[str] = []
        document_account = _normalize_reference(payload.get("loan_account_number"))
        loan_account = _normalize_reference(loan.loan_account_number)
        if document_account and loan_account:
            if document_account == loan_account:
                score += 72
                notes.append("Exact loan account number match.")
            elif document_account[-6:] and document_account[-6:] == loan_account[-6:]:
                score += 58
                notes.append("Last six digits of the loan account matched.")

        document_lender = str(payload.get("lender_name") or "").upper()
        loan_lender = str(loan.lender or "").upper()
        lender_tokens = [token for token in loan_lender.replace("&", " ").split() if len(token) > 2]
        lender_hits = [token for token in lender_tokens if token in document_lender]
        if lender_hits:
            score += min(22, 8 * len(lender_hits))
            notes.append(f"Lender tokens matched: {', '.join(lender_hits[:3])}.")

        borrower_text = str(payload.get("borrower_name") or "").upper()
        user_name = _borrower_name(user).upper()
        if borrower_text and user_name:
            borrower_similarity = SequenceMatcher(None, borrower_text, user_name).ratio()
            if borrower_similarity >= 0.72:
                score += 12
                notes.append("Borrower name aligns with the account holder.")

        accepted_amount = (payload.get("accepted_corrections") or {}).get("closure_amount")
        payable = loan_money(accepted_amount if accepted_amount not in (None, "") else payload.get("total_amount_payable") or 0)
        balance = loan_money(loan.remaining_balance or loan.principal or 0)
        if payable and balance:
            delta_ratio = float(abs(payable - balance) / max(balance, 1))
            if delta_ratio <= 0.05:
                score += 14
                notes.append("Document payable amount is close to the tracked remaining balance.")
            elif delta_ratio <= 0.12:
                score += 8
                notes.append("Document payable amount is within the loose remaining-balance tolerance.")

        if preferred_loan and loan.id == preferred_loan.id:
            # The person chose this loan on the Loans page: strong evidence unless the letter's account number contradicts it
            # (audit V6, 2026-12-09: a loan with no account number could never be closed). Other evidence is still needed.
            conflict = bool(document_account and loan_account and score < 58)
            score += 6 if conflict else 30
            notes.append("User-selected loan was treated as the preferred deterministic target.")

        return score, " ".join(notes) if notes else "Only weak foreclosure-link signals were available."

    def _expense_queryset_for_snapshot(self, snapshot: LoanForeclosureSnapshot):
        loan = snapshot.loan
        reference_dates = [item for item in [snapshot.statement_date, snapshot.effective_closure_date, snapshot.due_by_date, loan.closed_on] if item]
        anchor = min(reference_dates) if reference_dates else timezone.localdate()
        start_date = anchor - timedelta(days=RECONCILIATION_WINDOW_DAYS)
        end_date = max(reference_dates) + timedelta(days=RECONCILIATION_WINDOW_DAYS) if reference_dates else timezone.localdate() + timedelta(days=RECONCILIATION_WINDOW_DAYS)
        return Expense.objects.in_rupee_totals().filter(
            user=loan.user,
            direction="debit",
            transaction_date__gte=start_date,
            transaction_date__lte=end_date,
        ).order_by("transaction_date", "id")

    def _expense_relevance_score(self, expense: Expense, loan: Loan, snapshot: LoanForeclosureSnapshot) -> tuple[float, str]:
        text = " ".join(
            part for part in [
                expense.description,
                expense.raw_description,
                expense.external_reference,
                expense.company_name,
                expense.merchant,
                expense.counterparty,
            ]
            if part
        ).upper()
        score = 0.0
        notes: list[str] = []
        loan_account = _normalize_reference(loan.loan_account_number)
        if loan_account and loan_account[-6:] and loan_account[-6:] in text:
            score += 38
            notes.append("Statement narration contains the loan account suffix.")

        lender_tokens = [token for token in str(loan.lender or "").upper().replace("&", " ").split() if len(token) > 2]
        hits = [token for token in lender_tokens if token in text]
        if hits:
            score += min(26, 8 * len(hits))
            notes.append(f"Lender tokens matched: {', '.join(hits[:3])}.")

        if expense.classification == "loan" or expense.category == "loan":
            score += 18
            notes.append("Expense is already classified as a loan repayment.")
        if expense.linked_loan_payments.filter(loan=loan).exists():
            score += 24
            notes.append("Expense was already linked to this loan.")
        elif expense.linked_loan_payments.exclude(loan=loan).exists():
            score -= 24
            notes.append("Expense is already linked to a different loan.")

        if any(keyword in text for keyword in CLOSING_WORDS):
            score += 18
            notes.append("Narration contains closure wording.")

        return score, " ".join(notes) if notes else "Only a weak narrative match was found."

    def _pays_in_full(self, expenses: list[Expense], loan: Loan, expected: Decimal) -> bool:
        """Never on less than the letter asks for, a rupee of rounding apart. A little more is interest up to the day of paying,
        but not when the debits are ordinary EMIs."""
        extra = sum((loan_money(item.amount) for item in expenses), Decimal("0.00")) - expected
        only_emis = all(self._looks_like_emi(item, loan) and not self._says_closing(item) for item in expenses)
        return -1 <= extra <= (1 if only_emis else max(expected * Decimal("0.015"), FULL_MATCH_TOLERANCE_FLOOR))

    def _says_closing(self, expense: Expense) -> bool:
        text = f"{expense.description} {expense.raw_description} {expense.external_reference}".upper()
        return any(keyword in text for keyword in CLOSING_WORDS)

    def _closure_match_for_expense(self, expense: Expense, loan: Loan, *, expected: Decimal, relevance_score: float) -> tuple[float, str] | None:
        if relevance_score < 20 or expected <= 0:
            return None
        amount = loan_money(expense.amount)
        if self._pays_in_full([expense], loan, expected):
            return relevance_score + 42, "A single debit amount matched the foreclosure payable total closely."
        if amount >= expected * PARTIAL_MATCH_RATIO:
            return relevance_score + 18, "A sizable debit aligned with the foreclosure window but did not fully match the payable amount."
        return None

    def _aggregate_same_day_candidates(self, expenses: list[Expense], *, loan: Loan, snapshot: LoanForeclosureSnapshot, expected: Decimal) -> list[tuple[list[Expense], float, str]]:
        if expected <= 0:
            return []
        grouped: dict[date, list[Expense]] = {}
        for expense in expenses:
            score, _ = self._expense_relevance_score(expense, loan, snapshot)
            if score < 20:
                continue
            grouped.setdefault(expense.transaction_date, []).append(expense)

        candidates = []
        for _, items in grouped.items():
            if len(items) < 2:
                continue
            if self._pays_in_full(items, loan, expected):
                base_score = sum(self._expense_relevance_score(item, loan, snapshot)[0] for item in items) / len(items)
                candidates.append((items, base_score + 36, "A same-day group of debits matched the document payable total."))
        return candidates

    def _aggregate_split_payment_candidates(
        self,
        expenses: list[Expense],
        *,
        loan: Loan,
        snapshot: LoanForeclosureSnapshot,
        expected: Decimal,
    ) -> list[tuple[list[Expense], float, str]]:
        if expected <= 0:
            return []
        relevant_expenses = []
        for expense in expenses:
            score, _ = self._expense_relevance_score(expense, loan, snapshot)
            if score >= 20:
                relevant_expenses.append((expense, score))
        if len(relevant_expenses) < 2:
            return []

        candidates: list[tuple[list[Expense], float, str]] = []
        seen_groups: set[tuple[int, ...]] = set()
        max_group_size = min(3, len(relevant_expenses))
        max_split_span_days = 7

        for start_index in range(len(relevant_expenses)):
            for group_size in range(2, max_group_size + 1):
                end_index = start_index + group_size
                if end_index > len(relevant_expenses):
                    break
                window = relevant_expenses[start_index:end_index]
                grouped_expenses = [item[0] for item in window]
                if (grouped_expenses[-1].transaction_date - grouped_expenses[0].transaction_date).days > max_split_span_days:
                    continue
                key = tuple(expense.id for expense in grouped_expenses)
                if key in seen_groups:
                    continue
                if not self._pays_in_full(grouped_expenses, loan, expected):
                    continue
                base_score = sum(score for _, score in window) / len(window)
                candidates.append(
                    (
                        grouped_expenses,
                        base_score + 32,
                        "A short sequence of related debits matched the foreclosure payable total as a split payment.",
                    )
                )
                seen_groups.add(key)
        return candidates

    def _looks_like_emi(self, expense: Expense, loan: Loan) -> bool:
        if not loan.emi:
            return False
        emi = loan_money(loan.emi)
        delta = abs(loan_money(expense.amount) - emi)
        return delta <= max(emi * Decimal("0.05"), 150)

    def _mark_foreclosure_pending(self, loan: Loan, snapshot: LoanForeclosureSnapshot) -> None:
        loan.status = "foreclosure_pending"
        loan.is_active = False
        update_fields = ["status", "is_active", "updated_at"]

        pending_balance = loan.remaining_balance
        accepted_amount = ((snapshot.audit_payload or {}).get("document_payload", {}).get("accepted_corrections") or {}).get("closure_amount")
        explicit_zero = accepted_amount not in (None, "") and loan_money(accepted_amount) == 0
        if (pending_balance is None or loan_money(pending_balance) <= 0) and not explicit_zero:
            pending_balance = (
                snapshot.total_amount_payable
                or snapshot.outstanding_principal
                or loan.principal
                or 0
            )
        pending_balance = loan_money(pending_balance) if pending_balance is not None else None
        if loan.remaining_balance != pending_balance:
            loan.remaining_balance = pending_balance
            update_fields.append("remaining_balance")

        if loan.closed_on is not None:
            loan.closed_on = None
            update_fields.append("closed_on")
        loan.save(update_fields=update_fields)

    def _finalize_foreclosure(
        self,
        loan: Loan,
        snapshot: LoanForeclosureSnapshot,
        matched_expenses: list[Expense],
        *,
        settlement_allocation: dict,
    ) -> None:
        existing_payments = {
            expense.id: LoanPaymentHistory.objects.filter(loan=loan, expense_reference=expense).first()
            for expense in matched_expenses
        }
        payment_total = sum(
            (loan_money(expense.amount) for expense in matched_expenses
             if existing_payments[expense.id] is None or not existing_payments[expense.id].loan_effect_applied),
            Decimal("0.00"),
        )
        closure_date = max((item.transaction_date for item in matched_expenses), default=snapshot.effective_closure_date or timezone.localdate())
        loan.status = "foreclosed"
        loan.is_active = False
        loan.closed_on = closure_date
        loan.remaining_balance = loan_money(0)
        loan.closure_reason = "foreclosed"
        loan.last_payment_date = closure_date
        loan.total_paid = loan_money(loan_money(loan.total_paid) + payment_total)
        loan.save(
            update_fields=[
                "status",
                "is_active",
                "closed_on",
                "remaining_balance",
                "closure_reason",
                "last_payment_date",
                "total_paid",
                "updated_at",
            ]
        )

        expense_allocations = {
            item["expense_id"]: item
            for item in settlement_allocation.get("expense_allocations") or []
        }
        created_payment_ids: list[int] = []
        preserved_history: list[dict] = []
        for expense in matched_expenses:
            existing = existing_payments[expense.id]
            if existing is not None:
                preserved_history.append(
                    {
                        "expense_id": expense.id,
                        "payment_history_id": existing.id,
                        "reason": "Existing linked payment history was preserved and not overwritten.",
                    }
                )
                continue
            allocation = dict(expense_allocations.get(expense.id) or self._build_zero_component_map())
            payment = LoanPaymentHistory.objects.create(
                loan=loan,
                payment_date=expense.transaction_date,
                amount=loan_money(expense.amount),
                principal_component=loan_money(allocation.get("principal_paid")),
                interest_component=loan_money(allocation.get("interest_paid")),
                principal_paid=loan_money(allocation.get("principal_paid")),
                interest_paid=loan_money(allocation.get("interest_paid")),
                charges_paid=loan_money(allocation.get("charges_paid")),
                penalties_paid=loan_money(allocation.get("penalties_paid")),
                tax_paid=loan_money(allocation.get("tax_paid")),
                remaining_balance=loan_money(allocation.get("remaining_balance_after_payment")),
                is_auto_detected=True,
                detection_confidence=round(snapshot.reconciliation_confidence * 100, 1),
                detection_reason="Reconciled foreclosure payment from document and statement match.",
                matched_reference=(expense.external_reference or "")[:120],
                match_status="matched",
                loan_effect_applied=True,
                expense_reference=expense,
            )
            created_payment_ids.append(payment.id)

        snapshot.audit_payload = {
            **dict(snapshot.audit_payload or {}),
            "settlement_allocation": settlement_allocation,
            "settlement_posting": {
                "finalized_at": timezone.now().isoformat(),
                "created_payment_history_ids": created_payment_ids,
                "preserved_existing_payment_history": preserved_history,
                "loan_state_after_reconciliation": {
                    "status": loan.status,
                    "is_active": loan.is_active,
                    "remaining_balance": round(float(loan.remaining_balance or 0), 2),
                    "closed_on": loan.closed_on.isoformat() if loan.closed_on else "",
                    "total_paid": round(float(loan.total_paid or 0), 2),
                },
            },
        }
        snapshot.save(update_fields=["audit_payload", "updated_at"])

    def _build_settlement_allocation(
        self,
        snapshot: LoanForeclosureSnapshot,
        *,
        matched_expenses: list[Expense],
        matched_total: Decimal,
        status: str,
        confidence: float,
    ) -> dict:
        document_basis = self._document_component_basis(snapshot)
        matched_total = Decimal(str(matched_total or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        expected_total = document_basis["expected_total"]
        base_payload = {
            "allocation_status": "pending_unmatched",
            "allocation_method": "unallocated",
            "confidence": round(float(confidence or 0), 3),
            "expected_total": float(expected_total),
            "payment_total": float(matched_total),
            "payment_gap": float(expected_total - matched_total),
            "raw_document_total": float(document_basis["raw_document_total"]),
            "document_normalization": document_basis["document_normalization"],
            "document_components": {key: float(value) for key, value in document_basis["document_components"].items()},
            "allocated_components": self._build_zero_component_map(),
            "expense_allocations": [],
            "notes": document_basis["notes"],
        }
        if status == "full_match":
            allocated_components = _proportional_money_split(
                matched_total,
                document_basis["document_components"],
                fallback_key=SETTLEMENT_FALLBACK_FIELD,
            )
            return {
                **base_payload,
                "allocation_status": "finalized",
                "allocation_method": "document_components",
                "allocated_components": {key: float(value) for key, value in allocated_components.items()},
                "expense_allocations": self._split_components_across_expenses(
                    matched_expenses,
                    allocated_components,
                    snapshot=snapshot,
                    finalized=True,
                ),
                "notes": " ".join(
                    filter(
                        None,
                        [
                            document_basis["notes"],
                            "Closure payment was allocated deterministically from the foreclosure document fields.",
                        ],
                    )
                ).strip(),
            }
        if status == "partial_match":
            allocated_components = _proportional_money_split(
                matched_total,
                document_basis["document_components"],
                fallback_key=SETTLEMENT_FALLBACK_FIELD,
            )
            return {
                **base_payload,
                "allocation_status": "provisional_partial",
                "allocation_method": "proportional_to_matched_payment",
                "allocated_components": {key: float(value) for key, value in allocated_components.items()},
                "expense_allocations": self._split_components_across_expenses(
                    matched_expenses,
                    allocated_components,
                    snapshot=snapshot,
                    finalized=False,
                ),
                "notes": " ".join(
                    filter(
                        None,
                        [
                            document_basis["notes"],
                            "Matched payment was below the document payable total, so the settlement split was allocated proportionally and kept provisional.",
                        ],
                    )
                ).strip(),
            }
        if status == "mismatch":
            return {
                **base_payload,
                "allocation_status": "mismatch_unallocated",
                "notes": " ".join(
                    filter(
                        None,
                        [
                            document_basis["notes"],
                            "Candidate payment mismatched the document payable total, so no settlement posting was created.",
                        ],
                    )
                ).strip(),
            }
        return {
            **base_payload,
            "notes": " ".join(
                filter(
                    None,
                    [
                        document_basis["notes"],
                        "No statement payment matched the foreclosure document yet.",
                    ],
                )
            ).strip(),
        }

    def _document_component_basis(self, snapshot: LoanForeclosureSnapshot) -> dict:
        document_components = {
            "principal_paid": max(loan_money(snapshot.outstanding_principal), 0),
            "interest_paid": max(loan_money(snapshot.accrued_interest), 0),
            "charges_paid": max(loan_money(snapshot.foreclosure_charges), 0),
            "penalties_paid": max(loan_money(snapshot.overdue_charges), 0),
            "tax_paid": max(loan_money(snapshot.taxes_gst), 0),
        }
        raw_total = sum(document_components.values(), Decimal("0.00"))
        accepted_amount = ((getattr(snapshot, "audit_payload", None) or {}).get("document_payload", {}).get("accepted_corrections") or {}).get("closure_amount")
        has_accepted_amount = accepted_amount not in (None, "")
        expected_total = loan_money(accepted_amount) if has_accepted_amount else loan_money(snapshot.total_amount_payable) or raw_total
        normalization = "exact"
        notes = ""
        if not has_accepted_amount and expected_total <= 0 and raw_total > 0:
            expected_total = raw_total
            notes = "Structured foreclosure components were used because the document payable total was missing."
        elif raw_total <= 0 and expected_total > 0:
            normalization = "principal_only_fallback"
            document_components = {
                "principal_paid": expected_total,
                "interest_paid": Decimal("0.00"),
                "charges_paid": Decimal("0.00"),
                "penalties_paid": Decimal("0.00"),
                "tax_paid": Decimal("0.00"),
            }
            raw_total = expected_total
            notes = "Structured foreclosure components were missing, so the document payable total was treated as principal deterministically."
        elif raw_total > 0 and raw_total != expected_total:
            normalization = "scaled_to_payable_total"
            document_components = _proportional_money_split(
                expected_total,
                document_components,
                fallback_key=SETTLEMENT_FALLBACK_FIELD,
            )
            notes = "Structured component values were scaled to the document payable total for deterministic settlement accounting."
        return {
            "expected_total": expected_total,
            "raw_document_total": raw_total,
            "document_components": document_components,
            "document_normalization": normalization,
            "notes": notes,
        }

    def _split_components_across_expenses(
        self,
        matched_expenses: list[Expense],
        allocated_components: dict,
        *,
        snapshot: LoanForeclosureSnapshot,
        finalized: bool,
    ) -> list[dict]:
        ordered_expenses = sorted(matched_expenses, key=lambda item: (item.transaction_date, item.id))
        if not ordered_expenses:
            return []
        capacities = {expense.id: max(loan_money(expense.amount), 0) for expense in ordered_expenses}
        components = {field: loan_money(allocated_components.get(field)) for field in SETTLEMENT_COMPONENT_FIELDS}
        if sum(capacities.values()) != sum(components.values()):
            raise ValueError("Settlement components must equal the matched payment total.")
        component_splits = {}
        # Each component spends remaining payment capacity. Independent splits
        # followed by row corrections can change the global component totals.
        for field in SETTLEMENT_COMPONENT_FIELDS:
            component_splits[field] = _proportional_money_split(
                components[field], capacities, fallback_key=ordered_expenses[0].id,
            )
            capacities = {key: value - component_splits[field][key] for key, value in capacities.items()}
        running_balance = max(loan_money(snapshot.outstanding_principal or allocated_components.get("principal_paid")), 0)
        allocations: list[dict] = []
        for index, expense in enumerate(ordered_expenses):
            allocation = {
                field: component_splits[field][expense.id]
                for field in SETTLEMENT_COMPONENT_FIELDS
            }
            running_balance = max(running_balance - allocation["principal_paid"], 0)
            allocations.append(
                {
                    "expense_id": expense.id,
                    "payment_date": expense.transaction_date.isoformat(),
                    "amount": float(loan_money(expense.amount)),
                    "matched_reference": (expense.external_reference or "")[:120],
                    **{key: float(value) for key, value in allocation.items()},
                    "remaining_balance_after_payment": 0.0 if finalized and index == len(ordered_expenses) - 1 else float(running_balance),
                }
            )
        return allocations

    def _build_zero_component_map(self) -> dict:
        return {field: 0.0 for field in SETTLEMENT_COMPONENT_FIELDS}

def _proportional_money_split(total, weights: dict, *, fallback_key) -> dict:
    keys = list(weights.keys())
    if not keys:
        return {}
    normalized_weights = {
        key: int((max(Decimal(str(value or 0)), 0) * 100).to_integral_value(rounding=ROUND_HALF_UP))
        for key, value in weights.items()
    }
    total_cents = int((max(Decimal(str(total or 0)), 0) * 100).to_integral_value(rounding=ROUND_HALF_UP))
    if total_cents <= 0:
        return {key: Decimal("0.00") for key in keys}
    weight_sum = sum(normalized_weights.values())
    if weight_sum <= 0:
        return {
            key: Decimal(total_cents).scaleb(-2) if key == fallback_key else Decimal("0.00")
            for key in keys
        }
    positions = {key: index for index, key in enumerate(keys)}
    divisions = {key: divmod(total_cents * normalized_weights[key], weight_sum) for key in keys}
    cents_allocations = {key: divisions[key][0] for key in keys}
    remaining_cents = total_cents - sum(cents_allocations.values())
    ranked_keys = sorted(
        keys,
        key=lambda key: (divisions[key][1], normalized_weights[key], -positions[key]),
        reverse=True,
    )
    for index in range(remaining_cents):
        cents_allocations[ranked_keys[index % len(ranked_keys)]] += 1
    return {key: Decimal(cents_allocations[key]).scaleb(-2) for key in keys}


def _normalize_reference(value: str | None) -> str:
    return "".join(char for char in str(value or "").upper() if char.isalnum())


def _borrower_name(user) -> str:
    full_name = " ".join(part for part in [getattr(user, "first_name", ""), getattr(user, "last_name", "")] if part).strip()
    return full_name or getattr(user, "username", "")


def _parse_date(value) -> date | None:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


loan_foreclosure_service = LoanForeclosureService()
