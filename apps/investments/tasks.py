from alfred_ai.background import shared_task
from alfred_ai.services.upload_limits import BACKGROUND_PARSER_SECONDS, UploadTimeout, parser_budget


@shared_task
@parser_budget(seconds=BACKGROUND_PARSER_SECONDS)
def read_investment_document(document_id):
    """A scanned statement that needs longer than one upload allows. The result waits for the owner's review like any other."""
    from .models import InvestmentImportDocument
    from .services.import_review import InvestmentReviewConflict, stage_investment_document
    from .services.portfolio_intelligence import portfolio_intelligence_service
    document = InvestmentImportDocument.objects.filter(pk=document_id).first()
    if document is None or not document.uploaded_file:
        return "missing"
    if ((document.extracted_payload or {}).get("import_review") or {}).get("state") == "confirmed":
        return "superseded"  # read again after a restart, but already confirmed
    try:
        with document.uploaded_file.open("rb") as source:
            parsed = portfolio_intelligence_service.parse_portfolio_document(source, user=document.user, filename=document.file_name)
    except UploadTimeout:
        InvestmentImportDocument.objects.filter(pk=document_id).update(
            summary="ALFRED could not finish reading this file. Upload the original PDF from the fund house or depository instead of a scan.")
        return "timeout"
    try:
        stage_investment_document(user=document.user, parsed=parsed, existing=document)
    except InvestmentReviewConflict:
        return "superseded"  # the owner edited or confirmed the review meanwhile
    return parsed["parser_status"]


@shared_task
def download_amfi_history(days):
    """AMFI's price history for every scheme (about 50 MB, minutes to download), kept for the Investments page."""
    from .services.portfolio_intelligence import portfolio_intelligence_service
    return portfolio_intelligence_service.download_amfi_history_report(days=days, background=True)["evidence"]["status"]
