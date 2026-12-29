import logging

from alfred_ai.background import shared_task
from django.db.models import Q

from .models import StatementUpload
from .services.statement_lifecycle import retry_statement_upload
from .services.statement_review import StatementReviewConflict

logger = logging.getLogger(__name__)


@shared_task
def retry_statement_upload_task(upload_id: int, ocr_page_limit: int = 8):
    upload = StatementUpload.objects.filter(pk=upload_id).first()
    if upload is None:
        return {"status": "missing"}
    try:
        result = retry_statement_upload(upload, ocr_page_limit=ocr_page_limit)
    except StatementReviewConflict:
        return {"status": "superseded", "upload_id": upload_id}
    if result is None:
        return {"status": "skipped"}
    return {
        "status": "ok",
        "upload_id": upload_id,
        "imported_count": result.new_import_count,
        "parser_status": result.upload.parser_status,
    }


@shared_task
def retry_low_confidence_statement_uploads(batch_size: int = 3):
    uploads = list(
        StatementUpload.objects.filter(parser_status__in=["failed", "needs_review"], imported_count=0)
        .filter(Q(extracted_payload__import_review__revision__isnull=True) | Q(extracted_payload__import_review__revision=0))
        # Six tries cover the longest scan; after that only the owner tries again, so newer files get their turn.
        .filter(Q(extracted_payload__background_retry__retry_count__isnull=True) | Q(extracted_payload__background_retry__retry_count__lt=6))
        .exclude(original_file="")
        .order_by("uploaded_at", "id")[:batch_size]
    )
    results = []
    for upload in uploads:
        retry_state = ((upload.extracted_payload or {}).get("background_retry") or {})
        current_limit = int(retry_state.get("ocr_page_limit") or 4)
        next_limit = min(max(current_limit * 2, 4), 128)
        try:
            outcome = retry_statement_upload_task.run(upload.id, ocr_page_limit=next_limit)
        except Exception as error:  # one unreadable or missing file never stops the others
            logger.warning("A statement could not be read again (%s)", type(error).__name__)
            continue
        results.append(
            {
                "upload_id": upload.id,
                "imported_count": outcome.get("imported_count", 0),
                "parser_status": outcome.get("parser_status", upload.parser_status),
                "ocr_page_limit": next_limit,
            }
        )
    return {"status": "ok", "processed": len(results), "results": results}
