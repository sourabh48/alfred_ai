"""Phone approvals (LINK2-003): money that an automatic path found waits as a draft until the owner approves it.

Statement imports are already drafts (statement_review stages them; only a reviewed confirmation posts money). The phone
lists them with their confidence and duplicate count and approves them through the same confirmation the PC uses.
"""
from __future__ import annotations

from django.db import transaction

from apps.expenses.models import StatementUpload
from apps.expenses.services.statement_review import StatementReviewConflict, confirm_statement, statement_preview

LIMIT = 20


def _pending(user):
    return StatementUpload.objects.filter(user=user, extracted_payload__import_review__state="pending").order_by("-uploaded_at", "-id")[:LIMIT]


def pending(user) -> list[dict]:
    """Drafts waiting for approval; counts and confidence only, no amounts."""
    found = []
    for upload in _pending(user):
        try:
            preview = statement_preview(upload)
        except (StatementReviewConflict, ValueError, KeyError):
            continue
        found.append({"id": upload.pk, "file": upload.file_name, "bank": preview["bank_name"] or "",
                      "confidence": round(float(preview["confidence"] or 0), 2), "rows": preview["row_count"],
                      "new": preview["new_count"], "duplicates": preview["duplicate_count"], "ready": preview["can_confirm"],
                      "expired": preview["expired"]})
    return found


def approve(user, ids) -> dict:
    """Approve the chosen drafts (or "all" ready ones); each goes through the PC's own reviewed confirmation."""
    if ids != "all" and not (isinstance(ids, list) and 0 < len(ids) <= LIMIT and all(type(i) is int for i in ids)):
        raise ValueError("Choose the drafts to approve.")
    approved, skipped = [], []
    for upload in _pending(user):
        if ids != "all" and upload.pk not in ids:
            continue
        try:
            preview = statement_preview(upload)
            if not preview["can_confirm"]:
                raise StatementReviewConflict("Open this draft on the PC: it needs a check first.")
            with transaction.atomic():
                receipt = confirm_statement(upload, token=preview["token"])
            approved.append({"id": upload.pk, "imported": receipt["imported_count"], "skipped": receipt["skipped_count"]})
        except (StatementReviewConflict, ValueError, KeyError) as exc:
            skipped.append({"id": upload.pk, "file": upload.file_name, "reason": str(exc)})
    return {"approved": approved, "skipped": skipped}
