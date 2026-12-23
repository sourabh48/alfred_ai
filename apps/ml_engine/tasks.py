from apps.ml_engine.continual.tasks import run_global_training_cycle

__all__ = ["run_global_training_cycle"]
from alfred_ai.background import shared_task


@shared_task
def read_scan_task(user_id: int, identity: str):
    """DOC-07: read a held scan by local OCR in the worker, then store it encrypted like any other upload."""
    from django.contrib.auth import get_user_model
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.document_corpus import DocumentCorpus
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        return {"state": "missing"}
    return {"state": DocumentCorpus(memory_store()).read_scan(user, identity)["state"]}


@shared_task
def index_documents_task(user_id: int):
    """ASSIST2-026: read stored documents for search by meaning, with the small embedding model on this PC."""
    from django.contrib.auth import get_user_model
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.document_corpus import DocumentCorpus
    from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        return {"state": "missing"}
    try:
        return {"indexed": DocumentCorpus(memory_store()).index_meaning(user)}
    except EmbeddingUnavailable:  # the next search asks again; until then whole words answer
        return {"state": "local model unavailable"}


@shared_task
def research_run(run_id: int):
    """Research Intelligence R3: one research question, worked through within its limits."""
    from apps.ml_engine.services.research.runner import run
    return run(run_id)


@shared_task
def read_research_sites():
    """Own-site search: read a few waiting or month-old pages of the sites people listed."""
    from apps.ml_engine.services.research.own_index import crawl
    return {"pages": crawl()}


@shared_task
def resume_research_runs():
    from apps.ml_engine.services.research.runner import resume_due
    return {"resumed": resume_due()}
